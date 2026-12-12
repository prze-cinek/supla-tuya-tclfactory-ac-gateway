// SPDX-License-Identifier: MIT
#include "mode_map.h"

#include <supla-common/proto.h>

#include <algorithm>
#include <array>
#include <string>

namespace gateway {
namespace {

constexpr std::array<ModeInfo, 5> kModes = {{
    {"cool", SUPLA_HVAC_MODE_COOL, true},
    {"heat", SUPLA_HVAC_MODE_HEAT, true},
    {"auto", SUPLA_HVAC_MODE_HEAT_COOL, true},
    {"dry", SUPLA_HVAC_MODE_DRY, false},
    {"fan", SUPLA_HVAC_MODE_FAN_ONLY, false},
}};

}  // namespace

const ModeInfo* ModeMap::ByName(const std::string& name) {
  const auto* const found = std::find_if(
      kModes.begin(), kModes.end(), [&name](const ModeInfo& mode) { return name == mode.name; });
  return found == kModes.end() ? nullptr : &*found;
}

std::optional<std::string> ModeMap::NameOf(int supla_mode) {
  for (const auto& mode : kModes) {
    if (mode.supla_mode == supla_mode && mode.available) {
      return std::string(mode.name);
    }
  }
  return std::nullopt;
}

ShownMode ModeMap::Show(const std::string& name) {
  ShownMode shown;
  const ModeInfo* mode = ByName(name);
  if (mode == nullptr) {
    return shown;
  }
  shown.known = true;
  shown.shadow_off = !mode->available;
  shown.supla_mode = mode->available ? mode->supla_mode : SUPLA_HVAC_MODE_OFF;
  return shown;
}

bool ModeMap::IsShadowOff(const HvacState& confirmed) {
  return confirmed.power.value_or(false) && confirmed.mode && Show(*confirmed.mode).shadow_off;
}

bool ModeMap::ProfileOffers(const std::map<std::string, Capability>& capabilities, int supla_mode) {
  const auto name = NameOf(supla_mode);
  if (!name) {
    return false;
  }
  const auto found = capabilities.find("mode");
  if (found == capabilities.end() || found->second.values.empty()) {
    return true;
  }
  const auto& values = found->second.values;
  return std::find(values.begin(), values.end(), *name) != values.end();
}

}  // namespace gateway
