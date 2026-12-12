// SPDX-License-Identifier: MIT
#include "gateway_dimmer.h"

#include <supla-common/proto.h>

#include <algorithm>
#include <string>

#include "log.h"

namespace gateway {
namespace {

constexpr const char* kModule = "dimmer";
constexpr int kBrightnessByte = 0;
constexpr int kCommandByte = 6;

std::uint8_t ByteOf(int brightness) {
  return static_cast<std::uint8_t>(std::clamp(brightness, 0, GatewayDimmer::kMaxBrightness));
}

}  // namespace

GatewayDimmer::GatewayDimmer(int channel_number, std::uint8_t subdevice_id) {
  channel.setType(SUPLA_CHANNELTYPE_DIMMER);
  channel.setDefaultFunction(SUPLA_CHANNELFNC_DIMMER);
  channel.setChannelNumber(channel_number);
  channel.setSubDeviceId(subdevice_id);
  channel.setStateOffline();
  channel.setNewValue(0, 0, 0, 0, 0, 0);
}

void GatewayDimmer::Show(int brightness) {
  shown_ = std::clamp(brightness, 0, kMaxBrightness);
  requested_ = shown_;
  Publish();
}

void GatewayDimmer::Publish() {
  // Channel::setNewValue sends only a changed value; going through another value
  // first makes the library send the confirmed one again, so the SUPLA app drops
  // a slider position the device did not confirm. Only the last value is sent.
  const std::uint8_t value = ByteOf(shown_);
  channel.setNewValue(0, 0, 0, 0, static_cast<std::uint8_t>(value == 0 ? 1 : 0), 0);
  channel.setNewValue(0, 0, 0, 0, value, 0);
}

int32_t GatewayDimmer::handleNewValueFromServer(TSD_SuplaChannelNewValue* new_value) {
  if (new_value == nullptr) {
    return 0;
  }
  const auto command = static_cast<std::uint8_t>(new_value->value[kCommandByte]);
  if (command != RGBW_COMMAND_NOT_SET) {
    Log(Level::kDebug, kModule,
        "command ignored channel=" + std::to_string(channel.getChannelNumber()) +
            " command=" + std::to_string(command));
    Publish();
    return 0;
  }
  const auto brightness = static_cast<std::uint8_t>(new_value->value[kBrightnessByte]);
  requested_ = std::min(static_cast<int>(brightness), kMaxBrightness);
  return 1;
}

}  // namespace gateway
