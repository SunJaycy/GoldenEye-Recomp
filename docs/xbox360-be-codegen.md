# Xbox 360, track 2: ReXGlue's C++ on the console

The native build ([xbox360.md](xbox360.md)) runs the game's own code. This track is the other way: ReXGlue's
recompiled C++, the PC build's code, compiled for the console. It would make the console run the same code the PC
does, hooks inline as ReXGlue writes them, and is a step towards running the recompiled game anywhere big-endian.

## Why the PC's generated C++ doesn't build for the console as it is

ReXGlue (rexglue-sdk, the v0.8.0 this project's `ge_manifest.toml` pins) generates code for a little-endian host:

- **Memory.** `generated/ge_init.h` (the template is `resources/templates/codegen/init_h.inja`) defines `REX_LOAD_U32(x)`
  as `__builtin_bswap32(*(u32*)(base + x))`, and every load and store alike. On the console guest memory is the
  host's memory, big-endian: every swap is wrong.
- **VMX.** Vector registers are held in reversed lane order: `lvx` is an x86 byte shuffle against `VectorMaskL`
  (`src/codegen/builders/memory.cpp`, `build_lvx`). Element instructions index from the other end: `vspltw`,
  `vpermwi128` and the others use `3 - n` (`src/codegen/builders/vector.cpp`). A full 16-byte reversal gives the same
  value in every lane width only on a little-endian host. On a big-endian one, no single byte order is right for u8,
  u16 and u32 lanes at once, so this needs the builders, not a header.
- **simde** emulates SSE on the host. On a big-endian host its reinterpretations between lane widths follow host
  order, not x86's.

## The plan

A `--target-endian big` mode in rexglue's codegen (a fork of rexglue-sdk, as other ReXGlue projects keep theirs):

1. **Memory macros**: an `init_h` template without swaps; the codegen already lets a project override templates.
2. **Vector builders**: in big-endian mode registers hold lanes in the guest's own order. `lvx`/`stvx` become plain
   16-byte moves, the `3 - n` indexing goes, and each VMX/VMX128 builder emits AltiVec intrinsics (`<altivec.h>`;
   Xenon's VMX is AltiVec plus VMX128) in place of simde. The VMX128-only instructions (`vmsum3fp128`, `vpkd3d128`,
   `vupkd3d128`, the 128-register forms) get C fallbacks, as the PC's builders have for what SSE lacks.
3. **Checks**: rexglue's own per-instruction tests (`tests/unit/ppc/*_cases.h`) built for 32-bit big-endian PowerPC
   and run under qemu-ppc with a G4 (AltiVec), as `platform/xbox360/tests` runs the trampolines, against the same
   expected values the little-endian build checks.
4. **A runtime for the console**: the generated code's `PPCContext`, `ResolveIndirectFunction` and kernel imports on
   xsdk, with guest memory identity-mapped (the game's image at 0x82000000, which the native build's patcher
   already lays out) and the game's Direct3D command stream sent to the real ring buffer, as the native build does.

Steps 1 to 3 are worth having on their own: they'd make the recompiled code checkable on a big-endian host with no
console at all.
