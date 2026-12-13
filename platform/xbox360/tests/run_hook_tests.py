#!/usr/bin/env python3
"""Builds fake_game.S and hook_tests.cpp for 32-bit PowerPC Linux, patches them as tools/xex360/patch.py patches the
game, and runs them under qemu-ppc. No game files and no xsdk needed.

  python3 platform/xbox360/tests/run_hook_tests.py [--keep DIR]

Needs Debian/Ubuntu's g++-powerpc-linux-gnu and qemu-user-static. qemu-ppc has no 64-bit CPU for a 32-bit process,
so the trampolines are built with GE360_GPR32 (low words only); everything else is the console build's code.
"""

import argparse
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))

from tools.xex360 import hooks, ppc  # noqa: E402
from tools.xex360.elf import Elf  # noqa: E402
from tools.xex360.patch import epilogue_follows, relocated_slot  # noqa: E402

HERE = Path(__file__).resolve().parent
FAKE_BASE = 0x11000000
CC = "powerpc-linux-gnu-g++"
QEMU = "qemu-ppc-static"

# name, site symbol, registers, extra manifest keys (addresses as symbol names)
TESTS = [
    ("t_before", "SITE_before", ["r3", "r4"], {}),
    ("t_after", "SITE_after", ["r3"], {"after_instruction": True}),
    ("t_bl", "SITE_bl", ["r3"], {}),
    ("t_bc", "SITE_bc", [], {}),
    ("t_jump", "SITE_jump", ["r3"], {"jump_address": "fg_jump_target"}),
    ("t_cond", "SITE_cond", ["r3"], {"jump_address_on_true": "fg_cond_true"}),
    ("t_cond2", "SITE_cond2", ["r3"], {"jump_address_on_true": "fg_cond2_true",
                                       "jump_address_on_false": "fg_cond2_false"}),
    ("t_return", "SITE_return", ["r3", "r31"], {"return": True}),
    ("t_regs", "SITE_regs", [], {}),
]


def run(command, **kwargs):
    print("+ " + " ".join(map(str, command)), flush=True)
    return subprocess.run(list(map(str, command)), check=True, **kwargs)


def toml_value(value):
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return f"{value:#x}"
    return "[" + ", ".join(f'"{v}"' for v in value) + "]"


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--keep", type=Path, help="build here and keep it")
    args = parser.parse_args()
    for tool in (CC, QEMU):
        if not shutil.which(tool):
            sys.exit(f"run_hook_tests: no {tool}; apt install g++-powerpc-linux-gnu qemu-user-static")
    work = args.keep or Path(tempfile.mkdtemp(prefix="ge360-hooks-"))
    work.mkdir(parents=True, exist_ok=True)

    # The fake game, at its fixed address.
    run([CC, "-nostdlib", "-Wa,-many", f"-Wl,-Ttext={FAKE_BASE:#x}", "-Wl,-e,0", "-Wl,--build-id=none",
         HERE / "fake_game.S", "-o", work / "fake_game.elf"])
    game_elf = Elf((work / "fake_game.elf").read_bytes())
    text = next(s for s in game_elf.sections if s["name"] == ".text")
    if text["address"] != FAKE_BASE:
        sys.exit("run_hook_tests: the fake game didn't link at its base")
    game = bytearray(text["data"])
    symbol = game_elf.symbol

    # Its manifest and policies, as ge_config.toml and hooks360.toml give the real game's.
    manifest, policy = [], []
    for name, site, registers, extra in TESTS:
        manifest += ["[[midasm_hook]]", f"address = {symbol(site):#x}", f'name = "{name}"',
                     f"registers = {toml_value(registers)}"]
        for key, value in extra.items():
            manifest.append(f"{key} = {toml_value(symbol(value) if isinstance(value, str) else value)}")
        policy += [f"[hooks.{name}]", 'mode = "native"']
    (work / "manifest.toml").write_text("\n".join(manifest) + "\n")
    (work / "policy.toml").write_text("\n".join(policy) + "\n")
    generated = work / "generated"
    sites = hooks.generate(work / "manifest.toml", work / "policy.toml", generated)

    # The test program: the generated trampolines and dispatch, the real guest_call.S, the test hooks.
    run([CC, "-std=c++20", "-O2", "-static", "-mno-altivec", "-DGE360_GPR32", "-Wa,-many", "-Wall",
         "-I", ROOT / "platform/xbox360/include", "-I", generated,
         generated / "ge360_trampolines.S", ROOT / "platform/xbox360/runtime/guest_call.S",
         generated / "ge360_dispatch.cpp", HERE / "hook_tests.cpp", generated / "ge360_game_symbols.ld",
         "-o", work / "hook_tests"])

    # Patch both as the patcher would: the game's sites branch to the trampolines; the slots hold what they replaced.
    program_path = work / "hook_tests"
    program_bytes = bytearray(program_path.read_bytes())
    program = Elf(bytes(program_bytes))
    file_offsets = _file_offsets(program_bytes)

    def read(address):
        return ppc.word(game, address - FAKE_BASE)

    plan = hooks.plan(sites)
    for site in plan["sites"]:
        address = site["address"]
        found = read(address)
        trampoline = program.symbol(site["trampoline"])
        if site["returns"] and not epilogue_follows(read, address + 4):
            sys.exit(f"run_hook_tests: {site['name']}: the epilogue check failed")
        if site["slot"]:
            slot = program.symbol(site["slot"])
            for index, value in enumerate(relocated_slot(found, address, slot)):
                ppc.put_word(program_bytes, file_offsets(slot + 4 * index), value)
        ppc.put_word(game, address - FAKE_BASE, ppc.encode_b(address, trampoline))
        print(f"  {address:#010x} {site['name']}: {ppc.describe(found, address)} -> b {trampoline:#010x}")
    program_path.write_bytes(program_bytes)
    (work / "fake_game_patched.bin").write_bytes(game)

    names = ["fg_before", "fg_after", "fg_bl", "fg_bc", "fg_jump", "fg_cond", "fg_cond2", "fg_return", "fg_regs",
             "fg_callee", "fg_helper"]
    # A G4: AltiVec, which the trampolines save and restore, as the Xenon has VMX.
    result = subprocess.run([QEMU, "-cpu", "7450", program_path, work / "fake_game_patched.bin"]
                            + [f"{n}={symbol(n):#x}" for n in names], text=True, capture_output=True)
    print(result.stdout, end="")
    print(result.stderr, end="", file=sys.stderr)
    if not args.keep:
        shutil.rmtree(work, ignore_errors=True)
    return result.returncode


def _file_offsets(data):
    """address -> file offset, from the program's loaded sections."""
    import struct
    header = struct.unpack_from(">16sHHIIIIIHHHHHH", data)
    section_offset, count = header[6], header[12]
    spans = []
    for i in range(count):
        _, kind, flags, address, offset, size, *_ = struct.unpack_from(">IIIIIIIIII", data, section_offset + 40 * i)
        if flags & 2 and kind != 8:
            spans.append((address, offset, size))

    def lookup(address):
        for start, offset, size in spans:
            if start <= address < start + size:
                return offset + address - start
        raise SystemExit(f"run_hook_tests: {address:#010x} isn't in the program's file")
    return lookup


if __name__ == "__main__":
    sys.exit(main())
