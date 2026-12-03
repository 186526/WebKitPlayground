#include "load_chain.h"

#include "dyld_lookup.h"
#include "macho_image.h"
#include "textkit.h"
#include "types.h"

/* The seven, in the order build-state.md 第八轮 measured. The three facts that
   fix a position are in load_chain.h; this file is the run of them.

   The paths are where the package installs the seven and where the filter loads
   WebKit, so the rewritten images and the loaded files are the same files.
   rewrite-payload.py rewrites them in place, and tests/load_chain_test.c asserts
   this list against that script's IMAGES so the two cannot drift. */

const char *const load_chain_paths[load_chain_count] = {
    "/var/jb/Library/Frameworks/JavaScriptCore.framework/JavaScriptCore",
    "/var/jb/usr/lib/libwebrtc.dylib",
    "/var/jb/usr/lib/libANGLE-shared.dylib",
    "/var/jb/Library/Frameworks/WebCore.framework/WebCore",
    "/var/jb/Library/Frameworks/WebKitLegacy.framework/WebKitLegacy",
    "/var/jb/Library/Frameworks/WebGPU.framework/WebGPU",
    "/var/jb/Library/Frameworks/WebKit.framework/WebKit",
};

/* The image table is how the run counts what it gained. dyld exports these with
   two leading underscores in the symbol table, which is what a C declaration of
   `_dyld_image_count` produces; check-slice.py refuses a slice referring to any
   other spelling, and a device probe settled which spelling binds by reading a
   count of 97 from a dylib that called the two-underscore form. */

extern u32 _dyld_image_count(void);
extern const void *_dyld_get_image_header(u32 index);

/* How many images the process holds. Counted around each load rather than
   inferred from the handle, because the handle answers only whether dyld
   accepted the request, not whether it mapped anything new: a request answered
   from an image already in the process returns a handle and adds no image, and
   that difference is the whole question of whether the 18.3 copy is resident. */

static u32 image_count(void) {
  return _dyld_image_count();
}

/* dyld's own name for an image, which is the path it resolved rather than the
   one a caller asked for. dladdr takes any address inside an image and answers
   the path of that image, so the header is enough. The record and the function
   are declared once in dyld_lookup.h, which this file includes. */

static const char *image_path(u32 index) {
  const void *header = _dyld_get_image_header(index);
  dl_info info;
  if (header == NULL || dladdr(header, &info) == 0 || info.dli_fname == NULL) {
    return NULL;
  }
  return info.dli_fname;
}

/* Two names for one file.

   load_chain_paths names the seven below /var/jb, because that is the tree the
   package installs and the text dlopen is asked for. dyld does not record that
   text. On the device /var/jb is a symlink:

     /var/jb -> /private/preboot/<uuid>/dopamine-ML13U0/procursus/

   so dladdr answers the path dyld resolved, and every one of the seven comes
   back as /private/preboot/<uuid>/dopamine-ML13U0/procursus/Library/Frameworks/
   WebKit.framework/WebKit. text_equal over the two strings is false for all
   seven, which is why the report carried seven loaded steps with seven empty
   uuids: each step loaded, and none of them could name what it had loaded.

   The comparison therefore asks whether the two names reach the same file
   rather than whether they are the same bytes. Three checks, cheapest first:

     1. the same text, which is the whole answer for a /System record and for
        any host whose jailbreak root is a real directory;
     2. the same file name and the same file, which realpath answers for a path
        that exists; the literal text stands in when it does not, which is the
        case for a /System path served from the shared cache;
     3. the /private/preboot/<uuid>/<name>/procursus form of a /var/jb path, read
        from the two strings alone. This one needs no filesystem, so it holds in
        a process whose sandbox refuses to resolve the symlink, and it is the
        rule tests/load_chain_test.c can pin with the device's own two strings.

   The file name is compared before either of the last two, so a walk or a
   branch happens only for an image that could possibly be the one asked for:
   the seven all have distinct names, and a process holds one image per name. */

#define image_path_capacity 1024

/* The jailbreak root, and the directory the symlink names on the root
   filesystem. The device's /var/jb is the first and dladdr answers the second. */

#define jailbreak_root "/var/jb"
#define jailbreak_tree_prefix "/private/preboot/"
#define jailbreak_tree_component "/procursus"

extern char *realpath(const char *path, char *resolved);
extern void free(void *memory);

/* The last component of a path, which is the name a replacement could not
   change: /var/jb/Library/Frameworks/WebKit.framework/WebKit and its preboot
   form both end in WebKit. */

static const char *file_name_of(const char *path) {
  const char *name = path;
  for (const char *scan = path; *scan != 0; scan++) {
    if (*scan == '/') {
      name = scan + 1;
    }
  }
  return name;
}

static bool span_equals(const char *text, usize length, const char *literal) {
  if (text_length(literal) != length) {
    return false;
  }
  for (usize index = 0; index < length; index++) {
    if (text[index] != literal[index]) {
      return false;
    }
  }
  return true;
}

/* True when `tree` is the preboot form of `rooted`: `rooted` begins with
   /var/jb, and `tree` is /private/preboot/<uuid>/<name>/procursus followed by
   everything of `rooted` after /var/jb. This is a shape rule over the device's
   preboot layout, not an identity check: /private/preboot/DEADBEEF/dopamine-X
   and the real root both have five components, and the segment that tells them
   apart is the uuid one. It is held to the preboot volume UUID form measured on
   the device, 96 uppercase hex digits, so the short DEADBEEF stand-in and a
   missing or extra directory are refused. Two trees that both carry a 96-digit
   uuid and the same <name> are still indistinguishable here, which is why
   same_image_path runs realpath after this; that tier settles identity whenever
   the symlink resolves, and this one is what remains for a sandbox that refuses
   to resolve it. Nothing here reads the filesystem. */

#define preboot_uuid_length 96

/* True when tree[0, componentStart) is exactly five non-empty components
   ("private", "preboot", <uuid>, <name>) and the uuid one is 96 hex digits. */

static bool preboot_has_uuid_root(const char *tree, usize componentStart) {
  usize starts[5];
  usize lengths[5];
  usize found = 0;
  usize start = 0;
  bool inComponent = false;
  for (usize index = 0; index <= componentStart; index++) {
    bool separator = index == componentStart || tree[index] == '/';
    if (separator) {
      if (inComponent) {
        if (found == 5) {
          return false;
        }
        starts[found] = start;
        lengths[found] = index - start;
        found++;
        inComponent = false;
      }
    } else if (!inComponent) {
      inComponent = true;
      start = index;
    }
  }
  if (found != 4 || lengths[2] != preboot_uuid_length) {
    return false;
  }
  for (usize index = starts[2]; index < starts[2] + lengths[2]; index++) {
    char digit = tree[index];
    bool hex = (digit >= '0' && digit <= '9') || (digit >= 'A' && digit <= 'F');
    if (!hex) {
      return false;
    }
  }
  return true;
}

static bool preboot_form_of(const char *tree, const char *rooted) {
  usize rootedLength = text_length(rooted);
  usize rootLength = text_length(jailbreak_root);
  if (rootedLength <= rootLength || !text_begins_with(rooted, jailbreak_root) ||
      rooted[rootLength] != '/') {
    return false;
  }
  if (!text_begins_with(tree, jailbreak_tree_prefix)) {
    return false;
  }
  const char *tail = rooted + rootLength;
  usize tailLength = rootedLength - rootLength;
  usize treeLength = text_length(tree);
  usize componentLength = text_length(jailbreak_tree_component);
  if (treeLength <= tailLength + componentLength) {
    return false;
  }
  usize componentStart = treeLength - tailLength - componentLength;
  return preboot_has_uuid_root(tree, componentStart) &&
         span_equals(tree + componentStart, componentLength, jailbreak_tree_component) &&
         text_equal(tree + (treeLength - tailLength), tail);
}

/* The path with its symlinks resolved, or the literal text when the file is not
   there to resolve. realpath is asked to allocate: the buffer it writes into is
   PATH_MAX bytes, which is 1024 on Darwin but 4096 on glibc, so a fixed stack
   buffer sized for the device overflows in the host build. */

static void resolved_path(const char *path, char *out, usize capacity) {
  char *resolved = realpath(path, NULL);
  if (resolved != NULL) {
    text_copy(out, resolved, capacity);
    free(resolved);
    return;
  }
  text_copy(out, path, capacity);
}

static bool same_image_path(const char *recorded, const char *requested) {
  if (text_equal(recorded, requested)) {
    return true;
  }
  if (!text_equal(file_name_of(recorded), file_name_of(requested))) {
    return false;
  }
  if (preboot_form_of(recorded, requested) || preboot_form_of(requested, recorded)) {
    return true;
  }
  char left[image_path_capacity];
  char right[image_path_capacity];
  resolved_path(recorded, left, sizeof(left));
  resolved_path(requested, right, sizeof(right));
  return text_equal(left, right);
}

/* The header of the image dyld registered under a path, found by comparing the
   path dyld recorded for each image. It is the mapped header, so the uuid read
   from it names the build that is resident. A process that already held an
   image under the same path answers that one, which is what makes this an
   answer about residency rather than about the file on disk. The two names that
   reach one file are the same image, which is why the comparison is
   same_image_path rather than text_equal. */

static const void *image_header_at(const char *path) {
  u32 count = image_count();
  for (u32 index = 0; index < count; index++) {
    const char *name = image_path(index);
    if (name != NULL && same_image_path(name, path)) {
      return _dyld_get_image_header(index);
    }
  }
  return NULL;
}

u32 load_chain_position(const char *path) {
  for (u32 index = 0; index < load_chain_count; index++) {
    if (text_equal(load_chain_paths[index], path)) {
      return index + 1;
    }
  }
  return 0;
}

/* One step: load, count, and record the uuid of whatever is now resident under
   that path. The count is taken before and after because dyld may answer a load
   without mapping anything, and the two readings mean different things: a step
   that mapped an image is one byte of evidence that the 18.3 build is in the
   process, while a step that was answered from a resident image means the
   request did not replace it. */

static void run_step(u32 index, load_result *result) {
  const char *path = load_chain_paths[index];
  load_step *step = &result->steps[index];
  u32 before = image_count();
  void *handle = library_load_with_mode(path, load_chain_mode);
  u32 after = image_count();
  step->loaded = handle != NULL;
  step->images = after > before ? after - before : 0;
  if (handle == NULL) {
    const char *error = library_last_error();
    text_copy(step->error, error == NULL ? "" : error, sizeof(step->error));
    return;
  }
  const void *header = image_header_at(path);
  if (header != NULL) {
    image_uuid_text(header, step->uuid, sizeof(step->uuid));
  }
}

/* The run stops at the first failure, and the position it stopped at is the
   answer a reader needs: a chain that failed at step 1 has no 18.3
   JavaScriptCore, so the six behind it would bind against the 16.1 one and
   reproduce the recorded symbol error with a confusing step number. */

void load_chain_run(load_result *result) {
  text_set(result, 0, sizeof(*result));
  result->ran = true;
  for (u32 index = 0; index < load_chain_count; index++) {
    run_step(index, result);
    if (!result->steps[index].loaded) {
      result->stopped = index + 1;
      return;
    }
    result->loaded = index + 1;
  }
}

/* Records one resident image by path. `present` distinguishes "the process has
   this image" from "the process has an image here whose uuid could not be read";
   a reader that treated both as absent would lose the case this report exists
   for. The path is compared against what dyld recorded, so a /System request
   answered by the 18.3 copy under a dedupe would show up as the 18.3 uuid here
   rather than as absent. */

static void read_one(const char *path, resident_image *image) {
  const void *header = image_header_at(path);
  image->present = header != NULL;
  image->uuid[0] = 0;
  if (header != NULL) {
    image_uuid_text(header, image->uuid, sizeof(image->uuid));
  }
}

void load_chain_read_system(system_images *images) {
  text_set(images, 0, sizeof(*images));
  read_one(system_webkit_path, &images->web_kit);
  read_one(system_webcore_path, &images->web_core);
  read_one(system_javascriptcore_path, &images->javascript_core);
}
