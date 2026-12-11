// SPDX-License-Identifier: MIT
// One native SUPLA HVAC channel per air conditioner, with its main thermometer
// (ADR 0001, plan Steps 21 and 26).
//
// The HVAC channel is the first number of the device's channel range and the
// thermometer channel the second; both carry the SubDeviceId the core sends
// in the snapshot. supla-device's HvacBase needs a main thermometer: without
// one the SUPLA app shows "main thermometer must be set" and the channel has
// a thermometer error in the cool, heat and auto modes. The thermometer
// shows current_temperature of the confirmed state, and "no value"
// (TEMPERATURE_NOT_AVAILABLE) when it is unknown, never a substitute number.
//
// The skeleton maps power and the target temperature; the mode is shown but
// only sent when the device's capabilities mark it writable. SUPLA only ever
// shows the state the core confirmed: a change made in SUPLA becomes a bridge
// command, and the channel goes back to the confirmed state when the command
// does not end with "confirmed".

#ifndef SUPLA_SRC_HVAC_CHANNEL_H_
#define SUPLA_SRC_HVAC_CHANNEL_H_

#include <supla/control/hvac_base.h>
#include <supla/control/remote_output_interface.h>
#include <supla/sensor/virtual_thermometer.h>

#include <cstdint>
#include <map>
#include <optional>
#include <string>

#include "bridge_client.h"

namespace gateway {

constexpr std::int16_t kNoSetpoint = INT16_MIN;
// Channel number meaning "no main thermometer" (range of one channel).
constexpr int kNoThermometer = -1;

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
// Only the fields whose capability is "writable" (BR3.6, C2). SUPLA picks a
// mode by itself when it turns the channel on (its default manual mode), so a
// mode the device cannot be told must not reach the command.
HvacState KeepWritable(const HvacState& changes,
                       const std::map<std::string, Capability>& capabilities);
// The thermometer channel of a range: its second number, or kNoThermometer.
int ThermometerChannelFor(int first_channel, int range_size);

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

// What the application needs from the main thermometer channel.
class ThermometerPort {
 public:
  ThermometerPort() = default;
  virtual ~ThermometerPort() = default;
  ThermometerPort(const ThermometerPort&) = delete;
  ThermometerPort& operator=(const ThermometerPort&) = delete;
  ThermometerPort(ThermometerPort&&) = delete;
  ThermometerPort& operator=(ThermometerPort&&) = delete;
  // nullopt shows "no value" in SUPLA.
  virtual void SetTemperature(std::optional<double> celsius) = 0;
  virtual void SetOnline(bool online) = 0;
};

// The real channel on top of supla-device's HvacBase.
class GatewayHvac : public Supla::Control::HvacBase, public HvacPort {
 public:
  // main_thermometer_channel is kNoThermometer or the channel of a GatewayThermometer.
  GatewayHvac(int channel_number, std::uint8_t subdevice_id, int main_thermometer_channel);
  void Apply(const HvacSettings& settings) override;
  HvacSettings Read() override;
  void SetOnline(bool online) override;

 private:
  Supla::Control::RemoteOutputInterface heat_output_{true};
  Supla::Control::RemoteOutputInterface cool_output_{true};
};

// The main thermometer channel on top of supla-device's VirtualThermometer.
class GatewayThermometer : public Supla::Sensor::VirtualThermometer, public ThermometerPort {
 public:
  GatewayThermometer(int channel_number, std::uint8_t subdevice_id);
  void SetTemperature(std::optional<double> celsius) override;
  void SetOnline(bool online) override;
};

}  // namespace gateway

#endif  // SUPLA_SRC_HVAC_CHANNEL_H_
