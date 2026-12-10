// SPDX-License-Identifier: MIT
// supla-gateway: the SUPLA process started by `gateway run` (plan Step 21).

#include <chrono>
#include <csignal>
#include <cstdint>
#include <cstdlib>
#include <thread>

#include "app.h"
#include "log.h"
#include "supla_platform.h"

namespace {

// Set by the signal handler; a signal handler can only reach a global flag.
// NOLINTNEXTLINE(cppcoreguidelines-avoid-non-const-global-variables)
volatile std::sig_atomic_t stop_requested = 0;

void RequestStop(int /*signal*/) { stop_requested = 1; }

std::uint64_t NowMs() {
  return static_cast<std::uint64_t>(std::chrono::duration_cast<std::chrono::milliseconds>(
                                        std::chrono::steady_clock::now().time_since_epoch())
                                        .count());
}

}  // namespace

int main() {
  if (std::signal(SIGTERM, RequestStop) == SIG_ERR || std::signal(SIGINT, RequestStop) == SIG_ERR) {
    gateway::Log(gateway::Level::kError, "main", "signal handlers cannot be installed");
    return 1;
  }
  const auto config = gateway::ConfigFromEnvironment([](const char* name) {
    return std::getenv(name);  // NOLINT(concurrency-mt-unsafe): read once, before any thread
  });
  gateway::SetLogLevel(config.level);
  gateway::Log(gateway::Level::kInfo, "main", "supla-gateway starting");
  gateway::SuplaDevicePlatform platform(config.level);
  gateway::GatewayApp app(config, &platform, NowMs());
  while (stop_requested == 0) {
    app.Iterate(NowMs());
    std::this_thread::sleep_for(std::chrono::milliseconds(10));
  }
  app.Stop();
  gateway::Log(gateway::Level::kInfo, "main", "supla-gateway stopped");
  return 0;
}
