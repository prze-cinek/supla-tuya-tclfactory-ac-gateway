// SPDX-License-Identifier: MIT
// One native SUPLA HVAC channel per air conditioner (ADR 0001, plan Step 21).
//
// The channel is the first number of the device's channel range and carries
// the SubDeviceId of the device. The skeleton maps power and the target
// temperature; the mode is shown but not writable (the test profile has no
// evidence for it). SUPLA only ever shows the state the core confirmed: a
// change made in SUPLA becomes a bridge command, and the channel goes back to
// the confirmed state when the command does not end with "confirmed".

#ifndef SUPLA_SRC_HVAC_CHANNEL_H_
#define SUPLA_SRC_HVAC_CHANNEL_H_

#include <supla/control/hvac_base.h>
#include <supla/control/remote_output_interface.h>

#include <cstdint>
#include <optional>
#include <string>
#include <vector>

#include "bridge_client.h"

namespace gateway {

constexpr std::int16_t kNoSetpoint = INT16_MIN;

// What the SUPLA channel holds: HVAC mode and set points in 0.01 degrees C.
struct HvacSettings {
  int mode = 0;
  std::int16_t heat = kNoSetpoint;
  std::int16_t cool = kNoSetpoint;
};

bool operator==(const HvacSettings& left, const HvacSettings& right);
bool operator!=(const HvacSettings& left, const HvacSettings& right);

// cool, heat, auto, dry, fan -> SUPLA HVAC mode; unknown modes are shown as cool.
int ModeFromName(const std::string& name);
// The model name of a SUPLA mode; nullopt for off and not-set.
std::optional<std::string> NameFromMode(int mode);
// Confirmed state -> channel settings; fields the state lacks keep their current value.
HvacSettings SettingsFromState(const HvacState& state, const HvacSettings& current);
// Channel settings -> model view (power, mode, target temperature).
HvacState ViewFromSettings(const HvacSettings& settings, const HvacState& confirmed);
// The fields of `after` that differ from `before`.
HvacState ChangesBetween(const HvacState& before, const HvacState& after);
// ADR 0001: position of the device's range among the ranges ordered by first channel, plus 1.
std::uint8_t SubDeviceIdFor(const std::vector<DeviceEntry>& devices, const std::string& device_id);

// What the application needs from a channel; lets the tests replace supla-device.
class HvacPort {
 public:
  HvacPort() = default;
  virtual ~HvacPort() = default;
  HvacPort(const HvacPort&) = delete;
  HvacPort& operator=(const HvacPort&) = delete;
  HvacPort(HvacPort&&) = delete;
  HvacPort& operator=(HvacPort&&) = delete;
  virtual void Apply(const HvacSettings& settings) = 0;
  virtual HvacSettings Read() = 0;
  virtual void SetOnline(bool online) = 0;
};

// The real channel on top of supla-device's HvacBase.
class GatewayHvac : public Supla::Control::HvacBase, public HvacPort {
 public:
  GatewayHvac(int channel_number, std::uint8_t subdevice_id);
  void Apply(const HvacSettings& settings) override;
  HvacSettings Read() override;
  void SetOnline(bool online) override;

 private:
  Supla::Control::RemoteOutputInterface heat_output_{true};
  Supla::Control::RemoteOutputInterface cool_output_{true};
};

}  // namespace gateway

#endif  // SUPLA_SRC_HVAC_CHANNEL_H_
