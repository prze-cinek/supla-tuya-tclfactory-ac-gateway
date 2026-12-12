// SPDX-License-Identifier: MIT
#include "log.h"

#include <syslog.h>

#include <algorithm>
#include <array>
#include <cctype>
#include <chrono>
#include <cstdio>
#include <ctime>
#include <iostream>
#include <mutex>
#include <string>

namespace gateway {
namespace {

std::mutex& LogMutex() {
  static std::mutex mutex;
  return mutex;
}

Level& CurrentLevel() {
  static Level level = Level::kInfo;
  return level;
}

std::string Trim(const std::string& text) {
  const auto first = text.find_first_not_of(" \t\r\n");
  if (first == std::string::npos) {
    return "";
  }
  const auto last = text.find_last_not_of(" \t\r\n");
  return text.substr(first, last - first + 1);
}

}  // namespace

void Redactor::Add(const std::string& value) {
  if (value.size() < kMinLength ||
      std::find(values_.begin(), values_.end(), value) != values_.end()) {
    return;
  }
  values_.push_back(value);
  std::sort(values_.begin(), values_.end(), [](const std::string& left, const std::string& right) {
    return left.size() > right.size();
  });
}

std::string Redactor::Redact(std::string text) const {
  static const std::string kReplacement = "[REDACTED]";
  for (const auto& value : values_) {
    std::size_t position = 0;
    while ((position = text.find(value, position)) != std::string::npos) {
      text.replace(position, value.size(), kReplacement);
      position += kReplacement.size();
    }
  }
  return text;
}

Redactor& GlobalRedactor() {
  static Redactor redactor;
  return redactor;
}

void SetLogLevel(Level level) { CurrentLevel() = level; }

Level GetLogLevel() { return CurrentLevel(); }

Level ParseLevel(const char* name) {
  std::string text = name == nullptr ? "" : name;
  std::transform(text.begin(), text.end(), text.begin(),
                 [](unsigned char letter) { return static_cast<char>(std::toupper(letter)); });
  if (text == "DEBUG") {
    return Level::kDebug;
  }
  if (text == "WARNING") {
    return Level::kWarning;
  }
  if (text == "ERROR") {
    return Level::kError;
  }
  return Level::kInfo;
}

const char* LevelName(Level level) {
  switch (level) {
    case Level::kError:
      return "ERROR";
    case Level::kWarning:
      return "WARNING";
    case Level::kDebug:
      return "DEBUG";
    case Level::kInfo:
      break;
  }
  return "INFO";
}

Level LevelFromPriority(int priority) {
  if (priority <= LOG_ERR) {
    return Level::kError;
  }
  if (priority == LOG_WARNING) {
    return Level::kWarning;
  }
  if (priority <= LOG_INFO) {
    return Level::kInfo;
  }
  return Level::kDebug;
}

std::string UtcTimestamp() {
  const auto now = std::chrono::system_clock::now();
  const auto seconds = std::chrono::system_clock::to_time_t(now);
  const auto millis =
      std::chrono::duration_cast<std::chrono::milliseconds>(now.time_since_epoch()).count() % 1000;
  std::tm parts{};
  gmtime_r(&seconds, &parts);
  std::array<char, 32> date{};
  if (std::strftime(date.data(), date.size(), "%Y-%m-%dT%H:%M:%S", &parts) == 0) {
    return "1970-01-01T00:00:00.000Z";
  }
  std::array<char, 40> result{};
  if (std::snprintf(result.data(), result.size(), "%s.%03dZ", date.data(),
                    static_cast<int>(millis)) < 0) {
    return "1970-01-01T00:00:00.000Z";
  }
  return {result.data()};
}

std::string FormatLine(const std::string& timestamp, Level level, const std::string& module,
                       const std::string& message) {
  return timestamp + " supla " + LevelName(level) + " " + module + " " + Trim(message);
}

void Log(Level level, const std::string& module, const std::string& message) {
  if (static_cast<int>(level) > static_cast<int>(CurrentLevel())) {
    return;
  }
  const std::string line =
      GlobalRedactor().Redact(FormatLine(UtcTimestamp(), level, module, message));
  const std::lock_guard<std::mutex> lock(LogMutex());
  std::cout << line << '\n' << std::flush;
}

bool WarnOnce::First(const std::string& key) {
  if (keys_.count(key) != 0) {
    return false;
  }
  if (keys_.size() >= limit_) {
    if (!full_) {
      full_ = true;
      gateway::Log(Level::kWarning, "log", "warning limit reached; repeated warnings are dropped");
    }
    return false;
  }
  keys_.insert(key);
  return true;
}

void WarnOnce::Log(Level level, const std::string& module, const std::string& key,
                   const std::string& message) {
  if (First(key)) {
    gateway::Log(level, module, message);
  }
}

}  // namespace gateway

extern "C" void supla_vlog(int priority, const char* message) {
  if (message == nullptr) {
    return;
  }
  gateway::Log(gateway::LevelFromPriority(priority), "supla-device", message);
}
