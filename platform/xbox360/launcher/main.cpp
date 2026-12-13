// GoldenEye 360's default.xex: the launcher. It holds no game code. On start it
//
//   1. reads your game, data\default.xex beside it (decrypted: docs/xbox360.md, "Your game files");
//   2. if goldeneye.xex beside it was made from these same files by this same build (goldeneye.stamp says), starts it;
//   3. otherwise makes it: the payload and the hook plan built into this launcher, patched into your game by the
//      patcher (platform/xbox360/patcher, the same as tools/xex360/patch.py, byte for byte), and starts it.
//
// So the folder works as Cruis'n USA's does: your files in data\, default.xex started from Aurora. The first start (and
// the first after a new build or other game files) takes a few seconds more; ge360_patch_report.txt says what was
// done at each hook. goldeneye.xex then runs the game natively, the payload in it pointing game: at data\.

#include <cstdio>
#include <cstring>
#include <string>
#include <vector>

#include "patcher.h"

extern "C" {
#include "xsdk/gpu.h"
#include "xsdk/kernel.h"
#include "xsdk/log.h"
#include "xsdk/present.h"
#include "xsdk/text.h"
#include "xsdk/xam.h"

// launcher/embed.S: the payload and its plan, from this build.
extern const uint8_t ge360_embedded_payload[], ge360_embedded_payload_end[];
extern const char ge360_embedded_plan[], ge360_embedded_plan_end[];
}

namespace {

constexpr const char* kGame = "game:\\data\\default.xex";
constexpr const char* kOut = "game:\\goldeneye.xex";
constexpr const char* kOutPartial = "game:\\goldeneye.xex.part";
constexpr const char* kStamp = "game:\\goldeneye.stamp";
constexpr const char* kReport = "game:\\ge360_patch_report.txt";
constexpr uint32_t kBackground = 0xFF0E1216, kWhite = 0xFFFFFFFF, kGrey = 0xFFA0A8B0, kRed = 0xFFFF6060;

// --- the screen ---------------------------------------------------------------------------------------------------

bool screen = false;
uint32_t width = 0, height = 0;

void OpenScreen() {
  if (!NT_SUCCESS(xsdk_gpu_open())) return;
  if (!NT_SUCCESS(xsdk_text_open())) return;
  screen = NT_SUCCESS(xsdk_present_open(XSDK_DISPLAY_720P, 2, 1, &width, &height));
}

// One frame: a title, lines of text under it, and a footer.
void Frame(const char* title, const std::string& body, uint32_t body_colour, const char* footer) {
  if (!screen) return;
  uint32_t address;
  if (!NT_SUCCESS(xsdk_present_begin(&address, 1000))) return;
  xsdk_gpu_set_target(width, height);
  const int32_t left = int32_t(width) / 10, top = int32_t(height) / 6;
  xsdk_text_draw(left, top, 3, kWhite, title);
  xsdk_text_draw(left, top + 90, 1, body_colour, body.c_str());
  if (footer) xsdk_text_draw(left, int32_t(height) - top, 1, kGrey, footer);
  xsdk_gpu_resolve(address, width, height, kBackground);
  xsdk_present_end();
}

void Show(const char* title, const std::string& body, uint32_t colour = kGrey, const char* footer = nullptr) {
  // Both front buffers, so the frame stays up while the CPU works.
  for (int i = 0; i < 3; i++) Frame(title, body, colour, footer);
}

bool AnyButton() {
  for (uint32_t user = 0; user < 4; user++) {
    INPUT_STATE state;
    if (XamInputGetState(user, 0, &state) == 0 &&
        (state.gamepad.buttons & (INPUT_GAMEPAD_A | INPUT_GAMEPAD_B | INPUT_GAMEPAD_START | INPUT_GAMEPAD_BACK)))
      return true;
  }
  return false;
}

// An error stays up until a button, then the launcher ends (back to the dashboard).
int Stop(const std::string& message) {
  xsdk_log_write("launcher: %s", message.c_str());
  if (!screen) return 1;
  while (AnyButton()) Frame("GoldenEye 360", message, kRed, "Press A to go back.");
  while (!AnyButton()) Frame("GoldenEye 360", message, kRed, "Press A to go back.");
  return 1;
}

// --- files --------------------------------------------------------------------------------------------------------

bool ReadFile(const char* path, std::vector<uint8_t>& out) {
  FILE* file = std::fopen(path, "rb");
  if (!file) return false;
  std::fseek(file, 0, SEEK_END);
  const long size = std::ftell(file);
  std::fseek(file, 0, SEEK_SET);
  out.resize(size > 0 ? size_t(size) : 0);
  const bool ok = size >= 0 && std::fread(out.data(), 1, out.size(), file) == out.size();
  std::fclose(file);
  return ok;
}

bool WriteFile(const char* path, const void* data, size_t size) {
  FILE* file = std::fopen(path, "wb");
  if (!file) return false;
  const bool ok = std::fwrite(data, 1, size, file) == size;
  return std::fclose(file) == 0 && ok;
}

std::string ReadText(const char* path) {
  std::vector<uint8_t> bytes;
  if (!ReadFile(path, bytes)) return {};
  return std::string(bytes.begin(), bytes.end());
}

std::string Digest(const void* data, size_t size) {
  ge360::patcher::Sha1 sha;
  sha.Update(data, size);
  const auto digest = sha.Final();
  return ge360::patcher::Hex(digest.data(), digest.size());
}

}  // namespace

int main(int, char**) {
  xsdk_log_write("launcher: GoldenEye 360 " GE360_VERSION);
  OpenScreen();
  Show("GoldenEye 360", "Reading your game...");

  std::vector<uint8_t> game;
  if (!ReadFile(kGame, game))
    return Stop("No data\\default.xex.\n\n"
                "Put your GoldenEye 007 files in the data folder beside this default.xex,\n"
                "with default.xex among them decrypted (README.txt):\n\n"
                "    xextool -e u -c u -o data\\default.xex <your default.xex>");

  const std::vector<uint8_t> payload(ge360_embedded_payload, ge360_embedded_payload_end);
  const std::string plan(ge360_embedded_plan, ge360_embedded_plan_end);
  const std::string stamp = Digest(game.data(), game.size()) + " " + Digest(payload.data(), payload.size()) + " " +
                            Digest(plan.data(), plan.size()) + " " GE360_VERSION "\n";

  std::vector<uint8_t> existing;
  if (ReadText(kStamp) == stamp && ReadFile(kOut, existing) && !existing.empty()) {
    xsdk_log_write("launcher: goldeneye.xex is up to date");
  } else {
    Show("GoldenEye 360", "Preparing GoldenEye for this console.\n\n"
                          "This happens on the first start and after an update; it takes a few seconds.");
    ge360::patcher::Result result;
    try {
      result = ge360::patcher::Patch(game, payload, plan);
    } catch (const ge360::patcher::PatchError& error) {
      return Stop(std::string("Your default.xex can't be patched:\n\n") + error.what());
    }
    std::string report;
    for (const std::string& line : result.report) {
      report += line + "\n";
      xsdk_log_write("launcher: %s", line.c_str());
    }
    WriteFile(kReport, report.data(), report.size());
    std::remove(kStamp);
    if (!WriteFile(kOutPartial, result.xex.data(), result.xex.size()))
      return Stop("Couldn't write goldeneye.xex beside this default.xex: is the drive full or read-only?");
    std::remove(kOut);
    if (std::rename(kOutPartial, kOut) != 0) return Stop("Couldn't put goldeneye.xex in place.");
    WriteFile(kStamp, stamp.data(), stamp.size());
  }
  existing.clear();
  game.clear();
  game.shrink_to_fit();

  Show("GoldenEye 360", "Starting GoldenEye...");
  xsdk_log_write("launcher: launching %s", kOut);
  if (xsdk_launch(kOut, nullptr, 0) != 0) return Stop("Couldn't start goldeneye.xex.");
  return 0;
}
