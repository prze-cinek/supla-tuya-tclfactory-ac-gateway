// SPDX-License-Identifier: MIT
// Apart from suplan_probe.cc, because the library's log header and log.h of the
// gateway declare the same function.
#include "suplan_stack.h"

#include <SuplaDevice.h>
#include <supla/network/network.h>
#include <supla/suplan/bootstrap.h>
#include <supla/suplan/owned_stack.h>
#include <suplan_crypto_openssl.h>
#include <suplan_udp_linux.h>

#include <memory>
#include <utility>

namespace probe {
namespace {

struct Settings {
  std::uint16_t udp_port = 0;
  std::function<void(const std::string&)> say;
};

// The library creates the stack through a plain function, without a context.
Settings& Current() {
  static Settings settings;
  return settings;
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
    const std::string port = std::to_string(Current().udp_port);
    if (!LinuxUdpPort::open("0.0.0.0", Current().udp_port, Supla::SupLan::kMaxDatagramPayload)) {
      Current().say("nie można otworzyć portu UDP " + port);
      return false;
    }
    if (joinedMulticastInterfaceCount() == 0) {
      Current().say("żaden interfejs sieci nie przyjął multicastu");
      close();
      return false;
    }
    Current().say("sieć lokalna gotowa: UDP " + port +
                  ", interfejsy: " + std::to_string(joinedMulticastInterfaceCount()));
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

bool EnableSupLan(std::uint16_t udp_port, std::function<void(const std::string&)> say) {
  Current() = {udp_port, std::move(say)};
  return Supla::Device::requestSupLan(&SuplaDevice, CreateStack);
}

void ReleaseSupLan() { Supla::Device::releaseSupLan(&SuplaDevice); }

}  // namespace probe
