// SPDX-License-Identifier: MIT
// Redaction and the log line format of the SUPLA process (SD4, NFR9.2).

#include "log.h"

#include <gtest/gtest.h>
#include <syslog.h>

#include <iostream>
#include <sstream>
#include <string>

namespace gateway {
namespace {

class CaptureStdout {
 public:
  CaptureStdout() : previous_(std::cout.rdbuf(buffer_.rdbuf())) {}
  ~CaptureStdout() { std::cout.rdbuf(previous_); }
  CaptureStdout(const CaptureStdout&) = delete;
  CaptureStdout& operator=(const CaptureStdout&) = delete;
  CaptureStdout(CaptureStdout&&) = delete;
  CaptureStdout& operator=(CaptureStdout&&) = delete;
  std::string Text() const { return buffer_.str(); }

 private:
  std::stringstream buffer_;
  std::streambuf* previous_;
};

TEST(RedactorTest, ReplacesValuesEverywhereAndIgnoresShortOnes) {
  Redactor redactor;
  redactor.Add("abc");
  redactor.Add("secret");
  redactor.Add("secret-long");
  redactor.Add("secret");
  EXPECT_EQ(redactor.Size(), 2U);
  EXPECT_EQ(redactor.Redact("abc secret-long xsecretx"), "abc [REDACTED] x[REDACTED]x");
}

TEST(LogFormat, LevelsAndLine) {
  EXPECT_EQ(ParseLevel("debug"), Level::kDebug);
  EXPECT_EQ(ParseLevel("WARNING"), Level::kWarning);
  EXPECT_EQ(ParseLevel("Error"), Level::kError);
  EXPECT_EQ(ParseLevel("loud"), Level::kInfo);
  EXPECT_EQ(ParseLevel(nullptr), Level::kInfo);
  EXPECT_STREQ(LevelName(Level::kDebug), "DEBUG");
  EXPECT_STREQ(LevelName(Level::kWarning), "WARNING");
  EXPECT_STREQ(LevelName(Level::kError), "ERROR");
  EXPECT_STREQ(LevelName(Level::kInfo), "INFO");
  EXPECT_EQ(LevelFromPriority(LOG_ERR), Level::kError);
  EXPECT_EQ(LevelFromPriority(LOG_CRIT), Level::kError);
  EXPECT_EQ(LevelFromPriority(LOG_WARNING), Level::kWarning);
  EXPECT_EQ(LevelFromPriority(LOG_INFO), Level::kInfo);
  EXPECT_EQ(LevelFromPriority(LOG_DEBUG), Level::kDebug);
  EXPECT_EQ(FormatLine("T", Level::kInfo, "bridge", "  connected \n"),
            "T supla INFO bridge connected");
  EXPECT_EQ(FormatLine("T", Level::kInfo, "bridge", "   "), "T supla INFO bridge ");
  const auto stamp = UtcTimestamp();
  EXPECT_EQ(stamp.size(), 24U);
  EXPECT_EQ(stamp.back(), 'Z');
}

TEST(LogOutput, LibraryLinesAreRedactedAndFiltered) {
  GlobalRedactor().Clear();
  GlobalRedactor().Add("0123456789ABCDEF");
  SetLogLevel(Level::kInfo);
  CaptureStdout capture;
  supla_vlog(LOG_INFO, "  GUID: 0123456789ABCDEF");
  supla_vlog(LOG_DEBUG, "hidden debug line");
  supla_vlog(LOG_INFO, nullptr);
  Log(Level::kWarning, "app", "visible warning");
  const std::string text = capture.Text();
  EXPECT_NE(text.find(" supla INFO supla-device GUID: [REDACTED]\n"), std::string::npos);
  EXPECT_EQ(text.find("0123456789ABCDEF"), std::string::npos);
  EXPECT_EQ(text.find("hidden debug line"), std::string::npos);
  EXPECT_NE(text.find(" supla WARNING app visible warning"), std::string::npos);
  SetLogLevel(Level::kDebug);
  EXPECT_EQ(GetLogLevel(), Level::kDebug);
  SetLogLevel(Level::kInfo);
  GlobalRedactor().Clear();
}

}  // namespace
}  // namespace gateway
