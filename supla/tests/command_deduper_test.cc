// SPDX-License-Identifier: MIT
// U6 plan Step 4: CommandDeduper (ENT-U6-8; BR3.2-BR3.5, BR3.8; SCD-U6-5): T9 (one
// command per program point, restore at most once per 60 s, manual mode), T19
// (shadow_off: 0 commands, program id to OFF: exactly one {power: false}).

#include "command_deduper.h"

#include <gtest/gtest.h>
#include <supla-common/proto.h>

#include <cstdint>
#include <optional>
#include <vector>

namespace gateway {
namespace {

const HvacSettings kCool22{SUPLA_HVAC_MODE_COOL, kNoSetpoint, 2200};
const HvacSettings kHeat20{SUPLA_HVAC_MODE_HEAT, 2000, kNoSetpoint};
const HvacSettings kOff{SUPLA_HVAC_MODE_OFF, kNoSetpoint, 2200};

PollInput Input(bool schedule, bool differs, const HvacSettings& target, std::uint64_t now_ms,
                std::optional<ProgramPoint> program = std::nullopt, bool shadow_off = false) {
  PollInput input;
  input.schedule = schedule;
  input.shadow_off = shadow_off;
  input.differs = differs;
  input.target = target;
  input.program = program;
  input.now_ms = now_ms;
  return input;
}

ProgramPoint Program(int id, int mode) {
  ProgramPoint point;
  point.id = id;
  point.mode = mode;
  return point;
}

// Polls like the application: a sent command is finished at once.
struct Driver {
  CommandDeduper deduper;
  std::vector<PollVerdict> sent;
  std::vector<std::uint64_t> sent_at;
};

void Step(Driver* driver, const PollInput& input) {
  const PollVerdict verdict = driver->deduper.Poll(input);
  if (verdict.action != CommandAction::kNone) {
    driver->deduper.OnSent(input.target, verdict, input.now_ms);
    driver->sent.push_back(verdict);
    driver->sent_at.push_back(input.now_ms);
    driver->deduper.OnFinished();  // the result came at once
  }
}

TEST(CommandDeduperTest, ManualChangeIsOneCommandPerTarget) {
  CommandDeduper deduper;
  const PollVerdict first = deduper.Poll(Input(false, true, kHeat20, 0));
  EXPECT_EQ(first.action, CommandAction::kSend);
  EXPECT_EQ(first.source, CommandSource::kUser);
  EXPECT_FALSE(first.restore);
  deduper.OnSent(kHeat20, first, 0);
  for (std::uint64_t now = 10; now < 1000; now += 10) {
    EXPECT_EQ(deduper.Poll(Input(false, true, kHeat20, now)).action, CommandAction::kNone);
  }
  deduper.OnFinished();
  EXPECT_EQ(deduper.Poll(Input(false, true, kHeat20, 1000)).action, CommandAction::kSend);
  EXPECT_EQ(deduper.Poll(Input(false, false, kCool22, 1010)).action, CommandAction::kNone);
  EXPECT_STREQ(SourceName(CommandSource::kUser), "user");
  EXPECT_STREQ(SourceName(CommandSource::kSchedule), "schedule");
}

// T9: a program point is one command; while the remote control keeps the device away
// from the program the restore goes out at most once per 60 s (first one at once).
TEST(CommandDeduperTest, ScheduleRestoreAtMostOncePerMinute) {
  Driver driver;
  Step(&driver, Input(true, true, kCool22, 0));  // new program value
  ASSERT_EQ(driver.sent.size(), 1U);
  EXPECT_EQ(driver.sent[0].source, CommandSource::kSchedule);
  EXPECT_FALSE(driver.sent[0].restore);
  Step(&driver, Input(true, false, kCool22, 10));  // the device follows the program
  // The remote control changes the device every 5 s for 10 minutes.
  for (std::uint64_t now = 5000; now < 605000; now += 10) {
    Step(&driver, Input(true, true, kCool22, now));
  }
  const auto restores = driver.sent.size() - 1;
  EXPECT_GE(restores, 1U);
  EXPECT_LE(restores, 10U);
  for (std::size_t index = 2; index < driver.sent_at.size(); ++index) {
    EXPECT_TRUE(driver.sent[index].restore);
    EXPECT_GE(driver.sent_at[index] - driver.sent_at[index - 1],
              CommandDeduper::kRestoreIntervalMs);
  }
  // A new program point goes out at once, also inside the 60 s.
  Step(&driver, Input(true, true, kHeat20, 605010));
  EXPECT_FALSE(driver.sent.back().restore);
  EXPECT_EQ(driver.sent_at.back(), 605010U);
}

TEST(CommandDeduperTest, ScheduleTargetIsNotSentTwiceWhileWaiting) {
  CommandDeduper deduper;
  const PollVerdict verdict = deduper.Poll(Input(true, true, kHeat20, 0));
  ASSERT_EQ(verdict.action, CommandAction::kSend);
  deduper.OnSent(kHeat20, verdict, 0);
  for (std::uint64_t now = 10; now < 200000; now += 10) {
    ASSERT_EQ(deduper.Poll(Input(true, true, kHeat20, now)).action, CommandAction::kNone);
  }
}

// T19: shadow_off for 5 minutes in schedule mode without a program change: 0 commands.
TEST(CommandDeduperTest, ShadowOffInScheduleModeSendsNothing) {
  Driver driver;
  for (std::uint64_t now = 0; now < 300000; now += 10) {
    Step(&driver, Input(true, true, kCool22, now, Program(2, SUPLA_HVAC_MODE_COOL), true));
  }
  EXPECT_TRUE(driver.sent.empty());
}

// T19: the program id changes to a program with OFF: exactly one {power: false};
// a change to a program with HEAT: none while shadow_off.
TEST(CommandDeduperTest, ProgramChangeToOffIsOnePowerOffDespiteShadowOff) {
  Driver driver;
  Step(&driver, Input(true, true, kCool22, 0, Program(1, SUPLA_HVAC_MODE_COOL), true));
  Step(&driver, Input(true, true, kHeat20, 10, Program(2, SUPLA_HVAC_MODE_HEAT), true));
  EXPECT_TRUE(driver.sent.empty());
  for (std::uint64_t now = 20; now < 30000; now += 10) {
    Step(&driver, Input(true, true, kOff, now, Program(3, SUPLA_HVAC_MODE_OFF), true));
  }
  ASSERT_EQ(driver.sent.size(), 1U);
  EXPECT_EQ(driver.sent[0].action, CommandAction::kPowerOff);
  EXPECT_EQ(driver.sent[0].source, CommandSource::kSchedule);
}

// The first reading of the program id only records it (an undetermined program reads 1).
TEST(CommandDeduperTest, FirstProgramReadingGivesNoPowerOff) {
  CommandDeduper deduper;
  EXPECT_EQ(deduper.Poll(Input(true, false, kOff, 0, Program(4, SUPLA_HVAC_MODE_OFF), true)).action,
            CommandAction::kNone);
  EXPECT_EQ(deduper.LastProgramId(), 4);
  // Leaving schedule mode forgets the program.
  EXPECT_EQ(deduper.Poll(Input(false, false, kOff, 10)).action, CommandAction::kNone);
  EXPECT_FALSE(deduper.LastProgramId().has_value());
  EXPECT_EQ(
      deduper.Poll(Input(true, false, kOff, 20, Program(5, SUPLA_HVAC_MODE_OFF), true)).action,
      CommandAction::kNone);
}

// Manual mode with shadow_off: the reference is the applied OFF, so only an explicit
// change (a real difference) is one command; Reset forgets the last target.
TEST(CommandDeduperTest, ManualShadowOffSendsOnlyAnExplicitChange) {
  Driver driver;
  for (std::uint64_t now = 0; now < 300000; now += 10) {
    Step(&driver, Input(false, false, kOff, now, std::nullopt, true));
  }
  EXPECT_TRUE(driver.sent.empty());
  Step(&driver, Input(false, true, kCool22, 300000, std::nullopt, true));
  ASSERT_EQ(driver.sent.size(), 1U);
  EXPECT_EQ(driver.sent[0].action, CommandAction::kSend);
  driver.deduper.Reset();
  EXPECT_EQ(driver.deduper.Poll(Input(true, true, kCool22, 300010)).action, CommandAction::kSend);
}

}  // namespace
}  // namespace gateway
