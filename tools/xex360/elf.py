"""Reads the payload: a 32-bit big-endian PowerPC ELF linked with --emit-relocs, and moves it to a new base.

The payload is linked once, at platform/xbox360/ge360.ld's base, without knowing where the game's image ends. The
patcher puts it on the first 64 KB page after the game, so every address the linker resolved moves by one delta.
--emit-relocs keeps the linker's relocations in the output; each one says which field holds an address and what it
pointed at, so the field is worked out again for the new base. Relocation types: System V ABI, PowerPC Processor
Supplement, 4.13.
"""

import struct

from .ppc import PatchError, sign_extend

ELF_HEADER = struct.Struct(">16sHHIIIIIHHHHHH")
ELF_SECTION = struct.Struct(">IIIIIIIIII")
ELF_SYMBOL = struct.Struct(">IIIBBH")
ELF_RELA = struct.Struct(">IIi")

SHT_SYMTAB = 2
SHT_RELA = 4
SHT_NOBITS = 8
SHT_REL = 9
SHF_WRITE = 0x1
SHF_ALLOC = 0x2
SHF_EXECINSTR = 0x4
SHN_UNDEF = 0
SHN_ABS = 0xFFF1
STT_SECTION = 3

R_PPC_NONE = 0
R_PPC_ADDR32 = 1
R_PPC_ADDR24 = 2
R_PPC_ADDR16 = 3
R_PPC_ADDR16_LO = 4
R_PPC_ADDR16_HI = 5
R_PPC_ADDR16_HA = 6
R_PPC_ADDR14 = 7
R_PPC_ADDR14_BRTAKEN = 8
R_PPC_ADDR14_BRNTAKEN = 9
R_PPC_REL24 = 10
R_PPC_REL14 = 11
R_PPC_REL14_BRTAKEN = 12
R_PPC_REL14_BRNTAKEN = 13
R_PPC_REL32 = 26

RELATIVE = {R_PPC_REL24, R_PPC_REL14, R_PPC_REL14_BRTAKEN, R_PPC_REL14_BRNTAKEN, R_PPC_REL32}
ABSOLUTE = {R_PPC_ADDR32, R_PPC_ADDR16_LO, R_PPC_ADDR16_HI, R_PPC_ADDR16_HA, R_PPC_ADDR24, R_PPC_ADDR14,
            R_PPC_ADDR14_BRTAKEN, R_PPC_ADDR14_BRNTAKEN, R_PPC_ADDR16}

SECTION_CODE = 1
SECTION_DATA = 2
SECTION_READONLY = 3


class Elf:
    def __init__(self, data):
        header = ELF_HEADER.unpack_from(data)
        ident, e_type, machine = header[0], header[1], header[2]
        if ident[:4] != b"\x7fELF" or ident[4] != 1 or ident[5] != 2 or machine != 20:
            raise PatchError("the payload isn't a 32-bit big-endian PowerPC ELF")
        self.entry = header[4]
        section_offset, count, names_index = header[6], header[12], header[13]
        raw = [ELF_SECTION.unpack_from(data, section_offset + i * ELF_SECTION.size) for i in range(count)]
        names = raw[names_index]
        self.sections = []
        for index, (name, kind, flags, address, offset, size, link, info, _, entsize) in enumerate(raw):
            end = data.index(b"\0", names[4] + name)
            self.sections.append({
                "index": index, "name": data[names[4] + name:end].decode(), "kind": kind, "flags": flags,
                "address": address, "size": size, "link": link, "info": info, "entsize": entsize,
                "data": bytearray() if kind == SHT_NOBITS else bytearray(data[offset:offset + size]),
            })
        self.symbols = []
        self.symbol_names = {}
        for section in self.sections:
            if section["kind"] != SHT_SYMTAB:
                continue
            strings = self.sections[section["link"]]["data"]
            for i in range(len(section["data"]) // ELF_SYMBOL.size):
                name, value, size, info, _, shndx = ELF_SYMBOL.unpack_from(section["data"], i * ELF_SYMBOL.size)
                text = strings[name:strings.index(b"\0", name)].decode()
                self.symbols.append({"name": text, "value": value, "shndx": shndx, "type": info & 0xF})
                if text:
                    self.symbol_names.setdefault(text, self.symbols[-1])

    def loaded(self):
        return [s for s in self.sections if s["flags"] & SHF_ALLOC and s["size"]]

    def symbol(self, name):
        found = self.symbol_names.get(name)
        if found is None:
            raise PatchError(f"the payload has no symbol {name}")
        return found["value"]

    def span(self):
        loaded = self.loaded()
        return min(s["address"] for s in loaded), max(s["address"] + s["size"] for s in loaded)

    def section_at(self, address):
        for section in self.loaded():
            if section["address"] <= address < section["address"] + section["size"]:
                return section
        return None

    def rebase(self, delta):
        """Moves every loaded section by delta, fixing each field a relocation names; returns how many it fixed."""
        if delta & 0xFFFF:
            raise PatchError(f"the payload moves by {delta:#x}, not a whole number of 64 KB pages")
        relocations = [s for s in self.sections if s["kind"] in (SHT_RELA, SHT_REL)]
        if delta and not relocations:
            raise PatchError("the payload has no relocations: link it with --emit-relocs")
        fixed = 0
        for section in relocations:
            if section["kind"] == SHT_REL:
                raise PatchError(f"{section['name']}: REL relocations; PowerPC uses RELA")
            target = self.sections[section["info"]]
            if not target["flags"] & SHF_ALLOC:
                continue  # debug information
            symbols = self.sections[section["link"]]
            for i in range(len(section["data"]) // ELF_RELA.size):
                offset, info, addend = ELF_RELA.unpack_from(section["data"], i * ELF_RELA.size)
                kind, symbol_index = info & 0xFF, info >> 8
                if kind == R_PPC_NONE:
                    continue
                symbol = self._symbol_in(symbols, symbol_index)
                fixed += self._fix(target, offset, kind, symbol, addend, delta)
        for section in self.loaded():
            section["address"] += delta
        for symbol in self.symbols:
            if symbol["shndx"] not in (SHN_UNDEF, SHN_ABS) and symbol["shndx"] < 0xFF00:
                symbol["value"] += delta
        self.entry += delta
        return fixed

    def _symbol_in(self, symtab, index):
        name, value, _, info, _, shndx = ELF_SYMBOL.unpack_from(symtab["data"], index * ELF_SYMBOL.size)
        return {"value": value, "shndx": shndx, "type": info & 0xF}

    def _fix(self, target, address, kind, symbol, addend, delta):
        moves = symbol["shndx"] not in (SHN_UNDEF, SHN_ABS) and symbol["shndx"] < 0xFF00
        if symbol["shndx"] == SHN_UNDEF and symbol["type"] != STT_SECTION and kind in RELATIVE:
            raise PatchError(f"a branch at {address:#010x} to an undefined symbol: the payload didn't link whole")
        if target["kind"] == SHT_NOBITS:
            raise PatchError(f"a relocation into {target['name']}, which holds no bytes")
        data = target["data"]
        offset = address - target["address"]
        value = (symbol["value"] + addend + (delta if moves else 0)) & 0xFFFFFFFF

        if kind in RELATIVE:
            if moves:
                return 0  # both ends move together
            pc = address + delta
            displacement = sign_extend((value - pc) & 0xFFFFFFFF, 32)
            if kind == R_PPC_REL32:
                struct.pack_into(">i", data, offset, displacement)
                return 1
            insn = struct.unpack_from(">I", data, offset)[0]
            if kind == R_PPC_REL24:
                if not -(1 << 25) <= displacement < (1 << 25):
                    raise PatchError(f"a call at {pc:#010x} can't reach {value:#010x} from the payload's new place")
                struct.pack_into(">I", data, offset, (insn & ~0x03FFFFFC) | (displacement & 0x03FFFFFC))
            else:
                if not -(1 << 15) <= displacement < (1 << 15):
                    raise PatchError(f"a branch at {pc:#010x} can't reach {value:#010x}")
                struct.pack_into(">I", data, offset, (insn & ~0xFFFC) | (displacement & 0xFFFC))
            return 1
        if kind not in ABSOLUTE:
            raise PatchError(f"relocation type {kind} at {address:#010x}: build the payload -msdata=none, "
                             "with no TLS and no PIC")
        if not moves:
            return 0
        if kind == R_PPC_ADDR32:
            struct.pack_into(">I", data, offset, value)
        elif kind == R_PPC_ADDR16_LO:
            struct.pack_into(">H", data, offset, value & 0xFFFF)
        elif kind == R_PPC_ADDR16_HI:
            struct.pack_into(">H", data, offset, value >> 16)
        elif kind == R_PPC_ADDR16_HA:
            struct.pack_into(">H", data, offset, ((value + 0x8000) >> 16) & 0xFFFF)
        elif kind == R_PPC_ADDR16:
            if sign_extend(value, 32) != sign_extend(value & 0xFFFF, 16):
                raise PatchError(f"a 16-bit address at {address:#010x} no longer fits")
            struct.pack_into(">H", data, offset, value & 0xFFFF)
        else:
            insn = struct.unpack_from(">I", data, offset)[0]
            mask = 0x03FFFFFC if kind == R_PPC_ADDR24 else 0xFFFC
            struct.pack_into(">I", data, offset, (insn & ~mask) | (value & mask))
        return 1

    def page_image(self, base, page_bytes):
        """The loaded sections laid out from base (a page boundary at or below them), and each page's type."""
        start, end = self.span()
        if start < base or base % page_bytes:
            raise PatchError("the payload doesn't start on its page")
        image = bytearray((end - base + page_bytes - 1) // page_bytes * page_bytes)
        types = [None] * (len(image) // page_bytes)
        for section in self.loaded():
            offset = section["address"] - base
            image[offset:offset + len(section["data"])] = section["data"]
            kind = (SECTION_CODE if section["flags"] & SHF_EXECINSTR
                    else SECTION_DATA if section["flags"] & SHF_WRITE else SECTION_READONLY)
            for page in range(offset // page_bytes, (offset + section["size"] - 1) // page_bytes + 1):
                if types[page] not in (None, kind):
                    raise PatchError(f"{section['name']} shares a page with a section of another kind")
                types[page] = kind
        return image, [kind or SECTION_READONLY for kind in types]

    def xsdk_imports(self):
        """xsdk's import records (.xsdk.imports, tools/gen_imports.py): {library: [{slot, thunk, ordinal}]}."""
        found = [s for s in self.sections if s["name"] == ".xsdk.imports"]
        libraries = {}
        if not found:
            return libraries
        data = found[0]["data"]
        for offset in range(0, len(data), 32):
            slot, thunk, ordinal, _, library = struct.unpack_from(">IIII16s", data, offset)
            libraries.setdefault(library.rstrip(b"\0").decode(), []).append(
                {"slot": slot, "thunk": thunk, "ordinal": ordinal})
        return libraries
