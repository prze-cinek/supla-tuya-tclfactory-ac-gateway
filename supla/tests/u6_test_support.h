// SPDX-License-Identifier: MIT
// Test seams of U6 (NFR4.13): a FileSystem on a real temporary directory that can
// fail any call and counts them, and a capture of the log lines on stdout.

#ifndef SUPLA_TESTS_U6_TEST_SUPPORT_H_
#define SUPLA_TESTS_U6_TEST_SUPPORT_H_

#include <sys/stat.h>

#include <fstream>
#include <iostream>
#include <map>
#include <sstream>
#include <string>
#include <utility>
#include <vector>

#include "state_files.h"

namespace gateway::testing {

enum class Op {
  kOpen,
  kWrite,
  kFchmod,
  kFsync,
  kRename,
  kUnlink,
  kExists,
  kRead,
  kSyncDirectory,
  kList,
  kMkdir,
  kChmod,
};

// PosixFileSystem with injected errors. A failure applies to every call of that
// operation whose path contains path_part (calls without a path always match).
class FaultyFileSystem : public PosixFileSystem {
 public:
  void Fail(Op op, int error, const std::string& path_part = "") {
    failures_[op] = Failure{error, path_part};
  }
  void Clear() { failures_.clear(); }
  [[nodiscard]] int Count(Op op) const {
    const auto found = counts_.find(op);
    return found == counts_.end() ? 0 : found->second;
  }
  // Successful calls of op whose path contains path_part.
  [[nodiscard]] int CountFor(Op op, const std::string& path_part) const {
    int count = 0;
    for (const auto& [called, path] : calls_) {
      if (called == op && path.find(path_part) != std::string::npos) {
        ++count;
      }
    }
    return count;
  }

  int Open(const std::string& path, int flags, mode_t mode, int* descriptor) override {
    if (const int error = Injected(Op::kOpen, path); error != 0) {
      *descriptor = -1;
      return error;
    }
    return PosixFileSystem::Open(path, flags, mode, descriptor);
  }
  int WriteAll(int descriptor, const std::string& data) override {
    const int error = Injected(Op::kWrite, "");
    return error != 0 ? error : PosixFileSystem::WriteAll(descriptor, data);
  }
  int Fchmod(int descriptor, mode_t mode) override {
    const int error = Injected(Op::kFchmod, "");
    return error != 0 ? error : PosixFileSystem::Fchmod(descriptor, mode);
  }
  int Fsync(int descriptor) override {
    const int error = Injected(Op::kFsync, "");
    return error != 0 ? error : PosixFileSystem::Fsync(descriptor);
  }
  int Rename(const std::string& from, const std::string& to) override {
    const int error = Injected(Op::kRename, to);
    return error != 0 ? error : PosixFileSystem::Rename(from, to);
  }
  int Unlink(const std::string& path) override {
    const int error = Injected(Op::kUnlink, path);
    return error != 0 ? error : PosixFileSystem::Unlink(path);
  }
  int Exists(const std::string& path) override {
    const int error = Injected(Op::kExists, path);
    return error != 0 ? error : PosixFileSystem::Exists(path);
  }
  int ReadAll(const std::string& path, std::string* content) override {
    const int error = Injected(Op::kRead, path);
    return error != 0 ? error : PosixFileSystem::ReadAll(path, content);
  }
  int SyncDirectory(const std::string& directory) override {
    const int error = Injected(Op::kSyncDirectory, directory);
    return error != 0 ? error : PosixFileSystem::SyncDirectory(directory);
  }
  int ListDirectory(const std::string& directory, std::vector<std::string>* names) override {
    const int error = Injected(Op::kList, directory);
    return error != 0 ? error : PosixFileSystem::ListDirectory(directory, names);
  }
  int MakeDirectory(const std::string& directory, mode_t mode) override {
    const int error = Injected(Op::kMkdir, directory);
    return error != 0 ? error : PosixFileSystem::MakeDirectory(directory, mode);
  }
  int Chmod(const std::string& path, mode_t mode) override {
    const int error = Injected(Op::kChmod, path);
    return error != 0 ? error : PosixFileSystem::Chmod(path, mode);
  }

 private:
  struct Failure {
    int error = 0;
    std::string path_part;
  };

  int Injected(Op op, const std::string& path) {
    const auto found = failures_.find(op);
    if (found != failures_.end() &&
        (path.empty() || path.find(found->second.path_part) != std::string::npos)) {
      return found->second.error;
    }
    ++counts_[op];
    calls_.emplace_back(op, path);
    return 0;
  }

  std::map<Op, Failure> failures_;
  std::map<Op, int> counts_;
  std::vector<std::pair<Op, std::string>> calls_;
};

// Redirects std::cout (where Log() writes) for the lifetime of the object.
class CaptureLog {
 public:
  CaptureLog() : previous_(std::cout.rdbuf(buffer_.rdbuf())) {}
  ~CaptureLog() { std::cout.rdbuf(previous_); }
  CaptureLog(const CaptureLog&) = delete;
  CaptureLog& operator=(const CaptureLog&) = delete;
  CaptureLog(CaptureLog&&) = delete;
  CaptureLog& operator=(CaptureLog&&) = delete;

  [[nodiscard]] std::string Text() const { return buffer_.str(); }
  // Lines that contain every given part.
  [[nodiscard]] int Lines(const std::string& part, const std::string& other = "") const {
    std::istringstream lines(buffer_.str());
    int count = 0;
    for (std::string line; std::getline(lines, line);) {
      if (line.find(part) != std::string::npos && line.find(other) != std::string::npos) {
        ++count;
      }
    }
    return count;
  }

 private:
  std::ostringstream buffer_;
  std::streambuf* previous_;
};

inline std::string ReadText(const std::string& path) {
  std::ifstream file(path, std::ios::binary);
  std::stringstream content;
  content << file.rdbuf();
  return content.str();
}

inline void WriteText(const std::string& path, const std::string& content) {
  std::ofstream file(path, std::ios::binary | std::ios::trunc);
  file << content;
}

inline bool PathExists(const std::string& path) {
  struct stat info {};
  return lstat(path.c_str(), &info) == 0;
}

inline unsigned ModeOf(const std::string& path) {
  struct stat info {};
  if (lstat(path.c_str(), &info) != 0) {
    return 0;
  }
  return info.st_mode & 0777U;
}

// Names in a directory (without . and ..).
inline std::vector<std::string> NamesIn(const std::string& directory) {
  std::vector<std::string> names;
  static_cast<void>(PosixFileSystem().ListDirectory(directory, &names));
  return names;
}

}  // namespace gateway::testing

#endif  // SUPLA_TESTS_U6_TEST_SUPPORT_H_
