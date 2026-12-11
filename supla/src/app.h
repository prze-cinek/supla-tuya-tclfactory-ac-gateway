// SPDX-License-Identifier: MIT
// The SUPLA process: bridge client, HVAC channels and the SUPLA Cloud link.
//
// Start-up (WF3 steps 8-9): connect to the bridge, wait for the first
// snapshot, create one main thermometer and one HVAC channel per device in
// its channel range, then,
// when SUPLA_EMAIL and SUPLA_SERVER are set and the identity loads, register
// with the SUPLA server (protocol 27, needed for subdevices). Without them the
// process stays connected to the bridge and reports registration "error" with
// last_error "not_configured: <variable>" (BR6.2). A rejection by the server
// stops further attempts and never creates a new identity (BR6.3).

#ifndef SUPLA_SRC_APP_H_
#define SUPLA_SRC_APP_H_

#include <cstdint>
#include <functional>
#include <map>
#include <memory>
#include <optional>
#include <string>
#include <vector>

#include "bridge_client.h"
#include "hvac_channel.h"
#include "identity_store.h"
#include "log.h"

namespace gateway {

constexpr int kSuplaProtocolVersion = 27;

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

// What the application needs from supla-device; the tests use a fake.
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
  virtual bool Begin(const Identity& identity, const std::string& server,
                     const std::string& email) = 0;
  virtual void Iterate() = 0;
  virtual int Status() = 0;
  virtual void SendSubdeviceDetails(std::uint8_t subdevice_id, const std::string& name,
                                    const std::string& serial) = 0;
};

class GatewayApp {
 public:
  GatewayApp(AppConfig config, SuplaPlatform* platform, std::uint64_t start_ms,
             BridgeClientOptions bridge_options = {});

  void Iterate(std::uint64_t now_ms);
  void Stop();
  [[nodiscard]] const CloudStatus& Status() const { return status_; }
  [[nodiscard]] bool ChannelsCreated() const { return channels_created_; }
  [[nodiscard]] bool Registering() const { return began_; }

 private:
  struct Device {
    DeviceEntry entry;
    std::unique_ptr<ThermometerPort> thermometer;  // null for a range of one channel
    std::unique_ptr<HvacPort> port;
    HvacState confirmed;
    HvacSettings synced;
    std::optional<std::string> pending_command;
    std::uint64_t pending_since_ms = 0;
    bool details_sent = false;
  };

  void OnMessage(const BridgeMessage& message);
  void OnConnection(bool connected);
  void CreateChannels(const std::vector<DeviceEntry>& devices);
  void StartCloud();
  void UpdateDevice(const std::string& device_id, const HvacState& state,
                    const std::string& connection_state);
  void FinishCommand(const BridgeMessage& message);
  static void ApplyConfirmed(Device* device);
  static void ShowTemperature(Device* device);
  static void SetDeviceOnline(Device* device, bool online);
  void PollUserChanges(std::uint64_t now_ms);
  void ExpireCommands(std::uint64_t now_ms);
  void SendNextSubdeviceDetails();
  void Report(const CloudStatus& status, bool force);

  AppConfig config_;
  SuplaPlatform* platform_;
  BridgeClient bridge_;
  std::map<std::string, Device> devices_;
  CloudStatus status_;
  bool channels_created_ = false;
  bool began_ = false;
  bool frozen_ = false;
  std::uint64_t now_ms_ = 0;
  std::uint64_t command_counter_ = 0;
  std::string command_prefix_;
  std::uint64_t command_wait_ms_ = 12000;
};

}  // namespace gateway

#endif  // SUPLA_SRC_APP_H_
