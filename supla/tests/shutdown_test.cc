// SPDX-License-Identifier: MIT
// U6 plan Step 6, u6_shutdown_test (NFR8.24, NFR8.25; BR1.3, BR5.5; RD-U6-4): before exit
// code 3 and after SIGTERM the process saves the configuration through
// prepareForShutdown, so a change waiting in saveWithDelay is not lost.

#include <gtest/gtest.h>

#include <cstring>
#include <memory>
#include <string>

#include "app.h"
#include "channel_registry.h"
#include "fake_platform.h"
#include "gateway_config.h"
#include "state_files.h"
#include "supla_platform.h"
#include "test_server.h"
#include "u6_app_support.h"
#include "u6_test_support.h"

namespace gateway {
namespace {

using testing::CaptureLog;
using testing::DeviceAdded;
using testing::DeviceJson;
using testing::GuardResult;
using testing::Harness;
using testing::MakeApp;
using testing::Prepare;
using testing::RunUntil;

constexpr const char* kBlobKey = "u6_test_sched";
constexpr const char* kBlob = "program-points";

// A harness with a started app and a real GatewayConfig in its data directory.
struct ShutdownSetup {
  Harness harness;
  std::unique_ptr<ChannelRegistry> registry;
  std::unique_ptr<GatewayConfig> config;
  std::unique_ptr<GatewayApp> app;
};

void Build(ShutdownSetup* setup) {
  Prepare(&setup->harness, true);
  const std::string supla_dir = SuplaDirectory(setup->harness.data_dir);
  setup->registry = std::make_unique<ChannelRegistry>(&DefaultFileSystem(), supla_dir);
  AppContext context;
  context.startup = GuardResult(setup->harness.data_dir, setup->registry.get());
  context.registry = setup->registry.get();
  context.channel_set_window_ms = 200;
  setup->config =
      std::make_unique<GatewayConfig>(&DefaultFileSystem(), supla_dir, context.startup->identity,
                                      ConfigFixedValues{"a@example.invalid", "svr"});
  setup->config->init();
  GatewayConfig* config = setup->config.get();
  setup->harness.record.on_shutdown = [config] { return config->commitWithResult(); };
  setup->app = MakeApp(&setup->harness, context);
}

// A schedule change the library would save 5 s later.
void ChangeSchedule(const ShutdownSetup& setup) {
  ASSERT_TRUE(setup.config->setBlob(kBlobKey, kBlob, std::strlen(kBlob)));
  setup.config->saveWithDelay(5000);
}

bool Start(ShutdownSetup* setup) {
  return Connect(&setup->harness, setup->app.get(), testing::ThreeDevices(),
                 testing::Welcome(0.5, 600));
}

bool SavedOnDisk(const ShutdownSetup& setup) {
  return testing::ReadText(setup.config->FilePath()).find(kBlobKey) != std::string::npos;
}

TEST(ShutdownTest, ExitCode3SavesTheWaitingConfiguration) {
  ShutdownSetup setup;
  Build(&setup);
  ASSERT_TRUE(Start(&setup));
  ChangeSchedule(setup);
  setup.harness.server->Send(
      DeviceAdded(DeviceJson("test-ac-n", 48, 16, 4, "", "", R"("power":false)")));
  ASSERT_TRUE(RunUntil(&setup.harness, setup.app.get(),
                       [&setup] { return setup.app->ExitCode().has_value(); }));
  EXPECT_EQ(*setup.app->ExitCode(), kExitChannelSetChanged);
  EXPECT_FALSE(SavedOnDisk(setup));  // still waiting in saveWithDelay
  setup.app->Shutdown();
  EXPECT_EQ(setup.harness.record.shutdowns, 1);
  EXPECT_TRUE(SavedOnDisk(setup));
  EXPECT_EQ(testing::ModeOf(setup.config->FilePath()), 0600U);
}

TEST(ShutdownTest, SigtermSavesTheWaitingConfiguration) {
  ShutdownSetup setup;
  Build(&setup);
  ASSERT_TRUE(Start(&setup));
  ChangeSchedule(setup);
  setup.app->Shutdown();  // main() after SIGTERM
  EXPECT_FALSE(setup.app->ExitCode().has_value());
  EXPECT_EQ(setup.harness.record.shutdowns, 1);
  EXPECT_TRUE(SavedOnDisk(setup));
}

TEST(ShutdownTest, FailedSaveIsOneErrorAndTheExitCodeStays) {
  ShutdownSetup setup;
  Build(&setup);
  ASSERT_TRUE(Start(&setup));
  setup.harness.record.on_shutdown = [] { return false; };
  setup.harness.server->Send(
      DeviceAdded(DeviceJson("test-ac-n", 48, 16, 4, "", "", R"("power":false)")));
  ASSERT_TRUE(RunUntil(&setup.harness, setup.app.get(),
                       [&setup] { return setup.app->ExitCode().has_value(); }));
  const CaptureLog log;
  setup.app->Shutdown();
  EXPECT_EQ(log.Lines("ERROR", "configuration not saved before exit"), 1);
  EXPECT_EQ(*setup.app->ExitCode(), kExitChannelSetChanged);
}

// The real path: SuplaDevice.prepareForShutdown() commits GatewayConfig, also
// without an earlier begin() (rejected or not configured process).
TEST(ShutdownTest, RealPrepareForShutdownCommitsWithoutBegin) {
  const std::string data_dir = testing::MakeTempDir();
  ChannelRegistry registry(&DefaultFileSystem(), SuplaDirectory(data_dir));
  const StartupResult startup = GuardResult(data_dir, &registry);
  ASSERT_NE(startup.outcome, StartupOutcome::kBlocked);
  GatewayConfig config(&DefaultFileSystem(), SuplaDirectory(data_dir), startup.identity,
                       ConfigFixedValues{"a@example.invalid", "svr"});
  config.init();
  ASSERT_TRUE(config.setBlob(kBlobKey, kBlob, std::strlen(kBlob)));
  config.saveWithDelay(5000);
  SuplaDevicePlatform platform(Level::kInfo);
  EXPECT_TRUE(platform.PrepareForShutdown());
  EXPECT_NE(testing::ReadText(config.FilePath()).find(kBlobKey), std::string::npos);
  EXPECT_FALSE(config.HasUnsavedChanges());
}

}  // namespace
}  // namespace gateway
