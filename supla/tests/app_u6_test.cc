// SPDX-License-Identifier: MIT
// U6 plan Step 6: GatewayApp with the fake platform and the test bridge server
// (BR1.1-BR1.7, BR2.1-BR2.9, BR3.2-BR3.8, BR4.1-BR4.3, BR5.2, BR5.3): T1, T2, T4-T11,
// T13, T15-T17, T19, the 5 s channel-set window with exit code 3 and exit code 4.

#include <gtest/gtest.h>
#include <supla-common/proto.h>

#include <string>
#include <variant>

#include "app.h"
#include "channel_registry.h"
#include "fake_platform.h"
#include "identity_store.h"
#include "startup_guard.h"
#include "state_files.h"
#include "test_server.h"
#include "u6_app_support.h"
#include "u6_test_support.h"

namespace gateway {
namespace {

using testing::CaptureLog;
using testing::Connect;
using testing::CountLines;
using testing::DeviceAdded;
using testing::DeviceJson;
using testing::GuardResult;
using testing::Harness;
using testing::MakeApp;
using testing::Prepare;
using testing::Result;
using testing::RunUntil;
using testing::SnapshotOf;
using testing::StateUpdate;
using testing::ThreeDevices;
using testing::Welcome;

constexpr const char* kCommand = R"("type":"command")";

void Idle(Harness* harness, GatewayApp* app, int steps) {
  RunUntil(
      harness, app, [] { return false; }, steps);
}

// A started app on ThreeDevices(): StartupGuard result and registry of the data directory.
struct U6App {
  Harness harness;
  ChannelRegistry registry{&DefaultFileSystem(), ""};
  std::unique_ptr<GatewayApp> app;
};

void Build(U6App* test, bool configured = true) {
  Prepare(&test->harness, configured);
  test->registry = ChannelRegistry(&DefaultFileSystem(), SuplaDirectory(test->harness.data_dir));
  AppContext context;
  context.startup = GuardResult(test->harness.data_dir, &test->registry);
  context.registry = &test->registry;
  test->app = MakeApp(&test->harness, context);
}

// A long heartbeat timeout: the test server sends no heartbeats.
bool Start(U6App* test, const std::string& snapshot = ThreeDevices()) {
  return Connect(&test->harness, test->app.get(), snapshot, Welcome(0.5, 600));
}

template <typename Done>
bool Until(U6App* test, Done done, int steps = 300) {
  return RunUntil(&test->harness, test->app.get(), done, steps);
}

int Commands(U6App* test) { return CountLines(test->harness.server.get(), kCommand); }

// T1, T2: three devices, channels at first + offset with their SubDeviceId; a level
// and a switch from the profile; a measurement only for humidity; created before Begin.
TEST(U6AppTest, ChannelsFromTheSnapshotBeforeStartCloud) {
  U6App test;
  Build(&test);
  const CaptureLog log;
  ASSERT_TRUE(Start(&test));
  auto& record = test.harness.record;
  EXPECT_EQ(record.channels, (std::map<int, std::uint8_t>{{0, 1}, {16, 2}, {32, 3}}));
  EXPECT_EQ(record.thermometers.size(), 3U);
  EXPECT_EQ(record.thermometers[33].subdevice_id, 3);
  ASSERT_EQ(record.extras.size(), 4U);
  EXPECT_EQ(record.extras[2].spec.kind, "level");
  EXPECT_EQ(std::get<std::string>(*record.extras[2].value), "low");
  EXPECT_EQ(record.extras[3].spec.kind, "switch");
  EXPECT_EQ(std::get<bool>(*record.extras[3].value), true);
  EXPECT_DOUBLE_EQ(std::get<double>(*record.extras[4].value), 40.0);
  EXPECT_EQ(record.extras[18].subdevice_id, 2);
  EXPECT_EQ(record.extras.count(5), 0U);  // features.power_usage: no adapter
  EXPECT_EQ(log.Lines("WARNING", "no SUPLA channel for features.power_usage"), 1);
  EXPECT_EQ(record.begins, 1);
  // Initial captions: the device name and a label of the function.
  EXPECT_EQ(record.ports[0].caption, "Room test-ac-a");
  EXPECT_EQ(record.thermometers[1].caption, "Room test-ac-a - temperatura");
  EXPECT_EQ(record.extras[2].caption, "Room test-ac-a - wentylator");
  EXPECT_EQ(record.extras[3].caption, "Room test-ac-a - fresh");
  EXPECT_EQ(record.extras[4].caption, "Room test-ac-a - wilgotność");
}

// T8, BR1.4: an offline device has every channel offline; an inactive extra channel
// stays offline on an online device.
TEST(U6AppTest, OfflineDeviceAndInactiveChannelAreOffline) {
  U6App test;
  Build(&test);
  ASSERT_TRUE(Start(&test));
  auto& record = test.harness.record;
  EXPECT_FALSE(record.ports[32].online);
  EXPECT_FALSE(record.thermometers[33].online);
  EXPECT_TRUE(record.ports[16].online);
  EXPECT_FALSE(record.extras[18].online);
  EXPECT_TRUE(record.extras[2].online);
  test.harness.server->Send(
      StateUpdate("test-ac-a", R"("power":true,"mode":"cool","target_temperature":22)", "offline"));
  ASSERT_TRUE(Until(&test, [&record] { return !record.ports[0].online; }));
  EXPECT_FALSE(record.extras[2].online);
  EXPECT_FALSE(record.extras[4].online);
  // A change on an offline device is undone without a command.
  record.ports[0].settings.cool = 2500;
  Idle(&test.harness, test.app.get(), 5);
  EXPECT_EQ(record.ports[0].settings.cool, 2200);
  EXPECT_EQ(Commands(&test), 0);
}

// T17, T3: a state_update moves the extra channel without a command back; a change of
// the level in SUPLA is one command; a read_only or inactive channel is undone.
TEST(U6AppTest, ExtraChannelsApplyStateAndSendChanges) {
  U6App test;
  Build(&test);
  ASSERT_TRUE(Start(&test));
  auto& record = test.harness.record;
  test.harness.server->Send(StateUpdate(
      "test-ac-a", R"("power":true,"mode":"cool","target_temperature":22,"fan_speed":"high",)"
                   R"("features":{"fresh":false,"humidity_current":55})"));
  ASSERT_TRUE(
      Until(&test, [&record] { return std::get<std::string>(*record.extras[2].value) == "high"; }));
  EXPECT_DOUBLE_EQ(std::get<double>(*record.extras[4].value), 55.0);
  Idle(&test.harness, test.app.get(), 5);
  EXPECT_EQ(Commands(&test), 0);
  record.extras[3].value = ExtraValue(true);   // read_only switch
  record.extras[18].value = ExtraValue(true);  // inactive switch
  Idle(&test.harness, test.app.get(), 5);
  EXPECT_EQ(std::get<bool>(*record.extras[3].value), false);
  EXPECT_EQ(Commands(&test), 0);
  record.extras[2].value = ExtraValue(std::string("mid"));
  ASSERT_TRUE(Until(&test, [&test] { return Commands(&test) == 1; }));
  EXPECT_TRUE(test.harness.server->Received(R"("changes":{"fan_speed":"mid"})"));
}

// T4, BR2.1: a mode the profile lacks is undone without a command; a confirmed dry is
// shown as OFF and gives no command (T19 manual mode); an explicit mode is one command.
TEST(U6AppTest, ModesOutsideTheProfileAndShadowOff) {
  U6App test;
  Build(&test);
  ASSERT_TRUE(Start(&test));
  auto& record = test.harness.record;
  const CaptureLog log;
  record.ports[0].settings.mode = SUPLA_HVAC_MODE_HEAT_COOL;
  ASSERT_TRUE(
      Until(&test, [&record] { return record.ports[0].settings.mode == SUPLA_HVAC_MODE_COOL; }));
  EXPECT_EQ(log.Lines("INFO", "mode auto is not in the profile"), 1);
  test.harness.server->Send(
      StateUpdate("test-ac-a", R"("power":true,"mode":"dry","target_temperature":22)"));
  ASSERT_TRUE(
      Until(&test, [&record] { return record.ports[0].settings.mode == SUPLA_HVAC_MODE_OFF; }));
  Idle(&test.harness, test.app.get(), 200);
  EXPECT_EQ(Commands(&test), 0);
  record.ports[0].settings.mode = SUPLA_HVAC_MODE_HEAT;  // the user picks heat
  ASSERT_TRUE(Until(&test, [&test] { return Commands(&test) == 1; }));
  EXPECT_TRUE(test.harness.server->Received(R"("changes":{"mode":"heat","power":true})"));
}

// T7, BR2.2: with power read_only turning off in SUPLA is undone without a command.
TEST(U6AppTest, ReadOnlyPowerIsUndone) {
  U6App test;
  Build(&test);
  const std::string device =
      DeviceJson("test-ac-r", 0, 16, 1, R"("power":{"access":"read_only"})", "",
                 R"("power":true,"mode":"cool","target_temperature":22)");
  ASSERT_TRUE(Start(&test, SnapshotOf({device})));
  auto& record = test.harness.record;
  record.ports[0].settings.mode = SUPLA_HVAC_MODE_OFF;
  ASSERT_TRUE(
      Until(&test, [&record] { return record.ports[0].settings.mode == SUPLA_HVAC_MODE_COOL; }));
  EXPECT_EQ(Commands(&test), 0);
}

// T5, T6, BR4.2: timeout goes back to the confirmed state at command_confirm_s + 2 s;
// superseded with a newer state_update shows that state.
TEST(U6AppTest, TimeoutAndSupersededShowTheConfirmedState) {
  U6App test;
  Build(&test);
  ASSERT_TRUE(Start(&test));
  auto& record = test.harness.record;
  const CaptureLog log;
  record.ports[0].settings.cool = 2400;
  ASSERT_TRUE(Until(&test, [&test] { return Commands(&test) == 1; }));
  const std::uint64_t sent = test.harness.now;
  ASSERT_TRUE(Until(&test, [&record] { return record.ports[0].settings.cool == 2200; }));
  EXPECT_GE(test.harness.now - sent, 2500U);  // 0.5 s + 2 s
  EXPECT_LE(test.harness.now - sent, 2520U);
  EXPECT_EQ(log.Lines("WARNING", "status=timeout elapsed_ms="), 1);
  record.ports[0].settings.cool = 2300;
  ASSERT_TRUE(Until(&test, [&test] { return Commands(&test) == 2; }));
  test.harness.server->Send(
      StateUpdate("test-ac-a", R"("power":true,"mode":"cool","target_temperature":24)") +
      Result("s77-2", "superseded"));
  ASSERT_TRUE(Until(&test, [&record] { return record.ports[0].settings.cool == 2400; }));
  EXPECT_EQ(log.Lines("command sent command_id=s77-2", "source=user keys=target_temperature"), 1);
}

// Audit B1: a second change made while the first command waits is not overwritten by
// the result; it becomes the next command once the first one has finished.
TEST(U6AppTest, SecondChangeWhilePendingIsSentAfterTheResult) {
  U6App test;
  Build(&test);
  ASSERT_TRUE(Start(&test));
  auto& record = test.harness.record;
  const CaptureLog log;
  record.ports[0].settings.cool = 2400;
  ASSERT_TRUE(Until(&test, [&test] { return Commands(&test) == 1; }));
  record.ports[0].settings.cool = 2300;  // the user changes it again, s77-1 still waits
  Idle(&test.harness, test.app.get(), 20);
  EXPECT_EQ(Commands(&test), 1);
  test.harness.server->Send(
      StateUpdate("test-ac-a", R"("power":true,"mode":"cool","target_temperature":24)") +
      Result("s77-1", "confirmed"));
  ASSERT_TRUE(Until(&test, [&test] { return Commands(&test) == 2; }));
  EXPECT_TRUE(test.harness.server->Received(R"("changes":{"target_temperature":23.0})"));
  EXPECT_EQ(record.ports[0].settings.cool, 2300);
  EXPECT_EQ(log.Lines("INFO", "channel changed again while a command was pending"), 1);
}

TEST(U6AppTest, SecondChangeWhilePendingIsSentAfterATimeout) {
  U6App test;
  Build(&test);
  ASSERT_TRUE(Start(&test));
  auto& record = test.harness.record;
  record.ports[0].settings.cool = 2400;
  ASSERT_TRUE(Until(&test, [&test] { return Commands(&test) == 1; }));
  record.ports[0].settings.cool = 2600;
  ASSERT_TRUE(Until(&test, [&test] { return Commands(&test) == 2; }));  // after 0.5 s + 2 s
  EXPECT_TRUE(test.harness.server->Received(R"("changes":{"target_temperature":26.0})"));
  EXPECT_EQ(record.ports[0].settings.cool, 2600);
}

TEST(U6AppTest, SecondChangeOfAnExtraChannelWhilePendingIsSent) {
  U6App test;
  Build(&test);
  ASSERT_TRUE(Start(&test));
  auto& record = test.harness.record;
  record.extras[2].value = ExtraValue(std::string("mid"));
  ASSERT_TRUE(Until(&test, [&test] { return Commands(&test) == 1; }));
  record.extras[2].value = ExtraValue(std::string("high"));
  Idle(&test.harness, test.app.get(), 20);
  test.harness.server->Send(StateUpdate("test-ac-a",
                                        R"("power":true,"mode":"cool","target_temperature":22,)"
                                        R"("fan_speed":"mid")") +
                            Result("s77-1", "confirmed"));
  ASSERT_TRUE(Until(&test, [&test] { return Commands(&test) == 2; }));
  EXPECT_TRUE(test.harness.server->Received(R"("changes":{"fan_speed":"high"})"));
  EXPECT_EQ(std::get<std::string>(*record.extras[2].value), "high");
}

// T9, BR3.2-BR3.4: in schedule mode the program becomes one command (source schedule);
// a remote control change is restored at once, then not again within 60 s.
TEST(U6AppTest, ScheduleProgramAndRestore) {
  U6App test;
  Build(&test);
  auto& record = test.harness.record;
  record.ports[0].schedule = true;  // the library keeps a running schedule
  record.ports[0].settings = HvacSettings{SUPLA_HVAC_MODE_HEAT, 2000, kNoSetpoint};
  ASSERT_TRUE(Start(&test));
  ASSERT_TRUE(Until(&test, [&test] { return Commands(&test) == 1; }));
  EXPECT_TRUE(test.harness.server->Received(
      R"("changes":{"mode":"heat","power":true,"target_temperature":20.0})"));
  test.harness.server->Send(
      Result("s77-1", "confirmed", R"("power":true,"mode":"heat","target_temperature":20)"));
  Idle(&test.harness, test.app.get(), 20);
  EXPECT_EQ(Commands(&test), 1);
  test.harness.server->Send(
      StateUpdate("test-ac-a", R"("power":true,"mode":"cool","target_temperature":25)"));
  ASSERT_TRUE(Until(&test, [&test] { return Commands(&test) == 2; }));
  test.harness.server->Send(
      Result("s77-2", "confirmed", R"("power":true,"mode":"cool","target_temperature":25)"));
  Idle(&test.harness, test.app.get(), 300);  // 3 s: still the same remote control change
  EXPECT_EQ(Commands(&test), 2);
  EXPECT_EQ(CountLines(test.harness.server.get(), "s77-2"), 1);
}

// T19: dry in schedule mode gives no restore; a program change to OFF is one
// {power: false}; a change to a program with HEAT is none.
TEST(U6AppTest, ShadowOffInScheduleModeOnlyProgramOffIsSent) {
  U6App test;
  Build(&test);
  auto& record = test.harness.record;
  record.ports[0].schedule = true;
  record.ports[0].program = ProgramPoint{1, SUPLA_HVAC_MODE_COOL};
  record.ports[0].settings = HvacSettings{SUPLA_HVAC_MODE_COOL, kNoSetpoint, 2200};
  ASSERT_TRUE(Start(&test));
  test.harness.server->Send(
      StateUpdate("test-ac-a", R"("power":true,"mode":"dry","target_temperature":22)"));
  Idle(&test.harness, test.app.get(), 300);
  record.ports[0].program = ProgramPoint{2, SUPLA_HVAC_MODE_HEAT};
  record.ports[0].settings = HvacSettings{SUPLA_HVAC_MODE_HEAT, 2000, kNoSetpoint};
  Idle(&test.harness, test.app.get(), 300);
  EXPECT_EQ(Commands(&test), 0);
  record.ports[0].program = ProgramPoint{3, SUPLA_HVAC_MODE_OFF};
  record.ports[0].settings = HvacSettings{SUPLA_HVAC_MODE_OFF, 2000, kNoSetpoint};
  ASSERT_TRUE(Until(&test, [&test] { return Commands(&test) == 1; }));
  EXPECT_TRUE(test.harness.server->Received(R"("changes":{"power":false})"));
  Idle(&test.harness, test.app.get(), 300);
  EXPECT_EQ(Commands(&test), 1);
}

// T10, BR1.3: device_added after StartCloud opens a 5 s window that is not extended;
// then channel_set_changed and exit code 3, once for a series.
TEST(U6AppTest, NewDeviceGivesExitCode3AfterTheWindow) {
  U6App test;
  Build(&test);
  ASSERT_TRUE(Start(&test));
  test.harness.record.status = 17;
  ASSERT_TRUE(Until(&test, [&test] { return test.app->Status().registration == "registered"; }));
  const CaptureLog log;
  const std::uint64_t first = test.harness.now;
  for (int index = 0; index < 5; ++index) {
    test.harness.server->Send(
        DeviceAdded(DeviceJson("test-ac-n" + std::to_string(index), 48 + 16 * index, 16, 4 + index,
                               "", "", R"("power":false)")));
    Idle(&test.harness, test.app.get(), 80);  // 0.8 s apart: all inside the window
  }
  ASSERT_TRUE(Until(
      &test, [&test] { return test.app->ExitCode().has_value(); }, 200));
  EXPECT_EQ(*test.app->ExitCode(), kExitChannelSetChanged);
  EXPECT_GE(test.harness.now - first, 5000U);
  EXPECT_LE(test.harness.now - first, 5100U);
  EXPECT_EQ(log.Lines("INFO", "channel set changed, restarting"), 1);
  EXPECT_TRUE(test.harness.server->Received(R"("last_error":"channel_set_changed")"));
  test.app->Shutdown();
  EXPECT_EQ(test.harness.record.shutdowns, 1);
}

// A server without protocol 30: one switch to the legacy version, then a normal
// registration; the version error of the first attempt is not reported.
TEST(U6AppTest, VersionErrorSwitchesToTheLegacyProtocolOnce) {
  U6App test;
  Build(&test);
  ASSERT_TRUE(Start(&test));
  const CaptureLog log;
  test.harness.record.status = 24;
  ASSERT_TRUE(Until(&test, [&test] { return test.harness.record.legacy_requests == 1; }));
  EXPECT_EQ(test.app->Status().registration, "pending");
  EXPECT_FALSE(test.harness.server->Received("status_24"));
  test.harness.record.status = 17;
  ASSERT_TRUE(Until(&test, [&test] { return test.app->Status().registration == "registered"; }));
  EXPECT_EQ(log.Lines("WARNING", "refused protocol 30"), 1);
  // A server that refuses the legacy version too: a visible error, no second switch.
  test.harness.record.status = 24;
  ASSERT_TRUE(Until(&test, [&test] { return test.app->Status().last_error == "status_24"; }));
  EXPECT_EQ(test.harness.record.legacy_requests, 1);
}

// BR1.3: while SUPLA Cloud rejected the gateway a new device gives no restart.
TEST(U6AppTest, NoRestartWhileRejected) {
  U6App test;
  Build(&test);
  ASSERT_TRUE(Start(&test));
  test.harness.record.status = 31;
  ASSERT_TRUE(Until(&test, [&test] { return IsRejected(test.app->Status()); }));
  test.harness.server->Send(
      DeviceAdded(DeviceJson("test-ac-n", 48, 16, 4, "", "", R"("power":false)")));
  Idle(&test.harness, test.app.get(), 700);
  EXPECT_FALSE(test.app->ExitCode().has_value());
  EXPECT_FALSE(test.app->ChannelSetChangePending());
}

// T11, BR5.2: the marker is written before rejected_* is reported; the next start with
// the marker never begins and reports rejected_* after welcome.
TEST(U6AppTest, RejectionWritesTheMarkerAndTheNextStartStaysOffline) {
  U6App test;
  Build(&test);
  ASSERT_TRUE(Start(&test));
  const std::string supla_dir = SuplaDirectory(test.harness.data_dir);
  test.harness.record.status = 25;
  ASSERT_TRUE(Until(&test, [&test] { return IsRejected(test.app->Status()); }));
  const MarkerProbe probe = RejectionMarker(&DefaultFileSystem(), supla_dir).Probe();
  EXPECT_EQ(probe.state, MarkerState::kRejected);
  EXPECT_EQ(probe.reason, RejectionReason::kDeviceRemoved);
  test.app->Stop();

  Harness again;
  again.data_dir = test.harness.data_dir;
  again.config = test.harness.config;
  again.config.bridge_socket = again.data_dir + "/bridge2.sock";
  again.server = std::make_unique<testing::TestServer>(again.config.bridge_socket);
  ChannelRegistry registry(&DefaultFileSystem(), supla_dir);
  AppContext context;
  context.startup = GuardResult(again.data_dir, &registry);
  ASSERT_EQ(context.startup->outcome, StartupOutcome::kRejected);
  auto app = MakeApp(&again, context);
  ASSERT_TRUE(Connect(&again, app.get(), ThreeDevices(), Welcome(0.5, 600)));
  ASSERT_TRUE(RunUntil(&again, app.get(), [&again] {
    return again.server->Received(R"("registration":"rejected_device_removed")");
  }));
  Idle(&again, app.get(), 20);
  EXPECT_EQ(again.record.begins, 0);
}

// Exit code 4: blocked by StartupGuard, the code goes out after welcome; nothing is
// created, begun or saved.
TEST(U6AppTest, BlockedStartReportsTheCodeAndEndsWith4) {
  Harness harness;
  Prepare(&harness, true);
  const std::string supla_dir = SuplaDirectory(harness.data_dir);
  ASSERT_EQ(EnsurePrivateDirectory(DefaultFileSystem(), supla_dir), 0);
  testing::WriteText(JoinPath(supla_dir, state_file::kResetJournal), "{}");
  ChannelRegistry registry(&DefaultFileSystem(), supla_dir);
  AppContext context;
  context.startup = GuardResult(harness.data_dir, &registry);
  ASSERT_EQ(context.startup->outcome, StartupOutcome::kBlocked);
  auto app = MakeApp(&harness, context);
  ASSERT_TRUE(
      RunUntil(&harness, app.get(), [&harness] { return harness.server->Received("hello"); }));
  harness.server->Send(Welcome() + testing::Snapshot());
  ASSERT_TRUE(RunUntil(&harness, app.get(), [&app] { return app->ExitCode().has_value(); }));
  EXPECT_EQ(*app->ExitCode(), kExitBlocked);
  EXPECT_TRUE(harness.server->Received(R"("last_error":"reset_in_progress")"));
  EXPECT_FALSE(app->ChannelsCreated());
  app->Shutdown();
  EXPECT_EQ(harness.record.shutdowns, 0);
  EXPECT_EQ(harness.record.begins, 0);
  // Without welcome the process still ends with 4 after 10 s.
  Harness silent;
  Prepare(&silent, true);
  silent.server.reset();
  AppContext blocked = context;
  auto lonely = MakeApp(&silent, blocked);
  for (int step = 0; step < 1001 && !lonely->ExitCode(); ++step) {
    silent.now += 10;
    lonely->Iterate(silent.now);
  }
  EXPECT_EQ(lonely->ExitCode(), kExitBlocked);
}

// Decision A: as main() does, the guard may create an identity only with SUPLA_EMAIL
// and SUPLA_SERVER; without them no identity file exists and nothing connects.
TEST(U6AppTest, WithoutSuplaCloudSettingsNoIdentityAndNoConnection) {
  Harness harness;
  Prepare(&harness, false);
  ChannelRegistry registry(&DefaultFileSystem(), SuplaDirectory(harness.data_dir));
  AppContext context;
  const bool configured = !harness.config.email.empty() && !harness.config.server.empty();
  context.startup =
      StartupGuard(&DefaultFileSystem(), harness.data_dir, configured).Check(&registry);
  context.registry = &registry;
  ASSERT_EQ(context.startup->outcome, StartupOutcome::kReady);
  auto app = MakeApp(&harness, context);
  ASSERT_TRUE(Connect(&harness, app.get(), ThreeDevices(), Welcome(0.5, 600)));
  ASSERT_TRUE(RunUntil(&harness, app.get(), [&harness] {
    return harness.server->Received("not_configured: SUPLA_EMAIL,SUPLA_SERVER");
  }));
  EXPECT_EQ(harness.record.begins, 0);
  EXPECT_FALSE(testing::PathExists(JoinPath(SuplaDirectory(harness.data_dir), "identity")));
}

// A configured process whose guard created no identity does not begin either.
TEST(U6AppTest, ConfiguredProcessWithoutIdentityDoesNotBegin) {
  Harness configured_harness;
  Prepare(&configured_harness, true);
  ChannelRegistry empty(&DefaultFileSystem(), SuplaDirectory(configured_harness.data_dir));
  AppContext missing;
  missing.startup =
      StartupGuard(&DefaultFileSystem(), configured_harness.data_dir, false).Check(&empty);
  missing.registry = &empty;
  ASSERT_FALSE(missing.startup->identity_present);
  auto lonely = MakeApp(&configured_harness, missing);
  ASSERT_TRUE(Connect(&configured_harness, lonely.get(), ThreeDevices(), Welcome(0.5, 600)));
  ASSERT_TRUE(RunUntil(&configured_harness, lonely.get(), [&configured_harness] {
    return configured_harness.server->Received(R"("last_error":"identity_error")");
  }));
  EXPECT_EQ(configured_harness.record.begins, 0);
}

// T15, T16, BR5.7: registered channels missing from the snapshot are offline
// placeholders; another subdevice on a registered number is channel_conflict; the
// device that comes back on its numbers is pinned without a restart.
TEST(U6AppTest, RegistryPlaceholdersConflictsAndPinning) {
  U6App first;
  Build(&first);
  ASSERT_TRUE(Start(&first));
  first.harness.record.status = 17;
  ASSERT_TRUE(Until(&first, [&first] { return first.app->Status().registration == "registered"; }));
  first.app->Stop();
  ASSERT_EQ(first.registry.Load().status, RegistryStatus::kLoaded);
  EXPECT_EQ(first.registry.Channels().size(), 10U);

  Harness harness;
  Prepare(&harness, true);
  harness.data_dir = first.harness.data_dir;
  harness.config.data_dir = harness.data_dir;
  ChannelRegistry registry(&DefaultFileSystem(), SuplaDirectory(harness.data_dir));
  AppContext context;
  context.startup = GuardResult(harness.data_dir, &registry);
  context.registry = &registry;
  auto app = MakeApp(&harness, context);
  // test-ac-a is gone, test-ac-b came back on the range of test-ac-c with another
  // subdevice (conflict on 32 and 33).
  const CaptureLog log;
  const std::string moved = DeviceJson("test-ac-b", 32, 2, 2, "", "", R"("power":false)");
  ASSERT_TRUE(Connect(&harness, app.get(), SnapshotOf({moved}), Welcome(0.5, 600)));
  EXPECT_EQ(log.Lines("ERROR", "channel_conflict: channel 32"), 1);
  EXPECT_EQ(harness.record.ports.count(32), 1U);  // the registered channel (offline)
  EXPECT_FALSE(harness.record.ports[32].online);
  EXPECT_EQ(harness.record.ports[32].subdevice_id, 3);
  EXPECT_FALSE(harness.record.ports[0].online);  // test-ac-a placeholder
  EXPECT_EQ(harness.record.extras[2].spec.kind, "level");
  ASSERT_TRUE(RunUntil(&harness, app.get(), [&harness] {
    return harness.server->Received(R"("last_error":"channel_conflict")");
  }));
  // test-ac-a comes back with the same numbers, types and subdevice: pinned, no restart.
  const std::size_t placeholders = app->PlaceholderCount();
  harness.server->Send(DeviceAdded(DeviceJson("test-ac-a", 0, 16, 1, testing::kFullCapabilities,
                                              testing::kFullExtras, testing::kFullState)));
  ASSERT_TRUE(RunUntil(&harness, app.get(), [&harness] { return harness.record.ports[0].online; }));
  EXPECT_EQ(app->PlaceholderCount(), placeholders - 5);
  EXPECT_EQ(std::get<std::string>(*harness.record.extras[2].value), "low");
  Idle(&harness, app.get(), 600);
  EXPECT_FALSE(app->ExitCode().has_value());
  EXPECT_FALSE(app->ChannelSetChangePending());
}

// T13, BR5.3: the GUID, AUTHKEY and e-mail never reach a bridge line or a log line.
TEST(U6AppTest, NoIdentityInBridgeLinesOrLogs) {
  const CaptureLog log;
  U6App test;
  Build(&test);
  ASSERT_TRUE(Start(&test));
  test.harness.record.status = 17;
  ASSERT_TRUE(Until(&test, [&test] { return test.app->Status().registration == "registered"; }));
  test.harness.record.ports[0].settings.cool = 2500;
  ASSERT_TRUE(Until(&test, [&test] { return Commands(&test) == 1; }));
  const auto identity = IdentityStore(test.harness.data_dir).LoadOrCreate().identity;
  const std::string guid = ToHex(identity.guid);
  const std::string authkey = ToHex(identity.authkey);
  Log(Level::kWarning, "test", "guid " + guid + " authkey " + authkey);
  for (const auto& secret : {guid, authkey, std::string("author@example.invalid")}) {
    EXPECT_FALSE(test.harness.server->Received(secret));
    EXPECT_EQ(log.Text().find(secret), std::string::npos);
  }
  EXPECT_EQ(log.Lines("guid [REDACTED] authkey [REDACTED]"), 1);
  for (const auto& code : LastErrorCodes()) {
    EXPECT_EQ(code.find(guid), std::string::npos);
  }
}

}  // namespace
}  // namespace gateway
