// SPDX-License-Identifier: MIT
// Without log.h: the library's log header declares the same function.
#include "suplan_stack.h"

#include <SuplaDevice.h>
#include <supla/network/network.h>
#include <supla/suplan/bootstrap.h>
#include <supla/suplan/owned_stack.h>
#include <suplan_crypto_openssl.h>
#include <suplan_udp_linux.h>

#include <memory>
#include <optional>
#include <utility>

namespace gateway {
namespace {

struct Settings {
  std::uint16_t udp_port = 0;
  std::function<void(SupLanSocket, int)> on_socket;
  std::optional<SupLanSocket> last;  // open() is tried again every second
};

// The library creates the stack through a plain function, without a context.
Settings& Current() {
  static Settings settings;
  return settings;
}

void Tell(SupLanSocket socket, int interfaces) {
  if (Current().last != socket) {
    Current().last = socket;
    Current().on_socket(socket, interfaces);
  }
}

// The Linux socket with the lifecycle the library expects. The library has both
// parts, but joins them only for ESP (platform_bootstrap.cpp) and in its example.
class Transport : public Supla::SupLan::LinuxUdpPort,
                  public Supla::Protocol::SupLanTransportLifecycle {
 public:
  bool networkReady(std::uint32_t /*now_ms*/) override {
    return Supla::Network::IsReady() && hasActiveMulticastInterface();
  }
  [[nodiscard]] bool isOpen() const override { return LinuxUdpPort::isOpen(); }
  bool open() override {
    if (!LinuxUdpPort::open("0.0.0.0", Current().udp_port, Supla::SupLan::kMaxDatagramPayload)) {
      Tell(SupLanSocket::kPortBusy, 0);
      return false;
    }
    if (joinedMulticastInterfaceCount() == 0) {
      Tell(SupLanSocket::kNoMulticast, 0);
      close();
      return false;
    }
    Tell(SupLanSocket::kReady, static_cast<int>(joinedMulticastInterfaceCount()));
    return true;
  }
  void close() override { LinuxUdpPort::close(); }
};

using Stack = Supla::Device::OwnedSupLanStack<Supla::SupLan::OpenSslCryptoPort, Transport>;

Supla::Device::SupLanStack* CreateStack(SuplaDeviceClass* device, std::uint8_t version) {
  auto stack = std::make_unique<Stack>(device, version);
  return stack->initialize() ? stack.release() : nullptr;  // the library deletes it
}

}  // namespace

bool EnableSupLan(std::uint16_t udp_port, std::function<void(SupLanSocket, int)> on_socket) {
  Current() = {udp_port, std::move(on_socket), std::nullopt};
  return Supla::Device::requestSupLan(&SuplaDevice, CreateStack);
}

void ReleaseSupLan() { Supla::Device::releaseSupLan(&SuplaDevice); }

}  // namespace gateway
