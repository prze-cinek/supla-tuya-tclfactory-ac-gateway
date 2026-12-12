// SPDX-License-Identifier: MIT
#include "channel_registry.h"

#include <algorithm>
#include <cerrno>
#include <cstdint>
#include <limits>
#include <nlohmann/json.hpp>
#include <optional>
#include <set>
#include <string>
#include <utility>
#include <vector>

#include "log.h"

namespace gateway {
namespace {

constexpr const char* kModule = "registry";

bool SameKind(const RegisteredChannel& left, const RegisteredChannel& right) {
  return left.type == right.type && left.function == right.function;
}

// The same type, function and SubDeviceId: another subdevice under a registered
// number is a channel_conflict like another type (orchestrator decision, U6 BR1.7).
bool SameRegistration(const RegisteredChannel& left, const RegisteredChannel& right) {
  return SameKind(left, right) && left.subdevice_id == right.subdevice_id;
}

std::optional<int> IntegerField(const nlohmann::json& entry, const char* name, int minimum,
                                int maximum) {
  const auto field = entry.find(name);
  if (field == entry.end() || !field->is_number_integer()) {
    return std::nullopt;
  }
  const auto value = field->get<std::int64_t>();
  if (value < minimum || value > maximum) {
    return std::nullopt;
  }
  return static_cast<int>(value);
}

std::optional<RegisteredChannel> ParseChannel(const nlohmann::json& entry) {
  if (!entry.is_object()) {
    return std::nullopt;
  }
  const auto number = IntegerField(entry, "number", 0, ChannelRegistry::kMaxChannelNumber);
  const auto type = IntegerField(entry, "type", 0, std::numeric_limits<std::int32_t>::max());
  const auto function =
      IntegerField(entry, "function", 0, std::numeric_limits<std::int32_t>::max());
  const auto subdevice = IntegerField(entry, "subdevice_id", 1, ChannelRegistry::kMaxSubdeviceId);
  if (!number || !type || !function || !subdevice) {
    return std::nullopt;
  }
  RegisteredChannel channel;
  channel.number = *number;
  channel.type = *type;
  channel.function = *function;
  channel.subdevice_id = *subdevice;
  return channel;
}

// Format 1 with unique channel numbers; anything else is damaged.
std::optional<std::vector<RegisteredChannel>> ParseRegistry(const std::string& content) {
  const auto json = nlohmann::json::parse(content, nullptr, false);
  if (json.is_discarded() || !json.is_object()) {
    return std::nullopt;
  }
  const auto format = json.find("format");
  const auto channels = json.find("channels");
  if (format == json.end() || !format->is_number_integer() ||
      format->get<int>() != ChannelRegistry::kFormat || channels == json.end() ||
      !channels->is_array()) {
    return std::nullopt;
  }
  std::vector<RegisteredChannel> parsed;
  std::set<int> numbers;
  for (const auto& entry : *channels) {
    auto channel = ParseChannel(entry);
    if (!channel || !numbers.insert(channel->number).second) {
      return std::nullopt;
    }
    parsed.push_back(*channel);
  }
  return parsed;
}

void SortByNumber(std::vector<RegisteredChannel>* channels) {
  std::sort(channels->begin(), channels->end(),
            [](const RegisteredChannel& left, const RegisteredChannel& right) {
              return left.number < right.number;
            });
}

RegistryLoad MakeLoad(RegistryStatus status, std::string message) {
  RegistryLoad load;
  load.status = status;
  load.message = std::move(message);
  return load;
}

}  // namespace

bool operator==(const RegisteredChannel& left, const RegisteredChannel& right) {
  return left.number == right.number && SameKind(left, right) &&
         left.subdevice_id == right.subdevice_id;
}

bool operator!=(const RegisteredChannel& left, const RegisteredChannel& right) {
  return !(left == right);
}

ChannelRegistry::ChannelRegistry(FileSystem* files, const std::string& supla_dir)
    : files_(files), path_(JoinPath(supla_dir, state_file::kChannelRegistry)) {}

RegistryLoad ChannelRegistry::Load() {
  channels_.clear();
  corrupt_ = false;
  unsaved_ = false;
  std::string content;
  const int error = files_->ReadAll(path_, &content);
  if (error == ENOENT) {
    return MakeLoad(RegistryStatus::kAbsent, path_ + ": not there yet; starting empty");
  }
  if (error != 0) {
    corrupt_ = true;
    return MakeLoad(RegistryStatus::kCorrupt,
                    path_ + ": cannot be read (" + ErrorText(error) + "); it is not overwritten");
  }
  auto parsed = ParseRegistry(content);
  if (!parsed) {
    corrupt_ = true;
    return MakeLoad(RegistryStatus::kCorrupt,
                    path_ + ": damaged or of an unknown format; it is not overwritten");
  }
  channels_ = std::move(*parsed);
  SortByNumber(&channels_);
  return MakeLoad(RegistryStatus::kLoaded,
                  path_ + ": " + std::to_string(channels_.size()) + " registered channels");
}

const RegisteredChannel* ChannelRegistry::Find(int number) const {
  const auto found =
      std::find_if(channels_.begin(), channels_.end(),
                   [number](const RegisteredChannel& channel) { return channel.number == number; });
  return found == channels_.end() ? nullptr : &*found;
}

RegistryMerge ChannelRegistry::Merge(const std::vector<RegisteredChannel>& plan) const {
  RegistryMerge merge;
  std::set<int> planned;
  for (const auto& channel : plan) {
    planned.insert(channel.number);
    const RegisteredChannel* known = Find(channel.number);
    if (known == nullptr || SameRegistration(*known, channel)) {
      merge.create.push_back(channel);
      continue;
    }
    merge.conflicts.push_back(channel.number);
    Log(Level::kError, kModule,
        "channel_conflict: channel " + std::to_string(channel.number) +
            " is registered with another type, function or subdevice; the registered channel stays "
            "offline and the new one is not created (reset the SUPLA identity or restore "
            "the previous device)");
  }
  for (const auto& known : channels_) {
    const bool conflicting = std::find(merge.conflicts.begin(), merge.conflicts.end(),
                                       known.number) != merge.conflicts.end();
    if (planned.count(known.number) == 0 || conflicting) {
      merge.placeholders.push_back(known);
    }
  }
  return merge;
}

RegistryAddition ChannelRegistry::MatchAddition(
    const std::vector<RegisteredChannel>& device_channels) const {
  RegistryAddition addition;
  for (const auto& channel : device_channels) {
    const RegisteredChannel* known = Find(channel.number);
    if (known == nullptr) {
      addition.needs_restart = true;
    } else if (SameRegistration(*known, channel)) {
      addition.pinned.push_back(channel.number);
    } else {
      addition.conflicts.push_back(channel.number);
    }
  }
  return addition;
}

std::string ChannelRegistry::Serialize() const {
  nlohmann::json channels = nlohmann::json::array();
  for (const auto& channel : channels_) {
    channels.push_back({{"number", channel.number},
                        {"type", channel.type},
                        {"function", channel.function},
                        {"subdevice_id", channel.subdevice_id}});
  }
  const nlohmann::json file = {{"format", kFormat}, {"channels", std::move(channels)}};
  return file.dump() + "\n";
}

RecordOutcome ChannelRegistry::Record(const std::vector<RegisteredChannel>& registered) {
  if (corrupt_) {
    return RecordOutcome::kFailed;
  }
  bool added = false;
  for (const auto& channel : registered) {
    if (Find(channel.number) == nullptr) {
      channels_.push_back(channel);
      added = true;
    }
  }
  if (!added && !unsaved_) {
    return RecordOutcome::kUnchanged;
  }
  SortByNumber(&channels_);
  const WriteResult result = WriteFileAtomic(*files_, path_, Serialize());
  if (!Written(result)) {
    unsaved_ = true;
    Log(Level::kError, kModule,
        path_ + ": registered channels not saved (" + Describe(result) +
            "); retried after the next registration");
    return RecordOutcome::kFailed;
  }
  unsaved_ = false;
  return RecordOutcome::kWritten;
}

}  // namespace gateway
