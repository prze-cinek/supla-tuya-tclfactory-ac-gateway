// SPDX-License-Identifier: MIT
// ChannelRegistry: every channel the gateway ever reported to SUPLA Cloud
// (ENT-U6-9; U6 BR1.6, BR1.7, BR5.6, BR5.7; RD-U6-7).
//
// <data dir>/supla/channels-registered.json (0600, written atomically):
//   {"format": 1, "channels": [{"number", "type", "function", "subdevice_id"}, ...]}
// Channels never disappear from a registration, so at start every registry entry
// without a channel in the snapshot plan becomes an offline placeholder with the same
// type and function. A plan channel on a registry number with another type,
// function or SubDeviceId is a channel_conflict: the registry entry stays (offline), the new
// channel is not created. A missing file is an empty registry (an installation from U1); any other
// read or format problem is kCorrupt, the file is never overwritten and the start stops with exit
// code 4 (StartupGuard).

#ifndef SUPLA_SRC_CHANNEL_REGISTRY_H_
#define SUPLA_SRC_CHANNEL_REGISTRY_H_

#include <cstdint>
#include <string>
#include <vector>

#include "state_files.h"

namespace gateway {

struct RegisteredChannel {
  int number = 0;             // 0..127 (SUPLA_CHANNELMAXCOUNT 128)
  std::int32_t type = 0;      // SUPLA_CHANNELTYPE_*
  std::int32_t function = 0;  // SUPLA_CHANNELFNC_*
  int subdevice_id = 0;       // 1..255
};

bool operator==(const RegisteredChannel& left, const RegisteredChannel& right);
bool operator!=(const RegisteredChannel& left, const RegisteredChannel& right);

enum class RegistryStatus { kLoaded, kAbsent, kCorrupt };

struct RegistryLoad {
  RegistryStatus status = RegistryStatus::kCorrupt;
  std::string message;  // file name and reason, no values
};

// Result of matching the channel plan from the snapshot with the registry.
struct RegistryMerge {
  std::vector<RegisteredChannel> create;        // plan channels, created as usual
  std::vector<RegisteredChannel> placeholders;  // registry entries, created offline
  std::vector<int> conflicts;                   // numbers with channel_conflict
};

// A device that came back in device_added (BR5.7).
struct RegistryAddition {
  std::vector<int> pinned;     // same number, type and function as a registry entry
  std::vector<int> conflicts;  // registry number with another type, function or subdevice
  bool needs_restart = false;  // a number the registry does not know (BR1.3)
};

enum class RecordOutcome { kUnchanged, kWritten, kFailed };

class ChannelRegistry {
 public:
  static constexpr int kFormat = 1;
  static constexpr int kMaxChannelNumber = 127;
  static constexpr int kMaxSubdeviceId = 255;

  ChannelRegistry(FileSystem* files, const std::string& supla_dir);

  RegistryLoad Load();
  [[nodiscard]] const std::vector<RegisteredChannel>& Channels() const { return channels_; }
  [[nodiscard]] const std::string& Path() const { return path_; }

  // Logs one error "channel_conflict" per conflicting number.
  [[nodiscard]] RegistryMerge Merge(const std::vector<RegisteredChannel>& plan) const;
  [[nodiscard]] RegistryAddition MatchAddition(
      const std::vector<RegisteredChannel>& device_channels) const;
  // After a successful registration: adds the channels the registry does not know
  // and writes the file only when something changed (or an earlier write failed).
  // Refused (kFailed, nothing written) after a kCorrupt load.
  RecordOutcome Record(const std::vector<RegisteredChannel>& registered);

 private:
  [[nodiscard]] const RegisteredChannel* Find(int number) const;
  [[nodiscard]] std::string Serialize() const;

  FileSystem* files_;
  std::string path_;
  std::vector<RegisteredChannel> channels_;  // ordered by number
  bool corrupt_ = false;
  bool unsaved_ = false;
};

}  // namespace gateway

#endif  // SUPLA_SRC_CHANNEL_REGISTRY_H_
