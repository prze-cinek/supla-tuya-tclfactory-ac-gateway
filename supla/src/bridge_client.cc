// SPDX-License-Identifier: MIT
#include "bridge_client.h"

#include <fcntl.h>
#include <sys/socket.h>
#include <sys/un.h>
#include <unistd.h>

#include <algorithm>
#include <array>
#include <cerrno>
#include <cstring>
#include <nlohmann/json.hpp>
#include <optional>
#include <string>
#include <utility>
#include <variant>
#include <vector>

#include "log.h"

namespace gateway {
namespace {

using nlohmann::json;

// Contract C3 version 2 is the only version (U5 BR1.3): hello offers [2] and every
// message carries v 2. Unknown fields are ignored.
constexpr int kVersion = 2;
constexpr const char* kModule = "bridge";
constexpr std::size_t kReadChunk = std::size_t{16} * 1024;
constexpr const char* kFeatures = "features";

std::optional<ExtraValue> ExtraFromJson(const json& value) {
  if (value.is_boolean()) {
    return ExtraValue(value.get<bool>());
  }
  if (value.is_number()) {
    return ExtraValue(value.get<double>());
  }
  if (value.is_string()) {
    return ExtraValue(value.get<std::string>());
  }
  return std::nullopt;  // null: unknown, left out
}

json ExtraToJson(const ExtraValue& value) {
  if (const auto* flag = std::get_if<bool>(&value)) {
    return *flag;
  }
  if (const auto* number = std::get_if<double>(&value)) {
    return *number;
  }
  return std::get<std::string>(value);
}

void ExtrasFromJson(const json& object, HvacState* state) {
  for (const char* name : {"fan_speed", "swing"}) {
    if (const auto found = object.find(name); found != object.end()) {
      if (auto value = ExtraFromJson(*found)) {
        state->extras[name] = std::move(*value);
      }
    }
  }
  const auto features = object.find(kFeatures);
  if (features == object.end() || !features->is_object()) {
    return;
  }
  for (const auto& [name, item] : features->items()) {
    if (auto value = ExtraFromJson(item)) {
      state->extras[std::string(kFeatures) + "." + name] = std::move(*value);
    }
  }
}

HvacState StateFromJson(const json& object) {
  HvacState state;
  if (!object.is_object()) {
    return state;
  }
  if (const auto power = object.find("power"); power != object.end() && power->is_boolean()) {
    state.power = power->get<bool>();
  }
  if (const auto mode = object.find("mode"); mode != object.end() && mode->is_string()) {
    state.mode = mode->get<std::string>();
  }
  if (const auto target = object.find("target_temperature");
      target != object.end() && target->is_number()) {
    state.target_temperature = target->get<double>();
  }
  if (const auto current = object.find("current_temperature");
      current != object.end() && current->is_number()) {
    state.current_temperature = current->get<double>();
  }
  ExtrasFromJson(object, &state);
  return state;
}

// Commands carry only writable functions; current_temperature is never sent.
json StateToJson(const HvacState& state) {
  json object = json::object();
  if (state.power) {
    object["power"] = *state.power;
  }
  if (state.mode) {
    object["mode"] = *state.mode;
  }
  if (state.target_temperature) {
    object["target_temperature"] = *state.target_temperature;
  }
  const std::string prefix = std::string(kFeatures) + ".";
  for (const auto& [name, value] : state.extras) {
    if (name.rfind(prefix, 0) == 0) {
      object[kFeatures][name.substr(prefix.size())] = ExtraToJson(value);
    } else {
      object[name] = ExtraToJson(value);
    }
  }
  return object;
}

constexpr int kMaxSubdeviceId = 255;

std::vector<std::string> StringList(const json& object, const char* name) {
  std::vector<std::string> values;
  if (const auto found = object.find(name); found != object.end() && found->is_array()) {
    for (const auto& item : *found) {
      values.push_back(item.get<std::string>());
    }
  }
  return values;
}

Capability CapabilityFromJson(const json& capability) {
  Capability item;
  item.access = capability.at("access").get<std::string>();
  if (capability.contains("minimum")) {
    item.minimum = capability["minimum"].get<double>();
  }
  if (capability.contains("maximum")) {
    item.maximum = capability["maximum"].get<double>();
  }
  if (capability.contains("step")) {
    item.step = capability["step"].get<double>();
  }
  item.values = StringList(capability, "values");
  return item;
}

ExtraChannel ExtraChannelFromJson(const json& object) {
  ExtraChannel extra;
  extra.function = object.at("function").get<std::string>();
  extra.kind = object.at("kind").get<std::string>();
  extra.offset = object.at("offset").get<int>();
  extra.active = object.at("active").get<bool>();
  extra.access = object.at("access").get<std::string>();
  extra.values = StringList(object, "values");
  return extra;
}

DeviceEntry DeviceFromJson(const json& object) {
  DeviceEntry entry;
  entry.device_id = object.at("device_id").get<std::string>();
  entry.name = object.at("name").get<std::string>();
  entry.first_channel = object.at("channel_range").at("first").get<int>();
  entry.range_size = object.at("channel_range").at("size").get<int>();
  const int subdevice_id = object.at("subdevice_id").get<int>();
  if (subdevice_id >= 1 && subdevice_id <= kMaxSubdeviceId) {
    entry.subdevice_id = static_cast<std::uint8_t>(subdevice_id);
  }
  entry.state = StateFromJson(object.at("state"));
  entry.connection_state = object.at("connection_state").get<std::string>();
  entry.state_revision = object.at("state_revision").get<std::int64_t>();
  for (const auto& [function, capability] : object.at("capabilities").items()) {
    entry.capabilities[function] = CapabilityFromJson(capability);
  }
  if (const auto extras = object.find("extra_channels");
      extras != object.end() && extras->is_array()) {
    for (const auto& extra : *extras) {
      entry.extra_channels.push_back(ExtraChannelFromJson(extra));
    }
  }
  return entry;
}

std::string Line(const json& message) { return message.dump() + "\n"; }

std::vector<RoomSensor> RoomSensorsFromJson(const json& sensors) {
  std::vector<RoomSensor> result;
  for (const auto& item : sensors) {
    RoomSensor sensor;
    sensor.device_id = item.at("device_id").get<std::string>();
    sensor.channel_id = item.at("channel_id").get<std::uint32_t>();
    sensor.through_server = item.at("via").get<std::string>() != "lan";
    result.push_back(sensor);
  }
  return result;
}

}  // namespace

bool operator==(const HvacState& left, const HvacState& right) {
  return left.power == right.power && left.mode == right.mode &&
         left.target_temperature == right.target_temperature &&
         left.current_temperature == right.current_temperature && left.extras == right.extras;
}

bool operator!=(const HvacState& left, const HvacState& right) { return !(left == right); }

bool IsEmpty(const HvacState& state) {
  return !state.power && !state.mode && !state.target_temperature && !state.current_temperature &&
         state.extras.empty();
}

bool operator==(const ExtraChannel& left, const ExtraChannel& right) {
  return left.function == right.function && left.kind == right.kind &&
         left.offset == right.offset && left.active == right.active &&
         left.access == right.access && left.values == right.values;
}

bool operator!=(const ExtraChannel& left, const ExtraChannel& right) { return !(left == right); }

bool operator==(const RoomSensor& left, const RoomSensor& right) {
  return left.device_id == right.device_id && left.channel_id == right.channel_id &&
         left.through_server == right.through_server;
}

bool operator!=(const RoomSensor& left, const RoomSensor& right) { return !(left == right); }

std::optional<BridgeMessage> ParseMessage(const std::string& line, std::string* error) {
  const json message = json::parse(line, nullptr, false);
  if (message.is_discarded() || !message.is_object()) {
    *error = "not a JSON object";
    return std::nullopt;
  }
  BridgeMessage result;
  try {
    result.raw_type = message.at("type").get<std::string>();
    const auto& type = result.raw_type;
    if (type == "welcome") {
      result.type = MessageType::kWelcome;
      result.session_id = message.at("session_id").get<std::string>();
      result.command_confirm_s = message.at("timeouts").at("command_confirm_s").get<double>();
      result.heartbeat_interval_s = message.at("timeouts").at("heartbeat_interval_s").get<double>();
      result.heartbeat_timeout_s = message.at("timeouts").at("heartbeat_timeout_s").get<double>();
      result.gateway_version = message.value("gateway_version", "");
      result.update_check = message.value("update_check", false);
    } else if (type == "heartbeat") {
      result.type = MessageType::kHeartbeat;
    } else if (type == "snapshot") {
      result.type = MessageType::kSnapshot;
      for (const auto& device : message.at("devices")) {
        result.devices.push_back(DeviceFromJson(device));
        if (result.devices.back().subdevice_id == 0) {
          *error = "snapshot device without a valid subdevice_id (1-255)";
          return std::nullopt;
        }
      }
    } else if (type == "device_added") {
      result.type = MessageType::kDeviceAdded;
      result.devices.push_back(DeviceFromJson(message.at("device")));
      if (result.devices.back().subdevice_id == 0) {
        *error = "device_added without a valid subdevice_id (1-255)";
        return std::nullopt;
      }
    } else if (type == "device_removed") {
      result.type = MessageType::kDeviceRemoved;
      result.device_id = message.at("device_id").get<std::string>();
      result.reserved = message.value("reserved", false);
    } else if (type == "state_update") {
      result.type = MessageType::kStateUpdate;
      result.device_id = message.at("device_id").get<std::string>();
      result.state = StateFromJson(message.at("state"));
      result.has_state = true;
      result.connection_state = message.at("connection_state").get<std::string>();
      result.state_revision = message.at("state_revision").get<std::int64_t>();
    } else if (type == "command_result") {
      result.type = MessageType::kCommandResult;
      result.command_id = message.at("command_id").get<std::string>();
      result.status = message.at("status").get<std::string>();
      if (message.contains("state")) {
        result.state = StateFromJson(message["state"]);
        result.has_state = true;
      }
    } else if (type == "update_info") {
      result.type = MessageType::kUpdateInfo;
      result.update_result = message.at("result").get<std::string>();
      result.version = message.value("version", "");
      result.url = message.value("url", "");
    } else if (type == "room_sensors") {
      result.type = MessageType::kRoomSensors;
      result.room_sensors = RoomSensorsFromJson(message.at("sensors"));
    } else if (type == "error") {
      result.type = MessageType::kError;
      result.code = message.at("code").get<std::string>();
      result.text = message.value("message", "");
    }
  } catch (const json::exception& failure) {
    *error = std::string("incomplete message: ") + failure.what();
    return std::nullopt;
  }
  return result;
}

std::string HelloMessage() {
  return Line({{"v", kVersion},
               {"type", "hello"},
               {"client", "supla-gateway"},
               {"supported_versions", json::array({kVersion})}});
}

std::string HeartbeatMessage(const std::string& timestamp) {
  return Line({{"v", kVersion}, {"type", "heartbeat"}, {"ts", timestamp}});
}

std::string CommandMessage(const std::string& command_id, const std::string& device_id,
                           const HvacState& changes) {
  return Line({{"v", kVersion},
               {"type", "command"},
               {"command_id", command_id},
               {"device_id", device_id},
               {"changes", StateToJson(changes)}});
}

std::string SuplaStatusMessage(const std::string& cloud_connection, const std::string& registration,
                               const std::string& last_error) {
  json message = {{"v", kVersion},
                  {"type", "supla_status"},
                  {"cloud_connection", cloud_connection},
                  {"registration", registration}};
  if (!last_error.empty()) {
    message["last_error"] = last_error;
  }
  return Line(message);
}

bool operator==(const ScheduleProgramView& left, const ScheduleProgramView& right) {
  return left.id == right.id && left.mode == right.mode && left.heat == right.heat &&
         left.cool == right.cool;
}

bool operator==(const ScheduleView& left, const ScheduleView& right) {
  return left.enabled == right.enabled && left.programs == right.programs &&
         left.days == right.days;
}

bool operator!=(const ScheduleView& left, const ScheduleView& right) { return !(left == right); }

std::string ScheduleMessage(const std::string& device_id, const ScheduleView& schedule) {
  json programs = json::array();
  for (const auto& program : schedule.programs) {
    programs.push_back({{"id", program.id},
                        {"mode", program.mode},
                        {"heat", program.heat ? json(*program.heat) : json(nullptr)},
                        {"cool", program.cool ? json(*program.cool) : json(nullptr)}});
  }
  return Line({{"v", kVersion},
               {"type", "schedule"},
               {"device_id", device_id},
               {"enabled", schedule.enabled},
               {"programs", programs},
               {"days", schedule.days}});
}

std::string CheckUpdateMessage() { return Line({{"v", kVersion}, {"type", "check_update"}}); }

std::string RoomReadingMessage(const std::string& device_id, const RoomReading& reading) {
  return Line({{"v", kVersion},
               {"type", "room_reading"},
               {"device_id", device_id},
               {"access", reading.access},
               {"temperature", reading.temperature ? json(*reading.temperature) : json(nullptr)},
               {"age_s", reading.temperature ? json(reading.age_s) : json(nullptr)}});
}

void LineBuffer::Append(const char* data, std::size_t size) {
  buffer_.append(data, size);
  if (buffer_.find('\n') == std::string::npos && buffer_.size() > max_line_) {
    buffer_.clear();
    if (!discarding_) {
      discarding_ = true;
      pending_too_long_ = true;
    }
  }
}

bool LineBuffer::Next(std::string* line, bool* too_long) {
  *too_long = false;
  if (pending_too_long_) {
    pending_too_long_ = false;
    *too_long = true;
    return true;
  }
  while (true) {
    const auto end = buffer_.find('\n');
    if (end == std::string::npos) {
      return false;
    }
    std::string next = buffer_.substr(0, end);
    buffer_.erase(0, end + 1);
    if (discarding_) {
      discarding_ = false;
      continue;
    }
    if (next.size() > max_line_) {
      *too_long = true;
      return true;
    }
    *line = std::move(next);
    return true;
  }
}

void LineBuffer::Clear() {
  buffer_.clear();
  discarding_ = false;
  pending_too_long_ = false;
}

BridgeClient::BridgeClient(std::string socket_path, MessageHandler on_message,
                           ConnectionHandler on_connection, BridgeClientOptions options)
    : socket_path_(std::move(socket_path)),
      on_message_(std::move(on_message)),
      on_connection_(std::move(on_connection)),
      options_(options),
      delay_ms_(options.reconnect_initial_ms) {}

BridgeClient::~BridgeClient() {
  if (descriptor_ >= 0) {
    close(descriptor_);
  }
}

void BridgeClient::Iterate(std::uint64_t now_ms) {
  if (descriptor_ < 0) {
    TryConnect(now_ms);
    return;
  }
  ReadAvailable(now_ms);
  if (descriptor_ < 0) {
    return;
  }
  if (now_ms - last_received_ms_ > heartbeat_timeout_ms_) {
    Drop(now_ms, "no message from the gateway in time");
    return;
  }
  if (welcomed_ && now_ms - last_heartbeat_sent_ms_ >= heartbeat_interval_ms_) {
    last_heartbeat_sent_ms_ = now_ms;
    if (!Send(HeartbeatMessage(UtcTimestamp()))) {
      Drop(now_ms, "heartbeat could not be sent");
    }
  }
}

void BridgeClient::TryConnect(std::uint64_t now_ms) {
  if (now_ms < next_attempt_ms_) {
    return;
  }
  sockaddr_un address{};
  address.sun_family = AF_UNIX;
  if (socket_path_.size() >= sizeof(address.sun_path)) {
    Log(Level::kError, kModule, "bridge socket path is too long");
    next_attempt_ms_ = now_ms + options_.reconnect_max_ms;
    return;
  }
  std::copy(socket_path_.begin(), socket_path_.end(), static_cast<char*>(address.sun_path));
  const int descriptor = socket(AF_UNIX, SOCK_STREAM | SOCK_NONBLOCK | SOCK_CLOEXEC, 0);
  // connect() takes the generic sockaddr; the cast is the POSIX way to pass sockaddr_un.
  const auto* generic =
      reinterpret_cast<const sockaddr*>(  // NOLINT(cppcoreguidelines-pro-type-reinterpret-cast)
          &address);
  if (descriptor < 0 || connect(descriptor, generic, sizeof(address)) != 0) {
    if (descriptor >= 0) {
      close(descriptor);
    }
    next_attempt_ms_ = now_ms + delay_ms_;
    delay_ms_ = std::min(delay_ms_ * 2, options_.reconnect_max_ms);
    return;
  }
  descriptor_ = descriptor;
  welcomed_ = false;
  buffer_.Clear();
  last_received_ms_ = now_ms;
  Log(Level::kInfo, kModule, "bridge connected, sending hello");
  if (!Send(HelloMessage())) {
    Drop(now_ms, "hello could not be sent");
  }
}

void BridgeClient::ReadAvailable(std::uint64_t now_ms) {
  std::array<char, kReadChunk> chunk{};
  while (descriptor_ >= 0) {
    const ssize_t count = read(descriptor_, chunk.data(), chunk.size());
    if (count == 0) {
      Drop(now_ms, "the gateway closed the bridge");
      return;
    }
    if (count < 0) {
      if (errno == EAGAIN || errno == EWOULDBLOCK || errno == EINTR) {
        break;
      }
      Drop(now_ms, "bridge read failed");
      return;
    }
    buffer_.Append(chunk.data(), static_cast<std::size_t>(count));
    std::string line;
    bool too_long = false;
    while (descriptor_ >= 0 && buffer_.Next(&line, &too_long)) {
      if (too_long) {
        Log(Level::kWarning, kModule, "bridge line longer than 64 KiB dropped");
        continue;
      }
      HandleLine(line, now_ms);
    }
  }
}

void BridgeClient::HandleLine(const std::string& line, std::uint64_t now_ms) {
  last_received_ms_ = now_ms;
  std::string error;
  const auto message = ParseMessage(line, &error);
  if (!message) {
    Log(Level::kWarning, kModule, "bridge message ignored: " + error);
    return;
  }
  if (message->type == MessageType::kWelcome) {
    welcomed_ = true;
    delay_ms_ = options_.reconnect_initial_ms;
    heartbeat_interval_ms_ = static_cast<std::uint64_t>(message->heartbeat_interval_s * 1000);
    heartbeat_timeout_ms_ = static_cast<std::uint64_t>(message->heartbeat_timeout_s * 1000);
    last_heartbeat_sent_ms_ = now_ms;
    Log(Level::kInfo, kModule, "bridge welcome session=" + message->session_id);
    if (on_connection_) {
      on_connection_(true);
    }
  }
  if (on_message_) {
    on_message_(*message);
  }
}

bool BridgeClient::Send(const std::string& line) const {
  if (descriptor_ < 0) {
    return false;
  }
  std::size_t sent = 0;
  while (sent < line.size()) {
    const ssize_t count = send(descriptor_, &line.at(sent), line.size() - sent, MSG_NOSIGNAL);
    if (count < 0) {
      if (errno == EINTR) {
        continue;
      }
      if (sent > 0) {
        // The peer has the start of a line; the next message would be glued to it.
        // The next read sees the end of the connection and connects again.
        static_cast<void>(shutdown(descriptor_, SHUT_RDWR));
      }
      return false;  // a full socket buffer or a closed peer; the next read notices
    }
    sent += static_cast<std::size_t>(count);
  }
  return true;
}

void BridgeClient::Drop(std::uint64_t now_ms, const char* reason) {
  Log(Level::kWarning, kModule, std::string(reason) + "; reconnecting");
  Disconnect();
  next_attempt_ms_ = now_ms + delay_ms_;
}

void BridgeClient::Disconnect() {
  const bool was_connected = Connected();
  if (descriptor_ >= 0) {
    close(descriptor_);
    descriptor_ = -1;
  }
  welcomed_ = false;
  buffer_.Clear();
  if (was_connected && on_connection_) {
    on_connection_(false);
  }
}

}  // namespace gateway
