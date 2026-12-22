// SPDX-License-Identifier: MIT
#include "update_check.h"

#include <supla/time.h>

#include <algorithm>
#include <optional>
#include <string>
#include <utility>

#include "log.h"

namespace gateway {
namespace {

constexpr const char* kModule = "update";

// The base class deletes its strings with delete[].
char* NewText(const std::string& text) {
  auto* copy = new char[text.size() + 1];  // NOLINT(cppcoreguidelines-owning-memory)
  std::copy(text.begin(), text.end(), copy);
  copy[text.size()] = '\0';  // NOLINT(cppcoreguidelines-pro-bounds-pointer-arithmetic)
  return copy;
}

}  // namespace

void UpdateMailbox::Ask() {
  question_ = true;
  waiting_ = true;
  answer_.reset();
}

bool UpdateMailbox::TakeQuestion() { return std::exchange(question_, false); }

void UpdateMailbox::Answer(UpdateAnswer answer) {
  if (waiting_) {
    answer_ = std::move(answer);
  }
}

std::optional<UpdateAnswer> UpdateMailbox::TakeAnswer() {
  return std::exchange(answer_, std::nullopt);
}

void UpdateMailbox::Close() {
  question_ = false;
  waiting_ = false;
  answer_.reset();
}

UpdateMailbox& GlobalUpdateMailbox() {
  static UpdateMailbox mailbox;
  return mailbox;
}

UpdateCheck::UpdateCheck(SuplaDeviceClass* device, const char* url, UpdateMailbox* mailbox)
    : SwUpdate(device, url, Supla::SwUpdateMode::OnlyCheck), mailbox_(mailbox) {}

void UpdateCheck::iterate() {
  if (isAborted()) {
    return;
  }
  const std::uint32_t now = millis();
  if (!asked_ms_) {
    asked_ms_ = now;
    mailbox_->Ask();
    return;
  }
  if (const auto answer = mailbox_->TakeAnswer()) {
    Finish(*answer);
  } else if (now - *asked_ms_ > kUpdateAnswerWaitMs) {
    Finish({"error", "", ""});
  }
}

void UpdateCheck::Finish(const UpdateAnswer& answer) {
  mailbox_->Close();
  abort = true;  // the end of a check, also of a good one (sw_update.h)
  if (answer.result == "available" && !answer.version.empty()) {
    newVersion = NewText(answer.version);
    changelogUrl = NewText(answer.url);
    notifyFinished(true);
  } else if (answer.result == "up_to_date") {
    notifyFinished(Supla::Device::SwUpdateResult::UP_TO_DATE);
  } else {
    notifyFinished(false);
  }
  Log(Level::kInfo, kModule,
      "update check for SUPLA Cloud result=" + answer.result +
          (answer.version.empty() ? "" : " version=" + answer.version));
}

Supla::Device::SwUpdate* CreateUpdateCheck(SuplaDeviceClass* device, const char* url,
                                           Supla::SwUpdateMode mode) {
  if (mode != Supla::SwUpdateMode::OnlyCheck) {
    Log(Level::kInfo, kModule,
        "the gateway does not install updates by itself; start the new image on the host");
    return nullptr;
  }
  // The library owns the updater and deletes it.
  return new UpdateCheck(  // NOLINT(cppcoreguidelines-owning-memory)
      device, url, &GlobalUpdateMailbox());
}

}  // namespace gateway
