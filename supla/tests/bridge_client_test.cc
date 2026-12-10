// SPDX-License-Identifier: MIT
// Plan Step 22: parsing of welcome, snapshot and command_result, too long lines, reconnect.

#include "bridge_client.h"

#include <gtest/gtest.h>

#include <memory>
#include <string>
#include <vector>

#include "test_server.h"

namespace gateway {
namespace {

using testing::MakeTempDir;
using testing::Snapshot;
using testing::TestServer;
using testing::Welcome;

TEST(BridgeParse, Welcome) {
  std::string error;
  const auto message = ParseMessage(Welcome(10), &error);
  ASSERT_TRUE(message.has_value()) << error;
  EXPECT_EQ(message->type, MessageType::kWelcome);
  EXPECT_EQ(message->session_id, "s1");
  EXPECT_DOUBLE_EQ(message->command_confirm_s, 10);
  EXPECT_DOUBLE_EQ(message->heartbeat_interval_s, 0.05);
  EXPECT_DOUBLE_EQ(message->heartbeat_timeout_s, 1);
}

TEST(BridgeParse, SnapshotWithRangesStateAndCapabilities) {
  std::string error;
  const auto message = ParseMessage(Snapshot(), &error);
  ASSERT_TRUE(message.has_value()) << error;
  ASSERT_EQ(message->devices.size(), 2U);
  const auto& bedroom = message->devices[0];
  EXPECT_EQ(bedroom.device_id, "bedroom");
  EXPECT_EQ(bedroom.name, "Bedroom");
  EXPECT_EQ(bedroom.first_channel, 16);
  EXPECT_EQ(bedroom.range_size, 16);
  EXPECT_EQ(bedroom.connection_state, "online");
  EXPECT_EQ(bedroom.state_revision, 3);
  EXPECT_EQ(bedroom.state.power, true);
  EXPECT_EQ(bedroom.state.mode, "cool");
  EXPECT_EQ(bedroom.state.target_temperature, 22.0);
  EXPECT_EQ(bedroom.capabilities.at("power").access, "writable");
  EXPECT_EQ(bedroom.capabilities.at("target_temperature").maximum, 31.0);
}

TEST(BridgeParse, CommandResultWithAndWithoutState) {
  std::string error;
  auto message = ParseMessage(
      R"({"v":1,"type":"command_result","command_id":"c1","status":"timeout","state":{"power":false}})",
      &error);
  ASSERT_TRUE(message.has_value());
  EXPECT_EQ(message->type, MessageType::kCommandResult);
  EXPECT_EQ(message->command_id, "c1");
  EXPECT_EQ(message->status, "timeout");
  EXPECT_TRUE(message->has_state);
  EXPECT_EQ(message->state.power, false);
  message = ParseMessage(R"({"v":1,"type":"command_result","command_id":"c2","status":"invalid"})",
                         &error);
  ASSERT_TRUE(message.has_value());
  EXPECT_FALSE(message->has_state);
}

TEST(BridgeParse, StateUpdateErrorAndOtherTypes) {
  std::string error;
  auto message = ParseMessage(
      R"({"v":1,"type":"state_update","device_id":"bedroom","state":{"target_temperature":19.5},)"
      R"("connection_state":"online","state_revision":4})",
      &error);
  ASSERT_TRUE(message.has_value());
  EXPECT_EQ(message->type, MessageType::kStateUpdate);
  EXPECT_EQ(message->state.target_temperature, 19.5);
  message = ParseMessage(R"({"v":1,"type":"error","code":"unknown_device","message":"x"})", &error);
  ASSERT_TRUE(message.has_value());
  EXPECT_EQ(message->code, "unknown_device");
  message = ParseMessage(R"({"v":1,"type":"device_added","device":{}})", &error);
  ASSERT_TRUE(message.has_value());
  EXPECT_EQ(message->type, MessageType::kOther);
}

TEST(BridgeParse, BrokenAndIncompleteMessages) {
  std::string error;
  EXPECT_FALSE(ParseMessage("{not json", &error).has_value());
  EXPECT_EQ(error, "not a JSON object");
  EXPECT_FALSE(ParseMessage("[1,2]", &error).has_value());
  EXPECT_FALSE(ParseMessage(R"({"v":1,"type":"welcome"})", &error).has_value());
  EXPECT_NE(error.find("incomplete message"), std::string::npos);
  EXPECT_FALSE(ParseMessage(R"({"v":1})", &error).has_value());
}

TEST(BridgeMessages, OutgoingMessages) {
  EXPECT_EQ(HelloMessage(),
            R"({"client":"supla-gateway","supported_versions":[1],"type":"hello","v":1})"
            "\n");
  HvacState changes;
  changes.power = true;
  changes.target_temperature = 21.5;
  EXPECT_EQ(CommandMessage("s1-1", "bedroom", changes),
            R"({"changes":{"power":true,"target_temperature":21.5},"command_id":"s1-1",)"
            R"("device_id":"bedroom","type":"command","v":1})"
            "\n");
  changes = HvacState{};
  changes.mode = "heat";
  EXPECT_NE(CommandMessage("s1-2", "bedroom", changes).find(R"("mode":"heat")"), std::string::npos);
  EXPECT_EQ(
      SuplaStatusMessage("disconnected", "error", ""),
      R"({"cloud_connection":"disconnected","registration":"error","type":"supla_status","v":1})"
      "\n");
  EXPECT_NE(SuplaStatusMessage("disconnected", "error", "not_configured: SUPLA_EMAIL")
                .find("not_configured: SUPLA_EMAIL"),
            std::string::npos);
  EXPECT_NE(HeartbeatMessage("2026-12-10T00:00:00.000Z").find(R"("type":"heartbeat")"),
            std::string::npos);
}

TEST(LineBufferTest, SplitsLinesAndDropsTooLongOnes) {
  LineBuffer buffer(10);
  std::string line;
  bool too_long = false;
  buffer.Append("ab\ncd", 5);
  ASSERT_TRUE(buffer.Next(&line, &too_long));
  EXPECT_EQ(line, "ab");
  EXPECT_FALSE(buffer.Next(&line, &too_long));
  buffer.Append("ef\n", 3);
  ASSERT_TRUE(buffer.Next(&line, &too_long));
  EXPECT_EQ(line, "cdef");
  const std::string long_line(25, 'x');
  buffer.Append(long_line.data(), long_line.size());
  ASSERT_TRUE(buffer.Next(&line, &too_long));
  EXPECT_TRUE(too_long);
  buffer.Append("tail\nok\n", 8);
  ASSERT_TRUE(buffer.Next(&line, &too_long));
  EXPECT_FALSE(too_long);
  EXPECT_EQ(line, "ok");
  buffer.Append("0123456789012\n", 14);
  ASSERT_TRUE(buffer.Next(&line, &too_long));
  EXPECT_TRUE(too_long);
  buffer.Append("x", 1);
  buffer.Clear();
  EXPECT_FALSE(buffer.Next(&line, &too_long));
}

// A client, a test server and what the client reported. Fill it with Open().
struct Session {
  std::string path;
  std::vector<BridgeMessage> received;
  std::vector<bool> connections;
  std::unique_ptr<TestServer> server;
  std::unique_ptr<BridgeClient> client;
  std::uint64_t now = 1000;
};

void Open(Session* session, BridgeClientOptions options = {}) {
  session->path = MakeTempDir() + "/bridge.sock";
  session->server = std::make_unique<TestServer>(session->path);
  session->client = std::make_unique<BridgeClient>(
      session->path,
      [session](const BridgeMessage& message) { session->received.push_back(message); },
      [session](bool connected) { session->connections.push_back(connected); }, options);
}

// Runs the client until `done` is true or the simulated time runs out.
template <typename Done>
bool RunUntil(Session* session, Done done, int steps = 200) {
  for (int step = 0; step < steps; ++step) {
    session->now += 10;
    session->client->Iterate(session->now);
    session->server->Accept();
    if (done()) {
      return true;
    }
    usleep(1000);
  }
  return false;
}

// Waits for hello and answers welcome (and `extra`); true when the client is connected.
bool Welcomed(Session* session, const std::string& extra = "") {
  if (!RunUntil(session, [session] { return session->server->Received(R"("type":"hello")"); })) {
    return false;
  }
  session->server->Send(Welcome() + extra);
  return RunUntil(session, [session] { return session->client->Connected(); });
}

TEST(BridgeClientTest, SendsHelloAndIsConnectedOnlyAfterWelcome) {
  Session session;
  Open(&session);
  EXPECT_FALSE(session.client->Send("x\n"));
  ASSERT_TRUE(RunUntil(&session, [&session] { return session.server->Received("hello"); }));
  EXPECT_FALSE(session.client->Connected());
  ASSERT_TRUE(Welcomed(&session, Snapshot()));
  ASSERT_TRUE(RunUntil(&session, [&session] { return session.received.size() == 2; }));
  EXPECT_EQ(session.connections, std::vector<bool>{true});
  EXPECT_EQ(session.received[1].type, MessageType::kSnapshot);
}

TEST(BridgeClientTest, SendsHeartbeatsAndSkipsBadLines) {
  Session session;
  Open(&session);
  ASSERT_TRUE(Welcomed(&session));
  ASSERT_TRUE(
      RunUntil(&session, [&session] { return session.server->Received(R"("type":"heartbeat")"); }));
  session.server->Send("{broken\n" + std::string(kMaxLineBytes + 5, 'y') + "\n");
  session.server->Send(R"({"v":1,"type":"heartbeat","ts":"x"})"
                       "\n");
  ASSERT_TRUE(RunUntil(&session, [&session] { return session.received.size() == 2; }));
  EXPECT_EQ(session.received[1].type, MessageType::kHeartbeat);
  EXPECT_TRUE(session.client->Connected());
}

TEST(BridgeClientTest, ReconnectsAfterTheServerCloses) {
  Session session;
  Open(&session, BridgeClientOptions{20, 40});
  ASSERT_TRUE(Welcomed(&session));
  session.server->CloseClient();
  ASSERT_TRUE(RunUntil(&session, [&session] { return !session.client->Connected(); }));
  ASSERT_TRUE(Welcomed(&session));
  EXPECT_EQ(session.connections, (std::vector<bool>{true, false, true}));
}

TEST(BridgeClientTest, DropsASilentBridge) {
  Session session;
  Open(&session, BridgeClientOptions{20, 40});
  ASSERT_TRUE(Welcomed(&session));
  // heartbeat_timeout_s is 1 s in Welcome(): stay silent and the client drops the bridge.
  ASSERT_TRUE(RunUntil(
      &session, [&session] { return !session.client->Connected(); }, 300));
  EXPECT_EQ(session.connections, (std::vector<bool>{true, false}));
}

TEST(BridgeClientTest, RetriesWhileNoServerListens) {
  const std::string path = MakeTempDir() + "/bridge.sock";
  BridgeClient client(
      path, [](const BridgeMessage&) {}, [](bool) {}, BridgeClientOptions{20, 80});
  for (int step = 0; step < 50; ++step) {
    client.Iterate(1000 + static_cast<std::uint64_t>(step) * 10);
  }
  EXPECT_FALSE(client.Connected());
  TestServer server(path);
  bool connected = false;
  for (int step = 0; step < 50 && !connected; ++step) {
    client.Iterate(2000 + static_cast<std::uint64_t>(step) * 10);
    connected = server.Accept();
  }
  EXPECT_TRUE(connected);
}

TEST(BridgeClientPath, TooLongSocketPathIsRejected) {
  BridgeClient client(
      std::string(200, 'p'), [](const BridgeMessage&) {}, [](bool) {});
  client.Iterate(1);
  EXPECT_FALSE(client.Connected());
}

}  // namespace
}  // namespace gateway
