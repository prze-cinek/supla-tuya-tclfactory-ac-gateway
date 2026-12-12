// SPDX-License-Identifier: MIT
// CommandDeduper: when a difference on the HVAC channel becomes a command
// (ENT-U6-8; U6 BR3.2-BR3.5, BR3.8, BR4.1; PD-U6-4, SCD-U6-5).
//
// The application compares the channel (what the SUPLA app or the weekly
// schedule set) with the reference state and asks Poll() what to do:
//   manual mode   a new channel value differing from the reference is one command
//                 (source user); the reference is the applied confirmed state, so
//                 the OFF shown for a confirmed dry or fan is no difference;
//   schedule mode the reference is the confirmed state. A new program value is one
//                 command (source schedule). The same value while the device keeps
//                 another state (a remote control change) is restored at most once
//                 per 60 s. While shadow_off is set nothing is sent, except one
//                 {power: false} when the program id changes to a program with OFF.
// One target value gives one command until OnFinished() (result or deadline).

#ifndef SUPLA_SRC_COMMAND_DEDUPER_H_
#define SUPLA_SRC_COMMAND_DEDUPER_H_

#include <cstdint>
#include <optional>

#include "hvac_channel.h"

namespace gateway {

enum class CommandSource { kUser, kSchedule };
const char* SourceName(CommandSource source);

enum class CommandAction { kNone, kSend, kPowerOff };

struct PollInput {
  bool schedule = false;    // weekly schedule mode of the channel
  bool shadow_off = false;  // confirmed dry or fan (BR3.8)
  bool differs = false;     // channel state != reference state (writable fields)
  HvacSettings target;      // channel state now
  std::optional<ProgramPoint> program;
  std::uint64_t now_ms = 0;
};

struct PollVerdict {
  CommandAction action = CommandAction::kNone;
  CommandSource source = CommandSource::kUser;
  bool restore = false;  // schedule restore after a change by remote control
};

class CommandDeduper {
 public:
  static constexpr std::uint64_t kRestoreIntervalMs = 60000;

  PollVerdict Poll(const PollInput& input);
  // The command of `verdict` for `target` went out at now_ms.
  void OnSent(const HvacSettings& target, const PollVerdict& verdict, std::uint64_t now_ms);
  // A result or the deadline ended the command: the same target may be sent again.
  void OnFinished();
  // Manual mode: the reference moved to the channel state (undo or apply).
  void Reset();

  [[nodiscard]] std::optional<int> LastProgramId() const { return last_program_id_; }

 private:
  bool ProgramChangedToOff(const PollInput& input);

  std::optional<HvacSettings> last_sent_;
  std::optional<HvacSettings> last_target_;
  std::optional<std::uint64_t> last_restore_ms_;
  std::optional<int> last_program_id_;
};

}  // namespace gateway

#endif  // SUPLA_SRC_COMMAND_DEDUPER_H_
