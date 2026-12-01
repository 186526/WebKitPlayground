#ifndef IDEVICE_WEBKIT_SHARED_JSC_H
#define IDEVICE_WEBKIT_SHARED_JSC_H

#include "types.h"

/* Initializes the shared-cache JavaScriptCore's main thread in a host that
   links system WebKit at load time.

   THE FAILURE THIS ADDRESSES

   The device reading that decides this module is in build-state.md 七·九. In
   the 18.3 mode of a hard-linked host — MobileSafari is the measured one —
   the process holds two JavaScriptCores: the 16.1 one from the dyld shared
   cache that the host bound at launch, and the 18.3 one this tweak put in the
   process from /var/jb. The 18.3 copy is loaded with RTLD_NOW|RTLD_GLOBAL
   (claim_images.c, and load_chain.c for the hosts whose claim is skipped), so
   the global symbol lookup answers `WTF::initializeMainThread` with the 18.3
   copy. The host's own `WebKit2Initialize` then calls it, and only the 18.3
   copy's `WTF::RunLoop::s_mainRunLoop` is written.

   The 16.1 `SafariCore` code in the same process still calls the 16.1
   `WTF::RunLoop::dispatch` from the shared cache, and that function reads the
   16.1 `s_mainRunLoop`, which is still 0. It loads `this` from that slot and
   performs its first operation at `this+0x30`, so the read faults with
   KERN_INVALID_ADDRESS at 0x30. The device measured the two slots at the same
   global address 0x1f9964020, 0x000000010d004180 in 16.1 mode and 0 in 18.3
   mode; that address is the shared-cache `s_mainRunLoop`, and it is what this
   module writes.

   WHY IT IS A CALL INTO THE SHARED CACHE AND NOT A GLOBAL LOOKUP

   `dlsym(RTLD_DEFAULT, "_ZN3WTF20initializeMainThreadEv")` answers the 18.3
   copy, which is already initialized: calling it again would re-enter a
   `std::call_once` whose body asserts `!s_mainRunLoop` and would abort. So the
   export is resolved out of the 16.1 image's own LC_DYLD_EXPORTS_TRIE and
   called through that address, which reaches the 16.1 function and its own
   `initializeMainThreadPlatform`, and writes the 16.1 slot.

   WHY THE IMAGE IS FOUND BY ADDRESS RANGE

   The shared-cache image has no path of its own in the dyld image table: it is
   mapped inside the dyld shared cache and the address it reports is the
   cache's. So the image is found by comparing each image's mach_header against
   the shared cache's address range, which `_dyld_get_shared_cache_range`
   answers. The range is read from the cache itself rather than written as a
   constant; the 0x19C000000 start recorded in build-state.md is what this
   device's cache reported at the time of that measurement, and the function is
   asked afresh on every host so a different boot slide cannot make the two
   disagree.

   WHEN IT RUNS

   Only in the host shape the failure was measured in, which is decided by one
   question asked before the claim: `claim_system_webkit_present`. A non-NULL
   answer means the host links system WebKit and the image was mapped before
   this constructor ran. That is the MobileSafari shape and the shape this
   module serves. The other shape — a host that lazily loads WebKit, measured
   as Chrome and WeChat — has one JavaScriptCore in the process and the claim
   wins the dedupe, so there is no second slot to write and nothing to do.

   Only when the slot reads zero. `initializeMainThread` is guarded by
   `std::call_once`, whose body asserts `!s_mainRunLoop` and aborts when the
   assertion fails, so calling a second time is not a no-op. The slot is read
   through the 16.1 image itself: its `WTF::RunLoop::main` is resolved from the
   same export trie and its first two instructions decoded — `adrp x8, page;
   ldr x0, [x8, #offset]` — which yields the address of `s_mainRunLoop` without
   calling anything. A non-zero slot is recorded as skipped. */

/* What one attempt did, field by field, so the report says which branch ran
   without a debugger.

   A state rather than an errno or a pointer, because the interesting outcomes
   are not numbers and a negative or a NULL would render as one value that reads
   as success. */

#define shared_jsc_performed 1
#define shared_jsc_skipped_nonzero 2
#define shared_jsc_skipped_no_cache 3
#define shared_jsc_skipped_no_image 4
#define shared_jsc_missing_export 5
#define shared_jsc_missing_slot 6

typedef struct shared_jsc_result {
  i32 status;                /* one of the shared_jsc_* values above */
  u32 image_index;           /* the image table index the shared-cache JSC sits at */
  void *initialize_main_thread; /* the resolved 16.1 export, NULL when unresolved */
  void *main_run_loop_slot;  /* the address of s_mainRunLoop, NULL when undecoded */
  u64 slot_before;           /* what the slot held before the call, when read */
} shared_jsc_result;

/* Finds the shared-cache JavaScriptCore, resolves its `initializeMainThread`,
   reads its `s_mainRunLoop`, and calls the export when that slot is zero.
   `system_webkit_present` is the answer the caller got from
   claim_system_webkit_present before the claim: false returns immediately with
   shared_jsc_skipped_no_image, because the host has one JavaScriptCore and the
   claim initialized it. The function never calls a symbol a second time: a
   non-zero slot is shared_jsc_skipped_nonzero. */

void shared_jsc_initialize(shared_jsc_result *result, bool system_webkit_present);

/* The export-trie resolver, exposed for the fixture test. `image_header` is a
   mapped Mach-O header, `shared_cache_base` and `shared_cache_size` the range
   `_dyld_get_shared_cache_range` answered; the shared-cache case and the
   ordinary case are both handled, because the two differ only in where the
   trie lives. Returns the export's runtime address, or NULL when the trie does
   not name it or the export is a reexport or stub that carries no address of
   its own. */

void *shared_jsc_export(const void *image_header, u64 shared_cache_base,
                        u64 shared_cache_size, const char *name, u64 *value_offset);

#endif
