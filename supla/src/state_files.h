// SPDX-License-Identifier: MIT
// Files of the SUPLA process in <data dir>/supla/ (U6 BR1.6, BR5.1, BR5.2, BR5.5;
// SD-U6-2, SD-U6-4, RD-U6-3, RD-U6-5, RD-U6-6).
//
// Every file is written atomically: a temporary ".<name>.tmp-<pid>-<n>" in the same
// directory (O_EXCL, 0600), write, fchmod 0600, fsync, rename, fsync of the
// directory. After a power loss a file has its old or its new content, never a mix.
// The POSIX calls go through the FileSystem seam, so tests can fail any one step.
//
// Small state files kept here:
//   rejected           JSON {format, reason, since}; any doubt counts as rejected
//                      (fail-safe), only a certain ENOENT allows connecting;
//   blocked-reason     one line with the code of exit code 4, read by the supervisor;
//   reset-in-progress  journal of the identity reset (written by Python); its mere
//                      presence stops the start.

#ifndef SUPLA_SRC_STATE_FILES_H_
#define SUPLA_SRC_STATE_FILES_H_

#include <sys/types.h>

#include <cstddef>
#include <string>
#include <vector>

namespace gateway {

namespace state_file {
constexpr const char* kSubdirectory = "supla";
constexpr const char* kIdentity = "identity";
constexpr const char* kRejected = "rejected";
constexpr const char* kChannelRegistry = "channels-registered.json";
constexpr const char* kConfig = "config.json";
constexpr const char* kResetJournal = "reset-in-progress";
constexpr const char* kBlockedReason = "blocked-reason";
constexpr mode_t kFileMode = 0600;
constexpr mode_t kDirectoryMode = 0700;
// Larger files are not read (no file of the process comes near it).
constexpr std::size_t kMaxReadBytes = std::size_t{4} * 1024U * 1024U;
}  // namespace state_file

// Seam over the POSIX file calls. Every method returns 0 or an errno value.
class FileSystem {
 public:
  FileSystem() = default;
  virtual ~FileSystem() = default;
  FileSystem(const FileSystem&) = delete;
  FileSystem& operator=(const FileSystem&) = delete;
  FileSystem(FileSystem&&) = delete;
  FileSystem& operator=(FileSystem&&) = delete;

  virtual int Open(const std::string& path, int flags, mode_t mode, int* descriptor) = 0;
  virtual int WriteAll(int descriptor, const std::string& data) = 0;
  virtual int Fchmod(int descriptor, mode_t mode) = 0;
  virtual int Fsync(int descriptor) = 0;
  virtual void Close(int descriptor) = 0;
  virtual int Rename(const std::string& from, const std::string& to) = 0;
  virtual int Unlink(const std::string& path) = 0;
  // lstat(): 0 when the path exists (any type), ENOENT when it does not.
  virtual int Exists(const std::string& path) = 0;
  // Whole file, at most state_file::kMaxReadBytes (EFBIG above).
  virtual int ReadAll(const std::string& path, std::string* content) = 0;
  virtual int SyncDirectory(const std::string& directory) = 0;
  virtual int ListDirectory(const std::string& directory, std::vector<std::string>* names) = 0;
  // mkdir(); EEXIST when the directory is already there.
  virtual int MakeDirectory(const std::string& directory, mode_t mode) = 0;
  virtual int Chmod(const std::string& path, mode_t mode) = 0;
};

class PosixFileSystem : public FileSystem {
 public:
  int Open(const std::string& path, int flags, mode_t mode, int* descriptor) override;
  int WriteAll(int descriptor, const std::string& data) override;
  int Fchmod(int descriptor, mode_t mode) override;
  int Fsync(int descriptor) override;
  void Close(int descriptor) override;
  int Rename(const std::string& from, const std::string& to) override;
  int Unlink(const std::string& path) override;
  int Exists(const std::string& path) override;
  int ReadAll(const std::string& path, std::string* content) override;
  int SyncDirectory(const std::string& directory) override;
  int ListDirectory(const std::string& directory, std::vector<std::string>* names) override;
  int MakeDirectory(const std::string& directory, mode_t mode) override;
  int Chmod(const std::string& path, mode_t mode) override;
};

// The process-wide POSIX implementation.
FileSystem& DefaultFileSystem();

// <data dir>/supla
std::string SuplaDirectory(const std::string& data_dir);
std::string JoinPath(const std::string& directory, const std::string& name);
// strerror() text of an errno value (thread safe).
std::string ErrorText(int error);
// "YYYYMMDDTHHMMSSZ" in UTC, for file names.
std::string CompactUtcStamp();

enum class WriteStep { kNone, kOpen, kWrite, kChmod, kFsync, kRename, kSyncDirectory };

struct WriteResult {
  WriteStep failed_step = WriteStep::kNone;
  int error = 0;
};

// The new content is in place. True also when only the directory fsync failed:
// the rename happened, a power loss right now could still lose it.
bool Written(const WriteResult& result);
// "rename: Read-only file system"; empty on success.
std::string Describe(const WriteResult& result);

// On failure before the rename the old file is unchanged and no temporary is left.
WriteResult WriteFileAtomic(FileSystem& files, const std::string& path, const std::string& data);
// Removes the ".<name>.tmp-*" files an interrupted write left; returns how many.
int RemoveStaleTemporaries(FileSystem& files, const std::string& directory);
// Creates the directory with 0700, or narrows a wider mode to 0700.
int EnsurePrivateDirectory(FileSystem& files, const std::string& directory);

// ENT-U6-10: /data/supla/rejected.
enum class RejectionReason { kDeviceRemoved, kRegistrationDisabled };
const char* RejectionReasonCode(RejectionReason reason);

enum class MarkerState { kAbsent, kRejected, kUnreadable };

struct MarkerProbe {
  MarkerState state = MarkerState::kAbsent;
  RejectionReason reason = RejectionReason::kDeviceRemoved;  // when kRejected
  std::string since;                                         // when kRejected
  // Why kUnreadable (no file content).
  std::string detail;
};

class RejectionMarker {
 public:
  RejectionMarker(FileSystem* files, const std::string& supla_dir);

  // kAbsent only for ENOENT; an unreadable, empty or malformed file is kUnreadable.
  [[nodiscard]] MarkerProbe Probe() const;
  [[nodiscard]] WriteResult Write(RejectionReason reason, const std::string& since) const;
  [[nodiscard]] const std::string& Path() const { return path_; }

 private:
  FileSystem* files_;
  std::string path_;
};

// Codes of supla_process "blocked" (RD-U6-3); the supervisor reads them after exit 4.
enum class BlockedReason {
  kIdentityCorrupt,
  kIdentityMissing,
  kChannelRegistryCorrupt,
  kResetInProgress
};
const char* BlockedReasonCode(BlockedReason reason);

WriteResult WriteBlockedReason(FileSystem& files, const std::string& supla_dir,
                               BlockedReason reason);
// 0 also when the file is missing.
int RemoveBlockedReason(FileSystem& files, const std::string& supla_dir);
// Any lstat() result but ENOENT counts as present (RD-U6-6 step 1).
bool ResetJournalPresent(FileSystem& files, const std::string& supla_dir);

}  // namespace gateway

#endif  // SUPLA_SRC_STATE_FILES_H_
