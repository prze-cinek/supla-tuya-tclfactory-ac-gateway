// SPDX-License-Identifier: MIT
#include "hvac_channel.h"

#include <supla/channels/channel.h>
#include <supla/clock/clock.h>
#include <supla/storage/config.h>
#include <supla/storage/config_tags.h>
#include <supla/storage/storage.h>

#include <algorithm>
#include <array>
#include <cmath>
#include <cstring>
#include <iterator>
#include <map>
#include <optional>
#include <string>

#include "mode_map.h"

namespace gateway {
namespace {

constexpr double kCentidegrees = 100.0;
constexpr const char* kScheduleKey = "gw_sched_on";
constexpr std::uint32_t kScheduleSaveDelayMs = 1000;

bool IsOff(int mode) { return mode == SUPLA_HVAC_MODE_OFF || mode == SUPLA_HVAC_MODE_NOT_SET; }

std::int16_t ToCentidegrees(double celsius) {
  return static_cast<std::int16_t>(std::lround(celsius * kCentidegrees));
}

double RoundToStep(double celsius, const SetpointRules& rules) {
  if (!rules.step || *rules.step <= 0.0) {
    return celsius;
  }
  return std::round(celsius / *rules.step) * *rules.step;
}

bool KeepInRange(TChannelConfig_WeeklySchedule* week, std::int16_t minimum, std::int16_t maximum) {
  bool changed = false;
  std::for_each(std::begin(week->Program), std::end(week->Program), [&](auto& program) {
    changed = gateway::KeepInRange(&program, minimum, maximum) || changed;
  });
  return changed;
}

}  // namespace

bool operator==(const HvacSettings& left, const HvacSettings& right) {
  return left.mode == right.mode && left.heat == right.heat && left.cool == right.cool;
}

bool operator!=(const HvacSettings& left, const HvacSettings& right) { return !(left == right); }

SetpointRules RulesFrom(const std::map<std::string, Capability>& capabilities) {
  SetpointRules rules;
  const auto found = capabilities.find("target_temperature");
  if (found != capabilities.end()) {
    rules.minimum = found->second.minimum;
    rules.maximum = found->second.maximum;
    rules.step = found->second.step;
  }
  return rules;
}

double NormalizeTarget(double celsius, const SetpointRules& rules) {
  double value = RoundToStep(celsius, rules);
  if (rules.minimum) {
    value = std::max(value, *rules.minimum);
  }
  if (rules.maximum) {
    value = std::min(value, *rules.maximum);
  }
  return value;
}

int ModeFromName(const std::string& name) {
  const ModeInfo* mode = ModeMap::ByName(name);
  return mode == nullptr ? SUPLA_HVAC_MODE_COOL : mode->supla_mode;
}

std::optional<std::string> NameFromMode(int mode) { return ModeMap::NameOf(mode); }

HvacSettings SettingsFromState(const HvacState& state, const HvacSettings& current,
                               const SetpointRules& rules) {
  HvacSettings result = current;
  int working = IsOff(current.mode) ? SUPLA_HVAC_MODE_COOL : current.mode;
  bool shadow_off = false;
  if (state.mode) {
    const ShownMode shown = ModeMap::Show(*state.mode);
    if (shown.known && shown.shadow_off) {
      shadow_off = true;
    } else if (shown.known) {
      working = shown.supla_mode;
    }
  }
  const bool power = state.power.value_or(!IsOff(current.mode));
  result.mode = power && !shadow_off ? working : SUPLA_HVAC_MODE_OFF;
  if (state.target_temperature) {
    const double target = NormalizeTarget(*state.target_temperature, rules);
    if (working == SUPLA_HVAC_MODE_HEAT) {
      result.heat = ToCentidegrees(target);
    } else if (working == SUPLA_HVAC_MODE_HEAT_COOL) {
      // At the ends of the range the pair moves inside it: SUPLA has the same range.
      const double offset = kHeatCoolOffset / kCentidegrees;
      double heat = RoundToStep(target - offset / 2.0, rules);
      if (rules.maximum) {
        heat = std::min(heat, *rules.maximum - offset);
      }
      if (rules.minimum) {
        heat = std::max(heat, *rules.minimum);
      }
      result.heat = ToCentidegrees(heat);
      result.cool = ToCentidegrees(heat + offset);
    } else {
      result.cool = ToCentidegrees(target);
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
  if (settings.mode == SUPLA_HVAC_MODE_HEAT_COOL && settings.heat != kNoSetpoint &&
      settings.cool != kNoSetpoint) {
    view.target_temperature = (settings.heat + settings.cool) / (2.0 * kCentidegrees);
    return view;
  }
  const bool heating = view.mode && *view.mode == "heat";
  const std::int16_t setpoint = heating ? settings.heat : settings.cool;
  if (setpoint != kNoSetpoint) {
    view.target_temperature = setpoint / kCentidegrees;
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
  auto writable = [&capabilities](const std::string& function) {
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
  for (const auto& [function, value] : changes.extras) {
    if (writable(function)) {
      kept.extras[function] = value;
    }
  }
  return kept;
}

int ThermometerChannelFor(int first_channel, int range_size) {
  return range_size >= 2 ? first_channel + 1 : kNoThermometer;
}

ScheduleProgramView ProgramView(int id, int mode, std::int16_t heat, std::int16_t cool) {
  ScheduleProgramView view;
  view.id = id;
  view.mode = IsOff(mode) ? "off" : NameFromMode(mode).value_or("off");
  if (heat != kNoSetpoint) {
    view.heat = heat / kCentidegrees;
  }
  if (cool != kNoSetpoint) {
    view.cool = cool / kCentidegrees;
  }
  return view;
}

std::vector<std::string> DaysFromQuarters(const std::function<int(int)>& program_id_at) {
  std::vector<std::string> days(kScheduleDays, std::string(kQuartersPerDay, '0'));
  for (int supla_day = 0; supla_day < kScheduleDays; ++supla_day) {
    // SUPLA counts from Sunday, the bridge from Monday.
    const int day = (supla_day + kScheduleDays - 1) % kScheduleDays;
    for (int quarter = 0; quarter < kQuartersPerDay; ++quarter) {
      const int id = program_id_at(supla_day * kQuartersPerDay + quarter);
      days[day][quarter] = id >= 0 && id <= 4 ? static_cast<char>('0' + id) : '0';
    }
  }
  return days;
}

bool KeepInRange(TWeeklyScheduleProgram* program, std::int16_t minimum, std::int16_t maximum) {
  // NOLINTBEGIN(cppcoreguidelines-pro-type-union-access): the SUPLA protocol structure
  const bool both = program->Mode == SUPLA_HVAC_MODE_HEAT_COOL;
  const std::int16_t before_heat = program->SetpointTemperatureHeat;
  const std::int16_t before_cool = program->SetpointTemperatureCool;
  std::int16_t heat = before_heat;
  std::int16_t cool = before_cool;
  if (both || program->Mode == SUPLA_HVAC_MODE_HEAT) {
    const int top = both ? maximum - kHeatCoolOffset : maximum;
    heat = static_cast<std::int16_t>(std::clamp<int>(heat, minimum, top));
  }
  if (both || program->Mode == SUPLA_HVAC_MODE_COOL) {
    const int bottom = both ? heat + kHeatCoolOffset : minimum;
    cool = static_cast<std::int16_t>(std::clamp<int>(cool, bottom, maximum));
  }
  program->SetpointTemperatureHeat = heat;
  program->SetpointTemperatureCool = cool;
  // NOLINTEND(cppcoreguidelines-pro-type-union-access)
  return heat != before_heat || cool != before_cool;
}

GatewayHvac::GatewayHvac(int channel_number, std::uint8_t subdevice_id,
                         int main_thermometer_channel) {
  addPrimaryOutput(&heat_output_);
  addSecondaryOutput(&cool_output_);
  setHeatCoolSupported(true);  // onInit picks HVAC_THERMOSTAT_HEAT_COOL (BR2.1)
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
  if (isWeeklyScheduleEnabled()) {
    return;  // setTargetMode(mode, false) would switch the schedule off (BR3.3)
  }
  // applyNewRuntimeSettings ends a countdown ("cool for one hour"), so the
  // confirmation of the very command that started it must not go through it.
  if (isCountdownEnabled() && settings.mode == getMode()) {
    setTemperatureSetpointHeat(settings.heat);
    setTemperatureSetpointCool(settings.cool);
    return;
  }
  const bool resumes_schedule = CountdownResumesSchedule();
  const time_t ends = getCountDownTimerEnds();
  const THVACValue restore = getCountdownRestoreValue();
  applyNewRuntimeSettings(settings.mode, settings.heat, settings.cool);
  if (resumes_schedule) {  // another mode ends a countdown, but never the schedule behind it
    setExternalCountdownTimer(ends, restore);
    getChannel()->setHvacFlagCountdownTimer(true);
  }
}

bool GatewayHvac::CountdownResumesSchedule() {
  return isCountdownEnabled() &&
         getCountdownRestoreValue().Mode == SUPLA_HVAC_MODE_CMD_WEEKLY_SCHEDULE;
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

void GatewayHvac::SetCaption(const std::string& caption) {
  getChannel()->setInitialCaption(caption.c_str());
}

void GatewayHvac::SetRange(const SetpointRules& rules) {
  if (!rules.minimum || !rules.maximum) {
    return;
  }
  const std::int16_t minimum = ToCentidegrees(*rules.minimum);
  const std::int16_t maximum = ToCentidegrees(*rules.maximum);
  if (maximum - minimum < kHeatCoolOffset ||
      (minimum == getTemperatureRoomMin() && maximum == getTemperatureRoomMax())) {
    return;
  }
  // The defaults win over a stored configuration in onLoadConfig.
  setDefaultTemperatureRoomMin(SUPLA_CHANNELFNC_HVAC_THERMOSTAT_HEAT_COOL, minimum);
  setDefaultTemperatureRoomMax(SUPLA_CHANNELFNC_HVAC_THERMOSTAT_HEAT_COOL, maximum);
  setTemperatureRoomMin(minimum);
  setTemperatureRoomMax(maximum);
  if (isInitDone()) {  // a device that came back or got another profile
    KeepStoredScheduleInRange();
    triggerSetChannelConfig(SUPLA_CONFIG_TYPE_DEFAULT);
  }
}

Supla::ApplyConfigResult GatewayHvac::applyChannelConfig(TSD_ChannelConfig* config, bool local) {
  if (config != nullptr && config->ConfigType == SUPLA_CONFIG_TYPE_WEEKLY_SCHEDULE &&
      config->ConfigSize >= sizeof(TChannelConfig_WeeklySchedule)) {
    TChannelConfig_WeeklySchedule week = {};
    std::memcpy(&week, &config->Config, sizeof(week));
    if (KeepInRange(&week, getTemperatureRoomMin(), getTemperatureRoomMax())) {
      std::memcpy(&config->Config, &week, sizeof(week));
    }
  }
  return HvacBase::applyChannelConfig(config, local);
}

void GatewayHvac::KeepStoredScheduleInRange() {
  auto* config = Supla::Storage::ConfigInstance();
  if (config == nullptr) {
    return;
  }
  std::array<char, SUPLA_CONFIG_MAX_KEY_SIZE> key{};
  generateKey(key.data(), static_cast<const char*>(Supla::ConfigTag::HvacWeeklyCfgTag));
  TChannelConfig_WeeklySchedule week = {};
  std::array<char, sizeof(week)> blob{};
  if (config->getBlobSize(key.data()) != static_cast<int>(blob.size()) ||
      !config->getBlob(key.data(), blob.data(), blob.size())) {
    return;
  }
  std::memcpy(&week, blob.data(), blob.size());
  if (KeepInRange(&week, getTemperatureRoomMin(), getTemperatureRoomMax())) {
    std::memcpy(blob.data(), &week, blob.size());
    if (config->setBlob(key.data(), blob.data(), blob.size())) {
      config->saveWithDelay(kScheduleSaveDelayMs);
    }
  }
}

void GatewayHvac::onLoadConfig(SuplaDeviceClass* device) {
  HvacBase::onLoadConfig(device);
  KeepStoredScheduleInRange();  // the library reads the schedule later, when it needs it
  auto* config = Supla::Storage::ConfigInstance();
  if (config == nullptr) {
    return;
  }
  std::array<char, SUPLA_CONFIG_MAX_KEY_SIZE> key{};
  generateKey(key.data(), kScheduleKey);
  std::uint8_t enabled = 0;
  schedule_saved_ = config->getUInt8(key.data(), &enabled) && enabled == 1;
  if (schedule_saved_) {
    setWeeklyScheduleEnabled(true);  // onInit then applies the current program
  }
}

void GatewayHvac::iterateAlways() {
  HvacBase::iterateAlways();
  // A countdown is not kept over a restart; the schedule it returns to is.
  const bool enabled = isWeeklyScheduleEnabled() || CountdownResumesSchedule();
  auto* config = Supla::Storage::ConfigInstance();
  if (enabled == schedule_saved_ || config == nullptr) {
    return;
  }
  std::array<char, SUPLA_CONFIG_MAX_KEY_SIZE> key{};
  generateKey(key.data(), kScheduleKey);
  if (config->setUInt8(key.data(), enabled ? 1 : 0)) {
    schedule_saved_ = enabled;
    config->saveWithDelay(kScheduleSaveDelayMs);
  }
}

bool GatewayHvac::ScheduleEnabled() { return isWeeklyScheduleEnabled(); }

std::optional<ProgramPoint> GatewayHvac::CurrentProgram() {
  if (!isWeeklyScheduleEnabled() || !Supla::Clock::IsReady()) {
    return std::nullopt;
  }
  ProgramPoint point;
  point.id = getCurrentProgramId();
  point.mode = getCurrentProgram().Mode;
  return point;
}

std::optional<ScheduleView> GatewayHvac::Schedule() {
  // HVAC_THERMOSTAT_HEAT_COOL has only the main schedule (no alt schedule).
  ScheduleView view;
  view.enabled = isWeeklyScheduleEnabled();
  for (int id = 1; id <= SUPLA_WEEKLY_SCHEDULE_PROGRAMS_MAX_SIZE; ++id) {
    const TWeeklyScheduleProgram program = getProgramById(id);
    if (program.Mode != SUPLA_HVAC_MODE_NOT_SET) {
      // The set points are members of a union in the SUPLA protocol structure.
      // NOLINTBEGIN(cppcoreguidelines-pro-type-union-access)
      view.programs.push_back(ProgramView(id, program.Mode, program.SetpointTemperatureHeat,
                                          program.SetpointTemperatureCool));
      // NOLINTEND(cppcoreguidelines-pro-type-union-access)
    }
  }
  view.days =
      DaysFromQuarters([this](int index) { return getWeeklyScheduleProgramId(nullptr, index); });
  return view;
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

void GatewayThermometer::SetCaption(const std::string& caption) {
  getChannel()->setInitialCaption(caption.c_str());
}

}  // namespace gateway
