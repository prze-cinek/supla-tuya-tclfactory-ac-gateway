// SPDX-License-Identifier: MIT
#include "hvac_channel.h"

#include <supla/channels/channel.h>

#include <algorithm>
#include <array>
#include <cmath>
#include <string>
#include <vector>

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

std::uint8_t SubDeviceIdFor(const std::vector<DeviceEntry>& devices, const std::string& device_id) {
  std::vector<int> firsts;
  int own = -1;
  for (const auto& device : devices) {
    firsts.push_back(device.first_channel);
    if (device.device_id == device_id) {
      own = device.first_channel;
    }
  }
  if (own < 0) {
    return 0;
  }
  std::sort(firsts.begin(), firsts.end());
  const auto position = std::lower_bound(firsts.begin(), firsts.end(), own) - firsts.begin();
  return static_cast<std::uint8_t>(position + 1);
}

GatewayHvac::GatewayHvac(int channel_number, std::uint8_t subdevice_id) {
  addPrimaryOutput(&heat_output_);
  addSecondaryOutput(&cool_output_);
  getChannel()->setChannelNumber(channel_number);
  getChannel()->setSubDeviceId(subdevice_id);
  getChannel()->setStateOffline();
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

}  // namespace gateway
