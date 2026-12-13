"""Tests for the patcher's pieces, on programs built here with Debian/Ubuntu's powerpc-linux-gnu toolchain:

  - the payload's move (elf.py): linked at one base and moved, it matches the same payload linked at the other;
  - the XEX writer (xex.py): an XEX that xsdk's console-verified tools/elf2xex.py packed, read and written back
    unchanged, comes out byte for byte the same;
  - the whole patch (patch.py) on a synthetic game XEX: image, imports, entry, patched word, patch info.

  python3 -m unittest discover -s tools/xex360/tests -t .

The elf2xex tests need xsdk's tools/elf2xex.py: extern/xsdk (scripts/setup_xsdk.py --no-toolchain fetches it) or
$XSDK_DIR. Each test that can't run says why and is skipped.
"""

import importlib.util
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))

from tools.xex360 import hooks, ppc  # noqa: E402
from tools.xex360.elf import Elf  # noqa: E402
from tools.xex360.patch import PATCH_INFO_MAGIC, patch  # noqa: E402
from tools.xex360.xex import Xex, write_xex  # noqa: E402

CC = "powerpc-linux-gnu-gcc"
HOST_CXX = shutil.which("g++") or shutil.which("clang++")
PATCHER = ROOT / "platform/xbox360/patcher"
LINKER_SCRIPT = ROOT / "platform/xbox360/ge360.ld"
GAME_FUNCTION = 0x82100000
GAME_DATA = 0x82200010

PAYLOAD_C = r"""
extern void game_function(void);
struct info { unsigned magic, entry, base, size, payload, hooks; unsigned char sha1[20]; };
struct info ge360_patch_info = {0};
static int counter;
int table[4] = {1, 2, 3, 4};
int *pointers[] = {&counter, &table[2], (int *)0x82200010};
void (*callbacks[])(void) = {game_function};
static const char message[] = "payload";
const char *message_pointer = message;

__attribute__((noinline)) int bump(int by) { counter += by; return counter; }

int pick(int which) {
    switch (which) {
    case 0: return bump(1);
    case 1: return table[1];
    case 2: return *pointers[1];
    case 3: return message_pointer[2];
    case 4: return bump(table[3]);
    case 5: game_function(); return 5;
    default: return -1;
    }
}

void xsdk_start(void) { pick(0); game_function(); }
"""

# Two kernel imports, as xsdk's tools/gen_imports.py writes them: a thunk (two words the loader fills) and a record.
PAYLOAD_IMPORTS_S = r"""
	.section .text.xsdk_thunk_KeTlsAlloc,"ax",@progbits
	.globl	KeTlsAlloc
KeTlsAlloc:
	.long	0x0152
	.long	0x0152
	.long	0
	.long	0
	.section .data.xsdk_slot_KeTlsAlloc,"aw",@progbits
xsdk_slot_KeTlsAlloc:
	.long	0x0152
	.section .xsdk.imports, ""
	.long	xsdk_slot_KeTlsAlloc
	.long	KeTlsAlloc
	.long	0x152
	.long	0
	.ascii	"xboxkrnl.exe\0\0\0\0"
	.section .data.xsdk_slot_XamInputGetState,"aw",@progbits
xsdk_slot_XamInputGetState:
	.long	0x0191
	.section .xsdk.imports, ""
	.long	xsdk_slot_XamInputGetState
	.long	0
	.long	0x191
	.long	0
	.ascii	"xam.xex\0\0\0\0\0\0\0\0\0"
"""

# A stand-in game, packed by elf2xex: code, read-only data, data, and one kernel import of its own.
GAME_S = r"""
	.section .rodata,"a"
	.long	0x11111111
	.section .text,"ax",@progbits
	.globl	xsdk_start
xsdk_start:
	li	3,0		// a site the patch test rewrites
	blr
	.balign	16
xsdk_thunk_RtlFillMemory:
	.long	0x0136
	.long	0x0136
	.long	0
	.long	0
	.section .data,"aw",@progbits
	.long	0x22222222
xsdk_slot_RtlFillMemory:
	.long	0x0136
	.section .xsdk.imports, ""
	.long	xsdk_slot_RtlFillMemory
	.long	xsdk_thunk_RtlFillMemory
	.long	0x136
	.long	0
	.ascii	"xboxkrnl.exe\0\0\0\0"
"""

GAME_LD = r"""
OUTPUT_FORMAT("elf32-powerpc")
ENTRY(xsdk_start)
SECTIONS {
  . = 0x82000000 + 0x1000;
  .rdata : { *(.rodata .rodata.*) }
  . = ALIGN(0x10000);
  .text : { *(.text .text.*) }
  . = ALIGN(0x10000);
  .data : { *(.data .data.*) }
  .xsdk.imports 0 : { KEEP(*(.xsdk.imports)) }
  /DISCARD/ : { *(.comment .note.* .gnu.attributes) }
}
"""


def have_toolchain():
    return shutil.which(CC) is not None


def find_elf2xex():
    for candidate in (os.environ.get("XSDK_DIR"), ROOT / "extern/xsdk"):
        if candidate and (Path(candidate) / "tools/elf2xex.py").is_file():
            return Path(candidate) / "tools/elf2xex.py"
    return None


def build(work, name, sources, link_args):
    paths = []
    for file_name, text in sources.items():
        path = work / file_name
        path.write_text(text)
        paths.append(path)
    out = work / name
    subprocess.run([CC, "-O2", "-msdata=none", "-G0", "-fno-pic", "-mno-altivec", "-nostdlib", "-static",
                    "-Wl,--build-id=none", *map(str, paths), *link_args, "-o", str(out)],
                   check=True, capture_output=True)
    return out


# A trampoline as tools/xex360/hooks.py lays one out for a before hook: its slot, then the branch back.
PAYLOAD_TRAMPOLINE_S = r"""
	.section .text.ge360_hooks,"ax",@progbits
	.globl	ge360_tramp_0
ge360_tramp_0:
	nop
	.globl	ge360_slot_0
ge360_slot_0:
	nop
	nop
	nop
	b	ge360_at_site_next
"""


def build_payload(work, base, site_next=0x82010004):
    return build(work, f"payload_{base:x}.elf", {"payload.c": PAYLOAD_C, "imports.S": PAYLOAD_IMPORTS_S,
                                                 "trampoline.S": PAYLOAD_TRAMPOLINE_S},
                 [f"-Wl,-T,{LINKER_SCRIPT}", f"-Wl,--defsym=GE360_LINK_BASE={base:#x}",
                  f"-Wl,--defsym=game_function={GAME_FUNCTION:#x}", f"-Wl,--defsym=ge360_at_site_next={site_next:#x}",
                  "-Wl,--emit-relocs"])


def elf2xex(path, elf, xex, *extra):
    subprocess.run([sys.executable, str(path), str(elf), str(xex), *extra], check=True, capture_output=True)


@unittest.skipUnless(have_toolchain(), f"no {CC}: apt install gcc-powerpc-linux-gnu")
class RebaseTest(unittest.TestCase):
    def test_moved_payload_matches_one_linked_there(self):
        with tempfile.TemporaryDirectory() as directory:
            work = Path(directory)
            low = Elf(build_payload(work, 0x83400000).read_bytes())
            high = Elf(build_payload(work, 0x83A00000).read_bytes())
            fixed = low.rebase(0x83A00000 - 0x83400000)
            self.assertGreater(fixed, 10)
            self.assertEqual(low.entry, high.entry)
            sections_low = {s["name"]: s for s in low.loaded()}
            sections_high = {s["name"]: s for s in high.loaded()}
            self.assertEqual(sorted(sections_low), sorted(sections_high))
            for name, section in sections_low.items():
                self.assertEqual(section["address"], sections_high[name]["address"], name)
                self.assertEqual(bytes(section["data"]), bytes(sections_high[name]["data"]), name)
            self.assertEqual(low.symbol("ge360_patch_info"), high.symbol("ge360_patch_info"))

    def test_move_keeps_branches_to_the_game(self):
        with tempfile.TemporaryDirectory() as directory:
            payload = Elf(build_payload(Path(directory), 0x83400000).read_bytes())
            payload.rebase(0x00600000)
            text = next(s for s in payload.loaded() if s["name"] == ".text")
            calls = 0
            for offset in range(0, len(text["data"]), 4):
                insn = ppc.word(text["data"], offset)
                pc = text["address"] + offset
                if ppc.is_b(insn) and not insn & 2 and ppc.b_target(insn, pc) == GAME_FUNCTION:
                    calls += 1
            self.assertGreaterEqual(calls, 1)

    def test_unaligned_move_is_refused(self):
        with tempfile.TemporaryDirectory() as directory:
            payload = Elf(build_payload(Path(directory), 0x83400000).read_bytes())
            with self.assertRaises(ppc.PatchError):
                payload.rebase(0x1000)


@unittest.skipUnless(have_toolchain(), f"no {CC}: apt install gcc-powerpc-linux-gnu")
@unittest.skipUnless(find_elf2xex(), "no xsdk tools/elf2xex.py: python3 scripts/setup_xsdk.py --no-toolchain")
class XexTest(unittest.TestCase):
    def game_xex(self, work):
        (work / "game.ld").write_text(GAME_LD)
        elf = build(work, "game.elf", {"game.S": GAME_S}, [f"-Wl,-T,{work / 'game.ld'}"])
        xex = work / "game.xex"
        elf2xex(find_elf2xex(), elf, xex, "--title-id", "584109D0", "--title-name", "GoldenEye 007",
                "--version", "1.0.0.0")
        return xex

    def test_unchanged_round_trip_is_byte_identical(self):
        with tempfile.TemporaryDirectory() as directory:
            data = self.game_xex(Path(directory)).read_bytes()
            game = Xex(data)
            self.assertEqual(game.base, 0x82000000)
            self.assertEqual([lib[0] for lib in game.libraries], ["xboxkrnl.exe"])
            tls_slots = struct.unpack_from(">I", game.headers[0x00020104], 0)[0]
            again = write_xex(game, game.image, game.page_types, game.entry, game.libraries, tls_slots)
            self.assertEqual(again, data)

    def test_encrypted_and_lzx_are_refused_with_the_fix(self):
        with tempfile.TemporaryDirectory() as directory:
            data = bytearray(self.game_xex(Path(directory)).read_bytes())
            game = Xex(bytes(data))
            count = struct.unpack_from(">I", data, 0x14)[0]
            for index in range(count):
                key, value = struct.unpack_from(">II", data, 0x18 + 8 * index)
                if key == 0x000003FF:
                    struct.pack_into(">HH", data, value + 4, 1, 1)
                    with self.assertRaisesRegex(ppc.PatchError, "xextool"):
                        Xex(bytes(data))
                    struct.pack_into(">HH", data, value + 4, 0, 2)
                    with self.assertRaisesRegex(ppc.PatchError, "xextool"):
                        Xex(bytes(data))
            self.assertTrue(game.image.startswith(b"MZ"))

    def test_native_hook(self):
        with tempfile.TemporaryDirectory() as directory:
            work = Path(directory)
            game_bytes = self.game_xex(work).read_bytes()
            game = Xex(game_bytes)
            site = game.entry  # li 3,0 ; blr: a before hook that returns has its epilogue right after
            payload_path = build_payload(work, 0x83400000, site_next=site + 4)
            native = {"name": "t_native", "address": site, "mode": "native", "expect": 0x38600000,
                      "expect_bl": None, "write": None, "why": "", "trampoline": "ge360_tramp_0",
                      "slot": "ge360_slot_0", "returns": True}
            out, _ = patch(game_bytes, payload_path.read_bytes(), {"version": 1, "sites": [native]})
            patched = Xex(out)
            payload = Elf(payload_path.read_bytes())
            delta = ((game.base + len(game.image) + 0xFFFF) & ~0xFFFF) - 0x83400000
            trampoline = payload.symbol("ge360_tramp_0") + delta
            slot = payload.symbol("ge360_slot_0") + delta
            word = lambda address: ppc.word(patched.image, address - game.base)  # noqa: E731
            self.assertEqual(word(site), ppc.encode_b(site, trampoline))
            self.assertEqual([word(slot + 4 * i) for i in range(3)], [0x38600000, ppc.NOP, ppc.NOP])
            # The slot's branch back still reaches the game from the payload's new place.
            self.assertEqual(ppc.b_target(word(slot + 12), slot + 12), site + 4)

            # A return where no epilogue follows is refused.
            native["address"] = site + 4  # blr; what follows is the thunk's words
            native["expect"] = None
            with self.assertRaisesRegex(ppc.PatchError, "epilogue"):
                patch(game_bytes, payload_path.read_bytes(), {"version": 1, "sites": [native]})

    def test_patch(self):
        with tempfile.TemporaryDirectory() as directory:
            work = Path(directory)
            game_bytes = self.game_xex(work).read_bytes()
            game = Xex(game_bytes)
            payload_path = build_payload(work, 0x83400000)
            site = game.entry
            plan = {"version": 1, "sites": [
                {"name": "t_patch", "address": site, "mode": "patch", "expect": 0x38600000, "expect_bl": None,
                 "write": 0x38600001, "why": ""},
                {"name": "t_skip", "address": site + 4, "mode": "skip", "expect": None, "expect_bl": None,
                 "write": None, "why": "test"},
            ]}
            out, report = patch(game_bytes, payload_path.read_bytes(), plan)
            patched = Xex(out)

            payload_base = (game.base + len(game.image) + 0xFFFF) & ~0xFFFF
            self.assertEqual(patched.base, game.base)
            self.assertEqual(patched.image[:len(game.image)][:0x40], game.image[:0x40])
            self.assertEqual(ppc.word(patched.image, site - game.base), 0x38600001)
            self.assertEqual(len(patched.image) % 0x10000, 0)
            self.assertEqual(len(patched.page_types), len(patched.image) // 0x10000)
            # The payload's start is the entry; the game's entry is in the patch info.
            payload = Elf(payload_path.read_bytes())
            delta = payload_base - 0x83400000
            self.assertEqual(patched.entry, payload.entry + delta)
            info = payload.symbol("ge360_patch_info") + delta - game.base
            magic, entry, base, size, placed = struct.unpack_from(">IIIII", patched.image, info)
            self.assertEqual((magic, entry, base, size, placed),
                             (PATCH_INFO_MAGIC, game.entry, game.base, len(game.image), payload_base))
            # The game's import library keeps its records and gains the payload's; xam.xex is new.
            libraries = {lib[0]: lib for lib in patched.libraries}
            self.assertEqual(list(libraries), ["xboxkrnl.exe", "xam.xex"])
            self.assertEqual(libraries["xboxkrnl.exe"][4][:2], game.libraries[0][4])
            self.assertEqual(len(libraries["xboxkrnl.exe"][4]), 4)
            self.assertEqual(len(libraries["xam.xex"][4]), 1)
            slot = libraries["xam.xex"][4][0]
            self.assertEqual(ppc.word(patched.image, slot - game.base), 1 << 16 | 0x191)
            self.assertEqual(game.headers.get(0x00040006), patched.headers.get(0x00040006))  # title ID kept
            self.assertTrue(any("t_patch" in line for line in report))


if __name__ == "__main__":
    unittest.main()


@unittest.skipUnless(have_toolchain(), f"no {CC}: apt install gcc-powerpc-linux-gnu")
@unittest.skipUnless(find_elf2xex(), "no xsdk tools/elf2xex.py: python3 scripts/setup_xsdk.py --source-only")
@unittest.skipUnless(HOST_CXX, "no host C++ compiler")
class ConsolePatcherTest(unittest.TestCase):
    """platform/xbox360/patcher, the patcher the launcher runs on the console, built for this PC: the same XEX and the
    same report as patch.py, and the same refusals."""

    @classmethod
    def setUpClass(cls):
        cls.work = Path(tempfile.mkdtemp(prefix="ge360-cpp-"))
        cls.cli = cls.work / "ge360_patch"
        subprocess.run([HOST_CXX, "-std=c++20", "-O2", "-Wall", "-Wextra", "-Werror", str(PATCHER / "patcher.cpp"),
                        str(PATCHER / "sha1.cpp"), str(PATCHER / "cli.cpp"), "-o", str(cls.cli)], check=True)
        cls.game_path = XexTest().game_xex(cls.work)
        cls.game = Xex(cls.game_path.read_bytes())

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.work, ignore_errors=True)

    def compare(self, plan, payload_path, label):
        plan_path = self.work / f"{label}.txt"
        plan_path.write_text(hooks.plan_text(plan))
        out, report = self.work / f"{label}.xex", self.work / f"{label}.report"
        run = subprocess.run([str(self.cli), str(self.game_path), str(payload_path), str(plan_path), str(out),
                              str(report)], capture_output=True, text=True)
        try:
            expected, expected_report = patch(self.game_path.read_bytes(), payload_path.read_bytes(), plan)
        except ppc.PatchError as error:
            self.assertEqual(run.returncode, 1, run.stderr)
            self.assertEqual(run.stderr.strip(), f"xex360: {error}")
            return
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertEqual(out.read_bytes(), expected)
        self.assertEqual(report.read_text().splitlines(), expected_report)

    def test_patch_and_skip(self):
        site = self.game.entry
        payload = build_payload(self.work, 0x83400000)
        self.compare({"version": 1, "sites": [
            {"name": "t_patch", "address": site, "mode": "patch", "expect": 0x38600000, "expect_bl": None,
             "write": 0x38600001, "why": ""},
            {"name": "t_skip", "address": site + 4, "mode": "skip", "expect": None, "expect_bl": None,
             "write": None, "why": "the console does this itself"}]}, payload, "patch")

    def test_native(self):
        site = self.game.entry
        payload = build_payload(self.work, 0x83400000, site_next=site + 4)
        native = {"name": "t_native", "address": site, "mode": "native", "expect": 0x38600000, "expect_bl": None,
                  "write": None, "why": "", "trampoline": "ge360_tramp_0", "slot": "ge360_slot_0", "returns": True}
        self.compare({"version": 1, "sites": [native]}, payload, "native")

    @unittest.skipUnless(shutil.which("powerpc-linux-gnu-g++") and shutil.which("qemu-ppc-static"),
                         "no powerpc-linux-gnu-g++ or qemu-ppc-static")
    def test_big_endian_host(self):
        """As on the console: the patcher built for big-endian PowerPC, run under qemu."""
        cli = self.work / "ge360_patch_ppc"
        subprocess.run(["powerpc-linux-gnu-g++", "-std=c++20", "-O2", "-static", str(PATCHER / "patcher.cpp"),
                        str(PATCHER / "sha1.cpp"), str(PATCHER / "cli.cpp"), "-o", str(cli)], check=True)
        site = self.game.entry
        payload = build_payload(self.work, 0x83400000, site_next=site + 4)
        plan = {"version": 1, "sites": [
            {"name": "t_native", "address": site, "mode": "native", "expect": 0x38600000, "expect_bl": None,
             "write": None, "why": "", "trampoline": "ge360_tramp_0", "slot": "ge360_slot_0", "returns": True}]}
        (self.work / "be.txt").write_text(hooks.plan_text(plan))
        out, report = self.work / "be.xex", self.work / "be.report"
        subprocess.run(["qemu-ppc-static", str(cli), str(self.game_path), str(payload), str(self.work / "be.txt"),
                        str(out), str(report)], check=True)
        expected, expected_report = patch(self.game_path.read_bytes(), payload.read_bytes(), plan)
        self.assertEqual(out.read_bytes(), expected)
        self.assertEqual(report.read_text().splitlines(), expected_report)

    def test_refusals(self):
        site = self.game.entry
        payload = build_payload(self.work, 0x83400000, site_next=site + 4)
        wrong = {"name": "t_wrong", "address": site, "mode": "patch", "expect": 0x38600005, "expect_bl": None,
                 "write": 0x38600001, "why": ""}
        self.compare({"version": 1, "sites": [wrong]}, payload, "wrong")
        no_epilogue = {"name": "t_return", "address": site + 4, "mode": "native", "expect": None, "expect_bl": None,
                       "write": None, "why": "", "trampoline": "ge360_tramp_0", "slot": None, "returns": True}
        self.compare({"version": 1, "sites": [no_epilogue]}, payload, "return")
        encrypted = bytearray(self.game_path.read_bytes())
        count = struct.unpack_from(">I", encrypted, 0x14)[0]
        for index in range(count):
            key, value = struct.unpack_from(">II", encrypted, 0x18 + 8 * index)
            if key == 0x000003FF:
                struct.pack_into(">H", encrypted, value + 4, 1)
        bad = self.work / "encrypted.xex"
        bad.write_bytes(encrypted)
        run = subprocess.run([str(self.cli), str(bad), str(payload), str(self.work / "patch.txt"),
                              str(self.work / "x.xex"), str(self.work / "x.txt")], capture_output=True, text=True)
        self.assertEqual(run.returncode, 1)
        self.assertIn("xextool", run.stderr)
