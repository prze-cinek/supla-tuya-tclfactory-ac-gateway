// SPDX-License-Identifier: MIT
// U6 plan Step 4: GatewayHvac and the state mapping of U6 (BR2.1-BR2.4, BR2.7, BR3.3,
// BR3.8; PD-U6-4): function HEAT_COOL, set points t +- d/2 rounded to step, dry and
// fan shown as OFF, an unknown mode kept, "apply" without applyNewRuntimeSettings
// in schedule mode, the program point only with a ready clock.

#include <gtest/gtest.h>
#include <supla-common/proto.h>

#include <map>
#include <optional>
#include <string>
#include <utility>
#include <variant>

#include "channel_adapters.h"
#include "hvac_channel.h"

namespace gateway {
namespace {

HvacState State(std::optional<bool> power, std::optional<std::string> mode,
                std::optional<double> target) {
  HvacState state;
  state.power = power;
  state.mode = std::move(mode);
  state.target_temperature = target;
  return state;
}

SetpointRules Rules(double minimum, double maximum, double step) {
  SetpointRules rules;
  rules.minimum = minimum;
  rules.maximum = maximum;
  rules.step = step;
  return rules;
}

const HvacSettings kOff{SUPLA_HVAC_MODE_OFF, kNoSetpoint, kNoSetpoint};

// BR2.3: one set point t; HEAT_COOL shows heat t - d/2 and cool t + d/2.
TEST(U6HvacMapping, HeatCoolShowsTwoSetpointsAroundTheTarget) {
  const auto settings = SettingsFromState(State(true, "auto", 22), kOff, Rules(16, 31, 1));
  EXPECT_EQ(settings, (HvacSettings{SUPLA_HVAC_MODE_HEAT_COOL, 2100, 2300}));
  EXPECT_EQ(ViewFromSettings(settings, State(true, "auto", 22)).target_temperature, 22.0);
  const auto halves = SettingsFromState(State(true, "auto", 22.3), kOff, Rules(16, 31, 0.5));
  EXPECT_EQ(halves, (HvacSettings{SUPLA_HVAC_MODE_HEAT_COOL, 2150, 2350}));
  // At the ends of the range both set points stay in it.
  EXPECT_EQ(SettingsFromState(State(true, "auto", 16), kOff, Rules(16, 31, 1)),
            (HvacSettings{SUPLA_HVAC_MODE_HEAT_COOL, 1600, 1800}));
  EXPECT_EQ(SettingsFromState(State(true, "auto", 31), kOff, Rules(16, 31, 1)),
            (HvacSettings{SUPLA_HVAC_MODE_HEAT_COOL, 2900, 3100}));
  // The mean of the two set points is the target_temperature of a change.
  const HvacSettings moved{SUPLA_HVAC_MODE_HEAT_COOL, 2000, 2400};
  EXPECT_EQ(ViewFromSettings(moved, State(true, "auto", 22)).target_temperature, 22.0);
  const HvacSettings warmer{SUPLA_HVAC_MODE_HEAT_COOL, 2200, 2400};
  EXPECT_EQ(ViewFromSettings(warmer, State(true, "auto", 22)).target_temperature, 23.0);
}

TEST(U6HvacMapping, ProgramsAreMovedIntoTheRange) {
  const auto moved = [](int mode, std::int16_t heat, std::int16_t cool) {
    TWeeklyScheduleProgram program = {static_cast<unsigned char>(mode), {heat}, {cool}};
    KeepInRange(&program, 1600, 3100);
    // NOLINTNEXTLINE(cppcoreguidelines-pro-type-union-access)
    return HvacSettings{mode, program.SetpointTemperatureHeat, program.SetpointTemperatureCool};
  };
  EXPECT_EQ(moved(SUPLA_HVAC_MODE_HEAT, 500, 0), (HvacSettings{SUPLA_HVAC_MODE_HEAT, 1600, 0}));
  EXPECT_EQ(moved(SUPLA_HVAC_MODE_COOL, 0, 3500), (HvacSettings{SUPLA_HVAC_MODE_COOL, 0, 3100}));
  EXPECT_EQ(moved(SUPLA_HVAC_MODE_HEAT_COOL, 1000, 1700),
            (HvacSettings{SUPLA_HVAC_MODE_HEAT_COOL, 1600, 1800}));
  EXPECT_EQ(moved(SUPLA_HVAC_MODE_HEAT_COOL, 3050, 3800),
            (HvacSettings{SUPLA_HVAC_MODE_HEAT_COOL, 2900, 3100}));
  EXPECT_EQ(moved(SUPLA_HVAC_MODE_NOT_SET, 0, 0), (HvacSettings{SUPLA_HVAC_MODE_NOT_SET, 0, 0}));
}

TEST(U6HvacMapping, TargetIsRoundedToStepAndKeptInRange) {
  EXPECT_DOUBLE_EQ(NormalizeTarget(22.3, Rules(16, 31, 0.5)), 22.5);
  EXPECT_DOUBLE_EQ(NormalizeTarget(22.2, Rules(16, 31, 0.5)), 22.0);
  EXPECT_DOUBLE_EQ(NormalizeTarget(12.0, Rules(16, 31, 1)), 16.0);
  EXPECT_DOUBLE_EQ(NormalizeTarget(35.0, Rules(16, 31, 1)), 31.0);
  // Whole-degree units (step 1): a half degree from SUPLA never reaches the core.
  EXPECT_DOUBLE_EQ(NormalizeTarget(23.5, Rules(16, 31, 1)), 24.0);
  EXPECT_DOUBLE_EQ(NormalizeTarget(23.4, Rules(16, 31, 1)), 23.0);
  EXPECT_DOUBLE_EQ(NormalizeTarget(22.75, Rules(16, 31, 1)), 23.0);
  EXPECT_DOUBLE_EQ(NormalizeTarget(22.37, SetpointRules{}), 22.37);
  std::map<std::string, Capability> capabilities;
  capabilities["target_temperature"].access = "writable";
  capabilities["target_temperature"].minimum = 17;
  capabilities["target_temperature"].step = 0.5;
  const SetpointRules rules = RulesFrom(capabilities);
  EXPECT_EQ(rules.minimum, 17.0);
  EXPECT_EQ(rules.step, 0.5);
  EXPECT_FALSE(rules.maximum.has_value());
}

// T4, decision 1B: a confirmed dry shows OFF and keeps the set point of the last mode.
TEST(U6HvacMapping, DryAndFanAreShownAsOff) {
  const HvacSettings cooling{SUPLA_HVAC_MODE_COOL, kNoSetpoint, 2200};
  EXPECT_EQ(SettingsFromState(State(true, "dry", 24), cooling),
            (HvacSettings{SUPLA_HVAC_MODE_OFF, kNoSetpoint, 2400}));
  EXPECT_EQ(SettingsFromState(State(true, "fan", std::nullopt), cooling).mode, SUPLA_HVAC_MODE_OFF);
  // Back to a mode SUPLA can show.
  const auto off = SettingsFromState(State(true, "fan", std::nullopt), cooling);
  EXPECT_EQ(SettingsFromState(State(true, "heat", 20), off).mode, SUPLA_HVAC_MODE_HEAT);
}

// BR2.4: an unknown confirmed mode keeps the last known one.
TEST(U6HvacMapping, UnknownModeKeepsTheLastMode) {
  const HvacSettings heating{SUPLA_HVAC_MODE_HEAT, 2000, kNoSetpoint};
  EXPECT_EQ(SettingsFromState(State(true, "turbo", 21), heating),
            (HvacSettings{SUPLA_HVAC_MODE_HEAT, 2100, kNoSetpoint}));
  EXPECT_EQ(SettingsFromState(State(false, "turbo", std::nullopt), heating).mode,
            SUPLA_HVAC_MODE_OFF);
}

TEST(U6HvacMapping, KeepWritableKeepsWritableExtraFunctions) {
  std::map<std::string, Capability> capabilities;
  capabilities["fan_speed"].access = "writable";
  capabilities["features.fresh"].access = "read_only";
  HvacState changes;
  changes.extras["fan_speed"] = std::string("high");
  changes.extras["features.fresh"] = true;
  const HvacState kept = KeepWritable(changes, capabilities);
  ASSERT_EQ(kept.extras.size(), 1U);
  EXPECT_EQ(std::get<std::string>(kept.extras.at("fan_speed")), "high");
}

// BR2.1: the real channel gets the function HVAC_THERMOSTAT_HEAT_COOL (the registry kind).
TEST(U6GatewayHvacTest, FunctionIsHeatCoolAndShowsBothSetpoints) {
  GatewayHvac hvac(20, 2, kNoThermometer);
  hvac.onInit();
  EXPECT_EQ(hvac.getChannel()->getDefaultFunction(), HvacChannelKind().function);
  EXPECT_EQ(hvac.getChannel()->getChannelType(), HvacChannelKind().type);
  hvac.Apply(SettingsFromState(State(true, "auto", 22), hvac.Read(), Rules(16, 31, 1)));
  EXPECT_EQ(hvac.Read(), (HvacSettings{SUPLA_HVAC_MODE_HEAT_COOL, 2100, 2300}));
  hvac.Apply(SettingsFromState(State(true, "cool", 24), hvac.Read()));
  EXPECT_EQ(hvac.Read().mode, SUPLA_HVAC_MODE_COOL);
  EXPECT_EQ(hvac.Read().cool, 2400);
  EXPECT_FALSE(hvac.ScheduleEnabled());
  EXPECT_FALSE(hvac.CurrentProgram().has_value());
}

// BR3.3, PD-U6-4: in schedule mode "apply" leaves the channel alone, so the
// schedule stays on (applyNewRuntimeSettings(OFF) would switch it off).
TEST(U6GatewayHvacTest, ApplyInScheduleModeKeepsTheSchedule) {
  GatewayHvac hvac(24, 3, kNoThermometer);
  hvac.onInit();
  hvac.Apply(SettingsFromState(State(true, "cool", 22), hvac.Read()));
  const HvacSettings program = hvac.Read();
  hvac.getChannel()->setHvacFlagWeeklySchedule(true);
  ASSERT_TRUE(hvac.ScheduleEnabled());
  hvac.Apply(SettingsFromState(State(true, "dry", 26), program));
  EXPECT_TRUE(hvac.isWeeklyScheduleEnabled());
  EXPECT_EQ(hvac.Read(), program);
  // Without a ready clock the program point is not known yet (no command from it).
  EXPECT_FALSE(hvac.CurrentProgram().has_value());
  // Manual mode again: the shown OFF of a confirmed dry is applied.
  hvac.getChannel()->setHvacFlagWeeklySchedule(false);
  hvac.Apply(SettingsFromState(State(true, "dry", 26), program));
  EXPECT_EQ(hvac.Read().mode, SUPLA_HVAC_MODE_OFF);
}

}  // namespace
}  // namespace gateway
