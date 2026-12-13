// The registers a hook trampoline saves, for the console's hooks to read and change.
//
// The PC's PPCRegister (rexglue-sdk include/rex/ppc/context.h) is a plain union, so on the little-endian PC `.u32` is
// a register's low word. On the big-endian Xbox 360 the same union would put `.u32` on the high word, so here each
// narrower view sits at the end of the 8 bytes: `r3.u32` is r3's low word on both, and the hooks read the same.
//
// The layout is what tools/xex360/hooks.py's trampolines store; the generated dispatch checks it with static_assert.

#pragma once

#include <cstddef>
#include <cstdint>

union PPCRegister {
  uint64_t u64;
  int64_t s64;
  double f64;
  struct { uint32_t high_u32_; uint32_t u32; };
  struct { int32_t high_s32_; int32_t s32; };
  struct { uint16_t high_u16_[3]; uint16_t u16; };
  struct { int16_t high_s16_[3]; int16_t s16; };
  struct { uint8_t high_u8_[7]; uint8_t u8; };
  struct { int8_t high_s8_[7]; int8_t s8; };
  struct { float high_f32_; float f32; };
};
static_assert(sizeof(PPCRegister) == 8);

struct alignas(16) PPCVRegister {
  uint8_t u8[16];
};

struct alignas(16) PPCContext {
  PPCRegister r0, r1, r2, r3, r4, r5, r6, r7, r8, r9, r10, r11, r12, r13, r14, r15;
  PPCRegister r16, r17, r18, r19, r20, r21, r22, r23, r24, r25, r26, r27, r28, r29, r30, r31;
  PPCRegister f0, f1, f2, f3, f4, f5, f6, f7, f8, f9, f10, f11, f12, f13, f14, f15;
  PPCRegister f16, f17, f18, f19, f20, f21, f22, f23, f24, f25, f26, f27, f28, f29, f30, f31;
  PPCVRegister v[32];
  uint32_t cr;
  uint32_t xer;
  uint64_t lr;
  uint64_t ctr;
  uint64_t fpscr;
  PPCVRegister vscr;
  uint8_t pad_[16];
};

// Calls the game's code at address with ctx's registers, as the PC's sub_XXXXXXXX(ctx, base) does, and leaves the
// registers it returns with in ctx. r1, r2 and r13 stay the calling thread's own (platform/xbox360/runtime/guest_call.S).
extern "C" void ge360_guest_call(PPCContext* ctx, uint32_t address);

namespace ge360 {

// The hook running on this thread, for code a hook calls that wasn't handed the context; set by the dispatch for the
// hook's duration. Kept in a slot of the kernel's thread-local storage, as the payload has no static TLS (the game's
// XEX owns the title's TLS template).
PPCContext* CurrentHookContext();

struct EnterHook {
  explicit EnterHook(PPCContext* ctx);
  ~EnterHook();
  PPCContext* previous_;
};

inline void Call(PPCContext& ctx, uint32_t address) { ge360_guest_call(&ctx, address); }

}  // namespace ge360
