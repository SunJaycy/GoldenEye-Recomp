"""The few PowerPC instruction forms the Xbox 360 patcher reads and writes.

Big-endian words throughout. Branch forms per the PowerPC ISA, Book I, 2.4: I-form (b, opcode 18) and B-form
(bc, opcode 16); the link-register and count-register forms (bclr, bcctr, opcode 19) aren't PC-relative.
"""

import struct

NOP = 0x60000000
BLR = 0x4E800020


class PatchError(Exception):
    pass


def word(image, offset):
    return struct.unpack_from(">I", image, offset)[0]


def put_word(image, offset, value):
    struct.pack_into(">I", image, offset, value & 0xFFFFFFFF)


def sign_extend(value, bits):
    sign = 1 << (bits - 1)
    return (value & (sign - 1)) - (value & sign)


def opcode(insn):
    return insn >> 26


# --- I-form: b, ba, bl, bla ---------------------------------------------------------------------------------------

def is_b(insn):
    return opcode(insn) == 18


def b_target(insn, pc):
    displacement = sign_extend(insn & 0x03FFFFFC, 26)
    return (displacement if insn & 2 else pc + displacement) & 0xFFFFFFFF


def encode_b(pc, target, link=False):
    displacement = target - pc
    if displacement & 3 or not -(1 << 25) <= displacement < (1 << 25):
        raise PatchError(f"b from {pc:#010x} to {target:#010x}: {displacement:+#x} is out of a branch's 32 MB reach")
    return 18 << 26 | (displacement & 0x03FFFFFC) | int(link)


# --- B-form: bc and its mnemonics ------------------------------------------------------------------------------------

def is_bc(insn):
    return opcode(insn) == 16


def bc_target(insn, pc):
    displacement = sign_extend(insn & 0xFFFC, 16)
    return (displacement if insn & 2 else pc + displacement) & 0xFFFFFFFF


def encode_bc(pc, target, bo, bi, link=False):
    displacement = target - pc
    if displacement & 3 or not -(1 << 15) <= displacement < (1 << 15):
        raise PatchError(f"bc from {pc:#010x} to {target:#010x}: {displacement:+#x} is out of reach")
    return 16 << 26 | (bo & 31) << 21 | (bi & 31) << 16 | (displacement & 0xFFFC) | int(link)


def bc_fields(insn):
    return (insn >> 21) & 31, (insn >> 16) & 31


# --- What the epilogue scan accepts ----------------------------------------------------------------------------------

def is_addi_r1_r1(insn):
    # addi r1,r1,SIMM with a positive SIMM: a frame popped.
    return insn & 0xFFFF0000 == 0x38210000 and sign_extend(insn & 0xFFFF, 16) > 0


def loads_from_r1(insn):
    # lwz (32), ld (58, DS-form XO 0), lfd (50) with r1 as the base: registers coming back from the frame.
    op, base = opcode(insn), (insn >> 16) & 31
    if base != 1:
        return False
    return op in (32, 50) or (op == 58 and insn & 3 == 0)


def is_mtlr(insn):
    return insn & 0xFC1FFFFF == 0x7C0803A6


def is_mtcrf(insn):
    return insn & 0xFC100FFF == 0x7C000120


def describe(insn, pc):
    """A short disassembly of the forms this module knows, for the patch report."""
    if insn == NOP:
        return "nop"
    if insn == BLR:
        return "blr"
    if is_b(insn):
        mnemonic = "b" + ("l" if insn & 1 else "") + ("a" if insn & 2 else "")
        return f"{mnemonic} {b_target(insn, pc):#010x}"
    if is_bc(insn):
        bo, bi = bc_fields(insn)
        return f"bc{'l' if insn & 1 else ''} {bo},{bi},{bc_target(insn, pc):#010x}"
    return f".long {insn:#010x}"
