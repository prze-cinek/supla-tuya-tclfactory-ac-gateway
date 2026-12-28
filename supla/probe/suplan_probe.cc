// SPDX-License-Identifier: MIT
// suplan-probe: a separate test device for SupLAN (docs/next-steps/suplan-and-room-sensor.md).
//
// It is not part of the gateway and not in the image. It registers in SUPLA as
// its own device, with its own identity in PROBE_DATA_DIR, so the channels of the
// gateway are never touched. Channel 0 is a thermometer.
//   reader  asks to read the thermometer PROBE_CHANNEL_ID, prints every change of
//           the permission and of the value, and shows the value on its channel 0
//   source  a thermometer with a made-up, slowly changing temperature that other
//           devices may read, for a test without a second SupLAN device
//
// Environment: SUPLA_EMAIL, SUPLA_SERVER, PROBE_DATA_DIR, PROBE_ROLE (reader or
// source), PROBE_CHANNEL_ID, PROBE_VIA (lan: directly in the home network; server:
// through SUPLA Server), PROBE_UDP_PORT (2016), PROBE_SECONDS (0: until Ctrl+C).
// The output is Polish: the probe is a tool of the author.

#include <SuplaDevice.h>
#include <linux_network.h>
#include <supla/channels/remote_channel.h>
#include <supla/channels/server_remote_channel.h>
#include <supla/sensor/virtual_thermometer.h>
#include <supla/time.h>
#include <sys/stat.h>
#include <syslog.h>

#include <array>
#include <chrono>
#include <cmath>
#include <csignal>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <memory>
#include <optional>
#include <string>
#include <thread>

#include "app.h"
#include "gateway_config.h"
#include "identity_store.h"
#include "log.h"
#include "state_files.h"
#include "suplan_stack.h"

namespace {

constexpr const char* kModule = "probe";
constexpr std::uint32_t kReportEveryS = 60;

// Set by the signal handler; a signal handler can only reach a global flag.
// NOLINTNEXTLINE(cppcoreguidelines-avoid-non-const-global-variables)
volatile std::sig_atomic_t stop_requested = 0;

void RequestStop(int /*signal*/) { stop_requested = 1; }

std::string Setting(const char* name) {
  const char* text = std::getenv(name);  // NOLINT(concurrency-mt-unsafe): before any thread
  return text == nullptr ? "" : text;
}

// A whole number from 1 to max; nothing for any other text.
std::optional<std::uint32_t> Number(const std::string& text, std::uint32_t max) {
  constexpr std::size_t kMaxDigits = 10;
  if (text.empty() || text.size() > kMaxDigits ||
      text.find_first_not_of("0123456789") != std::string::npos) {
    return std::nullopt;
  }
  const std::uint64_t value = std::stoull(text);
  if (value == 0 || value > max) {
    return std::nullopt;
  }
  return static_cast<std::uint32_t>(value);
}

std::uint16_t UdpPort() {
  return static_cast<std::uint16_t>(
      Number(Setting("PROBE_UDP_PORT"), UINT16_MAX).value_or(gateway::kSupLanUdpPort));
}

void Say(const std::string& text) { gateway::Log(gateway::Level::kInfo, kModule, text); }
void Complain(const std::string& text) { gateway::Log(gateway::Level::kError, kModule, text); }

void SaySocket(gateway::SupLanSocket socket, int interfaces) {
  const std::string port = std::to_string(UdpPort());
  if (socket == gateway::SupLanSocket::kReady) {
    Say("sieć lokalna gotowa: UDP " + port + ", interfejsy: " + std::to_string(interfaces));
  } else if (socket == gateway::SupLanSocket::kPortBusy) {
    Complain("nie można otworzyć portu UDP " + port);
  } else {
    Complain("żaden interfejs sieci nie przyjął multicastu");
  }
}

std::string Describe(Supla::ChannelAccessStatus status) {
  using Status = Supla::ChannelAccessStatus;
  switch (status) {
    case Status::PENDING_APPROVAL:
      return "czeka na zgodę: zatwierdź ją w SUPLA Cloud";
    case Status::REJECTED:
      return "zgoda odrzucona w SUPLA Cloud";
    case Status::PROVISIONING:
      return "zgoda jest, serwer rozsyła klucze";
    case Status::AUTHORIZED:
      return "zgoda działa";
    case Status::IDENTITY_UNRESOLVED:
      return "czeka na serwer SUPLA";
    case Status::INVALID:
      return "nieprawidłowy numer kanału";
    case Status::LOCAL_CHANNEL:
      return "to kanał samego programu próbnego";
    case Status::RESOURCE_LIMIT:
      break;
  }
  return "brak miejsca na kolejny zdalny kanał";
}

std::string DescribeConnection(int code) {
  const gateway::CloudStatus status = gateway::StatusFromCode(code);
  if (status.registration == "registered") {
    return "połączono, urządzenie zarejestrowane";
  }
  if (status.registration == "rejected_registration_disabled") {
    return "odmowa: włącz w SUPLA Cloud dodawanie nowych urządzeń";
  }
  if (gateway::IsRejected(status)) {
    return "odmowa: urządzenie usunięte z konta albo zły e-mail";
  }
  if (status.registration == "pending") {
    return status.cloud_connection == "connecting" ? "łączenie" : "brak połączenia";
  }
  return "błąd: " + status.last_error;
}

void SayConnection() {
  static std::string last;
  const std::string now = DescribeConnection(SuplaDevice.getCurrentStatus());
  if (now != last) {
    last = now;
    Say("SUPLA: " + now);
  }
}

std::string Degrees(double value) {
  std::array<char, 32> text{};
  if (std::snprintf(text.data(), text.size(), "%.2f °C", value) < 0) {
    return "?";
  }
  return text.data();
}

class Reader {
 public:
  Reader(std::uint32_t channel_id, bool through_server) {
    if (through_server) {
      remote_ = std::make_unique<Supla::ServerRemoteChannel>(channel_id);
    } else {
      remote_ = std::make_unique<Supla::RemoteChannel>(channel_id, Supla::READ);
    }
  }

  // Says what changed; the value also once a minute. The value or NaN.
  double Check(std::uint32_t second) {
    const auto status = remote_->accessStatus();
    if (!status_ || *status_ != status) {
      status_ = status;
      Say("uprawnienie: " + Describe(status));
    }
    const auto state = remote_->state();
    double value = NAN;
    if (state.availableFor(Supla::ChannelCapability::Temperature)) {
      value = state.getValueDouble();
    }
    const bool usable = std::isfinite(value);
    const bool changed = usable != std::isfinite(value_) || (usable && value != value_);
    if (changed || second >= next_report_s_) {
      next_report_s_ = second + kReportEveryS;
      if (usable) {
        const std::uint32_t age_s = (millis() - state.receivedMs()) / 1000;
        Say("odczyt: " + Degrees(value) + ", sprzed " + std::to_string(age_s) + " s, ważny " +
            std::to_string(state.validityTimeSec()) + " s");
      } else {
        Say("brak odczytu");
      }
    }
    value_ = value;
    return usable ? value : TEMPERATURE_NOT_AVAILABLE;
  }

 private:
  std::unique_ptr<Supla::ChannelHandle> remote_;
  std::optional<Supla::ChannelAccessStatus> status_;
  double value_ = NAN;
  std::uint32_t next_report_s_ = 0;
};

// 20.0 to 22.0 and back in 0.1 steps, one step in 10 seconds.
double MadeUpTemperature(std::uint32_t second) {
  constexpr std::uint32_t kSteps = 20;
  const std::uint32_t step = (second / 10) % (2 * kSteps);
  return 20.0 + 0.1 * (step <= kSteps ? step : 2 * kSteps - step);
}

int Run() {
  const std::string email = Setting("SUPLA_EMAIL");
  const std::string server = Setting("SUPLA_SERVER");
  const std::string directory = Setting("PROBE_DATA_DIR");
  const bool source = Setting("PROBE_ROLE") == "source";
  const auto channel_id = Number(Setting("PROBE_CHANNEL_ID"), UINT32_MAX);
  gateway::GlobalRedactor().Add(email);
  if (email.empty() || server.empty() || directory.empty()) {
    Complain("brakuje SUPLA_EMAIL, SUPLA_SERVER albo PROBE_DATA_DIR");
    return gateway::kExitFailure;
  }
  if (!source && !channel_id) {
    Complain("podaj numer kanału termometru z SUPLA Cloud (CHANNEL=...)");
    return gateway::kExitFailure;
  }
  const auto identity = gateway::IdentityStore(directory).LoadOrCreate();
  if (!gateway::IsUsable(identity)) {
    Complain("tożsamość programu próbnego: " + identity.message);
    return gateway::kExitFailure;
  }
  gateway::RedactIdentity(identity.identity);
  gateway::GatewayConfig config(&gateway::DefaultFileSystem(), directory + "/supla",
                                identity.identity, {email, server});
  config.init();

  SuplaDevice.setLogLevel(LOG_INFO);
  SuplaDevice.setProtoVerboseLog(false);
  SuplaDevice.setName(source ? "SupLAN probe: source" : "SupLAN probe: reader");
  const Supla::LinuxNetwork network;
  Supla::Sensor::VirtualThermometer thermometer;
  thermometer.setInitialCaption(source ? "SupLAN probe: made-up" : "SupLAN probe: copy");
  std::unique_ptr<Reader> reader;
  if (!source) {
    const bool through_server = Setting("PROBE_VIA") == "server";
    Say(std::string("droga odczytu: ") + (through_server ? "przez serwer SUPLA" : "sieć lokalna"));
    reader = std::make_unique<Reader>(*channel_id, through_server);
  }
  std::array<char, gateway::kIdentityBytes> guid{};
  std::array<char, gateway::kIdentityBytes> authkey{};
  std::memcpy(guid.data(), identity.identity.guid.data(), guid.size());
  std::memcpy(authkey.data(), identity.identity.authkey.data(), authkey.size());
  if (!gateway::EnableSupLan(UdpPort(), SaySocket) ||
      !SuplaDevice.begin(guid.data(), server.c_str(), email.c_str(), authkey.data(),
                         SUPLA_SUPLAN_MIN_PROTO_VERSION)) {
    Complain("SupLAN nie wystartował");
    return gateway::kExitFailure;
  }

  const auto limit_s = Number(Setting("PROBE_SECONDS"), UINT32_MAX);
  const auto start = std::chrono::steady_clock::now();
  std::optional<std::uint32_t> last_second;
  while (stop_requested == 0) {
    SuplaDevice.iterate();
    const auto second = static_cast<std::uint32_t>(
        std::chrono::duration_cast<std::chrono::seconds>(std::chrono::steady_clock::now() - start)
            .count());
    if (last_second != second) {
      last_second = second;
      SayConnection();
      thermometer.setValue(reader ? reader->Check(second) : MadeUpTemperature(second));
      if (limit_s && second >= *limit_s) {
        break;
      }
    }
    std::this_thread::sleep_for(std::chrono::milliseconds(10));
  }
  Say("koniec próby");
  const bool saved = SuplaDevice.prepareForShutdown();
  // While the thermometer and the network still exist: the stack uses them.
  gateway::ReleaseSupLan();
  return saved ? gateway::kExitOk : gateway::kExitFailure;
}

}  // namespace

int main() {
  umask(077);
  if (std::signal(SIGTERM, RequestStop) == SIG_ERR || std::signal(SIGINT, RequestStop) == SIG_ERR) {
    return gateway::kExitFailure;
  }
  return Run();
}
