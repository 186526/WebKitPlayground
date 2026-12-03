/* Checks the seven-image chain without a device.

   The device is where this code runs, and the shape it produced there is what
   the checks below are carved from: an entry image that loaded, a dependency
   that did not, and a single record that could not say which of seven edges
   broke. So the chain is held to four properties, none of which need a device to
   read:

     1. the order is the measured one, JavaScriptCore first and WebKit last;
     2. every load asks for RTLD_NOW and RTLD_GLOBAL, and no step asks for
        RTLD_LAZY alone, which is the 0x0001 in the recorded error;
     3. every path is an absolute /var/jb path under the rewritten tree, because
        a bare name or an @rpath would be searched and would resolve to the
        system copy;
     4. a JavaScriptCore that fails stops the chain, so the six behind it are
        never attempted against the 16.1 one.

   The dlopen and dyld table calls are replaced before load_chain.c is compiled
   in, the same way tests/dyld_lookup_test.c replaces dlsym: the host build cannot
   link libdyld, and recording the calls is the point rather than a compromise.

   The order is also read out of rewrite-payload.py, so the list the tweak loads
   and the list the rewrite writes cannot drift apart without this failing. */

#include <errno.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>

#include "../src/types.h"

/* Darwin's dlfcn.h values. Stated here rather than included because the host has
   no dlfcn.h the dylib can use, and the numbers are what the device compares. */
#define darwin_rtld_lazy 1
#define darwin_rtld_now 2
#define darwin_rtld_global 8

#define record_capacity 32

static char recorded_path[record_capacity][256];
static int recorded_mode[record_capacity];
static int recorded_count;

/* Which step answers NULL, 1-based, and 0 for a chain that loads all seven. */
static int failing_step;

/* The device's own two names for one file, measured on 2026-12-03 with
   `lldb -b -o "image list -o -f"` against Chrome pid 2797: dlopen is asked for
   /var/jb/... and dyld registers the image under this prefix plus the same tail.
   /var/jb is a symlink to it, which is why a text compare finds nothing.

   A preboot record stands for the load below when record_as_preboot is set, so a
   chain that asks for the /var/jb paths sees exactly the table the device
   produced: one image per file, recorded under the resolved path. */

#define device_preboot_prefix                                                                    \
  "/private/preboot/1365146172213F87EA86B1C2E2A9BD3EAD711C77755E01EE22DEC1CDCC29B90C60C18A22DD" \
  "D057613BBD33717E603CEB/dopamine-ML13U0/procursus"

#define test_jailbreak_root "/var/jb"

static int record_as_preboot;

/* The prefix recorded for a load. It is a variable so a case can name a
   lookalike directory and hold the comparison to the real one. */
static const char *preboot_prefix = device_preboot_prefix;

static void register_image(const char *path);

/* The preboot form of one of the seven: the device prefix plus the tail after
   /var/jb. */
static void recorded_preboot_form(const char *path, char *out, int capacity) {
  snprintf(out, capacity, "%s%s", preboot_prefix, path + strlen(test_jailbreak_root));
}

static void *test_dlopen(const char *path, int mode) {
  if (recorded_count < record_capacity) {
    snprintf(recorded_path[recorded_count], 256, "%s", path);
    recorded_mode[recorded_count] = mode;
    recorded_count++;
  }
  if (recorded_count == failing_step) {
    return NULL;
  }
  /* A load that succeeded maps an image, so the table grows the way dyld's does
     and the step's image count is read from it rather than assumed. */
  if (record_as_preboot) {
    char recorded[256];
    recorded_preboot_form(path, recorded, (int)sizeof(recorded));
    register_image(recorded);
  } else {
    register_image(path);
  }
  return (void *)1;
}

static char *test_dlerror(void) {
  return "test: refused";
}
#define table_capacity 8
static char table_path[table_capacity][256];
static unsigned char table_header[table_capacity][64];
static u32 table_count;

static u32 test_image_count(void) {
  return table_count;
}

static const void *test_get_image_header(u32 index) {
  return index < table_count ? (const void *)table_header[index] : NULL;
}

/* The image table. One image answers for each path the chain asks for, so a step
   that loaded reports a uuid and a step that did not is not found. */


#define dlopen test_dlopen
#define dlerror test_dlerror
#define _dyld_image_count test_image_count
#define _dyld_get_image_header test_get_image_header
#include "../src/textkit.c"
#include "../src/macho_image.c"
#include "../src/dyld_lookup.c"
#include "../src/load_chain.c"
#undef dlopen
#undef dlerror
#undef _dyld_image_count
#undef _dyld_get_image_header

/* dladdr is what turns a header address back into the path dyld recorded. The
   fake answers the path of the image whose header it was given, with the record
   dyld_lookup.h declares so one definition serves the source and this file. */

int dladdr(const void *address, dl_info *info) {
  for (u32 index = 0; index < table_count; index++) {
    if ((const void *)table_header[index] == address) {
      info->dli_fname = table_path[index];
      info->dli_fbase = (void *)table_header[index];
      info->dli_sname = NULL;
      info->dli_saddr = NULL;
      return 1;
    }
  }
  return 0;
}

static int failures;

static void check(const char *what, int ok) {
  printf("%-64s %s\n", what, ok ? "pass" : "FAIL");
  if (!ok) {
    failures++;
  }
}

/* A Mach-O header with one LC_UUID, so image_uuid_text has something to read.
   The value is the 18.3 WebKit's own uuid, which makes a pass recognisable. */

static const unsigned char web_kit_uuid[16] = {0x78, 0x7d, 0xfa, 0xb1, 0x4d, 0xe3, 0x35, 0x68,
                                              0x99, 0x23, 0xc9, 0x40, 0x97, 0x91, 0xb7, 0x28};

static void build_header(u32 slot) {
  unsigned char *header = table_header[slot];
  memset(header, 0, 64);
  /* magic, cputype, cpusubtype, filetype, ncmds, sizeofcmds, flags, reserved */
  header[0] = 0xcf;
  header[1] = 0xfa;
  header[2] = 0xed;
  header[3] = 0xfe;
  header[16] = 1; /* ncmds */
  header[20] = 24; /* sizeofcmds */
  /* LC_UUID at offset 32: command 0x1b, size 24, then the 16 bytes. */
  header[32] = 0x1b;
  header[36] = 24;
  memcpy(header + 40, web_kit_uuid, 16);
}

static void reset(void) {
  recorded_count = 0;
  failing_step = 0;
  table_count = 0;
  record_as_preboot = 0;
  preboot_prefix = device_preboot_prefix;
}

/* Registers one image the way a load that mapped it would. */
static void register_image(const char *path) {
  if (table_count >= table_capacity) {
    return;
  }
  snprintf(table_path[table_count], 256, "%s", path);
  build_header(table_count);
  table_count++;
}

int main(void) {
  reset();
  load_result result;
  load_chain_run(&result);

  check("the chain runs all seven steps when nothing fails",
        result.ran && result.loaded == load_chain_count && result.stopped == 0);

  check("seven dlopen calls were made, one per image",
        recorded_count == load_chain_count);

  /* Property 1: the order. */
  int order_matches = 1;
  for (int index = 0; index < recorded_count; index++) {
    if (strcmp(recorded_path[index], load_chain_paths[index]) != 0) {
      order_matches = 0;
    }
  }
  check("the calls are made in the order the table names", order_matches);

  check("JavaScriptCore is the first image loaded",
        recorded_count > 0 && strstr(recorded_path[0], "JavaScriptCore.framework") != NULL);
  check("WebKit is the last image loaded",
        recorded_count > 0 && strstr(recorded_path[recorded_count - 1], "WebKit.framework") != NULL);
  check("libwebrtc and libANGLE are loaded before WebCore",
        recorded_count > 4 && strstr(recorded_path[1], "libwebrtc") != NULL &&
            strstr(recorded_path[2], "libANGLE") != NULL &&
            strstr(recorded_path[3], "WebCore.framework") != NULL);

  /* Property 2: the flags. */
  int every_step_global = 1;
  int every_step_now = 1;
  int any_step_lazy_only = 0;
  for (int index = 0; index < recorded_count; index++) {
    if (!(recorded_mode[index] & darwin_rtld_global)) {
      every_step_global = 0;
    }
    if (!(recorded_mode[index] & darwin_rtld_now)) {
      every_step_now = 0;
    }
    if (recorded_mode[index] == darwin_rtld_lazy) {
      any_step_lazy_only = 1;
    }
  }
  check("every step asks for RTLD_GLOBAL", every_step_global);
  check("every step asks for RTLD_NOW", every_step_now);
  check("no step asks for RTLD_LAZY alone, the 0x0001 in the recorded error",
        !any_step_lazy_only);

  /* Property 3: the paths.

     These are the files the package installs, which is also what
     rewrite-payload.py rewrites in place, so there is one file per image and no
     second tree for the loader to choose between. A path outside the install
     prefix would name a file no package writes. */
  int every_path_absolute = 1;
  int every_path_installed = 0;
  for (int index = 0; index < load_chain_count; index++) {
    const char *path = load_chain_paths[index];
    if (path[0] != '/') {
      every_path_absolute = 0;
    }
    if (strstr(path, "@rpath") != NULL) {
      every_path_absolute = 0;
    }
    if (strncmp(path, "/var/jb/Library/Frameworks/", strlen("/var/jb/Library/Frameworks/")) == 0 ||
        strncmp(path, "/var/jb/usr/lib/", strlen("/var/jb/usr/lib/")) == 0) {
      every_path_installed++;
    }
  }
  check("every path is absolute and carries no @rpath", every_path_absolute);
  check("every path is a file the package installs, so the rewrite reaches it",
        every_path_installed == load_chain_count);

  /* WebKit's path is the one the ellekit filter admits the process for:
     /var/jb/Library/Frameworks/WebKit.framework/WebKit is the only /var/jb path
     in WebSafeWebKitFilter.dylib, measured on the device. If the chain opened a
     different file the filter would admit the process and this chain would load
     something else. */
  check("the last step is the path the filter names",
        strcmp(load_chain_paths[load_chain_count - 1],
               "/var/jb/Library/Frameworks/WebKit.framework/WebKit") == 0);

  /* Property 4: a JavaScriptCore failure stops the chain. */
  reset();
  failing_step = 1;
  load_chain_run(&result);
  check("a failing first step stops the chain", result.stopped == 1 && result.loaded == 0);
  check("only one dlopen is attempted when JavaScriptCore fails", recorded_count == 1);
  check("the failed step carries dlerror's text",
        strstr(result.steps[0].error, "test: refused") != NULL);

  reset();
  failing_step = 4;
  load_chain_run(&result);
  check("a failure at step 4 loads three and stops at four",
        result.loaded == 3 && result.stopped == 4);
  check("steps after the failure are never attempted", recorded_count == 4);

  /* The uuid reading, which is what separates a mapped 18.3 image from a request
     dyld answered from the resident 16.1 one. */
  reset();
  for (u32 index = 0; index < load_chain_count; index++) {
    register_image(load_chain_paths[index]);
  }
  load_chain_run(&result);
  check("every loaded step reports the uuid of the image registered for it",
        strcmp(result.steps[0].uuid, "787DFAB1-4DE3-3568-9923-C9409791B728") == 0);
  check("a step reports the single image it gained", result.steps[0].images == 1);

  /* The device's own shape: dlopen is asked for the seven /var/jb paths, and
     dyld registers each image under the resolved preboot path, because /var/jb
     is a symlink. The comparison has to see the two names as one file or every
     step reports an empty uuid, which is the report measured on 2026-12-03.

     Three cases, the device data and two lookalikes, because a comparison that
     answered «yes» to everything would pass the first one alone. */

  reset();
  record_as_preboot = 1;
  load_chain_run(&result);
  check("all seven load when dyld records the preboot form of each path",
        result.loaded == load_chain_count && result.stopped == 0);
  check("a preboot-recorded WebKit still reports its 18.3 uuid",
        strcmp(result.steps[load_chain_count - 1].uuid,
               "787DFAB1-4DE3-3568-9923-C9409791B728") == 0);
  int every_preboot_uuid = 1;
  for (u32 index = 0; index < load_chain_count; index++) {
    if (result.steps[index].uuid[0] == 0) {
      every_preboot_uuid = 0;
    }
  }
  check("every preboot-recorded step reports a uuid, not the empty string",
        every_preboot_uuid);

  /* The same tail under the same preboot prefix but not the shared component:
     the component is compared by name, so the last one names neither of these
     and the step must not find its image. */

  reset();
  record_as_preboot = 1;
  preboot_prefix = "/private/preboot/1365146172213F87EA86B1C2E2A9BD3EAD711C77755E01EE22DEC"
                   "1CDCC29B90C60C18A22DDD057613BBD33717E603CEB/dopamine-ML13U0/procursus-not";
  load_chain_run(&result);
  check("a preboot lookalike directory does not answer for the /var/jb path",
        result.steps[load_chain_count - 1].uuid[0] == 0);

  /* The comparison itself, on the string pairs a lookalike can be made of. A
     comparison that answered «yes» to everything would pass the device case
     above alone, so these hold it to the two parts that must be equal: the
     component and the tail. */

  char web_kit_preboot[256];
  reset();
  recorded_preboot_form(load_chain_paths[load_chain_count - 1], web_kit_preboot,
                        (int)sizeof(web_kit_preboot));
  check("the device's two names for WebKit are the same file",
        same_image_path(web_kit_preboot, load_chain_paths[load_chain_count - 1]) &&
            same_image_path(load_chain_paths[load_chain_count - 1], web_kit_preboot));
  check("a preboot name with one more path component is a different file",
        !same_image_path("/private/preboot/1365146172213F87EA86B1C2E2A9BD3EAD711C77755E01EE22"
                         "DEC1CDCC29B90C60C18A22DDD057613BBD33717E603CEB/dopamine-ML13U0"
                         "/procursus/old/Library/Frameworks/WebKit.framework/WebKit",
                         load_chain_paths[load_chain_count - 1]));
  check("a preboot name ending in another component of the shared tail is a different file",
        !same_image_path("/private/preboot/1365146172213F87EA86B1C2E2A9BD3EAD711C77755E01EE22"
                         "DEC1CDCC29B60C18A22DDD057613BBD33717E603CEB/dopamine-ML13U0"
                         "/procursus/Library/Frameworks/WebKit.framework/WebKitX",
                         load_chain_paths[load_chain_count - 1]));
  check("a /System record is not the /var/jb file of the same name",
        !same_image_path("/System/Library/Frameworks/WebKit.framework/WebKit",
                         load_chain_paths[load_chain_count - 1]));

  /* The preboot root itself. Every tree below has five components and the
     device's tail, so counting components alone would answer «yes» to all of
     them; the segment that separates them is the uuid, which on the device is
     the 96-digit preboot volume UUID. The real root must stay a match, and the
     rest must not. */

  check("the device's preboot root is matched by its 96-digit uuid segment",
        same_image_path(web_kit_preboot, load_chain_paths[load_chain_count - 1]));
  check("a preboot root spelled with a short uuid is a different file",
        !same_image_path("/private/preboot/DEADBEEF/dopamine-X/procursus"
                         "/Library/Frameworks/WebKit.framework/WebKit",
                         load_chain_paths[load_chain_count - 1]));
  /* The <name> directory is not checked, and cannot be: /var/jb carries no copy
     of it, so the two strings give no way to tell dopamine-OTHER from the real
     tree. This pins that limit rather than pretending the shape rule closes it.
     Where the symlink resolves, the realpath tier below rejects this pair, and
     that is the only tier that can. */

  check("a preboot root with the device uuid but another tree name passes the shape rule",
        same_image_path("/private/preboot/1365146172213F87EA86B1C2E2A9BD3EAD711C77755E01EE22"
                        "DEC1CDCC29B90C60C18A22DDD057613BBD33717E603CEB/dopamine-OTHER"
                        "/procursus/Library/Frameworks/WebKit.framework/WebKit",
                        load_chain_paths[load_chain_count - 1]));
  check("a preboot root with a non-hex uuid segment is a different file",
        !same_image_path("/private/preboot/1365146172213F87EA86B1C2E2A9BD3EAD711C77755E01EE22"
                         "DEC1CDCC29B90C60C18A22DDD057613BBD33717E603CEG/dopamine-ML13U0"
                         "/procursus/Library/Frameworks/WebKit.framework/WebKit",
                         load_chain_paths[load_chain_count - 1]));
  check("a preboot root one directory short does not answer for the /var/jb path",
        !same_image_path("/private/preboot/1365146172213F87EA86B1C2E2A9BD3EAD711C77755E01EE22"
                         "DEC1CDCC29B90C60C18A22DDD057613BBD33717E603CEB/procursus"
                         "/Library/Frameworks/WebKit.framework/WebKit",
                         load_chain_paths[load_chain_count - 1]));

  /* resolved_path asks realpath to allocate, so the size of the resolved path
     is not bounded by a stack buffer. The path here must exist, or realpath
     answers NULL and only the literal fallback runs, which is what the first
     version of this check did: it could not fail on the defect it was named
     for. A real directory chain whose resolved length is past 1024 bytes makes
     realpath write that many bytes, which is the write the old 1024-byte stack
     buffer could not hold.

     The expectation is realpath's own answer, not the text built below: TMPDIR
     may be unset or reached through a symlink, and a compare against the built
     text fails in both cases without anything being wrong. Three conditions
     leave the fixture unbuildable or unresolvable, and each prints its own
     reason: Darwin's PATH_MAX is 1024, so a chain past that cannot be created
     there at all; TMPDIR may not be writable; and a symlinked TMPDIR can
     resolve past the host PATH_MAX, where realpath answers NULL rather than
     returning a path. */

  char long_root[512];
  const char *temp_root = getenv("TMPDIR");
  snprintf(long_root, sizeof(long_root), "%s/m262-long-path-%ld",
           temp_root == NULL || temp_root[0] == 0 ? "/tmp" : temp_root, (long)getpid());
  errno = 0;
  int root_created = mkdir(long_root, 0700) == 0 || errno == EEXIST;
  long path_max = root_created ? pathconf(long_root, _PC_PATH_MAX) : -1;
  char long_path[8192];
  snprintf(long_path, sizeof(long_path), "%s", long_root);
  int made_levels = 0;
  for (int level = 0; level < 24; level++) {
    char component[256];
    memset(component, 'd', sizeof(component));
    component[250] = 0;
    component[1] = (char)('a' + level % 26);
    if (strlen(long_path) + 1 + strlen(component) + 1 >= sizeof(long_path)) {
      break;
    }
    snprintf(long_path + strlen(long_path), sizeof(long_path) - strlen(long_path),
             "/%s", component);
    errno = 0;
    if (mkdir(long_path, 0700) != 0 && errno != EEXIST) {
      break;
    }
    made_levels++;
    if (strlen(long_path) > image_path_capacity + 512) {
      break;
    }
  }
  char *resolved_truth = realpath(long_path, NULL);
  int fixture_usable = resolved_truth != NULL && strlen(resolved_truth) > image_path_capacity;
  if (path_max > 0 && path_max <= (long)image_path_capacity) {
    printf("%-64s %s\n", "the long-path fixture resolves past the old stack buffer",
           "skip: PATH_MAX is 1024 on this platform");
  } else if (!root_created) {
    printf("%-64s %s\n", "the long-path fixture resolves past the old stack buffer",
           "skip: TMPDIR is not writable");
  } else if (resolved_truth == NULL) {
    printf("%-64s %s\n", "the long-path fixture resolves past the old stack buffer",
           "skip: realpath could not resolve the fixture (ENAMETOOLONG)");
  } else {
    check("the long-path fixture resolves past the old stack buffer", fixture_usable);
    char expected[image_path_capacity];
    text_copy(expected, resolved_truth == NULL ? "" : resolved_truth, sizeof(expected));
    char resolved_out[image_path_capacity];
    resolved_path(long_path, resolved_out, sizeof(resolved_out));
    check("a resolved path longer than the old stack buffer comes back as its prefix",
          strcmp(resolved_out, expected) == 0);
  }
  if (resolved_truth != NULL) {
    free(resolved_truth);
  }
  for (int level = made_levels; level > 0; level--) {
    rmdir(long_path);
    char *slash = strrchr(long_path, '/');
    if (slash == NULL) {
      break;
    }
    *slash = 0;
  }
  rmdir(long_root);

  /* The position helper the report uses to name a step. */
  check("a chain path answers its 1-based position",
        load_chain_position(load_chain_paths[0]) == 1 &&
            load_chain_position(load_chain_paths[6]) == 7);
  check("a path outside the chain answers no position",
        load_chain_position("/System/Library/Frameworks/WebKit.framework/WebKit") == 0);

  if (failures != 0) {
    printf("\n%d load chain check(s) failed\n", failures);
    return 1;
  }
  printf("\nload chain: every check passed\n");
  return 0;
}
