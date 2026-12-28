// SPDX-License-Identifier: MIT
// The SUPLA process: bridge client, channels and the SUPLA Cloud link
// (LC-U6-1; U6 BR1.1-BR1.7, BR2.1-BR2.9, BR3.1-BR3.8, BR4.1-BR4.3, BR5.2, BR5.3).
//
// Start-up: connect to the bridge, wait for the first snapshot, build the channel
// plan (per device: HVAC on offset 0, main thermometer on 1 when the range has two
// channels or more, then every extra channel with an adapter), match it with the
// channel registry (registered channels missing from the snapshot become offline
// placeholders; the same number with another type, function or subdevice is a
// channel_conflict and the registered channel stays) and create every channel
// before StartCloud. Then, when SUPLA_EMAIL and SUPLA_SERVER are set, register
// with the SUPLA server (protocol 30, or 27 when the server refuses 30; subdevices
// need at least 25). Without them the
// process stays connected to the bridge and reports registration "error" with
// last_error "not_configured: <variable>".
//
// After StartCloud a changed channel set (a new device in device_added, a new
// extra channel in a later snapshot) opens a 5 s window that is not extended;
// then the process reports channel_set_changed and ExitCode() becomes 3 (main
// saves the configuration and restarts through the supervisor). A device that
// comes back with the numbers, types and functions of placeholders is pinned to
// them without a restart. access, active, state and connection_state change in
// place. A rejection by the server writes the rejection marker first, then
// reports rejected_* and stops further attempts; it never creates a new identity.
// With a StartupGuard result "blocked" the process only reports the code after
// welcome (or after 10 s without one) and ExitCode() becomes 4.

#ifndef SUPLA_SRC_APP_H_
#define SUPLA_SRC_APP_H_

#include <cstddef>
#include <cstdint>
#include <functional>
#include <map>
#include <memory>
#include <optional>
#include <string>
#include <vector>

#include "bridge_client.h"
#include "channel_adapters.h"
#include "channel_registry.h"
#include "command_deduper.h"
#include "hvac_channel.h"
#include "identity_store.h"
#include "log.h"
#include "startup_guard.h"
#include "state_files.h"
#include "update_check.h"

namespace gateway {

// A server older than v26.12 refuses protocol 30; then the process goes on with
// 27 until it ends. Every start tries 30 again, so nothing is kept on disk.
constexpr int kSuplaProtocolVersion = 30;
constexpr int kSuplaLegacyProtocolVersion = 27;

struct AppConfig {
  std::string email;
  std::string server;
  std::string data_dir = "/data";
  std::string bridge_socket = "/run/gateway/bridge.sock";
  Level level = Level::kInfo;
};

// Reads only the variables the core passes on (SD2).
AppConfig ConfigFromEnvironment(const std::function<const char*(const char*)>& lookup);

struct CloudStatus {
  std::string cloud_connection = "disconnected";
  std::string registration = "pending";
  std::string last_error;
};

bool operator==(const CloudStatus& left, const CloudStatus& right);
bool operator!=(const CloudStatus& left, const CloudStatus& right);
// rejected_device_removed or rejected_registration_disabled (BR6.3).
bool IsRejected(const CloudStatus& status);

// SuplaDevice status code -> the C3 supla_status fields.
CloudStatus StatusFromCode(int code);
// supla_status of a start that StartupGuard did not let reach SUPLA Cloud.
CloudStatus StatusFromStartup(const StartupResult& result);
// Every last_error code the process sends besides status_<code> and
// not_configured: <variables> (OD-U6-2); none carries a value from a file.
const std::vector<std::string>& LastErrorCodes();

// What the application needs from supla-device; the tests use a fake.
// Reads the thermometer of another SUPLA device.
class RoomSource {
 public:
  RoomSource() = default;
  virtual ~RoomSource() = default;
  RoomSource(const RoomSource&) = delete;
  RoomSource& operator=(const RoomSource&) = delete;
  RoomSource(RoomSource&&) = delete;
  RoomSource& operator=(RoomSource&&) = delete;
  virtual RoomReading Read() = 0;
};

class SuplaPlatform {
 public:
  SuplaPlatform() = default;
  virtual ~SuplaPlatform() = default;
  SuplaPlatform(const SuplaPlatform&) = delete;
  SuplaPlatform& operator=(const SuplaPlatform&) = delete;
  SuplaPlatform(SuplaPlatform&&) = delete;
  SuplaPlatform& operator=(SuplaPlatform&&) = delete;

  // main_thermometer_channel is kNoThermometer or a channel made by CreateThermometer.
  virtual std::unique_ptr<HvacPort> CreateHvac(int channel_number, std::uint8_t subdevice_id,
                                               int main_thermometer_channel) = 0;
  virtual std::unique_ptr<ThermometerPort> CreateThermometer(int channel_number,
                                                             std::uint8_t subdevice_id) = 0;
  // An extra channel from the adapter table; null when the kind has no adapter.
  virtual std::unique_ptr<ExtraChannelPort> CreateExtra(const ExtraChannel& spec,
                                                        int channel_number,
                                                        std::uint8_t subdevice_id) = 0;
  // Before Begin(): the version SUPLA Cloud shows, and whether it may offer the update check.
  virtual void SetGateway(const std::string& version, bool update_check) = 0;
  // True once after somebody clicked the update check in SUPLA Cloud.
  virtual bool TakeUpdateQuestion() = 0;
  virtual void AnswerUpdate(const UpdateAnswer& answer) = 0;
  // Before Begin(), only when a device has a room thermometer: SupLAN for this run.
  virtual bool EnableSupLan() = 0;
  virtual std::unique_ptr<RoomSource> CreateRoomSource(const RoomSensor& sensor) = 0;
  virtual bool Begin(const Identity& identity, const std::string& server,
                     const std::string& email) = 0;
  // After a protocol version error: the next connection uses the legacy version,
  // and Status() no longer reports the error. SupLAN needs the newer one, so it ends:
  // no RoomSource may exist any more.
  virtual void UseLegacyProtocol() = 0;
  virtual void Iterate() = 0;
  virtual int Status() = 0;
  virtual void SendSubdeviceDetails(std::uint8_t subdevice_id, const std::string& name,
                                    const std::string& serial) = 0;
  // supla-device's prepareForShutdown(): saves the configuration (RD-U6-4).
  virtual bool PrepareForShutdown() = 0;
};

// What main() hands over besides the configuration.
struct AppContext {
  // Result of StartupGuard. Without one the identity is loaded at StartCloud (U1).
  std::optional<StartupResult> startup;
  ChannelRegistry* registry = nullptr;  // loaded by StartupGuard; optional
  FileSystem* files = nullptr;          // the rejection marker; DefaultFileSystem() if null
  std::uint64_t channel_set_window_ms = 5000;
  std::uint64_t blocked_welcome_wait_ms = 10000;
};

class GatewayApp {
 public:
  GatewayApp(AppConfig config, SuplaPlatform* platform, std::uint64_t start_ms,
             BridgeClientOptions bridge_options = {}, AppContext context = {});

  void Iterate(std::uint64_t now_ms);
  void Stop();
  // Before the process ends (SIGTERM or ExitCode()): saves the configuration
  // through prepareForShutdown (not when blocked), then leaves the bridge.
  void Shutdown();
  // 3 after a channel set change, 4 when blocked; nullopt while running.
  [[nodiscard]] std::optional<int> ExitCode() const { return exit_code_; }
  [[nodiscard]] const CloudStatus& Status() const { return status_; }
  [[nodiscard]] bool ChannelsCreated() const { return channels_created_; }
  [[nodiscard]] bool Registering() const { return began_; }
  [[nodiscard]] bool ChannelSetChangePending() const { return window_end_ms_.has_value(); }
  [[nodiscard]] std::size_t PlaceholderCount() const { return placeholders_.size(); }

 private:
  struct Extra {
    ExtraChannel spec;
    int number = 0;
    std::unique_ptr<ExtraChannelPort> port;
    std::optional<ExtraValue> synced;
  };

  struct Device {
    DeviceEntry entry;
    std::unique_ptr<ThermometerPort> thermometer;  // null for a range of one channel
    std::unique_ptr<HvacPort> port;                // null when its number is in conflict
    std::vector<Extra> extras;
    std::vector<RegisteredChannel> planned;  // the whole plan of the device
    std::vector<RegisteredChannel> created;  // the channels it has
    HvacState confirmed;
    HvacSettings synced;
    bool shadow_off = false;
    bool removed = false;
    CommandDeduper deduper;
    std::optional<std::string> pending_command;
    std::uint64_t pending_since_ms = 0;
    bool details_sent = false;
    // The weekly schedule last sent to the gateway (read only, for the panel).
    std::optional<ScheduleView> schedule_sent;
  };

  struct Placeholder {
    RegisteredChannel channel;
    std::unique_ptr<HvacPort> hvac;
    std::unique_ptr<ThermometerPort> thermometer;
    std::unique_ptr<ExtraChannelPort> extra;
  };

  struct Planned {
    enum class Role { kHvac, kThermometer, kExtra };
    Role role = Role::kHvac;
    RegisteredChannel channel;
    std::size_t extra_index = 0;
  };

  struct Poll {
    HvacState changes;
    PollVerdict verdict;
    HvacSettings target;
    bool hvac = false;
  };

  void OnMessage(const BridgeMessage& message);
  void OnConnection(bool connected);
  // Once: a server that refuses the protocol version gets the legacy one.
  void CheckProtocolVersion();
  // The room thermometers from the gateway. They are fixed before the library starts,
  // so another list later restarts the process (exit code 3).
  void OnRoomSensors(const std::vector<RoomSensor>& sensors);
  void StartRoomSensors();
  // Sends a reading when it changed (checked every few seconds).
  void SendRoomReadings(std::uint64_t now_ms);
  // Sends a device's weekly schedule when it changed (checked every few seconds).
  void SendSchedules(std::uint64_t now_ms);
  std::vector<Planned> PlanFor(const DeviceEntry& entry);
  void CreateChannels(const std::vector<DeviceEntry>& devices);
  void BuildDevice(const DeviceEntry& entry, const std::vector<Planned>& plan,
                   const std::vector<int>& skipped);
  void FinishDevice(Device device);
  void CreatePlaceholder(const RegisteredChannel& channel);
  void StartCloud();
  void OnLaterSnapshot(const std::vector<DeviceEntry>& devices);
  void OnDeviceAdded(const DeviceEntry& entry);
  bool PinDevice(const DeviceEntry& entry, const std::vector<Planned>& plan);
  void OnDeviceRemoved(const std::string& device_id);
  [[nodiscard]] static bool PlanChanged(const Device& device, const std::vector<Planned>& plan);
  void UpdateInPlace(Device* device, const DeviceEntry& entry);
  void NoteChannelSetChange(const std::string& what, std::size_t new_channels);
  void TickChannelSet(std::uint64_t now_ms);
  void UpdateDevice(const std::string& device_id, const HvacState& state,
                    const std::string& connection_state);
  void FinishCommand(const BridgeMessage& message);
  static void ApplyConfirmed(Device* device);
  // After a command result or timeout: like ApplyConfirmed, but a channel the
  // user changed while the command waited keeps that change for the next poll.
  static void ApplyConfirmedAfterCommand(Device* device);
  static void ShowTemperature(Device* device);
  static void SetDeviceOnline(Device* device, bool online);
  [[nodiscard]] static bool DeviceOnline(const Device& device);
  void PollUserChanges(std::uint64_t now_ms);
  Poll PollHvac(Device* device, std::uint64_t now_ms, bool can_send);
  Poll PollSchedule(Device* device, const HvacSettings& current, std::uint64_t now_ms,
                    bool can_send);
  static void PollExtras(Device* device, bool can_send, HvacState* changes);
  void SendCommand(Device* device, const Poll& poll, const HvacState& changes,
                   std::uint64_t now_ms);
  void ExpireCommands(std::uint64_t now_ms);
  void SendNextSubdeviceDetails();
  void RecordRegistered();
  void OnRejected(const CloudStatus& status);
  [[nodiscard]] CloudStatus WithConflict(CloudStatus status) const;
  [[nodiscard]] std::size_t ChannelCount() const;
  void Report(const CloudStatus& status, bool force);

  AppConfig config_;
  SuplaPlatform* platform_;
  AppContext context_;
  FileSystem* files_;
  BridgeClient bridge_;
  std::map<std::string, Device> devices_;
  std::map<int, Placeholder> placeholders_;
  std::vector<int> conflicts_;
  CloudStatus status_;
  WarnOnce warn_once_;
  bool channels_created_ = false;
  bool began_ = false;
  bool frozen_ = false;
  bool legacy_protocol_ = false;
  bool blocked_ = false;
  bool blocked_reported_ = false;
  bool registry_recorded_ = false;
  std::optional<int> exit_code_;
  std::optional<std::uint64_t> window_end_ms_;
  std::size_t pending_new_channels_ = 0;
  std::optional<std::uint64_t> first_iterate_ms_;
  std::optional<std::uint64_t> schedule_checked_ms_;  // last check of the weekly schedules
  std::vector<RoomSensor> room_sensors_;
  struct Room {
    std::string device_id;
    std::unique_ptr<RoomSource> source;  // null: SupLAN does not work here
    std::optional<RoomReading> sent;
  };
  std::vector<Room> rooms_;
  std::optional<std::uint64_t> rooms_checked_ms_;
  std::uint64_t now_ms_ = 0;
  std::uint64_t command_counter_ = 0;
  std::string command_prefix_;
  std::uint64_t command_wait_ms_ = 12000;
};

}  // namespace gateway

#endif  // SUPLA_SRC_APP_H_
