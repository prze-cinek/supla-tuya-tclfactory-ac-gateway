// SPDX-License-Identifier: MIT
#include "supla_platform.h"

#include <SuplaDevice.h>
#include <supla/protocol/supla_srpc.h>
#include <syslog.h>

#include <array>
#include <cstdio>
#include <cstring>
#include <memory>
#include <string>

#include "room_thermometer.h"
#include "suplan_stack.h"

namespace gateway {
namespace {

constexpr const char* kModule = "suplan";
constexpr const char* kDeviceName = "SUPLA Tuya AC gateway";

void CopyText(char* target, std::size_t size, const std::string& text) {
  if (std::snprintf(target, size, "%s", text.c_str()) < 0 && size > 0) {
    *target = '\0';
  }
}

void LogSocket(SupLanSocket socket, int interfaces) {
  const std::string port = "UDP " + std::to_string(kSupLanUdpPort);
  if (socket == SupLanSocket::kReady) {
    Log(Level::kInfo, kModule,
        "SupLAN ready on " + port + " interfaces=" + std::to_string(interfaces));
  } else if (socket == SupLanSocket::kPortBusy) {
    Log(Level::kWarning, kModule, "SupLAN cannot open " + port);
  } else {
    Log(Level::kWarning, kModule, "SupLAN: no network interface accepted multicast");
  }
}

}  // namespace

SuplaDevicePlatform::SuplaDevicePlatform(Level level) {
  SuplaDevice.setLogLevel(level == Level::kDebug ? LOG_DEBUG : LOG_INFO);
  SuplaDevice.setProtoVerboseLog(false);  // SRPC dumps may contain secrets
}

std::unique_ptr<HvacPort> SuplaDevicePlatform::CreateHvac(int channel_number,
                                                          std::uint8_t subdevice_id,
                                                          int main_thermometer_channel) {
  return std::make_unique<GatewayHvac>(channel_number, subdevice_id, main_thermometer_channel);
}

std::unique_ptr<ThermometerPort> SuplaDevicePlatform::CreateThermometer(int channel_number,
                                                                        std::uint8_t subdevice_id) {
  return std::make_unique<GatewayThermometer>(channel_number, subdevice_id);
}

std::unique_ptr<ExtraChannelPort> SuplaDevicePlatform::CreateExtra(const ExtraChannel& spec,
                                                                   int channel_number,
                                                                   std::uint8_t subdevice_id) {
  return CreateAdapter(spec, channel_number, subdevice_id);
}

// Calls onSoftReset (empty for every element), saves element states (no state
// storage here) and commits GatewayConfig, also without an earlier begin().
bool SuplaDevicePlatform::PrepareForShutdown() { return SuplaDevice.prepareForShutdown(); }

void SuplaDevicePlatform::SetGateway(const std::string& version, bool update_check) {
  if (!version.empty()) {
    SuplaDevice.setSwVersion(version.c_str());
  }
  if (update_check) {
    SuplaDevice.setSwUpdateFactory(CreateUpdateCheck);
    // Only the flag: setAutomaticFirmwareUpdateSupported() would also show the
    // automatic update policy, which this gateway does not have.
    SuplaDevice.addFlags(SUPLA_DEVICE_FLAG_AUTOMATIC_FIRMWARE_UPDATE_SUPPORTED);
  }
}

bool SuplaDevicePlatform::TakeUpdateQuestion() { return GlobalUpdateMailbox().TakeQuestion(); }

void SuplaDevicePlatform::AnswerUpdate(const UpdateAnswer& answer) {
  GlobalUpdateMailbox().Answer(answer);
}

bool SuplaDevicePlatform::EnableSupLan() {
  return gateway::EnableSupLan(kSupLanUdpPort, LogSocket);
}

std::unique_ptr<RoomSource> SuplaDevicePlatform::CreateRoomSource(const RoomSensor& sensor) {
  return CreateRoomThermometer(sensor.channel_id, sensor.through_server);
}

bool SuplaDevicePlatform::Begin(const Identity& identity, const std::string& server,
                                const std::string& email) {
  network_ = std::make_unique<Supla::LinuxNetwork>();
  SuplaDevice.setName(kDeviceName);
  std::array<char, kIdentityBytes> guid{};
  std::array<char, kIdentityBytes> authkey{};
  std::memcpy(guid.data(), identity.guid.data(), guid.size());
  std::memcpy(authkey.data(), identity.authkey.data(), authkey.size());
  return SuplaDevice.begin(guid.data(), server.c_str(), email.c_str(), authkey.data(),
                           kSuplaProtocolVersion);
}

// The library opens every connection with the version set here.
void SuplaDevicePlatform::UseLegacyProtocol() {
  ReleaseSupLan();  // nothing to do without it
  if (auto* srpc = SuplaDevice.getSrpcLayer(); srpc != nullptr) {
    srpc->setVersion(kSuplaLegacyProtocolVersion);
  }
  SuplaDevice.status(STATUS_SERVER_DISCONNECTED, "Not connected to Supla server");
}

void SuplaDevicePlatform::Iterate() { SuplaDevice.iterate(); }

int SuplaDevicePlatform::Status() { return SuplaDevice.getCurrentStatus(); }

void SuplaDevicePlatform::SendSubdeviceDetails(std::uint8_t subdevice_id, const std::string& name,
                                               const std::string& serial) {
  auto* srpc = SuplaDevice.getSrpcLayer();
  if (srpc == nullptr) {
    return;
  }
  TDS_SubdeviceDetails details = {};
  details.SubDeviceId = subdevice_id;
  CopyText(static_cast<char*>(details.Name), sizeof(details.Name), name);
  CopyText(static_cast<char*>(details.SerialNumber), sizeof(details.SerialNumber), serial);
  srpc->sendSubdeviceDetails(&details);
}

}  // namespace gateway
