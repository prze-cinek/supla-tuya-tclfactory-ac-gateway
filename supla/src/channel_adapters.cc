// SPDX-License-Identifier: MIT
#include "channel_adapters.h"

#include <supla-common/proto.h>

#include <algorithm>
#include <array>
#include <cstdlib>
#include <memory>
#include <optional>
#include <string>
#include <string_view>
#include <utility>
#include <variant>
#include <vector>

namespace gateway {
namespace {

constexpr const char* kHumidityFunction = "features.humidity_current";
constexpr int kPercent = 100;

using Factory = std::unique_ptr<ExtraChannelPort> (*)(int channel_number,
                                                      std::uint8_t subdevice_id);

struct AdapterRow {
  const char* kind = nullptr;
  const char* function = nullptr;  // nullptr: any function of the kind
  ChannelKind channel;
  Factory make = nullptr;
};

template <typename Adapter>
std::unique_ptr<ExtraChannelPort> Make(int channel_number, std::uint8_t subdevice_id) {
  return std::make_unique<Adapter>(channel_number, subdevice_id);
}

// The kind table (SCD-U6-2).
const std::array<AdapterRow, 3> kAdapters = {{
    {"switch",
     nullptr,
     {SUPLA_CHANNELTYPE_RELAY, SUPLA_CHANNELFNC_POWERSWITCH},
     &Make<SwitchAdapter>},
    {"level", nullptr, {SUPLA_CHANNELTYPE_DIMMER, SUPLA_CHANNELFNC_DIMMER}, &Make<LevelAdapter>},
    {"measurement",
     kHumidityFunction,
     {SUPLA_CHANNELTYPE_HUMIDITYSENSOR, SUPLA_CHANNELFNC_HUMIDITY},
     &Make<MeasurementAdapter>},
}};

const AdapterRow* RowFor(const ExtraChannel& spec) {
  const auto* const found =
      std::find_if(kAdapters.begin(), kAdapters.end(), [&spec](const auto& row) {
        return spec.kind == row.kind && (row.function == nullptr || spec.function == row.function);
      });
  return found == kAdapters.end() ? nullptr : &*found;
}

void SetState(Supla::Channel* channel, bool online) {
  if (online) {
    channel->setStateOnline();
  } else {
    channel->setStateOffline();
  }
}

void Place(Supla::Channel* channel, int channel_number, std::uint8_t subdevice_id) {
  channel->setChannelNumber(channel_number);
  channel->setSubDeviceId(subdevice_id);
  channel->setStateOffline();
}

}  // namespace

bool operator==(const ChannelKind& left, const ChannelKind& right) {
  return left.type == right.type && left.function == right.function;
}

ChannelKind HvacChannelKind() {
  return {SUPLA_CHANNELTYPE_HVAC, SUPLA_CHANNELFNC_HVAC_THERMOSTAT_HEAT_COOL};
}

ChannelKind ThermometerChannelKind() {
  return {SUPLA_CHANNELTYPE_THERMOMETER, SUPLA_CHANNELFNC_THERMOMETER};
}

std::optional<ChannelKind> ExtraChannelKind(const ExtraChannel& spec) {
  const AdapterRow* row = RowFor(spec);
  if (row == nullptr) {
    return std::nullopt;
  }
  return row->channel;
}

std::string ExtraKindOfType(std::int32_t type) {
  for (const auto& row : kAdapters) {
    if (row.channel.type == type) {
      return row.kind;
    }
  }
  return "";
}

std::string ChannelCaption(const std::string& device_name, const std::string& function) {
  // Polish labels: the captions show in the SUPLA app of the user.
  static const std::array<std::pair<std::string_view, std::string_view>, 5> kLabels{{
      {"temperature", "temperatura"},
      {"fan_speed", "wentylator"},
      {"swing", "nawiew (swing)"},
      {"features.fresh_fan", "świeże powietrze"},
      {"features.humidity_current", "wilgotność"},
  }};
  if (function.empty()) {
    return device_name;
  }
  std::string label;
  for (const auto& [key, text] : kLabels) {
    if (function == key) {
      label = std::string{text};
      break;
    }
  }
  if (label.empty()) {
    constexpr std::string_view kFeatures = "features.";
    label = function.rfind(kFeatures, 0) == 0 ? function.substr(kFeatures.size()) : function;
    std::replace(label.begin(), label.end(), '_', ' ');
  }
  return device_name + " - " + label;
}

int LevelBrightness(std::size_t index, std::size_t count) {
  if (count == 0) {
    return 0;
  }
  const std::size_t percent = kPercent;
  const std::size_t value = (2 * percent * (index + 1) + count) / (2 * count);
  return std::min(static_cast<int>(value), kPercent);
}

std::optional<std::size_t> LevelIndex(int brightness, std::size_t count) {
  if (count == 0) {
    return std::nullopt;
  }
  std::size_t best = 0;
  int best_distance = kPercent + 1;
  for (std::size_t index = 0; index < count; ++index) {
    const int distance = std::abs(LevelBrightness(index, count) - brightness);
    if (distance <= best_distance) {  // <=: a tie takes the higher value
      best = index;
      best_distance = distance;
    }
  }
  return best;
}

std::unique_ptr<ExtraChannelPort> CreateAdapter(const ExtraChannel& spec, int channel_number,
                                                std::uint8_t subdevice_id) {
  const AdapterRow* row = RowFor(spec);
  if (row == nullptr) {
    return nullptr;
  }
  auto adapter = row->make(channel_number, subdevice_id);
  adapter->Bind(spec);
  return adapter;
}

void GatewayRelay::onInit() {
  const bool keep = state;
  VirtualRelay::onInit();  // turns the relay off (state on init)
  Show(keep);
}

void GatewayRelay::Show(bool on) {
  state = on;
  channel.setNewValue(on);
}

SwitchAdapter::SwitchAdapter(int channel_number, std::uint8_t subdevice_id) {
  relay_.getChannel()->setDefaultFunction(SUPLA_CHANNELFNC_POWERSWITCH);
  Place(relay_.getChannel(), channel_number, subdevice_id);
  relay_.Show(false);
}

void SwitchAdapter::Bind(const ExtraChannel& /*spec*/) {}

void SwitchAdapter::Apply(const std::optional<ExtraValue>& confirmed) {
  if (confirmed) {
    if (const auto* on = std::get_if<bool>(&*confirmed)) {
      relay_.Show(*on);
    }
  }
}

std::optional<ExtraValue> SwitchAdapter::Read() { return ExtraValue(relay_.isOn()); }

void SwitchAdapter::SetOnline(bool online) { SetState(relay_.getChannel(), online); }

void SwitchAdapter::SetCaption(const std::string& caption) {
  relay_.getChannel()->setInitialCaption(caption.c_str());
}

LevelAdapter::LevelAdapter(int channel_number, std::uint8_t subdevice_id)
    : dimmer_(channel_number, subdevice_id) {}

void LevelAdapter::Bind(const ExtraChannel& spec) {
  values_.clear();
  has_off_ = false;
  for (const auto& value : spec.values) {
    if (value == kLevelOffValue) {
      has_off_ = true;  // the slider turned off, not a step of the scale
    } else {
      values_.push_back(value);
    }
  }
}

void LevelAdapter::Apply(const std::optional<ExtraValue>& confirmed) {
  if (!confirmed) {
    return;
  }
  const auto* name = std::get_if<std::string>(&*confirmed);
  if (name == nullptr) {
    return;
  }
  if (has_off_ && *name == kLevelOffValue) {
    dimmer_.Show(0);
    return;
  }
  const auto found = std::find(values_.begin(), values_.end(), *name);
  if (found == values_.end()) {
    return;  // not a value of the profile: the shown value stays
  }
  const auto index = static_cast<std::size_t>(found - values_.begin());
  dimmer_.Show(LevelBrightness(index, values_.size()));
}

std::optional<ExtraValue> LevelAdapter::Read() {
  if (has_off_ && dimmer_.Requested() == 0) {
    return ExtraValue(std::string{kLevelOffValue});
  }
  const auto index = LevelIndex(dimmer_.Requested(), values_.size());
  if (!index) {
    if (has_off_) {
      return ExtraValue(std::string{kLevelOffValue});
    }
    return std::nullopt;
  }
  return ExtraValue(values_.at(*index));
}

void LevelAdapter::SetOnline(bool online) { SetState(dimmer_.getChannel(), online); }

void LevelAdapter::SetCaption(const std::string& caption) {
  dimmer_.getChannel()->setInitialCaption(caption.c_str());
}

MeasurementAdapter::MeasurementAdapter(int channel_number, std::uint8_t subdevice_id) {
  Place(meter_.getChannel(), channel_number, subdevice_id);
  meter_.getChannel()->setNewValue(TEMPERATURE_NOT_AVAILABLE, HUMIDITY_NOT_AVAILABLE);
}

void MeasurementAdapter::Bind(const ExtraChannel& /*spec*/) {}

void MeasurementAdapter::Apply(const std::optional<ExtraValue>& confirmed) {
  std::optional<double> humidity;
  if (confirmed) {
    if (const auto* number = std::get_if<double>(&*confirmed)) {
      humidity = *number;
    }
  }
  shown_ = humidity;
  meter_.setValue(humidity.value_or(HUMIDITY_NOT_AVAILABLE));
  // At once: the library refreshes the channel only every refreshIntervalMs.
  meter_.getChannel()->setNewValue(TEMPERATURE_NOT_AVAILABLE, meter_.getHumi());
}

std::optional<ExtraValue> MeasurementAdapter::Read() {
  if (!shown_) {
    return std::nullopt;
  }
  return ExtraValue(*shown_);
}

void MeasurementAdapter::SetOnline(bool online) { SetState(meter_.getChannel(), online); }

void MeasurementAdapter::SetCaption(const std::string& caption) {
  meter_.getChannel()->setInitialCaption(caption.c_str());
}

}  // namespace gateway
