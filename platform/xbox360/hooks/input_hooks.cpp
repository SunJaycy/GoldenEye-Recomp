// The input poll and the debug-menu gate, on the console.
//
// ge_inject_keyboard's site (0x823B25E4, after XamInputGetState fills the slot-0 pad) is where the PC applies the CE
// data fixes once and adds keyboard and mouse. The console has the controller only, so here it applies the data fixes
// at the same moment and watches for Back + Start, the GoldenEye 360 menu.

#include "ge360/guest.h"
#include "ge360/runtime.h"
#include "ge360_hooks_decl.h"

extern "C" {
#include "xsdk/log.h"
}

void ge_apply_ce_data_patches(uint8_t* base);  // src/ge_ce_patches.cpp

namespace ge360::hooks {
namespace {

constexpr uint32_t GE_PAD0 = 0x830C8B9Cu;  // unk_830C8B9C, the slot-0 pad (src/ge_hooks.cpp)
constexpr uint16_t BTN_START = 0x0010, BTN_BACK = 0x0020;
constexpr uint16_t kMenuChord = BTN_START | BTN_BACK;

bool data_fixes_done = false;
bool chord_was_down = false;

}  // namespace

void ge360_input_poll(PPCContext&, PPCRegister&) {
  if (!data_fixes_done) {
    data_fixes_done = true;
    if (GetSettings().ce_data_fixes) {
      ge_apply_ce_data_patches(GuestBase());
      xsdk_log_write("ge360: CE data fixes applied");
    } else {
      xsdk_log_write("ge360: CE data fixes off (ge360.ini)");
    }
  }

  const uint16_t buttons = LD16(GE_PAD0);
  const bool chord = (buttons & kMenuChord) == kMenuChord;
  if (chord) {
    // The game sees neither, so the chord doesn't also pause it.
    ST16(GE_PAD0, static_cast<uint16_t>(buttons & ~kMenuChord));
    if (!chord_was_down) RequestMenu();
  }
  chord_was_down = chord;
}

bool ge_debug_gate(PPCContext&, PPCRegister& r30) {
  return GetSettings().debug_menu.load(std::memory_order_relaxed) && (r30.u32 & 0x100u) == 0u;
}

}  // namespace ge360::hooks
