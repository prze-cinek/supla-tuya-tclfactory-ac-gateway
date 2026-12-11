// SPDX-License-Identifier: MIT
// SUPLA-process side of the bridge (contract C3 version 1, the skeleton subset).
//
// Unix domain socket, one JSON object per line, at most 64 KiB per line. The
// client is driven from the main loop (Iterate) and never blocks it: the
// socket is non-blocking, so the supla-device loop keeps running (element
// callbacks must not block). After a lost connection it reconnects with a
// growing delay; the gateway answers every hello with welcome and snapshot.

#ifndef SUPLA_SRC_BRIDGE_CLIENT_H_
#define SUPLA_SRC_BRIDGE_CLIENT_H_

#include <cstddef>
#include <cstdint>
#include <functional>
#include <map>
#include <optional>
#include <string>
#include <vector>

namespace gateway {

constexpr std::size_t kMaxLineBytes = std::size_t{64} * 1024;

struct HvacState {
  std::optional<bool> power;
  std::optional<std::string> mode;
  std::optional<double> target_temperature;
  // Room temperature reported by the device; read only, never part of a command.
  // nullopt when unknown (missing or null in the message).
  std::optional<double> current_temperature;
};

bool operator==(const HvacState& left, const HvacState& right);
bool operator!=(const HvacState& left, const HvacState& right);
bool IsEmpty(const HvacState& state);

struct Capability {
  std::string access;  // writable, read_only, hidden
  std::optional<double> minimum;
  std::optional<double> maximum;
};

struct DeviceEntry {
  std::string device_id;
  std::string name;
  int first_channel = 0;
  int range_size = 0;
  // SUPLA SubDeviceId computed by the core from every range in channels.json (ADR 0001).
  std::uint8_t subdevice_id = 0;
  std::map<std::string, Capability> capabilities;
  HvacState state;
  std::string connection_state;
  std::int64_t state_revision = 0;
};

enum class MessageType {
  kWelcome,
  kHeartbeat,
  kSnapshot,
  kStateUpdate,
  kCommandResult,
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
  // snapshot
  std::vector<DeviceEntry> devices;
  // state_update, command_result
  std::string device_id;
  HvacState state;
  bool has_state = false;
  std::string connection_state;
  std::int64_t state_revision = 0;
  std::string command_id;
  std::string status;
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
