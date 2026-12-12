// SPDX-License-Identifier: MIT
// U6 plan Step 4: ModeMap (BR2.1, BR2.4, BR3.8; PD-U6-4, SCD-U6-2).

#include "mode_map.h"

#include <gtest/gtest.h>
#include <supla-common/proto.h>

#include <map>
#include <optional>
#include <string>
#include <utility>
#include <vector>

namespace gateway {
namespace {

HvacState Confirmed(std::optional<bool> power, std::optional<std::string> mode) {
  HvacState state;
  state.power = power;
  state.mode = std::move(mode);
  return state;
}

Capability ModeCapability(std::vector<std::string> values) {
  Capability capability;
  capability.access = "writable";
  capability.values = std::move(values);
  return capability;
}

TEST(ModeMapTest, AvailableModesMapBothWays) {
  EXPECT_EQ(ModeMap::Show("cool").supla_mode, SUPLA_HVAC_MODE_COOL);
  EXPECT_EQ(ModeMap::Show("heat").supla_mode, SUPLA_HVAC_MODE_HEAT);
  EXPECT_EQ(ModeMap::Show("auto").supla_mode, SUPLA_HVAC_MODE_HEAT_COOL);
  EXPECT_FALSE(ModeMap::Show("auto").shadow_off);
  EXPECT_EQ(ModeMap::NameOf(SUPLA_HVAC_MODE_COOL), "cool");
  EXPECT_EQ(ModeMap::NameOf(SUPLA_HVAC_MODE_HEAT), "heat");
  EXPECT_EQ(ModeMap::NameOf(SUPLA_HVAC_MODE_HEAT_COOL), "auto");
}

void ExpectShownAsOff(const char* name) {
  const ShownMode shown = ModeMap::Show(name);
  EXPECT_TRUE(shown.known) << name;
  EXPECT_TRUE(shown.shadow_off) << name;
  EXPECT_EQ(shown.supla_mode, SUPLA_HVAC_MODE_OFF) << name;
}

// Decision 1B: v26.12 has no DRY and FAN_ONLY, so they are shown as OFF.
TEST(ModeMapTest, DryAndFanAreShownAsOffWithShadowOff) {
  ExpectShownAsOff("dry");
  ExpectShownAsOff("fan");
  EXPECT_FALSE(ModeMap::NameOf(SUPLA_HVAC_MODE_DRY).has_value());
  EXPECT_FALSE(ModeMap::NameOf(SUPLA_HVAC_MODE_FAN_ONLY).has_value());
  ASSERT_NE(ModeMap::ByName("dry"), nullptr);
  EXPECT_FALSE(ModeMap::ByName("dry")->available);
}

TEST(ModeMapTest, ShadowOffOnlyWhilePoweredInDryOrFan) {
  EXPECT_TRUE(ModeMap::IsShadowOff(Confirmed(true, "dry")));
  EXPECT_TRUE(ModeMap::IsShadowOff(Confirmed(true, "fan")));
  EXPECT_FALSE(ModeMap::IsShadowOff(Confirmed(false, "dry")));
  EXPECT_FALSE(ModeMap::IsShadowOff(Confirmed(true, "cool")));
  EXPECT_FALSE(ModeMap::IsShadowOff(Confirmed(std::nullopt, "fan")));
  EXPECT_FALSE(ModeMap::IsShadowOff(Confirmed(true, std::nullopt)));
}

// BR2.4: an unknown mode is not mapped (the channel keeps the last known mode).
TEST(ModeMapTest, UnknownModeIsNotKnown) {
  EXPECT_FALSE(ModeMap::Show("turbo").known);
  EXPECT_EQ(ModeMap::ByName("turbo"), nullptr);
  EXPECT_FALSE(ModeMap::NameOf(SUPLA_HVAC_MODE_OFF).has_value());
  EXPECT_FALSE(ModeMap::NameOf(SUPLA_HVAC_MODE_NOT_SET).has_value());
}

// BR2.1: a mode the profile does not list is undone; a profile without a list allows all.
TEST(ModeMapTest, ProfileOffersOnlyListedModes) {
  const std::map<std::string, Capability> cool_heat = {{"mode", ModeCapability({"cool", "heat"})}};
  EXPECT_TRUE(ModeMap::ProfileOffers(cool_heat, SUPLA_HVAC_MODE_COOL));
  EXPECT_TRUE(ModeMap::ProfileOffers(cool_heat, SUPLA_HVAC_MODE_HEAT));
  EXPECT_FALSE(ModeMap::ProfileOffers(cool_heat, SUPLA_HVAC_MODE_HEAT_COOL));
  EXPECT_TRUE(ModeMap::ProfileOffers({}, SUPLA_HVAC_MODE_HEAT_COOL));
  EXPECT_FALSE(ModeMap::ProfileOffers({}, SUPLA_HVAC_MODE_OFF));
  EXPECT_FALSE(ModeMap::ProfileOffers({}, SUPLA_HVAC_MODE_DRY));
}

}  // namespace
}  // namespace gateway
