// SPDX-License-Identifier: MIT
// U6 plan Step 5: GatewayDimmer (BR2.6, BR2.7; LC-U6-4): a dimmer channel on
// ChannelElement without transitions or stored state; byte 0 is the request, byte 5 has
// no effect, commands in byte 6 are ignored and the confirmed value is published again.

#include "gateway_dimmer.h"

#include <gtest/gtest.h>
#include <supla-common/proto.h>

#include <cstdint>

#include "log.h"
#include "u6_test_support.h"

namespace gateway {
namespace {

using testing::CaptureLog;

TSD_SuplaChannelNewValue Request(int brightness, int toggle = 0, int command = 0) {
  TSD_SuplaChannelNewValue request = {};
  request.ChannelNumber = 5;
  request.value[0] = static_cast<char>(brightness);
  request.value[5] = static_cast<char>(toggle);
  request.value[6] = static_cast<char>(command);
  return request;
}

TEST(GatewayDimmerTest, IsADimmerChannelWithoutRgbwCommands) {
  const GatewayDimmer dimmer(5, 3);
  const auto* channel = dimmer.getChannel();
  EXPECT_EQ(channel->getChannelType(), static_cast<std::uint32_t>(SUPLA_CHANNELTYPE_DIMMER));
  EXPECT_EQ(channel->getDefaultFunction(), static_cast<std::uint32_t>(SUPLA_CHANNELFNC_DIMMER));
  EXPECT_EQ(channel->getChannelNumber(), 5);
  EXPECT_EQ(channel->getSubDeviceId(), 3);
  EXPECT_EQ(channel->getFlags() & SUPLA_CHANNEL_FLAG_RGBW_COMMANDS_SUPPORTED, 0U);
  EXPECT_FALSE(channel->isStateOnline());
}

TEST(GatewayDimmerTest, BrightnessFromByteZeroIsTheRequestOnly) {
  GatewayDimmer dimmer(5, 3);
  dimmer.Show(33);
  auto request = Request(40);
  EXPECT_EQ(dimmer.handleNewValueFromServer(&request), 1);
  EXPECT_EQ(dimmer.Requested(), 40);
  EXPECT_EQ(dimmer.Shown(), 33);
  EXPECT_EQ(dimmer.getChannel()->getValueBrightness(), 33);  // confirmed until state_update
}

TEST(GatewayDimmerTest, BrightnessAbove100IsCut) {
  GatewayDimmer dimmer(5, 3);
  auto request = Request(150);
  EXPECT_EQ(dimmer.handleNewValueFromServer(&request), 1);
  EXPECT_EQ(dimmer.Requested(), 100);
}

// A level has no off state: byte 5 does not matter and 0 % is a value.
TEST(GatewayDimmerTest, ByteFiveHasNoEffect) {
  GatewayDimmer dimmer(5, 3);
  dimmer.Show(67);
  auto request = Request(0, 1);
  EXPECT_EQ(dimmer.handleNewValueFromServer(&request), 1);
  EXPECT_EQ(dimmer.Requested(), 0);
}

TEST(GatewayDimmerTest, CommandsInByteSixAreIgnored) {
  const Level before = GetLogLevel();
  SetLogLevel(Level::kDebug);
  GatewayDimmer dimmer(5, 3);
  dimmer.Show(67);
  const CaptureLog log;
  for (const int command :
       {RGBW_COMMAND_TURN_ON_DIMMER, RGBW_COMMAND_TURN_OFF_DIMMER, RGBW_COMMAND_TOGGLE_DIMMER}) {
    auto request = Request(10, 0, command);
    EXPECT_EQ(dimmer.handleNewValueFromServer(&request), 0);
    EXPECT_EQ(dimmer.Requested(), 67);
    EXPECT_EQ(dimmer.getChannel()->getValueBrightness(), 67);
  }
  EXPECT_EQ(log.Lines("DEBUG", "command ignored channel=5"), 3);
  SetLogLevel(before);
}

TEST(GatewayDimmerTest, ShowKeepsTheRangeAndNullIsRefused) {
  GatewayDimmer dimmer(5, 3);
  dimmer.Show(120);
  EXPECT_EQ(dimmer.Shown(), 100);
  EXPECT_EQ(dimmer.getChannel()->getValueBrightness(), 100);
  dimmer.Show(-5);
  EXPECT_EQ(dimmer.Shown(), 0);
  EXPECT_EQ(dimmer.Requested(), 0);
  EXPECT_EQ(dimmer.handleNewValueFromServer(nullptr), 0);
}

}  // namespace
}  // namespace gateway
