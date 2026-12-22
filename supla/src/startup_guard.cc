// SPDX-License-Identifier: MIT
#include "startup_guard.h"

#include <string>

#include "log.h"

namespace gateway {
namespace {

constexpr const char* kModule = "startup";
constexpr const char* kInstructions = "; see docs/next-steps/nas-deployment.md";

}  // namespace

std::string StartupLastError(const StartupResult& result) {
  switch (result.outcome) {
    case StartupOutcome::kBlocked:
      return BlockedReasonCode(result.blocked_reason);
    case StartupOutcome::kRejected:
      if (result.marker.state == MarkerState::kUnreadable) {
        return "rejected_marker_unreadable";
      }
      // The same codes GatewayApp reports when SUPLA Cloud rejects the gateway.
      return result.marker.reason == RejectionReason::kRegistrationDisabled
                 ? "registration_disabled"
                 : "bad_credentials";
    case StartupOutcome::kReady:
      break;
  }
  return "";
}

StartupGuard::StartupGuard(FileSystem* files, const std::string& data_dir, bool may_create_identity)
    : files_(files),
      data_dir_(data_dir),
      supla_dir_(SuplaDirectory(data_dir)),
      may_create_identity_(may_create_identity) {}

StartupResult StartupGuard::Block(BlockedReason reason, const std::string& message) const {
  StartupResult result;
  result.outcome = StartupOutcome::kBlocked;
  result.blocked_reason = reason;
  result.message = message;
  Log(Level::kError, kModule,
      message + "; the SUPLA process stops (" + BlockedReasonCode(reason) + ")" + kInstructions);
  const WriteResult written = WriteBlockedReason(*files_, supla_dir_, reason);
  if (!Written(written)) {
    Log(Level::kError, kModule,
        JoinPath(supla_dir_, state_file::kBlockedReason) + ": cannot be written (" +
            Describe(written) + ")");
  }
  return result;
}

StartupResult StartupGuard::Check(ChannelRegistry* registry) const {
  if (const int removed = RemoveBlockedReason(*files_, supla_dir_); removed != 0) {
    Log(Level::kWarning, kModule,
        JoinPath(supla_dir_, state_file::kBlockedReason) + ": old file cannot be removed (" +
            ErrorText(removed) + ")");
  }
  if (ResetJournalPresent(*files_, supla_dir_)) {
    const std::string journal = JoinPath(supla_dir_, state_file::kResetJournal);
    return Block(BlockedReason::kResetInProgress, journal + ": an identity reset did not finish");
  }
  IdentityResult identity = IdentityStore(data_dir_).LoadOrCreate(false);
  if (identity.status == IdentityStatus::kAbsent && may_create_identity_) {
    // The registry is written only after a registration, so a file with channels means
    // that the identity was lost. A new one would be a second device in SUPLA Cloud.
    const RegistryLoad known = registry->Load();
    if (known.status == RegistryStatus::kCorrupt) {
      return Block(BlockedReason::kChannelRegistryCorrupt, known.message);
    }
    if (!registry->Channels().empty()) {
      return Block(BlockedReason::kIdentityMissing,
                   JoinPath(supla_dir_, "identity") + ": missing, but the gateway was registered");
    }
    identity = IdentityStore(data_dir_).LoadOrCreate(true);
  }
  const bool absent = identity.status == IdentityStatus::kAbsent;
  if (!absent && !IsUsable(identity)) {
    return Block(BlockedReason::kIdentityCorrupt, identity.message);
  }
  if (!absent) {
    RedactIdentity(identity.identity);
  }
  // "...: new identity created", "...: identity loaded" or "...: no identity yet".
  Log(Level::kInfo, kModule, identity.message);
  const RegistryLoad load = registry->Load();
  if (load.status == RegistryStatus::kCorrupt) {
    return Block(BlockedReason::kChannelRegistryCorrupt, load.message);
  }
  StartupResult result;
  result.outcome = StartupOutcome::kReady;
  result.identity = identity.identity;
  result.identity_present = !absent;
  result.identity_created = identity.status == IdentityStatus::kCreated;
  result.marker = RejectionMarker(files_, supla_dir_).Probe();
  if (result.marker.state != MarkerState::kAbsent) {
    result.outcome = StartupOutcome::kRejected;
    result.message = JoinPath(supla_dir_, state_file::kRejected) +
                     (result.marker.state == MarkerState::kUnreadable
                          ? ": unreadable (" + result.marker.detail + "), treated as rejected"
                          : ": SUPLA Cloud rejected the gateway earlier");
    Log(Level::kWarning, kModule,
        result.message + "; not connecting to SUPLA Cloud until the SUPLA identity is reset" +
            kInstructions);
  }
  static_cast<void>(RemoveStaleTemporaries(*files_, supla_dir_));
  return result;
}

}  // namespace gateway
