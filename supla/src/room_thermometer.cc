// SPDX-License-Identifier: MIT
#include "room_thermometer.h"

#include <SuplaDevice.h>
#include <supla/channels/remote_channel.h>
#include <supla/channels/server_remote_channel.h>
#include <supla/time.h>

#include <cmath>
#include <memory>
#include <optional>
#include <string>
#include <utility>

namespace gateway {
namespace {

std::string AccessName(Supla::ChannelAccessStatus status) {
  using Status = Supla::ChannelAccessStatus;
  switch (status) {
    case Status::PENDING_APPROVAL:
      return "pending_approval";
    case Status::REJECTED:
      return "rejected";
    case Status::PROVISIONING:
      return "provisioning";
    case Status::AUTHORIZED:
      return "authorized";
    case Status::INVALID:
      return "invalid";
    case Status::LOCAL_CHANNEL:
      return "own_channel";
    case Status::RESOURCE_LIMIT:
      return "no_room";
    case Status::IDENTITY_UNRESOLVED:
      break;
  }
  return "waiting";
}

std::optional<double> Finite(double value) {
  return std::isfinite(value) ? std::optional<double>(value) : std::nullopt;
}

class RemoteThermometer : public RoomSource {
 public:
  explicit RemoteThermometer(std::unique_ptr<Supla::ChannelHandle> channel)
      : channel_(std::move(channel)) {}

  RoomReading Read() override {
    RoomReading reading;
    reading.access = AccessName(channel_->accessStatus());
    const auto state = channel_->state();
    if (state.availableFor(Supla::ChannelCapability::Temperature)) {
      reading.temperature = Finite(state.getValueDouble());
    }
    if (reading.temperature) {
      reading.received_ms = state.receivedMs();
      reading.age_s = (millis() - reading.received_ms) / 1000;
    }
    return reading;
  }

 private:
  std::unique_ptr<Supla::ChannelHandle> channel_;
};

}  // namespace

std::unique_ptr<RoomSource> CreateRoomThermometer(std::uint32_t channel_id, bool through_server) {
  std::unique_ptr<Supla::ChannelHandle> channel;
  if (through_server) {
    channel = std::make_unique<Supla::ServerRemoteChannel>(channel_id);
  } else {
    channel = std::make_unique<Supla::RemoteChannel>(channel_id, Supla::READ);
  }
  return std::make_unique<RemoteThermometer>(std::move(channel));
}

}  // namespace gateway
