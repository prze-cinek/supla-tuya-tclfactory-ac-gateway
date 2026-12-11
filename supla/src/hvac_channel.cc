// SPDX-License-Identifier: MIT
#include "hvac_channel.h"

#include <supla/channels/channel.h>

#include <array>
#include <cmath>
#include <map>
#include <string>

namespace gateway {
namespace {

struct ModeName {
  int mode;
  const char* name;
};

constexpr std::array<ModeName, 5> kModes = {{
    {SUPLA_HVAC_MODE_COOL, "cool"},
    {SUPLA_HVAC_MODE_HEAT, "heat"},
    {SUPLA_HVAC_MODE_HEAT_COOL, "auto"},
    {SUPLA_HVAC_MODE_DRY, "dry"},
    {SUPLA_HVAC_MODE_FAN_ONLY, "fan"},
}};

bool IsOff(int mode) { return mode == SUPLA_HVAC_MODE_OFF || mode == SUPLA_HVAC_MODE_NOT_SET; }

std::int16_t ToCentidegrees(double celsius) {
  return static_cast<std::int16_t>(std::lround(celsius * 100.0));
}

}  // namespace

bool operator==(const HvacSettings& left, const HvacSettings& right) {
  return left.mode == right.mode && left.heat == right.heat && left.cool == right.cool;
}

bool operator!=(const HvacSettings& left, const HvacSettings& right) { return !(left == right); }

int ModeFromName(const std::string& name) {
  for (const auto& entry : kModes) {
    if (name == entry.name) {
      return entry.mode;
    }
  }
  return SUPLA_HVAC_MODE_COOL;
}

std::optional<std::string> NameFromMode(int mode) {
  for (const auto& entry : kModes) {
    if (mode == entry.mode) {
      return std::string(entry.name);
    }
  }
  return std::nullopt;
}

HvacSettings SettingsFromState(const HvacState& state, const HvacSettings& current) {
  HvacSettings result = current;
  int working = IsOff(current.mode) ? SUPLA_HVAC_MODE_COOL : current.mode;
  if (state.mode) {
    working = ModeFromName(*state.mode);
  }
  const bool power = state.power.value_or(!IsOff(current.mode));
  result.mode = power ? working : SUPLA_HVAC_MODE_OFF;
  if (state.target_temperature) {
    const auto value = ToCentidegrees(*state.target_temperature);
    if (working == SUPLA_HVAC_MODE_HEAT) {
      result.heat = value;
    } else {
      result.cool = value;
    }
  }
  return result;
}

HvacState ViewFromSettings(const HvacSettings& settings, const HvacState& confirmed) {
  HvacState view;
  view.power = !IsOff(settings.mode);
  view.mode = NameFromMode(settings.mode);
  if (!view.mode) {
    view.mode = confirmed.mode;
  }
  const bool heating = view.mode && *view.mode == "heat";
  const std::int16_t setpoint = heating ? settings.heat : settings.cool;
  if (setpoint != kNoSetpoint) {
    view.target_temperature = setpoint / 100.0;
  }
  return view;
}

HvacState ChangesBetween(const HvacState& before, const HvacState& after) {
  HvacState changes;
  if (after.power && after.power != before.power) {
    changes.power = after.power;
  }
  if (after.mode && after.mode != before.mode && after.power.value_or(false)) {
    changes.mode = after.mode;
  }
  if (after.target_temperature && after.target_temperature != before.target_temperature) {
    changes.target_temperature = after.target_temperature;
  }
  return changes;
}

HvacState KeepWritable(const HvacState& changes,
                       const std::map<std::string, Capability>& capabilities) {
  auto writable = [&capabilities](const char* function) {
    const auto found = capabilities.find(function);
    return found != capabilities.end() && found->second.access == "writable";
  };
  HvacState kept;
  if (changes.power && writable("power")) {
    kept.power = changes.power;
  }
  if (changes.mode && writable("mode")) {
    kept.mode = changes.mode;
  }
  if (changes.target_temperature && writable("target_temperature")) {
    kept.target_temperature = changes.target_temperature;
  }
  return kept;
}

int ThermometerChannelFor(int first_channel, int range_size) {
  return range_size >= 2 ? first_channel + 1 : kNoThermometer;
}

GatewayHvac::GatewayHvac(int channel_number, std::uint8_t subdevice_id,
                         int main_thermometer_channel) {
  addPrimaryOutput(&heat_output_);
  addSecondaryOutput(&cool_output_);
  getChannel()->setChannelNumber(channel_number);
  getChannel()->setSubDeviceId(subdevice_id);
  getChannel()->setStateOffline();
  // Before onInit this only records the default; onInit checks that the
  // channel is a thermometer and keeps it as the main thermometer.
  if (main_thermometer_channel != kNoThermometer) {
    setMainThermometerChannelNo(static_cast<std::int16_t>(main_thermometer_channel));
  }
  parameterFlags.UsedAlgorithmHidden = 1;
  parameterFlags.UsedAlgorithmReadonly = 1;
  parameterFlags.MinOnTimeSHidden = 1;
  parameterFlags.MinOnTimeSReadonly = 1;
  parameterFlags.MinOffTimeSHidden = 1;
  parameterFlags.MinOffTimeSReadonly = 1;
}

void GatewayHvac::Apply(const HvacSettings& settings) {
  applyNewRuntimeSettings(settings.mode, settings.heat, settings.cool);
}

HvacSettings GatewayHvac::Read() {
  HvacSettings settings;
  settings.mode = getMode();
  settings.heat = static_cast<std::int16_t>(getTemperatureSetpointHeat());
  settings.cool = static_cast<std::int16_t>(getTemperatureSetpointCool());
  return settings;
}

void GatewayHvac::SetOnline(bool online) {
  if (online) {
    getChannel()->setStateOnline();
  } else {
    getChannel()->setStateOffline();
  }
}

GatewayThermometer::GatewayThermometer(int channel_number, std::uint8_t subdevice_id) {
  getChannel()->setChannelNumber(channel_number);
  getChannel()->setSubDeviceId(subdevice_id);
  getChannel()->setStateOffline();
  getChannel()->setNewValue(getValue());
}

void GatewayThermometer::SetTemperature(std::optional<double> celsius) {
  setValue(celsius.value_or(TEMPERATURE_NOT_AVAILABLE));
  getChannel()->setNewValue(getValue());  // at once, not only at the next refresh
}

void GatewayThermometer::SetOnline(bool online) {
  if (online) {
    getChannel()->setStateOnline();
  } else {
    getChannel()->setStateOffline();
  }
}

}  // namespace gateway
