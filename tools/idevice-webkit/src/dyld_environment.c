#include "dyld_environment.h"

#include "textkit.h"

/* getenv is a libSystem call the host already carries, so the dylib reaches it
   the same way dyld_lookup.c reaches dlopen: a declaration and no header,
   because the arm64 slice is compiled with -nostdinc. There is deliberately no
   setenv here: see dyld_environment.h for why this file only reads. */

extern char *getenv(const char *name);

/* The image table functions are the two-underscore spelling the device
   exports, the same pair src/load_chain.c declares. The name variant is what
   this scan needs beyond that pair: it answers dyld's own path for each image
   without a dladdr round trip on a header that may be a shared-cache image. */

extern u32 _dyld_image_count(void);
extern const char *_dyld_get_image_name(u32 index);

/* The four names in the order the payload's LC_DYLD_ENVIRONMENT entries list
   them: framework, framework, library, library. Both spellings are read because
   two readers consult different ones: WebKit's launcher checks
   DYLD_FRAMEWORK_PATH and DYLD_LIBRARY_PATH, and xpc_spawn forwards the __XPC_
   forms to the child it starts. */

static const char *const dyld_environment_names[dyld_environment_variable_count] = {
    "DYLD_FRAMEWORK_PATH", "__XPC_DYLD_FRAMEWORK_PATH",
    "DYLD_LIBRARY_PATH",   "__XPC_DYLD_LIBRARY_PATH",
};

/* The tail of the WebKit install path. A path ending in it is the framework
   image, whether dyld resolved it under /System, under /var/jb, or under a
   preboot path; the prefix is what the report's other fields are for. */

#define web_kit_install_tail "/WebKit.framework/WebKit"

static bool path_ends_with(const char *text, const char *suffix) {
  usize textLength = text_length(text);
  usize suffixLength = text_length(suffix);
  if (textLength < suffixLength) {
    return false;
  }
  return text_equal(text + textLength - suffixLength, suffix);
}

static void read_variable(char *out, const char *name) {
  const char *value = getenv(name);
  text_copy(out, value == NULL ? "" : value, dyld_environment_capacity);
}

/* The last image whose path ends in the WebKit install path is kept. The table
   is walked front to back and every match overwrites the one before it, so a
   process that holds two of them reports the one dyld listed last: that is the
   image a lookup resolves against, and it is the reading a reader needs to
   compare with the helper's own. A single match and no match are the same walk,
   which is why one rule covers both. */

static void read_loaded_web_kit(char *out, usize capacity) {
  u32 count = _dyld_image_count();
  for (u32 index = 0; index < count; index++) {
    const char *name = _dyld_get_image_name(index);
    if (name != NULL && path_ends_with(name, web_kit_install_tail)) {
      text_copy(out, name, capacity);
    }
  }
}

void dyld_environment_read(dyld_environment_result *result) {
  if (result == NULL) {
    return;
  }
  text_set(result, 0, sizeof(*result));
  for (u32 index = 0; index < dyld_environment_variable_count; index++) {
    read_variable(result->value[index], dyld_environment_names[index]);
  }
  read_loaded_web_kit(result->loaded_web_kit_path, sizeof(result->loaded_web_kit_path));
}
