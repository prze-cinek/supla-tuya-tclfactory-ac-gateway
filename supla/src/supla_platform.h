// SPDX-License-Identifier: MIT
// SuplaPlatform on top of the real supla-device library (Linux port).

#ifndef SUPLA_SRC_SUPLA_PLATFORM_H_
#define SUPLA_SRC_SUPLA_PLATFORM_H_

#include <linux_clock.h>
#include <linux_network.h>

#include <cstdint>
#include <memory>
#include <string>

#include "app.h"

namespace gateway {

class SuplaDevicePlatform : public SuplaPlatform {
 public:
  explicit SuplaDevicePlatform(Level level);
  std::unique_ptr<HvacPort> CreateHvac(int channel_number, std::uint8_t subdevice_id,
                                       int main_thermometer_channel) override;
  std::unique_ptr<ThermometerPort> CreateThermometer(int channel_number,
                                                     std::uint8_t subdevice_id) override;
  std::unique_ptr<ExtraChannelPort> CreateExtra(const ExtraChannel& spec, int channel_number,
                                                std::uint8_t subdevice_id) override;
  void SetGateway(const std::string& version, bool update_check) override;
  bool TakeUpdateQuestion() override;
  void AnswerUpdate(const UpdateAnswer& answer) override;
  bool EnableSupLan() override;
  std::unique_ptr<RoomSource> CreateRoomSource(const RoomSensor& sensor) override;
  bool Begin(const Identity& identity, const std::string& server,
             const std::string& email) override;
  void UseLegacyProtocol() override;
  void Iterate() override;
  int Status() override;
  void SendSubdeviceDetails(std::uint8_t subdevice_id, const std::string& name,
                            const std::string& serial) override;
  bool PrepareForShutdown() override;

 private:
  Supla::LinuxClock clock_;
  std::unique_ptr<Supla::LinuxNetwork> network_;
};

}  // namespace gateway

#endif  // SUPLA_SRC_SUPLA_PLATFORM_H_
