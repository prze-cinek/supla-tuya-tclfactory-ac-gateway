// SPDX-License-Identifier: MIT
// ModeMap: the one place that maps device modes to SUPLA HVAC modes
// (U6 BR2.1, BR2.4, BR3.8; PD-U6-4, SCD-U6-2).
//
//   cool -> COOL, heat -> HEAT, auto -> HEAT_COOL   shown in SUPLA
//   dry  -> DRY,  fan  -> FAN_ONLY                   not available (decision 1B)
//
// supla-device v26.12 has empty setDrySupported/setFanSupported and refuses a DRY
// or FAN_ONLY mode, so a confirmed dry or fan is shown as OFF with shadow_off set:
// that OFF is not a change from the user and gives no command (BR3.8). When the
// library offers DRY and FAN_ONLY, setting `available` in their two rows of
// kModes (mode_map.cc) is the whole change.

#ifndef SUPLA_SRC_MODE_MAP_H_
#define SUPLA_SRC_MODE_MAP_H_

#include <map>
#include <optional>
#include <string>

#include "bridge_client.h"

namespace gateway {

struct ModeInfo {
  const char* name;  // mode of the device model (C2)
  int supla_mode;    // SUPLA_HVAC_MODE_*
  bool available;    // the HVAC channel can show and select it
};

// What the HVAC channel shows for a confirmed mode.
struct ShownMode {
  bool known = false;       // false: BR2.4, keep the last known mode
  int supla_mode = 0;       // SUPLA_HVAC_MODE_* (OFF for dry and fan)
  bool shadow_off = false;  // a mode SUPLA cannot show (decision 1B)
};

class ModeMap {
 public:
  // Any known mode name, available or not.
  static const ModeInfo* ByName(const std::string& name);
  // Only modes the channel can show; nullopt for OFF, NOT_SET, DRY, FAN_ONLY.
  static std::optional<std::string> NameOf(int supla_mode);
  static ShownMode Show(const std::string& name);
  // True while the device confirms {power: true, mode: dry|fan} (BR3.8).
  static bool IsShadowOff(const HvacState& confirmed);
  // The profile offers the mode: the "mode" capability lists it, or lists nothing.
  static bool ProfileOffers(const std::map<std::string, Capability>& capabilities, int supla_mode);
};

}  // namespace gateway

#endif  // SUPLA_SRC_MODE_MAP_H_
