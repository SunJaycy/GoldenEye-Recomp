// The XEX patcher in C++: tools/xex360/patch.py, for the launcher to run on the console. It reads your decrypted
// default.xex, adds the payload after its image, writes each hook in the plan and writes the XEX the console starts.
//
// tools/xex360 is the reference and its docs say what each step does and why. The host tests build this file for the
// PC and require the same bytes and the same report as patch.py, so keep the two in step.
#pragma once

#include <cstdint>
#include <stdexcept>
#include <string>
#include <vector>

#include "sha1.h"

namespace ge360::patcher {

struct PatchError : std::runtime_error {
  using std::runtime_error::runtime_error;
};

struct Result {
  std::vector<uint8_t> xex;
  std::vector<std::string> report;
};

// game: an unencrypted XEX2, whole or zero-run compressed. payload: ge360_payload.elf. plan: ge360_plan.txt, one hook a
// line, as tools/xex360/hooks.py's plan_text writes it.
Result Patch(const std::vector<uint8_t>& game, const std::vector<uint8_t>& payload, const std::string& plan);

Sha1Digest Sha1Of(const std::vector<uint8_t>& data);
std::string Hex(const uint8_t* data, size_t size);

}  // namespace ge360::patcher
