// SPDX-License-Identifier: MIT
// Plan Step 22: first creation, reload without change, mode 0600, damaged file kept, redaction.

#include "identity_store.h"

#include <gtest/gtest.h>
#include <sys/stat.h>

#include <fstream>
#include <sstream>
#include <string>

#include "log.h"
#include "test_server.h"

namespace gateway {
namespace {

std::string ReadFile(const std::string& path) {
  std::ifstream file(path);
  std::stringstream content;
  content << file.rdbuf();
  return content.str();
}

void WriteFile(const std::string& path, const std::string& content) {
  std::ofstream file(path);
  file << content;
}

mode_t ModeOf(const std::string& path) {
  struct stat info {};
  stat(path.c_str(), &info);
  return info.st_mode & 0777;
}

TEST(IdentityHex, RoundTripAndRejects) {
  std::array<std::uint8_t, kIdentityBytes> bytes{};
  bytes[0] = 0xAB;
  bytes[15] = 0x01;
  const auto text = ToHex(bytes);
  EXPECT_EQ(text, "ab000000000000000000000000000001");
  EXPECT_EQ(ToHex(bytes, true), "AB000000000000000000000000000001");
  std::array<std::uint8_t, kIdentityBytes> parsed{};
  ASSERT_TRUE(FromHex("AB000000000000000000000000000001", &parsed));
  EXPECT_EQ(parsed, bytes);
  EXPECT_FALSE(FromHex("ab", &parsed));
  EXPECT_FALSE(FromHex("zz000000000000000000000000000001", &parsed));
  EXPECT_FALSE(FromHex("0z000000000000000000000000000001", &parsed));
}

TEST(IdentityStoreTest, CreatesOnceWithMode0600AndReloadsUnchanged) {
  const auto data_dir = testing::MakeTempDir();
  const IdentityStore store(data_dir);
  const auto created = store.LoadOrCreate();
  ASSERT_EQ(created.status, IdentityStatus::kCreated) << created.message;
  EXPECT_TRUE(IsUsable(created));
  EXPECT_EQ(ModeOf(store.FilePath()), 0600U);
  EXPECT_EQ(ModeOf(data_dir + "/supla"), 0700U);
  const std::string content = ReadFile(store.FilePath());
  EXPECT_NE(content.find("guid=" + ToHex(created.identity.guid)), std::string::npos);
  EXPECT_EQ(created.message.find(ToHex(created.identity.guid)), std::string::npos);

  const auto loaded = store.LoadOrCreate();
  ASSERT_EQ(loaded.status, IdentityStatus::kLoaded);
  EXPECT_EQ(loaded.identity.guid, created.identity.guid);
  EXPECT_EQ(loaded.identity.authkey, created.identity.authkey);
  EXPECT_EQ(ReadFile(store.FilePath()), content);
  EXPECT_NE(created.identity.guid, created.identity.authkey);
}

TEST(IdentityStoreTest, DamagedOrIncompleteFileIsNeverOverwritten) {
  const auto data_dir = testing::MakeTempDir();
  const IdentityStore store(data_dir);
  ASSERT_TRUE(IsUsable(store.LoadOrCreate()));
  for (const std::string& damaged :
       {std::string("guid=1234\nauthkey=5678\n"), std::string("guid=") + std::string(32, 'a'),
        std::string("garbage"),
        std::string("guid=") + std::string(32, '0') + "\nauthkey=" + std::string(32, 'b') + "\n"}) {
    WriteFile(store.FilePath(), damaged);
    const auto result = store.LoadOrCreate();
    EXPECT_EQ(result.status, IdentityStatus::kCorrupt);
    EXPECT_FALSE(IsUsable(result));
    EXPECT_NE(result.message.find("not overwritten"), std::string::npos);
    EXPECT_EQ(ReadFile(store.FilePath()), damaged);
  }
}

TEST(IdentityStoreTest, UnwritableDirectoryIsAnIoError) {
  const auto data_dir = testing::MakeTempDir();
  chmod(data_dir.c_str(), 0500);
  const auto result = IdentityStore(data_dir).LoadOrCreate();
  chmod(data_dir.c_str(), 0700);
  if (geteuid() == 0) {
    GTEST_SKIP() << "permissions do not apply to root";
  }
  EXPECT_EQ(result.status, IdentityStatus::kIoError);
  EXPECT_NE(result.message.find("cannot be created"), std::string::npos);
}

TEST(IdentityStoreTest, UnreadableFileIsAnIoError) {
  const auto data_dir = testing::MakeTempDir();
  const IdentityStore store(data_dir);
  ASSERT_TRUE(IsUsable(store.LoadOrCreate()));
  chmod(store.FilePath().c_str(), 0000);
  const auto result = store.LoadOrCreate();
  chmod(store.FilePath().c_str(), 0600);
  if (geteuid() == 0) {
    GTEST_SKIP() << "permissions do not apply to root";
  }
  EXPECT_EQ(result.status, IdentityStatus::kIoError);
}

TEST(IdentityStoreTest, IdentityIsRedactedInBothCases) {
  Identity identity;
  identity.guid.fill(0xAB);
  identity.authkey.fill(0xCD);
  GlobalRedactor().Clear();
  RedactIdentity(identity);
  const std::string line =
      "GUID: " + ToHex(identity.guid, true) + " key " + ToHex(identity.authkey);
  EXPECT_EQ(GlobalRedactor().Redact(line), "GUID: [REDACTED] key [REDACTED]");
  GlobalRedactor().Clear();
}

}  // namespace
}  // namespace gateway
