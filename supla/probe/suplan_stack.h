// SPDX-License-Identifier: MIT
// The SupLAN stack of supla-device on Linux: OpenSSL and a UDP socket.
#ifndef SUPLA_PROBE_SUPLAN_STACK_H_
#define SUPLA_PROBE_SUPLAN_STACK_H_

#include <cstdint>
#include <functional>
#include <string>

namespace probe {

// Before SuplaDevice.begin() with protocol 30. say gets the news of the socket.
bool EnableSupLan(std::uint16_t udp_port, std::function<void(const std::string&)> say);
// While the network object and the channels still exist: the stack uses them.
void ReleaseSupLan();

}  // namespace probe

#endif  // SUPLA_PROBE_SUPLAN_STACK_H_
