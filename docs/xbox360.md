# Xbox 360 build

GoldenEye-Recomp's PC build is ReXGlue's C++ from the Xbox 360 XEX, run by a runtime that emulates the console's
kernel and translates its Xenos GPU to D3D12 or Vulkan. On an Xbox 360 none of that emulation is needed: the game's
own PowerPC code runs on the Xenon CPU, and its own Direct3D writes Xenos command packets that the real GPU runs. So
the console build is **your game's default.xex, run natively, with this project's hooks patched in**: every frame is
the game's own rendering on Xenos, at the console's full speed, VMX128 and all.

What the console gets from the PC build:

| | PC | Xbox 360 |
| --- | --- | --- |
| The game's code | ReXGlue's C++ | the game's own, on Xenon |
| Rendering | Xenos emulated on D3D12/Vulkan | the game's own command stream on Xenos |
| BeanTools CE code fixes | midasm hooks | 6 instruction patches, 21 native hooks |
| BeanTools CE data fixes | `ge_ce_patches.cpp` at the first input poll | the same file, at the same moment |
| Hidden debug menu (LB) | `ge_debug_menu` | a native hook, toggled in the menu |
| Menu | ESC, Dear ImGui | Back + Start, XAM's dialogs over the game |
| Keyboard, mouse look, keybinds | yes | no: the console has the controller |
| Online | GoldeneyeServer through the PC runtime | System Link on your LAN, as the game always had |
| Post-FX, frame-rate cap | the PC runtime's presenter | not yet: see "Not yet" |

This is the first of two tracks. The second, ReXGlue's code generator with a big-endian target so the recompiled C++
itself builds for the console, is in [xbox360-be-codegen.md](xbox360-be-codegen.md).

The pipeline follows the Cruis'n USA and Daytona USA ports' (jgordon165/cruisin-usa, jgordon165/daytona-arcade-recomp):
the same xsdk pin and toolchain cache, checks under qemu-ppc, a package for the console and a release workflow.

## How it works

The pipeline builds `default.xex`, a launcher with no game code in it. Your game goes in `data/` beside it, as
Cruis'n USA's ROM goes in `roms/`. On the console:

```
default.xex (the launcher, from CI)                     goldeneye.xex (made on the console, cached)
  payload + hook plan built in   ┐                       game image, unchanged but for the hook sites
data/default.xex (yours,         ├─ patcher ──────────►   + payload on the next 64 KB page
  decrypted)                     ┘  (first start, or     + payload imports, entry = payload start
                                     after an update)   ──► started by the launcher
```

- **The launcher** (`platform/xbox360/launcher`) reads `data\default.xex`. If `goldeneye.xex` beside it was made from
  the same game, payload, plan and version (`goldeneye.stamp` holds their SHA-1s), it starts it. Otherwise it runs
  the patcher, writes `goldeneye.xex` and `ge360_patch_report.txt`, and starts it (xsdk's `xsdk_launch`). The
  first start takes a few seconds more, with a screen that says so; a problem (no `data\default.xex`, an encrypted
  one, a hook that doesn't match) stays on screen with what to do.
- **The payload** (`platform/xbox360`, built with xsdk) is xsdk's C/C++ runtime, the hooks, the CE data fixes
  (`src/ge_ce_patches.cpp`, shared with the PC), the settings and the menu. It's linked at 0x83400000 with
  `--emit-relocs` (`ge360.ld`), so the patcher can move it to wherever the game's image ends.
- **The patcher** reads your decrypted `default.xex`, moves the payload to the first 64 KB page after the game's
  image (every relocation the linker kept is worked out again), writes each hook, appends the payload's kernel and
  XAM imports to the game's import libraries, and writes the XEX with the game's own headers (title ID, TLS, stack,
  resources) and the payload's start as its entry point. It exists twice. `tools/xex360` (Python) is the reference.
  Its XEX structures are those of xsdk's `tools/elf2xex.py`, which runs on the console, and a test packs an XEX with
  elf2xex, reads it and writes it back, and requires the same bytes. `platform/xbox360/patcher` (C++) is the one
  the launcher runs. Tests build it for the PC and for big-endian PowerPC under qemu, and require the same XEX, the
  same report and the same refusals as the Python, byte for byte.
- **At start** `goldeneye.xex` runs xsdk's `xsdk_start`, which sets up the C and C++ runtime on the game's main
  thread. Then `main()` (`runtime/main.cpp`) names the folder `ge360:`, points `game:` at `data/`, loads `ge360.ini`,
  starts the menu's thread and calls the game's own entry point, which never returns.

### Hooks

`ge_config.toml`'s `[[midasm_hook]]`s are the one list of hooks. On the PC ReXGlue writes each into the recompiled
C++. On the console `platform/xbox360/hooks360.toml` gives each one a policy, and the build fails if one has none:

- **skip**: the PC needs it and the console doesn't. The PC runtime's GPU and timing workarounds (`ge_dbg_now`,
  `ge_diag_vdswap`) and F1-F8 (`ge_hook_830E0xxx`, `ge_f2_*`), the code at 0x830E0200-0x830E0750 that ReXGlue couldn't
  follow into and the PC rewrote in C++. The Xenon runs that code itself.
- **patch**: one instruction word, as BeanTools' `finalizer.c` writes it, after checking the word it replaces: door
  volume, beta string, blur, intro graphics mode, MP character count (two sites).
- **native**: the instruction becomes a branch to a generated trampoline (`tools/xex360/hooks.py`). The trampoline
  saves every register (64-bit GPRs, FPRs, VMX v0-v31, CR, XER, LR, CTR, FPSCR, VSCR) into a `PPCContext` on the game
  thread's stack, below a 2 KB red zone for prologues that store under r1, then calls the hook with the registers the
  manifest names. It puts them back with the hook's changes and goes on as ReXGlue's `emit_mid_asm_hook` does: the
  replaced instruction then the next one; past it (`after_instruction`); to `jump_address`; true or false to their
  jumps. A replaced `b`, `bl` or `bc` is moved into the trampoline's slot, re-aimed. `return` is allowed only where
  what follows the hook is the function's epilogue (the patcher checks), since the console can't return from the
  middle of a function the way the PC's C++ can.

The console's hooks (`platform/xbox360/hooks`) are the PC's (`src/ge_hooks.cpp`) with the game's memory read
directly (`ge360/guest.h`, big-endian, no `base`) and its functions called through `ge360::Call`, the guest-call
bridge (`runtime/guest_call.S`) that takes the PC's `sub_XXXXXXXX(ctx, base)` place. `PPCRegister` keeps `.u32` on a
register's low word on the big-endian console too (`ge360/ppc_context.h`), so the hooks read the same. Keep the two
hook files in step.

Where `ge_hooks.cpp`'s comments name the instruction a hook replaces or follows, the policy checks it (`expect`,
`expect_bl`). A different XEX then fails the patch with what it found, instead of being patched blind.
`ge360_patch_report.txt` lists every site and what was done there.

## You need

- To build: Linux (Debian, Ubuntu, or WSL) with `build-essential ninja-build cmake python3 curl xz-utils bzip2
  texinfo bison flex libgmp-dev libmpfr-dev libmpc-dev glslang-tools`, as for Cruis'n and Daytona. Or skip that and
  take a release's or CI's package.
- XexTool, once, to decrypt your `default.xex` ("Your game files").
- A console that runs unsigned code (RGH/JTAG, or a softmod such as BadUpdate).

## Build

```sh
python3 scripts/setup_xsdk.py                     # once: xsdk (pinned) and its GCC 15 toolchain into ~/xsdk-gcc (~1 hour)
python3 scripts/build_xbox360.py --package        # default.xex and build/xbox360/package/GoldenEye360/
python3 scripts/build_xbox360.py --package --game assets   # and your files copied into its data/
```

`tools/xex360/patch.py` makes the same `goldeneye.xex` on a PC, from `build/xbox360/payload/ge360_payload.elf` and
`gen/hooks.json`, if you'd rather check the patch report before copying anything.

## Your game files

The patcher reads an unencrypted, uncompressed (or zero-run compressed) XEX. A retail `default.xex` is encrypted and
LZX-compressed; decrypt it once with XexTool:

```sh
xextool -e u -c u -o data/default.xex <your default.xex>
```

It's the same file `rexglue codegen` reads for the PC build; this repository holds no keys. The patcher refuses an
encrypted or LZX-compressed XEX with this command in the message.

## On the console

1. Put your game's files in `GoldenEye360/data/`: the folder the PC build calls `assets/`, with the decrypted
   `default.xex` among them.
2. Copy `GoldenEye360/` to a USB drive or the hard disk and start `default.xex` from Aurora.

The first start prepares `goldeneye.xex` beside it, then starts it. Later starts go straight in until the package
or your files change. The game finds its files in `data/` (`game:` points there). The rest sits beside
`default.xex`: `ge360.ini`, `ge360_patch_report.txt`, and xsdk's logs, `default.log` (the launcher) and
`goldeneye.log` (the game's payload, written before `game:` moves).

**Back + Start** opens the GoldenEye 360 menu. The chord is taken out of the pad the game reads, so the game
doesn't pause too. It's XAM's message box, drawn by the system over the game's frame; the game keeps running and XAM
holds the controller while it's open. Its toggles are saved to `ge360.ini`:

- *Debug menu*: LB in the game opens the game's hidden debug menu (the PC's `ge_debug_menu`). Live.
- *Level fixes*: the CE data fixes (fog, setups, portals, MP weapon sets, the new MP characters' data). Applied at
  the first input poll, so a change takes effect at the next start. The CE code fixes are always in.

## Checks (CI)

`.github/workflows/xbox360.yml`:

- **hooks**: every hook has a policy; the patcher's tests (`tools/xex360/tests`). The payload, linked at one base and
  moved, is byte for byte the payload linked at the other. An XEX elf2xex packed comes back byte for byte. A whole
  patch of a synthetic game is checked: image, imports merged and their records, entry, patch info, a native hook's
  branch and slot, and a `return` without an epilogue refused. The launcher's C++ patcher, built for the PC and for
  big-endian PowerPC (run under qemu), must give the same XEX, report and refusals as the Python. Then the trampolines and the guest-call bridge run
  under qemu-ppc (`platform/xbox360/tests/run_hook_tests.py`) against a stand-in game with a site of every kind the
  manifest uses (before, after, a moved `bl` and `bc`, `jump_address`, both bool forms, `return`, a hook calling the
  game, every non-volatile register, CR, CTR and XER kept). qemu-ppc has no 64-bit CPU for a 32-bit process, so there
  the GPR saves are built 32-bit (`GE360_GPR32`); the console build saves all 64 bits.
- **payload**: xsdk's toolchain (cached), the launcher (`default.xex`), the payload and the package, uploaded as an
  artifact. It also checks that the
  ELF kept its relocations and has none the patcher can't move (small data, TLS, PIC).

`xbox360-release.yml`: push `xbox360-v1.2.3` (or run it by hand) for a release with the package. The package has no
game code (its `default.xex` is the launcher), so it goes to this repository unless `GE360_RELEASE_REPO` names
another.

## What's been run, and what hasn't

Run in CI: everything under "Checks", and the launcher and payload built by xsdk's GCC. Not yet: the console. First
things to look at on it, in `default.log`, `goldeneye.log` and `ge360_patch_report.txt`:

1. The launcher's screen, then the patch report's `expect` checks pass against your XEX. If one fails, the screen
   says what's there instead.
2. `goldeneye.log` reaches `ge360: starting the game`, and the game boots to its title screen. The XEX keeps the game's TLS
   info with 16 more slots for xsdk's threads; the game's title ID, so its saves are its own.
3. `ge360: CE data fixes applied` at the first input poll; the debug menu with LB once it's on in the menu.
4. A level where a CE hack function runs (MP with armor, the watch volume sliders).

## Not yet

- **Post-FX and the frame-rate cap.** On the PC both are the runtime's presenter's. On the console the game's own
  Direct3D owns the ring buffer and the GPU state; drawing over its frame means adding packets to its command buffer
  at the present (the `ge_diag_vdswap` site) without disturbing the state its device tracks. That's the next GPU
  piece, and it'll be done against the console, not blind.
- **Online play beyond the LAN.** System Link works as it always did. The PC's internet play is the PC runtime's
  client for GoldeneyeServer; on the console it would be a System Link tunnel speaking that server's protocol.
- **Keyboard and mouse**, `ge_inject_keyboard`'s PC half: the console's hook does the data fixes and the menu chord.
