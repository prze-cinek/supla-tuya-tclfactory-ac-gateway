// SPDX-License-Identifier: MIT
#include "command_deduper.h"

#include <supla-common/proto.h>

namespace gateway {

const char* SourceName(CommandSource source) {
  return source == CommandSource::kSchedule ? "schedule" : "user";
}

bool CommandDeduper::ProgramChangedToOff(const PollInput& input) {
  if (!input.schedule || !input.program) {
    if (!input.schedule) {
      last_program_id_.reset();
    }
    return false;
  }
  // The first reading only records the id: an undetermined program reads as 1.
  const bool changed = last_program_id_ && *last_program_id_ != input.program->id;
  last_program_id_ = input.program->id;
  return changed && input.program->mode == SUPLA_HVAC_MODE_OFF;
}

PollVerdict CommandDeduper::Poll(const PollInput& input) {
  PollVerdict verdict;
  const bool program_off = ProgramChangedToOff(input);
  const bool new_target = !last_target_ || *last_target_ != input.target;
  last_target_ = input.target;
  if (input.schedule && input.shadow_off) {
    if (program_off) {
      verdict.action = CommandAction::kPowerOff;
      verdict.source = CommandSource::kSchedule;
    }
    return verdict;  // dry or fan from the remote control wins (BR3.8)
  }
  if (!input.differs || (last_sent_ && *last_sent_ == input.target)) {
    return verdict;
  }
  if (!input.schedule) {
    verdict.action = CommandAction::kSend;
    return verdict;
  }
  verdict.source = CommandSource::kSchedule;
  if (new_target) {
    verdict.action = CommandAction::kSend;
    return verdict;
  }
  if (last_restore_ms_ && input.now_ms - *last_restore_ms_ < kRestoreIntervalMs) {
    return verdict;
  }
  verdict.action = CommandAction::kSend;
  verdict.restore = true;
  return verdict;
}

void CommandDeduper::OnSent(const HvacSettings& target, const PollVerdict& verdict,
                            std::uint64_t now_ms) {
  last_sent_ = target;
  if (verdict.restore) {
    last_restore_ms_ = now_ms;
  }
}

void CommandDeduper::OnFinished() { last_sent_.reset(); }

void CommandDeduper::Reset() {
  last_sent_.reset();
  last_target_.reset();
}

}  // namespace gateway
