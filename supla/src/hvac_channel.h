// SPDX-License-Identifier: MIT
// One native SUPLA HVAC channel per air conditioner, with its main thermometer
// (ADR 0001, plan Steps 21 and 26; U6 BR2.1-BR2.4, BR2.7, BR2.8, BR3.1-BR3.8).
//
// The HVAC channel is the first number of the device's channel range and the
// thermometer channel the second; both carry the SubDeviceId the core sends
// in the snapshot. supla-device's HvacBase needs a main thermometer: without
// one the SUPLA app shows "main thermometer must be set" and the channel has
// a thermometer error in the cool, heat and auto modes. The thermometer
// shows current_temperature of the confirmed state, and "no value"
// (TEMPERATURE_NOT_AVAILABLE) when it is unknown, never a substitute number.
//
// The channel has the function HVAC_THERMOSTAT_HEAT_COOL; ModeMap maps the
// modes (dry and fan are shown as OFF, decision 1B). The air conditioner has one
// set point t: COOL and HEAT show it as their set point, HEAT_COOL shows heat
// t - d/2 and cool t + d/2 (d is the library's minimum heat-cool offset, 2 C).
// SUPLA only ever shows the state the core confirmed, applied in "apply" mode
// (no command back). In the weekly schedule mode the confirmed mode and set
// points are not applied: applyNewRuntimeSettings would switch the schedule off
// (BR3.3), so the channel shows the program.

#ifndef SUPLA_SRC_HVAC_CHANNEL_H_
#define SUPLA_SRC_HVAC_CHANNEL_H_

#include <supla/control/hvac_base.h>
#include <supla/control/remote_output_interface.h>
#include <supla/sensor/virtual_thermometer.h>

#include <cstdint>
#include <functional>
#include <map>
#include <optional>
#include <string>
#include <vector>

#include "bridge_client.h"

namespace gateway {

constexpr std::int16_t kNoSetpoint = INT16_MIN;
// Channel number meaning "no main thermometer" (range of one channel).
constexpr int kNoThermometer = -1;
// d of BR2.3: HvacBase's default minimum heat-cool offset (2 C) in 0.01 C.
constexpr std::int16_t kHeatCoolOffset = 200;

// What the SUPLA channel holds: HVAC mode and set points in 0.01 degrees C.
struct HvacSettings {
  int mode = 0;
  std::int16_t heat = kNoSetpoint;
  std::int16_t cool = kNoSetpoint;
};

bool operator==(const HvacSettings& left, const HvacSettings& right);
bool operator!=(const HvacSettings& left, const HvacSettings& right);

// capabilities.target_temperature: rounding and range of set points.
struct SetpointRules {
  std::optional<double> minimum;
  std::optional<double> maximum;
  std::optional<double> step;
};

SetpointRules RulesFrom(const std::map<std::string, Capability>& capabilities);
// Rounded to step and kept in minimum-maximum (BR2.3).
double NormalizeTarget(double celsius, const SetpointRules& rules);

// cool, heat, auto, dry, fan -> SUPLA HVAC mode; unknown modes are shown as cool.
int ModeFromName(const std::string& name);
// The model name of a SUPLA mode; nullopt for off and not-set.
std::optional<std::string> NameFromMode(int mode);
// Confirmed state -> channel settings; fields the state lacks keep their current value.
// dry and fan show OFF, an unknown mode keeps the current one (BR2.1, BR2.4).
HvacSettings SettingsFromState(const HvacState& state, const HvacSettings& current,
                               const SetpointRules& rules = {});
// Channel settings -> model view (power, mode, target temperature; HEAT_COOL: the mean).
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

// Quarters of an hour in a day of the SUPLA weekly schedule.
constexpr int kQuartersPerDay = 96;
constexpr int kScheduleDays = 7;

// One program of the weekly schedule for the bridge: mode name ("off" for
// off and not set), set points in C (kNoSetpoint: none).
ScheduleProgramView ProgramView(int id, int mode, std::int16_t heat, std::int16_t cool);
// Set points of a program moved into minimum-maximum (0.01 C); HEAT_COOL keeps
// at least kHeatCoolOffset between them. True when something changed.
bool KeepInRange(TWeeklyScheduleProgram* program, std::int16_t minimum, std::int16_t maximum);
// The days of the schedule, Monday first, from SUPLA's program id per quarter
// (index (day * 24 + hour) * 4 + quarter, day 0 is Sunday). An id outside 0-4 is shown as 0.
std::vector<std::string> DaysFromQuarters(const std::function<int(int)>& program_id_at);

// The current point of the weekly schedule (BR3.8).
struct ProgramPoint {
  int id = 0;
  int mode = 0;  // SUPLA_HVAC_MODE_*
};

// What the application needs from a channel; lets the tests replace supla-device.
class HvacPort {
 public:
  HvacPort() = default;
  virtual ~HvacPort() = default;
  HvacPort(const HvacPort&) = delete;
  HvacPort& operator=(const HvacPort&) = delete;
  HvacPort(HvacPort&&) = delete;
  HvacPort& operator=(HvacPort&&) = delete;
  // "apply" mode: shows the settings without a command; nothing in schedule mode.
  // A countdown set in SUPLA goes on while the confirmed mode is the shown one.
  virtual void Apply(const HvacSettings& settings) = 0;
  virtual HvacSettings Read() = 0;
  virtual void SetOnline(bool online) = 0;
  // Name SUPLA Cloud gives the channel when it has none yet (initial caption).
  virtual void SetCaption(const std::string& caption) = 0;
  // The set points the SUPLA app offers; rules without both limits change nothing.
  virtual void SetRange(const SetpointRules& rules) = 0;
  virtual bool ScheduleEnabled() = 0;
  // nullopt unless the schedule is on and the clock is ready.
  virtual std::optional<ProgramPoint> CurrentProgram() = 0;
  // The weekly schedule SUPLA Cloud set (read only, for the panel); read it only
  // after registration, when the library has its schedule.
  virtual std::optional<ScheduleView> Schedule() = 0;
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
  // Name SUPLA Cloud gives the channel when it has none yet (initial caption).
  virtual void SetCaption(const std::string& caption) = 0;
};

// The real channel on top of supla-device's HvacBase.
class GatewayHvac : public Supla::Control::HvacBase, public HvacPort {
 public:
  // main_thermometer_channel is kNoThermometer or the channel of a GatewayThermometer.
  GatewayHvac(int channel_number, std::uint8_t subdevice_id, int main_thermometer_channel);
  void Apply(const HvacSettings& settings) override;
  HvacSettings Read() override;
  void SetOnline(bool online) override;
  void SetCaption(const std::string& caption) override;
  // A read-only parameter of the channel: the library corrects SUPLA Cloud after
  // registration, also for a channel registered with the library's 5-40 C.
  void SetRange(const SetpointRules& rules) override;
  bool ScheduleEnabled() override;
  std::optional<ProgramPoint> CurrentProgram() override;
  std::optional<ScheduleView> Schedule() override;

  // The library keeps "the weekly schedule is on" only in Supla::Storage, which
  // the gateway does not have (the state comes from the core). The flag is kept
  // next to the schedule itself in GatewayConfig, so a restart does not turn
  // the schedule off.
  void onLoadConfig(SuplaDeviceClass* device) override;
  void iterateAlways() override;

 protected:
  // The library rejects a whole weekly schedule for one program out of range;
  // its set points are moved into the range first.
  Supla::ApplyConfigResult applyChannelConfig(TSD_ChannelConfig* config, bool local) override;

 private:
  bool CountdownResumesSchedule();
  void KeepStoredScheduleInRange();

  bool schedule_saved_ = false;
  Supla::Control::RemoteOutputInterface heat_output_{true};
  Supla::Control::RemoteOutputInterface cool_output_{true};
};

// The main thermometer channel on top of supla-device's VirtualThermometer.
class GatewayThermometer : public Supla::Sensor::VirtualThermometer, public ThermometerPort {
 public:
  GatewayThermometer(int channel_number, std::uint8_t subdevice_id);
  void SetTemperature(std::optional<double> celsius) override;
  void SetOnline(bool online) override;
  void SetCaption(const std::string& caption) override;
};

}  // namespace gateway

#endif  // SUPLA_SRC_HVAC_CHANNEL_H_
