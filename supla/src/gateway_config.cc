// SPDX-License-Identifier: MIT
#include "gateway_config.h"

#include <array>
#include <cerrno>
#include <cstring>
#include <limits>
#include <nlohmann/json.hpp>
#include <string>
#include <string_view>
#include <utility>
#include <vector>

#include "log.h"

namespace gateway {
namespace {

constexpr const char* kModule = "config";
constexpr int kFileFormat = 1;
constexpr std::size_t kMaxValueBytes = std::size_t{64} * 1024U;
constexpr int kMaxCorruptSuffix = 100;

enum class Rule {
  kStored,
  kGuid,
  kAuthkey,
  kEmail,
  kServer,
  kPort,
  kSecurityLevel,
  kCustomCa,
  kSuplaProtocol,
  kMqttProtocol,
  kDeviceMode,
};

struct KeyRule {
  std::string_view key;
  Rule rule;
};

// Key names as supla-device uses them (config.cpp, supla_srpc.cpp).
constexpr std::array<KeyRule, 10> kKeyPolicy = {{
    {"guid", Rule::kGuid},
    {"authkey", Rule::kAuthkey},
    {"email", Rule::kEmail},
    {"suplaserver", Rule::kServer},
    {"suplaport", Rule::kPort},
    {"security_level", Rule::kSecurityLevel},
    {"custom_ca", Rule::kCustomCa},
    {"suplacommproto", Rule::kSuplaProtocol},
    {"mqttcommproto", Rule::kMqttProtocol},
    {"devicemode", Rule::kDeviceMode},
}};

Rule RuleFor(const char* key) {
  const std::string_view name(key);
  for (const auto& entry : kKeyPolicy) {
    if (entry.key == name) {
      return entry.rule;
    }
  }
  return Rule::kStored;
}

using Kind = GatewayConfig::Kind;
using Value = GatewayConfig::Value;

// The fixed value of a policy key for the generic getter of that type.
std::optional<std::int64_t> FixedNumber(Rule rule, Kind kind) {
  if (rule == Rule::kSuplaProtocol && kind == Kind::kInt8) {
    return 1;
  }
  if (rule == Rule::kMqttProtocol && kind == Kind::kInt8) {
    return 0;
  }
  if (rule == Rule::kSecurityLevel && kind == Kind::kUInt8) {
    return 0;
  }
  if (rule == Rule::kPort && kind == Kind::kInt32) {
    return GatewayConfig::kSuplaPort;
  }
  return std::nullopt;
}

const char* KindName(Kind kind) {
  switch (kind) {
    case Kind::kInt8:
      return "int8";
    case Kind::kUInt8:
      return "uint8";
    case Kind::kInt32:
      return "int32";
    case Kind::kUInt32:
      return "uint32";
    case Kind::kString:
      return "string";
    case Kind::kBlob:
      break;
  }
  return "blob";
}

std::optional<Kind> KindFromName(const std::string& name) {
  for (const auto kind :
       {Kind::kInt8, Kind::kUInt8, Kind::kInt32, Kind::kUInt32, Kind::kString, Kind::kBlob}) {
    if (name == KindName(kind)) {
      return kind;
    }
  }
  return std::nullopt;
}

bool InRange(Kind kind, std::int64_t number) {
  switch (kind) {
    case Kind::kInt8:
      return number >= std::numeric_limits<std::int8_t>::min() &&
             number <= std::numeric_limits<std::int8_t>::max();
    case Kind::kUInt8:
      return number >= 0 && number <= std::numeric_limits<std::uint8_t>::max();
    case Kind::kInt32:
      return number >= std::numeric_limits<std::int32_t>::min() &&
             number <= std::numeric_limits<std::int32_t>::max();
    case Kind::kUInt32:
      return number >= 0 && number <= std::numeric_limits<std::uint32_t>::max();
    case Kind::kString:
    case Kind::kBlob:
      break;
  }
  return false;
}

Supla::ConfigValueType ValueType(Kind kind) {
  switch (kind) {
    case Kind::kInt8:
      return Supla::ConfigValueType::INT8;
    case Kind::kUInt8:
      return Supla::ConfigValueType::UINT8;
    case Kind::kInt32:
      return Supla::ConfigValueType::INT32;
    case Kind::kUInt32:
      return Supla::ConfigValueType::UINT32;
    case Kind::kString:
      return Supla::ConfigValueType::STRING;
    case Kind::kBlob:
      break;
  }
  return Supla::ConfigValueType::BLOB;
}

bool SameValue(const Value& left, const Value& right) {
  return left.kind == right.kind && left.number == right.number && left.bytes == right.bytes;
}

constexpr std::string_view kBase64 =
    "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";

std::string EncodeBase64(const std::string& bytes) {
  std::string text;
  text.reserve((bytes.size() + 2) / 3 * 4);
  std::uint32_t buffer = 0;
  int bits = 0;
  for (const char byte : bytes) {
    buffer = (buffer << 8U) | static_cast<std::uint8_t>(byte);
    bits += 8;
    while (bits >= 6) {
      bits -= 6;
      text.push_back(kBase64[(buffer >> static_cast<unsigned>(bits)) & 0x3FU]);
    }
  }
  if (bits > 0) {
    text.push_back(kBase64[(buffer << static_cast<unsigned>(6 - bits)) & 0x3FU]);
  }
  while (text.size() % 4 != 0) {
    text.push_back('=');
  }
  return text;
}

std::optional<std::string> DecodeBase64(const std::string& text) {
  if (text.size() % 4 != 0) {
    return std::nullopt;
  }
  std::string bytes;
  std::uint32_t buffer = 0;
  int bits = 0;
  std::size_t padding = 0;
  for (const char letter : text) {
    if (letter == '=') {
      ++padding;
      continue;
    }
    const auto digit = kBase64.find(letter);
    if (digit == std::string_view::npos || padding > 0) {
      return std::nullopt;
    }
    buffer = (buffer << 6U) | static_cast<std::uint32_t>(digit);
    bits += 6;
    if (bits >= 8) {
      bits -= 8;
      bytes.push_back(static_cast<char>((buffer >> static_cast<unsigned>(bits)) & 0xFFU));
    }
  }
  if (padding > 2) {
    return std::nullopt;
  }
  return bytes;
}

std::optional<Value> ParseEntry(const nlohmann::json& entry) {
  if (!entry.is_object()) {
    return std::nullopt;
  }
  const auto type = entry.find("type");
  const auto value = entry.find("value");
  if (type == entry.end() || !type->is_string() || value == entry.end()) {
    return std::nullopt;
  }
  const auto kind = KindFromName(type->get<std::string>());
  if (!kind) {
    return std::nullopt;
  }
  Value parsed;
  parsed.kind = *kind;
  if (*kind == Kind::kString || *kind == Kind::kBlob) {
    if (!value->is_string()) {
      return std::nullopt;
    }
    auto bytes = DecodeBase64(value->get<std::string>());
    if (!bytes || bytes->size() > kMaxValueBytes ||
        (*kind == Kind::kString && bytes->find('\0') != std::string::npos)) {
      return std::nullopt;
    }
    parsed.bytes = std::move(*bytes);
    return parsed;
  }
  if (!value->is_number_integer() || !InRange(*kind, value->get<std::int64_t>())) {
    return std::nullopt;
  }
  parsed.number = value->get<std::int64_t>();
  return parsed;
}

// Parses config.json into values; false for anything that is not format 1.
bool ParseFile(const std::string& content, std::map<std::string, Value>* values) {
  const auto json = nlohmann::json::parse(content, nullptr, false);
  if (json.is_discarded() || !json.is_object()) {
    return false;
  }
  const auto format = json.find("format");
  const auto entries = json.find("values");
  if (format == json.end() || !format->is_number_integer() || format->get<int>() != kFileFormat ||
      entries == json.end() || !entries->is_object()) {
    return false;
  }
  for (const auto& [key, entry] : entries->items()) {
    auto value = ParseEntry(entry);
    if (!value || key.empty() || key.size() >= SUPLA_CONFIG_MAX_KEY_SIZE) {
      return false;
    }
    (*values)[key] = std::move(*value);
  }
  return true;
}

void LogRefusedIdentity(const char* what) {
  Log(Level::kError, kModule,
      std::string(what) +
          " refused: the GUID and AUTHKEY come only from the identity file of the gateway");
}

}  // namespace

GatewayConfig::GatewayConfig(FileSystem* files, const std::string& supla_dir,
                             const Identity& identity, ConfigFixedValues fixed,
                             std::function<std::string()> stamp)
    : files_(files),
      path_(JoinPath(supla_dir, state_file::kConfig)),
      identity_(identity),
      fixed_(std::move(fixed)),
      stamp_(std::move(stamp)) {}

bool GatewayConfig::init() {
  if (isConfigInitDone()) {
    return initResult;
  }
  setConfigInitDone(true);
  initResult = true;
  LoadFile();
  return initResult;
}

void GatewayConfig::LoadFile() {
  std::string content;
  const int error = files_->ReadAll(path_, &content);
  if (error == ENOENT) {
    return;
  }
  std::map<std::string, Value> loaded;
  if (error != 0) {
    SetAside("cannot be read (" + ErrorText(error) + ")");
    return;
  }
  if (!ParseFile(content, &loaded)) {
    SetAside("damaged");
    return;
  }
  for (auto& [key, value] : loaded) {
    if (RuleFor(key.c_str()) != Rule::kStored) {
      Log(Level::kWarning, kModule,
          path_ + ": key " + key + " is fixed by the gateway; the stored value is ignored");
      dirty_ = true;  // the next commit drops it from the file
      continue;
    }
    values_.emplace(key, std::move(value));  // a value set before init() wins
  }
}

void GatewayConfig::SetAside(const std::string& reason) {
  const std::string base = path_ + ".corrupt-" + stamp_();
  std::string target = base;
  for (int suffix = 1; suffix <= kMaxCorruptSuffix && files_->Exists(target) != ENOENT; ++suffix) {
    target = base + "-" + std::to_string(suffix);
  }
  const int moved = files_->Rename(path_, target);
  if (moved != 0) {
    Log(Level::kError, kModule,
        path_ + ": " + reason + " and cannot be moved aside (" + ErrorText(moved) +
            "); starting with an empty configuration, SUPLA Cloud sends it again");
    return;
  }
  static_cast<void>(files_->Chmod(target, state_file::kFileMode));
  static_cast<void>(files_->SyncDirectory(path_.substr(0, path_.rfind('/'))));
  Log(Level::kError, kModule,
      path_ + ": " + reason + ", moved to " + target +
          "; starting with an empty configuration, SUPLA Cloud sends it again");
}

void GatewayConfig::removeAll() {
  dirty_ = dirty_ || !values_.empty();
  values_.clear();
  device_mode_.reset();
}

Supla::ConfigIterationResult GatewayConfig::forEachKey(const char* filter,
                                                       Supla::ConfigKeyCallback callback,
                                                       void* context) {
  if (filter == nullptr || callback == nullptr) {
    return Supla::ConfigIterationResult::ERROR;
  }
  std::vector<std::pair<std::string, Kind>> keys;
  for (const auto& [key, value] : values_) {
    if (key.find(filter) != std::string::npos) {
      keys.emplace_back(key, value.kind);
    }
  }
  for (const auto& [key, kind] : keys) {
    if (!callback(key.c_str(), ValueType(kind), context)) {
      return Supla::ConfigIterationResult::STOPPED;
    }
  }
  return Supla::ConfigIterationResult::COMPLETED;
}

const Value* GatewayConfig::Find(const char* key, Kind kind) const {
  const auto found = values_.find(key);
  if (found == values_.end() || found->second.kind != kind) {
    return nullptr;
  }
  return &found->second;
}

bool GatewayConfig::Store(const char* key, Value value) {
  const std::size_t length = std::strlen(key);
  if (length == 0 || length >= SUPLA_CONFIG_MAX_KEY_SIZE || value.bytes.size() > kMaxValueBytes) {
    return false;
  }
  const auto found = values_.find(key);
  if (found != values_.end()) {
    if (found->second.kind != value.kind) {
      return false;  // a key keeps its type, as in the library's KeyValue
    }
    if (SameValue(found->second, value)) {
      return true;
    }
    found->second = std::move(value);
  } else {
    values_.emplace(key, std::move(value));
  }
  dirty_ = true;
  return true;
}

bool GatewayConfig::GetNumber(const char* key, Kind kind, std::int64_t* result) const {
  if (key == nullptr || result == nullptr) {
    return false;
  }
  const Rule rule = RuleFor(key);
  if (rule == Rule::kDeviceMode) {
    if (kind != Kind::kInt32 || !device_mode_) {
      return false;
    }
    *result = *device_mode_;
    return true;
  }
  if (rule != Rule::kStored) {
    const auto fixed = FixedNumber(rule, kind);
    if (fixed) {
      *result = *fixed;
    }
    return fixed.has_value();
  }
  const Value* value = Find(key, kind);
  if (value == nullptr) {
    return false;
  }
  *result = value->number;
  return true;
}

bool GatewayConfig::SetNumber(const char* key, Kind kind, std::int64_t value) {
  if (key == nullptr) {
    return false;
  }
  const Rule rule = RuleFor(key);
  if (rule == Rule::kDeviceMode && kind == Kind::kInt32) {
    device_mode_ = static_cast<std::int32_t>(value);  // memory only (SD-U6-8)
    return true;
  }
  if (rule != Rule::kStored) {
    return false;
  }
  Value stored;
  stored.kind = kind;
  stored.number = value;
  return Store(key, std::move(stored));
}

bool GatewayConfig::setString(const char* key, const char* value) {
  if (key == nullptr || value == nullptr || RuleFor(key) != Rule::kStored) {
    return false;
  }
  Value stored;
  stored.kind = Kind::kString;
  stored.bytes = value;
  return Store(key, std::move(stored));
}

bool GatewayConfig::getString(const char* key, char* value, size_t maxSize) {
  if (key == nullptr || value == nullptr) {
    return false;
  }
  const Rule rule = RuleFor(key);
  const std::string* text = nullptr;
  if (rule == Rule::kEmail) {
    text = &fixed_.email;
  } else if (rule == Rule::kServer) {
    text = &fixed_.server;
  } else if (rule == Rule::kStored) {
    const Value* stored = Find(key, Kind::kString);
    text = stored == nullptr ? nullptr : &stored->bytes;
  }
  if (text == nullptr || (rule != Rule::kStored && text->empty()) || text->size() + 1 > maxSize) {
    return false;
  }
  std::memcpy(value, text->c_str(), text->size() + 1);
  return true;
}

int GatewayConfig::getStringSize(const char* key) {
  if (key == nullptr) {
    return -1;
  }
  const Rule rule = RuleFor(key);
  if (rule == Rule::kEmail || rule == Rule::kServer) {
    const std::string& text = rule == Rule::kEmail ? fixed_.email : fixed_.server;
    return text.empty() ? -1 : static_cast<int>(text.size() + 1);
  }
  const Value* stored = rule == Rule::kStored ? Find(key, Kind::kString) : nullptr;
  return stored == nullptr ? -1 : static_cast<int>(stored->bytes.size() + 1);
}

bool GatewayConfig::setBlob(const char* key, const char* value, size_t blobSize) {
  if (key == nullptr || (value == nullptr && blobSize > 0)) {
    return false;
  }
  const Rule rule = RuleFor(key);
  if (rule == Rule::kGuid || rule == Rule::kAuthkey) {
    LogRefusedIdentity(key);
    return false;
  }
  if (rule != Rule::kStored) {
    return false;
  }
  Value stored;
  stored.kind = Kind::kBlob;
  stored.bytes.assign(value == nullptr ? "" : value, blobSize);
  return Store(key, std::move(stored));
}

bool GatewayConfig::getBlob(const char* key, char* value, size_t blobSize) {
  if (key == nullptr || value == nullptr) {
    return false;
  }
  const Rule rule = RuleFor(key);
  if (rule == Rule::kGuid || rule == Rule::kAuthkey) {
    const auto& bytes = rule == Rule::kGuid ? identity_.guid : identity_.authkey;
    if (blobSize != bytes.size()) {
      return false;
    }
    std::memcpy(value, bytes.data(), bytes.size());
    return true;
  }
  const Value* stored = rule == Rule::kStored ? Find(key, Kind::kBlob) : nullptr;
  if (stored == nullptr || stored->bytes.size() != blobSize) {
    return false;
  }
  std::memcpy(value, stored->bytes.data(), blobSize);
  return true;
}

int GatewayConfig::getBlobSize(const char* key) {
  if (key == nullptr) {
    return -1;
  }
  const Rule rule = RuleFor(key);
  if (rule == Rule::kGuid || rule == Rule::kAuthkey) {
    return static_cast<int>(kIdentityBytes);
  }
  const Value* stored = rule == Rule::kStored ? Find(key, Kind::kBlob) : nullptr;
  return stored == nullptr ? -1 : static_cast<int>(stored->bytes.size());
}

bool GatewayConfig::getInt8(const char* key, int8_t* result) {
  std::int64_t number = 0;
  if (result == nullptr || !GetNumber(key, Kind::kInt8, &number)) {
    return false;
  }
  *result = static_cast<int8_t>(number);
  return true;
}

bool GatewayConfig::getUInt8(const char* key, uint8_t* result) {
  std::int64_t number = 0;
  if (result == nullptr || !GetNumber(key, Kind::kUInt8, &number)) {
    return false;
  }
  *result = static_cast<uint8_t>(number);
  return true;
}

bool GatewayConfig::getInt32(const char* key, int32_t* result) {
  std::int64_t number = 0;
  if (result == nullptr || !GetNumber(key, Kind::kInt32, &number)) {
    return false;
  }
  *result = static_cast<int32_t>(number);
  return true;
}

bool GatewayConfig::getUInt32(const char* key, uint32_t* result) {
  std::int64_t number = 0;
  if (result == nullptr || !GetNumber(key, Kind::kUInt32, &number)) {
    return false;
  }
  *result = static_cast<uint32_t>(number);
  return true;
}

bool GatewayConfig::setInt8(const char* key, int8_t value) {
  return SetNumber(key, Kind::kInt8, value);
}

bool GatewayConfig::setUInt8(const char* key, uint8_t value) {
  return SetNumber(key, Kind::kUInt8, value);
}

bool GatewayConfig::setInt32(const char* key, int32_t value) {
  return SetNumber(key, Kind::kInt32, value);
}

bool GatewayConfig::setUInt32(const char* key, uint32_t value) {
  return SetNumber(key, Kind::kUInt32, value);
}

bool GatewayConfig::eraseKey(const char* key) {
  if (key == nullptr) {
    return false;
  }
  const Rule rule = RuleFor(key);
  if (rule == Rule::kDeviceMode) {
    device_mode_.reset();
    return true;
  }
  if (rule != Rule::kStored) {
    return false;
  }
  if (values_.erase(key) > 0) {
    dirty_ = true;
  }
  return true;
}

std::string GatewayConfig::Serialize() const {
  nlohmann::json entries = nlohmann::json::object();
  for (const auto& [key, value] : values_) {
    nlohmann::json entry = {{"type", KindName(value.kind)}};
    if (value.kind == Kind::kString || value.kind == Kind::kBlob) {
      entry["value"] = EncodeBase64(value.bytes);
    } else {
      entry["value"] = value.number;
    }
    entries[key] = std::move(entry);
  }
  const nlohmann::json file = {{"format", kFileFormat}, {"values", std::move(entries)}};
  return file.dump() + "\n";
}

bool GatewayConfig::commit() {
  if (!isConfigInitDone()) {
    init();  // never replace a file that was not read yet
  }
  if (!dirty_) {
    return true;
  }
  const WriteResult result = WriteFileAtomic(*files_, path_, Serialize());
  if (!Written(result)) {
    if (!failing_) {
      Log(Level::kError, kModule,
          path_ + ": configuration not saved (" + Describe(result) +
              "); the old file is kept and the save is retried every 5 s");
    }
    failing_ = true;
    saveWithDelay(kRetryDelayMs);
    return false;
  }
  if (failing_) {
    Log(Level::kInfo, kModule, path_ + ": configuration saved again");
  }
  failing_ = false;
  dirty_ = false;
  return true;
}

bool GatewayConfig::generateGuidAndAuthkey() {
  LogRefusedIdentity("generating a GUID and AUTHKEY");
  return false;
}

bool GatewayConfig::setGUID(const char* /*guid*/) {
  LogRefusedIdentity("setting the GUID");
  return false;
}

bool GatewayConfig::setAuthKey(const char* /*authkey*/) {
  LogRefusedIdentity("setting the AUTHKEY");
  return false;
}

bool GatewayConfig::setSuplaServer(const char* /*server*/) { return false; }

bool GatewayConfig::isConfigModeSupported() { return false; }

}  // namespace gateway
