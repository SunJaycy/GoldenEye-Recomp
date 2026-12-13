"""Reads an XEX2 and writes one back with a bigger image, more imports and a new entry point.

Reading takes an unencrypted XEX2 whose image is stored whole or with basic (zero-run) compression. A retail
default.xex is encrypted and LZX-compressed: decrypt and decompress it once, as docs/xbox360.md says, with
`xextool -e u -c u`. This repository holds no keys.

Writing follows xsdk's tools/elf2xex.py (MIT, console-verified on the retail loader through milestone 63) for every
structure it builds: the security info, one page descriptor per page with its chained digest, the import libraries
with their chained digests, basic compression and the header digest. Everything else in the game's headers (title ID,
TLS, stack size, resources, ratings, LAN key, system flags) is carried over unchanged, so the console sees GoldenEye.
Layouts: xenia src/xenia/kernel/util/xex2_info.h.
"""

import hashlib
import struct

from .ppc import PatchError

# Optional header keys (xex2_info.h). The low byte is the size: 0 or 1, the value inline; 0xFF, a block whose first
# word is its size in bytes; otherwise that many words.
HEADER_RESOURCE_INFO = 0x000002FF
HEADER_FILE_FORMAT_INFO = 0x000003FF
HEADER_DELTA_PATCH_DESCRIPTOR = 0x000005FF
HEADER_ENTRY_POINT = 0x00010100
HEADER_IMAGE_BASE_ADDRESS = 0x00010201
HEADER_IMPORT_LIBRARIES = 0x000103FF
HEADER_TLS_INFO = 0x00020104
# Where the title may run from, and from which device: an XBLA title's tie it to its package; this one runs from a
# folder.
HEADER_BOUNDING_PATH = 0x000080FF
HEADER_DEVICE_ID = 0x00008105

ENCRYPTION_NONE = 0
COMPRESSION_NONE = 0
COMPRESSION_BASIC = 1
COMPRESSION_NORMAL = 2

SECTION_CODE = 1
SECTION_DATA = 2
SECTION_READONLY = 3

SECURITY_INFO_BYTES = 0x184
PAGE_DESCRIPTOR_BYTES = 0x18
IMAGE_INFO_BYTES = 0x174
HEADER_ALIGN_BYTES = 0x1000
IMAGE_PAGE_SIZE_4KB = 0x10000000
REGION_ALL = 0xFFFFFFFF
MEDIA_ALL = 0xFFFFFFFF
ZERO_RUN_BYTES = 0x1000

RECORD_THUNK = 0x01000000
RECORD_THUNK_SECOND = 0x02000000

# The libraries xsdk links against, for one the game doesn't import (tools/elf2xex.py, LIBRARY_IDS and versions).
XSDK_LIBRARY_IDS = {"xboxkrnl.exe": 0x45DC17E0, "xam.xex": 0xFCA15C76}
XSDK_IMPORT_VERSION = 2 << 28 | 0 << 24 | 21256 << 8
XSDK_IMPORT_VERSION_MIN = 2 << 28 | 0 << 24 | 1861 << 8

# xsdk's own threads and keys take TLS slots of their own (src/pthread.c, KeTlsAlloc); the game's count is raised so
# both fit, and to at least what an xsdk title asks for.
EXTRA_TLS_SLOTS = 16
XSDK_TLS_SLOTS = 64


def align(value, alignment):
    return (value + alignment - 1) & ~(alignment - 1)


def align_bytes(data, alignment):
    return data + bytes(align(len(data), alignment) - len(data))


def sha1(*parts):
    digest = hashlib.sha1()
    for part in parts:
        digest.update(part)
    return digest.digest()


class Xex:
    """An XEX2's headers, as blocks keyed by header key, and its image, whole."""

    def __init__(self, data):
        if data[:4] != b"XEX2":
            raise PatchError("not an XEX2 (no XEX2 magic)")
        (self.module_flags, self.header_size, _, self.security_offset,
         count) = struct.unpack_from(">IIIII", data, 4)
        self.headers = {}
        for index in range(count):
            key, value = struct.unpack_from(">II", data, 0x18 + 8 * index)
            size = key & 0xFF
            if size in (0, 1):
                self.headers[key] = value
            elif size == 0xFF:
                length = struct.unpack_from(">I", data, value)[0]
                self.headers[key] = bytes(data[value:value + length])
            else:
                self.headers[key] = bytes(data[value:value + 4 * size])
        if HEADER_DELTA_PATCH_DESCRIPTOR in self.headers:
            raise PatchError("this is a delta patch (.xexp), not a whole .xex")

        security = data[self.security_offset:]
        self.image_size = struct.unpack_from(">I", security, 4)[0]
        (self.image_flags, self.load_address) = struct.unpack_from(">II", security, 0x10C)
        self.xgd2_media_id = bytes(security[0x140:0x150])
        self.export_table = struct.unpack_from(">I", security, 0x160)[0]
        descriptor_count = struct.unpack_from(">I", security, 0x180)[0]
        self.page_bytes = 0x1000 if self.image_flags & IMAGE_PAGE_SIZE_4KB else 0x10000
        # Each descriptor covers page_count pages of one type (info in the low 4 bits).
        self.page_types = []
        for index in range(descriptor_count):
            value = struct.unpack_from(">I", security, SECURITY_INFO_BYTES + index * PAGE_DESCRIPTOR_BYTES)[0]
            self.page_types += [value & 0xF] * (value >> 4)

        self.base = self.headers.get(HEADER_IMAGE_BASE_ADDRESS, self.load_address)
        self.entry = self.headers.get(HEADER_ENTRY_POINT)
        if self.entry is None:
            raise PatchError("the XEX has no entry point")
        self.image = self._read_image(data)
        self.libraries = self._read_libraries()

    # --- the image ---------------------------------------------------------------------------------------------------

    def _read_image(self, data):
        info = self.headers.get(HEADER_FILE_FORMAT_INFO)
        if info is None:
            raise PatchError("the XEX has no file format info")
        encryption, compression = struct.unpack_from(">HH", info, 4)
        if encryption != ENCRYPTION_NONE:
            raise PatchError("the XEX is encrypted; decrypt it first: xextool -e u -c u -o out.xex default.xex "
                             "(docs/xbox360.md, \"Your game files\")")
        body = data[self.header_size:]
        if compression == COMPRESSION_NONE:
            image = bytearray(body[:self.image_size])
        elif compression == COMPRESSION_BASIC:
            image = bytearray()
            offset = 0
            for index in range((len(info) - 8) // 8):
                data_bytes, zero_bytes = struct.unpack_from(">II", info, 8 + 8 * index)
                image += body[offset:offset + data_bytes] + bytes(zero_bytes)
                offset += data_bytes
        elif compression == COMPRESSION_NORMAL:
            raise PatchError("the XEX is LZX-compressed; decompress it first: xextool -e u -c u -o out.xex "
                             "default.xex (docs/xbox360.md, \"Your game files\")")
        else:
            raise PatchError(f"the XEX uses compression type {compression}, which the patcher doesn't read")
        image += bytes(self.image_size - len(image))
        if len(image) != self.image_size:
            raise PatchError("the image is longer than the security info says")
        if image[:2] != b"MZ":
            raise PatchError("the image doesn't start with a PE header: is it still encrypted?")
        if len(self.page_types) * self.page_bytes < self.image_size:
            raise PatchError("the page descriptors cover less than the image")
        return image

    def address_offset(self, address):
        offset = address - self.base
        if not 0 <= offset < len(self.image):
            raise PatchError(f"{address:#010x} is outside the game's image")
        return offset

    # --- imports -----------------------------------------------------------------------------------------------------

    def _read_libraries(self):
        """[(name, id, version, version_min, [addresses])], in the header's order."""
        block = self.headers.get(HEADER_IMPORT_LIBRARIES)
        if block is None:
            return []
        _, strings_bytes, count = struct.unpack_from(">III", block, 0)
        names = [name.decode() for name in block[12:12 + strings_bytes].split(b"\0") if name]
        offset = 12 + strings_bytes
        libraries = []
        for _ in range(count):
            size = struct.unpack_from(">I", block, offset)[0]
            library_id, version, version_min, name_index, entries = struct.unpack_from(">IIIHH", block, offset + 24)
            addresses = list(struct.unpack_from(f">{entries}I", block, offset + 40))
            libraries.append([names[name_index], library_id, version, version_min, addresses])
            offset += size
        return libraries


# --- writing ---------------------------------------------------------------------------------------------------------

def import_libraries_header(libraries):
    names = [library[0] for library in libraries]
    strings = b"".join(align_bytes(name.encode() + b"\0", 4) for name in names)
    records = []
    for index, (_, library_id, version, version_min, addresses) in enumerate(libraries):
        body = struct.pack(">IIIHH", library_id, version, version_min, index, len(addresses))
        body += struct.pack(f">{len(addresses)}I", *addresses)
        records.append(body)
    # Each record's digest covers the next record after its size; the security info's digest covers the first.
    next_digest = bytes(20)
    chained = []
    for body in reversed(records):
        chained.append(struct.pack(">I", 4 + 20 + len(body)) + next_digest + body)
        next_digest = sha1(next_digest, body)
    chained.reverse()
    block = strings + b"".join(chained)
    return struct.pack(">III", 12 + len(block), len(strings), len(names)) + block, next_digest


def page_descriptors(image, page_types, page_bytes):
    next_digest = bytes(20)
    descriptors = []
    for page in reversed(range(len(page_types))):
        descriptor = struct.pack(">I", 1 << 4 | page_types[page]) + next_digest
        descriptors.append(descriptor)
        next_digest = sha1(image[page * page_bytes:(page + 1) * page_bytes], descriptor)
    descriptors.reverse()
    return b"".join(descriptors), next_digest


def compression_blocks(image):
    blocks = []
    zero_page = bytes(ZERO_RUN_BYTES)
    for offset in range(0, len(image), ZERO_RUN_BYTES):
        if image[offset:offset + ZERO_RUN_BYTES] == zero_page and blocks:
            blocks[-1][1] += ZERO_RUN_BYTES
        elif blocks and not blocks[-1][1]:
            blocks[-1][0] += ZERO_RUN_BYTES
        else:
            blocks.append([ZERO_RUN_BYTES, 0])
    # The console starts no title whose last block ends in zeros (xsdk docs/HARDWARE.md, milestone 63).
    blocks[-1][1] = 0
    return blocks


def write_xex(game, image, page_types, entry, libraries, tls_slots):
    """The game's XEX2 with image, page_types, entry and libraries in place of its own; unencrypted, unsigned."""
    page_bytes = game.page_bytes
    if len(image) % page_bytes or len(image) // page_bytes != len(page_types):
        raise PatchError("the new image isn't a whole number of pages, one type each")
    imports, import_digest = import_libraries_header(libraries)
    descriptors, image_digest = page_descriptors(image, page_types, page_bytes)
    blocks_list = compression_blocks(image)
    image_data = bytearray()
    offset = 0
    for data_bytes, zero_bytes in blocks_list:
        image_data += image[offset:offset + data_bytes]
        offset += data_bytes + zero_bytes

    headers = dict(game.headers)
    headers[HEADER_ENTRY_POINT] = entry
    headers[HEADER_FILE_FORMAT_INFO] = (
        struct.pack(">IHH", 8 + 8 * len(blocks_list), ENCRYPTION_NONE, COMPRESSION_BASIC)
        + b"".join(struct.pack(">II", *block) for block in blocks_list))
    tls = headers.get(HEADER_TLS_INFO)
    if tls is not None:
        headers[HEADER_TLS_INFO] = struct.pack(">I", tls_slots) + tls[4:]
    headers.pop(HEADER_IMPORT_LIBRARIES, None)
    headers.pop(HEADER_BOUNDING_PATH, None)
    headers.pop(HEADER_DEVICE_ID, None)

    inline = {key: value for key, value in headers.items() if isinstance(value, int)}
    blocks = {key: value for key, value in headers.items() if not isinstance(value, int)}
    header_count = len(inline) + len(blocks) + 1
    security_offset = align(0x18 + 8 * header_count, 8)
    security_bytes = SECURITY_INFO_BYTES + len(descriptors)
    data_offset = align(security_offset + security_bytes, 8)
    data_bytes = sum(align(len(block), 8) for block in blocks.values())
    header_size = align(data_offset + data_bytes + len(imports), HEADER_ALIGN_BYTES)
    import_offset = header_size - len(imports)

    table = b""
    data = b""
    for key in sorted(list(inline) + list(blocks) + [HEADER_IMPORT_LIBRARIES]):
        if key == HEADER_IMPORT_LIBRARIES:
            table += struct.pack(">II", key, import_offset)
        elif key in inline:
            table += struct.pack(">II", key, inline[key])
        else:
            table += struct.pack(">II", key, data_offset + len(data))
            data += align_bytes(blocks[key], 8)

    security = bytearray(SECURITY_INFO_BYTES)
    struct.pack_into(">II", security, 0, security_bytes, len(image))
    struct.pack_into(">III20sI20s", security, 0x108, IMAGE_INFO_BYTES, game.image_flags, game.base, image_digest,
                     len(libraries), import_digest)
    security[0x140:0x150] = game.xgd2_media_id
    struct.pack_into(">I", security, 0x160, game.export_table)
    # Every region and medium: the game's own allow only its XBLA package, and this one starts from a folder.
    struct.pack_into(">III", security, 0x178, REGION_ALL, MEDIA_ALL, len(descriptors) // PAGE_DESCRIPTOR_BYTES)

    header = bytearray(header_size)
    struct.pack_into(">4sIIIII", header, 0, b"XEX2", game.module_flags, header_size, 0, security_offset,
                     header_count)
    header[0x18:0x18 + len(table)] = table
    header[security_offset:security_offset + SECURITY_INFO_BYTES] = security
    header[security_offset + SECURITY_INFO_BYTES:security_offset + security_bytes] = descriptors
    header[data_offset:data_offset + len(data)] = data
    header[import_offset:] = imports
    header_digest = sha1(header[security_offset + 0x17C:], header[:security_offset + 8])
    header[security_offset + 0x164:security_offset + 0x178] = header_digest
    return bytes(header) + bytes(image_data)


def merge_libraries(game_libraries, payload_imports):
    """The game's import libraries with the payload's records appended; returns (libraries, {name: index}).

    payload_imports: {library name: [{"slot", "thunk", "ordinal"}]}, as xsdk's .xsdk.imports records them, with
    their final addresses.
    """
    libraries = [list(library[:4]) + [list(library[4])] for library in game_libraries]
    index_of = {library[0]: index for index, library in enumerate(libraries)}
    for name, entries in sorted(payload_imports.items()):
        if name not in index_of:
            if name not in XSDK_LIBRARY_IDS:
                raise PatchError(f"the payload imports from {name}, which neither the game nor xsdk knows")
            index_of[name] = len(libraries)
            libraries.append([name, XSDK_LIBRARY_IDS[name], XSDK_IMPORT_VERSION, XSDK_IMPORT_VERSION_MIN, []])
        table = libraries[index_of[name]][4]
        for entry in sorted(entries, key=lambda item: item["ordinal"]):
            table.append(entry["slot"])
            if entry["thunk"]:
                table.append(entry["thunk"])
    return libraries, index_of


def tls_slots_for(game):
    tls = game.headers.get(HEADER_TLS_INFO)
    slots = struct.unpack_from(">I", tls, 0)[0] if tls is not None else 0
    return max(slots + EXTRA_TLS_SLOTS, XSDK_TLS_SLOTS)


def set_pe_size_of_image(image, size):
    """Keeps the game's PE header in step with the bigger image: SizeOfImage, little-endian as PE is."""
    pe = struct.unpack_from("<I", image, 0x3C)[0]
    if image[pe:pe + 4] != b"PE\0\0":
        return False
    optional = pe + 4 + 20
    struct.pack_into("<I", image, optional + 56, size)
    return True
