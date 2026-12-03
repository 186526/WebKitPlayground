#include "idevice_webkit.h"

#include "bundle_lookup.h"
#include "claim_images.h"
#include "dylib_report.h"
#include "dyld_environment.h"
#include "dyld_lookup.h"
#include "file_writer.h"
#include "filter_match.h"
#include "load_chain.h"
#include "macho_image.h"
#include "shared_jsc.h"
#include "stage_clock.h"
#include "textkit.h"
#include "types.h"

/* Darwin declares this in <dlfcn.h>, which the test build leaves out in favour
   of its own stubs; the guard keeps one definition per translation unit. */

#ifndef IDEVICE_WEBKIT_DL_INFO
#define IDEVICE_WEBKIT_DL_INFO
typedef struct dl_info {
  const char *dli_fname;
  void *dli_fbase;
  const char *dli_sname;
  void *dli_saddr;
} dl_info;
#endif

extern int dladdr(const void *address, dl_info *info);

extern int _NSGetExecutablePath(char *buffer, u32 *size);
extern void usleep(u32 microseconds);

typedef struct host_images {
  char host_path[path_capacity];
  char host_name[path_capacity];
  char bundle_path[path_capacity];
  char identifier[bundle_identifier_capacity];
  const void *web_kit_header;
  char web_kit_path[path_capacity];
} host_images;

char idevice_webkit_report_path[256];
char idevice_webkit_marker_path[256];
char idevice_webkit_filter_path[256];
char idevice_webkit_others_path[256];

static char manifest_name[path_capacity];
static char manifest_path[path_capacity];
static char guest_path[path_capacity];

static void join(char *out, usize capacity, const char *left, const char *right) {
  usize used = 0;
  usize index = 0;
  while (left[index] != 0 && used + 1 < capacity) {
    out[used++] = left[index++];
  }
  index = 0;
  while (right[index] != 0 && used + 1 < capacity) {
    out[used++] = right[index++];
  }
  out[used] = 0;
}

/* A file name cannot contain a slash, so the main executable path of a host
   becomes its manifest name with slashes replaced by dashes. A dash followed
   by a bracketed group such as -[9A73726D-...] collapses into a single dash,
   which keeps container UUIDs compact and unambiguous. */

static void host_file_name(const char *hostPath, char *out, usize capacity) {
  usize written = 0;
  for (usize source = 0; hostPath[source] != 0 && written + 1 < capacity; source++) {
    char symbol = hostPath[source];
    if (symbol == '-' && hostPath[source + 1] == '[') {
      while (hostPath[source] != 0 && hostPath[source] != ']') {
        source++;
      }
      symbol = '-';
    } else if (symbol == '/') {
      symbol = '-';
    }
    out[written++] = symbol;
  }
  out[written] = 0;
}

/* The host is image 0 of the process, the main executable. On the device it
   is reached through one of two paths: the system applications directory
   /Applications/<Name>.app/<exe>, or the application container
   /var/containers/Bundle/Application/<UUID>/<Name>.app/<exe>. Inside the
   jailbreak bootstrap the same container appears below
   /private/preboot/<uuid>/<name>-XXX/procursus/Applications/<Name>.app/<exe>,
   and dyld reports whichever form it resolved. The third form is mapped back
   to the first one, so a host has the same manifest name in every namespace
   and the second UUID of the bootstrap path never enters the name. */

static const char *segment_after(const char *path, const char *segment) {
  const char *found = NULL;
  for (const char *scan = path; *scan != 0; scan++) {
    if (text_begins_with(scan, segment)) {
      found = scan + text_length(segment);
    }
  }
  return found;
}

/* A process inside the bootstrap reaches the container through
   /private/preboot/<uuid>/<name>-XXX/procursus/Applications/<Name>.app/<exe>.
   The container itself is one directory below /Applications there, so the
   host keeps a single name across the two namespaces. */

static void host_path_from(const char *imagePath, char *out, usize capacity) {
  const char *bootstrap = text_begins_with(imagePath, guest_prefix)
                              ? segment_after(imagePath, "/procursus/Applications/")
                              : NULL;
  if (bootstrap != NULL) {
    text_copy(out, "/Applications/", capacity);
    usize used = text_length(out);
    for (usize index = 0; bootstrap[index] != 0 && used + 1 < capacity; index++) {
      out[used++] = bootstrap[index];
    }
    out[used] = 0;
    return;
  }
  if (text_begins_with(imagePath, "/private/var/containers/")) {
    text_copy(out, imagePath + text_length("/private"), capacity);
    return;
  }
  text_copy(out, imagePath, capacity);
}

/* The path is an application executable when the directory before its last
   component ends in .app and the component before that is not empty:
   /Applications/MobileSafari.app/MobileSafari qualifies, while
   /private/preboot/<uuid>/dopamine-X/procursus/usr/bin/tool does not. The
   check compares against a byte array so no string literal is scanned. */

static const u8 app_suffix[4] = {'.', 'a', 'p', 'p'};

static bool is_host_path(const char *hostPath) {
  const char *lastSeparator = NULL;
  const char *previousSeparator = NULL;
  for (const char *cursor = hostPath; *cursor != 0; cursor++) {
    if (*cursor == '/') {
      previousSeparator = lastSeparator;
      lastSeparator = cursor;
    }
  }
  if (previousSeparator == NULL || lastSeparator == NULL) {
    return false;
  }
  if (lastSeparator == previousSeparator + 1 || lastSeparator[1] == 0) {
    return false;
  }
  const char *directory = previousSeparator + 1;
  usize directoryLength = 0;
  while (directory + directoryLength < lastSeparator) {
    directoryLength++;
  }
  if (directoryLength < sizeof(app_suffix)) {
    return false;
  }
  const u8 *end = (const u8 *)(lastSeparator - sizeof(app_suffix));
  for (usize index = 0; index < sizeof(app_suffix); index++) {
    if (end[index] != app_suffix[index]) {
      return false;
    }
  }
  return true;
}

/* The framework copy under /var/jb is never found in the image table, and the
   two calls below are what replaced the three _dyld_* functions 1.0.0 to 1.0.6
   used to walk it. That replacement was made because the functions were judged
   unexported by the device's dyld; the judgement was wrong, and a device probe
   that called _dyld_image_count() and printed the count (97) settled it. The
   replacement stands on its own merits instead: two calls with no dependency
   on the image table, one of them the same _NSGetExecutablePath libinjector
   calls before it loads a tweak. The host is the main executable this names;
   the framework is loaded under its literal path, and one class it defines
   turns that handle into the base address for the version text. */

static void host_path_of_this_process(char *out, usize capacity) {
  u32 size = (u32)capacity;
  if (_NSGetExecutablePath(out, &size) != 0) {
    out[0] = 0;
  }
}

/* dladdr takes any address inside an image, so the address of a class the
   framework defines gives the base of that image. The class is asked for by
   its Objective-C symbol name, which is what a dlsym on the hook of the image
   answers. A process that has not loaded the framework has no handle, and a
   handle whose image defines no such class leaves the answer empty. */

static bool web_kit_image(void *frameworkHandle, host_images *images) {
  const void *address =
      frameworkHandle == NULL ? NULL : symbol_find(frameworkHandle, "OBJC_CLASS_$_WKWebView");
  dl_info info;
  if (address == NULL || dladdr(address, &info) == 0 || info.dli_fbase == NULL) {
    return false;
  }
  images->web_kit_header = info.dli_fbase;
  text_copy(images->web_kit_path, info.dli_fname == NULL ? "" : info.dli_fname,
            sizeof(images->web_kit_path));
  return true;
}

static void collect_images(host_images *images) {
  text_set(images, 0, sizeof(*images));
  char executable[path_capacity];
  host_path_of_this_process(executable, sizeof(executable));
  if (executable[0] != 0) {
    host_path_from(executable, images->host_path, sizeof(images->host_path));
  }
}

/* The code that runs is not the bundle. NSBundle.bundleWithPath: reads the
   Info.plist of a directory, so the identifier of a host is read from its
   .app directory and not from the executable inside it. The checks before
   this point already proved that the directory before the last component
   ends in .app, so the bundle directory is the part before the last slash. */

static void bundle_directory(const char *hostPath, char *out, usize capacity) {
  usize length = 0;
  while (hostPath[length] != 0) {
    length++;
  }
  while (length > 0 && hostPath[length - 1] != '/') {
    length--;
  }
  while (length > 1 && hostPath[length - 1] == '/') {
    length--;
  }
  if (length >= capacity) {
    length = capacity - 1;
  }
  for (usize index = 0; index < length; index++) {
    out[index] = hostPath[index];
  }
  out[length] = 0;
}

/* Which file the next write goes to. The entry report is written before the
   process has said what it is, so it goes to the report of the others: a
   process that turns out to be one of the four hosts leaves nothing behind
   until it names itself, and every other process in the system, of which
   there are many once the filter names UIApplication, never touches the main
   report. */

static bool write_others = true;

static bool write_report(void) {
  return dylib_report_write(write_others ? idevice_webkit_others_path : idevice_webkit_report_path);
}

/* A process outside the host set leaves behind only the entry report, in the
   file of the others, with whichever branch of the filter was given, the
   stage the constructor had reached and the answer of the copy check: a
   process the filter did not match reports the entry stage with both self
   fields empty, while a UIApplication process reports the filter stage, and a
   process that got past the copy check reports its own path there. The record
   is written as it stands: beginning it again would wipe that path and leave
   a host that failed the host check with the same file as one that passed it.
   The main report is not written here, so the record of the last host stays
   readable. */

static void write_placeholder(void) {
  write_report();
}

/* Each host has its own manifest, and the manifest has to name the bundle
   identifier that this process really runs as. The manifest name comes from
   the mapped path, so a container has one name in every namespace, while the
   identifier is read from the bundle directory of the mapped path. Matching
   the two proves both that the manifest belongs to this host and that the
   host is listed. The bundle directory is taken after the mapping, so both
   the container form and the bootstrap form of the same app reach the same
   directory below /Applications. */

static bool host_is_target(host_images *images) {
  host_file_name(images->host_path, images->host_name, sizeof(images->host_name));
  bundle_directory(images->host_path, images->bundle_path, sizeof(images->bundle_path));
  if (!is_host_path(images->host_path) ||
      !bundle_path_identifier(images->bundle_path, images->identifier,
                              sizeof(images->identifier))) {
    write_placeholder();
    return false;
  }
  join(manifest_name, sizeof(manifest_name), host_manifest_prefix, images->host_name);
  join(manifest_path, sizeof(manifest_path), tweak_directory, manifest_name);
  join(manifest_path, sizeof(manifest_path), manifest_path, manifest_suffix);
  if (!plist_file_identifier(manifest_path, guest_path, sizeof(guest_path)) ||
      !text_equal(guest_path, images->identifier)) {
    write_placeholder();
    return false;
  }
  return true;
}

/* The seven are loaded in the measured order, each by its rewritten /var/jb
   path, each with RTLD_NOW|RTLD_GLOBAL. The chain stops at its first failure and
   the report names the step: a run whose JavaScriptCore did not load has no 18.3
   exports for the other six to bind, so continuing would reproduce the recorded
   symbol error under a step number that points at the wrong image.

   The single framework load that used to be here is gone on purpose. It loaded
   WebKit alone, which is the shape the device recorded failing: the entry image
   was the 18.3 one and the dependency it bound was the 16.1 JavaScriptCore. */

static void attempt_load(host_images *images) {
  load_result chain;
  load_chain_run(&chain);
  dylib_report_set_chain(&chain);

  /* What the application's own request resolved to, read after the chain so the
     18.3 images are already in the process and a dedupe would show here as the
     18.3 uuid rather than as absent. */
  system_images resident;
  load_chain_read_system(&resident);
  dylib_report_set_system_images(&resident);

  /* The version text describes the WebKit this tweak put in the process, so the
     first choice is the chain's last step, which is the rewritten image. When the
     chain did not get that far the package's own path is asked instead, and
     RTLD_NOLOAD answers only for an image already resident: the report then says
     what the process actually holds rather than what was intended. */
  const char *held_path = load_chain_paths[load_chain_count - 1];
  void *handle = library_find(held_path);
  if (handle == NULL) {
    held_path = framework_path;
    handle = library_find(framework_path);
  }
  text_copy(images->web_kit_path, framework_path, sizeof(images->web_kit_path));
  if (web_kit_image(handle, images)) {
    char version[version_capacity];
    version[0] = 0;
    macho_version_text(images->web_kit_header, version, sizeof(version));
    dylib_report_set_image(images->web_kit_path, version);
  }
  dylib_report_set_dlopen(held_path, handle,
                          handle == NULL ? library_last_error() : NULL);
}

/* The path is a directory when its last component is the whole of it:
   /var/jb/usr/lib/TweakInject qualifies, /var/jb/usr/lib/TweakInjectX does
   not. Both forms of the directory end the same way, so one check reads
   /var/jb/usr/lib/TweakInject and its /private/preboot form alike. */

static bool ends_with_directory(const char *directory, const char *suffix) {
  usize directoryLength = text_length(directory);
  usize suffixLength = text_length(suffix);
  if (directoryLength < suffixLength) {
    return false;
  }
  return text_equal(directory + directoryLength - suffixLength, suffix);
}

/* The installed copy is the dylib in the TweakInject directory of the
   jailbreak root. That directory is reached through /var/jb on the device and
   through /private/preboot/<uuid>/<name>/procursus on the root filesystem,
   and dyld reports whichever form it resolved, so the check is not a compare
   against one literal path. A dylib built into a test directory has another
   directory and answers a reason instead. */

static bool installed_directory_path(const char *imagePath) {
  if (ends_with_directory(imagePath, installed_directory_tail)) {
    return true;
  }
  if (text_begins_with(imagePath, installed_directory)) {
    return ends_with_directory(imagePath, installed_directory_tail);
  }
  return false;
}

/* A path ending in a slash names a directory itself, and dyld never reports
   one, so the trailing slashes are dropped before the directory is taken. A
   path left with no directory at all then answers a reason. */

static void parent_directory(const char *path, char *out, usize capacity) {
  usize length = text_length(path);
  while (length > 0 && path[length - 1] == '/') {
    length--;
  }
  if (length >= capacity) {
    length = capacity - 1;
  }
  for (usize index = 0; index < length; index++) {
    out[index] = path[index];
  }
  out[length] = 0;
  if (length > 0) {
    bundle_directory(out, out, capacity);
  }
}

/* The report and the marker are only written by the installed copy under its
   own directory, so a copy loaded from a test directory cannot rewrite the
   result of the installed one. An answer other than NULL names the check the
   path failed, and each of them is written into the entry report. */

static const char *installed_copy_reason(const char *selfPath) {
  if (selfPath == NULL || selfPath[0] == 0) {
    return "no self image path";
  }
  char directory[path_capacity];
  parent_directory(selfPath, directory, sizeof(directory));
  if (directory[0] == 0) {
    return "self image path has no directory";
  }
  if (!installed_directory_path(directory)) {
    return "self image is not in the TweakInject directory";
  }
  return NULL;
}

/* The path of this image. dyld does not keep it at a fixed place in the table:
   the images loaded after this one, such as the Swift runtime libraries, take
   the last slot, so asking for the last image answers a neighbour. dladdr
   resolves the address of this function to the image that contains it, which is
   this one whatever else has loaded since. */

static const char *self_image_path(void) {
  dl_info info;
  if (dladdr((const void *)&self_image_path, &info) == 0 || info.dli_fname == NULL) {
    return NULL;
  }
  return info.dli_fname;
}

/* The three paths are the defaults until a test points the report at a
   directory it owns. */

static void default_report_paths(void) {
  if (idevice_webkit_report_path[0] == 0) {
    join(idevice_webkit_report_path, sizeof(idevice_webkit_report_path), report_directory,
         report_file_name);
    join(idevice_webkit_others_path, sizeof(idevice_webkit_others_path), report_directory,
         others_file_name);
    join(idevice_webkit_marker_path, sizeof(idevice_webkit_marker_path), report_directory,
         marker_file_name);
  }
}

/* The filter and the dylib sit in the same directory, and libinjector finds
   the filter by that neighbourhood. The path below is the one a test points
   at a file it owns, and the default when it is empty. */

static void filter_file_path(char *out, usize capacity) {
  if (idevice_webkit_filter_path[0] != 0) {
    text_copy(out, idevice_webkit_filter_path, capacity);
    return;
  }
  join(out, capacity, tweak_directory, filter_file_name);
}

/* The pause after each write lets a second launch write a later stage over
   the report of the first one; without it the file keeps the stage of the
   first write, because the following writes happen after the last read. */

static void report_stage(void) {
  write_report();
  usleep(stage_pause_microseconds);
}

/* The first write happens before the dylib knows which process it is in, so
   it goes to the report of the others: the question «was the constructor
   called» is answered for every process, and the answer for the four hosts
   is not disturbed by the processes that are not hosts. Only a process that
   names itself as one of the hosts writes the main report, and that write
   carries the whole record, so the main report always holds the record of the
   last host that reached the host stage.

   The write after the entry report names how the filter matched, because
   ellekit loads the dylib into every process the filter hits and the WebKit
   subprocesses of a host carry no UIApplication and no identifier this dylib
   can read. A subprocess therefore stops at the filter stage with matchVia at
   none, while the main application goes on through the stages above and names
   its match. The filter is read again from disk, as an ordinary dictionary,
   because ellekit keeps the matching inside libinjector.

   A process that loaded the dylib from anywhere but TweakInject stops after
   the entry report, because its own report path is not the installed one. */

void idevice_webkit_start(void) {
  if (stage_current() != 0) {
    return;
  }
  char filterPath[path_capacity];
  write_others = true;
  default_report_paths();
  filter_file_path(filterPath, sizeof(filterPath));
  dylib_report_begin("");
  stage_reach(stage_entered);
  if (!write_report()) {
    return;
  }
  usleep(stage_pause_microseconds);
  bool filterMatched = filter_match_report(filterPath);
  stage_reach(stage_filter_read);
  report_stage();
  const char *selfPath = self_image_path();
  const char *reason = installed_copy_reason(selfPath);
  dylib_report_set_self(selfPath, reason == NULL, reason);
  if (reason != NULL) {
    stage_reach(stage_not_installed_copy);
    write_report();
    return;
  }
  host_images images;
  collect_images(&images);
  if (!host_is_target(&images)) {
    return;
  }
  write_others = false;
  dylib_report_begin(images.identifier);
  dylib_report_set_self(selfPath, true, NULL);
  stage_reach(stage_bundle_resolved);
  report_stage();

  /* The dyld reading is taken here, after the host check and before anything is
     loaded, and it writes nothing: the tweak sets no environment variable. M269
     measured that each /var/jb .xpc stub closes its own dependency closure with
     two LC_RPATH and four LC_DYLD_ENVIRONMENT entries and names its framework as
     @rpath/WebKit.framework/WebKit, so a helper started from here resolves the
     /var/jb copy without any inherited search path. The report therefore records
     what the process already holds: the four variables as launchd left them, and
     the path of the WebKit image dyld has mapped. That path is the input the
     next step needs — it says whether this UI process is on /System or on
     /var/jb, which decides whether a helper it spawns would be the same
     generation.

     It sits after the host check rather than at the top of the constructor so a
     process the filter merely matched — every app with a UIApplication — does
     not spend the image-table walk, and so the reading belongs to a record that
     names a host. */

  {
    dyld_environment_result environment;
    dyld_environment_read(&environment);
    dylib_report_set_dyld_environment(&environment);
    report_stage();
  }

  /* The seven /var/jb images are claimed here, after the filter match and the
     host check. A process the filter named by neither branch, one that failed
     the copy check, and one that passed it but failed the host check all return
     above, so none of them loads an image.

     A host that has not linked WebKit at load time reaches this point before
     anything asks for WebKit, so the claim wins the dedupe by install name and
     the host's later request for the system path answers with the /var/jb
     image. A host that does link WebKit has the system image mapped before this
     constructor runs, and the claim is skipped there rather than attempted:
     claim_images_run asks claim_system_webkit_present first, and a present
     system image means the seven loads would map an 18.3 JavaScriptCore beside
     the 16.1 one the host is running on. claim_images.c records the measured
     load outcomes of that shape and the dyld override patch it needs instead.
     The skip is written to the report, so the two host shapes are still told
     apart without guessing. */

  /* The answer this module needs is taken before the claim, because the claim
     itself asks the same question and a later ask would find the images the
     claim just loaded. A hard-linked host answers a handle here: its system
     WebKit was mapped before this constructor ran. */
  bool system_webkit_present = claim_system_webkit_present(system_webkit_path);

  if (filterMatched) {
    claim_result claim;
    claim_images_run(&claim);
    dylib_report_set_claim(&claim);
    report_stage();

    /* In a hard-linked host the claim is skipped and the chain below loads the
       18.3 JavaScriptCore beside the 16.1 one, so that one's
       `WTF::initializeMainThread` never runs and its `s_mainRunLoop` stays 0.
       The 16.1 `SafariCore` calls the 16.1 `WTF::RunLoop::dispatch`, which reads
       that slot and faults; shared_jsc.c states the reading and why it is a call
       into the shared-cache image rather than a global lookup. The call runs
       here, after the claim, and only for the shape it was measured in. */
    shared_jsc_result shared;
    shared_jsc_initialize(&shared, system_webkit_present);
    dylib_report_set_shared_jsc(&shared);
    report_stage();
  }

  stage_reach(stage_attempted);
  attempt_load(&images);
  report_stage();
  stage_reach(stage_report_written);
  report_stage();
  write_file(idevice_webkit_marker_path, "ready\n", 6);
  stage_reach(stage_holding);
  report_stage();
}
