// The GoldenEye 360 menu: Back + Start on controller 1. The console's own dialogs (XAM's message box, the Guide's
// renderer) draw it over the game, so the game's Xenos frames are never touched; the game keeps running under it,
// and XAM holds the controller's input while it's open, as the Guide does.
//
// The PC's pause menu (src/ge_menu.cpp) is Dear ImGui drawn by the PC runtime's presenter; its tabs that apply to the
// console are here, as message boxes of three buttons.

#include <pthread.h>
#include <time.h>

#include <cstdio>
#include <cstring>

#include "ge360/runtime.h"

extern "C" {
#include "xsdk/kernel.h"
#include "xsdk/log.h"
#include "xsdk/xam.h"
}

namespace ge360 {
namespace {

constexpr uint32_t kUser = 0;  // controller 1, whose pad the game reads at GE_PAD0
constexpr size_t kTextChars = 512;

std::atomic<bool> menu_requested{false};

void Utf16(const char* text, uint16_t* out, size_t chars) {
  size_t i = 0;
  for (; text[i] && i + 1 < chars; i++) out[i] = static_cast<uint8_t>(text[i]);
  out[i] = 0;
}

// One message box; the button pressed, or -1 for B or a failure.
int Ask(const char* title, const char* text, const char* const* buttons, uint32_t count) {
  static uint16_t title16[64], text16[kTextChars], buttons16[3][32];
  const uint16_t* button_pointers[3];
  Utf16(title, title16, 64);
  Utf16(text, text16, kTextChars);
  for (uint32_t i = 0; i < count && i < 3; i++) {
    Utf16(buttons[i], buttons16[i], 32);
    button_pointers[i] = buttons16[i];
  }
  XAM_OVERLAPPED overlapped;
  uint32_t pressed = 0;
  uint32_t result = xsdk_xam_message_box(kUser, title16, text16, button_pointers, count, &pressed, &overlapped);
  while (result == ERROR_IO_PENDING || result == ERROR_IO_INCOMPLETE)
    result = xsdk_xam_wait(&overlapped, 100, nullptr);
  if (result != ERROR_SUCCESS) return -1;
  return static_cast<int>(pressed);
}

const char* OnOff(bool value) { return value ? "On" : "Off"; }

void ShowMenu() {
  Settings& settings = GetSettings();
  for (;;) {
    char text[kTextChars];
    std::snprintf(text, sizeof text,
                  "Debug menu: %s\n"
                  "  With it on, LB in the game opens the game's hidden debug menu.\n\n"
                  "Community Edition level fixes: %s\n"
                  "  Fog, setups, portals and MP weapon sets; applied when the game starts, so a change takes "
                  "effect after a restart. The CE code fixes are always in.\n\n"
                  "GoldenEye 360 " GE360_VERSION ", %u hooks",
                  OnOff(settings.debug_menu), OnOff(settings.ce_data_fixes),
                  static_cast<unsigned>(Info().native_hooks));
    char debug[32], fixes[32];
    std::snprintf(debug, sizeof debug, "Debug menu: %s", OnOff(!settings.debug_menu));
    std::snprintf(fixes, sizeof fixes, "Level fixes: %s", OnOff(!settings.ce_data_fixes));
    const char* buttons[] = {debug, fixes, "Close"};
    switch (Ask("GoldenEye 360", text, buttons, 3)) {
      case 0:
        settings.debug_menu = !settings.debug_menu;
        SaveSettings();
        continue;
      case 1:
        settings.ce_data_fixes = !settings.ce_data_fixes;
        SaveSettings();
        continue;
      default:
        return;
    }
  }
}

void* MenuThread(void*) {
  for (;;) {
    if (menu_requested.exchange(false)) {
      xsdk_log_write("ge360: menu");
      ShowMenu();
      menu_requested = false;  // the chord held while the box opened
    }
    const timespec wait = {0, 50 * 1000 * 1000};
    nanosleep(&wait, nullptr);
  }
  return nullptr;
}

}  // namespace

void RequestMenu() { menu_requested = true; }

void StartMenuThread() {
  pthread_t thread;
  if (pthread_create(&thread, nullptr, MenuThread, nullptr) == 0) {
    pthread_detach(thread);
  } else {
    xsdk_log_write("ge360: the menu thread didn't start");
  }
}

}  // namespace ge360
