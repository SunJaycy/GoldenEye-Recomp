// The game's memory, from the console's hooks.
//
// On the PC guest memory is a 4 GB block at `base`, little-endian host order outside it, so every access adds base
// and byte-swaps. On the console the game's addresses are the payload's own and the CPU is big-endian: an access is a
// plain load or store. These keep the PC hooks' names (ge_hooks.cpp's LD32, ST32, ...) so ported hooks read the same.

#pragma once

#include <cstdint>
#include <cstring>

namespace ge360 {

template <typename T>
inline T* At(uint32_t address) {
  // Through an integer, so the compiler sees an address, not a pointer it could reason about.
  return reinterpret_cast<T*>(static_cast<uintptr_t>(address));
}

inline uint8_t LD8(uint32_t a) { return *At<volatile uint8_t>(a); }
inline uint16_t LD16(uint32_t a) { uint16_t v; std::memcpy(&v, At<uint8_t>(a), 2); return v; }
inline uint32_t LD32(uint32_t a) { uint32_t v; std::memcpy(&v, At<uint8_t>(a), 4); return v; }
inline uint64_t LD64(uint32_t a) { uint64_t v; std::memcpy(&v, At<uint8_t>(a), 8); return v; }
inline float LDF32(uint32_t a) { float v; std::memcpy(&v, At<uint8_t>(a), 4); return v; }

inline void ST8(uint32_t a, uint8_t v) { *At<volatile uint8_t>(a) = v; }
inline void ST16(uint32_t a, uint16_t v) { std::memcpy(At<uint8_t>(a), &v, 2); }
inline void ST32(uint32_t a, uint32_t v) { std::memcpy(At<uint8_t>(a), &v, 4); }
inline void STF32(uint32_t a, float v) { std::memcpy(At<uint8_t>(a), &v, 4); }

}  // namespace ge360
