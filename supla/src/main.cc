// SPDX-License-Identifier: MIT
// supla-gateway: the SUPLA process started by `gateway run` (plan Step 21; U6 LC-U6-1).
//
// Order (RD-U6-4, RD-U6-6, SD-U6-2, SD-U6-3): umask 077, StartupGuard, then (unless
// blocked) GatewayConfig with one explicit init() before the platform, the
// channels and begin(). The loop ends on SIGTERM/SIGINT (exit 0) or when the
// application asks for exit code 3 (channel set changed) or 4 (blocked); before
// 0 and 3 the configuration is saved through prepareForShutdown.

#include <sys/stat.h>

#include <chrono>
#include <csignal>
#include <cstdint>
#include <cstdlib>
#include <memory>
#include <optional>
#include <string>
#include <thread>

#include "app.h"
#include "channel_registry.h"
#include "gateway_config.h"
#include "log.h"
#include "startup_guard.h"
#include "state_files.h"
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
  umask(077);
  if (std::signal(SIGTERM, RequestStop) == SIG_ERR || std::signal(SIGINT, RequestStop) == SIG_ERR) {
    gateway::Log(gateway::Level::kError, "main", "signal handlers cannot be installed");
    return gateway::kExitFailure;
  }
  const auto config = gateway::ConfigFromEnvironment([](const char* name) {
    return std::getenv(name);  // NOLINT(concurrency-mt-unsafe): read once, before any thread
  });
  gateway::SetLogLevel(config.level);
  gateway::Log(gateway::Level::kInfo, "main", "supla-gateway starting");

  gateway::FileSystem& files = gateway::DefaultFileSystem();
  const bool cloud_configured = !config.email.empty() && !config.server.empty();
  const gateway::StartupGuard guard(&files, config.data_dir, cloud_configured);
  gateway::ChannelRegistry registry(&files, guard.SuplaDir());
  const gateway::StartupResult startup = guard.Check(&registry);

  std::unique_ptr<gateway::GatewayConfig> supla_config;
  if (startup.outcome != gateway::StartupOutcome::kBlocked) {
    supla_config = std::make_unique<gateway::GatewayConfig>(
        &files, guard.SuplaDir(), startup.identity,
        gateway::ConfigFixedValues{config.email, config.server});
    supla_config->init();  // the one read of config.json, before the library asks
  }
  gateway::SuplaDevicePlatform platform(config.level);
  gateway::AppContext context;
  context.startup = startup;
  context.registry = &registry;
  context.files = &files;
  gateway::GatewayApp app(config, &platform, NowMs(), {}, context);
  while (stop_requested == 0 && !app.ExitCode()) {
    app.Iterate(NowMs());
    std::this_thread::sleep_for(std::chrono::milliseconds(10));
  }
  app.Shutdown();
  const int code = app.ExitCode().value_or(gateway::kExitOk);
  gateway::Log(gateway::Level::kInfo, "main",
               "supla-gateway stopped exit_code=" + std::to_string(code));
  return code;
}
