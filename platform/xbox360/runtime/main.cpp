// The payload's start. The XEX's entry point is xsdk's xsdk_start (the patcher makes it so), which sets up xsdk's C
// and C++ runtime on the game's main thread and calls main(); main() gets the console ready for the game and then
// runs the game's own entry point, which never comes back.
//
//   1. the log (xsdk's, beside the .xex) says what was patched;
//   2. "ge360:" names the .xex's folder, for the payload's own files;
//   3. "game:" moves to the data folder beside the .xex, if there is one, so the game finds its files where the
//      release puts them (docs/xbox360.md, "On the console");
//   4. the settings load and the menu's thread starts;
//   5. the game's entry point runs, through ge360_guest_call, with the game's ABI.

#include <sys/stat.h>

#include <cstdio>
#include <cstdlib>
#include <cstring>

#include "ge360/ppc_context.h"
#include "ge360/runtime.h"

extern "C" {
#include "xsdk/kernel.h"
#include "xsdk/log.h"
}

// Filled in by tools/xex360/patch.py. In .data, so the patcher writes into bytes the image carries.
extern "C" {
__attribute__((used, section(".data.ge360_patch_info"))) ge360::PatchInfo ge360_patch_info = {0, 0, 0, 0, 0, 0, {0}};
}

namespace ge360 {

const PatchInfo& Info() { return ge360_patch_info; }

uint8_t* GuestBase() {
  uint8_t* base;
  __asm__ volatile("li %0,0" : "=r"(base));
  return base;
}

namespace {

constexpr size_t kPathBytes = 260;

NTSTATUS Link(const char* link, const char* target) {
  ANSI_STRING name = {static_cast<uint16_t>(std::strlen(link)), static_cast<uint16_t>(std::strlen(link) + 1), link};
  ANSI_STRING to = {static_cast<uint16_t>(std::strlen(target)), static_cast<uint16_t>(std::strlen(target) + 1),
                    target};
  ObDeleteSymbolicLink(&name);
  return ObCreateSymbolicLink(&name, &to);
}

// "\Device\Harddisk0\Partition1\GoldenEye360\default.xex" -> "\Device\Harddisk0\Partition1\GoldenEye360".
bool ImageFolder(char* folder) {
  const char* image = ExLoadedImageName;
  if (!image || !*image) return false;
  std::snprintf(folder, kPathBytes, "%s", image);
  char* slash = std::strrchr(folder, '\\');
  if (!slash) return false;
  *slash = '\0';
  return true;
}

void SetUpDrives() {
  char folder[kPathBytes];
  if (!ImageFolder(folder)) {
    xsdk_log_write("ge360: no image path; game: and ge360: stay as they are");
    return;
  }
  NTSTATUS status = Link("\\??\\ge360:", folder);
  xsdk_log_write("ge360: ge360: -> %s (0x%08X)", folder, static_cast<unsigned>(status));

  char data[kPathBytes];
  std::snprintf(data, sizeof data, "%s\\data", folder);
  struct stat info;
  if (stat(data, &info) != 0 || !S_ISDIR(info.st_mode)) {
    xsdk_log_write("ge360: no data folder at %s; the game's files are beside the .xex", data);
    return;
  }
  status = Link("\\??\\game:", data);
  xsdk_log_write("ge360: game: -> %s (0x%08X)", data, static_cast<unsigned>(status));
}

}  // namespace
}  // namespace ge360

int main(int, char**) {
  const ge360::PatchInfo& info = ge360::Info();
  if (info.magic != ge360::kPatchInfoMagic || !info.game_entry) {
    xsdk_log_write("ge360: this payload hasn't been patched into a game (tools/xex360/patch.py); nothing to run");
    return 1;
  }
  char sha1[41];
  for (int i = 0; i < 20; i++) std::snprintf(sha1 + 2 * i, 3, "%02x", info.game_sha1[i]);
  xsdk_log_write("ge360: GoldenEye 360 " GE360_VERSION ", game image %08X+%X (sha1 %s), payload at %08X, %u hooks",
                 static_cast<unsigned>(info.game_base), static_cast<unsigned>(info.game_size), sha1,
                 static_cast<unsigned>(info.payload_base), static_cast<unsigned>(info.native_hooks));

  ge360::SetUpDrives();
  ge360::LoadSettings();
  ge360::StartMenuThread();

  xsdk_log_write("ge360: starting the game at %08X", static_cast<unsigned>(info.game_entry));
  PPCContext ctx{};
  ge360_guest_call(&ctx, info.game_entry);
  // The game ends the title itself; should its entry return, end it as a title would.
  xsdk_log_write("ge360: the game's entry point returned %u", static_cast<unsigned>(ctx.r3.u32));
  return static_cast<int>(ctx.r3.u32);
}
