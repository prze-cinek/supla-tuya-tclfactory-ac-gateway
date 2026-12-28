// SPDX-License-Identifier: MIT
// Room thermometers of other SUPLA devices (SupLAN): off without one, read only.
#include <SuplaDevice.h>
#include <gtest/gtest.h>
#include <supla/suplan/bootstrap.h>

#include <string>

#include "startup_guard.h"
#include "supla_platform.h"
#include "u6_app_support.h"

namespace gateway {
namespace {

using testing::Connect;
using testing::CountLines;
using testing::Harness;
using testing::MakeApp;
using testing::Prepare;
using testing::RunUntil;
using testing::SnapshotOf;

constexpr const char* kWelcome =
    R"({"v":2,"type":"welcome","session_id":"s1","version":2,)"
    R"("timeouts":{"command_confirm_s":10,"heartbeat_interval_s":5,"heartbeat_timeout_s":15}})"
    "\n";
constexpr const char* kSensors = R"({"v":2,"type":"room_sensors","sensors":[)"
                                 R"({"device_id":"test-ac-1","channel_id":1234,"via":"server"},)"
                                 R"({"device_id":"test-ac-2","channel_id":5678,"via":"lan"}]})"
                                 "\n";
constexpr const char* kNoSensors = R"({"v":2,"type":"room_sensors","sensors":[]})"
                                   "\n";

int Readings(Harness* harness, const std::string& part) {
  return CountLines(harness->server.get(), part);
}

// 7 s of simulated time: longer than the 5 s between two checks of the readings.
template <typename Done>
bool Later(Harness* harness, GatewayApp* app, Done done) {
  harness->server->Send("{\"v\":2,\"type\":\"heartbeat\",\"ts\":\"2026-01-01T00:00:00Z\"}\n");
  return RunUntil(harness, app, done, 700);
}

TEST(RoomSensorTest, WithoutASensorSupLanStaysOff) {
  Harness harness;
  Prepare(&harness, true);
  auto app = MakeApp(&harness);
  ASSERT_TRUE(Connect(&harness, app.get(), SnapshotOf({}), std::string(kWelcome) + kNoSensors));
  ASSERT_TRUE(RunUntil(&harness, app.get(), [&] { return harness.record.began; }));
  EXPECT_EQ(harness.record.suplan_requests, 0);
  EXPECT_EQ(harness.record.room_sources, 0);
  EXPECT_EQ(Readings(&harness, R"("type":"room_reading")"), 0);
}

TEST(RoomSensorTest, ReadingsGoToTheGatewayWhenTheyChange) {
  Harness harness;
  Prepare(&harness, true);
  harness.record.room.access = "pending_approval";
  auto app = MakeApp(&harness);
  ASSERT_TRUE(Connect(&harness, app.get(), SnapshotOf({}), std::string(kWelcome) + kSensors));
  ASSERT_TRUE(RunUntil(&harness, app.get(), [&] { return harness.record.began; }));
  EXPECT_EQ(harness.record.suplan_requests, 1);
  ASSERT_EQ(harness.record.room_sensors.size(), 2U);
  EXPECT_EQ(harness.record.room_sensors[0].channel_id, 1234U);
  EXPECT_TRUE(harness.record.room_sensors[0].through_server);
  EXPECT_FALSE(harness.record.room_sensors[1].through_server);
  ASSERT_TRUE(RunUntil(&harness, app.get(),
                       [&] { return Readings(&harness, R"("access":"pending_approval")") == 2; }));

  harness.record.room = {"authorized", 18.5, 3, 100};
  ASSERT_TRUE(
      Later(&harness, app.get(), [&] { return Readings(&harness, R"("temperature":18.5)") == 2; }));
  // The same reading is not sent again; a new one with the same value is.
  EXPECT_FALSE(
      Later(&harness, app.get(), [&] { return Readings(&harness, R"("temperature":18.5)") > 2; }));
  harness.record.room.received_ms = 200;
  EXPECT_TRUE(
      Later(&harness, app.get(), [&] { return Readings(&harness, R"("temperature":18.5)") == 4; }));
}

TEST(RoomSensorTest, AnotherListRestartsTheProcessAndTheSameOneDoesNot) {
  Harness harness;
  Prepare(&harness, true);
  auto app = MakeApp(&harness);
  ASSERT_TRUE(Connect(&harness, app.get(), SnapshotOf({}), std::string(kWelcome) + kSensors));
  ASSERT_TRUE(RunUntil(&harness, app.get(), [&] { return harness.record.began; }));
  harness.server->Send(kSensors);
  EXPECT_FALSE(RunUntil(
      &harness, app.get(), [&] { return app->ExitCode().has_value(); }, 50));
  harness.server->Send(kNoSensors);
  ASSERT_TRUE(RunUntil(&harness, app.get(), [&] { return app->ExitCode().has_value(); }));
  EXPECT_EQ(app->ExitCode().value_or(0), kExitChannelSetChanged);
}

TEST(RoomSensorTest, TheLegacyProtocolEndsTheReading) {
  Harness harness;
  Prepare(&harness, true);
  harness.record.room.access = "waiting";
  auto app = MakeApp(&harness);
  ASSERT_TRUE(Connect(&harness, app.get(), SnapshotOf({}), std::string(kWelcome) + kSensors));
  ASSERT_TRUE(RunUntil(&harness, app.get(), [&] { return harness.record.began; }));
  EXPECT_EQ(harness.record.room_sources, 2);
  harness.record.room_sources_at_legacy = -1;
  harness.record.status = 24;  // STATUS_PROTOCOL_VERSION_ERROR
  ASSERT_TRUE(Later(&harness, app.get(),
                    [&] { return Readings(&harness, R"("access":"unsupported")") == 2; }));
  EXPECT_EQ(harness.record.legacy_requests, 1);
  EXPECT_EQ(harness.record.room_sources_at_legacy, 0);  // gone before the platform releases SupLAN
}

TEST(RoomSensorTest, WithoutSupLanTheGatewayStillConnects) {
  Harness harness;
  Prepare(&harness, true);
  harness.record.suplan_works = false;
  auto app = MakeApp(&harness);
  ASSERT_TRUE(Connect(&harness, app.get(), SnapshotOf({}), std::string(kWelcome) + kSensors));
  ASSERT_TRUE(RunUntil(&harness, app.get(),
                       [&] { return Readings(&harness, R"("access":"unsupported")") == 2; }));
  EXPECT_TRUE(harness.record.began);
  EXPECT_EQ(harness.record.room_sources, 0);
}

// The real library: SupLAN starts with it, and the legacy protocol works after its end.
TEST(RoomSensorTest, TheLibraryStartsAndEndsSupLan) {
  SuplaDevicePlatform platform(Level::kInfo);
  ASSERT_TRUE(platform.EnableSupLan());
  auto server = platform.CreateRoomSource({"test-ac-1", 1234, true});
  auto lan = platform.CreateRoomSource({"test-ac-2", 1234, false});
  Identity identity;
  identity.guid.fill(1);
  identity.authkey.fill(2);
  ASSERT_TRUE(platform.Begin(identity, "127.0.0.1", "author@example.invalid"));
  for (int step = 0; step < 20; ++step) {
    platform.Iterate();
  }
  EXPECT_EQ(server->Read().access, "waiting");
  EXPECT_EQ(lan->Read().access, "waiting");
  EXPECT_FALSE(server->Read().temperature.has_value());
  server.reset();
  lan.reset();
  platform.UseLegacyProtocol();
  EXPECT_FALSE(Supla::Device::hasSupLanServerStack(&SuplaDevice));
  for (int step = 0; step < 20; ++step) {
    platform.Iterate();
  }
}

}  // namespace
}  // namespace gateway
