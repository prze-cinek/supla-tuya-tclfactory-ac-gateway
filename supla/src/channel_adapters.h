// SPDX-License-Identifier: MIT
// Channel adapters: the one place that turns a bridge channel kind into a
// supla-device channel and back (ENT-U6-4; U6 BR1.2, BR1.4, BR2.5-BR2.7;
// LC-U6-4, SCD-U6-2).
//
//   kind          channel                         value
//   switch        GatewayRelay (VirtualRelay)     bool <-> on/off
//   level         GatewayDimmer (ChannelElement)  value i of n <-> round(100*(i+1)/n) %
//   measurement   VirtualHygroMeter               features.humidity_current -> humidity
//
// The adapters are chosen from one table kind -> factory (kAdapters in the .cc).
// A dedicated SUPLA channel type later is one new adapter class and one row.
// Apply() is the "apply" mode: it shows the confirmed value and is never seen as
// a change by Read(); a change from SUPLA Cloud shows in Read() until the next
// Apply(). An inactive channel (active: false) exists and stays offline.

#ifndef SUPLA_SRC_CHANNEL_ADAPTERS_H_
#define SUPLA_SRC_CHANNEL_ADAPTERS_H_

#include <supla/control/virtual_relay.h>
#include <supla/sensor/virtual_hygromometer.h>

#include <cstddef>
#include <cstdint>
#include <memory>
#include <optional>
#include <string>
#include <string_view>
#include <vector>

#include "bridge_client.h"
#include "gateway_dimmer.h"

namespace gateway {

// SUPLA channel type and function of a channel (for the channel registry).
struct ChannelKind {
  std::int32_t type = 0;
  std::int32_t function = 0;
};

bool operator==(const ChannelKind& left, const ChannelKind& right);

ChannelKind HvacChannelKind();
ChannelKind ThermometerChannelKind();
// nullopt: no adapter for this kind and function (BR2.6: one warning, no channel).
std::optional<ChannelKind> ExtraChannelKind(const ExtraChannel& spec);
// The bridge kind of a registered channel type ("" for HVAC, thermometer, unknown).
std::string ExtraKindOfType(std::int32_t type);

// Brightness of value index of count values: round(100 * (index + 1) / count).
int LevelBrightness(std::size_t index, std::size_t count);
// The value nearest to the brightness (a tie takes the higher one); nullopt for none.
std::optional<std::size_t> LevelIndex(int brightness, std::size_t count);

// A level value with this name is the slider turned off (brightness 0); the other
// values share 1-100 % (for example a fresh-air fan: off, low, medium, high, auto).
inline constexpr std::string_view kLevelOffValue = "off";

class ExtraChannelPort {
 public:
  ExtraChannelPort() = default;
  virtual ~ExtraChannelPort() = default;
  ExtraChannelPort(const ExtraChannelPort&) = delete;
  ExtraChannelPort& operator=(const ExtraChannelPort&) = delete;
  ExtraChannelPort(ExtraChannelPort&&) = delete;
  ExtraChannelPort& operator=(ExtraChannelPort&&) = delete;

  // The bridge description (values of a level); again when a placeholder is pinned.
  virtual void Bind(const ExtraChannel& spec) = 0;
  // Shows the confirmed value without a command; nullopt keeps what is shown.
  virtual void Apply(const std::optional<ExtraValue>& confirmed) = 0;
  // The value the channel holds now (a change from SUPLA Cloud shows here).
  virtual std::optional<ExtraValue> Read() = 0;
  virtual void SetOnline(bool online) = 0;
  // Name SUPLA Cloud gives the channel when it has none yet (initial caption).
  virtual void SetCaption(const std::string& caption) = 0;
};

// The initial caption of a channel: the device name and a label of the function
// ("" for the HVAC channel, "temperature" for the main thermometer).
std::string ChannelCaption(const std::string& device_name, const std::string& function);

// The adapter for spec from the kind table; null when there is none.
std::unique_ptr<ExtraChannelPort> CreateAdapter(const ExtraChannel& spec, int channel_number,
                                                std::uint8_t subdevice_id);

// VirtualRelay that keeps the confirmed state over onInit (Relay::onInit would
// turn it off) and shows a state without the turn-on path of a relay.
class GatewayRelay : public Supla::Control::VirtualRelay {
 public:
  void onInit() override;
  void Show(bool on);
};

class SwitchAdapter : public ExtraChannelPort {
 public:
  SwitchAdapter(int channel_number, std::uint8_t subdevice_id);
  void Bind(const ExtraChannel& spec) override;
  void Apply(const std::optional<ExtraValue>& confirmed) override;
  std::optional<ExtraValue> Read() override;
  void SetOnline(bool online) override;
  void SetCaption(const std::string& caption) override;
  GatewayRelay& Relay() { return relay_; }

 private:
  GatewayRelay relay_;
};

class LevelAdapter : public ExtraChannelPort {
 public:
  LevelAdapter(int channel_number, std::uint8_t subdevice_id);
  void Bind(const ExtraChannel& spec) override;
  void Apply(const std::optional<ExtraValue>& confirmed) override;
  std::optional<ExtraValue> Read() override;
  void SetOnline(bool online) override;
  void SetCaption(const std::string& caption) override;
  GatewayDimmer& Dimmer() { return dimmer_; }

 private:
  GatewayDimmer dimmer_;
  std::vector<std::string> values_;  // the scale, without the "off" value
  bool has_off_ = false;
};

class MeasurementAdapter : public ExtraChannelPort {
 public:
  MeasurementAdapter(int channel_number, std::uint8_t subdevice_id);
  void Bind(const ExtraChannel& spec) override;
  void Apply(const std::optional<ExtraValue>& confirmed) override;
  std::optional<ExtraValue> Read() override;
  void SetOnline(bool online) override;
  void SetCaption(const std::string& caption) override;
  Supla::Sensor::VirtualHygroMeter& Meter() { return meter_; }

 private:
  Supla::Sensor::VirtualHygroMeter meter_;
  std::optional<double> shown_;
};

}  // namespace gateway

#endif  // SUPLA_SRC_CHANNEL_ADAPTERS_H_
