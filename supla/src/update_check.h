// SPDX-License-Identifier: MIT
// "Check available updates" of SUPLA Cloud: information only, nothing is installed.
//
// The library asks the factory for an updater when SUPLA Cloud sends a command.
// Only the check gets one: it leaves a question here, GatewayApp sends it over the
// bridge (check_update) and puts the answer (update_info) back; the updater then
// ends and the library reports the version to SUPLA Cloud. An installation, asked
// for in SUPLA Cloud or started by the library on its own, is declined: a container
// cannot replace itself.

#ifndef SUPLA_SRC_UPDATE_CHECK_H_
#define SUPLA_SRC_UPDATE_CHECK_H_

#include <SuplaDevice.h>
#include <supla/device/sw_update.h>

#include <cstdint>
#include <optional>
#include <string>

namespace gateway {

// Longer than the gateway waits for ghcr.io (FETCH_TIMEOUT_S in gateway/updates.py).
constexpr std::uint32_t kUpdateAnswerWaitMs = 12000;

struct UpdateAnswer {
  std::string result;   // available, up_to_date, error
  std::string version;  // only with available
  std::string url;
};

// One question at a time between the updater of the library and GatewayApp.
class UpdateMailbox {
 public:
  void Ask();
  // True once per question.
  bool TakeQuestion();
  // An answer nobody waits for is dropped.
  void Answer(UpdateAnswer answer);
  std::optional<UpdateAnswer> TakeAnswer();
  void Close();

 private:
  bool question_ = false;
  bool waiting_ = false;
  std::optional<UpdateAnswer> answer_;
};

UpdateMailbox& GlobalUpdateMailbox();

class UpdateCheck : public Supla::Device::SwUpdate {
 public:
  UpdateCheck(SuplaDeviceClass* device, const char* url, UpdateMailbox* mailbox);
  void iterate() override;

 private:
  void Finish(const UpdateAnswer& answer);

  UpdateMailbox* mailbox_;
  std::optional<std::uint32_t> asked_ms_;
};

// The factory for SuplaDevice.setSwUpdateFactory; null for everything but a check.
Supla::Device::SwUpdate* CreateUpdateCheck(SuplaDeviceClass* device, const char* url,
                                           Supla::SwUpdateMode mode);

}  // namespace gateway

#endif  // SUPLA_SRC_UPDATE_CHECK_H_
