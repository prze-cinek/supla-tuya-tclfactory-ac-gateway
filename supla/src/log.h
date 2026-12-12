// SPDX-License-Identifier: MIT
// Log lines of the SUPLA process with redaction (SD4, NFR9.2-NFR9.4).
//
// Format of one line, the same as the core process:
//   <UTC time ISO 8601> supla <LEVEL> <module> <message>
// Every value added to the redactor (GUID, AUTHKEY, e-mail) is replaced by
// [REDACTED], also inside longer text. The supla-device library logs through
// supla_vlog(), which this module defines instead of the library's
// linux_log.c, so library lines are redacted too.

#ifndef SUPLA_SRC_LOG_H_
#define SUPLA_SRC_LOG_H_

#include <cstddef>
#include <set>
#include <string>
#include <vector>

namespace gateway {

class Redactor {
 public:
  static constexpr std::size_t kMinLength = 4;

  // Ignores values shorter than kMinLength (they would damage normal text).
  void Add(const std::string& value);
  [[nodiscard]] std::string Redact(std::string text) const;
  [[nodiscard]] std::size_t Size() const { return values_.size(); }
  void Clear() { values_.clear(); }

 private:
  std::vector<std::string> values_;  // longest first
};

enum class Level { kError = 0, kWarning = 1, kInfo = 2, kDebug = 3 };

Redactor& GlobalRedactor();
void SetLogLevel(Level level);
Level GetLogLevel();
// "DEBUG", "INFO", "WARNING", "ERROR" (any case); anything else gives kInfo.
Level ParseLevel(const char* name);
const char* LevelName(Level level);
// Maps a syslog priority used by supla-device to a level.
Level LevelFromPriority(int priority);

std::string UtcTimestamp();
std::string FormatLine(const std::string& timestamp, Level level, const std::string& module,
                       const std::string& message);
// Redacts and writes one line to stdout when the level is enabled.
void Log(Level level, const std::string& module, const std::string& message);

// One log line per key (reason|device|value) for the life of the process; at most
// `limit` keys, then one "warning limit reached" and nothing more (SCD-U6-6).
class WarnOnce {
 public:
  static constexpr std::size_t kDefaultLimit = 1024;

  explicit WarnOnce(std::size_t limit = kDefaultLimit) : limit_(limit) {}
  // True the first time a key is seen (and the limit is not reached).
  bool First(const std::string& key);
  void Log(Level level, const std::string& module, const std::string& key,
           const std::string& message);
  [[nodiscard]] std::size_t Size() const { return keys_.size(); }

 private:
  std::size_t limit_;
  std::set<std::string> keys_;
  bool full_ = false;
};

}  // namespace gateway

extern "C" void supla_vlog(int priority, const char* message);

#endif  // SUPLA_SRC_LOG_H_
