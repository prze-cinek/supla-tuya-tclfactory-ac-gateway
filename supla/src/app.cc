// SPDX-License-Identifier: MIT
#include "app.h"

#include <string>
#include <utility>
#include <vector>

namespace gateway {
namespace {

constexpr const char* kModule = "app";

// SuplaDevice.h status codes used below (kept here so the mapping is testable alone).
constexpr int kStatusUnknownServerAddress = 3;
constexpr int kStatusInitialized = 5;
constexpr int kStatusServerDisconnected = 6;
constexpr int kStatusNetworkDisconnected = 8;
constexpr int kStatusRegisterInProgress = 10;
constexpr int kStatusRegisteredAndReady = 17;
constexpr int kStatusTemporarilyUnavailable = 21;
constexpr int kStatusBadCredentials = 25;
constexpr int kStatusChannelConflict = 27;
constexpr int kStatusDeviceIsDisabled = 28;
constexpr int kStatusRegistrationDisabled = 31;
constexpr int kStatusInvalidAuthkey = 33;

CloudStatus MakeStatus(const char* cloud, const char* registration, std::string error = "") {
  CloudStatus status;
  status.cloud_connection = cloud;
  status.registration = registration;
  status.last_error = std::move(error);
  return status;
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
      return MakeStatus("disconnected", "error", "channel_conflict");
    case kStatusDeviceIsDisabled:
      return MakeStatus("disconnected", "error", "device_disabled");
    default:
      return MakeStatus("disconnected", "error", "status_" + std::to_string(code));
  }
}

GatewayApp::GatewayApp(AppConfig config, SuplaPlatform* platform, std::uint64_t start_ms,
                       BridgeClientOptions bridge_options)
    : config_(std::move(config)),
      platform_(platform),
      bridge_(
          config_.bridge_socket, [this](const BridgeMessage& message) { OnMessage(message); },
          [this](bool connected) { OnConnection(connected); }, bridge_options),
      command_prefix_("s" + std::to_string(start_ms) + "-") {
  GlobalRedactor().Add(config_.email);
}

void GatewayApp::Iterate(std::uint64_t now_ms) {
  now_ms_ = now_ms;
  bridge_.Iterate(now_ms);
  if (began_ && !frozen_) {
    platform_->Iterate();
    const CloudStatus status = StatusFromCode(platform_->Status());
    if (status.registration != "registered") {
      for (auto& [id, device] : devices_) {
        device.details_sent = false;
      }
    }
    Report(status, false);
    if (IsRejected(status)) {
      frozen_ = true;
      Log(Level::kWarning, kModule,
          "SUPLA server rejected the gateway; no further registration attempts, identity kept");
    } else if (status.registration == "registered") {
      SendNextSubdeviceDetails();
    }
  }
  if (channels_created_) {
    PollUserChanges(now_ms);
    ExpireCommands(now_ms);
  }
}

void GatewayApp::Stop() { bridge_.Disconnect(); }

void GatewayApp::OnConnection(bool connected) {
  if (connected) {
    Report(status_, true);
    return;
  }
  for (auto& [id, device] : devices_) {
    SetDeviceOnline(&device, false);
    if (device.pending_command) {
      device.pending_command.reset();
      ApplyConfirmed(&device);
    }
  }
}

void GatewayApp::OnMessage(const BridgeMessage& message) {
  switch (message.type) {
    case MessageType::kWelcome:
      command_wait_ms_ = static_cast<std::uint64_t>((message.command_confirm_s + 2.0) * 1000.0);
      break;
    case MessageType::kSnapshot:
      if (!channels_created_) {
        CreateChannels(message.devices);
        StartCloud();
        break;
      }
      for (const auto& entry : message.devices) {
        if (devices_.count(entry.device_id) == 0) {
          Log(Level::kWarning, kModule,
              "device " + entry.device_id + " is new; restart the SUPLA process to add it");
          continue;
        }
        UpdateDevice(entry.device_id, entry.state, entry.connection_state);
      }
      break;
    case MessageType::kStateUpdate:
      UpdateDevice(message.device_id, message.state, message.connection_state);
      break;
    case MessageType::kCommandResult:
      FinishCommand(message);
      break;
    case MessageType::kError:
      Log(Level::kWarning, kModule, "bridge error code=" + message.code + " " + message.text);
      break;
    case MessageType::kHeartbeat:
    case MessageType::kOther:
      break;
  }
}

void GatewayApp::CreateChannels(const std::vector<DeviceEntry>& devices) {
  for (const auto& entry : devices) {
    Device device;
    device.entry = entry;
    device.confirmed = entry.state;
    const int thermometer = ThermometerChannelFor(entry.first_channel, entry.range_size);
    if (thermometer == kNoThermometer) {
      Log(Level::kWarning, kModule,
          "device " + entry.device_id + " has a range of one channel; no main thermometer");
    } else {
      device.thermometer = platform_->CreateThermometer(thermometer, entry.subdevice_id);
    }
    device.port = platform_->CreateHvac(entry.first_channel, entry.subdevice_id, thermometer);
    ApplyConfirmed(&device);
    ShowTemperature(&device);
    SetDeviceOnline(&device, entry.connection_state == "online");
    Log(Level::kInfo, kModule,
        "hvac channel created device=" + entry.device_id + " channel=" +
            std::to_string(entry.first_channel) + " thermometer=" + std::to_string(thermometer) +
            " subdevice=" + std::to_string(entry.subdevice_id));
    devices_.emplace(entry.device_id, std::move(device));
  }
  channels_created_ = true;
}

void GatewayApp::StartCloud() {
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
  const auto identity = IdentityStore(config_.data_dir).LoadOrCreate();
  if (!IsUsable(identity)) {
    Log(Level::kError, kModule, identity.message);
    Report(MakeStatus("disconnected", "error", "identity_error"), true);
    return;
  }
  RedactIdentity(identity.identity);
  Log(Level::kInfo, kModule, identity.message);
  if (!platform_->Begin(identity.identity, config_.server, config_.email)) {
    Log(Level::kError, kModule, "supla-device did not start");
    Report(MakeStatus("disconnected", "error", "start_failed"), true);
    return;
  }
  began_ = true;
  Report(MakeStatus("connecting", "pending"), true);
}

void GatewayApp::UpdateDevice(const std::string& device_id, const HvacState& state,
                              const std::string& connection_state) {
  const auto found = devices_.find(device_id);
  if (found == devices_.end()) {
    return;
  }
  auto& device = found->second;
  device.confirmed = state;
  device.entry.connection_state = connection_state;
  SetDeviceOnline(&device, connection_state == "online");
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
    if (message.has_state) {
      device.confirmed = message.state;
      ShowTemperature(&device);
    }
    ApplyConfirmed(&device);
    const Level level = message.status == "confirmed" ? Level::kInfo : Level::kWarning;
    Log(level, kModule,
        "command finished command_id=" + message.command_id + " device=" + id +
            " status=" + message.status);
    return;
  }
}

void GatewayApp::ApplyConfirmed(Device* device) {
  device->port->Apply(SettingsFromState(device->confirmed, device->port->Read()));
  device->synced = device->port->Read();
}

void GatewayApp::ShowTemperature(Device* device) {
  if (device->thermometer) {
    device->thermometer->SetTemperature(device->confirmed.current_temperature);
  }
}

void GatewayApp::SetDeviceOnline(Device* device, bool online) {
  device->port->SetOnline(online);
  if (device->thermometer) {
    device->thermometer->SetOnline(online);
  }
}

void GatewayApp::PollUserChanges(std::uint64_t now_ms) {
  for (auto& [id, device] : devices_) {
    if (device.pending_command) {
      continue;
    }
    const HvacSettings current = device.port->Read();
    if (current == device.synced) {
      continue;
    }
    const HvacState requested = ChangesBetween(ViewFromSettings(device.synced, device.confirmed),
                                               ViewFromSettings(current, device.confirmed));
    const HvacState changes = KeepWritable(requested, device.entry.capabilities);
    device.synced = current;
    if (IsEmpty(changes)) {
      if (!IsEmpty(requested)) {
        Log(Level::kWarning, kModule,
            "change of a function that is not writable undone device=" + id);
        ApplyConfirmed(&device);
      }
      continue;
    }
    if (!bridge_.Connected()) {
      Log(Level::kWarning, kModule, "bridge not connected, change dropped device=" + id);
      ApplyConfirmed(&device);
      continue;
    }
    const std::string command_id = command_prefix_ + std::to_string(++command_counter_);
    if (!bridge_.Send(CommandMessage(command_id, id, changes))) {
      Log(Level::kWarning, kModule, "command could not be sent, change dropped device=" + id);
      ApplyConfirmed(&device);
      continue;
    }
    device.pending_command = command_id;
    device.pending_since_ms = now_ms;
    std::string message = "command sent command_id=";
    message += command_id;
    message += " device=";
    message += id;
    Log(Level::kInfo, kModule, message);
  }
}

void GatewayApp::ExpireCommands(std::uint64_t now_ms) {
  for (auto& [id, device] : devices_) {
    if (device.pending_command && now_ms - device.pending_since_ms > command_wait_ms_) {
      std::string message = "command without result, treated as timeout command_id=";
      message += *device.pending_command;
      message += " device=";
      message += id;
      Log(Level::kWarning, kModule, message);
      device.pending_command.reset();
      ApplyConfirmed(&device);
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
