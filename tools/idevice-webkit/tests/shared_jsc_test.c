/* Builds a synthetic image the way dyld maps one, so the export-trie resolver
   and the `s_mainRunLoop` decode are checked without a device.

   The two things this pins are the ones that were wrong in the first version
   and that no amount of reading the sources would have caught:

   - a node's children start after the node's terminal block, which is
     `<uleb terminal size>` followed by that many bytes, not at a fixed offset
     from the node start;
   - an edge is a NUL-terminated string, not a single byte.

   Each mistake made every lookup miss on the device. The resolver is also held
   to the two trie locations: an ordinary image's `LC_DYLD_EXPORTS_TRIE` offset
   counts from the image header, a shared-cache image's counts from the cache
   file and is rebased through `__LINKEDIT`. The device reading for the second
   is `_malloc` in the shared cache resolving to 0x1e54 for a header at
   0x1b15e7000, which is dlsym's 0x1b15e8e54.

   The `RunLoop::main` body is two real instructions, `adrp x8, page` and
   `ldr x0, [x8, #offset]`, which is what the device's 16.1 JavaScriptCore
   carries; the test asserts the decoded slot address and reads a value out of
   it through shared_jsc_initialize with a non-zero slot, which is the branch
   that must not call anything. */

#include <stdio.h>
#include <string.h>

#include "../src/shared_jsc.h"
#include "../src/types.h"

#define image_bytes 0x20000
#define text_address 0x100000000ull
#define link_delta 0x2000ull
#define link_file_offset 0x100u
#define trie_relative 0x3000ull
#define main_offset 0x100ull
#define slot_offset 0x2018ull

static unsigned char image[image_bytes];

static void put32(usize at, u32 value) {
  memcpy(image + at, &value, 4);
}

static void put64(usize at, u64 value) {
  memcpy(image + at, &value, 8);
}

static void put_name(usize at, const char *name) {
  memcpy(image + at, name, strlen(name));
}

static usize command_cursor;

/* Writes one LC_SEGMENT_64 with no sections. */
static void put_segment(const char *segment, u64 address, u64 fileOffset) {
  usize at = command_cursor;
  put32(at, 0x19);
  put32(at + 4, 72);
  put_name(at + 8, segment);
  put64(at + 24, address);
  put64(at + 32, image_bytes);
  put64(at + 40, fileOffset);
  put64(at + 48, image_bytes);
  put32(at + 64, 2);
  command_cursor += 72;
}

static void put_exports_trie(u32 dataOffset, u32 dataSize) {
  usize at = command_cursor;
  put32(at, 0x80000033);
  put32(at + 4, 16);
  put32(at + 8, dataOffset);
  put32(at + 12, dataSize);
  command_cursor += 16;
}

static usize put_uleb(usize at, u64 value) {
  usize written = 0;
  do {
    u8 byte = (u8)(value & 0x7fu);
    value >>= 7;
    if (value != 0) {
      byte |= 0x80u;
    }
    image[at + written++] = byte;
  } while (value != 0);
  return written;
}

static void put_header_at(usize at, u32 commandCount, u32 commandBytes) {
  put32(at, 0xfeedfacfu);
  put32(at + 4, 0x0100000cu);
  put32(at + 8, 0);
  put32(at + 12, 6);
  put32(at + 16, commandCount);
  put32(at + 20, commandBytes);
}

static void put_header(u32 commandCount, u32 commandBytes) {
  put_header_at(0, commandCount, commandBytes);
}

/* A two-name trie: one root with two children, each a name edge to a leaf
   whose terminal block carries `flags` then `value`. Returns the trie's byte
   size. Only one-byte child offsets are produced, which is all this image
   needs and keeps the writer simple. */
typedef struct trie_entry {
  const char *name;
  u64 value;
} trie_entry;

static u32 write_trie(usize at, const trie_entry *entries, usize count) {
  usize cursor = at;
  image[cursor++] = 0;             /* root terminal size */
  image[cursor++] = (u8)count;     /* root child count */
  usize edge_field[8];
  for (usize index = 0; index < count; index++) {
    usize length = strlen(entries[index].name);
    memcpy(image + cursor, entries[index].name, length);
    cursor += length;
    image[cursor++] = 0;
    edge_field[index] = cursor;
    cursor++;                      /* one-byte child offset, patched below */
  }
  for (usize index = 0; index < count; index++) {
    usize leaf = cursor;
    usize offset = leaf - at;
    if (offset > 0x7f) {
      return 0;
    }
    for (usize position = 0; position < count; position++) {
      if (position == index) {
        image[edge_field[position]] = (u8)offset;
      }
    }
    /* Terminal record: flags 0, then the value as a uleb. */
    usize valueBytes = 1;
    u64 remaining = entries[index].value;
    while (remaining >= 0x80u) {
      remaining >>= 7;
      valueBytes++;
    }
    image[cursor++] = (u8)(1 + valueBytes); /* terminal size */
    image[cursor++] = 0;                    /* flags */
    cursor += put_uleb(cursor, entries[index].value);
    image[cursor++] = 0;                    /* leaf child count */
  }
  return (u32)(cursor - at);
}

/* ADRP x8, page and LDR x0, [x8, #offset], for a slot at `slotVm`. */
static void write_run_loop_main(usize at, u64 slotVm) {
  u64 instructionAddress = text_address + main_offset;
  i64 pageDelta = (i64)((slotVm & ~0xfffull) - (instructionAddress & ~0xfffull));
  i64 immediate = pageDelta >> 12;
  u32 immlo = (u32)(immediate & 3);
  u32 immhi = (u32)((immediate >> 2) & 0x7ffff);
  u32 adrp = 0x90000000u | (immlo << 29) | (immhi << 5) | 8u;
  u32 offset = (u32)(slotVm & 0xfffull);
  u32 ldr = 0xf9400000u | ((offset / 8) << 10) | (8u << 5) | 0u;
  put32(at, adrp);
  put32(at + 4, ldr);
}

static int failures;

static void check(int condition, const char *message) {
  if (!condition) {
    printf("FAIL %s\n", message);
    failures++;
  }
}

/* An ordinary image: the trie offset counts from the header. */
static void case_ordinary_image(void) {
  memset(image, 0, sizeof(image));
  put_header(3, 72 + 72 + 16);
  command_cursor = 0x20;
  put_segment("__TEXT", text_address, 0);
  put_segment("__LINKEDIT", 0x200000000ull, 0x10000);
  put_exports_trie(0x4000, 0x100);
  trie_entry entries[1] = {{"__ZN3WTF20initializeMainThreadEv", 0x1000}};
  write_trie(0x4000, entries, 1);
  u64 value = 0;
  void *resolved = shared_jsc_export(image, 0, 0, "__ZN3WTF20initializeMainThreadEv", &value);
  check(value == 0x1000, "ordinary image value offset");
  check(resolved == (void *)(image + 0x1000), "ordinary image value is header-relative");
  check(shared_jsc_export(image, 0, 0, "__ZN3WTF7RunLoop4mainEv", &value) == NULL,
        "a name the trie does not hold resolves to nothing");
}

/* A shared-cache image: the header is inside the cache range and the trie
   offset counts from the cache file, so it is rebased through __LINKEDIT. */
static void case_shared_cache_image(void) {
  memset(image, 0, sizeof(image));
  put_header(3, 72 + 72 + 16);
  command_cursor = 0x20;
  put_segment("__TEXT", text_address, 0);
  put_segment("__LINKEDIT", text_address + link_delta, link_file_offset);
  u32 trieOffset = (u32)(link_file_offset + trie_relative);
  put_exports_trie(trieOffset, 0x200);
  trie_entry entries[2] = {
      {"__ZN3WTF20initializeMainThreadEv", 0x1234},
      {"__ZN3WTF7RunLoop4mainEv", main_offset},
  };
  /* The trie lands at header + link_delta + (trieOffset - link_file_offset),
     which is `trie_relative` into the image. */
  write_trie((usize)(link_delta + trie_relative), entries, 2);
  u64 cacheBase = (u64)(usize)image;
  u64 cacheSize = sizeof(image);
  u64 value = 0;
  void *resolved =
      shared_jsc_export(image, cacheBase, cacheSize, "__ZN3WTF20initializeMainThreadEv", &value);
  check(value == 0x1234, "shared-cache image value offset");
  check(resolved == (void *)(image + 0x1234), "shared-cache image value is header-relative");
  u64 mainValue = 0;
  check(shared_jsc_export(image, cacheBase, cacheSize, "__ZN3WTF7RunLoop4mainEv", &mainValue) ==
            (void *)(image + main_offset),
        "shared-cache image resolves RunLoop::main");
}

/* The full path: the image table answers this one image, the cache range holds
   it, the slot is non-zero, so the outcome is skipped and the slot address is
   what the decode produced. Nothing is called, which is the point. */
static u32 table_count;
static const void *table_header;

u32 _dyld_image_count(void) {
  return table_count;
}
const void *_dyld_get_image_header(u32 index) {
  return index == 0 ? table_header : NULL;
}
void *_dyld_get_shared_cache_range(usize *size) {
  *size = sizeof(image);
  return image;
}

static void case_nonzero_slot_skips(void) {
  memset(image, 0, sizeof(image));
  put_header(3, 72 + 72 + 16);
  command_cursor = 0x20;
  put_segment("__TEXT", text_address, 0);
  put_segment("__LINKEDIT", text_address + link_delta, link_file_offset);
  u32 trieOffset = (u32)(link_file_offset + trie_relative);
  put_exports_trie(trieOffset, 0x200);
  trie_entry entries[2] = {
      {"__ZN3WTF20initializeMainThreadEv", 0x1234},
      {"__ZN3WTF7RunLoop4mainEv", main_offset},
  };
  write_trie((usize)(link_delta + trie_relative), entries, 2);
  write_run_loop_main((usize)main_offset, text_address + slot_offset);
  u64 slotValue = 0x000000010d004180ull;
  memcpy(image + slot_offset, &slotValue, sizeof(slotValue));
  table_count = 1;
  table_header = image;
  shared_jsc_result result;
  shared_jsc_initialize(&result, true);
  check(result.status == shared_jsc_skipped_nonzero, "non-zero slot is skipped");
  check(result.main_run_loop_slot == (void *)(image + slot_offset), "slot address decoded");
  check(result.slot_before == slotValue, "slot before read back");
  check(result.initialize_main_thread == (void *)(image + 0x1234), "export resolved");

  /* A host that did not link system WebKit is left alone. */
  shared_jsc_initialize(&result, false);
  check(result.status == shared_jsc_skipped_no_image, "lazy host is skipped");
}

/* The shape the device actually has: the dyld image list holds no
   JavaScriptCore at all, and only the cache's own image table names it.

   The cache header sits at the start of the same buffer, so the buffer is the
   cache mapping and its slide is zero; the image is behind the table at
   0x8000. The table entry's `loadAddress` is the image's runtime address,
   which is what the search has to add the slide to. */

#define cache_mapping_record 0x200
#define cache_images_text 0x400
#define cache_path_at 0x500
#define cache_image_at 0x8000

static void put_cache_header(u64 mapping_address, u64 mapping_size, u64 images_text_offset,
                             u64 images_text_count) {
  memcpy(image, "dyld_v1  arm64e", 15);
  put32(16, cache_mapping_record);
  put32(20, 1);
  put64(cache_mapping_record, mapping_address);
  put64(cache_mapping_record + 8, mapping_size);
  put64(cache_mapping_record + 16, 0);
  put32(cache_mapping_record + 24, 0);
  put32(cache_mapping_record + 28, 0);
  put64(136, images_text_offset);
  put64(144, images_text_count);
}

static void put_cache_image_entry(usize record_at, u64 load_address, u32 path_offset) {
  memset(image + record_at, 0, 16);
  put64(record_at + 16, load_address);
  put32(record_at + 24, 0);
  put32(record_at + 28, path_offset);
}

/* One image that defines both exports, with a non-zero slot so nothing is
   called. It is placed at `cache_image_at` and the table names it. */
static void case_cache_table_image(void) {
  memset(image, 0, sizeof(image));
  u64 cache_base = (u64)(usize)image;
  u64 image_address = cache_base + cache_image_at;
  put_cache_header(cache_base, sizeof(image), cache_images_text, 1);
  put_name(cache_path_at, "/System/Library/Frameworks/JavaScriptCore.framework/JavaScriptCore");
  put_cache_image_entry(cache_images_text, image_address, cache_path_at);

  put_header_at((usize)cache_image_at, 3, 72 + 72 + 16);
  command_cursor = (usize)cache_image_at + 0x20;
  put_segment("__TEXT", text_address, 0);
  put_segment("__LINKEDIT", text_address + link_delta, link_file_offset);
  put_exports_trie((u32)(link_file_offset + trie_relative), 0x200);
  trie_entry entries[2] = {
      {"__ZN3WTF20initializeMainThreadEv", 0x1234},
      {"__ZN3WTF7RunLoop4mainEv", main_offset},
  };
  write_trie((usize)(cache_image_at + link_delta + trie_relative), entries, 2);
  write_run_loop_main((usize)(cache_image_at + main_offset), text_address + slot_offset);
  u64 slotValue = 0x000000010d004180ull;
  memcpy(image + cache_image_at + slot_offset, &slotValue, sizeof(slotValue));

  table_count = 0; /* the dyld image list holds no JavaScriptCore at all */
  shared_jsc_result result;
  shared_jsc_initialize(&result, true);
  check(result.status == shared_jsc_skipped_nonzero,
        "the cache table is used when the dyld list holds no image");
  check(result.image_index == 0, "the table entry index is reported");
  check(result.initialize_main_thread == (void *)(usize)(image_address + 0x1234),
        "cache table image export resolved");
  check(result.main_run_loop_slot == (void *)(usize)(image_address + slot_offset),
        "cache table image slot decoded");
  check(result.slot_before == slotValue, "cache table image slot read back");

  /* A header that does not open with the cache magic is not walked. */
  image[0] = 'x';
  shared_jsc_initialize(&result, true);
  check(result.status == shared_jsc_skipped_no_image, "a non-cache header is not walked");
  image[0] = (u8)'d';
}

/* An image in the cache range that defines neither export is not the
   JavaScriptCore, so nothing is resolved. */
static void case_other_cache_image(void) {
  memset(image, 0, sizeof(image));
  put_header(3, 72 + 72 + 16);
  command_cursor = 0x20;
  put_segment("__TEXT", text_address, 0);
  put_segment("__LINKEDIT", text_address + link_delta, link_file_offset);
  put_exports_trie((u32)(link_file_offset + trie_relative), 0x100);
  trie_entry entries[1] = {{"_malloc", 0x40}};
  write_trie((usize)(link_delta + trie_relative), entries, 1);
  table_count = 1;
  table_header = image;
  shared_jsc_result result;
  shared_jsc_initialize(&result, true);
  check(result.status == shared_jsc_skipped_no_image, "a cache image without the exports is skipped");
}

int main(void) {
  case_ordinary_image();
  case_shared_cache_image();
  case_nonzero_slot_skips();
  case_cache_table_image();
  case_other_cache_image();
  if (failures != 0) {
    printf("%d failure(s)\n", failures);
    return 1;
  }
  printf("shared_jsc: all cases pass\n");
  return 0;
}
