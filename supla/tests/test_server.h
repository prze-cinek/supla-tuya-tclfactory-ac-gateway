// SPDX-License-Identifier: MIT
// A minimal bridge server for the C++ tests: plays the core side of C3.

#ifndef SUPLA_TESTS_TEST_SERVER_H_
#define SUPLA_TESTS_TEST_SERVER_H_

#include <fcntl.h>
#include <poll.h>
#include <sys/socket.h>
#include <sys/un.h>
#include <unistd.h>

#include <algorithm>
#include <array>
#include <cstdlib>
#include <string>
#include <utility>
#include <vector>

namespace gateway::testing {

inline std::string MakeTempDir() {
  std::string pattern = "/tmp/u1-test-XXXXXX";
  std::vector<char> buffer(pattern.begin(), pattern.end());
  buffer.push_back('\0');
  const char* created = mkdtemp(buffer.data());
  return created == nullptr ? std::string("/tmp") : std::string(created);
}

class TestServer {
 public:
  explicit TestServer(std::string path)
      : path_(std::move(path)), listener_(socket(AF_UNIX, SOCK_STREAM | SOCK_NONBLOCK, 0)) {
    unlink(path_.c_str());
    sockaddr_un address{};
    address.sun_family = AF_UNIX;
    std::copy(path_.begin(), path_.end(), static_cast<char*>(address.sun_path));
    // bind() takes the generic sockaddr; the cast is the POSIX way to pass sockaddr_un.
    const auto* generic =
        reinterpret_cast<const sockaddr*>(  // NOLINT(cppcoreguidelines-pro-type-reinterpret-cast)
            &address);
    if (bind(listener_, generic, sizeof(address)) != 0 || listen(listener_, 4) != 0) {
      close(listener_);
      listener_ = -1;
    }
  }
  ~TestServer() {
    CloseClient();
    close(listener_);
    unlink(path_.c_str());
  }
  TestServer(const TestServer&) = delete;
  TestServer& operator=(const TestServer&) = delete;
  TestServer(TestServer&&) = delete;
  TestServer& operator=(TestServer&&) = delete;

  // Accepts a pending connection; returns true when a client is connected.
  bool Accept() {
    if (client_ >= 0) {
      return true;
    }
    client_ = accept4(listener_, nullptr, nullptr, SOCK_NONBLOCK);
    return client_ >= 0;
  }

  void Send(const std::string& data) const {
    if (client_ >= 0) {
      const auto ignored = write(client_, data.data(), data.size());
      static_cast<void>(ignored);
    }
  }

  // Reads what is available and returns the complete lines received so far.
  std::vector<std::string> Lines() {
    std::array<char, 65536> chunk{};
    while (client_ >= 0) {
      const ssize_t count = read(client_, chunk.data(), chunk.size());
      if (count <= 0) {
        break;
      }
      pending_.append(chunk.data(), static_cast<std::size_t>(count));
    }
    std::size_t end = 0;
    while ((end = pending_.find('\n')) != std::string::npos) {
      lines_.push_back(pending_.substr(0, end));
      pending_.erase(0, end + 1);
    }
    return lines_;
  }

  bool Received(const std::string& fragment) {
    const auto lines = Lines();
    return std::any_of(lines.begin(), lines.end(), [&fragment](const std::string& line) {
      return line.find(fragment) != std::string::npos;
    });
  }

  void CloseClient() {
    if (client_ >= 0) {
      close(client_);
      client_ = -1;
    }
    pending_.clear();
    lines_.clear();
  }

 private:
  std::string path_;
  int listener_ = -1;
  int client_ = -1;
  std::string pending_;
  std::vector<std::string> lines_;
};

inline std::string Welcome(double confirm_s = 0.5, double heartbeat_timeout_s = 1) {
  return R"({"v":2,"type":"welcome","session_id":"s1","version":2,"timeouts":{"command_confirm_s":)" +
         std::to_string(confirm_s) + R"(,"heartbeat_interval_s":0.05,"heartbeat_timeout_s":)" +
         std::to_string(heartbeat_timeout_s) +
         "}}"
         "\n";
}

// bedroom has subdevice 3 although it has the second range: the core counts a
// removed device's range too (ADR 0001), and the SUPLA process must use the
// number it is given.
inline std::string Snapshot() {
  return R"({"v":2,"type":"snapshot","devices":[)"
         R"({"device_id":"bedroom","name":"Bedroom","channel_range":{"first":16,"size":16},)"
         R"("subdevice_id":3,)"
         R"("capabilities":{"power":{"access":"writable"},)"
         R"("target_temperature":{"access":"writable","minimum":16,"maximum":31},)"
         R"("current_temperature":{"access":"read_only"},"mode":{"access":"read_only"}},)"
         R"("state":{"power":true,"target_temperature":22,"current_temperature":23.5,"mode":"cool"},)"
         R"("connection_state":"online","state_revision":3},)"
         R"({"device_id":"living-room","name":"Living room","channel_range":{"first":0,"size":16},)"
         R"("subdevice_id":1,)"
         R"("capabilities":{},"state":{"power":false,"target_temperature":24,"mode":"cool"},)"
         R"("connection_state":"offline","state_revision":1}]})"
         "\n";
}

}  // namespace gateway::testing

#endif  // SUPLA_TESTS_TEST_SERVER_H_
