// SPDX-License-Identifier: MIT
// U6 plan Step 2: atomic write, modes, rejection marker (fail-safe), blocked-reason,
// reset journal (BR5.2, BR5.5; SD-U6-2, SD-U6-4, RD-U6-5, RD-U6-6).

#include "state_files.h"

#include <gtest/gtest.h>

#include <algorithm>
#include <cerrno>
#include <string>
#include <utility>
#include <vector>

#include "test_server.h"
#include "u6_test_support.h"

namespace gateway {
namespace {

using testing::FaultyFileSystem;
using testing::Op;

bool HasTemporary(const std::string& directory) {
  const auto names = testing::NamesIn(directory);
  return std::any_of(names.begin(), names.end(), [](const std::string& name) {
    return name.find(".tmp-") != std::string::npos;
  });
}

// One failed step with one error: old file unchanged, no temporary left.
void ExpectFailedWrite(Op op, WriteStep step, int error, const std::string& path) {
  SCOPED_TRACE(Describe(WriteResult{step, error}));
  FaultyFileSystem files;
  files.Fail(op, error);
  const WriteResult result = WriteFileAtomic(files, path, "new");
  EXPECT_FALSE(Written(result));
  EXPECT_EQ(result.failed_step, step);
  EXPECT_EQ(result.error, error);
  EXPECT_NE(Describe(result).find(ErrorText(error)), std::string::npos);
  EXPECT_EQ(testing::ReadText(path), "old");
  EXPECT_FALSE(HasTemporary(path.substr(0, path.rfind('/'))));
}

void ExpectUnreadableMarker(const RejectionMarker& marker, const std::string& content) {
  SCOPED_TRACE(content);
  testing::WriteText(marker.Path(), content);
  const MarkerProbe probe = marker.Probe();
  EXPECT_EQ(probe.state, MarkerState::kUnreadable);
  EXPECT_FALSE(probe.detail.empty());
  EXPECT_EQ(testing::ReadText(marker.Path()), content);
}

void ExpectBlockedReasonFile(FaultyFileSystem* files, const std::string& directory,
                             BlockedReason reason) {
  const auto path = JoinPath(directory, "blocked-reason");
  ASSERT_TRUE(Written(WriteBlockedReason(*files, directory, reason)));
  EXPECT_EQ(testing::ReadText(path), std::string(BlockedReasonCode(reason)) + "\n");
  EXPECT_EQ(testing::ModeOf(path), 0600U);
}

TEST(StateFilesTest, AtomicWriteGivesMode0600AndLeavesNoTemporary) {
  const auto directory = testing::MakeTempDir();
  const auto path = JoinPath(directory, "config.json");
  FaultyFileSystem files;
  const WriteResult first = WriteFileAtomic(files, path, "one");
  ASSERT_TRUE(Written(first)) << Describe(first);
  EXPECT_EQ(Describe(first), "");
  ASSERT_TRUE(Written(WriteFileAtomic(files, path, "two")));
  EXPECT_EQ(testing::ReadText(path), "two");
  EXPECT_EQ(testing::ModeOf(path), 0600U);
  EXPECT_FALSE(HasTemporary(directory));
  EXPECT_EQ(files.Count(Op::kFsync), 2);
  EXPECT_EQ(files.Count(Op::kSyncDirectory), 2);
  EXPECT_EQ(SuplaDirectory("/data"), "/data/supla");
  EXPECT_EQ(JoinPath("/data/", "x"), "/data/x");
  EXPECT_EQ(CompactUtcStamp().size(), 16U);
}

TEST(StateFilesTest, FailureOnEachStepKeepsTheOldFileAndNoTemporary) {
  const auto directory = testing::MakeTempDir();
  const auto path = JoinPath(directory, "channels-registered.json");
  testing::WriteText(path, "old");
  const std::vector<std::pair<Op, WriteStep>> steps = {{Op::kOpen, WriteStep::kOpen},
                                                       {Op::kWrite, WriteStep::kWrite},
                                                       {Op::kFchmod, WriteStep::kChmod},
                                                       {Op::kFsync, WriteStep::kFsync},
                                                       {Op::kRename, WriteStep::kRename}};
  for (const auto& [op, step] : steps) {
    for (const int error : {ENOSPC, EROFS, EIO}) {
      ExpectFailedWrite(op, step, error, path);
    }
  }
  FaultyFileSystem files;
  files.Fail(Op::kSyncDirectory, EIO);
  const WriteResult unsynced = WriteFileAtomic(files, path, "new");
  EXPECT_TRUE(Written(unsynced));
  EXPECT_EQ(unsynced.failed_step, WriteStep::kSyncDirectory);
  EXPECT_NE(Describe(unsynced).find("fsync of the directory"), std::string::npos);
  EXPECT_EQ(testing::ReadText(path), "new");
}

TEST(StateFilesTest, StaleTemporariesAreRemovedAndTheDirectoryIsPrivate) {
  const auto data_dir = testing::MakeTempDir();
  const auto directory = SuplaDirectory(data_dir);
  FaultyFileSystem files;
  ASSERT_EQ(EnsurePrivateDirectory(files, directory), 0);
  EXPECT_EQ(testing::ModeOf(directory), 0700U);
  chmod(directory.c_str(), 0755);
  ASSERT_EQ(EnsurePrivateDirectory(files, directory), 0);
  EXPECT_EQ(testing::ModeOf(directory), 0700U);
  testing::WriteText(JoinPath(directory, ".config.json.tmp-12-0"), "x");
  testing::WriteText(JoinPath(directory, ".identity.tmp-3-9"), "x");
  testing::WriteText(JoinPath(directory, "config.json"), "{}");
  EXPECT_EQ(RemoveStaleTemporaries(files, directory), 2);
  EXPECT_EQ(testing::NamesIn(directory), std::vector<std::string>{"config.json"});

  files.Fail(Op::kList, EACCES);
  EXPECT_EQ(RemoveStaleTemporaries(files, directory), 0);
  files.Fail(Op::kMkdir, EACCES);
  EXPECT_EQ(EnsurePrivateDirectory(files, JoinPath(data_dir, "other")), EACCES);
}

TEST(StateFilesTest, RejectionMarkerRoundTrip) {
  const auto directory = testing::MakeTempDir();
  FaultyFileSystem files;
  const RejectionMarker marker(&files, directory);
  EXPECT_EQ(marker.Probe().state, MarkerState::kAbsent);
  ASSERT_TRUE(
      Written(marker.Write(RejectionReason::kRegistrationDisabled, "2026-12-11T10:00:00.000Z")));
  EXPECT_EQ(testing::ModeOf(marker.Path()), 0600U);
  const MarkerProbe probe = marker.Probe();
  EXPECT_EQ(probe.state, MarkerState::kRejected);
  EXPECT_EQ(probe.reason, RejectionReason::kRegistrationDisabled);
  EXPECT_EQ(probe.since, "2026-12-11T10:00:00.000Z");
  ASSERT_TRUE(Written(marker.Write(RejectionReason::kDeviceRemoved, "t")));
  EXPECT_EQ(marker.Probe().reason, RejectionReason::kDeviceRemoved);
  EXPECT_STREQ(RejectionReasonCode(RejectionReason::kDeviceRemoved), "device_removed");
}

TEST(StateFilesTest, DoubtfulRejectionMarkerCountsAsRejected) {
  const auto directory = testing::MakeTempDir();
  FaultyFileSystem files;
  const RejectionMarker marker(&files, directory);
  for (const std::string& content :
       {std::string(""), std::string("garbage"), std::string("[1]"),
        std::string(R"({"format":2,"reason":"device_removed"})"),
        std::string(R"({"format":1,"reason":"maybe"})"), std::string(R"({"format":1})")}) {
    ExpectUnreadableMarker(marker, content);
  }
  files.Fail(Op::kRead, EIO);
  EXPECT_EQ(marker.Probe().state, MarkerState::kUnreadable);
  files.Fail(Op::kExists, EACCES);
  const MarkerProbe denied = marker.Probe();
  EXPECT_EQ(denied.state, MarkerState::kUnreadable);
  EXPECT_NE(denied.detail.find("lstat"), std::string::npos);
}

TEST(StateFilesTest, BlockedReasonIsOneLineWithTheCode) {
  const auto directory = testing::MakeTempDir();
  FaultyFileSystem files;
  const auto path = JoinPath(directory, "blocked-reason");
  for (const auto reason :
       {BlockedReason::kIdentityCorrupt, BlockedReason::kIdentityMissing,
        BlockedReason::kChannelRegistryCorrupt, BlockedReason::kResetInProgress}) {
    ExpectBlockedReasonFile(&files, directory, reason);
  }
  EXPECT_STREQ(BlockedReasonCode(BlockedReason::kChannelRegistryCorrupt),
               "channel_registry_corrupt");
  EXPECT_EQ(RemoveBlockedReason(files, directory), 0);
  EXPECT_FALSE(testing::PathExists(path));
  EXPECT_EQ(RemoveBlockedReason(files, directory), 0);  // missing is fine
  testing::WriteText(path, "x\n");
  files.Fail(Op::kUnlink, EACCES);
  EXPECT_EQ(RemoveBlockedReason(files, directory), EACCES);
}

TEST(StateFilesTest, ResetJournalCountsAsPresentUnlessCertainlyMissing) {
  const auto directory = testing::MakeTempDir();
  FaultyFileSystem files;
  EXPECT_FALSE(ResetJournalPresent(files, directory));
  testing::WriteText(JoinPath(directory, "reset-in-progress"), "");
  EXPECT_TRUE(ResetJournalPresent(files, directory));
  files.Fail(Op::kExists, EIO);
  EXPECT_TRUE(ResetJournalPresent(files, testing::MakeTempDir()));
}

}  // namespace
}  // namespace gateway
