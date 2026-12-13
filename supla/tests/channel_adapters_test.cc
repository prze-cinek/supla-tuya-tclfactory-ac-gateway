// SPDX-License-Identifier: MIT
// U6 plan Step 5: channel adapters on the real supla-device classes (ENT-U6-4; BR1.2,
// BR1.4, BR2.5-BR2.7; LC-U6-4, SCD-U6-2): the kind table, T2 (level and switch from a
// profile), T3 (the nearest value), T17 (a confirmed value is no change).

#include "channel_adapters.h"

#include <gtest/gtest.h>
#include <supla-common/proto.h>

#include <cstdint>
#include <cstring>
#include <optional>
#include <string>
#include <utility>
#include <variant>
#include <vector>

namespace gateway {
namespace {

ExtraChannel Spec(const std::string& function, const std::string& kind,
                  std::vector<std::string> values = {}) {
  ExtraChannel spec;
  spec.function = function;
  spec.kind = kind;
  spec.offset = 2;
  spec.access = "writable";
  spec.values = std::move(values);
  return spec;
}

TEST(ChannelAdaptersTest, KindTableChoosesTheAdapter) {
  const auto level = ExtraChannelKind(Spec("fan_speed", "level"));
  ASSERT_TRUE(level.has_value());
  EXPECT_EQ(level->type, SUPLA_CHANNELTYPE_DIMMER);
  EXPECT_EQ(level->function, SUPLA_CHANNELFNC_DIMMER);
  const auto relay = ExtraChannelKind(Spec("features.fresh", "switch"));
  ASSERT_TRUE(relay.has_value());
  EXPECT_EQ(relay->type, SUPLA_CHANNELTYPE_RELAY);
  const auto humidity = ExtraChannelKind(Spec("features.humidity_current", "measurement"));
  ASSERT_TRUE(humidity.has_value());
  EXPECT_EQ(humidity->type, SUPLA_CHANNELTYPE_HUMIDITYSENSOR);
  // BR2.6: other numbers get no channel in the MVP; an unknown kind neither.
  EXPECT_FALSE(ExtraChannelKind(Spec("features.power_usage", "measurement")).has_value());
  EXPECT_FALSE(ExtraChannelKind(Spec("swing", "selector")).has_value());
  EXPECT_EQ(CreateAdapter(Spec("swing", "selector"), 5, 1), nullptr);
  EXPECT_EQ(ExtraKindOfType(SUPLA_CHANNELTYPE_DIMMER), "level");
  EXPECT_EQ(ExtraKindOfType(SUPLA_CHANNELTYPE_HUMIDITYSENSOR), "measurement");
  EXPECT_EQ(ExtraKindOfType(SUPLA_CHANNELTYPE_HVAC), "");
}

// BR2.6, T3: value i of n is round(100 (i+1) / n); the slider picks the nearest value,
// a tie the higher one, 0 % the lowest value.
TEST(ChannelAdaptersTest, LevelValuesAndBrightness) {
  EXPECT_EQ(LevelBrightness(0, 3), 33);
  EXPECT_EQ(LevelBrightness(1, 3), 67);
  EXPECT_EQ(LevelBrightness(2, 3), 100);
  EXPECT_EQ(LevelIndex(70, 3), 1U);
  EXPECT_EQ(LevelIndex(0, 3), 0U);
  EXPECT_EQ(LevelIndex(100, 3), 2U);
  EXPECT_EQ(LevelIndex(75, 2), 1U);  // 50 and 100: a tie takes the higher value
  EXPECT_FALSE(LevelIndex(40, 0).has_value());
  EXPECT_EQ(LevelBrightness(0, 0), 0);
}

Supla::Channel* ChannelOf(ExtraChannelPort* adapter) {
  if (auto* relay = dynamic_cast<SwitchAdapter*>(adapter)) {
    return relay->Relay().getChannel();
  }
  if (auto* level = dynamic_cast<LevelAdapter*>(adapter)) {
    return level->Dimmer().getChannel();
  }
  if (auto* meter = dynamic_cast<MeasurementAdapter*>(adapter)) {
    return meter->Meter().getChannel();
  }
  return nullptr;
}

void ExpectPlaced(const Supla::Channel& channel) {
  EXPECT_EQ(channel.getChannelNumber(), 9);
  EXPECT_EQ(channel.getSubDeviceId(), 4);
  EXPECT_FALSE(channel.isStateOnline());  // offline until the device is online
}

void ExpectRegistryKind(const ExtraChannel& spec) {
  auto adapter = CreateAdapter(spec, 9, 4);
  ASSERT_NE(adapter, nullptr) << spec.kind;
  const Supla::Channel* channel = ChannelOf(adapter.get());
  ASSERT_NE(channel, nullptr);
  const ChannelKind kind = ExtraChannelKind(spec).value_or(ChannelKind{});
  EXPECT_EQ(channel->getChannelType(), static_cast<std::uint32_t>(kind.type)) << spec.kind;
  EXPECT_EQ(channel->getDefaultFunction(), static_cast<std::uint32_t>(kind.function));
  ExpectPlaced(*channel);
}

// The adapters made by the table have the channel type and function the registry stores.
TEST(ChannelAdaptersTest, CreatedChannelsMatchTheRegistryKinds) {
  ExpectRegistryKind(Spec("features.fresh", "switch"));
  ExpectRegistryKind(Spec("fan_speed", "level", {"a"}));
  ExpectRegistryKind(Spec("features.humidity_current", "measurement"));
}

TEST(ChannelAdaptersTest, SwitchShowsTheConfirmedStateAndKeepsItOverInit) {
  SwitchAdapter adapter(6, 2);
  adapter.Apply(ExtraValue(true));
  EXPECT_EQ(std::get<bool>(*adapter.Read()), true);
  EXPECT_TRUE(adapter.Relay().getChannel()->getValueBool());
  adapter.Relay().onInit();  // Relay::onInit would turn it off
  EXPECT_EQ(std::get<bool>(*adapter.Read()), true);
  adapter.Apply(std::nullopt);                   // unknown: what is shown stays
  adapter.Apply(ExtraValue(std::string("on")));  // not a bool: ignored
  EXPECT_EQ(std::get<bool>(*adapter.Read()), true);
  adapter.Apply(ExtraValue(false));
  EXPECT_EQ(std::get<bool>(*adapter.Read()), false);
  adapter.SetOnline(true);
  EXPECT_TRUE(adapter.Relay().getChannel()->isStateOnline());
  adapter.SetOnline(false);
  EXPECT_FALSE(adapter.Relay().getChannel()->isStateOnline());
}

TSD_SuplaChannelNewValue Brightness(int channel, int value) {
  TSD_SuplaChannelNewValue request = {};
  request.ChannelNumber = static_cast<std::uint8_t>(channel);
  request.value[0] = static_cast<char>(value);
  return request;
}

// T2, T3, T17: the level shows the confirmed value; a slider position reads as the
// nearest value; Apply of the confirmed value is never a change.
TEST(ChannelAdaptersTest, LevelMapsValuesAndTheSlider) {
  LevelAdapter adapter(7, 2);
  adapter.Bind(Spec("fan_speed", "level", {"low", "mid", "high"}));
  adapter.Apply(ExtraValue(std::string("low")));
  EXPECT_EQ(adapter.Dimmer().getChannel()->getValueBrightness(), 33);
  EXPECT_EQ(std::get<std::string>(*adapter.Read()), "low");
  auto request = Brightness(7, 70);
  adapter.Dimmer().handleNewValueFromServer(&request);
  EXPECT_EQ(std::get<std::string>(*adapter.Read()), "mid");
  EXPECT_EQ(adapter.Dimmer().getChannel()->getValueBrightness(), 33);  // confirmed stays
  adapter.Apply(ExtraValue(std::string("mid")));
  EXPECT_EQ(adapter.Dimmer().getChannel()->getValueBrightness(), 67);
  adapter.Apply(ExtraValue(std::string("turbo")));  // not a profile value: kept
  EXPECT_EQ(std::get<std::string>(*adapter.Read()), "mid");
  LevelAdapter empty(8, 2);
  EXPECT_FALSE(empty.Read().has_value());
}

// The value "off" is the slider turned off; the other values share 1-100 %.
TEST(ChannelAdaptersTest, LevelOffValueIsTheSliderTurnedOff) {
  LevelAdapter adapter(9, 2);
  adapter.Bind(Spec("features.fresh_fan", "level", {"off", "low", "medium", "high", "auto"}));
  adapter.Apply(ExtraValue(std::string("off")));
  EXPECT_EQ(adapter.Dimmer().getChannel()->getValueBrightness(), 0);
  adapter.Apply(ExtraValue(std::string("low")));
  EXPECT_EQ(adapter.Dimmer().getChannel()->getValueBrightness(), 25);
  adapter.Apply(ExtraValue(std::string("auto")));
  EXPECT_EQ(adapter.Dimmer().getChannel()->getValueBrightness(), 100);
  auto turned_off = Brightness(9, 0);
  adapter.Dimmer().handleNewValueFromServer(&turned_off);
  EXPECT_EQ(std::get<std::string>(*adapter.Read()), "off");
  auto medium = Brightness(9, 50);
  adapter.Dimmer().handleNewValueFromServer(&medium);
  EXPECT_EQ(std::get<std::string>(*adapter.Read()), "medium");
  auto lowest = Brightness(9, 1);
  adapter.Dimmer().handleNewValueFromServer(&lowest);
  EXPECT_EQ(std::get<std::string>(*adapter.Read()), "low");  // above 0 is never off
  LevelAdapter only_off(10, 2);
  only_off.Bind(Spec("features.fresh_fan", "level", {"off"}));
  EXPECT_EQ(std::get<std::string>(*only_off.Read()), "off");
}

TEST(ChannelAdaptersTest, MeasurementShowsHumidityOnly) {
  MeasurementAdapter adapter(10, 3);
  EXPECT_FALSE(adapter.Read().has_value());
  adapter.Apply(ExtraValue(45.0));
  EXPECT_DOUBLE_EQ(adapter.Meter().getChannel()->getValueDoubleSecond(), 45.0);
  EXPECT_DOUBLE_EQ(std::get<double>(*adapter.Read()), 45.0);
  adapter.Apply(std::nullopt);
  EXPECT_FALSE(adapter.Read().has_value());
  EXPECT_LE(adapter.Meter().getChannel()->getValueDoubleSecond(), HUMIDITY_NOT_AVAILABLE);
  adapter.SetOnline(true);
  EXPECT_TRUE(adapter.Meter().getChannel()->isStateOnline());
}

}  // namespace
TEST(ChannelAdaptersTest, CaptionsNameTheFunction) {
  EXPECT_EQ(ChannelCaption("Fresh", ""), "Fresh");
  EXPECT_EQ(ChannelCaption("Fresh", "swing"), "Fresh - nawiew (swing)");
  EXPECT_EQ(ChannelCaption("Fresh", "features.fresh_fan"), "Fresh - świeże powietrze");
  EXPECT_EQ(ChannelCaption("Fresh", "features.eco_mode"), "Fresh - eco mode");
  EXPECT_EQ(ChannelCaption("Fresh", "other"), "Fresh - other");
}

}  // namespace gateway
