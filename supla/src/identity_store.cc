// SPDX-License-Identifier: MIT
#include "identity_store.h"

#include <fcntl.h>
#include <sys/random.h>
#include <sys/stat.h>
#include <unistd.h>

#include <algorithm>
#include <array>
#include <cerrno>
#include <cstring>
#include <fstream>
#include <sstream>
#include <string>
#include <string_view>
#include <utility>

#include "log.h"

namespace gateway {
namespace {

constexpr const char* kSubdirectory = "/supla";
constexpr const char* kFileName = "/identity";
constexpr mode_t kDirectoryMode = 0700;
constexpr mode_t kFileMode = 0600;

std::string ErrnoText() {
  std::array<char, 128> buffer{};
  return strerror_r(errno, buffer.data(), buffer.size());  // GNU variant: returns the text
}

bool IsAllZero(const std::array<std::uint8_t, kIdentityBytes>& bytes) {
  return std::all_of(bytes.begin(), bytes.end(), [](std::uint8_t byte) { return byte == 0; });
}

bool FillRandom(std::array<std::uint8_t, kIdentityBytes>* bytes) {
  std::size_t filled = 0;
  while (filled < bytes->size()) {
    const ssize_t got = getrandom(&bytes->at(filled), bytes->size() - filled, 0);
    if (got < 0) {
      if (errno == EINTR) {
        continue;
      }
      return false;
    }
    filled += static_cast<std::size_t>(got);
  }
  return !IsAllZero(*bytes);
}

bool WriteAll(int descriptor, const std::string& data) {
  std::size_t written = 0;
  while (written < data.size()) {
    const ssize_t count = write(descriptor, &data.at(written), data.size() - written);
    if (count < 0) {
      if (errno == EINTR) {
        continue;
      }
      return false;
    }
    written += static_cast<std::size_t>(count);
  }
  return true;
}

bool SyncDirectory(const std::string& directory) {
  const int descriptor = open(directory.c_str(), O_RDONLY | O_DIRECTORY | O_CLOEXEC);
  if (descriptor < 0) {
    return false;
  }
  const bool synced = fsync(descriptor) == 0;
  close(descriptor);
  return synced;
}

enum class WriteOutcome { kFailed, kWritten, kWrittenNotSynced };

// Temporary file in the same directory, fsync, rename, fsync of the directory.
// After a successful rename the file is in place even when the directory
// fsync fails: that is kWrittenNotSynced, not a failed write.
WriteOutcome WriteAtomic(const std::string& directory, const std::string& path,
                         const std::string& data) {
  const std::string temporary = path + ".tmp";
  const int descriptor =
      open(temporary.c_str(), O_WRONLY | O_CREAT | O_TRUNC | O_CLOEXEC | O_NOFOLLOW, kFileMode);
  if (descriptor < 0) {
    return WriteOutcome::kFailed;
  }
  const bool written =
      WriteAll(descriptor, data) && fchmod(descriptor, kFileMode) == 0 && fsync(descriptor) == 0;
  close(descriptor);
  if (!written || rename(temporary.c_str(), path.c_str()) != 0) {
    unlink(temporary.c_str());
    return WriteOutcome::kFailed;
  }
  return SyncDirectory(directory) ? WriteOutcome::kWritten : WriteOutcome::kWrittenNotSynced;
}

IdentityResult Failure(IdentityStatus status, std::string message) {
  IdentityResult result;
  result.status = status;
  result.message = std::move(message);
  return result;
}

}  // namespace

std::string ToHex(const std::array<std::uint8_t, kIdentityBytes>& bytes, bool upper) {
  const std::string_view digits = upper ? "0123456789ABCDEF" : "0123456789abcdef";
  std::string text;
  text.reserve(bytes.size() * 2);
  for (const auto byte : bytes) {
    text.push_back(digits[byte >> 4U]);
    text.push_back(digits[byte & 0x0FU]);
  }
  return text;
}

bool FromHex(const std::string& text, std::array<std::uint8_t, kIdentityBytes>* bytes) {
  if (text.size() != bytes->size() * 2) {
    return false;
  }
  auto value = [](char digit) -> int {
    if (digit >= '0' && digit <= '9') {
      return digit - '0';
    }
    if (digit >= 'a' && digit <= 'f') {
      return digit - 'a' + 10;
    }
    if (digit >= 'A' && digit <= 'F') {
      return digit - 'A' + 10;
    }
    return -1;
  };
  for (std::size_t index = 0; index < bytes->size(); ++index) {
    const int high = value(text[index * 2]);
    const int low = value(text[index * 2 + 1]);
    if (high < 0 || low < 0) {
      return false;
    }
    bytes->at(index) = static_cast<std::uint8_t>((high << 4) | low);
  }
  return true;
}

IdentityStore::IdentityStore(std::string data_dir)
    : directory_(std::move(data_dir) + kSubdirectory) {}

bool IsUsable(const IdentityResult& result) {
  return result.status == IdentityStatus::kLoaded || result.status == IdentityStatus::kCreated;
}

std::string IdentityStore::FilePath() const { return directory_ + kFileName; }

IdentityResult IdentityStore::LoadOrCreate() const { return LoadOrCreate(true); }

IdentityResult IdentityStore::LoadOrCreate(bool may_create) const {
  struct stat info {};
  if (lstat(FilePath().c_str(), &info) == 0) {
    return Load();
  }
  if (errno != ENOENT) {
    return Failure(IdentityStatus::kIoError, FilePath() + ": cannot be read (" + ErrnoText() + ")");
  }
  if (!may_create) {
    return Failure(IdentityStatus::kAbsent,
                   FilePath() + ": no identity yet; it is created on the first start with " +
                       "SUPLA_EMAIL and SUPLA_SERVER set");
  }
  return Create();
}

IdentityResult IdentityStore::Load() const {
  const std::string path = FilePath();
  std::ifstream file(path);
  if (!file) {
    return Failure(IdentityStatus::kIoError, path + ": cannot be read (" + ErrnoText() + ")");
  }
  std::string guid_text;
  std::string authkey_text;
  std::string line;
  while (std::getline(file, line)) {
    const auto separator = line.find('=');
    const std::string key = line.substr(0, separator);
    const std::string value = separator == std::string::npos ? "" : line.substr(separator + 1);
    if (key == "guid") {
      guid_text = value;
    } else if (key == "authkey") {
      authkey_text = value;
    }
  }
  IdentityResult result;
  if (!FromHex(guid_text, &result.identity.guid) ||
      !FromHex(authkey_text, &result.identity.authkey) || IsAllZero(result.identity.guid) ||
      IsAllZero(result.identity.authkey)) {
    return Failure(IdentityStatus::kCorrupt,
                   path +
                       ": damaged or incomplete; it is not overwritten. Restore it from a "
                       "backup, or delete it only to register the gateway as a new device");
  }
  result.status = IdentityStatus::kLoaded;
  result.message = path + ": identity loaded";
  return result;
}

IdentityResult IdentityStore::Create() const {
  const mode_t previous = umask(077);
  const bool has_directory = mkdir(directory_.c_str(), kDirectoryMode) == 0 || errno == EEXIST;
  umask(previous);
  if (!has_directory || chmod(directory_.c_str(), kDirectoryMode) != 0) {
    return Failure(IdentityStatus::kIoError,
                   directory_ + ": cannot be created (" + ErrnoText() + ")");
  }
  IdentityResult result;
  if (!FillRandom(&result.identity.guid) || !FillRandom(&result.identity.authkey)) {
    return Failure(IdentityStatus::kIoError, "no random bytes for a new identity");
  }
  std::ostringstream content;
  content << "guid=" << ToHex(result.identity.guid) << "\n"
          << "authkey=" << ToHex(result.identity.authkey) << "\n";
  const WriteOutcome outcome = WriteAtomic(directory_, FilePath(), content.str());
  if (outcome == WriteOutcome::kFailed) {
    return Failure(IdentityStatus::kIoError,
                   FilePath() + ": cannot be written (" + ErrnoText() + ")");
  }
  if (outcome == WriteOutcome::kWrittenNotSynced) {
    Log(Level::kWarning, "identity",
        directory_ + ": identity written, but the directory could not be synced (" + ErrnoText() +
            "); the file is used, a power loss now could lose it");
  }
  result.status = IdentityStatus::kCreated;
  result.message = FilePath() + ": new identity created";
  return result;
}

void RedactIdentity(const Identity& identity) {
  auto& redactor = GlobalRedactor();
  for (const bool upper : {false, true}) {
    redactor.Add(ToHex(identity.guid, upper));
    redactor.Add(ToHex(identity.authkey, upper));
  }
}

}  // namespace gateway
