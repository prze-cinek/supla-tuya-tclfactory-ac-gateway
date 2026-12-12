// SPDX-License-Identifier: MIT
// GatewayDimmer: the channel of a "level" extra channel (U6 BR2.6; LC-U6-4).
//
// A dimmer channel (SUPLA_CHANNELTYPE_DIMMER, function DIMMER) on ChannelElement,
// without DimmerBase: no smooth transition, no stored state, and no on/off state,
// because a level has none (0% is the lowest value, BR2.6). From SUPLA Cloud only
// byte 0 (brightness, above 100 cut to 100) is taken and becomes Requested(); the
// channel keeps showing the confirmed brightness until the next state_update
// (BR2.7). A command in byte 6 (TURN_ON/TURN_OFF/TOGGLE_DIMMER and others) is
// ignored: the confirmed brightness is published again. The channel does not set
// SUPLA_CHANNEL_FLAG_RGBW_COMMANDS_SUPPORTED, so SUPLA Cloud should send none.

#ifndef SUPLA_SRC_GATEWAY_DIMMER_H_
#define SUPLA_SRC_GATEWAY_DIMMER_H_

#include <supla/channel_element.h>

#include <cstdint>

namespace gateway {

class GatewayDimmer : public Supla::ChannelElement {
 public:
  static constexpr int kMaxBrightness = 100;

  GatewayDimmer(int channel_number, std::uint8_t subdevice_id);

  // Confirmed brightness: shown on the channel, and the requested value too.
  void Show(int brightness);
  [[nodiscard]] int Requested() const { return requested_; }
  [[nodiscard]] int Shown() const { return shown_; }

  int32_t handleNewValueFromServer(TSD_SuplaChannelNewValue* new_value) override;

 private:
  void Publish();

  int requested_ = 0;
  int shown_ = 0;
};

}  // namespace gateway

#endif  // SUPLA_SRC_GATEWAY_DIMMER_H_
