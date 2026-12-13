"""Builds the Xbox 360 default.xex: your game's XEX with the payload added after its image and its hooks in place.

  python3 -m tools.xex360.patch GAME.xex PAYLOAD.elf HOOKS.json OUT.xex [--report OUT.txt]

GAME.xex is your own GoldenEye default.xex, decrypted and decompressed (docs/xbox360.md, "Your game files").
PAYLOAD.elf and HOOKS.json come from the payload build (platform/xbox360/CMakeLists.txt) or a release package.

What it does, in order:
  1. Puts the payload on the first 64 KB page after the game's image and moves its addresses there (elf.py).
  2. At each hook in HOOKS.json, checks the instruction it expects, then writes the BeanTools-style word (patch) or a
     branch to the hook's trampoline, keeping the replaced instruction in the trampoline's slot (native).
  3. Appends the payload's kernel and XAM imports to the game's import libraries.
  4. Gives the payload the game's entry point (it calls it once its own start is done) and makes the payload's start
     the XEX's entry point.
  5. Writes the XEX: the game's headers (title ID, TLS, stack, resources) with the new image, imports and entry.
"""

import argparse
import hashlib
import json
import struct
import sys
from pathlib import Path

from . import ppc
from .elf import Elf
from .ppc import PatchError
from .xex import (RECORD_THUNK, RECORD_THUNK_SECOND, Xex, align, merge_libraries, set_pe_size_of_image,
                  tls_slots_for, write_xex)

PAYLOAD_PAGE = 0x10000
EPILOGUE_LIMIT = 48
PATCH_INFO_MAGIC = 0x47453336  # "GE36"


def relocated_slot(insn, site, slot):
    """The three words that do at slot what insn did at site (the trampoline's fourth word goes on)."""
    if ppc.is_b(insn) and not insn & 2:
        return [ppc.encode_b(slot, ppc.b_target(insn, site), link=bool(insn & 1)), ppc.NOP, ppc.NOP]
    if ppc.is_bc(insn) and not insn & 2:
        bo, bi = ppc.bc_fields(insn)
        target = ppc.bc_target(insn, site)
        if insn & 1 and target == site + 4:
            raise PatchError(f"{site:#010x} reads its own address (bcl to the next instruction); hook another")
        # Taken goes to the third word's branch to the target; not taken, the second word skips it.
        return [ppc.encode_bc(slot, slot + 8, bo, bi, link=bool(insn & 1)),
                ppc.encode_b(slot + 4, slot + 12),
                ppc.encode_b(slot + 8, target)]
    return [insn, ppc.NOP, ppc.NOP]


def epilogue_follows(read, address):
    """Whether the instructions from address only take the frame down and return: then going on from there is the
    same as the PC's `return;` from the middle of the recompiled function."""
    helper_depth = 0
    for _ in range(EPILOGUE_LIMIT):
        insn = read(address)
        if insn == ppc.BLR:
            return True
        if ppc.is_addi_r1_r1(insn) or ppc.loads_from_r1(insn) or ppc.is_mtlr(insn) or ppc.is_mtcrf(insn):
            address += 4
            continue
        # The restore helpers (__restgprlr_N, __restfpr_N) load from r1, or from r12 below it, then return.
        if ppc.is_b(insn) and not insn & 3 and helper_depth == 0:
            helper_depth = 1
            address = ppc.b_target(insn, address)
            continue
        if helper_depth and ppc.opcode(insn) in (58, 50, 32) and (insn >> 16) & 31 in (1, 12):
            address += 4
            continue
        if helper_depth and insn & 0xFC1FFFFF == 0x7C0803A6:
            address += 4
            continue
        return False
    return False


def patch(game_bytes, payload_bytes, plan):
    game = Xex(game_bytes)
    payload = Elf(payload_bytes)
    report = []
    say = report.append

    game_end = game.base + len(game.image)
    base = align(game_end, PAYLOAD_PAGE)
    link_start, _ = payload.span()
    link_base = link_start & ~(PAYLOAD_PAGE - 1)
    delta = base - link_base
    fixed = payload.rebase(delta)
    say(f"game: image {game.base:#010x}-{game_end:#010x}, entry {game.entry:#010x}, "
        f"{len(game.libraries)} import libraries, {game.page_bytes // 1024} KB pages")
    say(f"payload: linked at {link_base:#010x}, placed at {base:#010x} ({fixed} relocations fixed)")
    if game.page_bytes != PAYLOAD_PAGE:
        raise PatchError("the game's image has 4 KB pages; the payload is laid out on 64 KB pages")

    payload_image, payload_types = payload.page_image(base, PAYLOAD_PAGE)
    image = bytearray(game.image) + bytes(base - game_end) + payload_image
    game_pages = (base - game.base) // PAYLOAD_PAGE
    page_types = (game.page_types + [3] * game_pages)[:game_pages] + payload_types

    def offset(address):
        o = address - game.base
        if not 0 <= o < len(image):
            raise PatchError(f"{address:#010x} is outside the image")
        return o

    def read(address):
        return ppc.word(image, offset(address))

    def write(address, value):
        ppc.put_word(image, offset(address), value)

    def in_game(address):
        if not game.base <= address < game_end:
            raise PatchError(f"hook address {address:#010x} isn't in the game's image")

    counts = {"skip": 0, "patch": 0, "native": 0}
    for site in plan["sites"]:
        address, mode, name = site["address"], site["mode"], site["name"]
        counts[mode] += 1
        if mode == "skip":
            say(f"{address:#010x} {name}: skipped ({site['why']})")
            continue
        in_game(address)
        found = read(address)
        if site.get("expect") is not None and found != site["expect"]:
            raise PatchError(f"{name} at {address:#010x}: found {ppc.describe(found, address)}, expected "
                             f"{ppc.describe(site['expect'], address)}. Is this the XEX ge_config.toml was made for?")
        if site.get("expect_bl") is not None and found != ppc.encode_b(address, site["expect_bl"], link=True):
            raise PatchError(f"{name} at {address:#010x}: found {ppc.describe(found, address)}, expected "
                             f"bl {site['expect_bl']:#010x}. Is this the XEX ge_config.toml was made for?")
        if mode == "patch":
            write(address, site["write"])
            say(f"{address:#010x} {name}: {ppc.describe(found, address)} -> {ppc.describe(site['write'], address)}")
            continue
        trampoline = payload.symbol(site["trampoline"])
        if site.get("returns") and not epilogue_follows(read, address + 4):
            raise PatchError(f"{name} at {address:#010x} returns, but what follows isn't the function's epilogue: "
                             "the console can't return from the middle of a function the way the PC's C++ does")
        if site.get("slot"):
            slot = payload.symbol(site["slot"])
            for index, value in enumerate(relocated_slot(found, address, slot)):
                write(slot + 4 * index, value)
        write(address, ppc.encode_b(address, trampoline))
        say(f"{address:#010x} {name}: {ppc.describe(found, address)} -> b {trampoline:#010x}"
            + (" (kept in its slot)" if site.get("slot") else ""))

    # Imports: the payload's records, at their new addresses, join the game's libraries.
    payload_imports = payload.xsdk_imports()
    for entries in payload_imports.values():
        for entry in entries:
            entry["slot"] += delta
            if entry["thunk"]:
                entry["thunk"] += delta
    libraries, index_of = merge_libraries(game.libraries, payload_imports)
    for name, entries in payload_imports.items():
        index = index_of[name]
        for entry in entries:
            records = [(entry["slot"], 0)]
            if entry["thunk"]:
                records += [(entry["thunk"], RECORD_THUNK), (entry["thunk"] + 4, RECORD_THUNK_SECOND)]
            for address, kind in records:
                if read(address) & 0xFFFF != entry["ordinal"]:
                    raise PatchError(f"{name} ordinal {entry['ordinal']:#x}: its record at {address:#010x} "
                                     f"reads {read(address):#010x}")
                write(address, kind | index << 16 | entry["ordinal"])
    say(f"imports: {sum(len(e) for e in payload_imports.values())} of the payload's, "
        f"into {', '.join(sorted(payload_imports))}")

    # What the payload needs to know about the game it's in.
    digest = hashlib.sha1(game.image).digest()
    info = struct.pack(">IIIIII20s", PATCH_INFO_MAGIC, game.entry, game.base, len(game.image), base,
                       counts["native"], digest)
    info_address = payload.symbol("ge360_patch_info")
    image[offset(info_address):offset(info_address) + len(info)] = info

    set_pe_size_of_image(image, len(image))
    out = write_xex(game, image, page_types, payload.entry, libraries, tls_slots_for(game))
    say(f"hooks: {counts['native']} trampolines, {counts['patch']} instruction patches, {counts['skip']} skipped")
    say(f"xex: entry {payload.entry:#010x} (the payload's start, then the game's {game.entry:#010x}), "
        f"image {len(image):#x} bytes, game sha1 {digest.hex()}")
    return out, report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("game", type=Path, help="your default.xex, decrypted and decompressed")
    parser.add_argument("payload", type=Path, help="ge360_payload.elf")
    parser.add_argument("hooks", type=Path, help="hooks.json")
    parser.add_argument("out", type=Path, help="the default.xex to write")
    parser.add_argument("--report", type=Path, help="where to write what was done at each hook")
    args = parser.parse_args(argv)
    try:
        out, report = patch(args.game.read_bytes(), args.payload.read_bytes(), json.loads(args.hooks.read_text()))
    except PatchError as error:
        sys.exit(f"xex360: {error}")
    args.out.write_bytes(out)
    text = "\n".join(report) + "\n"
    if args.report:
        args.report.write_text(text)
    print(text, end="")
    print(f"wrote {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
