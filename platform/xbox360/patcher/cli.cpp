// The console's patcher on the PC, for the tests that hold it to tools/xex360/patch.py:
//   ge360_patch GAME.xex PAYLOAD.elf PLAN.txt OUT.xex REPORT.txt
#include <cstdio>
#include <fstream>
#include <iterator>
#include <string>
#include <vector>

#include "patcher.h"

static std::vector<uint8_t> ReadFile(const char* path) {
  std::ifstream in(path, std::ios::binary);
  return std::vector<uint8_t>(std::istreambuf_iterator<char>(in), {});
}

int main(int argc, char** argv) {
  if (argc != 6) {
    std::fprintf(stderr, "usage: ge360_patch GAME.xex PAYLOAD.elf PLAN.txt OUT.xex REPORT.txt\n");
    return 2;
  }
  const std::vector<uint8_t> plan = ReadFile(argv[3]);
  try {
    const auto result = ge360::patcher::Patch(ReadFile(argv[1]), ReadFile(argv[2]), std::string(plan.begin(), plan.end()));
    std::ofstream(argv[4], std::ios::binary).write(reinterpret_cast<const char*>(result.xex.data()), result.xex.size());
    std::ofstream report(argv[5]);
    for (const auto& line : result.report) report << line << "\n";
  } catch (const ge360::patcher::PatchError& error) {
    std::fprintf(stderr, "xex360: %s\n", error.what());
    return 1;
  }
  return 0;
}
