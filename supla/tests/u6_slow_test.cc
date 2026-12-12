// SPDX-License-Identifier: MIT
// U6 plan Step 6, slow tests (prefix u6slow_, `make test-slow`, outside `make check`)
// with the real supla-gateway binary, the real clock and the real disk:
//   - reconnecting to an unreachable SUPLA Cloud is the library's backoff: a TCP server
//     on port 2016 that closes every connection counts the attempts in 120 s
//     (NFR8.19, RD-U6-1);
//   - after SIGTERM the process ends within 5 s with code 0 and no SIGKILL; after
//     device_added it ends with code 3 in [5 s; 7 s] (NFR8.24, PD-U6-5);
//   - commit() of a full config.json on the disk under build/ takes at most 20 ms
//     (NFR2.36, PD-U6-7).
// The data directories are created under the working directory of ctest (build/supla).

#include <arpa/inet.h>
#include <fcntl.h>
#include <gtest/gtest.h>
#include <netinet/in.h>
#include <spawn.h>
#include <sys/socket.h>
#include <sys/wait.h>
#include <unistd.h>

#include <algorithm>
#include <array>
#include <chrono>
#include <csignal>
#include <cstdint>
#include <iostream>
#include <memory>
#include <string>
#include <thread>
#include <vector>

#include "gateway_config.h"
#include "identity_store.h"
#include "state_files.h"
#include "test_server.h"
#include "u6_test_support.h"

#ifndef GATEWAY_BINARY
#error "GATEWAY_BINARY must name the supla-gateway executable"
#endif

namespace gateway {
namespace {

using Clock = std::chrono::steady_clock;
constexpr int kSuplaPort = 2016;

std::uint64_t ElapsedMs(Clock::time_point since) {
  return static_cast<std::uint64_t>(
      std::chrono::duration_cast<std::chrono::milliseconds>(Clock::now() - since).count());
}

// A new directory under the working directory (the build tree, a real disk).
std::string MakeWorkDir() {
  std::array<char, 4096> cwd{};
  std::string pattern = std::string(getcwd(cwd.data(), cwd.size())) + "/u6slow-XXXXXX";
  std::vector<char> buffer(pattern.begin(), pattern.end());
  buffer.push_back('\0');
  const char* created = mkdtemp(buffer.data());
  return created == nullptr ? std::string(".") : std::string(created);
}

std::string SlowWelcome() {
  return R"({"v":2,"type":"welcome","session_id":"slow","version":2,"timeouts":)"
         R"({"command_confirm_s":10,"heartbeat_interval_s":5,"heartbeat_timeout_s":60}})"
         "\n";
}

// The bridge side: answers hello with welcome and snapshot and keeps the session alive.
class BridgePeer {
 public:
  explicit BridgePeer(const std::string& path) : server_(path) {}

  void Pump() {
    server_.Accept();
    const auto lines = server_.Lines();
    const auto hellos = static_cast<std::size_t>(
        std::count_if(lines.begin(), lines.end(), [](const std::string& line) {
          return line.find(R"("type":"hello")") != std::string::npos;
        }));
    if (hellos > answered_) {
      answered_ = hellos;
      server_.Send(SlowWelcome() + testing::Snapshot());
    }
    if (ElapsedMs(last_beat_) >= 2000) {
      last_beat_ = Clock::now();
      server_.Send(R"({"v":2,"type":"heartbeat","ts":"2026-12-11T10:00:00.000Z"})"
                   "\n");
    }
  }
  bool Received(const std::string& fragment) { return server_.Received(fragment); }
  void Send(const std::string& line) const { server_.Send(line); }

 private:
  testing::TestServer server_;
  std::size_t answered_ = 0;
  Clock::time_point last_beat_ = Clock::now();
};

// A TCP server on 127.0.0.1:2016 that closes every connection and counts them.
class ClosingServer {
 public:
  ClosingServer() : listener_(socket(AF_INET, SOCK_STREAM | SOCK_NONBLOCK, 0)) {
    const int yes = 1;
    setsockopt(listener_, SOL_SOCKET, SO_REUSEADDR, &yes, sizeof(yes));
    sockaddr_in address{};
    address.sin_family = AF_INET;
    address.sin_port = htons(kSuplaPort);
    address.sin_addr.s_addr = htonl(INADDR_LOOPBACK);
    // bind() takes the generic sockaddr; the cast is the POSIX way to pass sockaddr_in.
    const auto* generic =
        reinterpret_cast<const sockaddr*>(  // NOLINT(cppcoreguidelines-pro-type-reinterpret-cast)
            &address);
    ready_ = bind(listener_, generic, sizeof(address)) == 0 && listen(listener_, 8) == 0;
  }
  ~ClosingServer() { close(listener_); }
  ClosingServer(const ClosingServer&) = delete;
  ClosingServer& operator=(const ClosingServer&) = delete;
  ClosingServer(ClosingServer&&) = delete;
  ClosingServer& operator=(ClosingServer&&) = delete;

  [[nodiscard]] bool Ready() const { return ready_; }
  void Pump() {
    while (true) {
      const int client = accept4(listener_, nullptr, nullptr, SOCK_NONBLOCK);
      if (client < 0) {
        return;
      }
      close(client);
      ++connections_;
    }
  }
  [[nodiscard]] int Connections() const { return connections_; }

 private:
  int listener_;
  bool ready_ = false;
  int connections_ = 0;
};

// supla-gateway as a child process with its own environment; output into a log file.
class GatewayProcess {
 public:
  GatewayProcess(const std::string& data_dir, const std::string& server) {
    const std::vector<std::string> variables = {
        "GATEWAY_DATA_DIR=" + data_dir, "GATEWAY_BRIDGE_SOCKET=" + data_dir + "/bridge.sock",
        "SUPLA_EMAIL=slow-test@example.invalid", "SUPLA_SERVER=" + server,
        "GATEWAY_LOG_LEVEL=info"};
    std::vector<char*> environment;
    for (const auto& variable : variables) {
      environment.push_back(const_cast<char*>(variable.c_str()));  // NOLINT: execve wants char*
    }
    environment.push_back(nullptr);
    posix_spawn_file_actions_t actions;
    posix_spawn_file_actions_init(&actions);
    const std::string log = data_dir + "/process.log";
    posix_spawn_file_actions_addopen(&actions, STDOUT_FILENO, log.c_str(),
                                     O_WRONLY | O_CREAT | O_TRUNC, 0600);
    std::array<char*, 2> arguments = {const_cast<char*>(GATEWAY_BINARY),  // NOLINT
                                      nullptr};
    if (posix_spawn(&pid_, GATEWAY_BINARY, &actions, nullptr, arguments.data(),
                    environment.data()) != 0) {
      pid_ = -1;
    }
    posix_spawn_file_actions_destroy(&actions);
  }
  ~GatewayProcess() {
    if (pid_ > 0 && !exited_) {
      kill(pid_, SIGKILL);
      waitpid(pid_, nullptr, 0);
    }
  }
  GatewayProcess(const GatewayProcess&) = delete;
  GatewayProcess& operator=(const GatewayProcess&) = delete;
  GatewayProcess(GatewayProcess&&) = delete;
  GatewayProcess& operator=(GatewayProcess&&) = delete;

  [[nodiscard]] bool Started() const { return pid_ > 0; }
  // True when the process ended; *code is its exit code (-1 when killed by a signal).
  bool Exited(int* code) {
    if (exited_) {
      *code = code_;
      return true;
    }
    int status = 0;
    if (waitpid(pid_, &status, WNOHANG) != pid_) {
      return false;
    }
    exited_ = true;
    code_ = WIFEXITED(status) ? WEXITSTATUS(status) : -1;
    *code = code_;
    return true;
  }
  void Signal(int number) const { kill(pid_, number); }

 private:
  pid_t pid_ = -1;
  bool exited_ = false;
  int code_ = 0;
};

// Pumps the peers every 10 ms until done() or the time is over.
template <typename Pump, typename Done>
bool RunFor(std::uint64_t limit_ms, Pump pump, Done done) {
  const auto start = Clock::now();
  while (ElapsedMs(start) < limit_ms) {
    pump();
    if (done()) {
      return true;
    }
    std::this_thread::sleep_for(std::chrono::milliseconds(10));
  }
  return false;
}

TEST(U6SlowTest, CloudReconnectBackoffIn120Seconds) {
  ClosingServer cloud;
  ASSERT_TRUE(cloud.Ready()) << "port 2016 is in use";
  const std::string data_dir = MakeWorkDir();
  BridgePeer bridge(data_dir + "/bridge.sock");
  GatewayProcess process(data_dir, "127.0.0.1");
  ASSERT_TRUE(process.Started());
  ASSERT_TRUE(RunFor(
      10000,
      [&] {
        bridge.Pump();
        cloud.Pump();
      },
      [&] { return cloud.Connections() > 0; }))
      << "the process never connected";
  const auto first = Clock::now();
  int code = 0;
  RunFor(
      120000,
      [&] {
        bridge.Pump();
        cloud.Pump();
      },
      [&] { return process.Exited(&code); });
  const int connections = cloud.Connections();
  std::cout << "SUPLA Cloud connections in 120 s: " << connections << " (after " << ElapsedMs(first)
            << " ms)\n";
  RecordProperty("connections_120s", connections);
  EXPECT_FALSE(process.Exited(&code)) << "the process ended with " << code;
  // Library schedule: 1 s, 5 s, 5 s, 15 s, 15 s, 15 s, then 60 s.
  EXPECT_GE(connections, 6);
  EXPECT_LE(connections, 9);
  EXPECT_TRUE(bridge.Received(R"("cloud_connection":"connecting")") ||
              bridge.Received(R"("cloud_connection":"disconnected")"));
  process.Signal(SIGTERM);
  EXPECT_TRUE(RunFor(
      5000, [&] { bridge.Pump(); }, [&] { return process.Exited(&code); }));
}

TEST(U6SlowTest, SigtermEndsTheProcessWithin5Seconds) {
  const std::string data_dir = MakeWorkDir();
  BridgePeer bridge(data_dir + "/bridge.sock");
  GatewayProcess process(data_dir, "127.0.0.1");
  ASSERT_TRUE(process.Started());
  ASSERT_TRUE(RunFor(
      10000, [&] { bridge.Pump(); }, [&] { return bridge.Received(R"("type":"supla_status")"); }));
  RunFor(
      1000, [&] { bridge.Pump(); }, [] { return false; });
  const auto signalled = Clock::now();
  process.Signal(SIGTERM);
  int code = -2;
  ASSERT_TRUE(RunFor(
      5000, [&] { bridge.Pump(); }, [&] { return process.Exited(&code); }));
  std::cout << "exit after SIGTERM in " << ElapsedMs(signalled) << " ms\n";
  EXPECT_EQ(code, 0);
  EXPECT_LE(ElapsedMs(signalled), 5000U);
}

TEST(U6SlowTest, DeviceAddedEndsTheProcessWithCode3) {
  const std::string data_dir = MakeWorkDir();
  BridgePeer bridge(data_dir + "/bridge.sock");
  GatewayProcess process(data_dir, "127.0.0.1");
  ASSERT_TRUE(process.Started());
  ASSERT_TRUE(RunFor(
      10000, [&] { bridge.Pump(); },
      [&] { return bridge.Received(R"("cloud_connection":"connecting")"); }));
  const auto added = Clock::now();
  bridge.Send(R"({"v":2,"type":"device_added","device":{"device_id":"test-ac-n","name":"New",)"
              R"("channel_range":{"first":48,"size":16},"subdevice_id":5,"capabilities":{},)"
              R"("extra_channels":[],"state":{},"connection_state":"online","state_revision":1}})"
              "\n");
  int code = -2;
  ASSERT_TRUE(RunFor(
      10000, [&] { bridge.Pump(); }, [&] { return process.Exited(&code); }));
  const auto elapsed = ElapsedMs(added);
  std::cout << "exit code 3 after " << elapsed << " ms\n";
  EXPECT_EQ(code, 3);
  EXPECT_GE(elapsed, 5000U);
  EXPECT_LE(elapsed, 7000U);
  EXPECT_TRUE(bridge.Received(R"("last_error":"channel_set_changed")"));
}

TEST(U6SlowTest, CommitOfAFullConfigurationOnTheDiskTakesAtMost20Ms) {
  const std::string data_dir = MakeWorkDir();
  const std::string supla_dir = SuplaDirectory(data_dir);
  ASSERT_EQ(EnsurePrivateDirectory(DefaultFileSystem(), supla_dir), 0);
  const IdentityResult identity = IdentityStore(data_dir).LoadOrCreate();
  ASSERT_TRUE(IsUsable(identity));
  GatewayConfig config(&DefaultFileSystem(), supla_dir, identity.identity,
                       ConfigFixedValues{"slow-test@example.invalid", "svr"});
  config.init();
  // 128 channel blobs and 8 weekly schedules of the library's sizes (estimate).
  const std::string channel_blob(120, 'c');
  const std::string schedule_blob(700, 's');
  for (int number = 0; number < 128; ++number) {
    const std::string key = "ch_" + std::to_string(number);
    ASSERT_TRUE(config.setBlob(key.c_str(), channel_blob.data(), channel_blob.size()));
  }
  std::uint64_t longest_us = 0;
  std::uint64_t total_us = 0;
  constexpr int kCommits = 50;
  for (int round = 0; round < kCommits; ++round) {
    const std::string key = "ws_" + std::to_string(round % 8);
    std::string blob = schedule_blob;
    blob[0] = static_cast<char>('a' + round % 26);
    ASSERT_TRUE(config.setBlob(key.c_str(), blob.data(), blob.size()));
    const auto start = Clock::now();
    ASSERT_TRUE(config.commit());
    const auto micros = static_cast<std::uint64_t>(
        std::chrono::duration_cast<std::chrono::microseconds>(Clock::now() - start).count());
    longest_us = std::max(longest_us, micros);
    total_us += micros;
  }
  const auto size = testing::ReadText(config.FilePath()).size();
  std::cout << "config.json " << size << " B, commit max " << longest_us << " us, mean "
            << total_us / kCommits << " us\n";
  RecordProperty("commit_max_us", static_cast<int>(longest_us));
  EXPECT_LE(size, std::size_t{256} * 1024);
  EXPECT_LE(longest_us, 20000U);
}

}  // namespace
}  // namespace gateway
