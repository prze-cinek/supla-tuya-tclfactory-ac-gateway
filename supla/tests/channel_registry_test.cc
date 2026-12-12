// SPDX-License-Identifier: MIT
// U6 plan Step 3: ChannelRegistry (BR1.6, BR1.7, BR5.6, BR5.7; RD-U6-7): format 1, write
// after registration, offline placeholders (T15), channel_conflict (T16), a returning
// device pinned without a restart, a damaged registry stops the start with code 4.

#include "channel_registry.h"

#include <gtest/gtest.h>

#include <algorithm>
#include <cerrno>
#include <cstdint>
#include <string>
#include <vector>

#include "log.h"
#include "startup_guard.h"
#include "test_server.h"
#include "u6_test_support.h"

namespace gateway {
namespace {

using testing::CaptureLog;
using testing::FaultyFileSystem;
using testing::Op;

// Type and function values as in proto.h (HVAC, thermometer, dimmer).
constexpr std::int32_t kTypeHvac = 6100;
constexpr std::int32_t kFunctionHeatCool = 422;
constexpr std::int32_t kTypeThermometer = 3034;
constexpr std::int32_t kFunctionThermometer = 40;
constexpr std::int32_t kTypeDimmer = 4000;
constexpr std::int32_t kFunctionDimmer = 180;

RegisteredChannel Channel(int number, std::int32_t type, std::int32_t function, int subdevice) {
  RegisteredChannel channel;
  channel.number = number;
  channel.type = type;
  channel.function = function;
  channel.subdevice_id = subdevice;
  return channel;
}

// Device A on channels 0-1 (subdevice 1), device B on channels 2-3 (subdevice 2).
std::vector<RegisteredChannel> DeviceA() {
  return {Channel(0, kTypeHvac, kFunctionHeatCool, 1),
          Channel(1, kTypeThermometer, kFunctionThermometer, 1)};
}

std::vector<RegisteredChannel> DeviceB() {
  return {Channel(2, kTypeHvac, kFunctionHeatCool, 2),
          Channel(3, kTypeThermometer, kFunctionThermometer, 2)};
}

struct RegistryFixture : ::testing::Test {
  std::string directory = testing::MakeTempDir();
  FaultyFileSystem files;
  ChannelRegistry registry{&files, directory};
};

using ChannelRegistryTest = RegistryFixture;

// Registry on disk with devices A and B.
void RegisterBoth(ChannelRegistry* registry) {
  ASSERT_NE(registry->Load().status, RegistryStatus::kCorrupt);
  auto both = DeviceA();
  const auto device_b = DeviceB();
  both.insert(both.end(), device_b.begin(), device_b.end());
  ASSERT_EQ(registry->Record(both), RecordOutcome::kWritten);
  ASSERT_EQ(registry->Load().status, RegistryStatus::kLoaded);
}

// A damaged file: kCorrupt, Record() refused, content unchanged.
void ExpectCorrupt(ChannelRegistry* registry, const std::string& content) {
  SCOPED_TRACE(content);
  testing::WriteText(registry->Path(), content);
  const RegistryLoad load = registry->Load();
  EXPECT_EQ(load.status, RegistryStatus::kCorrupt);
  EXPECT_NE(load.message.find("not overwritten"), std::string::npos);
  EXPECT_EQ(registry->Record(DeviceA()), RecordOutcome::kFailed);
  EXPECT_EQ(testing::ReadText(registry->Path()), content);
}

TEST_F(ChannelRegistryTest, MissingFileIsEmptyAndRegistrationWritesIt) {
  const RegistryLoad load = registry.Load();
  EXPECT_EQ(load.status, RegistryStatus::kAbsent);
  EXPECT_TRUE(registry.Channels().empty());
  const RegistryMerge first = registry.Merge(DeviceA());
  EXPECT_EQ(first.create, DeviceA());
  EXPECT_TRUE(first.placeholders.empty());
  ASSERT_EQ(registry.Record(DeviceA()), RecordOutcome::kWritten);
  EXPECT_EQ(testing::ModeOf(registry.Path()), 0600U);
  EXPECT_EQ(registry.Record(DeviceA()), RecordOutcome::kUnchanged);
  EXPECT_EQ(files.Count(Op::kRename), 1);

  ChannelRegistry reloaded(&files, directory);
  ASSERT_EQ(reloaded.Load().status, RegistryStatus::kLoaded);
  EXPECT_EQ(reloaded.Channels(), DeviceA());
  const std::string content = testing::ReadText(registry.Path());
  EXPECT_NE(content.find(R"("format":1)"), std::string::npos);
  EXPECT_NE(content.find(R"("subdevice_id":1)"), std::string::npos);
}

TEST_F(ChannelRegistryTest, ChannelsMissingInTheSnapshotBecomeOfflinePlaceholders) {
  RegisterBoth(&registry);
  const RegistryMerge merge = registry.Merge(DeviceA());
  EXPECT_EQ(merge.create, DeviceA());
  EXPECT_EQ(merge.placeholders, DeviceB());  // same number, type, function, subdevice
  EXPECT_TRUE(merge.conflicts.empty());
  const RegistryMerge empty = registry.Merge({});
  EXPECT_EQ(empty.placeholders.size(), 4U);
}

TEST_F(ChannelRegistryTest, AnotherTypeOnARegisteredNumberIsAConflict) {
  RegisterBoth(&registry);
  const std::string before = testing::ReadText(registry.Path());
  auto plan = DeviceA();
  plan.push_back(Channel(2, kTypeDimmer, kFunctionDimmer, 2));
  plan.push_back(Channel(3, kTypeThermometer, kFunctionThermometer, 2));
  const CaptureLog log;
  const RegistryMerge merge = registry.Merge(plan);
  EXPECT_EQ(merge.conflicts, std::vector<int>{2});
  ASSERT_EQ(merge.placeholders.size(), 1U);
  EXPECT_EQ(merge.placeholders[0], DeviceB()[0]);  // the registered channel stays
  EXPECT_EQ(merge.create.size(), 3U);
  EXPECT_TRUE(std::none_of(merge.create.begin(), merge.create.end(),
                           [](const RegisteredChannel& channel) { return channel.number == 2; }));
  EXPECT_EQ(log.Lines("ERROR", "channel_conflict: channel 2"), 1);
  EXPECT_EQ(registry.Record(merge.create), RecordOutcome::kUnchanged);
  EXPECT_EQ(testing::ReadText(registry.Path()), before);
}

TEST_F(ChannelRegistryTest, ReturningDeviceIsPinnedWithoutARestart) {
  RegisterBoth(&registry);
  const RegistryAddition same = registry.MatchAddition(DeviceB());
  EXPECT_EQ(same.pinned, (std::vector<int>{2, 3}));
  EXPECT_TRUE(same.conflicts.empty());
  EXPECT_FALSE(same.needs_restart);

  auto grown = DeviceB();
  grown.push_back(Channel(4, kTypeDimmer, kFunctionDimmer, 2));
  EXPECT_TRUE(registry.MatchAddition(grown).needs_restart);

  const RegistryAddition other =
      registry.MatchAddition({Channel(2, kTypeDimmer, kFunctionDimmer, 2)});
  EXPECT_EQ(other.conflicts, std::vector<int>{2});
  EXPECT_FALSE(other.needs_restart);
}

// Orchestrator decision for BR1.7: the same number, type and function under another
// SubDeviceId is a channel_conflict too (at start and in device_added).
TEST_F(ChannelRegistryTest, AnotherSubdeviceOnARegisteredNumberIsAConflict) {
  RegisterBoth(&registry);
  const std::string before = testing::ReadText(registry.Path());
  auto plan = DeviceA();
  plan.push_back(Channel(2, kTypeHvac, kFunctionHeatCool, 7));
  plan.push_back(Channel(3, kTypeThermometer, kFunctionThermometer, 7));
  const CaptureLog log;
  const RegistryMerge merge = registry.Merge(plan);
  EXPECT_EQ(merge.conflicts, (std::vector<int>{2, 3}));
  EXPECT_EQ(merge.placeholders, DeviceB());  // the registered channels stay
  EXPECT_EQ(merge.create, DeviceA());
  EXPECT_EQ(log.Lines("ERROR", "channel_conflict: channel 3"), 1);
  const RegistryAddition moved =
      registry.MatchAddition({Channel(2, kTypeHvac, kFunctionHeatCool, 7),
                              Channel(3, kTypeThermometer, kFunctionThermometer, 2)});
  EXPECT_EQ(moved.conflicts, std::vector<int>{2});
  EXPECT_EQ(moved.pinned, std::vector<int>{3});
  EXPECT_FALSE(moved.needs_restart);
  EXPECT_EQ(registry.Record(merge.create), RecordOutcome::kUnchanged);
  EXPECT_EQ(testing::ReadText(registry.Path()), before);
}

TEST_F(ChannelRegistryTest, DamagedRegistryIsCorruptAndNeverOverwritten) {
  const std::vector<std::string> damaged = {
      std::string(""),
      std::string("garbage"),
      std::string(R"({"format":1,"channels":[{"number":0,)"),
      std::string(R"({"format":2,"channels":[]})"),
      std::string(R"({"format":1,"channels":{}})"),
      std::string(
          R"({"format":1,"channels":[{"number":128,"type":1,"function":1,"subdevice_id":1}]})"),
      std::string(
          R"({"format":1,"channels":[{"number":1,"type":1,"function":1,"subdevice_id":0}]})"),
      std::string(R"({"format":1,"channels":[{"number":1,"type":1,"function":1,"subdevice_id":1},)"
                  R"({"number":1,"type":2,"function":2,"subdevice_id":1}]})"),
      std::string(
          R"({"format":1,"channels":[{"number":1,"type":"x","function":1,"subdevice_id":1}]})")};
  for (const auto& content : damaged) {
    ExpectCorrupt(&registry, content);
  }
  EXPECT_EQ(files.Count(Op::kRename), 0);
}

TEST_F(ChannelRegistryTest, UnreadableRegistryStopsTheStartWithExitCode4) {
  const std::string data_dir = testing::MakeTempDir();
  const std::string supla_dir = SuplaDirectory(data_dir);
  ASSERT_TRUE(IsUsable(IdentityStore(data_dir).LoadOrCreate()));
  ChannelRegistry on_volume(&files, supla_dir);
  testing::WriteText(on_volume.Path(), R"({"format":1,"channels":[]})");
  files.Fail(Op::kRead, EIO, "channels-registered.json");
  const StartupResult result = StartupGuard(&files, data_dir).Check(&on_volume);
  ASSERT_EQ(result.outcome, StartupOutcome::kBlocked);
  EXPECT_EQ(result.blocked_reason, BlockedReason::kChannelRegistryCorrupt);
  EXPECT_EQ(testing::ReadText(JoinPath(supla_dir, "blocked-reason")), "channel_registry_corrupt\n");
  EXPECT_EQ(testing::ReadText(on_volume.Path()), R"({"format":1,"channels":[]})");
  EXPECT_EQ(static_cast<int>(kExitBlocked), 4);
  GlobalRedactor().Clear();
}

TEST_F(ChannelRegistryTest, FailedWriteIsRetriedAtTheNextRegistration) {
  ASSERT_EQ(registry.Load().status, RegistryStatus::kAbsent);
  files.Fail(Op::kRename, ENOSPC);
  {
    const CaptureLog log;
    EXPECT_EQ(registry.Record(DeviceA()), RecordOutcome::kFailed);
    EXPECT_EQ(log.Lines("ERROR", "registered channels not saved"), 1);
  }
  EXPECT_FALSE(testing::PathExists(registry.Path()));
  files.Clear();
  EXPECT_EQ(registry.Record(DeviceA()), RecordOutcome::kWritten);
  ChannelRegistry reloaded(&files, directory);
  ASSERT_EQ(reloaded.Load().status, RegistryStatus::kLoaded);
  EXPECT_EQ(reloaded.Channels(), DeviceA());
  EXPECT_NE(reloaded.Channels()[0], reloaded.Channels()[1]);
}

}  // namespace
}  // namespace gateway
