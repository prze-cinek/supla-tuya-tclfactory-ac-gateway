// SPDX-License-Identifier: MIT
// A restart of the SUPLA process while the air conditioner runs: GatewayApp with the
// real GatewayHvac in the production order (channels, confirmed state, then onLoadConfig
// and onInit in Begin). The restart sends no command and keeps the weekly schedule on.

#include <SuplaDevice.h>
#include <gtest/gtest.h>
#include <linux_clock.h>
#include <supla-common/proto.h>

#include <cstring>
#include <memory>
#include <optional>
#include <string>

#include "app.h"
#include "fake_platform.h"
#include "gateway_config.h"
#include "hvac_channel.h"
#include "state_files.h"
#include "test_server.h"
#include "u6_app_support.h"

namespace gateway {
namespace {

using testing::Connect;
using testing::CountLines;
using testing::DeviceJson;
using testing::FakePlatform;
using testing::Harness;
using testing::MakeTempDir;
using testing::PlatformRecord;
using testing::Prepare;
using testing::RunUntil;
using testing::SnapshotOf;
using testing::Welcome;

// Hands the calls of GatewayApp to a channel the test also reaches.
class PortProxy : public HvacPort {
 public:
  explicit PortProxy(GatewayHvac* hvac) : hvac_(hvac) {}
  void Apply(const HvacSettings& settings) override { hvac_->Apply(settings); }
  HvacSettings Read() override { return hvac_->Read(); }
  void SetOnline(bool online) override { hvac_->SetOnline(online); }
  void SetCaption(const std::string& caption) override { hvac_->SetCaption(caption); }
  void SetRange(const SetpointRules& rules) override { hvac_->SetRange(rules); }
  bool ScheduleEnabled() override { return hvac_->ScheduleEnabled(); }
  std::optional<ProgramPoint> CurrentProgram() override { return hvac_->CurrentProgram(); }
  std::optional<ScheduleView> Schedule() override { return hvac_->Schedule(); }

 private:
  GatewayHvac* hvac_;
};

// Real HVAC and thermometer channels; Begin and Iterate do for them what
// SuplaDevice.begin() and iterate() do, without a network.
class RealHvacPlatform : public FakePlatform {
 public:
  explicit RealHvacPlatform(PlatformRecord* record) : FakePlatform(record), record_(record) {}
  std::unique_ptr<HvacPort> CreateHvac(int channel_number, std::uint8_t subdevice_id,
                                       int main_thermometer_channel) override {
    hvac_ = std::make_unique<GatewayHvac>(channel_number, subdevice_id, main_thermometer_channel);
    return std::make_unique<PortProxy>(hvac_.get());
  }
  std::unique_ptr<ThermometerPort> CreateThermometer(int channel_number,
                                                     std::uint8_t subdevice_id) override {
    return std::make_unique<GatewayThermometer>(channel_number, subdevice_id);
  }
  bool Begin(const Identity& identity, const std::string& server,
             const std::string& email) override {
    hvac_->onLoadConfig(&SuplaDevice);
    hvac_->onInit();
    return FakePlatform::Begin(identity, server, email);
  }
  void Iterate() override {
    if (hvac_ && record_->began) {
      hvac_->iterateAlways();
    }
    FakePlatform::Iterate();
  }
  [[nodiscard]] GatewayHvac& Hvac() const { return *hvac_; }

 private:
  std::unique_ptr<GatewayHvac> hvac_;
  PlatformRecord* record_;
};

constexpr const char* kCapabilities =
    R"("power":{"access":"writable","type":"boolean"},)"
    R"("mode":{"access":"writable","type":"enum","values":["cool","heat","auto"]},)"
    R"("target_temperature":{"access":"writable","type":"integer","minimum":16,"maximum":31,"step":1})";

constexpr const char* kNoRange =
    R"("power":{"access":"writable","type":"boolean"},)"
    R"("mode":{"access":"writable","type":"enum","values":["cool","heat","auto"]},)"
    R"("target_temperature":{"access":"writable","type":"integer","step":1})";

// One start of the SUPLA process on the data directory of `config_dir`.
class SuplaProcess {
 public:
  explicit SuplaProcess(const std::string& config_dir, const char* capabilities = kCapabilities)
      : capabilities_(capabilities) {
    Prepare(&harness_, true);
    Identity identity;
    identity.guid.fill(1);
    identity.authkey.fill(2);
    config_ = std::make_unique<GatewayConfig>(&DefaultFileSystem(), config_dir, identity,
                                              ConfigFixedValues{"a@example.invalid", "svr"});
    config_->init();
    app_ =
        std::make_unique<GatewayApp>(harness_.config, &platform_, 77, BridgeClientOptions{10, 20});
  }
  bool Start(const std::string& state) {
    return Connect(&harness_, app_.get(),
                   SnapshotOf({DeviceJson("test-ac-a", 0, 16, 1, capabilities_, "", state)}),
                   Welcome(0.5, 600));
  }
  void Run(int steps) {
    RunUntil(
        &harness_, app_.get(), [] { return false; }, steps);
  }
  [[nodiscard]] int Commands() const {
    return CountLines(harness_.server.get(), R"("type":"command")");
  }
  // The core confirms the n-th command with this state, then reports it once more.
  void Confirm(int number, const std::string& state) {
    harness_.server->Send(testing::Result("s77-" + std::to_string(number), "confirmed", state) +
                          testing::StateUpdate("test-ac-a", state));
    Run(10);
  }
  void Report(const std::string& state) {
    harness_.server->Send(testing::StateUpdate("test-ac-a", state));
    Run(10);
  }
  // Real time: the library looks at a countdown once a second, 5 s after a change.
  bool RunUntilCommands(int count) {
    return RunUntil(
        &harness_, app_.get(), [this, count] { return Commands() == count; }, 15000);
  }
  [[nodiscard]] bool Sent(const std::string& fragment) const {
    return harness_.server->Received(fragment);
  }
  bool Save() { return config_->commit(); }
  [[nodiscard]] GatewayHvac& Hvac() const { return platform_.Hvac(); }

 private:
  const char* capabilities_;
  Harness harness_;
  RealHvacPlatform platform_{&harness_.record};
  std::unique_ptr<GatewayConfig> config_;
  std::unique_ptr<GatewayApp> app_;
};

// The whole week is program 1: COOL, 22 C.
void SetScheduleFromCloud(GatewayHvac* hvac, std::int16_t cool = 2200) {
  TSD_ChannelConfig config = {};
  config.Func = SUPLA_CHANNELFNC_HVAC_THERMOSTAT_HEAT_COOL;
  config.ConfigType = SUPLA_CONFIG_TYPE_WEEKLY_SCHEDULE;
  config.ConfigSize = sizeof(TChannelConfig_WeeklySchedule);
  TChannelConfig_WeeklySchedule week = {};
  week.Program[0].Mode = SUPLA_HVAC_MODE_COOL;
  // NOLINTNEXTLINE(cppcoreguidelines-pro-type-union-access)
  week.Program[0].SetpointTemperatureCool = cool;
  std::memset(&week.Quarters, 0x11, sizeof(week.Quarters));
  std::memcpy(&config.Config, &week, sizeof(week));
  hvac->handleWeeklySchedule(&config, false, false);
}

void SetModeFromCloud(GatewayHvac* hvac, int mode, std::int16_t cool = 0, int duration_s = 0) {
  TSD_SuplaChannelNewValue command = {};
  // DurationSec is a member of a union in the SUPLA protocol structure.
  command.DurationSec = duration_s;  // NOLINT(cppcoreguidelines-pro-type-union-access)
  THVACValue value = {};
  value.Mode = static_cast<unsigned char>(mode);
  if (cool != 0) {
    value.SetpointTemperatureCool = cool;
    value.Flags = SUPLA_HVAC_VALUE_FLAG_SETPOINT_TEMP_COOL_SET;
  }
  std::memcpy(&command.value, &value, sizeof(value));
  hvac->handleNewValueFromServer(&command);
}

struct Running {
  const char* state;
  HvacSettings shown;
};

class HvacRestartTest : public ::testing::TestWithParam<Running> {};

void ExpectSilentStart(const std::string& config_dir, const Running& running) {
  SuplaProcess process(config_dir);
  ASSERT_TRUE(process.Start(running.state));
  process.Run(60);
  EXPECT_EQ(process.Commands(), 0);
  const HvacSettings shown = process.Hvac().Read();
  EXPECT_EQ(shown.mode, running.shown.mode);
  if (shown.mode == SUPLA_HVAC_MODE_COOL) {
    EXPECT_EQ(shown.cool, running.shown.cool);
  }
  EXPECT_TRUE(process.Save());
}

TEST_P(HvacRestartTest, StartSendsNoCommandToTheAirConditioner) {
  const std::string config_dir = MakeTempDir();
  ExpectSilentStart(config_dir, GetParam());  // an empty config.json
  ExpectSilentStart(config_dir, GetParam());  // the one the first start wrote
}

INSTANTIATE_TEST_SUITE_P(
    States, HvacRestartTest,
    ::testing::Values(Running{R"("power":true,"mode":"cool","target_temperature":24)",
                              {SUPLA_HVAC_MODE_COOL, kNoSetpoint, 2400}},
                      Running{R"("power":true,"mode":"heat","target_temperature":21)",
                              {SUPLA_HVAC_MODE_HEAT, 2100, kNoSetpoint}},
                      Running{R"("power":true,"mode":"dry","target_temperature":24)",
                              {SUPLA_HVAC_MODE_OFF, kNoSetpoint, kNoSetpoint}},
                      Running{R"("power":false,"mode":"cool","target_temperature":24)",
                              {SUPLA_HVAC_MODE_OFF, kNoSetpoint, kNoSetpoint}}));

// The user's change after the start still goes out.
TEST(HvacRestart, ChangeInSuplaAfterTheStartIsSent) {
  SuplaProcess process(MakeTempDir());
  ASSERT_TRUE(process.Start(R"("power":true,"mode":"cool","target_temperature":24)"));
  process.Run(30);
  ASSERT_EQ(process.Commands(), 0);
  SetModeFromCloud(&process.Hvac(), SUPLA_HVAC_MODE_COOL, 2000);
  process.Run(60);
  EXPECT_EQ(process.Commands(), 1);
}

constexpr const char* kFollowsProgram = R"("power":true,"mode":"cool","target_temperature":22)";

void TurnScheduleOn(const std::string& config_dir) {
  SuplaProcess process(config_dir);
  ASSERT_TRUE(process.Start(kFollowsProgram));
  SetScheduleFromCloud(&process.Hvac());
  SetModeFromCloud(&process.Hvac(), SUPLA_HVAC_MODE_CMD_WEEKLY_SCHEDULE);
  ASSERT_TRUE(process.Hvac().ScheduleEnabled());
  process.Run(5);
  ASSERT_TRUE(process.Save());
}

TEST(HvacRestart, WeeklyScheduleStaysOn) {
  const Supla::LinuxClock clock;
  const std::string config_dir = MakeTempDir();
  TurnScheduleOn(config_dir);
  SuplaProcess process(config_dir);
  ASSERT_TRUE(process.Start(kFollowsProgram));
  process.Run(60);
  EXPECT_TRUE(process.Hvac().ScheduleEnabled());
  EXPECT_EQ(process.Hvac().Read().mode, SUPLA_HVAC_MODE_COOL);
  EXPECT_EQ(process.Hvac().Read().cool, 2200);
  EXPECT_EQ(process.Commands(), 0);  // the air conditioner already follows the program
}

TEST(HvacRestart, WeeklyScheduleTurnedOffStaysOff) {
  const Supla::LinuxClock clock;
  const std::string config_dir = MakeTempDir();
  TurnScheduleOn(config_dir);
  {
    SuplaProcess process(config_dir);
    ASSERT_TRUE(process.Start(kFollowsProgram));
    SetModeFromCloud(&process.Hvac(), SUPLA_HVAC_MODE_COOL, 2200);
    ASSERT_FALSE(process.Hvac().ScheduleEnabled());
    process.Run(5);
    ASSERT_TRUE(process.Save());
  }
  SuplaProcess process(config_dir);
  ASSERT_TRUE(process.Start(kFollowsProgram));
  process.Run(5);
  EXPECT_FALSE(process.Hvac().ScheduleEnabled());
}

void ExpectRange(const GatewayHvac& hvac, int minimum, int maximum) {
  EXPECT_EQ(hvac.getTemperatureRoomMin(), minimum);
  EXPECT_EQ(hvac.getTemperatureRoomMax(), maximum);
}

// The app offers the range of the profile, not the library's 5-40 C.
TEST(HvacRange, ComesFromTheProfileAlsoAfterARestart) {
  const std::string config_dir = MakeTempDir();
  for (int start = 0; start < 2; ++start) {
    SuplaProcess process(config_dir);
    ASSERT_TRUE(process.Start(kFollowsProgram));
    process.Run(5);
    ExpectRange(process.Hvac(), 1600, 3100);
    SetModeFromCloud(&process.Hvac(), SUPLA_HVAC_MODE_COOL, 1000);
    EXPECT_EQ(process.Hvac().Read().cool, 1600);
    ASSERT_TRUE(process.Save());
  }
}

// An installation from before the range: 5-40 C and a program of 10 C are stored.
TEST(HvacRange, ReplacesTheStoredOneAndKeepsTheSchedule) {
  const Supla::LinuxClock clock;
  const std::string config_dir = MakeTempDir();
  {
    SuplaProcess old(config_dir, kNoRange);
    ASSERT_TRUE(old.Start(kFollowsProgram));
    ExpectRange(old.Hvac(), 500, 4000);
    SetScheduleFromCloud(&old.Hvac(), 1000);
    SetModeFromCloud(&old.Hvac(), SUPLA_HVAC_MODE_CMD_WEEKLY_SCHEDULE);
    ASSERT_EQ(old.Hvac().Read().cool, 1000);
    old.Hvac().saveConfig();
    old.Run(5);
    ASSERT_TRUE(old.Save());
  }
  SuplaProcess process(config_dir);
  ASSERT_TRUE(process.Start(kFollowsProgram));
  process.Run(5);
  ExpectRange(process.Hvac(), 1600, 3100);
  EXPECT_TRUE(process.Hvac().ScheduleEnabled());
  EXPECT_EQ(process.Hvac().getProgramById(1).Mode, SUPLA_HVAC_MODE_COOL);
  EXPECT_EQ(process.Hvac().Read().cool, 1600);
}

TEST(HvacRange, AScheduleFromCloudOutsideItIsKept) {
  const Supla::LinuxClock clock;
  SuplaProcess process(MakeTempDir());
  ASSERT_TRUE(process.Start(kFollowsProgram));
  SetScheduleFromCloud(&process.Hvac(), 3500);
  SetModeFromCloud(&process.Hvac(), SUPLA_HVAC_MODE_CMD_WEEKLY_SCHEDULE);
  EXPECT_TRUE(process.Hvac().ScheduleEnabled());
  EXPECT_EQ(process.Hvac().Read().cool, 3100);
}

// A clock the test moves forward.
class ShiftedClock : public Supla::LinuxClock {
 public:
  time_t getTimeStamp() override { return LinuxClock::getTimeStamp() + shift_s; }
  int shift_s = 0;  // NOLINT(*-non-private-member-variables-in-classes)
};

constexpr const char* kOffState = R"("power":false,"mode":"cool","target_temperature":24)";
constexpr const char* kCool20 = R"("power":true,"mode":"cool","target_temperature":20)";

TEST(HvacCountdown, SurvivesTheConfirmationAndTurnsTheUnitOffAtTheEnd) {
  ShiftedClock clock;
  SuplaProcess process(MakeTempDir());
  ASSERT_TRUE(process.Start(kOffState));
  SetModeFromCloud(&process.Hvac(), SUPLA_HVAC_MODE_COOL, 2000, 3600);
  ASSERT_TRUE(process.RunUntilCommands(1));
  process.Confirm(1, kCool20);
  process.Report(kCool20);
  EXPECT_TRUE(process.Hvac().isCountdownEnabled());
  EXPECT_EQ(process.Commands(), 1);
  clock.shift_s = 3601;
  ASSERT_TRUE(process.RunUntilCommands(2));
  EXPECT_TRUE(process.Sent(R"("power":false)"));
  EXPECT_FALSE(process.Hvac().isCountdownEnabled());
}

TEST(HvacCountdown, NewTemperatureFromTheRemoteKeepsItAndAnotherModeEndsIt) {
  const ShiftedClock clock;
  SuplaProcess process(MakeTempDir());
  ASSERT_TRUE(process.Start(kOffState));
  SetModeFromCloud(&process.Hvac(), SUPLA_HVAC_MODE_COOL, 2000, 3600);
  ASSERT_TRUE(process.RunUntilCommands(1));
  process.Confirm(1, kCool20);
  process.Report(R"("power":true,"mode":"cool","target_temperature":26)");
  EXPECT_TRUE(process.Hvac().isCountdownEnabled());
  EXPECT_EQ(process.Hvac().Read().cool, 2600);
  process.Report(kOffState);
  EXPECT_FALSE(process.Hvac().isCountdownEnabled());
  EXPECT_EQ(process.Commands(), 1);
}

TEST(HvacCountdown, ReturnsToTheScheduleAlsoAfterTheRemoteOrARestart) {
  ShiftedClock clock;
  const std::string config_dir = MakeTempDir();
  TurnScheduleOn(config_dir);
  {
    SuplaProcess process(config_dir);
    ASSERT_TRUE(process.Start(kFollowsProgram));
    process.Run(5);
    SetModeFromCloud(&process.Hvac(), SUPLA_HVAC_MODE_OFF, 0, 3600);
    ASSERT_TRUE(process.RunUntilCommands(1));
    process.Confirm(1, kOffState);
    process.Report(R"("power":true,"mode":"heat","target_temperature":24)");
    ASSERT_TRUE(process.Hvac().isCountdownEnabled());
    ASSERT_FALSE(process.Hvac().ScheduleEnabled());
    ASSERT_TRUE(process.Save());
    clock.shift_s = 3601;
    ASSERT_TRUE(process.RunUntilCommands(2));  // back to the program
    EXPECT_TRUE(process.Hvac().ScheduleEnabled());
    EXPECT_EQ(process.Hvac().Read().mode, SUPLA_HVAC_MODE_COOL);
  }
  SuplaProcess process(config_dir);  // config.json saved during the countdown
  ASSERT_TRUE(process.Start(kFollowsProgram));
  process.Run(5);
  EXPECT_TRUE(process.Hvac().ScheduleEnabled());
}

}  // namespace
}  // namespace gateway
