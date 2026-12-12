// SPDX-License-Identifier: MIT
// GUID and AUTHKEY of the gateway on the data volume (BR6.1, ADR 0001 point 5).
//
// <data dir>/supla/identity holds two lines, "guid=<32 hex>" and
// "authkey=<32 hex>". The directory has mode 0700, the file 0600 (umask 077).
// The file is created once, written atomically (temporary file, fsync,
// rename, fsync of the directory) and checked on every start. A damaged or
// incomplete file stops the start with a message and is never overwritten
// or generated again: a new identity would be a new device in SUPLA Cloud.

#ifndef SUPLA_SRC_IDENTITY_STORE_H_
#define SUPLA_SRC_IDENTITY_STORE_H_

#include <array>
#include <cstdint>
#include <string>

namespace gateway {

constexpr std::size_t kIdentityBytes = 16;  // SUPLA_GUID_SIZE and SUPLA_AUTHKEY_SIZE

struct Identity {
  std::array<std::uint8_t, kIdentityBytes> guid{};
  std::array<std::uint8_t, kIdentityBytes> authkey{};
};

// kAbsent: no file and creating one was not allowed (LoadOrCreate(false)).
enum class IdentityStatus { kLoaded, kCreated, kAbsent, kCorrupt, kIoError };

struct IdentityResult {
  IdentityStatus status = IdentityStatus::kIoError;
  Identity identity;
  std::string message;  // never contains the GUID or AUTHKEY
};

// Loaded or created.
bool IsUsable(const IdentityResult& result);

std::string ToHex(const std::array<std::uint8_t, kIdentityBytes>& bytes, bool upper = false);
// Exactly 32 hex digits; returns false otherwise.
bool FromHex(const std::string& text, std::array<std::uint8_t, kIdentityBytes>* bytes);

class IdentityStore {
 public:
  explicit IdentityStore(std::string data_dir);

  // Loads the identity, or creates it when no file exists yet.
  [[nodiscard]] IdentityResult LoadOrCreate() const;
  // With may_create false a missing file gives kAbsent and nothing is written
  // (U1 rule: a new identity only when SUPLA_EMAIL and SUPLA_SERVER are set).
  [[nodiscard]] IdentityResult LoadOrCreate(bool may_create) const;
  [[nodiscard]] std::string FilePath() const;

 private:
  [[nodiscard]] IdentityResult Load() const;
  [[nodiscard]] IdentityResult Create() const;

  std::string directory_;
};

// Adds the GUID and AUTHKEY (lower and upper case hex) to the global redactor.
void RedactIdentity(const Identity& identity);

}  // namespace gateway

#endif  // SUPLA_SRC_IDENTITY_STORE_H_
