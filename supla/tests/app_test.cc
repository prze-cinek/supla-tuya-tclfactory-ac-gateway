// SPDX-License-Identifier: MIT
// GatewayApp with a fake supla-device platform and a test bridge server.

#include "app.h"

#include <gtest/gtest.h>

#include <fstream>
#include <map>
#include <memory>
#include <optional>
#include <string>
#include <vector>

#include "test_server.h"

namespace gateway {
namespace {

using testing::MakeTempDir;
using testing::Snapshot;
using testing::TestServer;
using testing::Welcome;

struct PortState {
  HvacSettings settings;
  bool online = false;
  int applied = 0;
  int main_thermometer = kNoThermometer;
};

struct ThermometerState {
  std::uint8_t subdevice_id = 0;
  std::optional<double> temperature;
  bool online = false;
  int updates = 0;
};

// What the fake platform records; the tests read and change it.
struct PlatformRecord {
  std::map<int, std::uint8_t> channels;
  std::map<int, PortState> ports;
  std::map<int, ThermometerState> thermometers;
  bool began = false;
  bool begin_result = true;
  std::string begin_server;
  std::string begin_email;
  std::string guid;
  int iterations = 0;
  int status = 5;
  std::vector<std::string> details;
};

class FakePort : public HvacPort {
 public:
  explicit FakePort(PortState* state) : state_(state) {}
  void Apply(const HvacSettings& settings) override {
    state_->settings = settings;
    ++state_->applied;
  }
  HvacSettings Read() override { return state_->settings; }
  void SetOnline(bool online) override { state_->online = online; }

 private:
  PortState* state_;
};

class FakeThermometer : public ThermometerPort {
 public:
  explicit FakeThermometer(ThermometerState* state) : state_(state) {}
  void SetTemperature(std::optional<double> celsius) override {
    state_->temperature = celsius;
    ++state_->updates;
  }
  void SetOnline(bool online) override { state_->online = online; }

 private:
  ThermometerState* state_;
};

class FakePlatform : public SuplaPlatform {
 public:
  explicit FakePlatform(PlatformRecord* record) : record_(record) {}
  std::unique_ptr<HvacPort> CreateHvac(int channel_number, std::uint8_t subdevice_id,
                                       int main_thermometer_channel) override {
    record_->channels[channel_number] = subdevice_id;
    record_->ports[channel_number].main_thermometer = main_thermometer_channel;
    return std::make_unique<FakePort>(&record_->ports[channel_number]);
  }
  std::unique_ptr<ThermometerPort> CreateThermometer(int channel_number,
                                                     std::uint8_t subdevice_id) override {
    record_->thermometers[channel_number].subdevice_id = subdevice_id;
    return std::make_unique<FakeThermometer>(&record_->thermometers[channel_number]);
  }
  bool Begin(const Identity& identity, const std::string& server,
             const std::string& email) override {
    record_->began = true;
    record_->begin_server = server;
    record_->begin_email = email;
    record_->guid = ToHex(identity.guid);
    return record_->begin_result;
  }
  void Iterate() override { ++record_->iterations; }
  int Status() override { return record_->status; }
  void SendSubdeviceDetails(std::uint8_t subdevice_id, const std::string& name,
                            const std::string& serial) override {
    record_->details.push_back(std::to_string(subdevice_id) + ":" + name + ":" + serial);
  }

 private:
  PlatformRecord* record_;
};

// One test setup: a temporary data directory, the test bridge server and the fake platform.
// Fill it with Prepare().
struct Harness {
  std::string data_dir;
  AppConfig config;
  PlatformRecord record;
  FakePlatform platform{&record};
  std::unique_ptr<TestServer> server;
  std::uint64_t now = 1000;
};

void Prepare(Harness* harness, bool configured = false) {
  harness->data_dir = MakeTempDir();
  harness->config.data_dir = harness->data_dir;
  harness->config.bridge_socket = harness->data_dir + "/bridge.sock";
  if (configured) {
    harness->config.email = "author@example.invalid";
    harness->config.server = "svr.example.invalid";
  }
  harness->server = std::make_unique<TestServer>(harness->config.bridge_socket);
}

std::unique_ptr<GatewayApp> MakeApp(Harness* harness) {
  return std::make_unique<GatewayApp>(harness->config, &harness->platform, 77,
                                      BridgeClientOptions{10, 20});
}

template <typename Done>
bool RunUntil(Harness* harness, GatewayApp* app, Done done, int steps = 300) {
  for (int step = 0; step < steps; ++step) {
    harness->now += 10;
    app->Iterate(harness->now);
    harness->server->Accept();
    if (done()) {
      return true;
    }
    usleep(500);
  }
  return false;
}

// Waits for hello, sends welcome and the test snapshot; true when the channels exist.
bool Connect(Harness* harness, GatewayApp* app) {
  if (!RunUntil(harness, app, [harness] { return harness->server->Received("hello"); })) {
    return false;
  }
  harness->server->Send(Welcome() + Snapshot());
  return RunUntil(harness, app, [app] { return app->ChannelsCreated(); });
}

const char* TestEnvironment(const char* name) {
  static const std::map<std::string, std::string> environment = {
      {"SUPLA_EMAIL", "author@example.invalid"},
      {"SUPLA_SERVER", "svr.example.invalid"},
      {"GATEWAY_DATA_DIR", "/srv/data"},
      {"GATEWAY_BRIDGE_SOCKET", "/srv/run/bridge.sock"},
      {"GATEWAY_LOG_LEVEL", "debug"}};
  const auto found = environment.find(name);
  return found == environment.end() ? nullptr : found->second.c_str();
}

TEST(AppConfigTest, ReadsOnlyThePassedVariables) {
  const auto config = ConfigFromEnvironment(TestEnvironment);
  EXPECT_EQ(config.email, "author@example.invalid");
  EXPECT_EQ(config.server, "svr.example.invalid");
  EXPECT_EQ(config.data_dir, "/srv/data");
  EXPECT_EQ(config.bridge_socket, "/srv/run/bridge.sock");
  EXPECT_EQ(config.level, Level::kDebug);
}

TEST(AppConfigTest, DefaultsWithoutVariables) {
  const auto defaults = ConfigFromEnvironment([](const char*) -> const char* { return nullptr; });
  EXPECT_EQ(defaults.data_dir, "/data");
  EXPECT_EQ(defaults.bridge_socket, "/run/gateway/bridge.sock");
  EXPECT_TRUE(defaults.email.empty());
}

TEST(CloudStatusTest, RegisteredAndPendingCodes) {
  EXPECT_EQ(StatusFromCode(17).registration, "registered");
  EXPECT_EQ(StatusFromCode(17).cloud_connection, "connected");
  EXPECT_EQ(StatusFromCode(10).cloud_connection, "connecting");
  EXPECT_EQ(StatusFromCode(5).registration, "pending");
  EXPECT_EQ(StatusFromCode(6).cloud_connection, "disconnected");
  EXPECT_EQ(StatusFromCode(8).registration, "pending");
  EXPECT_EQ(StatusFromCode(21).last_error, "temporarily_unavailable");
}

TEST(CloudStatusTest, RejectionsAndErrors) {
  EXPECT_EQ(StatusFromCode(3).last_error, "unknown_server_address");
  EXPECT_EQ(StatusFromCode(31).registration, "rejected_registration_disabled");
  EXPECT_TRUE(IsRejected(StatusFromCode(31)));
  EXPECT_EQ(StatusFromCode(25).registration, "rejected_device_removed");
  EXPECT_EQ(StatusFromCode(33).registration, "rejected_device_removed");
  EXPECT_EQ(StatusFromCode(27).last_error, "channel_conflict");
  EXPECT_EQ(StatusFromCode(28).last_error, "device_disabled");
  EXPECT_EQ(StatusFromCode(99).last_error, "status_99");
  EXPECT_FALSE(IsRejected(StatusFromCode(99)));
}

TEST(AppTest, WithoutSuplaSettingsCreatesChannelsInTheirRanges) {
  Harness harness;
  Prepare(&harness);
  auto app = MakeApp(&harness);
  ASSERT_TRUE(Connect(&harness, app.get()));
  EXPECT_EQ(harness.record.channels, (std::map<int, std::uint8_t>{{0, 1}, {16, 3}}));
  EXPECT_TRUE(harness.record.ports[16].online);
  EXPECT_FALSE(harness.record.ports[0].online);
  EXPECT_EQ(harness.record.ports[16].settings,
            (HvacSettings{SUPLA_HVAC_MODE_COOL, kNoSetpoint, 2200}));
  EXPECT_EQ(harness.record.ports[0].settings.mode, SUPLA_HVAC_MODE_OFF);
  EXPECT_FALSE(harness.record.began);
}

TEST(AppTest, WithoutSuplaSettingsReportsNotConfiguredAndIgnoresNewDevices) {
  Harness harness;
  Prepare(&harness);
  auto app = MakeApp(&harness);
  ASSERT_TRUE(Connect(&harness, app.get()));
  ASSERT_TRUE(RunUntil(&harness, app.get(), [&harness] {
    return harness.server->Received("not_configured: SUPLA_EMAIL,SUPLA_SERVER");
  }));
  EXPECT_EQ(app->Status().registration, "error");
  harness.server->Send(R"({"v":1,"type":"snapshot","devices":[{"device_id":"new","name":"New",)"
                       R"("channel_range":{"first":32,"size":16},"capabilities":{},"state":{},)"
                       R"("connection_state":"online","state_revision":1}]})"
                       "\n");
  RunUntil(
      &harness, app.get(), [] { return false; }, 5);
  EXPECT_EQ(harness.record.channels.size(), 2U);
}

TEST(AppTest, RegistersWithTheStoredIdentity) {
  Harness harness;
  Prepare(&harness, true);
  auto app = MakeApp(&harness);
  ASSERT_TRUE(Connect(&harness, app.get()));
  ASSERT_TRUE(harness.record.began);
  EXPECT_TRUE(app->Registering());
  EXPECT_EQ(harness.record.begin_server, "svr.example.invalid");
  EXPECT_EQ(harness.record.begin_email, "author@example.invalid");
  EXPECT_EQ(harness.record.guid,
            ToHex(IdentityStore(harness.data_dir).LoadOrCreate().identity.guid));
}

TEST(AppTest, SendsSubdeviceDetailsAfterRegistrationWithoutSecrets) {
  Harness harness;
  Prepare(&harness, true);
  auto app = MakeApp(&harness);
  ASSERT_TRUE(Connect(&harness, app.get()));
  harness.record.status = 17;
  ASSERT_TRUE(
      RunUntil(&harness, app.get(), [&harness] { return harness.record.details.size() == 2; }));
  EXPECT_EQ(harness.record.details,
            (std::vector<std::string>{"3:Bedroom:bedroom", "1:Living room:living-room"}));
  ASSERT_TRUE(RunUntil(&harness, app.get(), [&harness] {
    return harness.server->Received(R"("registration":"registered")");
  }));
  EXPECT_FALSE(harness.server->Received("author@example.invalid"));
  EXPECT_FALSE(harness.server->Received(harness.record.guid));
}

TEST(AppTest, StopsTryingAfterRejection) {
  Harness harness;
  Prepare(&harness, true);
  auto app = MakeApp(&harness);
  ASSERT_TRUE(Connect(&harness, app.get()));
  harness.record.status = 31;
  ASSERT_TRUE(RunUntil(&harness, app.get(), [&app] { return IsRejected(app->Status()); }));
  const int iterations = harness.record.iterations;
  RunUntil(
      &harness, app.get(), [] { return false; }, 5);
  EXPECT_EQ(harness.record.iterations, iterations);
}

TEST(AppTest, BrokenIdentityIsReportedAndNotReplaced) {
  Harness harness;
  Prepare(&harness, true);
  ASSERT_TRUE(IsUsable(IdentityStore(harness.data_dir).LoadOrCreate()));
  {
    std::ofstream file(harness.data_dir + "/supla/identity");
    file << "garbage";
  }
  auto app = MakeApp(&harness);
  ASSERT_TRUE(Connect(&harness, app.get()));
  EXPECT_FALSE(harness.record.began);
  ASSERT_TRUE(RunUntil(&harness, app.get(),
                       [&harness] { return harness.server->Received("identity_error"); }));
}

TEST(AppTest, FailedStartIsReported) {
  Harness harness;
  Prepare(&harness, true);
  harness.record.begin_result = false;
  auto app = MakeApp(&harness);
  ASSERT_TRUE(Connect(&harness, app.get()));
  ASSERT_TRUE(RunUntil(&harness, app.get(),
                       [&harness] { return harness.server->Received("start_failed"); }));
  EXPECT_FALSE(app->Registering());
}

TEST(AppTest, UserChangeBecomesCommandAndConfirmedStateIsApplied) {
  Harness harness;
  Prepare(&harness);
  auto app = MakeApp(&harness);
  ASSERT_TRUE(Connect(&harness, app.get()));
  harness.record.ports[16].settings.cool = 2050;  // the user sets 20.5 C in the SUPLA app
  ASSERT_TRUE(RunUntil(&harness, app.get(),
                       [&harness] { return harness.server->Received(R"("type":"command")"); }));
  EXPECT_TRUE(
      harness.server->Received(R"("changes":{"target_temperature":20.5},"command_id":"s77-1")"));
  harness.server->Send(
      R"({"v":1,"type":"state_update","device_id":"bedroom","state":{"power":true,)"
      R"("target_temperature":20.5,"mode":"cool"},"connection_state":"online","state_revision":4})"
      "\n"
      R"({"v":1,"type":"command_result","command_id":"s77-1","status":"confirmed",)"
      R"("state":{"power":true,"target_temperature":20.5,"mode":"cool"}})"
      "\n");
  const int applied = harness.record.ports[16].applied;
  ASSERT_TRUE(RunUntil(&harness, app.get(),
                       [&harness, applied] { return harness.record.ports[16].applied > applied; }));
  EXPECT_EQ(harness.record.ports[16].settings.cool, 2050);
}

TEST(AppTest, RejectedCommandRestoresTheConfirmedState) {
  Harness harness;
  Prepare(&harness);
  auto app = MakeApp(&harness);
  ASSERT_TRUE(Connect(&harness, app.get()));
  harness.record.ports[16].settings.mode = SUPLA_HVAC_MODE_OFF;  // the user turns it off
  ASSERT_TRUE(RunUntil(&harness, app.get(),
                       [&harness] { return harness.server->Received(R"("power":false)"); }));
  harness.server->Send(
      R"({"v":1,"type":"command_result","command_id":"s77-1","status":"device_offline",)"
      R"("state":{"power":true,"target_temperature":22,"mode":"cool"}})"
      "\n");
  ASSERT_TRUE(RunUntil(&harness, app.get(), [&harness] {
    return harness.record.ports[16].settings.mode == SUPLA_HVAC_MODE_COOL;
  }));
}

TEST(AppTest, ChangeOfAModeThatIsNotWritableIsUndoneWithoutCommand) {
  Harness harness;
  Prepare(&harness);
  auto app = MakeApp(&harness);
  ASSERT_TRUE(Connect(&harness, app.get()));
  harness.record.ports[16].settings.mode = SUPLA_HVAC_MODE_HEAT;  // mode is read_only
  const int applied = harness.record.ports[16].applied;
  ASSERT_TRUE(RunUntil(&harness, app.get(),
                       [&harness, applied] { return harness.record.ports[16].applied > applied; }));
  EXPECT_EQ(harness.record.ports[16].settings.mode, SUPLA_HVAC_MODE_COOL);
  EXPECT_FALSE(harness.server->Received(R"("type":"command")"));
}

// The author's SUPLA Cloud test (2026-12-11): turning the channel on in the
// SUPLA app did not change its state. supla-device turns an HVAC channel of
// the heat-cool function on in its default manual mode (auto), so the change
// was "power on + mode auto"; mode is not writable in the profile, the core
// rejected the whole command and the channel went back to off.
TEST(AppTest, TurningOnInSuplaSendsOnlyPowerWhenTheModeIsNotWritable) {
  Harness harness;
  Prepare(&harness);
  auto app = MakeApp(&harness);
  ASSERT_TRUE(Connect(&harness, app.get()));
  harness.server->Send(
      R"({"v":1,"type":"state_update","device_id":"bedroom","state":{"power":false,)"
      R"("target_temperature":22,"mode":"cool"},"connection_state":"online","state_revision":4})"
      "\n");
  ASSERT_TRUE(RunUntil(&harness, app.get(), [&harness] {
    return harness.record.ports[16].settings.mode == SUPLA_HVAC_MODE_OFF;
  }));
  harness.record.ports[16].settings.mode = SUPLA_HVAC_MODE_HEAT_COOL;  // SUPLA turns it on
  ASSERT_TRUE(RunUntil(&harness, app.get(),
                       [&harness] { return harness.server->Received(R"("type":"command")"); }));
  EXPECT_TRUE(harness.server->Received(R"("changes":{"power":true},"command_id":"s77-1")"));
  EXPECT_FALSE(harness.server->Received(R"("mode":"auto")"));
  harness.server->Send(
      R"({"v":1,"type":"command_result","command_id":"s77-1","status":"confirmed",)"
      R"("state":{"power":true,"target_temperature":22,"mode":"cool"}})"
      "\n");
  ASSERT_TRUE(RunUntil(&harness, app.get(), [&harness] {
    return harness.record.ports[16].settings.mode == SUPLA_HVAC_MODE_COOL;
  }));
}

TEST(AppTest, MainThermometerIsTheSecondChannelWithTheSameSubdevice) {
  Harness harness;
  Prepare(&harness);
  auto app = MakeApp(&harness);
  ASSERT_TRUE(Connect(&harness, app.get()));
  ASSERT_EQ(harness.record.thermometers.size(), 2U);
  EXPECT_EQ(harness.record.thermometers[17].subdevice_id, 3);
  EXPECT_EQ(harness.record.thermometers[1].subdevice_id, 1);
  EXPECT_EQ(harness.record.ports[16].main_thermometer, 17);
  EXPECT_EQ(harness.record.ports[0].main_thermometer, 1);
  EXPECT_EQ(harness.record.thermometers[17].temperature, 23.5);
  EXPECT_TRUE(harness.record.thermometers[17].online);
  // living-room reports no current_temperature: "no value", never a number.
  EXPECT_FALSE(harness.record.thermometers[1].temperature.has_value());
  EXPECT_GT(harness.record.thermometers[1].updates, 0);
  EXPECT_FALSE(harness.record.thermometers[1].online);
}

TEST(AppTest, ThermometerFollowsTheConfirmedStateAndShowsNoValueWhenUnknown) {
  Harness harness;
  Prepare(&harness);
  auto app = MakeApp(&harness);
  ASSERT_TRUE(Connect(&harness, app.get()));
  harness.server->Send(
      R"({"v":1,"type":"state_update","device_id":"bedroom","state":{"power":true,)"
      R"("current_temperature":21,"mode":"cool"},"connection_state":"online","state_revision":4})"
      "\n");
  ASSERT_TRUE(RunUntil(&harness, app.get(),
                       [&harness] { return harness.record.thermometers[17].temperature == 21.0; }));
  harness.server->Send(
      R"({"v":1,"type":"state_update","device_id":"bedroom","state":{"power":true,)"
      R"("current_temperature":null,"mode":"cool"},"connection_state":"offline","state_revision":5})"
      "\n");
  ASSERT_TRUE(RunUntil(&harness, app.get(), [&harness] {
    return !harness.record.thermometers[17].temperature.has_value();
  }));
  EXPECT_FALSE(harness.record.thermometers[17].online);
  EXPECT_FALSE(harness.record.ports[16].online);
}

TEST(AppTest, ThermometerUpdatesWhileACommandWaits) {
  Harness harness;
  Prepare(&harness);
  auto app = MakeApp(&harness);
  ASSERT_TRUE(Connect(&harness, app.get()));
  harness.record.ports[16].settings.cool = 2050;
  ASSERT_TRUE(RunUntil(&harness, app.get(),
                       [&harness] { return harness.server->Received(R"("type":"command")"); }));
  harness.server->Send(
      R"({"v":1,"type":"state_update","device_id":"bedroom","state":{"power":true,)"
      R"("target_temperature":22,"current_temperature":24,"mode":"cool"},)"
      R"("connection_state":"online","state_revision":4})"
      "\n");
  ASSERT_TRUE(RunUntil(&harness, app.get(),
                       [&harness] { return harness.record.thermometers[17].temperature == 24.0; }));
  EXPECT_EQ(harness.record.ports[16].settings.cool, 2050);  // the pending change stays shown
}

TEST(AppTest, RangeOfOneChannelHasNoThermometer) {
  Harness harness;
  Prepare(&harness);
  auto app = MakeApp(&harness);
  ASSERT_TRUE(
      RunUntil(&harness, app.get(), [&harness] { return harness.server->Received("hello"); }));
  harness.server->Send(Welcome() +
                       R"({"v":1,"type":"snapshot","devices":[{"device_id":"one","name":"One",)"
                       R"("channel_range":{"first":5,"size":1},"subdevice_id":2,)"
                       R"("capabilities":{},"state":{"current_temperature":20},)"
                       R"("connection_state":"online","state_revision":1}]})"
                       "\n");
  ASSERT_TRUE(RunUntil(&harness, app.get(), [&app] { return app->ChannelsCreated(); }));
  EXPECT_TRUE(harness.record.thermometers.empty());
  EXPECT_EQ(harness.record.ports[5].main_thermometer, kNoThermometer);
  EXPECT_EQ(harness.record.channels[5], 2);
}

TEST(AppTest, CommandWithoutResultIsUndoneAfterTheWaitTime) {
  Harness harness;
  Prepare(&harness);
  auto app = MakeApp(&harness);
  ASSERT_TRUE(Connect(&harness, app.get()));
  harness.record.ports[16].settings.mode = SUPLA_HVAC_MODE_OFF;
  ASSERT_TRUE(RunUntil(&harness, app.get(),
                       [&harness] { return harness.server->Received(R"("power":false)"); }));
  // command_confirm_s is 0.5 s in Welcome(); after 0.5 s + 2 s the change is undone.
  ASSERT_TRUE(RunUntil(&harness, app.get(), [&harness] {
    return harness.record.ports[16].settings.mode == SUPLA_HVAC_MODE_COOL;
  }));
}

TEST(AppTest, StateUpdatesSetStateAndOnline) {
  Harness harness;
  Prepare(&harness);
  auto app = MakeApp(&harness);
  ASSERT_TRUE(Connect(&harness, app.get()));
  harness.server->Send(
      R"({"v":1,"type":"state_update","device_id":"living-room","state":{"power":true,)"
      R"("target_temperature":25,"mode":"cool"},"connection_state":"online","state_revision":2})"
      "\n"
      R"({"v":1,"type":"state_update","device_id":"ghost","state":{},)"
      R"("connection_state":"online","state_revision":2})"
      "\n"
      R"({"v":1,"type":"error","code":"unknown_device","message":"device ghost"})"
      "\n");
  ASSERT_TRUE(RunUntil(&harness, app.get(), [&harness] { return harness.record.ports[0].online; }));
  EXPECT_EQ(harness.record.ports[0].settings,
            (HvacSettings{SUPLA_HVAC_MODE_COOL, kNoSetpoint, 2500}));
}

TEST(AppTest, LostBridgeTakesChannelsOfflineAndUndoesChanges) {
  Harness harness;
  Prepare(&harness);
  auto app = MakeApp(&harness);
  ASSERT_TRUE(Connect(&harness, app.get()));
  harness.record.ports[16].settings.cool = 2600;
  ASSERT_TRUE(
      RunUntil(&harness, app.get(), [&harness] { return harness.server->Received("s77-1"); }));
  harness.server->CloseClient();
  ASSERT_TRUE(
      RunUntil(&harness, app.get(), [&harness] { return !harness.record.ports[16].online; }));
  EXPECT_EQ(harness.record.ports[16].settings.cool, 2200);
  // While the bridge is down a change in SUPLA is undone at once.
  harness.record.ports[16].settings.cool = 1800;
  RunUntil(
      &harness, app.get(), [] { return false; }, 3);
  EXPECT_EQ(harness.record.ports[16].settings.cool, 2200);
  app->Stop();
}

}  // namespace
}  // namespace gateway
