// SPDX-License-Identifier: MIT
#include "app.h"

#include <algorithm>
#include <set>
#include <string>
#include <utility>
#include <vector>

#include "mode_map.h"

namespace gateway {
namespace {

constexpr const char* kModule = "app";
// How often the weekly schedules are compared with the last ones sent.
constexpr std::uint64_t kScheduleCheckMs = 5000;
constexpr std::uint64_t kRoomCheckMs = 5000;

// SuplaDevice.h status codes used below (kept here so the mapping is testable alone).
constexpr int kStatusUnknownServerAddress = 3;
constexpr int kStatusInitialized = 5;
constexpr int kStatusServerDisconnected = 6;
constexpr int kStatusNetworkDisconnected = 8;
constexpr int kStatusRegisterInProgress = 10;
constexpr int kStatusRegisteredAndReady = 17;
constexpr int kStatusTemporarilyUnavailable = 21;
constexpr int kStatusProtocolVersionError = 24;
constexpr int kStatusBadCredentials = 25;
constexpr int kStatusChannelConflict = 27;
constexpr int kStatusDeviceIsDisabled = 28;
constexpr int kStatusRegistrationDisabled = 31;
constexpr int kStatusInvalidAuthkey = 33;

constexpr int kMaxChannelNumber = ChannelRegistry::kMaxChannelNumber;
constexpr int kFirstExtraOffset = 2;
constexpr const char* kChannelConflict = "channel_conflict";
constexpr const char* kChannelSetChanged = "channel_set_changed";

CloudStatus MakeStatus(const char* cloud, const char* registration, std::string error = "") {
  CloudStatus status;
  status.cloud_connection = cloud;
  status.registration = registration;
  status.last_error = std::move(error);
  return status;
}

std::optional<ExtraValue> ExtraOf(const HvacState& state, const std::string& function) {
  const auto found = state.extras.find(function);
  if (found == state.extras.end()) {
    return std::nullopt;
  }
  return found->second;
}

std::string KeysOf(const HvacState& changes) {
  std::vector<std::string> keys;
  if (changes.power) {
    keys.emplace_back("power");
  }
  if (changes.mode) {
    keys.emplace_back("mode");
  }
  if (changes.target_temperature) {
    keys.emplace_back("target_temperature");
  }
  for (const auto& [function, value] : changes.extras) {
    keys.push_back(function);
  }
  std::string text;
  for (const auto& key : keys) {
    text += (text.empty() ? "" : ",") + key;
  }
  return text;
}

bool IsOffMode(int mode) { return mode == SUPLA_HVAC_MODE_OFF || mode == SUPLA_HVAC_MODE_NOT_SET; }

bool SameChannel(const RegisteredChannel& left, const RegisteredChannel& right) {
  return left == right;  // number, type, function and subdevice
}

}  // namespace

bool operator==(const CloudStatus& left, const CloudStatus& right) {
  return left.cloud_connection == right.cloud_connection &&
         left.registration == right.registration && left.last_error == right.last_error;
}

bool operator!=(const CloudStatus& left, const CloudStatus& right) { return !(left == right); }

bool IsRejected(const CloudStatus& status) {
  return status.registration.rfind("rejected_", 0) == 0;
}

AppConfig ConfigFromEnvironment(const std::function<const char*(const char*)>& lookup) {
  auto value = [&lookup](const char* name) {
    const char* text = lookup(name);
    return std::string(text == nullptr ? "" : text);
  };
  AppConfig config;
  config.email = value("SUPLA_EMAIL");
  config.server = value("SUPLA_SERVER");
  if (const auto data_dir = value("GATEWAY_DATA_DIR"); !data_dir.empty()) {
    config.data_dir = data_dir;
  }
  if (const auto socket = value("GATEWAY_BRIDGE_SOCKET"); !socket.empty()) {
    config.bridge_socket = socket;
  }
  config.level = ParseLevel(lookup("GATEWAY_LOG_LEVEL"));
  return config;
}

CloudStatus StatusFromCode(int code) {
  switch (code) {
    case kStatusRegisteredAndReady:
      return MakeStatus("connected", "registered");
    case kStatusRegisterInProgress:
    case kStatusInitialized:
      return MakeStatus("connecting", "pending");
    case kStatusServerDisconnected:
    case kStatusNetworkDisconnected:
      return MakeStatus("disconnected", "pending");
    case kStatusTemporarilyUnavailable:
      return MakeStatus("disconnected", "pending", "temporarily_unavailable");
    case kStatusUnknownServerAddress:
      return MakeStatus("disconnected", "error", "unknown_server_address");
    case kStatusRegistrationDisabled:
      return MakeStatus("disconnected", "rejected_registration_disabled", "registration_disabled");
    case kStatusBadCredentials:
    case kStatusInvalidAuthkey:
      return MakeStatus("disconnected", "rejected_device_removed", "bad_credentials");
    case kStatusChannelConflict:
      return MakeStatus("disconnected", "error", kChannelConflict);
    case kStatusDeviceIsDisabled:
      return MakeStatus("disconnected", "error", "device_disabled");
    default:
      return MakeStatus("disconnected", "error", "status_" + std::to_string(code));
  }
}

CloudStatus StatusFromStartup(const StartupResult& result) {
  const std::string code = StartupLastError(result);
  if (result.outcome == StartupOutcome::kRejected &&
      result.marker.state == MarkerState::kRejected) {
    const bool disabled = result.marker.reason == RejectionReason::kRegistrationDisabled;
    return MakeStatus("disconnected",
                      disabled ? "rejected_registration_disabled" : "rejected_device_removed",
                      code);
  }
  if (result.outcome == StartupOutcome::kReady) {
    return MakeStatus("disconnected", "pending");
  }
  return MakeStatus("disconnected", "error", code);
}

const std::vector<std::string>& LastErrorCodes() {
  static const std::vector<std::string> codes = {
      kChannelConflict,           "registration_disabled",
      "bad_credentials",          "device_disabled",
      "temporarily_unavailable",  "unknown_server_address",
      "identity_error",           "start_failed",
      "channel_registry_corrupt", "identity_corrupt",
      "identity_missing",         "rejected_marker_unreadable",
      "reset_in_progress",        kChannelSetChanged,
  };
  return codes;
}

GatewayApp::GatewayApp(AppConfig config, SuplaPlatform* platform, std::uint64_t start_ms,
                       BridgeClientOptions bridge_options, AppContext context)
    : config_(std::move(config)),
      platform_(platform),
      context_(std::move(context)),
      files_(context_.files != nullptr ? context_.files : &DefaultFileSystem()),
      bridge_(
          config_.bridge_socket, [this](const BridgeMessage& message) { OnMessage(message); },
          [this](bool connected) { OnConnection(connected); }, bridge_options),
      command_prefix_("s" + std::to_string(start_ms) + "-") {
  GlobalRedactor().Add(config_.email);
  if (context_.startup) {
    const auto& startup = *context_.startup;
    if (startup.outcome == StartupOutcome::kBlocked) {
      blocked_ = true;
      status_ = StatusFromStartup(startup);
    } else if (startup.outcome == StartupOutcome::kRejected) {
      frozen_ = true;  // never connects to SUPLA Cloud (BR5.2)
      status_ = StatusFromStartup(startup);
    }
  }
}

void GatewayApp::Iterate(std::uint64_t now_ms) {
  now_ms_ = now_ms;
  bridge_.Iterate(now_ms);
  if (blocked_) {
    if (!first_iterate_ms_) {
      first_iterate_ms_ = now_ms;
    }
    if (!exit_code_ &&
        (blocked_reported_ || now_ms - *first_iterate_ms_ >= context_.blocked_welcome_wait_ms)) {
      exit_code_ = kExitBlocked;
    }
    return;
  }
  if (began_ && !frozen_) {
    platform_->Iterate();
    if (platform_->TakeUpdateQuestion() && !bridge_.Send(CheckUpdateMessage())) {
      platform_->AnswerUpdate({"error", "", ""});
    }
    CheckProtocolVersion();
    const CloudStatus status = WithConflict(StatusFromCode(platform_->Status()));
    if (status.registration != "registered") {
      for (auto& [id, device] : devices_) {
        device.details_sent = false;
      }
      registry_recorded_ = false;
    }
    if (IsRejected(status)) {
      OnRejected(status);
    } else {
      Report(status, false);
      if (status.registration == "registered") {
        RecordRegistered();
        SendNextSubdeviceDetails();
      }
    }
  }
  if (channels_created_) {
    PollUserChanges(now_ms);
    ExpireCommands(now_ms);
    SendSchedules(now_ms);
    SendRoomReadings(now_ms);
  }
  TickChannelSet(now_ms);
}

void GatewayApp::CheckProtocolVersion() {
  if (legacy_protocol_ || platform_->Status() != kStatusProtocolVersionError) {
    return;
  }
  legacy_protocol_ = true;
  Log(Level::kWarning, kModule,
      "SUPLA server refused protocol " + std::to_string(kSuplaProtocolVersion) +
          ", connecting again with protocol " + std::to_string(kSuplaLegacyProtocolVersion));
  for (auto& room : rooms_) {
    room.source.reset();
  }
  platform_->UseLegacyProtocol();
}

void GatewayApp::OnRoomSensors(const std::vector<RoomSensor>& sensors) {
  if (sensors == room_sensors_) {
    return;
  }
  room_sensors_ = sensors;
  if (began_ && !exit_code_) {
    Log(Level::kInfo, kModule, "room thermometers changed, restarting");
    exit_code_ = kExitChannelSetChanged;
  }
}

void GatewayApp::StartRoomSensors() {
  if (room_sensors_.empty()) {
    return;
  }
  const bool enabled = platform_->EnableSupLan();
  if (!enabled) {
    Log(Level::kError, kModule, "SupLAN not available, room thermometers are not read");
  }
  for (const auto& sensor : room_sensors_) {
    rooms_.push_back(
        {sensor.device_id, enabled ? platform_->CreateRoomSource(sensor) : nullptr, std::nullopt});
    Log(Level::kInfo, kModule,
        "room thermometer device=" + sensor.device_id +
            " channel_id=" + std::to_string(sensor.channel_id) +
            " via=" + (sensor.through_server ? "server" : "lan"));
  }
}

void GatewayApp::SendRoomReadings(std::uint64_t now_ms) {
  if (!bridge_.Connected() || (rooms_checked_ms_ && now_ms - *rooms_checked_ms_ < kRoomCheckMs)) {
    return;
  }
  rooms_checked_ms_ = now_ms;
  for (auto& room : rooms_) {
    RoomReading reading;
    reading.access = "unsupported";
    if (room.source) {
      reading = room.source->Read();
    }
    const bool same = room.sent && room.sent->access == reading.access &&
                      room.sent->temperature == reading.temperature &&
                      room.sent->received_ms == reading.received_ms;
    if (!same && bridge_.Send(RoomReadingMessage(room.device_id, reading))) {
      room.sent = reading;
    }
  }
}

void GatewayApp::SendSchedules(std::uint64_t now_ms) {
  // Only after registration: then the library has the schedule SUPLA Cloud sent.
  if (!bridge_.Connected() || status_.registration != "registered") {
    return;
  }
  if (schedule_checked_ms_ && now_ms - *schedule_checked_ms_ < kScheduleCheckMs) {
    return;
  }
  schedule_checked_ms_ = now_ms;
  for (auto& [id, device] : devices_) {
    if (!device.port || device.removed) {
      continue;
    }
    const std::optional<ScheduleView> schedule = device.port->Schedule();
    if (!schedule || (device.schedule_sent && *device.schedule_sent == *schedule)) {
      continue;
    }
    if (bridge_.Send(ScheduleMessage(id, *schedule))) {
      device.schedule_sent = schedule;
      Log(Level::kDebug, kModule,
          "weekly schedule sent device=" + id + " enabled=" + (schedule->enabled ? "1" : "0") +
              " programs=" + std::to_string(schedule->programs.size()));
    }
  }
}

void GatewayApp::Stop() { bridge_.Disconnect(); }

void GatewayApp::Shutdown() {
  if (!blocked_ && !platform_->PrepareForShutdown()) {
    Log(Level::kError, kModule, "configuration not saved before exit");
  }
  bridge_.Disconnect();
}

void GatewayApp::OnRejected(const CloudStatus& status) {
  const RejectionReason reason = status.registration == "rejected_registration_disabled"
                                     ? RejectionReason::kRegistrationDisabled
                                     : RejectionReason::kDeviceRemoved;
  const RejectionMarker marker(files_, SuplaDirectory(config_.data_dir));
  const WriteResult written = marker.Write(reason, UtcTimestamp());
  if (!Written(written)) {
    Log(Level::kError, kModule,
        marker.Path() + ": rejection marker not saved (" + Describe(written) +
            "); this process still does not connect again");
  }
  Report(status, false);
  frozen_ = true;
  Log(Level::kWarning, kModule,
      "SUPLA server rejected the gateway; no further registration attempts, identity kept");
}

void GatewayApp::OnConnection(bool connected) {
  if (connected) {
    Report(status_, true);
    if (blocked_) {
      blocked_reported_ = true;
    }
    return;
  }
  schedule_checked_ms_.reset();
  rooms_checked_ms_.reset();
  for (auto& room : rooms_) {
    room.sent.reset();
  }
  for (auto& [id, device] : devices_) {
    device.schedule_sent.reset();  // the gateway gets it again after the next hello
    SetDeviceOnline(&device, false);
    if (device.pending_command) {
      device.pending_command.reset();
      device.deduper.OnFinished();
      ApplyConfirmed(&device);
    }
  }
}

void GatewayApp::OnMessage(const BridgeMessage& message) {
  if (blocked_ && message.type != MessageType::kWelcome) {
    return;
  }
  switch (message.type) {
    case MessageType::kWelcome:
      command_wait_ms_ = static_cast<std::uint64_t>((message.command_confirm_s + 2.0) * 1000.0);
      if (!began_) {
        platform_->SetGateway(message.gateway_version, message.update_check);
      }
      break;
    case MessageType::kSnapshot:
      if (!channels_created_) {
        CreateChannels(message.devices);
        StartCloud();
      } else {
        OnLaterSnapshot(message.devices);
      }
      break;
    case MessageType::kDeviceAdded:
      if (channels_created_ && !message.devices.empty()) {
        OnDeviceAdded(message.devices.front());
      }
      break;
    case MessageType::kDeviceRemoved:
      OnDeviceRemoved(message.device_id);
      break;
    case MessageType::kStateUpdate:
      UpdateDevice(message.device_id, message.state, message.connection_state);
      break;
    case MessageType::kCommandResult:
      FinishCommand(message);
      break;
    case MessageType::kUpdateInfo:
      platform_->AnswerUpdate({message.update_result, message.version, message.url});
      break;
    case MessageType::kRoomSensors:
      OnRoomSensors(message.room_sensors);
      break;
    case MessageType::kError:
      Log(Level::kWarning, kModule, "bridge error code=" + message.code + " " + message.text);
      break;
    case MessageType::kHeartbeat:
    case MessageType::kOther:
      break;
  }
}

// --- channel plan --------------------------------------------------------------------

std::vector<GatewayApp::Planned> GatewayApp::PlanFor(const DeviceEntry& entry) {
  std::vector<Planned> plan;
  auto add = [this, &entry, &plan](Planned::Role role, int offset, const ChannelKind& kind,
                                   std::size_t extra_index) {
    const int number = entry.first_channel + offset;
    if (offset >= entry.range_size || number < 0 || number > kMaxChannelNumber) {
      warn_once_.Log(Level::kError, kModule,
                     "invalid_channel|" + entry.device_id + "|" + std::to_string(offset),
                     "channel offset " + std::to_string(offset) + " of device " + entry.device_id +
                         " is outside its range or above channel " +
                         std::to_string(kMaxChannelNumber) + "; not created");
      return;
    }
    Planned planned;
    planned.role = role;
    planned.channel = {number, kind.type, kind.function, entry.subdevice_id};
    planned.extra_index = extra_index;
    plan.push_back(planned);
  };
  add(Planned::Role::kHvac, 0, HvacChannelKind(), 0);
  if (entry.range_size >= 2) {
    add(Planned::Role::kThermometer, 1, ThermometerChannelKind(), 0);
  }
  for (std::size_t index = 0; index < entry.extra_channels.size(); ++index) {
    const auto& extra = entry.extra_channels[index];
    const auto kind = ExtraChannelKind(extra);
    if (!kind || extra.offset < kFirstExtraOffset) {
      warn_once_.Log(Level::kWarning, kModule,
                     "no_adapter|" + entry.device_id + "|" + extra.function,
                     "no SUPLA channel for " + extra.function + " (kind " + extra.kind +
                         ") of device " + entry.device_id);
      continue;
    }
    add(Planned::Role::kExtra, extra.offset, *kind, index);
  }
  return plan;
}

void GatewayApp::CreateChannels(const std::vector<DeviceEntry>& devices) {
  std::vector<std::pair<DeviceEntry, std::vector<Planned>>> plans;
  std::vector<RegisteredChannel> all;
  std::set<int> numbers;
  for (const auto& entry : devices) {
    std::vector<Planned> plan;
    for (const auto& planned : PlanFor(entry)) {
      if (!numbers.insert(planned.channel.number).second) {
        Log(Level::kError, kModule,
            "channel " + std::to_string(planned.channel.number) + " of device " + entry.device_id +
                " is used twice; not created");
        continue;
      }
      plan.push_back(planned);
      all.push_back(planned.channel);
    }
    plans.emplace_back(entry, std::move(plan));
  }
  RegistryMerge merge;
  if (context_.registry != nullptr) {
    merge = context_.registry->Merge(all);
  } else {
    merge.create = all;
  }
  conflicts_ = merge.conflicts;
  for (const auto& [entry, plan] : plans) {
    BuildDevice(entry, plan, merge.conflicts);
  }
  for (const auto& channel : merge.placeholders) {
    CreatePlaceholder(channel);
  }
  channels_created_ = true;
}

void GatewayApp::BuildDevice(const DeviceEntry& entry, const std::vector<Planned>& plan,
                             const std::vector<int>& skipped) {
  Device device;
  device.entry = entry;
  device.confirmed = entry.state;
  auto is_skipped = [&skipped](const Planned& planned) {
    return std::find(skipped.begin(), skipped.end(), planned.channel.number) != skipped.end();
  };
  int thermometer = kNoThermometer;
  for (const auto& planned : plan) {
    device.planned.push_back(planned.channel);
    if (is_skipped(planned) || planned.role != Planned::Role::kThermometer) {
      continue;
    }
    thermometer = planned.channel.number;
    device.thermometer = platform_->CreateThermometer(thermometer, entry.subdevice_id);
    device.thermometer->SetCaption(ChannelCaption(entry.name, "temperature"));
    device.created.push_back(planned.channel);
  }
  if (entry.range_size < 2) {
    Log(Level::kWarning, kModule,
        "device " + entry.device_id + " has a range of one channel; no main thermometer");
  }
  for (const auto& planned : plan) {
    if (is_skipped(planned) || planned.role == Planned::Role::kThermometer) {
      continue;
    }
    const int number = planned.channel.number;
    if (planned.role == Planned::Role::kHvac) {
      device.port = platform_->CreateHvac(number, entry.subdevice_id, thermometer);
      device.port->SetCaption(ChannelCaption(entry.name, ""));
    } else {
      const auto& spec = entry.extra_channels[planned.extra_index];
      auto port = platform_->CreateExtra(spec, number, entry.subdevice_id);
      if (!port) {
        continue;
      }
      port->SetCaption(ChannelCaption(entry.name, spec.function));
      device.extras.push_back(Extra{spec, number, std::move(port), std::nullopt});
    }
    device.created.push_back(planned.channel);
  }
  FinishDevice(std::move(device));
}

void GatewayApp::FinishDevice(Device device) {
  const auto& entry = device.entry;
  if (device.port) {
    device.port->SetRange(RulesFrom(entry.capabilities));
  }
  ApplyConfirmed(&device);
  ShowTemperature(&device);
  SetDeviceOnline(&device, DeviceOnline(device));
  Log(Level::kInfo, kModule,
      "channels created device=" + entry.device_id + " channels=" +
          std::to_string(device.created.size()) + " first=" + std::to_string(entry.first_channel) +
          " subdevice=" + std::to_string(entry.subdevice_id));
  const std::string id = entry.device_id;
  devices_.erase(id);
  devices_.emplace(id, std::move(device));
}

void GatewayApp::CreatePlaceholder(const RegisteredChannel& channel) {
  Placeholder placeholder;
  placeholder.channel = channel;
  const auto subdevice = static_cast<std::uint8_t>(channel.subdevice_id);
  const ChannelKind kind{channel.type, channel.function};
  if (kind == HvacChannelKind()) {
    int thermometer = kNoThermometer;
    if (context_.registry != nullptr) {
      for (const auto& known : context_.registry->Channels()) {
        if (known.number == channel.number + 1 && known.subdevice_id == channel.subdevice_id &&
            ChannelKind{known.type, known.function} == ThermometerChannelKind()) {
          thermometer = known.number;
        }
      }
    }
    placeholder.hvac = platform_->CreateHvac(channel.number, subdevice, thermometer);
    placeholder.hvac->SetOnline(false);
  } else if (kind == ThermometerChannelKind()) {
    placeholder.thermometer = platform_->CreateThermometer(channel.number, subdevice);
    placeholder.thermometer->SetTemperature(std::nullopt);
    placeholder.thermometer->SetOnline(false);
  } else {
    ExtraChannel spec;
    spec.kind = ExtraKindOfType(channel.type);
    spec.function = spec.kind == "measurement" ? "features.humidity_current" : "";
    spec.active = false;
    placeholder.extra = platform_->CreateExtra(spec, channel.number, subdevice);
    if (!placeholder.extra) {
      Log(Level::kError, kModule,
          "registered channel " + std::to_string(channel.number) + " has type " +
              std::to_string(channel.type) + " the process cannot create; left out");
      return;
    }
    placeholder.extra->SetOnline(false);
  }
  Log(Level::kInfo, kModule,
      "registered channel " + std::to_string(channel.number) +
          " has no device in the snapshot; created offline");
  placeholders_.emplace(channel.number, std::move(placeholder));
}

void GatewayApp::StartCloud() {
  if (frozen_) {
    Log(Level::kWarning, kModule,
        "SUPLA Cloud rejected the gateway earlier; not connecting (" + status_.last_error + ")");
    Report(status_, true);
    return;
  }
  std::string missing;
  if (config_.email.empty()) {
    missing = "SUPLA_EMAIL";
  }
  if (config_.server.empty()) {
    missing += missing.empty() ? "SUPLA_SERVER" : ",SUPLA_SERVER";
  }
  if (!missing.empty()) {
    Log(Level::kWarning, kModule, "SUPLA Cloud not configured, missing " + missing);
    Report(MakeStatus("disconnected", "error", "not_configured: " + missing), true);
    return;
  }
  Identity identity;
  if (context_.startup) {
    if (!context_.startup->identity_present) {
      // StartupGuard was told SUPLA Cloud is not configured and created none.
      Log(Level::kError, kModule, "no SUPLA identity on the volume; not connecting");
      Report(MakeStatus("disconnected", "error", "identity_error"), true);
      return;
    }
    identity = context_.startup->identity;  // StartupGuard loaded and redacted it
  } else {
    const auto loaded = IdentityStore(config_.data_dir).LoadOrCreate();
    if (!IsUsable(loaded)) {
      Log(Level::kError, kModule, loaded.message);
      Report(MakeStatus("disconnected", "error", "identity_error"), true);
      return;
    }
    RedactIdentity(loaded.identity);
    Log(Level::kInfo, kModule, loaded.message);
    identity = loaded.identity;
  }
  StartRoomSensors();
  if (!platform_->Begin(identity, config_.server, config_.email)) {
    Log(Level::kError, kModule, "supla-device did not start");
    Report(MakeStatus("disconnected", "error", "start_failed"), true);
    return;
  }
  began_ = true;
  // Begin() ran onInit of every channel. An HVAC channel without a mode is then
  // turned on by the library in its default mode; without the confirmed state
  // applied again that would go out as a user's command after every start.
  for (auto& [id, device] : devices_) {
    ApplyConfirmed(&device);
  }
  Report(WithConflict(MakeStatus("connecting", "pending")), true);
}

// --- channel set changes ---------------------------------------------------------------

bool GatewayApp::PlanChanged(const Device& device, const std::vector<Planned>& plan) {
  return std::any_of(plan.begin(), plan.end(), [&device](const Planned& planned) {
    return std::none_of(
        device.planned.begin(), device.planned.end(),
        [&planned](const RegisteredChannel& known) { return SameChannel(known, planned.channel); });
  });
}

void GatewayApp::OnLaterSnapshot(const std::vector<DeviceEntry>& devices) {
  std::set<std::string> present;
  for (const auto& entry : devices) {
    present.insert(entry.device_id);
    OnDeviceAdded(entry);
  }
  for (auto& [id, device] : devices_) {
    if (present.count(id) == 0) {
      SetDeviceOnline(&device, false);  // BR2.9: the snapshot replaces every state
    }
  }
}

void GatewayApp::OnDeviceAdded(const DeviceEntry& entry) {
  const auto plan = PlanFor(entry);
  const auto found = devices_.find(entry.device_id);
  if (found != devices_.end()) {
    if (PlanChanged(found->second, plan)) {
      NoteChannelSetChange("device " + entry.device_id + " has new channels", 1);
      return;
    }
    found->second.removed = false;
    UpdateInPlace(&found->second, entry);
    return;
  }
  if (context_.registry != nullptr) {
    std::vector<RegisteredChannel> channels;
    channels.reserve(plan.size());
    for (const auto& planned : plan) {
      channels.push_back(planned.channel);
    }
    const RegistryAddition addition = context_.registry->MatchAddition(channels);
    if (!addition.needs_restart && addition.conflicts.empty() && PinDevice(entry, plan)) {
      return;
    }
    if (!addition.needs_restart && !addition.conflicts.empty()) {
      for (const int number : addition.conflicts) {
        Log(Level::kError, kModule,
            "channel_conflict: channel " + std::to_string(number) + " of device " +
                entry.device_id + " is registered with another type, function or subdevice");
        if (std::find(conflicts_.begin(), conflicts_.end(), number) == conflicts_.end()) {
          conflicts_.push_back(number);
        }
      }
      Report(WithConflict(status_), false);
      return;
    }
  }
  NoteChannelSetChange("device " + entry.device_id + " is new", plan.size());
}

bool GatewayApp::PinDevice(const DeviceEntry& entry, const std::vector<Planned>& plan) {
  for (const auto& planned : plan) {
    const auto found = placeholders_.find(planned.channel.number);
    if (found == placeholders_.end() || !SameChannel(found->second.channel, planned.channel)) {
      return false;
    }
    const auto& placeholder = found->second;
    const bool has_port =
        (planned.role == Planned::Role::kHvac && placeholder.hvac) ||
        (planned.role == Planned::Role::kThermometer && placeholder.thermometer) ||
        (planned.role == Planned::Role::kExtra && placeholder.extra);
    if (!has_port) {
      return false;
    }
  }
  Device device;
  device.entry = entry;
  device.confirmed = entry.state;
  for (const auto& planned : plan) {
    auto& placeholder = placeholders_.at(planned.channel.number);
    device.planned.push_back(planned.channel);
    device.created.push_back(planned.channel);
    if (planned.role == Planned::Role::kHvac) {
      device.port = std::move(placeholder.hvac);
    } else if (planned.role == Planned::Role::kThermometer) {
      device.thermometer = std::move(placeholder.thermometer);
    } else {
      const auto& spec = entry.extra_channels[planned.extra_index];
      placeholder.extra->Bind(spec);
      device.extras.push_back(
          Extra{spec, planned.channel.number, std::move(placeholder.extra), std::nullopt});
    }
    placeholders_.erase(planned.channel.number);
  }
  Log(Level::kInfo, kModule,
      "device " + entry.device_id + " came back on its registered channels; no restart");
  FinishDevice(std::move(device));
  return true;
}

void GatewayApp::OnDeviceRemoved(const std::string& device_id) {
  const auto found = devices_.find(device_id);
  if (found == devices_.end()) {
    return;
  }
  found->second.removed = true;  // the channels stay registered, offline (ADR 0007)
  SetDeviceOnline(&found->second, false);
}

void GatewayApp::UpdateInPlace(Device* device, const DeviceEntry& entry) {
  device->entry.name = entry.name;
  device->entry.capabilities = entry.capabilities;
  device->entry.extra_channels = entry.extra_channels;
  if (device->port) {
    device->port->SetRange(RulesFrom(entry.capabilities));
  }
  for (auto& extra : device->extras) {
    const auto spec = std::find_if(
        entry.extra_channels.begin(), entry.extra_channels.end(),
        [&extra](const ExtraChannel& item) { return item.function == extra.spec.function; });
    if (spec != entry.extra_channels.end()) {
      extra.spec = *spec;
      extra.port->Bind(*spec);
    }
  }
  UpdateDevice(entry.device_id, entry.state, entry.connection_state);
}

void GatewayApp::NoteChannelSetChange(const std::string& what, std::size_t new_channels) {
  if (frozen_) {
    Log(Level::kInfo, kModule,
        what + "; SUPLA Cloud rejected the gateway, the channels come with the next start");
    return;
  }
  if (!began_) {
    Log(Level::kWarning, kModule, what + "; restart the SUPLA process to add it");
    return;
  }
  pending_new_channels_ += new_channels;
  if (window_end_ms_) {
    return;  // the window is not extended (BR1.3)
  }
  window_end_ms_ = now_ms_ + context_.channel_set_window_ms;
  Log(Level::kInfo, kModule, what + "; channel set changes, restart after the collection window");
}

void GatewayApp::TickChannelSet(std::uint64_t now_ms) {
  if (!window_end_ms_ || exit_code_ || now_ms < *window_end_ms_) {
    return;
  }
  const std::size_t before = ChannelCount();
  Log(Level::kInfo, kModule,
      "channel set changed, restarting channels_before=" + std::to_string(before) +
          " channels_after=" + std::to_string(before + pending_new_channels_));
  CloudStatus status = status_;
  status.last_error = kChannelSetChanged;
  Report(status, true);
  exit_code_ = kExitChannelSetChanged;
}

std::size_t GatewayApp::ChannelCount() const {
  std::size_t count = placeholders_.size();
  for (const auto& [id, device] : devices_) {
    count += device.created.size();
  }
  return count;
}

// --- state and commands ----------------------------------------------------------------

void GatewayApp::UpdateDevice(const std::string& device_id, const HvacState& state,
                              const std::string& connection_state) {
  const auto found = devices_.find(device_id);
  if (found == devices_.end()) {
    return;
  }
  auto& device = found->second;
  if (state.mode && ModeMap::ByName(*state.mode) == nullptr) {
    warn_once_.Log(
        Level::kWarning, kModule, "unknown_mode|" + device_id + "|" + *state.mode,
        "unknown mode " + *state.mode + " of device " + device_id + "; the last known mode stays");
  }
  device.confirmed = state;
  device.entry.connection_state = connection_state;
  SetDeviceOnline(&device, DeviceOnline(device));
  ShowTemperature(&device);  // also while a command waits: the room temperature is not commanded
  if (!device.pending_command) {
    ApplyConfirmed(&device);
  }
}

void GatewayApp::FinishCommand(const BridgeMessage& message) {
  for (auto& [id, device] : devices_) {
    if (device.pending_command != message.command_id) {
      continue;
    }
    device.pending_command.reset();
    device.deduper.OnFinished();
    if (message.has_state) {
      device.confirmed = message.state;
      ShowTemperature(&device);
    }
    ApplyConfirmedAfterCommand(&device);
    const Level level = message.status == "confirmed" ? Level::kInfo : Level::kWarning;
    Log(level, kModule,
        "command finished command_id=" + message.command_id + " device=" + id + " status=" +
            message.status + " elapsed_ms=" + std::to_string(now_ms_ - device.pending_since_ms));
    return;
  }
}

void GatewayApp::ApplyConfirmed(Device* device) {
  device->shadow_off = ModeMap::IsShadowOff(device->confirmed);
  if (device->port) {
    device->port->Apply(SettingsFromState(device->confirmed, device->port->Read(),
                                          RulesFrom(device->entry.capabilities)));
    device->synced = device->port->Read();
  }
  for (auto& extra : device->extras) {
    const auto value = ExtraOf(device->confirmed, extra.spec.function);
    extra.port->Apply(value);
    extra.synced = extra.port->Read();
  }
}

void GatewayApp::ApplyConfirmedAfterCommand(Device* device) {
  // A channel the user changed again while the command was waiting keeps the
  // user's value: only the confirmed state is remembered as `synced`, so the
  // next PollUserChanges sends the difference as a new command (audit B1).
  // Untouched channels show the confirmed state as before.
  device->shadow_off = ModeMap::IsShadowOff(device->confirmed);
  bool kept = false;
  if (device->port) {
    const HvacSettings current = device->port->Read();
    const auto rules = RulesFrom(device->entry.capabilities);
    if (!device->port->ScheduleEnabled() && !(current == device->synced)) {
      device->synced = SettingsFromState(device->confirmed, device->synced, rules);
      kept = true;
    } else {
      device->port->Apply(SettingsFromState(device->confirmed, current, rules));
      device->synced = device->port->Read();
    }
  }
  for (auto& extra : device->extras) {
    const auto value = ExtraOf(device->confirmed, extra.spec.function);
    if (extra.port->Read() != extra.synced) {
      extra.synced = value;
      kept = true;
      continue;
    }
    extra.port->Apply(value);
    extra.synced = extra.port->Read();
  }
  if (kept) {
    Log(Level::kInfo, kModule,
        "channel changed again while a command was pending; the newer value is sent next "
        "device=" +
            device->entry.device_id);
  }
}

void GatewayApp::ShowTemperature(Device* device) {
  if (device->thermometer) {
    device->thermometer->SetTemperature(device->confirmed.current_temperature);
  }
}

bool GatewayApp::DeviceOnline(const Device& device) {
  return device.entry.connection_state == "online" && !device.removed;
}

void GatewayApp::SetDeviceOnline(Device* device, bool online) {
  if (device->port) {
    device->port->SetOnline(online);
  }
  if (device->thermometer) {
    device->thermometer->SetOnline(online);
  }
  for (auto& extra : device->extras) {
    extra.port->SetOnline(online && extra.spec.active);  // active false: offline (BR1.4)
  }
}

void GatewayApp::PollUserChanges(std::uint64_t now_ms) {
  for (auto& [id, device] : devices_) {
    if (device.pending_command) {
      continue;
    }
    const bool can_send = bridge_.Connected() && DeviceOnline(device);
    Poll poll = PollHvac(&device, now_ms, can_send);
    HvacState changes = poll.changes;
    PollExtras(&device, can_send, &changes);
    if (!IsEmpty(changes)) {
      SendCommand(&device, poll, changes, now_ms);
    }
  }
}

GatewayApp::Poll GatewayApp::PollHvac(Device* device, std::uint64_t now_ms, bool can_send) {
  Poll poll;
  if (!device->port) {
    return poll;
  }
  const HvacSettings current = device->port->Read();
  if (device->port->ScheduleEnabled()) {
    return PollSchedule(device, current, now_ms, can_send);
  }
  PollInput input;
  input.shadow_off = device->shadow_off;
  input.target = current;
  input.now_ms = now_ms;
  if (current == device->synced) {
    device->deduper.Poll(input);
    return poll;
  }
  const auto& capabilities = device->entry.capabilities;
  const HvacState requested = ChangesBetween(ViewFromSettings(device->synced, device->confirmed),
                                             ViewFromSettings(current, device->confirmed));
  HvacState changes = KeepWritable(requested, capabilities);
  device->synced = current;
  const std::string& id = device->entry.device_id;
  if (changes.mode && !ModeMap::ProfileOffers(capabilities, ModeFromName(*changes.mode))) {
    if (!changes.power.value_or(false)) {
      Log(Level::kInfo, kModule,
          "mode " + *changes.mode + " is not in the profile; change undone device=" + id);
      ApplyConfirmed(device);
      return poll;
    }
    changes.mode.reset();  // turning on: the device keeps its own mode
  }
  if (IsEmpty(changes)) {
    if (!IsEmpty(requested)) {
      Log(Level::kInfo, kModule, "change of a function that is not writable undone device=" + id);
      ApplyConfirmed(device);
    }
    return poll;
  }
  if (!can_send) {
    Log(Level::kWarning, kModule,
        std::string(bridge_.Connected() ? "device offline" : "bridge not connected") +
            ", change dropped device=" + id);
    ApplyConfirmed(device);
    return poll;
  }
  if (changes.target_temperature) {
    changes.target_temperature =
        NormalizeTarget(*changes.target_temperature, RulesFrom(capabilities));
  }
  input.differs = true;
  poll.verdict = device->deduper.Poll(input);
  if (poll.verdict.action == CommandAction::kSend) {
    poll.changes = changes;
    poll.target = current;
    poll.hvac = true;
  }
  return poll;
}

GatewayApp::Poll GatewayApp::PollSchedule(Device* device, const HvacSettings& current,
                                          std::uint64_t now_ms, bool can_send) {
  Poll poll;
  if (!can_send) {
    return poll;  // BR3.5: no commands while the device or the bridge is away
  }
  const auto& capabilities = device->entry.capabilities;
  const SetpointRules rules = RulesFrom(capabilities);
  const HvacSettings reference = SettingsFromState(device->confirmed, current, rules);
  const HvacState reference_view = ViewFromSettings(reference, device->confirmed);
  const HvacState wanted_view = ViewFromSettings(current, device->confirmed);
  const HvacState diff = KeepWritable(ChangesBetween(reference_view, wanted_view), capabilities);
  PollInput input;
  input.schedule = true;
  input.shadow_off = device->shadow_off;
  input.differs = !IsEmpty(diff);
  input.target = current;
  input.program = device->port->CurrentProgram();
  input.now_ms = now_ms;
  poll.verdict = device->deduper.Poll(input);
  HvacState wanted;
  if (poll.verdict.action == CommandAction::kPowerOff || IsOffMode(current.mode)) {
    wanted.power = false;
  } else if (poll.verdict.action == CommandAction::kSend) {
    if (!ModeMap::ProfileOffers(capabilities, current.mode)) {
      warn_once_.Log(Level::kWarning, kModule,
                     "program_mode|" + device->entry.device_id + "|" +
                         std::to_string(input.program ? input.program->id : 0) + "|" +
                         std::to_string(current.mode),
                     "schedule program with a mode the profile does not have; no command device=" +
                         device->entry.device_id);
      return poll;
    }
    wanted.power = true;
    wanted.mode = NameFromMode(current.mode);
    if (wanted_view.target_temperature) {
      wanted.target_temperature = NormalizeTarget(*wanted_view.target_temperature, rules);
    }
  }
  if (poll.verdict.action == CommandAction::kNone) {
    return poll;
  }
  poll.changes = KeepWritable(wanted, capabilities);
  poll.target = current;
  poll.hvac = true;
  return poll;
}

void GatewayApp::PollExtras(Device* device, bool can_send, HvacState* changes) {
  const std::string& id = device->entry.device_id;
  for (auto& extra : device->extras) {
    const auto current = extra.port->Read();
    if (current == extra.synced) {
      continue;
    }
    extra.synced = current;
    if (!current) {
      continue;
    }
    const auto& spec = extra.spec;
    if (!spec.active || spec.access != "writable" || !can_send) {
      Log(Level::kInfo, kModule,
          "change of " + spec.function + " undone (" +
              (!spec.active                ? "channel not active"
               : spec.access != "writable" ? "not writable"
                                           : "device or bridge not available") +
              ") device=" + id);
      extra.port->Apply(ExtraOf(device->confirmed, spec.function));
      extra.synced = extra.port->Read();
      continue;
    }
    changes->extras[spec.function] = *current;
  }
}

void GatewayApp::SendCommand(Device* device, const Poll& poll, const HvacState& changes,
                             std::uint64_t now_ms) {
  const std::string& id = device->entry.device_id;
  const std::string command_id = command_prefix_ + std::to_string(++command_counter_);
  if (!bridge_.Send(CommandMessage(command_id, id, changes))) {
    Log(Level::kWarning, kModule, "command could not be sent, change dropped device=" + id);
    ApplyConfirmed(device);
    return;
  }
  device->pending_command = command_id;
  device->pending_since_ms = now_ms;
  if (poll.hvac) {
    device->deduper.OnSent(poll.target, poll.verdict, now_ms);
  }
  const CommandSource source = poll.hvac ? poll.verdict.source : CommandSource::kUser;
  std::string message = "command sent command_id=";
  message += command_id;
  message += " device=";
  message += id;
  message += " source=";
  message += SourceName(source);
  message += " keys=";
  message += KeysOf(changes);
  if (poll.hvac && poll.verdict.restore) {
    message += " schedule_restore=1";
  }
  Log(Level::kInfo, kModule, message);
}

void GatewayApp::ExpireCommands(std::uint64_t now_ms) {
  for (auto& [id, device] : devices_) {
    if (device.pending_command && now_ms - device.pending_since_ms >= command_wait_ms_) {
      Log(Level::kWarning, kModule,
          "command finished command_id=" + *device.pending_command + " device=" + id +
              " status=timeout elapsed_ms=" + std::to_string(now_ms - device.pending_since_ms));
      device.pending_command.reset();
      device.deduper.OnFinished();
      ApplyConfirmedAfterCommand(&device);
    }
  }
}

void GatewayApp::SendNextSubdeviceDetails() {
  for (auto& [id, device] : devices_) {
    if (!device.details_sent) {
      platform_->SendSubdeviceDetails(device.entry.subdevice_id, device.entry.name, id);
      device.details_sent = true;
      return;
    }
  }
}

void GatewayApp::RecordRegistered() {
  if (registry_recorded_ || context_.registry == nullptr) {
    return;
  }
  registry_recorded_ = true;
  std::vector<RegisteredChannel> channels;
  for (const auto& [id, device] : devices_) {
    channels.insert(channels.end(), device.created.begin(), device.created.end());
  }
  static_cast<void>(context_.registry->Record(channels));
}

CloudStatus GatewayApp::WithConflict(CloudStatus status) const {
  if (!conflicts_.empty() && status.last_error.empty()) {
    status.last_error = kChannelConflict;
  }
  return status;
}

void GatewayApp::Report(const CloudStatus& status, bool force) {
  if (status == status_ && !force) {
    return;
  }
  const bool changed = status != status_;
  status_ = status;
  if (changed) {
    const bool problem = status.registration != "registered" && status.registration != "pending";
    Log(problem ? Level::kWarning : Level::kInfo, kModule,
        "cloud status cloud_connection=" + status.cloud_connection +
            " registration=" + status.registration + " last_error=" + status.last_error);
  }
  if (!bridge_.Send(
          SuplaStatusMessage(status.cloud_connection, status.registration, status.last_error))) {
    Log(Level::kDebug, kModule, "cloud status not sent yet: bridge not connected");
  }
}

}  // namespace gateway
