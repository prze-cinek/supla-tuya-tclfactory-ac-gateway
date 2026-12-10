// SPDX-License-Identifier: MIT
// Mapping between the confirmed state and the SUPLA HVAC channel, SubDeviceId (ADR 0001).

#include "hvac_channel.h"

#include <gtest/gtest.h>

#include <string>
#include <vector>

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

TEST(HvacMapping, SubDeviceIdFollowsRangeOrder) {
  std::vector<DeviceEntry> devices(3);
  devices[0].device_id = "c";
  devices[0].first_channel = 32;
  devices[1].device_id = "a";
  devices[1].first_channel = 0;
  devices[2].device_id = "b";
  devices[2].first_channel = 16;
  EXPECT_EQ(SubDeviceIdFor(devices, "a"), 1);
  EXPECT_EQ(SubDeviceIdFor(devices, "b"), 2);
  EXPECT_EQ(SubDeviceIdFor(devices, "c"), 3);
  EXPECT_EQ(SubDeviceIdFor(devices, "missing"), 0);
}

TEST(GatewayHvacTest, ChannelNumberSubdeviceAndSettings) {
  GatewayHvac hvac(16, 2);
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

}  // namespace
}  // namespace gateway
