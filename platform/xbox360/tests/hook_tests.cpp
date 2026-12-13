// The trampolines and ge360_guest_call, run under qemu-ppc against fake_game.S (tests/run_hook_tests.py builds and
// patches both). Each test calls a fake game function the way a hook calls the game, through ge360_guest_call, and
// checks what came back.

#include <sys/mman.h>

#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>

#include "ge360_hooks_decl.h"

namespace ge360 {
static thread_local PPCContext* current_hook = nullptr;
PPCContext* CurrentHookContext() { return current_hook; }
EnterHook::EnterHook(PPCContext* ctx) : previous_(current_hook) { current_hook = ctx; }
EnterHook::~EnterHook() { current_hook = previous_; }
}  // namespace ge360

namespace {

constexpr uintptr_t kFakeBase = 0x11000000;
int failures = 0;
int hook_calls[16];

uint32_t Symbol(const char* name);  // filled from the addresses the driver passes on the command line

struct Named {
  const char* name;
  uint32_t address;
};
Named symbols[32];
int symbol_count = 0;

uint32_t Symbol(const char* name) {
  for (int i = 0; i < symbol_count; i++)
    if (std::strcmp(symbols[i].name, name) == 0) return symbols[i].address;
  std::fprintf(stderr, "no symbol %s\n", name);
  std::exit(2);
}

void Check(const char* what, uint64_t got, uint64_t want) {
  if (got == want) {
    std::printf("pass  %s\n", what);
  } else {
    std::printf("FAIL  %s: got %#llx, want %#llx\n", what, (unsigned long long)got, (unsigned long long)want);
    failures++;
  }
}

uint32_t Run(const char* function, uint32_t r3, uint32_t r4 = 0, uint32_t r5 = 0) {
  PPCContext ctx{};
  ctx.r3.u32 = r3;
  ctx.r4.u32 = r4;
  ctx.r5.u32 = r5;
  ge360_guest_call(&ctx, Symbol(function));
  return ctx.r3.u32;
}

}  // namespace

namespace ge360::hooks {

void t_before(PPCContext&, PPCRegister& r3, PPCRegister& r4) {
  hook_calls[0]++;
  Check("before: r3 is the argument, the replaced instruction not run yet", r3.u32, 41);
  r4.u32 = 0x55;
}

void t_after(PPCContext&, PPCRegister& r3) {
  hook_calls[1]++;
  r3.u32 *= 2;
}

void t_bl(PPCContext&, PPCRegister& r3) {
  hook_calls[2]++;
  r3.u32 += 1000;
}

void t_bc(PPCContext&) { hook_calls[3]++; }

void t_jump(PPCContext&, PPCRegister& r3) {
  hook_calls[4]++;
  r3.u32 = 0x10;
}

bool t_cond(PPCContext&, PPCRegister& r3) {
  hook_calls[5]++;
  return r3.u32 > 10;
}

bool t_cond2(PPCContext&, PPCRegister& r3) {
  hook_calls[6]++;
  return r3.u32 & 1;
}

void t_return(PPCContext& ctx, PPCRegister& r3, PPCRegister& r31) {
  hook_calls[7]++;
  Check("return: the hook sees the function's r31", r31.u32, 0x1F1F);
  Check("return: CurrentHookContext is the trampoline's", (uintptr_t)ge360::CurrentHookContext(), (uintptr_t)&ctx);
  if (r3.u32 & 1) ge360::Call(ctx, Symbol("fg_helper"));  // r3 += 100, in ctx, which r3 refers into
}

void t_regs(PPCContext& ctx) {
  hook_calls[8]++;
  // Clobber what C code may: the trampoline must put every register back from ctx, not trust the hook.
  volatile double sink = 0;
  for (int i = 0; i < 8; i++) sink = sink + i * 1.5;
  (void)sink;
  (void)ctx;
}

}  // namespace ge360::hooks

int main(int argc, char** argv) {
  if (argc < 2) {
    std::fprintf(stderr, "usage: hook_tests fake_game_patched.bin name=address...\n");
    return 2;
  }
  for (int i = 2; i < argc && symbol_count < 32; i++) {
    char* eq = std::strchr(argv[i], '=');
    if (!eq) continue;
    *eq = 0;
    symbols[symbol_count++] = {argv[i], (uint32_t)std::strtoul(eq + 1, nullptr, 0)};
  }
  FILE* file = std::fopen(argv[1], "rb");
  if (!file) return 2;
  void* game = mmap(reinterpret_cast<void*>(kFakeBase), 0x10000, PROT_READ | PROT_WRITE | PROT_EXEC,
                    MAP_PRIVATE | MAP_ANONYMOUS | MAP_FIXED, -1, 0);
  if (game == MAP_FAILED) return 2;
  size_t read = std::fread(game, 1, 0x10000, file);
  std::fclose(file);
  __builtin___clear_cache(static_cast<char*>(game), static_cast<char*>(game) + read);

  Check("before", Run("fg_before", 41), 41 + 1 + 0x55);
  Check("after", Run("fg_after", 20), (20 + 1) * 2);
  Check("bl: relocated into the slot, returns into it", Run("fg_bl", 5), 5 + 1000 + 100);
  Check("bc taken", Run("fg_bc", 0), 7);
  Check("bc not taken", Run("fg_bc", 3), 9);
  Check("jump_address", Run("fg_jump", 0), 0x210);
  Check("bool true jumps", Run("fg_cond", 11), 0xAA);
  Check("bool false runs the replaced instruction", Run("fg_cond", 3), 1);
  Check("bool true, both jump", Run("fg_cond2", 1), 1 + 0x300);
  Check("bool false, both jump", Run("fg_cond2", 2), 2 + 0x400);
  Check("return through the epilogue, odd", Run("fg_return", 3), 3 + 100);
  Check("return through the epilogue, even", Run("fg_return", 4), 4);

  {
    PPCContext ctx{};
    ctx.r3.u32 = 1;
    ctx.r4.u32 = 2;
    ctx.r30.u32 = 0x10;
    ge360_guest_call(&ctx, Symbol("fg_callee"));
    Check("guest_call: reads r4 and r30 from the context", ctx.r3.u32, 0x13);
    Check("guest_call: writes r30 back", ctx.r30.u32, 0x3030);
  }

  {
    static uint32_t buffer[88 / 4 + 18 * 2] __attribute__((aligned(8)));
    static double one = 1.25;
    PPCContext ctx{};
    ctx.r3.u32 = static_cast<uint32_t>(reinterpret_cast<uintptr_t>(buffer));
    ctx.r4.u32 = 0x4000;
    ctx.r5.u32 = static_cast<uint32_t>(reinterpret_cast<uintptr_t>(&one));
    ge360_guest_call(&ctx, Symbol("fg_regs"));
    Check("regs: CR", buffer[0], 0x12345678);
    Check("regs: CTR", buffer[1], 0x4000);
    Check("regs: XER carry", buffer[2] & 0x20000000, 0x20000000);
    int bad = 0;
    for (int n = 14; n < 32; n++) {
      if (buffer[3 + (n - 14)] != 0x4000u + n) bad++;
      double f;
      std::memcpy(&f, reinterpret_cast<char*>(buffer) + 88 + (n - 14) * 8, 8);
      if (f != 2.5) bad++;
    }
    Check("regs: r14-r31 and f14-f31", bad, 0);
  }

  const int expected_calls[] = {1, 1, 1, 2, 1, 2, 2, 2, 1};
  for (int i = 0; i < 9; i++) {
    char what[48];
    std::snprintf(what, sizeof what, "hook %d ran as often as its site", i);
    Check(what, hook_calls[i], expected_calls[i]);
  }
  std::printf(failures ? "%d FAILED\n" : "all passed\n", failures);
  return failures ? 1 : 0;
}
