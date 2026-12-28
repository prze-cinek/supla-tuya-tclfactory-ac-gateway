// SPDX-License-Identifier: MIT
// SUPLA-process side of the bridge (contract C3 version 2).
//
// Unix domain socket, one JSON object per line, at most 64 KiB per line. The
// client is driven from the main loop (Iterate) and never blocks it: the
// socket is non-blocking, so the supla-device loop keeps running (element
// callbacks must not block). After a lost connection it reconnects with a
// growing delay; the gateway answers every hello with welcome and snapshot.
// U6 reads extra_channels, device_added, device_removed and the extra functions
// of HvacState (fan_speed, swing, features); commands carry them the same way.

#ifndef SUPLA_SRC_BRIDGE_CLIENT_H_
#define SUPLA_SRC_BRIDGE_CLIENT_H_

#include <cstddef>
#include <cstdint>
#include <functional>
#include <map>
#include <optional>
#include <string>
#include <variant>
#include <vector>

namespace gateway {

constexpr std::size_t kMaxLineBytes = std::size_t{64} * 1024;

// Value of a function outside the native HVAC channel (fan_speed, swing, features.*).
using ExtraValue = std::variant<bool, double, std::string>;

struct HvacState {
  std::optional<bool> power;
  std::optional<std::string> mode;
  std::optional<double> target_temperature;
  // Room temperature reported by the device; read only, never part of a command.
  // nullopt when unknown (missing or null in the message).
  std::optional<double> current_temperature;
  // fan_speed, swing and features.<name> (U6 BR2.5); a null value is left out.
  std::map<std::string, ExtraValue> extras;
};

bool operator==(const HvacState& left, const HvacState& right);
bool operator!=(const HvacState& left, const HvacState& right);
bool IsEmpty(const HvacState& state);

// One program of the SUPLA weekly schedule (C3 ScheduleProgram): a model mode
// name or "off", set points in degrees C (nullopt: the program has none).
struct ScheduleProgramView {
  int id = 0;
  std::string mode;
  std::optional<double> heat;
  std::optional<double> cool;
};

// The weekly schedule of a channel as SUPLA Cloud set it (C3 schedule, read only).
// days[0] is Monday; 96 characters a day, '0' no program, '1'-'4' the program id.
struct ScheduleView {
  bool enabled = false;
  std::vector<ScheduleProgramView> programs;
  std::vector<std::string> days;
};

// The room thermometer of a device (C3 room_sensors): a channel of another SUPLA
// device, read through the server or directly in the home network (SupLAN).
struct RoomSensor {
  std::string device_id;
  std::uint32_t channel_id = 0;
  bool through_server = true;
};

bool operator==(const RoomSensor& left, const RoomSensor& right);
bool operator!=(const RoomSensor& left, const RoomSensor& right);

// What the library knows about a room thermometer now (C3 room_reading).
struct RoomReading {
  std::string access;                 // C3 RoomAccess
  std::optional<double> temperature;  // degrees C; nullopt: no usable reading
  std::uint32_t age_s = 0;            // since the reading arrived
  std::uint32_t received_ms = 0;      // library clock; another value is a new reading
};

bool operator==(const ScheduleProgramView& left, const ScheduleProgramView& right);
bool operator==(const ScheduleView& left, const ScheduleView& right);
bool operator!=(const ScheduleView& left, const ScheduleView& right);

struct Capability {
  std::string access;  // writable, read_only, hidden
  std::optional<double> minimum;
  std::optional<double> maximum;
  std::optional<double> step;
  std::vector<std::string> values;  // enum functions (mode, fan_speed)
};

// A SUPLA channel for a function outside the native HVAC channel (C3 v2 ExtraChannel).
struct ExtraChannel {
  std::string function;  // fan_speed, swing, features.<name>
  std::string kind;      // switch, level, measurement
  int offset = 0;
  bool active = true;
  std::string access = "read_only";
  std::vector<std::string> values;  // level
};

bool operator==(const ExtraChannel& left, const ExtraChannel& right);
bool operator!=(const ExtraChannel& left, const ExtraChannel& right);

struct DeviceEntry {
  std::string device_id;
  std::string name;
  int first_channel = 0;
  int range_size = 0;
  // SUPLA SubDeviceId computed by the core from every range in channels.json (ADR 0001).
  std::uint8_t subdevice_id = 0;
  std::map<std::string, Capability> capabilities;
  std::vector<ExtraChannel> extra_channels;  // in the order of their offsets
  HvacState state;
  std::string connection_state;
  std::int64_t state_revision = 0;
};

enum class MessageType {
  kWelcome,
  kHeartbeat,
  kSnapshot,
  kDeviceAdded,
  kDeviceRemoved,
  kStateUpdate,
  kCommandResult,
  kUpdateInfo,
  kRoomSensors,
  kError,
  kOther
};

struct BridgeMessage {
  MessageType type = MessageType::kOther;
  std::string raw_type;
  // welcome
  std::string session_id;
  double command_confirm_s = 10;
  double heartbeat_interval_s = 5;
  double heartbeat_timeout_s = 15;
  std::string gateway_version;  // empty when the gateway did not say it
  bool update_check = false;
  // snapshot; device_added (one device)
  std::vector<DeviceEntry> devices;
  // device_removed
  bool reserved = false;
  // state_update, command_result, device_removed
  std::string device_id;
  HvacState state;
  bool has_state = false;
  std::string connection_state;
  std::int64_t state_revision = 0;
  std::string command_id;
  std::string status;
  // update_info
  std::string update_result;
  std::string version;
  std::string url;
  // room_sensors
  std::vector<RoomSensor> room_sensors;
  // error
  std::string code;
  std::string text;
};

// Parses one line; returns nullopt and sets *error for broken or incomplete messages.
std::optional<BridgeMessage> ParseMessage(const std::string& line, std::string* error);

std::string HelloMessage();
std::string HeartbeatMessage(const std::string& timestamp);
std::string CommandMessage(const std::string& command_id, const std::string& device_id,
                           const HvacState& changes);
std::string SuplaStatusMessage(const std::string& cloud_connection, const std::string& registration,
                               const std::string& last_error);
std::string ScheduleMessage(const std::string& device_id, const ScheduleView& schedule);
std::string CheckUpdateMessage();
std::string RoomReadingMessage(const std::string& device_id, const RoomReading& reading);

// Splits a byte stream into lines; a line longer than the limit is dropped and reported once.
class LineBuffer {
 public:
  explicit LineBuffer(std::size_t max_line = kMaxLineBytes) : max_line_(max_line) {}
  void Append(const char* data, std::size_t size);
  // Returns true with the next complete line, or with *too_long set for a dropped line.
  bool Next(std::string* line, bool* too_long);
  void Clear();

 private:
  std::size_t max_line_;
  std::string buffer_;
  bool discarding_ = false;
  bool pending_too_long_ = false;
};

struct BridgeClientOptions {
  std::uint32_t reconnect_initial_ms = 500;
  std::uint32_t reconnect_max_ms = 10000;
};

class BridgeClient {
 public:
  using MessageHandler = std::function<void(const BridgeMessage&)>;
  using ConnectionHandler = std::function<void(bool connected)>;

  BridgeClient(std::string socket_path, MessageHandler on_message, ConnectionHandler on_connection,
               BridgeClientOptions options = {});
  ~BridgeClient();
  BridgeClient(const BridgeClient&) = delete;
  BridgeClient& operator=(const BridgeClient&) = delete;
  BridgeClient(BridgeClient&&) = delete;
  BridgeClient& operator=(BridgeClient&&) = delete;

  // Connects when needed, reads what is available, sends heartbeats; never blocks.
  void Iterate(std::uint64_t now_ms);
  [[nodiscard]] bool Send(const std::string& line) const;
  [[nodiscard]] bool Connected() const { return descriptor_ >= 0 && welcomed_; }
  void Disconnect();

 private:
  void TryConnect(std::uint64_t now_ms);
  void ReadAvailable(std::uint64_t now_ms);
  void HandleLine(const std::string& line, std::uint64_t now_ms);
  void Drop(std::uint64_t now_ms, const char* reason);

  std::string socket_path_;
  MessageHandler on_message_;
  ConnectionHandler on_connection_;
  BridgeClientOptions options_;
  int descriptor_ = -1;
  bool welcomed_ = false;
  LineBuffer buffer_;
  std::uint64_t next_attempt_ms_ = 0;
  std::uint32_t delay_ms_;
  std::uint64_t last_received_ms_ = 0;
  std::uint64_t last_heartbeat_sent_ms_ = 0;
  std::uint64_t heartbeat_interval_ms_ = 5000;
  std::uint64_t heartbeat_timeout_ms_ = 15000;
};

}  // namespace gateway

#endif  // SUPLA_SRC_BRIDGE_CLIENT_H_
