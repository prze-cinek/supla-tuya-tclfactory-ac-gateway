// SPDX-License-Identifier: MIT
// The project's seam for GatewayApp tests (NFR4.13): a fake SuplaPlatform with
// fake HVAC, thermometer and extra channel ports, and a harness around the test
// bridge server. No supla-device test doubles.

#ifndef SUPLA_TESTS_FAKE_PLATFORM_H_
#define SUPLA_TESTS_FAKE_PLATFORM_H_

#include <unistd.h>

#include <cstdint>
#include <functional>
#include <map>
#include <memory>
#include <optional>
#include <string>
#include <utility>
#include <vector>

#include "app.h"
#include "test_server.h"

namespace gateway::testing {

struct PortState {
  SetpointRules range;
  HvacSettings settings;
  std::string caption;
  bool online = false;
  int applied = 0;
  int main_thermometer = kNoThermometer;
  std::uint8_t subdevice_id = 0;
  bool schedule = false;
  std::optional<ProgramPoint> program;
  std::optional<ScheduleView> weekly;  // what Schedule() returns
  int schedule_reads = 0;
};

struct ThermometerState {
  std::uint8_t subdevice_id = 0;
  std::string caption;
  std::optional<double> temperature;
  bool online = false;
  int updates = 0;
};

struct ExtraState {
  ExtraChannel spec;
  std::string caption;
  std::uint8_t subdevice_id = 0;
  std::optional<ExtraValue> value;  // what the channel holds (tests set it as the user)
  bool online = false;
  int applied = 0;
};

// What the fake platform records; the tests read and change it.
struct PlatformRecord {
  std::map<int, std::uint8_t> channels;
  std::map<int, PortState> ports;
  std::map<int, ThermometerState> thermometers;
  std::map<int, ExtraState> extras;
  bool began = false;
  int begins = 0;
  bool begin_result = true;
  std::string begin_server;
  std::string begin_email;
  std::string guid;
  int iterations = 0;
  int legacy_requests = 0;
  int status = 5;
  int shutdowns = 0;
  bool shutdown_result = true;
  // Called by PrepareForShutdown (a test saves a GatewayConfig there).
  std::function<bool()> on_shutdown;
  std::vector<std::string> details;
  std::string version;
  std::string version_at_begin;
  bool update_check = false;
  bool update_question = false;
  std::vector<UpdateAnswer> update_answers;
  bool suplan_works = true;
  int suplan_requests = 0;
  std::vector<RoomSensor> room_sensors;
  RoomReading room;  // what every room source reads
  int room_sources = 0;
  int room_sources_at_legacy = 0;
};

class FakeRoomSource : public RoomSource {
 public:
  explicit FakeRoomSource(PlatformRecord* record) : record_(record) { ++record_->room_sources; }
  ~FakeRoomSource() override { --record_->room_sources; }
  FakeRoomSource(const FakeRoomSource&) = delete;
  FakeRoomSource& operator=(const FakeRoomSource&) = delete;
  FakeRoomSource(FakeRoomSource&&) = delete;
  FakeRoomSource& operator=(FakeRoomSource&&) = delete;
  RoomReading Read() override { return record_->room; }

 private:
  PlatformRecord* record_;
};

// Like GatewayHvac: in schedule mode the confirmed state is not applied.
class FakePort : public HvacPort {
 public:
  explicit FakePort(PortState* state) : state_(state) {}
  void Apply(const HvacSettings& settings) override {
    if (state_->schedule) {
      return;
    }
    state_->settings = settings;
    ++state_->applied;
  }
  HvacSettings Read() override { return state_->settings; }
  void SetOnline(bool online) override { state_->online = online; }
  void SetCaption(const std::string& caption) override { state_->caption = caption; }
  void SetRange(const SetpointRules& rules) override { state_->range = rules; }
  bool ScheduleEnabled() override { return state_->schedule; }
  std::optional<ProgramPoint> CurrentProgram() override {
    return state_->schedule ? state_->program : std::nullopt;
  }
  std::optional<ScheduleView> Schedule() override {
    ++state_->schedule_reads;
    return state_->weekly;
  }

 private:
  PortState* state_;
};

class FakeExtra : public ExtraChannelPort {
 public:
  explicit FakeExtra(ExtraState* state) : state_(state) {}
  void Bind(const ExtraChannel& spec) override { state_->spec = spec; }
  void Apply(const std::optional<ExtraValue>& confirmed) override {
    if (confirmed) {
      state_->value = confirmed;
    }
    ++state_->applied;
  }
  std::optional<ExtraValue> Read() override { return state_->value; }
  void SetOnline(bool online) override { state_->online = online; }
  void SetCaption(const std::string& caption) override { state_->caption = caption; }

 private:
  ExtraState* state_;
};

class FakeThermometer : public ThermometerPort {
 public:
  explicit FakeThermometer(ThermometerState* state) : state_(state) {}
  void SetTemperature(std::optional<double> celsius) override {
    state_->temperature = celsius;
    ++state_->updates;
  }
  void SetOnline(bool online) override { state_->online = online; }
  void SetCaption(const std::string& caption) override { state_->caption = caption; }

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
    record_->ports[channel_number].subdevice_id = subdevice_id;
    return std::make_unique<FakePort>(&record_->ports[channel_number]);
  }
  std::unique_ptr<ThermometerPort> CreateThermometer(int channel_number,
                                                     std::uint8_t subdevice_id) override {
    record_->thermometers[channel_number].subdevice_id = subdevice_id;
    return std::make_unique<FakeThermometer>(&record_->thermometers[channel_number]);
  }
  std::unique_ptr<ExtraChannelPort> CreateExtra(const ExtraChannel& spec, int channel_number,
                                                std::uint8_t subdevice_id) override {
    if (!ExtraChannelKind(spec)) {
      return nullptr;
    }
    auto& state = record_->extras[channel_number];
    state.spec = spec;
    state.subdevice_id = subdevice_id;
    return std::make_unique<FakeExtra>(&state);
  }
  void SetGateway(const std::string& version, bool update_check) override {
    record_->version = version;
    record_->update_check = update_check;
  }
  bool TakeUpdateQuestion() override { return std::exchange(record_->update_question, false); }
  void AnswerUpdate(const UpdateAnswer& answer) override {
    record_->update_answers.push_back(answer);
  }
  bool EnableSupLan() override {
    ++record_->suplan_requests;
    return record_->suplan_works;
  }
  std::unique_ptr<RoomSource> CreateRoomSource(const RoomSensor& sensor) override {
    record_->room_sensors.push_back(sensor);
    return std::make_unique<FakeRoomSource>(record_);
  }
  bool Begin(const Identity& identity, const std::string& server,
             const std::string& email) override {
    record_->began = true;
    record_->version_at_begin = record_->version;
    ++record_->begins;
    record_->begin_server = server;
    record_->begin_email = email;
    record_->guid = ToHex(identity.guid);
    return record_->begin_result;
  }
  void UseLegacyProtocol() override {
    record_->room_sources_at_legacy = record_->room_sources;
    ++record_->legacy_requests;
    record_->status = 6;  // STATUS_SERVER_DISCONNECTED
  }
  void Iterate() override { ++record_->iterations; }
  int Status() override { return record_->status; }
  void SendSubdeviceDetails(std::uint8_t subdevice_id, const std::string& name,
                            const std::string& serial) override {
    record_->details.push_back(std::to_string(subdevice_id) + ":" + name + ":" + serial);
  }
  bool PrepareForShutdown() override {
    ++record_->shutdowns;
    if (record_->on_shutdown) {
      return record_->on_shutdown();
    }
    return record_->shutdown_result;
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

inline void Prepare(Harness* harness, bool configured = false) {
  harness->data_dir = MakeTempDir();
  harness->config.data_dir = harness->data_dir;
  harness->config.bridge_socket = harness->data_dir + "/bridge.sock";
  if (configured) {
    harness->config.email = "author@example.invalid";
    harness->config.server = "svr.example.invalid";
  }
  harness->server = std::make_unique<TestServer>(harness->config.bridge_socket);
}

inline std::unique_ptr<GatewayApp> MakeApp(Harness* harness, AppContext context = {}) {
  return std::make_unique<GatewayApp>(harness->config, &harness->platform, 77,
                                      BridgeClientOptions{10, 20}, std::move(context));
}

// Iterations of 10 ms of simulated time until done() (at most `steps`).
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

// Waits for hello, sends welcome and the snapshot; true when the channels exist.
inline bool Connect(Harness* harness, GatewayApp* app, const std::string& snapshot = Snapshot(),
                    const std::string& welcome = Welcome()) {
  if (!RunUntil(harness, app, [harness] { return harness->server->Received("hello"); })) {
    return false;
  }
  harness->server->Send(welcome + snapshot);
  return RunUntil(harness, app, [app] { return app->ChannelsCreated(); });
}

}  // namespace gateway::testing

#endif  // SUPLA_TESTS_FAKE_PLATFORM_H_
