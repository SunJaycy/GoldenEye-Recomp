// tools/xex360/{ppc,xex,elf,patch}.py in C++. Same steps, same names where they fit; see the Python for why.

#include "patcher.h"

#include <algorithm>
#include <cstdarg>
#include <cstdio>
#include <cstring>
#include <map>
#include <optional>
#include <sstream>

namespace ge360::patcher {
namespace {

using Bytes = std::vector<uint8_t>;

[[noreturn]] void Fail(const char* format, ...) {
  char message[512];
  va_list args;
  va_start(args, format);
  std::vsnprintf(message, sizeof message, format, args);
  va_end(args);
  throw PatchError(message);
}

std::string Format(const char* format, ...) {
  char text[512];
  va_list args;
  va_start(args, format);
  std::vsnprintf(text, sizeof text, format, args);
  va_end(args);
  return text;
}

uint32_t Be32(const uint8_t* p) { return uint32_t(p[0]) << 24 | uint32_t(p[1]) << 16 | uint32_t(p[2]) << 8 | p[3]; }
uint16_t Be16(const uint8_t* p) { return uint16_t(p[0] << 8 | p[1]); }
void Put32(uint8_t* p, uint32_t v) {
  p[0] = uint8_t(v >> 24);
  p[1] = uint8_t(v >> 16);
  p[2] = uint8_t(v >> 8);
  p[3] = uint8_t(v);
}
void Put16(uint8_t* p, uint16_t v) {
  p[0] = uint8_t(v >> 8);
  p[1] = uint8_t(v);
}
void Append32(Bytes& out, uint32_t v) {
  uint8_t b[4];
  Put32(b, v);
  out.insert(out.end(), b, b + 4);
}
void Append16(Bytes& out, uint16_t v) {
  out.push_back(uint8_t(v >> 8));
  out.push_back(uint8_t(v));
}
void AppendBytes(Bytes& out, const void* data, size_t size) {
  out.insert(out.end(), static_cast<const uint8_t*>(data), static_cast<const uint8_t*>(data) + size);
}
uint32_t Align(uint32_t value, uint32_t alignment) { return (value + alignment - 1) & ~(alignment - 1); }
void AlignBytes(Bytes& out, size_t alignment) { out.resize((out.size() + alignment - 1) / alignment * alignment); }
int64_t SignExtend(uint32_t value, int bits) {
  const uint64_t sign = 1ull << (bits - 1);
  return int64_t(value & (sign - 1)) - int64_t(value & sign);
}

Sha1Digest Sha1Parts(std::initializer_list<std::pair<const uint8_t*, size_t>> parts) {
  Sha1 sha;
  for (const auto& [data, size] : parts) sha.Update(data, size);
  return sha.Final();
}

// --- ppc.py -----------------------------------------------------------------------------------------------------

constexpr uint32_t kNop = 0x60000000u;
constexpr uint32_t kBlr = 0x4E800020u;

uint32_t Opcode(uint32_t insn) { return insn >> 26; }
bool IsB(uint32_t insn) { return Opcode(insn) == 18; }
bool IsBc(uint32_t insn) { return Opcode(insn) == 16; }
uint32_t BTarget(uint32_t insn, uint32_t pc) {
  const int64_t d = SignExtend(insn & 0x03FFFFFC, 26);
  return uint32_t((insn & 2) ? d : pc + d);
}
uint32_t BcTarget(uint32_t insn, uint32_t pc) {
  const int64_t d = SignExtend(insn & 0xFFFC, 16);
  return uint32_t((insn & 2) ? d : pc + d);
}
uint32_t EncodeB(uint32_t pc, uint32_t target, bool link = false) {
  const int64_t d = int64_t(target) - int64_t(pc);
  if ((d & 3) || d < -(1ll << 25) || d >= (1ll << 25))
    Fail("b from %#010x to %#010x: %+#llx is out of a branch's 32 MB reach", pc, target, (long long)d);
  return 18u << 26 | (uint32_t(d) & 0x03FFFFFC) | uint32_t(link);
}
uint32_t EncodeBc(uint32_t pc, uint32_t target, uint32_t bo, uint32_t bi, bool link) {
  const int64_t d = int64_t(target) - int64_t(pc);
  if ((d & 3) || d < -(1ll << 15) || d >= (1ll << 15)) Fail("bc from %#010x to %#010x is out of reach", pc, target);
  return 16u << 26 | (bo & 31) << 21 | (bi & 31) << 16 | (uint32_t(d) & 0xFFFC) | uint32_t(link);
}
bool IsAddiR1R1(uint32_t insn) { return (insn & 0xFFFF0000u) == 0x38210000u && SignExtend(insn & 0xFFFF, 16) > 0; }
bool LoadsFromR1(uint32_t insn) {
  const uint32_t op = Opcode(insn), base = (insn >> 16) & 31;
  if (base != 1) return false;
  return op == 32 || op == 50 || (op == 58 && (insn & 3) == 0);
}
bool IsMtlr(uint32_t insn) { return (insn & 0xFC1FFFFFu) == 0x7C0803A6u; }
bool IsMtcrf(uint32_t insn) { return (insn & 0xFC100FFFu) == 0x7C000120u; }

// Python's "{:#010x}": 0x and eight lowercase digits.
std::string H(uint32_t v) { return Format("0x%08x", v); }

std::string Describe(uint32_t insn, uint32_t pc) {
  if (insn == kNop) return "nop";
  if (insn == kBlr) return "blr";
  if (IsB(insn))
    return std::string("b") + ((insn & 1) ? "l" : "") + ((insn & 2) ? "a" : "") + " " + H(BTarget(insn, pc));
  if (IsBc(insn))
    return Format("bc%s %u,%u,", (insn & 1) ? "l" : "", (insn >> 21) & 31, (insn >> 16) & 31) + H(BcTarget(insn, pc));
  return ".long " + H(insn);
}

// --- xex.py -----------------------------------------------------------------------------------------------------

constexpr uint32_t kFileFormatInfo = 0x000003FFu;
constexpr uint32_t kDeltaPatch = 0x000005FFu;
constexpr uint32_t kEntryPoint = 0x00010100u;
constexpr uint32_t kImageBase = 0x00010201u;
constexpr uint32_t kImportLibraries = 0x000103FFu;
constexpr uint32_t kTlsInfo = 0x00020104u;
constexpr uint32_t kBoundingPath = 0x000080FFu;
constexpr uint32_t kDeviceId = 0x00008105u;
constexpr uint32_t kSecurityInfoBytes = 0x184, kDescriptorBytes = 0x18, kImageInfoBytes = 0x174;
constexpr uint32_t kHeaderAlign = 0x1000, kPageSize4K = 0x10000000u, kAll = 0xFFFFFFFFu, kZeroRun = 0x1000;
constexpr uint32_t kRecordThunk = 0x01000000u, kRecordThunkSecond = 0x02000000u;
constexpr uint32_t kExtraTlsSlots = 16, kXsdkTlsSlots = 64;

struct Header {
  bool inline_value = false;
  uint32_t value = 0;
  Bytes block;
};

struct Library {
  std::string name;
  uint32_t id, version, version_min;
  std::vector<uint32_t> addresses;
};

struct Xex {
  uint32_t module_flags, header_size, security_offset, image_size, image_flags, load_address, export_table;
  uint8_t xgd2_media_id[16];
  std::map<uint32_t, Header> headers;
  std::vector<uint8_t> page_types;
  uint32_t page_bytes, base, entry;
  Bytes image;
  std::vector<Library> libraries;
};

Xex ReadXex(const Bytes& data) {
  if (data.size() < 0x18 || std::memcmp(data.data(), "XEX2", 4) != 0) Fail("not an XEX2 (no XEX2 magic)");
  Xex x;
  const uint8_t* d = data.data();
  x.module_flags = Be32(d + 4);
  x.header_size = Be32(d + 8);
  x.security_offset = Be32(d + 16);
  const uint32_t count = Be32(d + 20);
  for (uint32_t i = 0; i < count; i++) {
    const uint32_t key = Be32(d + 0x18 + 8 * i), value = Be32(d + 0x18 + 8 * i + 4);
    const uint32_t size = key & 0xFF;
    Header h;
    if (size == 0 || size == 1) {
      h.inline_value = true;
      h.value = value;
    } else {
      const uint32_t length = size == 0xFF ? Be32(d + value) : 4 * size;
      if (value + uint64_t(length) > data.size()) Fail("header %#010x runs past the file", key);
      h.block.assign(d + value, d + value + length);
    }
    x.headers[key] = std::move(h);
  }
  if (x.headers.count(kDeltaPatch)) Fail("this is a delta patch (.xexp), not a whole .xex");
  const uint8_t* s = d + x.security_offset;
  x.image_size = Be32(s + 4);
  x.image_flags = Be32(s + 0x10C);
  x.load_address = Be32(s + 0x110);
  std::memcpy(x.xgd2_media_id, s + 0x140, 16);
  x.export_table = Be32(s + 0x160);
  const uint32_t descriptors = Be32(s + 0x180);
  x.page_bytes = (x.image_flags & kPageSize4K) ? 0x1000 : 0x10000;
  for (uint32_t i = 0; i < descriptors; i++) {
    const uint32_t value = Be32(s + kSecurityInfoBytes + i * kDescriptorBytes);
    x.page_types.insert(x.page_types.end(), value >> 4, uint8_t(value & 0xF));
  }
  x.base = x.headers.count(kImageBase) ? x.headers[kImageBase].value : x.load_address;
  if (!x.headers.count(kEntryPoint)) Fail("the XEX has no entry point");
  x.entry = x.headers[kEntryPoint].value;

  // The image.
  if (!x.headers.count(kFileFormatInfo)) Fail("the XEX has no file format info");
  const Bytes& info = x.headers[kFileFormatInfo].block;
  const uint16_t encryption = Be16(info.data() + 4), compression = Be16(info.data() + 6);
  if (encryption != 0)
    Fail("the XEX is encrypted; decrypt it first: xextool -e u -c u -o out.xex default.xex "
         "(docs/xbox360.md, \"Your game files\")");
  const uint8_t* body = d + x.header_size;
  const size_t body_size = data.size() - x.header_size;
  if (compression == 0) {
    x.image.assign(body, body + std::min<size_t>(body_size, x.image_size));
  } else if (compression == 1) {
    size_t offset = 0;
    for (size_t i = 0; i < (info.size() - 8) / 8; i++) {
      const uint32_t data_bytes = Be32(info.data() + 8 + 8 * i), zero_bytes = Be32(info.data() + 12 + 8 * i);
      if (offset + data_bytes > body_size) Fail("the image is shorter than its blocks say");
      x.image.insert(x.image.end(), body + offset, body + offset + data_bytes);
      x.image.resize(x.image.size() + zero_bytes);
      offset += data_bytes;
    }
  } else if (compression == 2) {
    Fail("the XEX is LZX-compressed; decompress it first: xextool -e u -c u -o out.xex default.xex "
         "(docs/xbox360.md, \"Your game files\")");
  } else {
    Fail("the XEX uses compression type %u, which the patcher doesn't read", compression);
  }
  if (x.image.size() > x.image_size) Fail("the image is longer than the security info says");
  x.image.resize(x.image_size);
  if (x.image.size() < 2 || x.image[0] != 'M' || x.image[1] != 'Z')
    Fail("the image doesn't start with a PE header: is it still encrypted?");
  if (uint64_t(x.page_types.size()) * x.page_bytes < x.image_size) Fail("the page descriptors cover less than the image");

  // Imports.
  if (x.headers.count(kImportLibraries)) {
    const Bytes& b = x.headers[kImportLibraries].block;
    const uint32_t strings_bytes = Be32(b.data() + 4), library_count = Be32(b.data() + 8);
    std::vector<std::string> names;
    for (uint32_t i = 12; i < 12 + strings_bytes;) {
      const char* name = reinterpret_cast<const char*>(b.data() + i);
      const size_t length = strnlen(name, 12 + strings_bytes - i);
      if (length) names.emplace_back(name, length);
      i += uint32_t(length) + 1;
    }
    uint32_t offset = 12 + strings_bytes;
    for (uint32_t i = 0; i < library_count; i++) {
      const uint8_t* r = b.data() + offset;
      Library library;
      library.id = Be32(r + 24);
      library.version = Be32(r + 28);
      library.version_min = Be32(r + 32);
      const uint16_t name_index = Be16(r + 36), entries = Be16(r + 38);
      if (name_index >= names.size()) Fail("an import library names string %u of %zu", name_index, names.size());
      library.name = names[name_index];
      for (uint16_t e = 0; e < entries; e++) library.addresses.push_back(Be32(r + 40 + 4 * e));
      x.libraries.push_back(std::move(library));
      offset += Be32(r);
    }
  }
  return x;
}

Bytes ImportLibrariesHeader(const std::vector<Library>& libraries, Sha1Digest& first_digest) {
  Bytes strings;
  for (const Library& library : libraries) {
    AppendBytes(strings, library.name.c_str(), library.name.size() + 1);
    AlignBytes(strings, 4);
  }
  std::vector<Bytes> records;
  for (size_t i = 0; i < libraries.size(); i++) {
    Bytes body;
    Append32(body, libraries[i].id);
    Append32(body, libraries[i].version);
    Append32(body, libraries[i].version_min);
    Append16(body, uint16_t(i));
    Append16(body, uint16_t(libraries[i].addresses.size()));
    for (uint32_t address : libraries[i].addresses) Append32(body, address);
    records.push_back(std::move(body));
  }
  Sha1Digest next{};
  std::vector<Bytes> chained(records.size());
  for (size_t i = records.size(); i-- > 0;) {
    Bytes record;
    Append32(record, uint32_t(4 + 20 + records[i].size()));
    AppendBytes(record, next.data(), 20);
    AppendBytes(record, records[i].data(), records[i].size());
    chained[i] = std::move(record);
    next = Sha1Parts({{next.data(), 20}, {records[i].data(), records[i].size()}});
  }
  first_digest = next;
  Bytes block = strings;
  for (const Bytes& record : chained) AppendBytes(block, record.data(), record.size());
  Bytes out;
  Append32(out, uint32_t(12 + block.size()));
  Append32(out, uint32_t(strings.size()));
  Append32(out, uint32_t(libraries.size()));
  AppendBytes(out, block.data(), block.size());
  return out;
}

Bytes PageDescriptors(const Bytes& image, const std::vector<uint8_t>& types, uint32_t page_bytes,
                      Sha1Digest& first_digest) {
  Bytes out(types.size() * kDescriptorBytes);
  Sha1Digest next{};
  for (size_t page = types.size(); page-- > 0;) {
    uint8_t* descriptor = out.data() + page * kDescriptorBytes;
    Put32(descriptor, 1u << 4 | types[page]);
    std::memcpy(descriptor + 4, next.data(), 20);
    next = Sha1Parts({{image.data() + page * page_bytes, page_bytes}, {descriptor, kDescriptorBytes}});
  }
  first_digest = next;
  return out;
}

std::vector<std::pair<uint32_t, uint32_t>> CompressionBlocks(const Bytes& image) {
  std::vector<std::pair<uint32_t, uint32_t>> blocks;
  static const uint8_t zero_page[kZeroRun] = {};
  for (size_t offset = 0; offset < image.size(); offset += kZeroRun) {
    const bool zero = std::memcmp(image.data() + offset, zero_page, kZeroRun) == 0;
    if (zero && !blocks.empty()) {
      blocks.back().second += kZeroRun;
    } else if (!blocks.empty() && !blocks.back().second) {
      blocks.back().first += kZeroRun;
    } else {
      blocks.push_back({kZeroRun, 0});
    }
  }
  blocks.back().second = 0;
  return blocks;
}

Bytes WriteXex(const Xex& game, const Bytes& image, const std::vector<uint8_t>& page_types, uint32_t entry,
               const std::vector<Library>& libraries, uint32_t tls_slots) {
  const uint32_t page_bytes = game.page_bytes;
  if (image.size() % page_bytes || image.size() / page_bytes != page_types.size())
    Fail("the new image isn't a whole number of pages, one type each");
  Sha1Digest import_digest, image_digest;
  const Bytes imports = ImportLibrariesHeader(libraries, import_digest);
  const Bytes descriptors = PageDescriptors(image, page_types, page_bytes, image_digest);
  const auto blocks_list = CompressionBlocks(image);

  std::map<uint32_t, Header> headers = game.headers;
  headers[kEntryPoint] = Header{true, entry, {}};
  {
    Header info;
    Append32(info.block, uint32_t(8 + 8 * blocks_list.size()));
    Append16(info.block, 0);
    Append16(info.block, 1);
    for (const auto& [data_bytes, zero_bytes] : blocks_list) {
      Append32(info.block, data_bytes);
      Append32(info.block, zero_bytes);
    }
    headers[kFileFormatInfo] = std::move(info);
  }
  if (headers.count(kTlsInfo)) Put32(headers[kTlsInfo].block.data(), tls_slots);
  headers.erase(kImportLibraries);
  headers.erase(kBoundingPath);
  headers.erase(kDeviceId);

  const uint32_t header_count = uint32_t(headers.size()) + 1;
  const uint32_t security_offset = Align(0x18 + 8 * header_count, 8);
  const uint32_t security_bytes = kSecurityInfoBytes + uint32_t(descriptors.size());
  const uint32_t data_offset = Align(security_offset + security_bytes, 8);
  uint32_t data_bytes = 0;
  for (const auto& [key, header] : headers)
    if (!header.inline_value) data_bytes += Align(uint32_t(header.block.size()), 8);
  const uint32_t header_size = Align(data_offset + data_bytes + uint32_t(imports.size()), kHeaderAlign);
  const uint32_t import_offset = header_size - uint32_t(imports.size());

  Bytes header(header_size);
  std::memcpy(header.data(), "XEX2", 4);
  Put32(&header[4], game.module_flags);
  Put32(&header[8], header_size);
  Put32(&header[12], 0);
  Put32(&header[16], security_offset);
  Put32(&header[20], header_count);
  std::map<uint32_t, Header> all = headers;
  all[kImportLibraries] = Header{};
  uint32_t table = 0x18, data_at = data_offset;
  for (const auto& [key, h] : all) {
    Put32(&header[table], key);
    if (key == kImportLibraries) {
      Put32(&header[table + 4], import_offset);
    } else if (h.inline_value) {
      Put32(&header[table + 4], h.value);
    } else {
      Put32(&header[table + 4], data_at);
      std::memcpy(&header[data_at], h.block.data(), h.block.size());
      data_at += Align(uint32_t(h.block.size()), 8);
    }
    table += 8;
  }
  uint8_t* s = &header[security_offset];
  Put32(s, security_bytes);
  Put32(s + 4, uint32_t(image.size()));
  Put32(s + 0x108, kImageInfoBytes);
  Put32(s + 0x10C, game.image_flags);
  Put32(s + 0x110, game.base);
  std::memcpy(s + 0x114, image_digest.data(), 20);
  Put32(s + 0x128, uint32_t(libraries.size()));
  std::memcpy(s + 0x12C, import_digest.data(), 20);
  std::memcpy(s + 0x140, game.xgd2_media_id, 16);
  Put32(s + 0x160, game.export_table);
  Put32(s + 0x178, kAll);
  Put32(s + 0x17C, kAll);
  Put32(s + 0x180, uint32_t(descriptors.size() / kDescriptorBytes));
  std::memcpy(s + kSecurityInfoBytes, descriptors.data(), descriptors.size());
  std::memcpy(&header[import_offset], imports.data(), imports.size());
  const Sha1Digest header_digest = Sha1Parts({{&header[security_offset + 0x17C], header_size - security_offset - 0x17C},
                                              {header.data(), security_offset + 8}});
  std::memcpy(&header[security_offset + 0x164], header_digest.data(), 20);

  Bytes out = std::move(header);
  size_t offset = 0;
  for (const auto& [data_bytes_block, zero_bytes] : blocks_list) {
    AppendBytes(out, image.data() + offset, data_bytes_block);
    offset += data_bytes_block + zero_bytes;
  }
  return out;
}

uint32_t TlsSlotsFor(const Xex& game) {
  auto it = game.headers.find(kTlsInfo);
  const uint32_t slots = it != game.headers.end() ? Be32(it->second.block.data()) : 0;
  return std::max(slots + kExtraTlsSlots, kXsdkTlsSlots);
}

void SetPeSizeOfImage(Bytes& image, uint32_t size) {
  const uint32_t pe = uint32_t(image[0x3C]) | uint32_t(image[0x3D]) << 8 | uint32_t(image[0x3E]) << 16 |
                      uint32_t(image[0x3F]) << 24;
  if (pe + 24 + 60 > image.size() || std::memcmp(&image[pe], "PE\0\0", 4) != 0) return;
  uint8_t* field = &image[pe + 4 + 20 + 56];
  field[0] = uint8_t(size);
  field[1] = uint8_t(size >> 8);
  field[2] = uint8_t(size >> 16);
  field[3] = uint8_t(size >> 24);
}

// --- elf.py -----------------------------------------------------------------------------------------------------

constexpr uint32_t SHT_SYMTAB = 2, SHT_RELA = 4, SHT_NOBITS = 8, SHT_REL = 9;
constexpr uint32_t SHF_WRITE = 1, SHF_ALLOC = 2, SHF_EXECINSTR = 4;
constexpr uint16_t SHN_UNDEF = 0, SHN_ABS = 0xFFF1;
constexpr uint8_t STT_SECTION = 3;

struct Section {
  std::string name;
  uint32_t kind, flags, address, size, link, info;
  Bytes data;
};

struct Symbol {
  std::string name;
  uint32_t value;
  uint16_t shndx;
  uint8_t type;
};

bool Moves(uint16_t shndx) { return shndx != SHN_UNDEF && shndx != SHN_ABS && shndx < 0xFF00; }

struct Elf {
  uint32_t entry;
  std::vector<Section> sections;
  std::vector<Symbol> symbols;
  std::map<std::string, size_t> symbol_names;

  explicit Elf(const Bytes& data) {
    const uint8_t* d = data.data();
    if (data.size() < 52 || std::memcmp(d, "\x7f" "ELF", 4) != 0 || d[4] != 1 || d[5] != 2 || Be16(d + 18) != 20)
      Fail("the payload isn't a 32-bit big-endian PowerPC ELF");
    entry = Be32(d + 24);
    const uint32_t section_offset = Be32(d + 32);
    const uint16_t count = Be16(d + 48), names_index = Be16(d + 50);
    const uint8_t* names = d + Be32(d + section_offset + 40 * names_index + 16);
    for (uint16_t i = 0; i < count; i++) {
      const uint8_t* h = d + section_offset + 40 * i;
      Section s;
      s.name = reinterpret_cast<const char*>(names + Be32(h));
      s.kind = Be32(h + 4);
      s.flags = Be32(h + 8);
      s.address = Be32(h + 12);
      const uint32_t offset = Be32(h + 16);
      s.size = Be32(h + 20);
      s.link = Be32(h + 24);
      s.info = Be32(h + 28);
      if (s.kind != SHT_NOBITS) s.data.assign(d + offset, d + offset + s.size);
      sections.push_back(std::move(s));
    }
    for (const Section& s : sections) {
      if (s.kind != SHT_SYMTAB) continue;
      const Bytes& strings = sections[s.link].data;
      for (size_t i = 0; i < s.data.size() / 16; i++) {
        const uint8_t* e = s.data.data() + 16 * i;
        Symbol symbol{reinterpret_cast<const char*>(strings.data() + Be32(e)), Be32(e + 4), Be16(e + 14),
                      uint8_t(e[12] & 0xF)};
        symbols.push_back(symbol);
        if (!symbol.name.empty()) symbol_names.emplace(symbol.name, symbols.size() - 1);
      }
    }
  }

  std::vector<Section*> Loaded() {
    std::vector<Section*> out;
    for (Section& s : sections)
      if ((s.flags & SHF_ALLOC) && s.size) out.push_back(&s);
    return out;
  }

  uint32_t SymbolValue(const std::string& name) const {
    auto it = symbol_names.find(name);
    if (it == symbol_names.end()) Fail("the payload has no symbol %s", name.c_str());
    return symbols[it->second].value;
  }

  std::pair<uint32_t, uint32_t> Span() {
    uint32_t low = 0xFFFFFFFFu, high = 0;
    for (Section* s : Loaded()) {
      low = std::min(low, s->address);
      high = std::max(high, s->address + s->size);
    }
    return {low, high};
  }

  int Rebase(uint32_t delta) {
    if (delta & 0xFFFF) Fail("the payload moves by %#x, not a whole number of 64 KB pages", delta);
    bool any = false;
    int fixed = 0;
    for (const Section& relocations : sections) {
      if (relocations.kind != SHT_RELA && relocations.kind != SHT_REL) continue;
      any = true;
      if (relocations.kind == SHT_REL) Fail("%s: REL relocations; PowerPC uses RELA", relocations.name.c_str());
      Section& target = sections[relocations.info];
      if (!(target.flags & SHF_ALLOC)) continue;
      const Bytes& symtab = sections[relocations.link].data;
      for (size_t i = 0; i < relocations.data.size() / 12; i++) {
        const uint8_t* r = relocations.data.data() + 12 * i;
        const uint32_t offset = Be32(r), info = Be32(r + 4);
        const int32_t addend = int32_t(Be32(r + 8));
        const uint32_t kind = info & 0xFF, index = info >> 8;
        if (kind == 0) continue;
        const uint8_t* e = symtab.data() + 16 * index;
        fixed += Fix(target, offset, kind, Be32(e + 4), Be16(e + 14), uint8_t(e[12] & 0xF), addend, delta);
      }
    }
    if (delta && !any) Fail("the payload has no relocations: link it with --emit-relocs");
    for (Section* s : Loaded()) s->address += delta;
    for (Symbol& symbol : symbols)
      if (Moves(symbol.shndx)) symbol.value += delta;
    entry += delta;
    return fixed;
  }

  int Fix(Section& target, uint32_t address, uint32_t kind, uint32_t symbol_value, uint16_t shndx, uint8_t type,
          int32_t addend, uint32_t delta) {
    const bool relative = kind == 10 || kind == 11 || kind == 12 || kind == 13 || kind == 26;
    const bool absolute = kind == 1 || (kind >= 2 && kind <= 9);
    const bool moves = Moves(shndx);
    if (shndx == SHN_UNDEF && type != STT_SECTION && relative)
      Fail("a branch at %#010x to an undefined symbol: the payload didn't link whole", address);
    if (target.kind == SHT_NOBITS) Fail("a relocation into %s, which holds no bytes", target.name.c_str());
    uint8_t* field = target.data.data() + (address - target.address);
    const uint32_t value = uint32_t(symbol_value + addend + (moves ? delta : 0));
    if (relative) {
      if (moves) return 0;
      const uint32_t pc = address + delta;
      const int64_t displacement = SignExtend(value - pc, 32);
      if (kind == 26) {
        Put32(field, uint32_t(displacement));
        return 1;
      }
      const uint32_t insn = Be32(field);
      if (kind == 10) {
        if (displacement < -(1ll << 25) || displacement >= (1ll << 25))
          Fail("a call at %#010x can't reach %#010x from the payload's new place", pc, value);
        Put32(field, (insn & ~0x03FFFFFCu) | (uint32_t(displacement) & 0x03FFFFFC));
      } else {
        if (displacement < -(1ll << 15) || displacement >= (1ll << 15))
          Fail("a branch at %#010x can't reach %#010x", pc, value);
        Put32(field, (insn & ~0xFFFCu) | (uint32_t(displacement) & 0xFFFC));
      }
      return 1;
    }
    if (!absolute)
      Fail("relocation type %u at %#010x: build the payload -msdata=none, with no TLS and no PIC", kind, address);
    if (!moves) return 0;
    switch (kind) {
      case 1: Put32(field, value); break;
      case 4: Put16(field, uint16_t(value)); break;
      case 5: Put16(field, uint16_t(value >> 16)); break;
      case 6: Put16(field, uint16_t((value + 0x8000) >> 16)); break;
      case 3:
        if (SignExtend(value, 32) != SignExtend(value & 0xFFFF, 16))
          Fail("a 16-bit address at %#010x no longer fits", address);
        Put16(field, uint16_t(value));
        break;
      default: {
        const uint32_t insn = Be32(field), mask = kind == 2 ? 0x03FFFFFCu : 0xFFFCu;
        Put32(field, (insn & ~mask) | (value & mask));
      }
    }
    return 1;
  }

  void PageImage(uint32_t base, uint32_t page_bytes, Bytes& image, std::vector<uint8_t>& types) {
    const auto [start, end] = Span();
    if (start < base || base % page_bytes) Fail("the payload doesn't start on its page");
    image.assign((end - base + page_bytes - 1) / page_bytes * page_bytes, 0);
    std::vector<uint8_t> kinds(image.size() / page_bytes, 0);
    for (Section* s : Loaded()) {
      const uint32_t offset = s->address - base;
      std::copy(s->data.begin(), s->data.end(), image.begin() + offset);
      const uint8_t kind = (s->flags & SHF_EXECINSTR) ? 1 : (s->flags & SHF_WRITE) ? 2 : 3;
      for (uint32_t page = offset / page_bytes; page <= (offset + s->size - 1) / page_bytes; page++) {
        if (kinds[page] && kinds[page] != kind) Fail("%s shares a page with a section of another kind", s->name.c_str());
        kinds[page] = kind;
      }
    }
    types.clear();
    for (uint8_t kind : kinds) types.push_back(kind ? kind : 3);
  }

  struct Import {
    uint32_t slot, thunk, ordinal;
  };
  // {library: [imports]}, sorted by library name as Python's dict iteration of sorted() isn't: kept in record order.
  std::vector<std::pair<std::string, std::vector<Import>>> XsdkImports() {
    std::vector<std::pair<std::string, std::vector<Import>>> libraries;
    for (const Section& s : sections) {
      if (s.name != ".xsdk.imports") continue;
      for (size_t offset = 0; offset + 32 <= s.data.size(); offset += 32) {
        const uint8_t* r = s.data.data() + offset;
        const std::string name(reinterpret_cast<const char*>(r + 16), strnlen(reinterpret_cast<const char*>(r + 16), 16));
        auto it = std::find_if(libraries.begin(), libraries.end(), [&](const auto& l) { return l.first == name; });
        if (it == libraries.end()) {
          libraries.push_back({name, {}});
          it = libraries.end() - 1;
        }
        it->second.push_back({Be32(r), Be32(r + 4), Be32(r + 8)});
      }
      break;
    }
    return libraries;
  }
};

// --- patch.py ---------------------------------------------------------------------------------------------------

constexpr uint32_t kPayloadPage = 0x10000;
constexpr int kEpilogueLimit = 48;
constexpr uint32_t kPatchInfoMagic = 0x47453336u;

struct Site {
  uint32_t address;
  std::string mode, name, trampoline, slot, why;
  std::optional<uint32_t> expect, expect_bl, write;
  bool returns = false;
};

std::vector<Site> ReadPlan(const std::string& text) {
  std::vector<Site> sites;
  std::istringstream lines(text);
  std::string line;
  auto number = [](const std::string& field) -> std::optional<uint32_t> {
    if (field == "-") return std::nullopt;
    return uint32_t(std::stoul(field, nullptr, 0));
  };
  while (std::getline(lines, line)) {
    if (line.empty() || line[0] == '#') continue;
    std::istringstream fields(line);
    std::string address, expect, expect_bl, write, trampoline, slot, returns;
    Site site;
    if (!(fields >> address >> site.mode >> site.name >> expect >> expect_bl >> write >> trampoline >> slot >> returns))
      Fail("a plan line the launcher can't read: %s", line.c_str());
    site.address = uint32_t(std::stoul(address, nullptr, 0));
    site.expect = number(expect);
    site.expect_bl = number(expect_bl);
    site.write = number(write);
    site.trampoline = trampoline == "-" ? "" : trampoline;
    site.slot = slot == "-" ? "" : slot;
    site.returns = returns == "1";
    std::getline(fields >> std::ws, site.why);
    sites.push_back(std::move(site));
  }
  return sites;
}

std::vector<uint32_t> RelocatedSlot(uint32_t insn, uint32_t site, uint32_t slot) {
  if (IsB(insn) && !(insn & 2)) return {EncodeB(slot, BTarget(insn, site), insn & 1), kNop, kNop};
  if (IsBc(insn) && !(insn & 2)) {
    const uint32_t bo = (insn >> 21) & 31, bi = (insn >> 16) & 31, target = BcTarget(insn, site);
    if ((insn & 1) && target == site + 4)
      Fail("%#010x reads its own address (bcl to the next instruction); hook another", site);
    return {EncodeBc(slot, slot + 8, bo, bi, insn & 1), EncodeB(slot + 4, slot + 12), EncodeB(slot + 8, target)};
  }
  return {insn, kNop, kNop};
}

template <typename Read>
bool EpilogueFollows(Read read, uint32_t address) {
  int helper_depth = 0;
  for (int i = 0; i < kEpilogueLimit; i++) {
    const uint32_t insn = read(address);
    if (insn == kBlr) return true;
    if (IsAddiR1R1(insn) || LoadsFromR1(insn) || IsMtlr(insn) || IsMtcrf(insn)) {
      address += 4;
      continue;
    }
    if (IsB(insn) && !(insn & 3) && helper_depth == 0) {
      helper_depth = 1;
      address = BTarget(insn, address);
      continue;
    }
    const uint32_t base = (insn >> 16) & 31, op = Opcode(insn);
    if (helper_depth && (op == 58 || op == 50 || op == 32) && (base == 1 || base == 12)) {
      address += 4;
      continue;
    }
    if (helper_depth && (insn & 0xFC1FFFFFu) == 0x7C0803A6u) {
      address += 4;
      continue;
    }
    return false;
  }
  return false;
}

}  // namespace

Sha1Digest Sha1Of(const std::vector<uint8_t>& data) {
  Sha1 sha;
  sha.Update(data.data(), data.size());
  return sha.Final();
}

std::string Hex(const uint8_t* data, size_t size) {
  std::string out;
  for (size_t i = 0; i < size; i++) out += Format("%02x", data[i]);
  return out;
}

Result Patch(const std::vector<uint8_t>& game_bytes, const std::vector<uint8_t>& payload_bytes,
             const std::string& plan_text) {
  Xex game = ReadXex(game_bytes);
  Elf payload(payload_bytes);
  const std::vector<Site> plan = ReadPlan(plan_text);
  Result result;
  auto say = [&](std::string line) { result.report.push_back(std::move(line)); };

  const uint32_t game_end = game.base + uint32_t(game.image.size());
  const uint32_t base = Align(game_end, kPayloadPage);
  const uint32_t link_base = payload.Span().first & ~(kPayloadPage - 1);
  const uint32_t delta = base - link_base;
  const int fixed = payload.Rebase(delta);
  say("game: image " + H(game.base) + "-" + H(game_end) + ", entry " + H(game.entry) + ", " +
      std::to_string(game.libraries.size()) + " import libraries, " + std::to_string(game.page_bytes / 1024) +
      " KB pages");
  say("payload: linked at " + H(link_base) + ", placed at " + H(base) + " (" + std::to_string(fixed) +
      " relocations fixed)");
  if (game.page_bytes != kPayloadPage) Fail("the game's image has 4 KB pages; the payload is laid out on 64 KB pages");

  Bytes payload_image;
  std::vector<uint8_t> payload_types;
  payload.PageImage(base, kPayloadPage, payload_image, payload_types);
  Bytes image = game.image;
  image.resize(base - game.base, 0);
  image.insert(image.end(), payload_image.begin(), payload_image.end());
  const uint32_t game_pages = (base - game.base) / kPayloadPage;
  std::vector<uint8_t> page_types = game.page_types;
  page_types.resize(game_pages, 3);
  page_types.insert(page_types.end(), payload_types.begin(), payload_types.end());

  auto offset = [&](uint32_t address) -> size_t {
    const int64_t o = int64_t(address) - game.base;
    if (o < 0 || o + 4 > int64_t(image.size())) Fail("%#010x is outside the image", address);
    return size_t(o);
  };
  auto read = [&](uint32_t address) { return Be32(&image[offset(address)]); };
  auto write = [&](uint32_t address, uint32_t value) { Put32(&image[offset(address)], value); };

  int counts_skip = 0, counts_patch = 0, counts_native = 0;
  for (const Site& site : plan) {
    const uint32_t address = site.address;
    if (site.mode == "skip") {
      counts_skip++;
      say(H(address) + " " + site.name + ": skipped (" + site.why + ")");
      continue;
    }
    if (address < game.base || address >= game_end) Fail("hook address %#010x isn't in the game's image", address);
    const uint32_t found = read(address);
    if (site.expect && found != *site.expect)
      Fail("%s at %#010x: found %s, expected %s. Is this the XEX ge_config.toml was made for?", site.name.c_str(),
           address, Describe(found, address).c_str(), Describe(*site.expect, address).c_str());
    if (site.expect_bl && found != EncodeB(address, *site.expect_bl, true))
      Fail("%s at %#010x: found %s, expected bl %#010x. Is this the XEX ge_config.toml was made for?",
           site.name.c_str(), address, Describe(found, address).c_str(), *site.expect_bl);
    if (site.mode == "patch") {
      counts_patch++;
      write(address, *site.write);
      say(H(address) + " " + site.name + ": " + Describe(found, address) + " -> " + Describe(*site.write, address));
      continue;
    }
    if (site.mode != "native") Fail("%s: mode %s", site.name.c_str(), site.mode.c_str());
    counts_native++;
    const uint32_t trampoline = payload.SymbolValue(site.trampoline);
    if (site.returns && !EpilogueFollows(read, address + 4))
      Fail("%s at %#010x returns, but what follows isn't the function's epilogue: the console can't return from the "
           "middle of a function the way the PC's C++ does",
           site.name.c_str(), address);
    if (!site.slot.empty()) {
      const uint32_t slot = payload.SymbolValue(site.slot);
      const auto words = RelocatedSlot(found, address, slot);
      for (size_t i = 0; i < words.size(); i++) write(slot + 4 * uint32_t(i), words[i]);
    }
    write(address, EncodeB(address, trampoline));
    say(H(address) + " " + site.name + ": " + Describe(found, address) + " -> b " + H(trampoline) +
        (site.slot.empty() ? "" : " (kept in its slot)"));
  }

  // Imports: the payload's, moved, join the game's libraries (xex.py, merge_libraries).
  auto imports = payload.XsdkImports();
  std::sort(imports.begin(), imports.end(), [](const auto& a, const auto& b) { return a.first < b.first; });
  for (auto& [name, entries] : imports)
    for (auto& entry : entries) {
      entry.slot += delta;
      if (entry.thunk) entry.thunk += delta;
    }
  std::vector<Library> libraries = game.libraries;
  std::map<std::string, uint32_t> index_of;
  for (size_t i = 0; i < libraries.size(); i++) index_of.emplace(libraries[i].name, uint32_t(i));
  size_t import_count = 0;
  std::string import_names;
  for (auto& [name, entries] : imports) {
    if (!index_of.count(name)) {
      uint32_t id;
      if (name == "xboxkrnl.exe") id = 0x45DC17E0u;
      else if (name == "xam.xex") id = 0xFCA15C76u;
      else Fail("the payload imports from %s, which neither the game nor xsdk knows", name.c_str());
      index_of[name] = uint32_t(libraries.size());
      libraries.push_back({name, id, 2u << 28 | 0u << 24 | 21256u << 8, 2u << 28 | 0u << 24 | 1861u << 8, {}});
    }
    auto sorted = entries;
    std::stable_sort(sorted.begin(), sorted.end(), [](const auto& a, const auto& b) { return a.ordinal < b.ordinal; });
    auto& table = libraries[index_of[name]].addresses;
    for (const auto& entry : sorted) {
      table.push_back(entry.slot);
      if (entry.thunk) table.push_back(entry.thunk);
    }
    const uint32_t index = index_of[name];
    for (const auto& entry : entries) {
      std::vector<std::pair<uint32_t, uint32_t>> records{{entry.slot, 0}};
      if (entry.thunk) {
        records.push_back({entry.thunk, kRecordThunk});
        records.push_back({entry.thunk + 4, kRecordThunkSecond});
      }
      for (const auto& [address, kind] : records) {
        if ((read(address) & 0xFFFF) != entry.ordinal)
          Fail("%s ordinal %#x: its record at %#010x reads %#010x", name.c_str(), entry.ordinal, address, read(address));
        write(address, kind | index << 16 | entry.ordinal);
      }
    }
    import_count += entries.size();
    import_names += (import_names.empty() ? "" : ", ") + name;
  }
  say("imports: " + std::to_string(import_count) + " of the payload's, into " + import_names);

  const Sha1Digest digest = Sha1Of(game.image);
  const uint32_t info_address = payload.SymbolValue("ge360_patch_info");
  uint8_t* info = &image[offset(info_address)];
  Put32(info, kPatchInfoMagic);
  Put32(info + 4, game.entry);
  Put32(info + 8, game.base);
  Put32(info + 12, uint32_t(game.image.size()));
  Put32(info + 16, base);
  Put32(info + 20, uint32_t(counts_native));
  std::memcpy(info + 24, digest.data(), 20);

  SetPeSizeOfImage(image, uint32_t(image.size()));
  result.xex = WriteXex(game, image, page_types, payload.entry, libraries, TlsSlotsFor(game));
  say("hooks: " + std::to_string(counts_native) + " trampolines, " + std::to_string(counts_patch) +
      " instruction patches, " + std::to_string(counts_skip) + " skipped");
  say("xex: entry " + H(payload.entry) + " (the payload's start, then the game's " + H(game.entry) + "), image " +
      Format("%#x", unsigned(image.size())) + " bytes, game sha1 " + Hex(digest.data(), 20));
  return result;
}

}  // namespace ge360::patcher
