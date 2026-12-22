// SPDX-License-Identifier: MIT
// The update check of SUPLA Cloud: the updater of the library, its mailbox and the
// way of the question and the answer through GatewayApp.

#include "update_check.h"

#include <SuplaDevice.h>
#include <gtest/gtest.h>
#include <supla-common/proto.h>
#include <supla/device/register_device.h>

#include <memory>
#include <string>

#include "app.h"
#include "fake_platform.h"
#include "gateway_config.h"
#include "state_files.h"
#include "supla_platform.h"
#include "test_server.h"
#include "u6_app_support.h"

namespace gateway {
namespace {

using testing::Connect;
using testing::CountLines;
using testing::Harness;
using testing::Prepare;
using testing::RunUntil;
using testing::SnapshotOf;

constexpr const char* kUrl = "https://example.invalid/changes";
constexpr const char* kWelcomeWithCheck =
    R"({"v":2,"type":"welcome","session_id":"s1","version":2,"gateway_version":"0.1.0",)"
    R"("update_check":true,"timeouts":{"command_confirm_s":10,"heartbeat_interval_s":5,)"
    R"("heartbeat_timeout_s":15}})"
    "\n";

TEST(UpdateCheckTest, ReportsTheNewVersionAndItsUrl) {
  UpdateMailbox mailbox;
  UpdateCheck check(&SuplaDevice, "", &mailbox);
  check.start();
  check.iterate();
  EXPECT_TRUE(mailbox.TakeQuestion());
  EXPECT_FALSE(mailbox.TakeQuestion());
  check.iterate();
  EXPECT_FALSE(check.isAborted());  // still waits

  mailbox.Answer({"available", "0.2.0", kUrl});
  check.iterate();
  EXPECT_TRUE(check.isAborted());
  EXPECT_FALSE(check.isFailed());
  EXPECT_FALSE(check.isFinished());  // finished would restart the process
  EXPECT_STREQ(check.getNewVersion(), "0.2.0");
  EXPECT_STREQ(check.getChangelogUrl(), kUrl);
}

TEST(UpdateCheckTest, UpToDateHasNoVersionAndAnErrorFails) {
  UpdateMailbox mailbox;
  UpdateCheck current(&SuplaDevice, "", &mailbox);
  current.iterate();
  mailbox.Answer({"up_to_date", "", ""});
  current.iterate();
  EXPECT_TRUE(current.isAborted());
  EXPECT_FALSE(current.isFailed());
  EXPECT_FALSE(current.isRetryAllowed());
  EXPECT_EQ(current.getNewVersion(), nullptr);

  UpdateCheck failed(&SuplaDevice, "", &mailbox);
  failed.iterate();
  mailbox.Answer({"error", "", ""});
  failed.iterate();
  EXPECT_TRUE(failed.isAborted());
  EXPECT_TRUE(failed.isFailed());
}

TEST(UpdateCheckTest, AnAnswerNobodyWaitsForIsDropped) {
  UpdateMailbox mailbox;
  mailbox.Answer({"available", "0.2.0", kUrl});
  EXPECT_FALSE(mailbox.TakeAnswer());
  mailbox.Ask();
  mailbox.Close();
  EXPECT_FALSE(mailbox.TakeQuestion());
}

TEST(UpdateCheckTest, OnlyACheckGetsAnUpdater) {
  using Mode = Supla::SwUpdateMode;
  EXPECT_EQ(CreateUpdateCheck(&SuplaDevice, "", Mode::CheckAndUpdate), nullptr);
  EXPECT_EQ(CreateUpdateCheck(&SuplaDevice, "", Mode::PeriodicCheckAndUpdate), nullptr);
  const std::unique_ptr<Supla::Device::SwUpdate> check(
      CreateUpdateCheck(&SuplaDevice, "", Mode::OnlyCheck));
  EXPECT_NE(check, nullptr);
}

// The commands of SUPLA Cloud in the real library: the check starts, an update is refused
// and the gateway stays connected (no update mode).
TEST(UpdateCheckTest, TheLibraryStartsACheckAndRefusesAnUpdate) {
  const std::string data_dir = testing::MakeTempDir();
  GatewayConfig config(&DefaultFileSystem(), SuplaDirectory(data_dir), Identity{},
                       ConfigFixedValues{"author@example.invalid", "svr.example.invalid"});
  config.init();
  SuplaDevicePlatform platform(Level::kInfo);
  platform.SetGateway("0.1.0", true);
  EXPECT_STREQ(Supla::RegisterDevice::getSoftVer(), "0.1.0");
  EXPECT_TRUE(Supla::RegisterDevice::isAutomaticFirmwareUpdateEnabled());

  TSD_DeviceCalCfgRequest request = {};
  request.ChannelNumber = -1;
  request.SuperUserAuthorized = 1;
  for (const int command :
       {SUPLA_CALCFG_CMD_START_FIRMWARE_UPDATE, SUPLA_CALCFG_CMD_START_SECURITY_UPDATE}) {
    request.Command = command;
    EXPECT_EQ(SuplaDevice.handleCalcfgFromServer(&request), SUPLA_CALCFG_RESULT_FALSE);
    EXPECT_NE(SuplaDevice.getDeviceMode(), Supla::DEVICE_MODE_SW_UPDATE);
  }
  request.Command = SUPLA_CALCFG_CMD_CHECK_FIRMWARE_UPDATE;
  EXPECT_EQ(SuplaDevice.handleCalcfgFromServer(&request), SUPLA_CALCFG_RESULT_TRUE);
  EXPECT_NE(SuplaDevice.getDeviceMode(), Supla::DEVICE_MODE_SW_UPDATE);
}

TEST(UpdateCheckAppTest, TheVersionReachesThePlatformBeforeBegin) {
  Harness harness;
  Prepare(&harness, true);
  GatewayApp app(harness.config, &harness.platform, 1);
  ASSERT_TRUE(Connect(&harness, &app, SnapshotOf({}), kWelcomeWithCheck));
  ASSERT_TRUE(RunUntil(&harness, &app, [&] { return harness.record.began; }));
  EXPECT_EQ(harness.record.version_at_begin, "0.1.0");
  EXPECT_TRUE(harness.record.update_check);
}

TEST(UpdateCheckAppTest, TheQuestionGoesOverTheBridgeAndTheAnswerComesBack) {
  Harness harness;
  Prepare(&harness, true);
  GatewayApp app(harness.config, &harness.platform, 1);
  ASSERT_TRUE(Connect(&harness, &app, SnapshotOf({}), kWelcomeWithCheck));
  ASSERT_TRUE(RunUntil(&harness, &app, [&] { return harness.record.began; }));

  harness.record.update_question = true;
  ASSERT_TRUE(RunUntil(&harness, &app, [&] {
    return CountLines(harness.server.get(), R"("type":"check_update")") == 1;
  }));
  harness.server->Send(
      R"({"v":2,"type":"update_info","result":"available","version":"0.2.0","url":"https://example.invalid/changes"})"
      "\n");
  ASSERT_TRUE(RunUntil(&harness, &app, [&] { return !harness.record.update_answers.empty(); }));
  EXPECT_EQ(harness.record.update_answers.front().result, "available");
  EXPECT_EQ(harness.record.update_answers.front().version, "0.2.0");
  EXPECT_EQ(harness.record.update_answers.front().url, kUrl);
}

}  // namespace
}  // namespace gateway
