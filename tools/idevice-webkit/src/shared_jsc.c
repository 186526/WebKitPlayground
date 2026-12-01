#include "shared_jsc.h"

#include "macho_image.h"
#include "textkit.h"
#include "types.h"

/* The two load commands this module reads. Their numbers are the 64-bit ones:
   every image here is a 64-bit Mach-O, and the 32-bit segment command matches
   none of them. */

#define segment_command_64 0x19u
#define exports_trie_command 0x80000033u

/* Export-trie flags. A reexport names another image's export and a stub names
   a resolver; neither carries an address this module can call, so both are
   answered as unresolved rather than called through a wrong address. */

#define export_flag_reexport 0x08u
#define export_flag_stub 0x10u

/* The two symbols, spelled the way the trie stores them: a Mach-O export name
   carries one leading underscore of its own in front of the C++ mangling, so
   `WTF::initializeMainThread()` is `__ZN3WTF20initializeMainThreadEv`. */

static const char initialize_main_thread_name[] = "__ZN3WTF20initializeMainThreadEv";
static const char run_loop_main_name[] = "__ZN3WTF7RunLoop4mainEv";

/* The image's own dyld entry points. They are declared here rather than
   included, because the dylib is built without the iOS SDK, and the test build
   replaces them. */

extern u32 _dyld_image_count(void);
extern const void *_dyld_get_image_header(u32 index);
extern void *_dyld_get_shared_cache_range(usize *size);

typedef struct segment_record {
  u32 command;
  u32 size;
  char segment_name[16];
  u64 address;
  u64 memory_size;
  u64 file_offset;
  u64 file_size;
  u32 maximum_protection;
  u32 initial_protection;
  u32 section_count;
  u32 flags;
} segment_record;

typedef struct linkedit_command {
  u32 command;
  u32 size;
  u32 data_offset;
  u32 data_size;
} linkedit_command;

typedef struct image_layout {
  u64 text_address;
  u64 linkedit_address;
  u64 linkedit_offset;
  u32 trie_offset;
  u32 trie_size;
  bool has_text;
  bool has_linkedit;
  bool has_trie;
} image_layout;

/* Reads the three load commands the resolver needs. The command count and size
   are bounds-checked against a segment scan, because a damaged header must
   answer «not found» instead of walking off the mapped image. */

static void read_layout(const void *header, image_layout *layout) {
  text_set(layout, 0, sizeof(*layout));
  const macho_header *mach = (const macho_header *)header;
  const u8 *cursor = (const u8 *)header + sizeof(macho_header);
  for (u32 index = 0; index < mach->command_count; index++) {
    const u32 *command = (const u32 *)cursor;
    u32 size = command[1];
    if (size < 8) {
      return;
    }
    if (command[0] == segment_command_64) {
      const segment_record *segment = (const segment_record *)cursor;
      if (text_equal(segment->segment_name, "__TEXT")) {
        layout->text_address = segment->address;
        layout->has_text = true;
      } else if (text_equal(segment->segment_name, "__LINKEDIT")) {
        layout->linkedit_address = segment->address;
        layout->linkedit_offset = segment->file_offset;
        layout->has_linkedit = true;
      }
    } else if (command[0] == exports_trie_command) {
      const linkedit_command *record = (const linkedit_command *)cursor;
      layout->trie_offset = record->data_offset;
      layout->trie_size = record->data_size;
      layout->has_trie = true;
    }
    cursor += size;
  }
}

/* The address the trie starts at. The two image kinds differ in what
   LC_DYLD_EXPORTS_TRIE's data offset is measured from, and the device reading
   that settled it is in the header: a shared-cache image's offset counts from
   the cache file, not from the image, so it is rebased through __LINKEDIT,
   whose own file offset and address name the same point of the cache. An
   ordinary image's offset counts from the image header. The two branches are
   told apart by where the header itself sits, which is the same question that
   finds the image in the first place. */

static const u8 *trie_start(const void *header, const image_layout *layout, u64 cache_base,
                            u64 cache_size) {
  u64 address = (u64)(usize)header;
  bool in_cache = cache_size != 0 && address >= cache_base && address < cache_base + cache_size;
  if (in_cache) {
    if (!layout->has_linkedit || !layout->has_text ||
        layout->linkedit_offset > layout->trie_offset) {
      return NULL;
    }
    u64 offset = address + (layout->linkedit_address - layout->text_address) +
                 (u64)(layout->trie_offset - layout->linkedit_offset);
    return (const u8 *)(usize)offset;
  }
  return (const u8 *)header + layout->trie_offset;
}

/* A ULEB128 from the trie, bounded by the trie's own end. An unterminated
   value answers `ok` false rather than reading on. */

static u64 read_uleb(const u8 **cursor, const u8 *end, bool *ok) {
  u64 value = 0;
  u32 shift = 0;
  while (*cursor < end) {
    u8 byte = *(*cursor)++;
    value |= (u64)(byte & 0x7fu) << shift;
    if ((byte & 0x80u) == 0) {
      *ok = true;
      return value;
    }
    shift += 7;
    if (shift > 63) {
      break;
    }
  }
  *ok = false;
  return 0;
}

/* Walks the trie one node at a time, following the child whose edge is the
   next run of the wanted name. An edge is a NUL-terminated string and the
   children of a node start after that node's terminal block, which is
   `<uleb terminal size>` followed by `terminal size` bytes: both were wrong in
   the first version and each made every lookup miss. The walk is iterative and
   bounded so a damaged trie cannot loop or recurse without end. */

/* Whether a trie edge, which is a byte run rather than a C string, is the run
   the wanted name continues with. */

static bool edge_matches(const u8 *edge, usize edgeLength, const u8 *wanted) {
  for (usize index = 0; index < edgeLength; index++) {
    if (edge[index] != wanted[index]) {
      return false;
    }
  }
  return true;
}

static bool trie_lookup(const u8 *start, u32 size, const char *name, u64 *value) {
  const u8 *end = start + size;
  const u8 *wanted = (const u8 *)name;
  usize wantedLength = text_length(name);
  usize matched = 0;
  u64 nodeOffset = 0;
  for (u32 step = 0; step < 4096; step++) {
    const u8 *node = start + nodeOffset;
    if (node >= end) {
      return false;
    }
    const u8 *cursor = node;
    bool ok = false;
    u64 terminalSize = read_uleb(&cursor, end, &ok);
    if (!ok || terminalSize > (u64)(end - cursor)) {
      return false;
    }
    const u8 *terminal = cursor;
    /* The name ends at this node, so its terminal block, if any, carries the
       export record. This is tested before the children are read: the record
       belongs to the node reached by the last edge, which is this one. */
    if (matched == wantedLength) {
      if (terminalSize == 0) {
        return false;
      }
      const u8 *record = terminal;
      bool resolved = false;
      u64 flags = read_uleb(&record, terminal + terminalSize, &resolved);
      if (!resolved) {
        return false;
      }
      if ((flags & (export_flag_reexport | export_flag_stub)) != 0) {
        return false;
      }
      u64 address = read_uleb(&record, terminal + terminalSize, &resolved);
      if (!resolved) {
        return false;
      }
      *value = address;
      return true;
    }
    cursor += terminalSize;
    if (cursor >= end) {
      return false;
    }
    u8 childCount = *cursor++;
    if (childCount > 120) {
      return false;
    }
    bool advanced = false;
    for (u8 child = 0; child < childCount && !advanced; child++) {
      const u8 *edgeStart = cursor;
      while (cursor < end && *cursor != 0) {
        cursor++;
      }
      if (cursor >= end) {
        return false;
      }
      usize edgeLength = (usize)(cursor - edgeStart);
      cursor++;
      u64 childOffset = read_uleb(&cursor, end, &ok);
      if (!ok) {
        return false;
      }
      if (matched + edgeLength <= wantedLength &&
          edge_matches(edgeStart, edgeLength, wanted + matched)) {
        nodeOffset = childOffset;
        matched += edgeLength;
        advanced = true;
      }
    }
    if (!advanced) {
      return false;
    }
  }
  return false;
}

void *shared_jsc_export(const void *image_header, u64 cache_base, u64 cache_size, const char *name,
                        u64 *value_offset) {
  if (!image_is_mach_header(image_header)) {
    return NULL;
  }
  image_layout layout;
  read_layout(image_header, &layout);
  if (!layout.has_trie || layout.trie_size == 0) {
    return NULL;
  }
  const u8 *trie = trie_start(image_header, &layout, cache_base, cache_size);
  if (trie == NULL) {
    return NULL;
  }
  u64 value = 0;
  if (!trie_lookup(trie, layout.trie_size, name, &value)) {
    return NULL;
  }
  if (value_offset != NULL) {
    *value_offset = value;
  }
  /* An export's value is its offset from the image header, for a shared-cache
     image and an ordinary one alike: the device reading is `_malloc` resolving
     to 0x1e54 for an image whose header dyld reports at 0x1b15e7000, and
     dlsym answering 0x1b15e8e54. */
  return (void *)((const u8 *)image_header + value);
}

/* `WTF::RunLoop::main()` is two instructions on this device —
   `adrp x8, page; ldr x0, [x8, #offset]` — which is what makes the guard
   readable without calling it. From the run-time address of the export and the
   image's __TEXT address, the two are decoded to the address of
   `s_mainRunLoop`, the global the 16.1 `WTF::RunLoop::dispatch` loads `this`
   from. A body that does not begin that way answers 0, and the caller records
   a missing slot instead of calling blind. */

static u64 main_run_loop_slot(const void *image_header, const image_layout *layout, u64 main_offset) {
  if (!layout->has_text) {
    return 0;
  }
  const u32 *code = (const u32 *)((const u8 *)image_header + main_offset);
  u32 adrp = code[0];
  u32 load = code[1];
  /* ADRP: op with bit 31 and bit 24..28 set; the destination is bits 0..4. */
  if ((adrp & 0x9f000000u) != 0x90000000u) {
    return 0;
  }
  i64 immediateLo = (adrp >> 29) & 3u;
  i64 immediateHi = (adrp >> 5) & 0x7ffffu;
  i64 immediate = (immediateHi << 2) | immediateLo;
  if (immediate & (1 << 20)) {
    immediate -= 1 << 21;
  }
  u32 destination = adrp & 0x1fu;
  u64 instructionAddress = layout->text_address + main_offset;
  u64 page = (instructionAddress & ~(u64)0xfff) + (u64)(immediate << 12);
  /* LDR (immediate, unsigned offset, 64-bit): bits 31..22 fixed, the base in
     bits 5..9, the destination in bits 0..4, the offset in bits 10..21 scaled
     by eight. */
  if ((load & 0xffc00000u) != 0xf9400000u) {
    return 0;
  }
  if (((load >> 5) & 0x1fu) != destination) {
    return 0;
  }
  u64 offset = (u64)((load >> 10) & 0xfffu) * 8u;
  u64 slotAddress = page + offset;
  if (slotAddress < layout->text_address) {
    return 0;
  }
  return (u64)(usize)image_header + (slotAddress - layout->text_address);
}

void shared_jsc_initialize(shared_jsc_result *result, bool system_webkit_present) {
  text_set(result, 0, sizeof(*result));
  /* One JavaScriptCore in the process: the host did not link system WebKit, so
     whatever it holds is the copy the claim or the chain loaded, and the
     ordinary `WebKit2Initialize` initializes that one. */
  if (!system_webkit_present) {
    result->status = shared_jsc_skipped_no_image;
    return;
  }
  usize cacheSize = 0;
  u64 cacheBase = (u64)(usize)_dyld_get_shared_cache_range(&cacheSize);
  if (cacheBase == 0 || cacheSize == 0) {
    result->status = shared_jsc_skipped_no_cache;
    return;
  }
  u32 count = _dyld_image_count();
  for (u32 index = 0; index < count; index++) {
    const void *header = _dyld_get_image_header(index);
    u64 address = (u64)(usize)header;
    if (header == NULL || address < cacheBase || address >= cacheBase + cacheSize) {
      continue;
    }
    /* The image is the shared cache's JavaScriptCore when its own export trie
       names both WTF exports. Paths are not used for this: the shared-cache
       image is not a file of its own, and the question the trie answers is
       stronger than a name — the image really defines the function. */
    image_layout layout;
    read_layout(header, &layout);
    if (!layout.has_trie) {
      continue;
    }
    const u8 *trie = trie_start(header, &layout, cacheBase, cacheSize);
    u64 initializeValue = 0;
    u64 mainValue = 0;
    if (trie == NULL || !trie_lookup(trie, layout.trie_size, initialize_main_thread_name,
                                     &initializeValue) ||
        !trie_lookup(trie, layout.trie_size, run_loop_main_name, &mainValue)) {
      continue;
    }
    result->image_index = index;
    result->initialize_main_thread = (void *)((const u8 *)header + initializeValue);
    u64 slot = main_run_loop_slot(header, &layout, mainValue);
    if (slot == 0) {
      result->status = shared_jsc_missing_slot;
      return;
    }
    result->main_run_loop_slot = (void *)(usize)slot;
    volatile u64 *slotPointer = (volatile u64 *)(usize)slot;
    u64 before = *slotPointer;
    result->slot_before = before;
    /* `initializeMainThread` is guarded by `std::call_once` whose body asserts
       `!s_mainRunLoop`, so a second call aborts rather than doing nothing.
       The slot is therefore read first, through the image's own `RunLoop::main`,
       and a non-zero value is left alone. */
    if (before != 0) {
      result->status = shared_jsc_skipped_nonzero;
      return;
    }
    void (*initialize)(void) = (void (*)(void))result->initialize_main_thread;
    initialize();
    result->status = shared_jsc_performed;
    return;
  }
  result->status = shared_jsc_skipped_no_image;
}
