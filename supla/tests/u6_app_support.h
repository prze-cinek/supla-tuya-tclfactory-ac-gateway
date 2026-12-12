// SPDX-License-Identifier: MIT
// Bridge messages and start-up helpers of the U6 GatewayApp tests.

#ifndef SUPLA_TESTS_U6_APP_SUPPORT_H_
#define SUPLA_TESTS_U6_APP_SUPPORT_H_

#include <string>
#include <vector>

#include "app.h"
#include "channel_registry.h"
#include "fake_platform.h"
#include "startup_guard.h"
#include "state_files.h"

namespace gateway::testing {

// One device entry of C3 v2 (device ids test-ac-*, never real ones).
inline std::string DeviceJson(const std::string& id, int first, int size, int subdevice,
                              const std::string& capabilities, const std::string& extras,
                              const std::string& state, const std::string& connection = "online") {
  return R"({"device_id":")" + id + R"(","name":"Room )" + id + R"(","channel_range":{"first":)" +
         std::to_string(first) + R"(,"size":)" + std::to_string(size) + R"(},"subdevice_id":)" +
         std::to_string(subdevice) + R"(,"capabilities":{)" + capabilities +
         R"(},"extra_channels":[)" + extras + R"(],"state":{)" + state +
         R"(},"connection_state":")" + connection + R"(","state_revision":1})";
}

inline std::string SnapshotOf(const std::vector<std::string>& devices) {
  std::string joined;
  for (const auto& device : devices) {
    joined += (joined.empty() ? "" : ",") + device;
  }
  return R"({"v":2,"type":"snapshot","devices":[)" + joined + "]}\n";
}

inline std::string DeviceAdded(const std::string& device) {
  return R"({"v":2,"type":"device_added","device":)" + device + "}\n";
}

inline std::string StateUpdate(const std::string& id, const std::string& state,
                               const std::string& connection = "online") {
  return R"({"v":2,"type":"state_update","device_id":")" + id + R"(","state":{)" + state +
         R"(},"connection_state":")" + connection + R"(","state_revision":9})" + "\n";
}

inline std::string Result(const std::string& command_id, const std::string& status,
                          const std::string& state = "") {
  std::string line = R"({"v":2,"type":"command_result","command_id":")" + command_id +
                     R"(","status":")" + status + R"(")";
  if (!state.empty()) {
    line += R"(,"state":{)" + state + "}";
  }
  return line + "}\n";
}

constexpr const char* kFullCapabilities =
    R"("power":{"access":"writable","type":"boolean"},)"
    R"("mode":{"access":"writable","type":"enum","values":["cool","heat"]},)"
    R"("target_temperature":{"access":"writable","type":"integer","minimum":16,"maximum":31,"step":1},)"
    R"("fan_speed":{"access":"writable","type":"enum","values":["low","mid","high"]},)"
    R"("features.fresh":{"access":"read_only","type":"boolean"},)"
    R"("features.humidity_current":{"access":"read_only","type":"integer"})";

constexpr const char* kFullExtras =
    R"({"function":"fan_speed","kind":"level","offset":2,"active":true,"access":"writable",)"
    R"("values":["low","mid","high"]},)"
    R"({"function":"features.fresh","kind":"switch","offset":3,"active":true,"access":"read_only"},)"
    R"({"function":"features.humidity_current","kind":"measurement","offset":4,"active":true,)"
    R"("access":"read_only"},)"
    R"({"function":"features.power_usage","kind":"measurement","offset":5,"active":true,)"
    R"("access":"read_only"})";

constexpr const char* kFullState =
    R"("power":true,"mode":"cool","target_temperature":22,"fan_speed":"low",)"
    R"("features":{"fresh":true,"humidity_current":40})";

// test-ac-a with every kind of extra channel, test-ac-b with an inactive switch,
// test-ac-c offline with a range of two channels (T1, T2, T8).
inline std::string ThreeDevices() {
  return SnapshotOf(
      {DeviceJson("test-ac-a", 0, 16, 1, kFullCapabilities, kFullExtras, kFullState),
       DeviceJson("test-ac-b", 16, 16, 2,
                  R"("power":{"access":"writable"},"features.quiet":{"access":"writable"})",
                  R"({"function":"features.quiet","kind":"switch","offset":2,"active":false,)"
                  R"("access":"writable"})",
                  R"("power":false,"mode":"cool","target_temperature":24)"),
       DeviceJson("test-ac-c", 32, 2, 3, "", "", R"("power":false)", "offline")});
}

// A StartupGuard result on the harness data directory (identity created on first use).
inline StartupResult GuardResult(const std::string& data_dir, ChannelRegistry* registry) {
  return StartupGuard(&DefaultFileSystem(), data_dir).Check(registry);
}

inline int CountLines(TestServer* server, const std::string& fragment) {
  int count = 0;
  for (const auto& line : server->Lines()) {
    if (line.find(fragment) != std::string::npos) {
      ++count;
    }
  }
  return count;
}

}  // namespace gateway::testing

#endif  // SUPLA_TESTS_U6_APP_SUPPORT_H_
