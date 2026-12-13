// SHA-1 (FIPS 180-4), for the XEX's page, import and header digests. Plain C++, so the launcher and the host tests
// run the same code.
#pragma once

#include <array>
#include <cstddef>
#include <cstdint>

namespace ge360::patcher {

using Sha1Digest = std::array<uint8_t, 20>;

class Sha1 {
 public:
  Sha1();
  void Update(const void* data, size_t size);
  Sha1Digest Final();

 private:
  void Block(const uint8_t* block);
  uint32_t h_[5];
  uint8_t buffer_[64];
  size_t buffered_ = 0;
  uint64_t length_ = 0;
};

}  // namespace ge360::patcher
