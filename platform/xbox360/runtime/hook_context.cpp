// The hook running on each thread, in a slot of the kernel's thread-local storage: hooks run on the game's threads,
// which xsdk didn't make, and the payload has no static TLS of its own (the XEX's TLS template is the game's).

#include "ge360/ppc_context.h"

extern "C" {
#include "xsdk/kernel.h"
}

namespace ge360 {
namespace {

uint32_t Slot() {
  // Allocated by kSlotAtStart's initializer, which xsdk_start runs before main(), before the game has threads.
  static const uint32_t slot = KeTlsAlloc();
  return slot;
}

[[maybe_unused]] const uint32_t kSlotAtStart = Slot();

}  // namespace

PPCContext* CurrentHookContext() { return static_cast<PPCContext*>(KeTlsGetValue(Slot())); }

EnterHook::EnterHook(PPCContext* ctx) : previous_(CurrentHookContext()) { KeTlsSetValue(Slot(), ctx); }

EnterHook::~EnterHook() { KeTlsSetValue(Slot(), previous_); }

}  // namespace ge360
