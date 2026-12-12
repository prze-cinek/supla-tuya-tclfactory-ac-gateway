// SPDX-License-Identifier: MIT
// GatewayConfig: the Supla::Config of the process (U6 BR5.1, BR5.5; SD-U6-3, SD-U6-8,
// PD-U6-7, PD-U6-8, RD-U6-5).
//
// Values and blobs of the library (channel configuration from SUPLA Cloud, weekly
// schedules, HVAC settings) live in memory and in <data dir>/supla/config.json
// (0600, written atomically, blobs and strings base64). Setters change only memory;
// commit() writes at once and synchronously and returns the real result, so the
// library's saveWithDelay() keeps doing the delaying and the retry every 5 s.
//
// One key policy table decides every generic getter and setter, so the typed
// helpers of Supla::Config land on the same rules:
//   guid, authkey    bytes of the Identity from the constructor; setting refused
//   email, suplaserver  SUPLA_EMAIL and SUPLA_SERVER; setting refused
//   suplaport 2016 (TLS), security_level 0 (SUPLA CA), custom_ca none,
//   suplacommproto 1, mqttcommproto 0: fixed, setting refused
//   devicemode       memory only, never written
// Those keys are never written to config.json, and values for them in the file
// are ignored. A damaged config.json is moved to config.json.corrupt-<time> and the
// process starts with an empty configuration (SUPLA Cloud sends it again).

#ifndef SUPLA_SRC_GATEWAY_CONFIG_H_
#define SUPLA_SRC_GATEWAY_CONFIG_H_

#include <supla/storage/config.h>

#include <cstddef>
#include <cstdint>
#include <functional>
#include <map>
#include <optional>
#include <string>

#include "identity_store.h"
#include "state_files.h"

namespace gateway {

struct ConfigFixedValues {
  std::string email;   // SUPLA_EMAIL
  std::string server;  // SUPLA_SERVER
};

class GatewayConfig : public Supla::Config {
 public:
  static constexpr std::int32_t kSuplaPort = 2016;
  static constexpr std::uint16_t kRetryDelayMs = 5000;

  // stamp gives the "<time>" of config.json.corrupt-<time> (tests pass a fixed one).
  GatewayConfig(FileSystem* files, const std::string& supla_dir, const Identity& identity,
                ConfigFixedValues fixed, std::function<std::string()> stamp = CompactUtcStamp);
  ~GatewayConfig() override = default;
  GatewayConfig(const GatewayConfig&) = delete;
  GatewayConfig& operator=(const GatewayConfig&) = delete;
  GatewayConfig(GatewayConfig&&) = delete;
  GatewayConfig& operator=(GatewayConfig&&) = delete;

  // Reads config.json once; later calls return the first result without reading.
  bool init() override;
  void removeAll() override;
  Supla::ConfigIterationResult forEachKey(const char* filter, Supla::ConfigKeyCallback callback,
                                          void* context) override;

  bool setString(const char* key, const char* value) override;
  bool getString(const char* key, char* value, size_t maxSize) override;
  int getStringSize(const char* key) override;
  bool setBlob(const char* key, const char* value, size_t blobSize) override;
  bool getBlob(const char* key, char* value, size_t blobSize) override;
  int getBlobSize(const char* key) override;
  bool getInt8(const char* key, int8_t* result) override;
  bool getUInt8(const char* key, uint8_t* result) override;
  bool getInt32(const char* key, int32_t* result) override;
  bool getUInt32(const char* key, uint32_t* result) override;
  bool setInt8(const char* key, int8_t value) override;
  bool setUInt8(const char* key, uint8_t value) override;
  bool setInt32(const char* key, int32_t value) override;
  bool setUInt32(const char* key, uint32_t value) override;
  bool eraseKey(const char* key) override;

  // Writes config.json when something changed; false (old file kept) on failure.
  bool commit() override;

  // The identity comes only from the identity file (BR5.1).
  bool generateGuidAndAuthkey() override;
  bool setGUID(const char* guid) override;
  bool setAuthKey(const char* authkey) override;
  // Refused before the base class reacts to a changed server.
  bool setSuplaServer(const char* server) override;
  // No configuration mode and no factory reset from SUPLA Cloud (SD-U6-8).
  bool isConfigModeSupported() override;

  [[nodiscard]] const std::string& FilePath() const { return path_; }
  [[nodiscard]] bool HasUnsavedChanges() const { return dirty_; }

  enum class Kind { kInt8, kUInt8, kInt32, kUInt32, kString, kBlob };
  struct Value {
    Kind kind = Kind::kInt8;
    std::int64_t number = 0;
    std::string bytes;  // kString (without NUL) and kBlob
  };

 private:
  [[nodiscard]] const Value* Find(const char* key, Kind kind) const;
  bool Store(const char* key, Value value);
  bool GetNumber(const char* key, Kind kind, std::int64_t* result) const;
  bool SetNumber(const char* key, Kind kind, std::int64_t value);
  void LoadFile();
  void SetAside(const std::string& reason);
  [[nodiscard]] std::string Serialize() const;

  FileSystem* files_;
  std::string path_;
  Identity identity_;
  ConfigFixedValues fixed_;
  std::function<std::string()> stamp_;
  std::map<std::string, Value> values_;
  std::optional<std::int32_t> device_mode_;
  bool dirty_ = false;
  bool failing_ = false;
};

}  // namespace gateway

#endif  // SUPLA_SRC_GATEWAY_CONFIG_H_
