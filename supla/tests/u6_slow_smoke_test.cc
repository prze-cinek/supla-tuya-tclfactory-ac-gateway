// SPDX-License-Identifier: MIT
// U6 plan Step 1: the u6_slow_tests target (prefix u6slow_, `make test-slow`, outside
// `make check`). The slow tests with the real clock and disk come in plan Step 6.

#include <gtest/gtest.h>

#include "log.h"

namespace gateway {
namespace {

TEST(U6SlowSmoke, TargetLinksGatewayCore) { EXPECT_STREQ(LevelName(Level::kError), "ERROR"); }

}  // namespace
}  // namespace gateway
