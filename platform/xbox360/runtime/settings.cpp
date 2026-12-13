// The payload's settings, in ge360:\ge360.ini beside the .xex: one `name=0` or `name=1` a line. A missing file or
// line keeps the default; anything else in the file is left out when it's written again.

#include <cstdio>
#include <cstring>

#include "ge360/runtime.h"

extern "C" {
#include "xsdk/log.h"
}

namespace ge360 {
namespace {

struct Entry {
  const char* name;
  std::atomic<bool> Settings::*field;
};

constexpr Entry kEntries[] = {
    {"debug_menu", &Settings::debug_menu},
    {"ce_data_fixes", &Settings::ce_data_fixes},
};

}  // namespace

Settings& GetSettings() {
  static Settings settings;
  return settings;
}

void LoadSettings() {
  FILE* file = std::fopen(kSettingsPath, "r");
  if (!file) {
    xsdk_log_write("ge360: no %s yet; defaults", kSettingsPath);
    return;
  }
  char line[128];
  while (std::fgets(line, sizeof line, file)) {
    char* equals = std::strchr(line, '=');
    if (!equals) continue;
    *equals = '\0';
    for (const Entry& entry : kEntries) {
      if (std::strcmp(line, entry.name) == 0) (GetSettings().*entry.field).store(equals[1] == '1');
    }
  }
  std::fclose(file);
  xsdk_log_write("ge360: settings: debug_menu=%d ce_data_fixes=%d", GetSettings().debug_menu.load(),
                 GetSettings().ce_data_fixes.load());
}

bool SaveSettings() {
  FILE* file = std::fopen(kSettingsPath, "w");
  if (!file) {
    xsdk_log_write("ge360: can't write %s", kSettingsPath);
    return false;
  }
  for (const Entry& entry : kEntries) std::fprintf(file, "%s=%d\n", entry.name, (GetSettings().*entry.field).load());
  const bool ok = std::fclose(file) == 0;
  xsdk_log_write("ge360: settings saved (%s)", ok ? "ok" : "failed");
  return ok;
}

}  // namespace ge360
