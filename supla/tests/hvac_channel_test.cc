// SPDX-License-Identifier: MIT
// Mapping between the confirmed state and the SUPLA HVAC channel, the main
// thermometer channel, writable functions and HvacBase (ADR 0001, plan Step 26).

#include "hvac_channel.h"

#include <gtest/gtest.h>

#include <cstdint>
#include <cstring>
#include <map>
#include <optional>
#include <string>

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

TEST(HvacMapping, ModeNames) {
  EXPECT_EQ(ModeFromName("cool"), SUPLA_HVAC_MODE_COOL);
  EXPECT_EQ(ModeFromName("heat"), SUPLA_HVAC_MODE_HEAT);
  EXPECT_EQ(ModeFromName("auto"), SUPLA_HVAC_MODE_HEAT_COOL);
  EXPECT_EQ(ModeFromName("dry"), SUPLA_HVAC_MODE_DRY);
  EXPECT_EQ(ModeFromName("fan"), SUPLA_HVAC_MODE_FAN_ONLY);
  EXPECT_EQ(ModeFromName("turbo"), SUPLA_HVAC_MODE_COOL);
  EXPECT_EQ(NameFromMode(SUPLA_HVAC_MODE_HEAT), "heat");
  EXPECT_FALSE(NameFromMode(SUPLA_HVAC_MODE_OFF).has_value());
}

TEST(HvacMapping, ConfirmedStateToSettings) {
  const HvacSettings off{SUPLA_HVAC_MODE_OFF, kNoSetpoint, kNoSetpoint};
  auto settings = SettingsFromState(State(true, "cool", 21.5), off);
  EXPECT_EQ(settings, (HvacSettings{SUPLA_HVAC_MODE_COOL, kNoSetpoint, 2150}));
  settings = SettingsFromState(State(false, "cool", 23), settings);
  EXPECT_EQ(settings, (HvacSettings{SUPLA_HVAC_MODE_OFF, kNoSetpoint, 2300}));
  settings = SettingsFromState(State(true, "heat", 19), settings);
  EXPECT_EQ(settings, (HvacSettings{SUPLA_HVAC_MODE_HEAT, 1900, 2300}));
  settings = SettingsFromState(State(std::nullopt, std::nullopt, std::nullopt), settings);
  EXPECT_EQ(settings.mode, SUPLA_HVAC_MODE_HEAT);
  settings = SettingsFromState(State(true, std::nullopt, 20), off);
  EXPECT_EQ(settings, (HvacSettings{SUPLA_HVAC_MODE_COOL, kNoSetpoint, 2000}));
}

TEST(HvacMapping, SettingsToViewAndChanges) {
  const HvacState confirmed = State(true, "cool", 22);
  const HvacSettings cooling{SUPLA_HVAC_MODE_COOL, kNoSetpoint, 2200};
  EXPECT_EQ(ViewFromSettings(cooling, confirmed), State(true, "cool", 22));
  const HvacSettings off{SUPLA_HVAC_MODE_OFF, kNoSetpoint, 2200};
  EXPECT_EQ(ViewFromSettings(off, confirmed), State(false, "cool", 22));
  const HvacSettings heating{SUPLA_HVAC_MODE_HEAT, 1950, 2200};
  EXPECT_EQ(ViewFromSettings(heating, confirmed), State(true, "heat", 19.5));
  const HvacSettings unset{SUPLA_HVAC_MODE_COOL, kNoSetpoint, kNoSetpoint};
  EXPECT_FALSE(ViewFromSettings(unset, confirmed).target_temperature.has_value());

  EXPECT_EQ(ChangesBetween(ViewFromSettings(cooling, confirmed), ViewFromSettings(off, confirmed)),
            State(false, std::nullopt, std::nullopt));
  EXPECT_EQ(ChangesBetween(ViewFromSettings(off, confirmed), ViewFromSettings(cooling, confirmed)),
            State(true, std::nullopt, std::nullopt));
  const HvacSettings warmer{SUPLA_HVAC_MODE_COOL, kNoSetpoint, 2400};
  EXPECT_EQ(
      ChangesBetween(ViewFromSettings(cooling, confirmed), ViewFromSettings(warmer, confirmed)),
      State(std::nullopt, std::nullopt, 24));
  EXPECT_EQ(
      ChangesBetween(ViewFromSettings(cooling, confirmed), ViewFromSettings(heating, confirmed)),
      State(std::nullopt, "heat", 19.5));
  EXPECT_TRUE(IsEmpty(ChangesBetween(confirmed, confirmed)));
}

TEST(HvacMapping, KeepWritableDropsFunctionsTheDeviceCannotBeTold) {
  const std::map<std::string, Capability> capabilities = {
      {"power", {"writable", std::nullopt, std::nullopt}},
      {"target_temperature", {"writable", 16.0, 31.0}},
      {"mode", {"read_only", std::nullopt, std::nullopt}}};
  EXPECT_EQ(KeepWritable(State(true, "auto", 21), capabilities), State(true, std::nullopt, 21));
  EXPECT_TRUE(IsEmpty(KeepWritable(State(std::nullopt, "heat", std::nullopt), capabilities)));
  EXPECT_TRUE(IsEmpty(KeepWritable(State(true, "cool", 20), {})));
  const std::map<std::string, Capability> all = {
      {"power", {"writable", std::nullopt, std::nullopt}},
      {"mode", {"writable", std::nullopt, std::nullopt}},
      {"target_temperature", {"hidden", std::nullopt, std::nullopt}}};
  EXPECT_EQ(KeepWritable(State(false, "heat", 20), all), State(false, "heat", std::nullopt));
}

TEST(HvacMapping, ThermometerIsTheSecondChannelOfTheRange) {
  EXPECT_EQ(ThermometerChannelFor(16, 16), 17);
  EXPECT_EQ(ThermometerChannelFor(0, 2), 1);
  EXPECT_EQ(ThermometerChannelFor(5, 1), kNoThermometer);
}

TEST(GatewayHvacTest, ChannelNumberSubdeviceAndSettings) {
  GatewayHvac hvac(16, 2, kNoThermometer);
  EXPECT_EQ(hvac.getChannel()->getChannelNumber(), 16);
  EXPECT_EQ(hvac.getChannel()->getSubDeviceId(), 2);
  hvac.SetOnline(true);
  EXPECT_TRUE(hvac.getChannel()->isStateOnline());
  hvac.SetOnline(false);
  EXPECT_FALSE(hvac.getChannel()->isStateOnline());
  hvac.Apply(HvacSettings{SUPLA_HVAC_MODE_OFF, kNoSetpoint, 2300});
  const auto settings = hvac.Read();
  EXPECT_EQ(settings.mode, SUPLA_HVAC_MODE_OFF);
}

TEST(GatewayThermometerTest, ChannelSubdeviceValueAndNoValue) {
  GatewayThermometer thermometer(17, 3);
  EXPECT_EQ(thermometer.getChannel()->getChannelNumber(), 17);
  EXPECT_EQ(thermometer.getChannel()->getSubDeviceId(), 3);
  EXPECT_EQ(thermometer.getChannel()->getChannelType(), SUPLA_CHANNELTYPE_THERMOMETER);
  EXPECT_LE(thermometer.getChannel()->getLastTemperature(), TEMPERATURE_NOT_AVAILABLE);
  thermometer.SetTemperature(23.5);
  EXPECT_DOUBLE_EQ(thermometer.getChannel()->getLastTemperature(), 23.5);
  thermometer.SetTemperature(std::nullopt);
  EXPECT_LE(thermometer.getChannel()->getLastTemperature(), TEMPERATURE_NOT_AVAILABLE);
  thermometer.SetOnline(true);
  EXPECT_TRUE(thermometer.getChannel()->isStateOnline());
  thermometer.SetOnline(false);
  EXPECT_FALSE(thermometer.getChannel()->isStateOnline());
}

// With the real supla-device HvacBase: the thermometer is kept as main
// thermometer after onInit (the SUPLA app message "main thermometer must be
// set" came from an HVAC channel without one).
TEST(GatewayHvacTest, MainThermometerIsBoundAfterInit) {
  GatewayThermometer thermometer(17, 3);
  GatewayHvac hvac(16, 3, 17);
  thermometer.onInit();
  hvac.onInit();
  EXPECT_EQ(hvac.getMainThermometerChannelNo(), 17);
  GatewayHvac alone(20, 4, kNoThermometer);
  alone.onInit();
  EXPECT_NE(alone.getMainThermometerChannelNo(), 17);
}

TSD_SuplaChannelNewValue TurnOnRequest(int channel) {
  TSD_SuplaChannelNewValue request = {};
  request.ChannelNumber = static_cast<std::uint8_t>(channel);
  THVACValue value = {};
  value.Mode = SUPLA_HVAC_MODE_CMD_TURN_ON;
  std::memcpy(static_cast<void*>(request.value), &value, sizeof(value));
  return request;
}

// With the real supla-device HvacBase: "turn on" from the SUPLA app selects the
// default manual mode of the heat-cool function (auto), not the mode the
// device was in. Without KeepWritable this became "power on + mode auto",
// which the core rejects for a profile without a writable mode.
TEST(GatewayHvacTest, TurnOnFromSuplaPicksAutoAndOnlyPowerIsKept) {
  GatewayThermometer thermometer(17, 3);
  GatewayHvac hvac(16, 3, 17);
  thermometer.onInit();
  hvac.onInit();
  const HvacState confirmed = State(false, "cool", 22);
  hvac.Apply(SettingsFromState(confirmed, hvac.Read()));
  const HvacSettings before = hvac.Read();
  ASSERT_EQ(before.mode, SUPLA_HVAC_MODE_OFF);
  auto request = TurnOnRequest(16);
  hvac.handleNewValueFromServer(&request);
  const HvacSettings after = hvac.Read();
  EXPECT_EQ(after.mode, SUPLA_HVAC_MODE_HEAT_COOL);
  const HvacState changes =
      ChangesBetween(ViewFromSettings(before, confirmed), ViewFromSettings(after, confirmed));
  EXPECT_EQ(changes.mode, "auto");
  const std::map<std::string, Capability> capabilities = {
      {"power", {"writable", std::nullopt, std::nullopt}},
      {"mode", {"read_only", std::nullopt, std::nullopt}}};
  EXPECT_EQ(KeepWritable(changes, capabilities), State(true, std::nullopt, std::nullopt));
  // The confirmed state then shows the device's own mode again.
  hvac.Apply(SettingsFromState(State(true, "cool", 22), hvac.Read()));
  EXPECT_EQ(hvac.Read().mode, SUPLA_HVAC_MODE_COOL);
}

}  // namespace
}  // namespace gateway
