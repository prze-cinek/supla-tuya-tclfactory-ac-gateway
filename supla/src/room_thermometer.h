// SPDX-License-Identifier: MIT
// Reads one thermometer of another SUPLA device (SupLAN), read only.
#ifndef SUPLA_SRC_ROOM_THERMOMETER_H_
#define SUPLA_SRC_ROOM_THERMOMETER_H_

#include <cstdint>
#include <memory>

#include "app.h"

namespace gateway {

// Before SuplaDevice.begin(). through_server: a server stream, which works with
// every thermometer; otherwise directly in the home network from a SupLAN device.
std::unique_ptr<RoomSource> CreateRoomThermometer(std::uint32_t channel_id, bool through_server);

}  // namespace gateway

#endif  // SUPLA_SRC_ROOM_THERMOMETER_H_
