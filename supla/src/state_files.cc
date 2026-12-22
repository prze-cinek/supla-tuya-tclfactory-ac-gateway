// SPDX-License-Identifier: MIT
#include "state_files.h"

#include <fcntl.h>
#include <sys/stat.h>
#include <unistd.h>

#include <algorithm>
#include <array>
#include <atomic>
#include <cerrno>
#include <chrono>
#include <cstring>
#include <ctime>
#include <filesystem>
#include <nlohmann/json.hpp>
#include <string>
#include <system_error>
#include <utility>
#include <vector>

namespace gateway {
namespace {

constexpr int kMarkerFormat = 1;
constexpr const char* kTemporaryInfix = ".tmp-";

int LastError() { return errno == 0 ? EIO : errno; }

std::string TemporaryPath(const std::string& path) {
  static std::atomic<unsigned> counter{0};
  const auto slash = path.rfind('/');
  const std::string directory = slash == std::string::npos ? "." : path.substr(0, slash);
  const std::string name = slash == std::string::npos ? path : path.substr(slash + 1);
  return directory + "/." + name + kTemporaryInfix + std::to_string(getpid()) + "-" +
         std::to_string(counter.fetch_add(1));
}

std::string DirectoryOf(const std::string& path) {
  const auto slash = path.rfind('/');
  return slash == std::string::npos ? "." : path.substr(0, slash);
}

const char* StepName(WriteStep step) {
  switch (step) {
    case WriteStep::kOpen:
      return "open";
    case WriteStep::kWrite:
      return "write";
    case WriteStep::kChmod:
      return "fchmod";
    case WriteStep::kFsync:
      return "fsync";
    case WriteStep::kRename:
      return "rename";
    case WriteStep::kSyncDirectory:
      return "fsync of the directory";
    case WriteStep::kNone:
      break;
  }
  return "";
}

WriteResult Failed(WriteStep step, int error) {
  WriteResult result;
  result.failed_step = step;
  result.error = error;
  return result;
}

// Writes, fchmods and fsyncs an open temporary; returns the failed step or kNone.
WriteResult FillTemporary(FileSystem& files, int descriptor, const std::string& data) {
  if (const int error = files.WriteAll(descriptor, data); error != 0) {
    return Failed(WriteStep::kWrite, error);
  }
  if (const int error = files.Fchmod(descriptor, state_file::kFileMode); error != 0) {
    return Failed(WriteStep::kChmod, error);
  }
  if (const int error = files.Fsync(descriptor); error != 0) {
    return Failed(WriteStep::kFsync, error);
  }
  return {};
}

bool ParseReason(const std::string& code, RejectionReason* reason) {
  constexpr std::array<RejectionReason, 2> kReasons = {RejectionReason::kDeviceRemoved,
                                                       RejectionReason::kRegistrationDisabled};
  const auto* found = std::find_if(kReasons.begin(), kReasons.end(), [&code](auto candidate) {
    return code == RejectionReasonCode(candidate);
  });
  if (found == kReasons.end()) {
    return false;
  }
  *reason = *found;
  return true;
}

MarkerProbe Unreadable(std::string detail) {
  MarkerProbe probe;
  probe.state = MarkerState::kUnreadable;
  probe.detail = std::move(detail);
  return probe;
}

MarkerProbe ParseMarker(const std::string& content) {
  const auto json = nlohmann::json::parse(content, nullptr, false);
  if (json.is_discarded() || !json.is_object()) {
    return Unreadable("not a JSON object");
  }
  const auto format = json.find("format");
  const auto reason = json.find("reason");
  const auto since = json.find("since");
  if (format == json.end() || !format->is_number_integer() || format->get<int>() != kMarkerFormat) {
    return Unreadable("unknown format");
  }
  MarkerProbe probe;
  if (reason == json.end() || !reason->is_string() ||
      !ParseReason(reason->get<std::string>(), &probe.reason)) {
    return Unreadable("unknown reason");
  }
  probe.state = MarkerState::kRejected;
  probe.since = since != json.end() && since->is_string() ? since->get<std::string>() : "";
  return probe;
}

}  // namespace

int PosixFileSystem::Open(const std::string& path, int flags, mode_t mode, int* descriptor) {
  // open() is variadic only for the mode; the call is the POSIX interface.
  *descriptor = open(path.c_str(), flags, mode);  // NOLINT(cppcoreguidelines-pro-type-vararg)
  return *descriptor < 0 ? LastError() : 0;
}

int PosixFileSystem::WriteAll(int descriptor, const std::string& data) {
  std::size_t written = 0;
  while (written < data.size()) {
    const ssize_t count = write(descriptor, &data.at(written), data.size() - written);
    if (count < 0) {
      if (errno == EINTR) {
        continue;
      }
      return LastError();
    }
    written += static_cast<std::size_t>(count);
  }
  return 0;
}

int PosixFileSystem::Fchmod(int descriptor, mode_t mode) {
  return fchmod(descriptor, mode) == 0 ? 0 : LastError();
}

int PosixFileSystem::Fsync(int descriptor) { return fsync(descriptor) == 0 ? 0 : LastError(); }

void PosixFileSystem::Close(int descriptor) { close(descriptor); }

int PosixFileSystem::Rename(const std::string& from, const std::string& to) {
  return rename(from.c_str(), to.c_str()) == 0 ? 0 : LastError();
}

int PosixFileSystem::Unlink(const std::string& path) {
  return unlink(path.c_str()) == 0 ? 0 : LastError();
}

int PosixFileSystem::Exists(const std::string& path) {
  struct stat info {};
  return lstat(path.c_str(), &info) == 0 ? 0 : LastError();
}

int PosixFileSystem::ReadAll(const std::string& path, std::string* content) {
  content->clear();
  int descriptor = -1;
  if (const int error = Open(path, O_RDONLY | O_CLOEXEC | O_NOFOLLOW, 0, &descriptor); error != 0) {
    return error;
  }
  std::array<char, 4096> buffer{};
  int error = 0;
  while (true) {
    const ssize_t count = read(descriptor, buffer.data(), buffer.size());
    if (count < 0 && errno == EINTR) {
      continue;
    }
    if (count <= 0) {
      error = count < 0 ? LastError() : 0;
      break;
    }
    content->append(buffer.data(), static_cast<std::size_t>(count));
    if (content->size() > state_file::kMaxReadBytes) {
      error = EFBIG;
      break;
    }
  }
  close(descriptor);
  return error;
}

int PosixFileSystem::SyncDirectory(const std::string& directory) {
  int descriptor = -1;
  if (const int error = Open(directory, O_RDONLY | O_DIRECTORY | O_CLOEXEC, 0, &descriptor);
      error != 0) {
    return error;
  }
  const int error = fsync(descriptor) == 0 ? 0 : LastError();
  close(descriptor);
  return error;
}

int PosixFileSystem::ListDirectory(const std::string& directory, std::vector<std::string>* names) {
  names->clear();
  std::error_code error;
  for (std::filesystem::directory_iterator entry(directory, error), end; !error && entry != end;
       entry.increment(error)) {
    names->push_back(entry->path().filename().string());
  }
  return error ? error.value() : 0;
}

int PosixFileSystem::MakeDirectory(const std::string& directory, mode_t mode) {
  return mkdir(directory.c_str(), mode) == 0 ? 0 : LastError();
}

int PosixFileSystem::Chmod(const std::string& path, mode_t mode) {
  return chmod(path.c_str(), mode) == 0 ? 0 : LastError();
}

FileSystem& DefaultFileSystem() {
  static PosixFileSystem files;
  return files;
}

std::string SuplaDirectory(const std::string& data_dir) {
  return JoinPath(data_dir, state_file::kSubdirectory);
}

std::string JoinPath(const std::string& directory, const std::string& name) {
  if (directory.empty() || directory.back() == '/') {
    return directory + name;
  }
  return directory + "/" + name;
}

std::string ErrorText(int error) {
  std::array<char, 128> buffer{};
  return strerror_r(error, buffer.data(), buffer.size());  // GNU variant: returns the text
}

std::string CompactUtcStamp() {
  const auto seconds = std::chrono::system_clock::to_time_t(std::chrono::system_clock::now());
  std::tm parts{};
  gmtime_r(&seconds, &parts);
  std::array<char, 20> text{};
  if (std::strftime(text.data(), text.size(), "%Y%m%dT%H%M%SZ", &parts) == 0) {
    return "19700101T000000Z";
  }
  return {text.data()};
}

bool Written(const WriteResult& result) {
  return result.failed_step == WriteStep::kNone || result.failed_step == WriteStep::kSyncDirectory;
}

std::string Describe(const WriteResult& result) {
  if (result.failed_step == WriteStep::kNone) {
    return "";
  }
  return std::string(StepName(result.failed_step)) + ": " + ErrorText(result.error);
}

WriteResult WriteFileAtomic(FileSystem& files, const std::string& path, const std::string& data) {
  const std::string temporary = TemporaryPath(path);
  int descriptor = -1;
  if (const int error = files.Open(temporary, O_WRONLY | O_CREAT | O_EXCL | O_CLOEXEC | O_NOFOLLOW,
                                   state_file::kFileMode, &descriptor);
      error != 0) {
    return Failed(WriteStep::kOpen, error);
  }
  WriteResult result = FillTemporary(files, descriptor, data);
  files.Close(descriptor);
  if (result.failed_step == WriteStep::kNone) {
    if (const int error = files.Rename(temporary, path); error != 0) {
      result = Failed(WriteStep::kRename, error);
    }
  }
  if (result.failed_step != WriteStep::kNone) {
    static_cast<void>(files.Unlink(temporary));
    return result;
  }
  if (const int error = files.SyncDirectory(DirectoryOf(path)); error != 0) {
    return Failed(WriteStep::kSyncDirectory, error);
  }
  return result;
}

int RemoveStaleTemporaries(FileSystem& files, const std::string& directory) {
  std::vector<std::string> names;
  if (files.ListDirectory(directory, &names) != 0) {
    return 0;
  }
  int removed = 0;
  for (const auto& name : names) {
    if (name.size() > 1 && name.front() == '.' && name.find(kTemporaryInfix) != std::string::npos &&
        files.Unlink(JoinPath(directory, name)) == 0) {
      ++removed;
    }
  }
  return removed;
}

int EnsurePrivateDirectory(FileSystem& files, const std::string& directory) {
  const int made = files.MakeDirectory(directory, state_file::kDirectoryMode);
  if (made != 0 && made != EEXIST) {
    return made;
  }
  return files.Chmod(directory, state_file::kDirectoryMode);
}

const char* RejectionReasonCode(RejectionReason reason) {
  return reason == RejectionReason::kRegistrationDisabled ? "registration_disabled"
                                                          : "device_removed";
}

RejectionMarker::RejectionMarker(FileSystem* files, const std::string& supla_dir)
    : files_(files), path_(JoinPath(supla_dir, state_file::kRejected)) {}

MarkerProbe RejectionMarker::Probe() const {
  const int exists = files_->Exists(path_);
  if (exists == ENOENT) {
    return {};
  }
  if (exists != 0) {
    return Unreadable("lstat: " + ErrorText(exists));
  }
  std::string content;
  if (const int error = files_->ReadAll(path_, &content); error != 0) {
    return Unreadable("read: " + ErrorText(error));
  }
  if (content.empty()) {
    return Unreadable("empty file");
  }
  return ParseMarker(content);
}

WriteResult RejectionMarker::Write(RejectionReason reason, const std::string& since) const {
  const nlohmann::json json = {
      {"format", kMarkerFormat}, {"reason", RejectionReasonCode(reason)}, {"since", since}};
  return WriteFileAtomic(*files_, path_, json.dump() + "\n");
}

const char* BlockedReasonCode(BlockedReason reason) {
  switch (reason) {
    case BlockedReason::kIdentityCorrupt:
      return "identity_corrupt";
    case BlockedReason::kIdentityMissing:
      return "identity_missing";
    case BlockedReason::kChannelRegistryCorrupt:
      return "channel_registry_corrupt";
    case BlockedReason::kResetInProgress:
      break;
  }
  return "reset_in_progress";
}

WriteResult WriteBlockedReason(FileSystem& files, const std::string& supla_dir,
                               BlockedReason reason) {
  return WriteFileAtomic(files, JoinPath(supla_dir, state_file::kBlockedReason),
                         std::string(BlockedReasonCode(reason)) + "\n");
}

int RemoveBlockedReason(FileSystem& files, const std::string& supla_dir) {
  const int error = files.Unlink(JoinPath(supla_dir, state_file::kBlockedReason));
  return error == ENOENT ? 0 : error;
}

bool ResetJournalPresent(FileSystem& files, const std::string& supla_dir) {
  return files.Exists(JoinPath(supla_dir, state_file::kResetJournal)) != ENOENT;
}

}  // namespace gateway
