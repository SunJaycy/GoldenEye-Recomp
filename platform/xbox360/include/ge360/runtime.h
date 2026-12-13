// The payload's own runtime: what main.cpp sets up before the game starts, and what the hooks share.

#pragma once

#include <atomic>
#include <cstdint>

namespace ge360 {

// What tools/xex360/patch.py writes into the payload (patch.py, PATCH_INFO_MAGIC and the struct it packs).
struct PatchInfo {
  uint32_t magic;          // 0x47453336, "GE36", once patched
  uint32_t game_entry;     // the game's own entry point, which main() calls
  uint32_t game_base;
  uint32_t game_size;
  uint32_t payload_base;
  uint32_t native_hooks;
  uint8_t game_sha1[20];
};
inline constexpr uint32_t kPatchInfoMagic = 0x47453336u;
const PatchInfo& Info();

// The game's memory as the PC code's `base`: the console's addresses are the game's, so base is zero. Shared code
// written for the PC (src/ge_ce_patches.cpp) takes it and adds addresses to it; this hands it a zero the compiler
// can't see through, so it doesn't reason about a null pointer.
uint8_t* GuestBase();

struct Settings {
  std::atomic<bool> debug_menu{false};    // LB opens the game's hidden debug menu (ge_debug_menu on the PC)
  std::atomic<bool> ce_data_fixes{true};  // the CE level and setup fixes, applied at the first input poll
};
Settings& GetSettings();
void LoadSettings();
bool SaveSettings();

// Back + Start on controller 1 asks for the menu; a thread of the payload's shows it with XAM's dialogs, over the
// game, which keeps running.
void RequestMenu();
void StartMenuThread();

// Where the payload's files live: the folder the .xex was started from, as "ge360:".
inline constexpr const char* kSettingsPath = "ge360:\\ge360.ini";

}  // namespace ge360
