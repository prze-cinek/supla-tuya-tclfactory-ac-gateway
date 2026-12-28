// SPDX-License-Identifier: MIT
// The SupLAN stack of supla-device on Linux: OpenSSL and a UDP socket.
#ifndef SUPLA_SRC_SUPLAN_STACK_H_
#define SUPLA_SRC_SUPLAN_STACK_H_

#include <cstdint>
#include <functional>

namespace gateway {

constexpr std::uint16_t kSupLanUdpPort = 2016;

enum class SupLanSocket { kReady, kPortBusy, kNoMulticast };

// Before SuplaDevice.begin() with protocol 30. on_socket gets every change of the
// socket and the number of network interfaces that joined the multicast group.
bool EnableSupLan(std::uint16_t udp_port, std::function<void(SupLanSocket, int)> on_socket);
// While the network object and the channels still exist: the stack uses them.
void ReleaseSupLan();

}  // namespace gateway

#endif  // SUPLA_SRC_SUPLAN_STACK_H_
