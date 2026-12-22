// SPDX-License-Identifier: MIT
// StartupGuard: state on disk that does not repair itself stops the start
// (LC-U6-9; U6 BR1.6, BR5.1, BR5.2, BR5.8; RD-U6-6, SD-U6-4).
//
// Check() runs in main() before the platform, GatewayConfig and the channels, in
// this order:
//   0. removes an old blocked-reason (ENOENT is fine, another error is a warning);
//   1. reset-in-progress exists (any lstat result but ENOENT) -> blocked;
//   2. identity: loaded, or created once when may_create_identity (main passes
//      SUPLA_EMAIL and SUPLA_SERVER both set, as in U1); without it a missing file
//      stays missing (identity_present false, the app does not connect); missing
//      with channels in the registry -> blocked, nothing is created; damaged
//      or unreadable -> blocked, the file is not overwritten; the GUID and
//      AUTHKEY go to the redactor at once; the IdentityStore line is logged;
//   3. channel registry: missing -> empty; anything else wrong -> blocked;
//   4. rejection marker: rejected or unreadable -> kRejected (no SUPLA Cloud);
//   5. removes temporaries an interrupted atomic write left.
// When blocked it writes blocked-reason (0600, one line with the code) for the
// supervisor and creates nothing else; the caller ends with kExitBlocked.

#ifndef SUPLA_SRC_STARTUP_GUARD_H_
#define SUPLA_SRC_STARTUP_GUARD_H_

#include <string>

#include "channel_registry.h"
#include "identity_store.h"
#include "state_files.h"

namespace gateway {

// Exit codes of supla-gateway and the supervisor policy for each (RD-U6-3).
enum ExitCode : int {
  kExitOk = 0,                 // SIGTERM/SIGINT after saving the configuration
  kExitFailure = 1,            // unexpected error: restart with backoff
  kExitChannelSetChanged = 3,  // channel set changed: restart at once
  kExitBlocked = 4,            // state on disk needs a person: no restart
};

enum class StartupOutcome { kReady, kRejected, kBlocked };

struct StartupResult {
  StartupOutcome outcome = StartupOutcome::kBlocked;
  BlockedReason blocked_reason = BlockedReason::kIdentityCorrupt;  // when kBlocked
  Identity identity;                                               // when identity_present
  bool identity_present = false;
  bool identity_created = false;
  // When kRejected: kRejected or kUnreadable.
  MarkerProbe marker;
  // What stopped the start, no values.
  std::string message;
};

// supla_status.last_error for the result ("" when kReady).
std::string StartupLastError(const StartupResult& result);

class StartupGuard {
 public:
  // files is the seam for every file but identity (IdentityStore uses POSIX).
  // may_create_identity: a missing identity file is created (SUPLA Cloud configured).
  StartupGuard(FileSystem* files, const std::string& data_dir, bool may_create_identity = true);

  // registry receives the loaded registry (empty when blocked before step 3).
  StartupResult Check(ChannelRegistry* registry) const;
  [[nodiscard]] const std::string& SuplaDir() const { return supla_dir_; }

 private:
  [[nodiscard]] StartupResult Block(BlockedReason reason, const std::string& message) const;

  FileSystem* files_;
  std::string data_dir_;
  std::string supla_dir_;
  bool may_create_identity_;
};

}  // namespace gateway

#endif  // SUPLA_SRC_STARTUP_GUARD_H_
