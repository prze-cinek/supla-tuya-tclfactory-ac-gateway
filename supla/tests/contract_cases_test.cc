// SPDX-License-Identifier: MIT
// U5 Step 9 (BR5.6, NFR3.28, NFR4.9): the C++ side of the shared contract cases.
//
// Reads the same files as tests/contract/ in Python (contracts/bridge-cases/*.jsonl)
// and runs every case whose header lists the side "supla":
// - to_supla lines are sent to a real BridgeClient through the test server; the
//   client must stay connected as the case says, send nothing but what
//   expect.client_sends lists (heartbeats aside) and pass on what expect.parsed
//   says through on_message_;
// - to_gateway lines with "origin": "supla" are compared field by field with the
//   message the client builds (hello as sent on connect; heartbeat, command,
//   supla_status and schedule from the message builders);
// - wait_s moves the simulated time, disconnect closes the server side, closed
//   expects the client to have dropped the session; core_event lines and other
//   to_gateway lines belong to the gateway side.
// Every welcome sent here carries the shortened limits of _timeouts.json.

#include <gtest/gtest.h>
#include <unistd.h>

#include <algorithm>
#include <cstddef>
#include <cstdint>
#include <filesystem>
#include <fstream>
#include <nlohmann/json.hpp>
#include <string>
#include <variant>
#include <vector>

#include "bridge_client.h"
#include "test_server.h"

#ifndef GATEWAY_CONTRACT_CASES_DIR
#error "GATEWAY_CONTRACT_CASES_DIR must name contracts/bridge-cases"
#endif

namespace gateway {
namespace {

using nlohmann::json;
using testing::MakeTempDir;
using testing::TestServer;

constexpr std::uint64_t kStepMs = 10;
constexpr int kSettleSteps = 8;
constexpr int kWaitSteps = 300;
constexpr std::uint32_t kReconnectMs = 20;
constexpr std::uint32_t kReconnectMaxMs = 40;
constexpr std::size_t kMinCases = 15;

std::filesystem::path CasesDir() { return {GATEWAY_CONTRACT_CASES_DIR}; }

struct ContractCase {
  std::string name;
  json header;
  std::vector<json> steps;
};

ContractCase LoadCase(const std::string& name) {
  std::ifstream input(CasesDir() / (name + ".jsonl"));
  ContractCase result{name, json::object(), {}};
  std::string line;
  bool first = true;
  while (std::getline(input, line)) {
    if (line.empty()) {
      continue;
    }
    json object = json::parse(line);
    if (first) {
      result.header = std::move(object);
      first = false;
    } else {
      result.steps.push_back(std::move(object));
    }
  }
  return result;
}

bool HasSide(const ContractCase& item, const std::string& side) {
  const auto& sides = item.header.at("sides");
  return std::find(sides.begin(), sides.end(), side) != sides.end();
}

std::vector<std::string> AllCaseNames() {
  std::vector<std::string> names;
  for (const auto& entry : std::filesystem::directory_iterator(CasesDir())) {
    if (entry.path().extension() == ".jsonl") {
      names.push_back(entry.path().stem().string());
    }
  }
  std::sort(names.begin(), names.end());
  return names;
}

std::vector<std::string> SuplaCaseNames() {
  std::vector<std::string> names;
  for (const auto& name : AllCaseNames()) {
    if (HasSide(LoadCase(name), "supla")) {
      names.push_back(name);
    }
  }
  return names;
}

json Timeouts() {
  std::ifstream input(CasesDir() / "_timeouts.json");
  const json data = json::parse(input);
  return {{"command_confirm_s", data.at("command_confirm_s")},
          {"heartbeat_interval_s", data.at("heartbeat_interval_s")},
          {"heartbeat_timeout_s", data.at("heartbeat_timeout_s")}};
}

// A JSON line of exactly `size` bytes, newline included (as in tests/contract/cases.py).
std::string OversizeLine(std::size_t size) {
  const std::string head = R"({"v":2,"type":"heartbeat","pad":")";
  const std::string tail = "\"}\n";
  return head + std::string(size - head.size() - tail.size(), 'x') + tail;
}

std::string Wire(const json& send, const json& timeouts) {
  if (send.contains("message")) {
    json message = send.at("message");
    if (message.value("type", "") == "welcome") {
      message["timeouts"] = timeouts;
    }
    return message.dump() + "\n";
  }
  if (send.contains("raw")) {
    return send.at("raw").get<std::string>() + "\n";
  }
  return OversizeLine(send.at("oversize").get<std::size_t>());
}

// The client builds commands from power, mode, target_temperature and the extra
// functions (fan_speed, swing, features; U6 BR2.5).
HvacState ChangesFromJson(const json& changes) {
  HvacState state;
  if (changes.contains("power")) {
    state.power = changes.at("power").get<bool>();
  }
  if (changes.contains("mode")) {
    state.mode = changes.at("mode").get<std::string>();
  }
  if (changes.contains("target_temperature")) {
    state.target_temperature = changes.at("target_temperature").get<double>();
  }
  auto extra = [](const json& value) -> ExtraValue {
    if (value.is_boolean()) {
      return value.get<bool>();
    }
    if (value.is_number()) {
      return value.get<double>();
    }
    return value.get<std::string>();
  };
  for (const char* name : {"fan_speed", "swing"}) {
    if (changes.contains(name)) {
      state.extras[name] = extra(changes.at(name));
    }
  }
  if (changes.contains("features")) {
    for (const auto& [name, value] : changes.at("features").items()) {
      state.extras["features." + name] = extra(value);
    }
  }
  return state;
}

json BuiltByClient(const json& message) {
  const auto type = message.at("type").get<std::string>();
  std::string line;
  if (type == "heartbeat") {
    line = HeartbeatMessage(message.at("ts").get<std::string>());
  } else if (type == "command") {
    line = CommandMessage(message.at("command_id").get<std::string>(),
                          message.at("device_id").get<std::string>(),
                          ChangesFromJson(message.at("changes")));
  } else if (type == "supla_status") {
    line = SuplaStatusMessage(message.at("cloud_connection").get<std::string>(),
                              message.at("registration").get<std::string>(),
                              message.value("last_error", ""));
  } else if (type == "schedule") {
    ScheduleView schedule;
    schedule.enabled = message.at("enabled").get<bool>();
    for (const auto& item : message.at("programs")) {
      ScheduleProgramView program;
      program.id = item.at("id").get<int>();
      program.mode = item.at("mode").get<std::string>();
      if (!item.at("heat").is_null()) {
        program.heat = item.at("heat").get<double>();
      }
      if (!item.at("cool").is_null()) {
        program.cool = item.at("cool").get<double>();
      }
      schedule.programs.push_back(program);
    }
    schedule.days = message.at("days").get<std::vector<std::string>>();
    line = ScheduleMessage(message.at("device_id").get<std::string>(), schedule);
  } else if (type == "room_reading") {
    RoomReading reading;
    reading.access = message.at("access").get<std::string>();
    if (!message.at("temperature").is_null()) {
      reading.temperature = message.at("temperature").get<double>();
      reading.age_s = message.at("age_s").get<std::uint32_t>();
    }
    line = RoomReadingMessage(message.at("device_id").get<std::string>(), reading);
  } else if (type == "check_update") {
    line = CheckUpdateMessage();
  } else {
    line = HelloMessage();
  }
  return json::parse(line);
}

json ExtraJson(const ExtraValue& value) {
  if (const auto* flag = std::get_if<bool>(&value)) {
    return *flag;
  }
  if (const auto* number = std::get_if<double>(&value)) {
    return *number;
  }
  return std::get<std::string>(value);
}

void PutState(json* view, const HvacState& state) {
  if (state.power) {
    (*view)["power"] = *state.power;
  }
  if (state.mode) {
    (*view)["mode"] = *state.mode;
  }
  if (state.target_temperature) {
    (*view)["target_temperature"] = *state.target_temperature;
  }
  if (state.current_temperature) {
    (*view)["current_temperature"] = *state.current_temperature;
  }
  const std::string prefix = "features.";
  for (const auto& [function, value] : state.extras) {
    if (function.rfind(prefix, 0) == 0) {
      (*view)["features"][function.substr(prefix.size())] = ExtraJson(value);
    } else {
      (*view)[function] = ExtraJson(value);
    }
  }
}

void PutDevice(json* view, const DeviceEntry& device) {
  (*view)["device_id"] = device.device_id;
  (*view)["name"] = device.name;
  (*view)["subdevice_id"] = device.subdevice_id;
  (*view)["channel_first"] = device.first_channel;
  (*view)["range_size"] = device.range_size;
  (*view)["connection_state"] = device.connection_state;
  (*view)["state_revision"] = device.state_revision;
  json extras = json::array();
  for (const auto& extra : device.extra_channels) {
    json item = {{"function", extra.function},
                 {"kind", extra.kind},
                 {"offset", extra.offset},
                 {"active", extra.active},
                 {"access", extra.access}};
    if (!extra.values.empty()) {
      item["values"] = extra.values;
    }
    extras.push_back(item);
  }
  (*view)["extra_channels"] = extras;
  PutState(view, device.state);
}

// What the client passed on, in the keys of expect.parsed (tests/contract/cases.py).
json View(const BridgeMessage& message) {
  json view = {{"type", message.raw_type}};
  switch (message.type) {
    case MessageType::kWelcome:
      view["session_id"] = message.session_id;
      view["command_confirm_s"] = message.command_confirm_s;
      view["heartbeat_interval_s"] = message.heartbeat_interval_s;
      view["heartbeat_timeout_s"] = message.heartbeat_timeout_s;
      view["gateway_version"] = message.gateway_version;
      view["update_check"] = message.update_check;
      break;
    case MessageType::kSnapshot:
    case MessageType::kDeviceAdded:
      view["devices"] = message.devices.size();
      if (!message.devices.empty()) {
        PutDevice(&view, message.devices.front());
      }
      break;
    case MessageType::kRoomSensors:
      view["sensors"] = json::array();
      for (const auto& sensor : message.room_sensors) {
        view["sensors"].push_back({{"device_id", sensor.device_id},
                                   {"channel_id", sensor.channel_id},
                                   {"via", sensor.through_server ? "server" : "lan"}});
      }
      break;
    case MessageType::kDeviceRemoved:
      view["device_id"] = message.device_id;
      view["reserved"] = message.reserved;
      break;
    case MessageType::kStateUpdate:
      view["device_id"] = message.device_id;
      view["connection_state"] = message.connection_state;
      view["state_revision"] = message.state_revision;
      view["has_state"] = message.has_state;
      PutState(&view, message.state);
      break;
    case MessageType::kCommandResult:
      view["command_id"] = message.command_id;
      view["status"] = message.status;
      view["has_state"] = message.has_state;
      PutState(&view, message.state);
      break;
    case MessageType::kUpdateInfo:
      view["update_result"] = message.update_result;
      if (!message.version.empty()) {
        view["version"] = message.version;
        view["url"] = message.url;
      }
      break;
    case MessageType::kError:
      view["code"] = message.code;
      break;
    default:
      break;
  }
  return view;
}

// True when the object `actual` has every top-level field of `expected` with an equal value.
bool FieldsMatch(const json& expected, const json& actual) {
  if (!expected.is_object() || !actual.is_object()) {
    return expected == actual;
  }
  const auto items = expected.items();
  return std::all_of(items.begin(), items.end(), [&actual](const auto& item) {
    return actual.contains(item.key()) && actual.at(item.key()) == item.value();
  });
}

// A list of messages compared item by item with FieldsMatch; the lengths must be equal.
bool ListMatches(const json& expected, const std::vector<json>& actual) {
  if (!expected.is_array() || expected.size() != actual.size()) {
    return false;
  }
  for (std::size_t index = 0; index < actual.size(); ++index) {
    if (!FieldsMatch(expected.at(index), actual.at(index))) {
      return false;
    }
  }
  return true;
}

bool IsHeartbeat(const std::string& line) {
  const json message = json::parse(line, nullptr, false);
  return message.is_object() && message.value("type", "") == "heartbeat";
}

// One BridgeClient against the test server, driven with simulated time.
class Runner {
 public:
  Runner()
      : path_(MakeTempDir() + "/bridge.sock"),
        timeouts_(Timeouts()),
        server_(path_),
        client_(
            path_, [this](const BridgeMessage& message) { received_.push_back(message); },
            [](bool) {}, BridgeClientOptions{kReconnectMs, kReconnectMaxMs}) {}

  void Run(const ContractCase& item) {
    for (std::size_t index = 0; index < item.steps.size(); ++index) {
      SCOPED_TRACE(item.name + " line " + std::to_string(index + 2));
      RunStep(item.steps.at(index));
      if (::testing::Test::HasFatalFailure()) {
        return;
      }
    }
  }

 private:
  void Step() {
    now_ += kStepMs;
    client_.Iterate(now_);
    server_.Accept();
    usleep(1000);
  }

  template <typename Done>
  bool RunUntil(Done done, int steps = kWaitSteps) {
    for (int step = 0; step < steps; ++step) {
      Step();
      if (done()) {
        return true;
      }
    }
    return false;
  }

  void RunStep(const json& step) {
    if (step.contains("wait_s")) {
      const auto steps = static_cast<int>(step.at("wait_s").get<double>() * 1000 / kStepMs);
      for (int count = 0; count < steps; ++count) {
        Step();
      }
    } else if (step.contains("disconnect")) {
      server_.CloseClient();
      hello_line_.clear();
      ASSERT_TRUE(RunUntil([this] { return !client_.Connected(); }));
    } else if (step.contains("closed")) {
      ASSERT_TRUE(RunUntil([this] { return !client_.Connected(); }))
          << "the client kept a session without heartbeats";
      server_.CloseClient();
      hello_line_.clear();
    } else if (step.value("dir", "") == "to_supla") {
      ToSupla(step);
    } else if (step.value("dir", "") == "to_gateway" && step.value("origin", "") == "supla") {
      FromSupla(step);
    }
  }

  // Waits for the hello the client sends after connecting; the server's line count after it.
  void WaitHello() {
    if (!hello_line_.empty()) {
      return;
    }
    ASSERT_TRUE(RunUntil([this] {
      const auto lines = server_.Lines();
      const auto found = std::find_if(lines.begin(), lines.end(), [](const std::string& line) {
        return line.find(R"("type":"hello")") != std::string::npos;
      });
      if (found == lines.end()) {
        return false;
      }
      hello_line_ = *found;
      return true;
    })) << "the client sent no hello";
  }

  void FromSupla(const json& step) {
    const json& expected = step.at("send").at("message");
    json built;
    if (expected.at("type") == "hello") {
      WaitHello();
      ASSERT_FALSE(hello_line_.empty());
      built = json::parse(hello_line_);
    } else {
      built = BuiltByClient(expected);
    }
    for (const auto& field : step.at("fields")) {
      const auto key = field.get<std::string>();
      EXPECT_EQ(built.value(key, json()), expected.at(key)) << "field " << key;
    }
  }

  void ToSupla(const json& step) {
    WaitHello();
    const std::size_t lines_before = server_.Lines().size();
    const std::size_t received_before = received_.size();
    const json& send = step.at("send");
    server_.Send(Wire(send, timeouts_));
    if (send.contains("message")) {
      ASSERT_TRUE(RunUntil([this, received_before] { return received_.size() > received_before; }))
          << "the client passed nothing on";
    }
    for (int count = 0; count < kSettleSteps; ++count) {
      Step();
    }
    CheckExpect(step.value("expect", json::object()), lines_before, received_before);
  }

  void CheckExpect(const json& expect, std::size_t lines_before, std::size_t received_before) {
    if (expect.contains("connected")) {
      EXPECT_EQ(client_.Connected(), expect.at("connected").get<bool>());
    }
    if (expect.contains("client_sends")) {
      CheckClientSends(expect.at("client_sends"), lines_before);
    }
    if (expect.contains("parsed")) {
      CheckParsed(expect.at("parsed"), received_before);
    }
  }

  void CheckClientSends(const json& expected, std::size_t lines_before) {
    const auto lines = server_.Lines();
    std::vector<json> sent;
    for (std::size_t index = lines_before; index < lines.size(); ++index) {
      if (!IsHeartbeat(lines.at(index))) {
        sent.push_back(json::parse(lines.at(index), nullptr, false));
      }
    }
    EXPECT_TRUE(ListMatches(expected, sent)) << json(sent).dump();
  }

  void CheckParsed(const json& expected, std::size_t received_before) {
    ASSERT_GT(received_.size(), received_before);
    const json view = View(received_.back());
    EXPECT_TRUE(FieldsMatch(expected, view)) << view.dump();
  }

  std::string path_;
  json timeouts_;
  TestServer server_;
  std::vector<BridgeMessage> received_;
  BridgeClient client_;
  std::string hello_line_;
  std::uint64_t now_ = 1000;
};

class ContractCaseTest : public ::testing::TestWithParam<std::string> {};

TEST_P(ContractCaseTest, SuplaSide) {
  const ContractCase item = LoadCase(GetParam());
  ASSERT_FALSE(item.steps.empty());
  Runner runner;
  runner.Run(item);
}

INSTANTIATE_TEST_SUITE_P(Cases, ContractCaseTest, ::testing::ValuesIn(SuplaCaseNames()),
                         [](const ::testing::TestParamInfo<std::string>& info) {
                           return info.param;
                         });

// NFR4.7: at least 15 files, six of them for both sides, each with a supla step.
TEST(ContractCaseFiles, DeclareSidesAndCoverBothSides) {
  const auto names = AllCaseNames();
  EXPECT_GE(names.size(), kMinCases);
  int both = 0;
  for (const auto& name : names) {
    const ContractCase item = LoadCase(name);
    if (HasSide(item, "gateway") && HasSide(item, "supla")) {
      ++both;
    }
    if (HasSide(item, "supla")) {
      EXPECT_TRUE(std::any_of(item.steps.begin(), item.steps.end(), [](const json& step) {
        return step.value("dir", "") == "to_supla";
      })) << name;
    }
  }
  EXPECT_GE(both, 6);
}

// NFR3.28: the cases with a line over 64 KiB and with broken JSON run on this side.
TEST(ContractCaseFiles, FrameErrorsAreCoveredOnTheSuplaSide) {
  bool oversize = false;
  bool broken = false;
  for (const auto& name : SuplaCaseNames()) {
    for (const auto& step : LoadCase(name).steps) {
      if (step.value("dir", "") != "to_supla") {
        continue;
      }
      const json& send = step.at("send");
      oversize = oversize || (send.contains("oversize") &&
                              send.at("oversize").get<std::size_t>() > kMaxLineBytes);
      broken =
          broken || (send.contains("raw") &&
                     json::parse(send.at("raw").get<std::string>(), nullptr, false).is_discarded());
    }
  }
  EXPECT_TRUE(oversize);
  EXPECT_TRUE(broken);
  EXPECT_EQ(OversizeLine(70000).size(), 70000U);
}

// The devices a snapshot or device_added sends to this side (empty for other messages).
json DevicesOf(const json& message) {
  const auto type = message.value("type", "");
  if (type == "snapshot") {
    return message.at("devices");
  }
  json devices = json::array();
  if (type == "device_added") {
    devices.push_back(message.at("device"));
  }
  return devices;
}

// U6 BR6.1, NFR4.11: a snapshot or device_added with extra_channels sent to this
// side states what the client must read from them; a new case without it fails.
TEST(ContractCaseFiles, ExtraChannelsHaveSuplaSideExpectations) {
  int checked = 0;
  for (const auto& name : SuplaCaseNames()) {
    for (const auto& step : LoadCase(name).steps) {
      if (step.value("dir", "") != "to_supla" || !step.at("send").contains("message")) {
        continue;
      }
      const json devices = DevicesOf(step.at("send").at("message"));
      if (devices.empty() || devices.at(0).value("extra_channels", json::array()).empty()) {
        continue;
      }
      ++checked;
      const json parsed = step.value("expect", json::object()).value("parsed", json::object());
      EXPECT_TRUE(parsed.contains("extra_channels")) << name;
    }
  }
  EXPECT_GE(checked, 3);
}

}  // namespace
}  // namespace gateway
