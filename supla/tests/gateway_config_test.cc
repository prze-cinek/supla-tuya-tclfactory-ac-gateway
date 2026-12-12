// SPDX-License-Identifier: MIT
// U6 plan Step 2: GatewayConfig (BR5.1, BR5.5; SD-U6-3, SD-U6-8, PD-U6-7, PD-U6-8, RD-U6-5):
// fixed keys, identity from the constructor, values and blobs, commit only on changes,
// failed commit, a single init and a damaged config.json.

#include "gateway_config.h"

#include <gtest/gtest.h>
#include <supla/storage/storage.h>

#include <array>
#include <cerrno>
#include <cstdint>
#include <cstring>
#include <string>
#include <utility>
#include <vector>

#include "test_server.h"
#include "u6_test_support.h"

namespace gateway {
namespace {

using testing::CaptureLog;
using testing::FaultyFileSystem;
using testing::Op;

constexpr const char* kStamp = "20261211T100000Z";
constexpr const char* kEmail = "owner@example.invalid";
constexpr const char* kServer = "svr.example.invalid";

Identity TestIdentity() {
  Identity identity;
  for (std::size_t index = 0; index < kIdentityBytes; ++index) {
    identity.guid.at(index) = static_cast<std::uint8_t>(0xA0U + index);
    identity.authkey.at(index) = static_cast<std::uint8_t>(0x10U + index);
  }
  return identity;
}

// Exposes the library's retry delay (a protected member of Supla::Config).
class InspectableConfig : public GatewayConfig {
 public:
  InspectableConfig(FileSystem* files, const std::string& supla_dir)
      : GatewayConfig(files, supla_dir, TestIdentity(), ConfigFixedValues{kEmail, kServer},
                      [] { return std::string(kStamp); }) {}
  [[nodiscard]] std::uint16_t RetryDelayMs() const { return saveDelayMs; }
};

bool CountKey(const char* /*key*/, Supla::ConfigValueType /*type*/, void* context) {
  ++*static_cast<int*>(context);
  return true;
}

bool StopAtFirstKey(const char* /*key*/, Supla::ConfigValueType /*type*/, void* /*context*/) {
  return false;
}

// The damaged content sits in target with mode 0600.
void ExpectAsideFile(const std::string& target, const std::string& content) {
  EXPECT_TRUE(testing::PathExists(target)) << target;
  EXPECT_EQ(testing::ReadText(target), content);
  EXPECT_EQ(testing::ModeOf(target), 0600U);
}

// A damaged config.json is moved to target and the configuration starts empty.
void ExpectMovedAside(FaultyFileSystem* files, const std::string& directory,
                      const std::string& content, const std::string& target) {
  SCOPED_TRACE(content);
  const std::string path = JoinPath(directory, "config.json");
  testing::WriteText(path, content);
  const CaptureLog log;
  InspectableConfig config(files, directory);
  EXPECT_TRUE(config.init());
  EXPECT_FALSE(testing::PathExists(path));
  ExpectAsideFile(target, content);
  EXPECT_EQ(log.Lines("ERROR", "moved to"), 1);
  EXPECT_EQ(config.getBlobSize("a"), -1);
}

struct ConfigFixture : ::testing::Test {
  std::string directory = testing::MakeTempDir();
  std::string path = JoinPath(directory, "config.json");
  FaultyFileSystem files;
};

using GatewayConfigTest = ConfigFixture;

TEST_F(GatewayConfigTest, FixedKeysIgnoreTheFileAndRefuseSetters) {
  testing::WriteText(path, R"({"format":1,"values":{
      "security_level":{"type":"uint8","value":2},
      "suplaport":{"type":"int32","value":2015},
      "custom_ca":{"type":"string","value":"Q0E="},
      "suplacommproto":{"type":"int8","value":0},
      "mqttcommproto":{"type":"int8","value":1},
      "devicemode":{"type":"int32","value":3},
      "email":{"type":"string","value":"eA=="},
      "kept":{"type":"int8","value":7}}})");
  const CaptureLog log;
  InspectableConfig config(&files, directory);
  ASSERT_TRUE(config.init());
  EXPECT_EQ(log.Lines("WARNING", "is fixed by the gateway"), 7);
  std::uint8_t level = 9;
  ASSERT_TRUE(config.getUInt8("security_level", &level));
  EXPECT_EQ(level, 0);
  EXPECT_EQ(config.getSuplaServerPort(), 2016);
  EXPECT_EQ(config.getCustomCASize(), -1);
  EXPECT_TRUE(config.isSuplaCommProtocolEnabled());
  EXPECT_FALSE(config.isMqttCommProtocolEnabled());
  EXPECT_EQ(config.getDeviceMode(), Supla::DEVICE_MODE_NOT_SET);
  std::array<char, 256> text{};
  ASSERT_TRUE(config.getEmail(text.data()));
  EXPECT_STREQ(text.data(), kEmail);
  ASSERT_TRUE(config.getSuplaServer(text.data()));
  EXPECT_STREQ(text.data(), kServer);

  EXPECT_FALSE(config.setSuplaServerPort(2015));
  EXPECT_FALSE(config.setSuplaCommProtocolEnabled(false));
  EXPECT_FALSE(config.setMqttCommProtocolEnabled(true));
  EXPECT_FALSE(config.setEmail("other@example.invalid"));
  EXPECT_FALSE(config.setSuplaServer("other.example.invalid"));
  EXPECT_FALSE(config.setCustomCA("CA"));
  EXPECT_FALSE(config.setUInt8("security_level", 2));
  EXPECT_FALSE(config.eraseKey("suplaport"));
  EXPECT_FALSE(config.isConfigModeSupported());
  EXPECT_TRUE(config.setDeviceMode(Supla::DEVICE_MODE_CONFIG));
  EXPECT_EQ(config.getDeviceMode(), Supla::DEVICE_MODE_CONFIG);

  ASSERT_TRUE(config.commit());
  const std::string saved = testing::ReadText(path);
  for (const char* key : {"security_level", "suplaport", "custom_ca", "suplacommproto",
                          "mqttcommproto", "devicemode", "email", "guid", "authkey"}) {
    EXPECT_EQ(saved.find(std::string("\"") + key + "\""), std::string::npos) << key;
  }
  EXPECT_NE(saved.find("\"kept\""), std::string::npos);
}

TEST_F(GatewayConfigTest, IdentityComesFromTheConstructorAndCannotBeChanged) {
  InspectableConfig config(&files, directory);
  ASSERT_TRUE(config.init());
  const Identity identity = TestIdentity();
  std::array<char, kIdentityBytes> guid{};
  std::array<char, kIdentityBytes> authkey{};
  ASSERT_TRUE(config.getGUID(guid.data()));
  ASSERT_TRUE(config.getAuthKey(authkey.data()));
  EXPECT_EQ(std::memcmp(guid.data(), identity.guid.data(), kIdentityBytes), 0);
  EXPECT_EQ(std::memcmp(authkey.data(), identity.authkey.data(), kIdentityBytes), 0);
  EXPECT_EQ(config.getBlobSize("guid"), 16);
  EXPECT_FALSE(config.getBlob("guid", guid.data(), 8));

  const CaptureLog log;
  EXPECT_FALSE(config.setGUID(guid.data()));
  EXPECT_FALSE(config.setAuthKey(authkey.data()));
  EXPECT_FALSE(config.generateGuidAndAuthkey());
  EXPECT_FALSE(config.setBlob("authkey", authkey.data(), kIdentityBytes));
  EXPECT_EQ(log.Lines("ERROR", "refused"), 4);
  EXPECT_EQ(log.Text().find(ToHex(identity.guid)), std::string::npos);
  ASSERT_TRUE(config.setInt8("other", 1));
  ASSERT_TRUE(config.commit());
  EXPECT_EQ(files.CountFor(Op::kRead, "identity"), 0);
  EXPECT_EQ(files.CountFor(Op::kOpen, "identity"), 0);
  EXPECT_EQ(testing::ReadText(path).find(ToHex(identity.guid)), std::string::npos);
}

TEST_F(GatewayConfigTest, ValuesAndBlobsSurviveCommitAndReload) {
  const std::string blob("\x00\xFF\x10 a\x00", 6);
  {
    InspectableConfig config(&files, directory);
    ASSERT_TRUE(config.init());
    ASSERT_TRUE(config.setInt8("i8", -5));
    ASSERT_TRUE(config.setUInt8("u8", 200));
    ASSERT_TRUE(config.setInt32("i32", -70000));
    ASSERT_TRUE(config.setUInt32("u32", 4000000000U));
    ASSERT_TRUE(config.setString("text", "abc"));
    ASSERT_TRUE(config.setBlob("weekly_1", blob.data(), blob.size()));
    ASSERT_TRUE(config.setBlob("empty", nullptr, 0));
    EXPECT_FALSE(config.setInt32("i8", 1));  // a key keeps its type
    EXPECT_FALSE(config.setInt8("a_key_much_too_long", 1));
    ASSERT_TRUE(config.commit());
  }
  EXPECT_EQ(testing::ModeOf(path), 0600U);
  InspectableConfig config(&files, directory);
  ASSERT_TRUE(config.init());
  std::int8_t i8 = 0;
  std::uint8_t u8 = 0;
  std::int32_t i32 = 0;
  std::uint32_t u32 = 0;
  ASSERT_TRUE(config.getInt8("i8", &i8));
  ASSERT_TRUE(config.getUInt8("u8", &u8));
  ASSERT_TRUE(config.getInt32("i32", &i32));
  ASSERT_TRUE(config.getUInt32("u32", &u32));
  EXPECT_EQ(i8, -5);
  EXPECT_EQ(u8, 200);
  EXPECT_EQ(i32, -70000);
  EXPECT_EQ(u32, 4000000000U);
  EXPECT_FALSE(config.getInt32("i8", &i32));
  std::array<char, 8> text{};
  ASSERT_TRUE(config.getString("text", text.data(), text.size()));
  EXPECT_STREQ(text.data(), "abc");
  EXPECT_EQ(config.getStringSize("text"), 4);
  EXPECT_FALSE(config.getString("text", text.data(), 3));
  std::array<char, 6> read{};
  EXPECT_EQ(config.getBlobSize("weekly_1"), 6);
  ASSERT_TRUE(config.getBlob("weekly_1", read.data(), read.size()));
  EXPECT_EQ(std::string(read.data(), read.size()), blob);
  EXPECT_FALSE(config.getBlob("weekly_1", read.data(), 5));
  EXPECT_EQ(config.getBlobSize("empty"), 0);

  int seen = 0;
  EXPECT_EQ(config.forEachKey("", CountKey, &seen), Supla::ConfigIterationResult::COMPLETED);
  EXPECT_EQ(seen, 7);
  EXPECT_EQ(config.forEachKey("i", StopAtFirstKey, nullptr), Supla::ConfigIterationResult::STOPPED);
  EXPECT_EQ(config.forEachKey(nullptr, nullptr, nullptr), Supla::ConfigIterationResult::ERROR);
  EXPECT_TRUE(config.eraseKey("i8"));
  EXPECT_TRUE(config.eraseKey("i8"));
  EXPECT_FALSE(config.getInt8("i8", &i8));
}

TEST_F(GatewayConfigTest, CommitWritesOnlyWhenSomethingChanged) {
  InspectableConfig config(&files, directory);
  ASSERT_TRUE(config.init());
  for (int index = 0; index < 1000; ++index) {
    ASSERT_TRUE(config.setInt32("counter", index));
  }
  EXPECT_EQ(files.Count(Op::kRename), 0);
  ASSERT_TRUE(config.commit());
  EXPECT_EQ(files.Count(Op::kRename), 1);
  ASSERT_TRUE(config.commit());
  ASSERT_TRUE(config.setInt32("counter", 999));  // the same value
  ASSERT_TRUE(config.commit());
  EXPECT_EQ(files.Count(Op::kRename), 1);
  for (int index = 0; index < 50; ++index) {
    ASSERT_TRUE(config.setInt32("counter", index));
    ASSERT_TRUE(config.commit());
  }
  EXPECT_EQ(files.Count(Op::kRename), 51);
  EXPECT_FALSE(config.HasUnsavedChanges());
}

TEST_F(GatewayConfigTest, FailedCommitKeepsTheOldFileLogsOncePerSeriesAndAsksForARetry) {
  InspectableConfig config(&files, directory);
  ASSERT_TRUE(config.init());
  ASSERT_TRUE(config.setInt8("value", 1));
  ASSERT_TRUE(config.commit());
  const std::string old = testing::ReadText(path);
  const CaptureLog log;
  for (const auto& [op, error] :
       {std::pair{Op::kWrite, ENOSPC}, std::pair{Op::kRename, EROFS}, std::pair{Op::kFsync, EIO}}) {
    files.Fail(op, error);
    ASSERT_TRUE(config.setInt8("value", static_cast<std::int8_t>(error)));
    EXPECT_FALSE(config.commit());
    EXPECT_EQ(testing::ReadText(path), old);
    EXPECT_TRUE(config.HasUnsavedChanges());
    EXPECT_EQ(config.RetryDelayMs(), GatewayConfig::kRetryDelayMs);
    files.Clear();
  }
  EXPECT_EQ(log.Lines("ERROR", "configuration not saved"), 1);
  ASSERT_TRUE(config.commit());
  EXPECT_EQ(log.Lines("INFO", "configuration saved again"), 1);
  EXPECT_NE(testing::ReadText(path), old);
}

TEST_F(GatewayConfigTest, InitReadsTheFileOnceAndTheLibraryDoesNotReadItAgain) {
  testing::WriteText(path, R"({"format":1,"values":{"stored":{"type":"int8","value":3}}})");
  {
    InspectableConfig config(&files, directory);
    ASSERT_TRUE(config.setInt8("early", 1));  // before init: kept, file still read
    ASSERT_TRUE(config.commit());             // commit before init() reads the file first
    EXPECT_EQ(files.CountFor(Op::kRead, "config.json"), 1);
    EXPECT_NE(testing::ReadText(path).find("\"stored\""), std::string::npos);
  }
  InspectableConfig config(&files, directory);
  EXPECT_TRUE(config.init());
  EXPECT_TRUE(config.init());
  EXPECT_EQ(Supla::Storage::ConfigInstance(), &config);
  Supla::Storage::ConfigInstance();
  EXPECT_TRUE(config.getInitResult());
  EXPECT_EQ(files.CountFor(Op::kRead, "config.json"), 2);
  std::int8_t early = 0;
  EXPECT_TRUE(config.getInt8("early", &early));
  config.removeAll();
  EXPECT_TRUE(config.HasUnsavedChanges());
  EXPECT_FALSE(config.getInt8("early", &early));
}

TEST_F(GatewayConfigTest, DamagedFileIsMovedAsideAndTheStartIsEmpty) {
  const std::string aside = path + ".corrupt-" + kStamp;
  const std::vector<std::string> damaged = {
      std::string(R"({"format":1,"values":{"a":{"type":"int8","val)"),
      std::string("garbage"),
      std::string(""),
      std::string(R"({"format":2,"values":{}})"),
      std::string(R"({"format":1,"values":{"a":{"type":"int8","value":300}}})"),
      std::string(R"({"format":1,"values":{"a":{"type":"blob","value":"!!"}}})")};
  for (std::size_t index = 0; index < damaged.size(); ++index) {
    const std::string target = index == 0 ? aside : aside + "-" + std::to_string(index);
    ExpectMovedAside(&files, directory, damaged[index], target);
  }
  testing::WriteText(path, "{");
  files.Fail(Op::kRename, EACCES);
  const CaptureLog log;
  InspectableConfig config(&files, directory);
  EXPECT_TRUE(config.init());
  EXPECT_EQ(log.Lines("ERROR", "cannot be moved aside"), 1);
}

TEST_F(GatewayConfigTest, EmptyEnvironmentValuesAndMissingArguments) {
  GatewayConfig config(&files, directory, TestIdentity(), ConfigFixedValues{});
  ASSERT_TRUE(config.init());
  std::array<char, 256> text{};
  EXPECT_FALSE(config.getEmail(text.data()));
  EXPECT_EQ(config.getStringSize("email"), -1);
  EXPECT_EQ(config.getStringSize("suplaserver"), -1);
  EXPECT_EQ(config.getStringSize("missing"), -1);
  EXPECT_EQ(config.getStringSize(nullptr), -1);
  EXPECT_EQ(config.getBlobSize(nullptr), -1);
  EXPECT_FALSE(config.getString(nullptr, text.data(), text.size()));
  EXPECT_FALSE(config.setString("k", nullptr));
  EXPECT_FALSE(config.setBlob("k", nullptr, 3));
  EXPECT_FALSE(config.getBlob("missing", text.data(), 3));
  EXPECT_FALSE(config.getInt8(nullptr, nullptr));
  EXPECT_FALSE(config.setInt8(nullptr, 1));
  EXPECT_FALSE(config.eraseKey(nullptr));
  std::int32_t mode = 0;
  EXPECT_FALSE(config.getInt32("devicemode", &mode));
  EXPECT_TRUE(config.eraseKey("devicemode"));
  std::int8_t number = 0;
  EXPECT_FALSE(config.getInt8("suplaport", &number));  // fixed key, other type
}

}  // namespace
}  // namespace gateway
