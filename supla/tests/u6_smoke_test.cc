// SPDX-License-Identifier: MIT
// U6 plan Step 1: the u6_tests target builds, links gateway_core and is found by ctest.

#include <gtest/gtest.h>

#include "log.h"

namespace gateway {
namespace {

TEST(U6Smoke, TargetLinksGatewayCore) { EXPECT_STREQ(LevelName(Level::kInfo), "INFO"); }

}  // namespace
}  // namespace gateway
