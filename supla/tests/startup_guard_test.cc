// SPDX-License-Identifier: MIT
// U6 plan Step 2: StartupGuard (BR1.6, BR5.1, BR5.2, BR5.8; RD-U6-6): reset journal and
// damaged state give exit code 4 with blocked-reason, the rejection marker stops
// SUPLA Cloud, damaged files are never changed.

#include "startup_guard.h"

#include <gtest/gtest.h>

#include <cerrno>
#include <string>

#include "log.h"
#include "test_server.h"
#include "u6_test_support.h"

namespace gateway {
namespace {

using testing::CaptureLog;
using testing::FaultyFileSystem;
using testing::Op;

struct GuardFixture : ::testing::Test {
  std::string data_dir = testing::MakeTempDir();
  std::string supla_dir = SuplaDirectory(data_dir);
  FaultyFileSystem files;
  ChannelRegistry registry{&files, supla_dir};
};

using StartupGuardTest = GuardFixture;

void CreateIdentity(const std::string& data_dir) {
  ASSERT_TRUE(IsUsable(IdentityStore(data_dir).LoadOrCreate()));
}

TEST_F(StartupGuardTest, FirstStartCreatesTheIdentityAndIsReady) {
  GlobalRedactor().Clear();
  const CaptureLog log;
  const StartupResult result = StartupGuard(&files, data_dir, true).Check(&registry);
  ASSERT_EQ(result.outcome, StartupOutcome::kReady) << result.message;
  EXPECT_TRUE(result.identity_created);
  EXPECT_TRUE(result.identity_present);
  EXPECT_EQ(log.Lines("INFO", "identity created"), 1);  // the line e2e and U1 wait for
  EXPECT_TRUE(registry.Channels().empty());
  EXPECT_EQ(StartupLastError(result), "");
  EXPECT_FALSE(testing::PathExists(JoinPath(supla_dir, "blocked-reason")));
  EXPECT_EQ(GlobalRedactor().Redact(ToHex(result.identity.guid)), "[REDACTED]");
  EXPECT_EQ(GlobalRedactor().Redact(ToHex(result.identity.authkey, true)), "[REDACTED]");
  GlobalRedactor().Clear();

  const StartupResult again = StartupGuard(&files, data_dir).Check(&registry);
  ASSERT_EQ(again.outcome, StartupOutcome::kReady);
  EXPECT_FALSE(again.identity_created);
  EXPECT_EQ(again.identity.guid, result.identity.guid);
  EXPECT_EQ(log.Lines("INFO", "identity loaded"), 1);
  GlobalRedactor().Clear();
}

// Decision A (U1 rule, infrastructure-specification.md): without SUPLA_EMAIL and
// SUPLA_SERVER no identity is created; an existing one is still loaded and redacted.
TEST_F(StartupGuardTest, WithoutSuplaCloudSettingsNoIdentityIsCreated) {
  GlobalRedactor().Clear();
  {
    const CaptureLog log;
    const StartupResult result = StartupGuard(&files, data_dir, false).Check(&registry);
    ASSERT_EQ(result.outcome, StartupOutcome::kReady) << result.message;
    EXPECT_FALSE(result.identity_present);
    EXPECT_FALSE(result.identity_created);
    EXPECT_EQ(StartupLastError(result), "");
    EXPECT_FALSE(testing::PathExists(JoinPath(supla_dir, "identity")));
    EXPECT_FALSE(testing::PathExists(JoinPath(supla_dir, "blocked-reason")));
    EXPECT_EQ(log.Lines("INFO", "no identity yet"), 1);
    EXPECT_EQ(log.Lines("INFO", "identity created"), 0);
  }
  CreateIdentity(data_dir);
  const auto stored = IdentityStore(data_dir).LoadOrCreate(false);
  ASSERT_EQ(stored.status, IdentityStatus::kLoaded);
  const StartupResult loaded = StartupGuard(&files, data_dir, false).Check(&registry);
  ASSERT_EQ(loaded.outcome, StartupOutcome::kReady);
  EXPECT_TRUE(loaded.identity_present);
  EXPECT_FALSE(loaded.identity_created);
  EXPECT_EQ(loaded.identity.guid, stored.identity.guid);
  EXPECT_EQ(GlobalRedactor().Redact(ToHex(stored.identity.authkey)), "[REDACTED]");
  GlobalRedactor().Clear();
}

TEST_F(StartupGuardTest, DamagedIdentityBlocksAlsoWithoutSuplaCloudSettings) {
  CreateIdentity(data_dir);
  testing::WriteText(JoinPath(supla_dir, "identity"), "guid=zz\n");
  const StartupResult result = StartupGuard(&files, data_dir, false).Check(&registry);
  ASSERT_EQ(result.outcome, StartupOutcome::kBlocked);
  EXPECT_EQ(result.blocked_reason, BlockedReason::kIdentityCorrupt);
  EXPECT_EQ(testing::ReadText(JoinPath(supla_dir, "identity")), "guid=zz\n");
}

TEST_F(StartupGuardTest, ResetJournalBlocksBeforeTheIdentityIsTouched) {
  ASSERT_EQ(EnsurePrivateDirectory(files, supla_dir), 0);
  testing::WriteText(JoinPath(supla_dir, "reset-in-progress"),
                     R"({"backup_dir":"identity-backup-x"})");
  const CaptureLog log;
  const StartupResult result = StartupGuard(&files, data_dir).Check(&registry);
  ASSERT_EQ(result.outcome, StartupOutcome::kBlocked);
  EXPECT_EQ(result.blocked_reason, BlockedReason::kResetInProgress);
  EXPECT_EQ(StartupLastError(result), "reset_in_progress");
  const std::string reason_file = JoinPath(supla_dir, "blocked-reason");
  EXPECT_EQ(testing::ReadText(reason_file), "reset_in_progress\n");
  EXPECT_EQ(testing::ModeOf(reason_file), 0600U);
  EXPECT_FALSE(testing::PathExists(JoinPath(supla_dir, "identity")));
  EXPECT_EQ(log.Lines("ERROR", "docs/next-steps/"), 1);
  EXPECT_EQ(static_cast<int>(kExitBlocked), 4);
}

TEST_F(StartupGuardTest, DamagedIdentityBlocksAndIsNotOverwritten) {
  CreateIdentity(data_dir);
  const std::string damaged = "guid=1234\nauthkey=5678\n";
  testing::WriteText(JoinPath(supla_dir, "identity"), damaged);
  const StartupResult result = StartupGuard(&files, data_dir).Check(&registry);
  ASSERT_EQ(result.outcome, StartupOutcome::kBlocked);
  EXPECT_EQ(result.blocked_reason, BlockedReason::kIdentityCorrupt);
  EXPECT_EQ(testing::ReadText(JoinPath(supla_dir, "identity")), damaged);
  EXPECT_EQ(testing::ReadText(JoinPath(supla_dir, "blocked-reason")), "identity_corrupt\n");
  EXPECT_EQ(files.CountFor(Op::kRead, "channels-registered.json"), 0);
}

TEST_F(StartupGuardTest, LostIdentityOfARegisteredGatewayBlocksAndNoneIsCreated) {
  ASSERT_EQ(EnsurePrivateDirectory(files, supla_dir), 0);
  testing::WriteText(
      registry.Path(),
      R"({"format":1,"channels":[{"number":0,"type":6000,"function":420,"subdevice_id":1}]})");
  const StartupResult result = StartupGuard(&files, data_dir).Check(&registry);
  ASSERT_EQ(result.outcome, StartupOutcome::kBlocked);
  EXPECT_EQ(StartupLastError(result), "identity_missing");
  EXPECT_FALSE(testing::PathExists(JoinPath(supla_dir, "identity")));
  EXPECT_EQ(testing::ReadText(JoinPath(supla_dir, "blocked-reason")), "identity_missing\n");

  // Without the registry the person asks for a new device.
  ASSERT_EQ(unlink(registry.Path().c_str()), 0);
  const StartupResult created = StartupGuard(&files, data_dir).Check(&registry);
  ASSERT_EQ(created.outcome, StartupOutcome::kReady) << created.message;
  EXPECT_TRUE(created.identity_created);
  GlobalRedactor().Clear();
}

TEST_F(StartupGuardTest, DamagedChannelRegistryBlocksAndIsNotOverwritten) {
  CreateIdentity(data_dir);
  const std::string damaged = R"({"format":1,"channels":[{"number":)";
  testing::WriteText(registry.Path(), damaged);
  const StartupResult result = StartupGuard(&files, data_dir).Check(&registry);
  ASSERT_EQ(result.outcome, StartupOutcome::kBlocked);
  EXPECT_EQ(StartupLastError(result), "channel_registry_corrupt");
  EXPECT_EQ(testing::ReadText(registry.Path()), damaged);
  EXPECT_EQ(testing::ReadText(JoinPath(supla_dir, "blocked-reason")), "channel_registry_corrupt\n");
  EXPECT_EQ(files.CountFor(Op::kExists, "rejected"), 0);  // stops before the marker
}

TEST_F(StartupGuardTest, RejectionMarkerKeepsTheProcessAwayFromSuplaCloud) {
  CreateIdentity(data_dir);
  const RejectionMarker marker(&files, supla_dir);
  ASSERT_TRUE(Written(marker.Write(RejectionReason::kRegistrationDisabled, "t")));
  StartupResult result = StartupGuard(&files, data_dir).Check(&registry);
  EXPECT_EQ(result.outcome, StartupOutcome::kRejected);
  EXPECT_EQ(StartupLastError(result), "registration_disabled");

  ASSERT_TRUE(Written(marker.Write(RejectionReason::kDeviceRemoved, "t")));
  EXPECT_EQ(StartupLastError(StartupGuard(&files, data_dir).Check(&registry)), "bad_credentials");

  testing::WriteText(marker.Path(), "");
  result = StartupGuard(&files, data_dir).Check(&registry);
  EXPECT_EQ(result.outcome, StartupOutcome::kRejected);
  EXPECT_EQ(StartupLastError(result), "rejected_marker_unreadable");
  EXPECT_EQ(testing::ReadText(marker.Path()), "");
  EXPECT_FALSE(testing::PathExists(JoinPath(supla_dir, "blocked-reason")));
  GlobalRedactor().Clear();
}

TEST_F(StartupGuardTest, OldBlockedReasonAndTemporariesAreRemovedAndWriteErrorsLogged) {
  CreateIdentity(data_dir);
  const std::string reason_file = JoinPath(supla_dir, "blocked-reason");
  const std::string temporary = JoinPath(supla_dir, ".config.json.tmp-1-1");
  testing::WriteText(reason_file, "identity_corrupt\n");
  testing::WriteText(temporary, "x");
  ASSERT_EQ(StartupGuard(&files, data_dir).Check(&registry).outcome, StartupOutcome::kReady);
  EXPECT_FALSE(testing::PathExists(reason_file));
  EXPECT_FALSE(testing::PathExists(temporary));

  testing::WriteText(reason_file, "old\n");
  files.Fail(Op::kUnlink, EACCES, "blocked-reason");
  {
    const CaptureLog log;
    EXPECT_EQ(StartupGuard(&files, data_dir).Check(&registry).outcome, StartupOutcome::kReady);
    EXPECT_EQ(log.Lines("WARNING", "old file cannot be removed"), 1);
  }
  files.Clear();
  testing::WriteText(JoinPath(supla_dir, "reset-in-progress"), "{}");
  files.Fail(Op::kRename, ENOSPC, "blocked-reason");
  const CaptureLog log;
  EXPECT_EQ(StartupGuard(&files, data_dir).Check(&registry).outcome, StartupOutcome::kBlocked);
  EXPECT_EQ(log.Lines("ERROR", "blocked-reason: cannot be written"), 1);
  GlobalRedactor().Clear();
}

}  // namespace
}  // namespace gateway
