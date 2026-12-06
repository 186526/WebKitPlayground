#!/usr/bin/env python3
"""Compile the search-path decision and both loops, then drive them over every case.

verify-systemhook-search-paths.py inspects a built dylib's strings, which cannot show what the
code does with them.  This harness extracts the patched functions out of common.c, links them
against the stock envbuf.c from the same tree, and exercises the behaviour:

  - which variables count as already in place, and what the two aggregates become;
  - jbSearchPathSet writes exactly the variables that are not in place;
  - jbSearchPathUnset removes exactly the values this hook would have written;
  - with DisableJBFrameworkPath on, or with JBROOT_PATH returning NULL, neither loop touches the
    environment at all, so an empty environment stays empty and an inherited one is left alone;
  - which spawn paths the second patch claims: a helper whose tail is in WebKitHelperProcesses
    matches under any of the three roots it reaches the hook with, a helper the list omits, a
    Safari or WeChat UI, a WebKit framework binary and an unrelated WebKit-prefixed service do
    not; and a UI path matches only when UISearchPathProcesses names it.

The two lists are independent: a UI process that is not named leaves its helpers out of
WebKitHelperProcesses, so both sides of the IPC connection run the firmware's WebKit.

It also checks the source pairing that a string dump cannot see: which directory literal the
patched array binds to each variable name, in common.c and in this file's own table, so the two
cannot drift apart while both keep passing the behavioural cases.

The switch case is the reason this exists: an earlier version decided the switch once for the
fast-path aggregates but left both loops looking only at the per-variable flags, so disabling it
still wrote all four variables.  Nothing in a string dump can catch that.

Usage:
  dopamine-basebin/logic-harness/run.py <path to a Dopamine 3.0.13 tree, patched or not>

Exit status: 0 when every case passes, 1 otherwise.  The tree must be the one the patch is meant
for: the script applies dopamine-basebin/0001-systemhook-set-search-paths.patch and, when present,
0002-systemhook-limit-search-paths-to-webkit-helpers.patch if their markers are absent, and refuses
a tree where the helpers are present but different from the patch.
"""
from __future__ import annotations

import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
PATCH = HERE.parent / "0001-systemhook-set-search-paths.patch"
REL_COMMON = Path("BaseBin/systemhook/src/common/common.c")
REL_ENVBUF_C = Path("BaseBin/systemhook/src/common/envbuf.c")
REL_ENVBUF_H = Path("BaseBin/systemhook/src/common/envbuf.h")

HARNESS_C = r"""
#include <stdio.h>
#include <string.h>
#include <stdbool.h>
#include <stdlib.h>
#include "envbuf.h"

static int failures = 0;
static void check(const char *name, bool ok) {
    if (!ok) { printf("FAIL: %s\n", name); failures++; }
    else printf("PASS: %s\n", name);
}

/* Both lists are read through libxpc, which this harness does not link.  These stubs model only
   what the two selectors ask: a dictionary lookup by key that answers NULL unless the case
   installed an array for that key, and an array of C strings.  Nothing here is a general xpc mock.
   The two arrays get distinct sentinel objects so a key cannot answer for the other one. */
#define XPC_TYPE_ARRAY ((xpc_type_t)1)
typedef void *xpc_object_t;
typedef void *xpc_type_t;

typedef struct {
    xpc_object_t object;
    const char *const *entries;
    size_t count;
    /* A separate flag rather than "count != 0", so an installed-but-empty array is
       distinguishable from no key at all: real xpc answers a dictionary holding an empty
       array here. */
    int is_array;
} stub_list;

static stub_list g_stub_helper;
static stub_list g_stub_ui;

static stub_list *stub_for(xpc_object_t object) {
    if (object != NULL && object == (xpc_object_t)&g_stub_helper) return &g_stub_helper;
    if (object != NULL && object == (xpc_object_t)&g_stub_ui) return &g_stub_ui;
    return NULL;
}

static xpc_object_t jbuserconfig_get_value(const char *key) {
    if (!strcmp(key, "WebKitHelperProcesses")) return g_stub_helper.object;
    if (!strcmp(key, "UISearchPathProcesses")) return g_stub_ui.object;
    return NULL;
}
static xpc_type_t xpc_get_type(xpc_object_t object) {
    stub_list *list = stub_for(object);
    return (list && list->is_array) ? XPC_TYPE_ARRAY : (xpc_type_t)2;
}
static size_t xpc_array_get_count(xpc_object_t object) {
    stub_list *list = stub_for(object);
    return list ? list->count : 0;
}
static const char *xpc_array_get_string(xpc_object_t object, size_t index) {
    stub_list *list = stub_for(object);
    return (list && index < list->count) ? list->entries[index] : NULL;
}

static void stub_install(stub_list *list, const char *const *entries, size_t count) {
    list->is_array = entries != NULL;
    list->object = entries != NULL ? (xpc_object_t)list : NULL;
    list->entries = entries;
    list->count = count;
}

static void stub_helper_list(const char *const *entries, size_t count) {
    stub_install(&g_stub_helper, entries, count);
}
static void stub_helper_list_empty_array(void) {
    stub_install(&g_stub_helper, NULL, 0);
    g_stub_helper.is_array = 1;
    g_stub_helper.object = (xpc_object_t)&g_stub_helper;
}
static void stub_helper_list_none(void) {
    stub_install(&g_stub_helper, NULL, 0);
}

static void stub_ui_list(const char *const *entries, size_t count) {
    stub_install(&g_stub_ui, entries, count);
}
static void stub_ui_list_empty_array(void) {
    stub_install(&g_stub_ui, NULL, 0);
    g_stub_ui.is_array = 1;
    g_stub_ui.object = (xpc_object_t)&g_stub_ui;
}
static void stub_ui_list_none(void) {
    stub_install(&g_stub_ui, NULL, 0);
}

/* Extracted verbatim from the patched common.c by run.py. */
#include "helpers.inc"

#define FRAMEWORK "/var/jb/Library/WebKitOverride"
#define LIBRARY   "/var/jb/Library/WebKitOverride/usr/lib"

static const jbSearchPathVariable VARIABLES[JB_SEARCH_PATH_COUNT] = {
    { "DYLD_FRAMEWORK_PATH",       FRAMEWORK },
    { "__XPC_DYLD_FRAMEWORK_PATH", FRAMEWORK },
    { "DYLD_LIBRARY_PATH",         LIBRARY },
    { "__XPC_DYLD_LIBRARY_PATH",   LIBRARY },
};

static int countWanted(char *const envp[]) {
    int n = 0;
    for (int i = 0; i < JB_SEARCH_PATH_COUNT; i++) {
        const char *v = envbuf_getenv((const char **)envp, VARIABLES[i].name);
        if (v && !strcmp(v, VARIABLES[i].value)) n++;
    }
    return n;
}

static int countAny(char *const envp[]) {
    int n = 0;
    for (int i = 0; i < JB_SEARCH_PATH_COUNT; i++) {
        if (envbuf_getenv((const char **)envp, VARIABLES[i].name)) n++;
    }
    return n;
}

int main(void) {
    const char *none[]       = { NULL };
    const char *insertOnly[] = { "DYLD_INSERT_LIBRARIES=/usr/lib/systemhook.dylib", NULL };
    const char *allFour[] = {
        "DYLD_INSERT_LIBRARIES=/usr/lib/systemhook.dylib",
        "DYLD_FRAMEWORK_PATH=/var/jb/Library/WebKitOverride",
        "__XPC_DYLD_FRAMEWORK_PATH=/var/jb/Library/WebKitOverride",
        "DYLD_LIBRARY_PATH=/var/jb/Library/WebKitOverride/usr/lib",
        "__XPC_DYLD_LIBRARY_PATH=/var/jb/Library/WebKitOverride/usr/lib",
        NULL };
    const char *frameworkOnly[] = {
        "DYLD_FRAMEWORK_PATH=/var/jb/Library/WebKitOverride",
        "__XPC_DYLD_FRAMEWORK_PATH=/var/jb/Library/WebKitOverride",
        NULL };
    const char *staleLibrary[] = {
        "DYLD_FRAMEWORK_PATH=/var/jb/Library/WebKitOverride",
        "__XPC_DYLD_FRAMEWORK_PATH=/var/jb/Library/WebKitOverride",
        "DYLD_LIBRARY_PATH=/var/jb/usr/lib",
        NULL };
    const char *sharedDir[]  = { "DYLD_LIBRARY_PATH=/var/jb/usr/lib", NULL };
    const char *thirdParty[] = { "DYLD_FRAMEWORK_PATH=/somebody/else/frameworks", NULL };

    jbSearchPathState s = jbSearchPathStateFor(none, true, VARIABLES);
    check("nothing set: not all present", !s.allPresent);
    check("nothing set: nothing present", !s.anyPresent);

    s = jbSearchPathStateFor(insertOnly, true, VARIABLES);
    check("only insert: not all present", !s.allPresent);

    s = jbSearchPathStateFor(allFour, true, VARIABLES);
    check("all four: all present (fast path taken)", s.allPresent);
    check("all four: any present", s.anyPresent);

    s = jbSearchPathStateFor(frameworkOnly, true, VARIABLES);
    check("framework only: not all present, so library vars still get written", !s.allPresent);
    check("framework only: the two framework vars are present", s.present[0] && s.present[1]);
    check("framework only: the two library vars are absent", !s.present[2] && !s.present[3]);

    s = jbSearchPathStateFor(staleLibrary, true, VARIABLES);
    check("library pointing at the shared dir: treated as not matching", !s.allPresent);
    check("library pointing at the shared dir: must be overwritten", !s.present[2]);

    s = jbSearchPathStateFor(sharedDir, true, VARIABLES);
    check("third-party library value: not claimed as ours", !s.anyPresent);
    check("third-party library value: not all present", !s.allPresent);

    s = jbSearchPathStateFor(thirdParty, true, VARIABLES);
    check("third-party framework value: not claimed as ours", !s.anyPresent);

    s = jbSearchPathStateFor(none, false, VARIABLES);
    check("switch off, nothing set: fast path exactly as stock", s.allPresent);
    check("switch off, nothing set: nothing present", !s.anyPresent);
    check("switch off, nothing set: no per-variable present",
          !s.present[0] && !s.present[1] && !s.present[2] && !s.present[3]);

    s = jbSearchPathStateFor(allFour, false, VARIABLES);
    check("switch off, all four inherited: nothing considered present",
          !s.present[0] && !s.present[1] && !s.present[2] && !s.present[3]);
    check("switch off, all four inherited: nothing any-present", !s.anyPresent);

    {
        jbSearchPathState st = jbSearchPathStateFor(none, true, VARIABLES);
        char **envc = envbuf_mutcopy(none);
        jbSearchPathSet(&envc, VARIABLES, &st);
        check("set, switch on, empty env: all four written", countWanted(envc) == 4);
        envbuf_free(envc);
    }
    {
        jbSearchPathState st = jbSearchPathStateFor(none, false, VARIABLES);
        char **envc = envbuf_mutcopy(none);
        jbSearchPathSet(&envc, VARIABLES, &st);
        check("set, switch off, empty env: no variable written", countAny(envc) == 0);
        check("set, switch off, empty env: environment still empty", envc[0] == NULL);
        envbuf_free(envc);
    }
    {
        jbSearchPathState st = jbSearchPathStateFor(frameworkOnly, true, VARIABLES);
        char **envc = envbuf_mutcopy(frameworkOnly);
        jbSearchPathSet(&envc, VARIABLES, &st);
        check("set, framework only: library vars added", countWanted(envc) == 4);
        envbuf_free(envc);
    }
    {
        jbSearchPathState st = jbSearchPathStateFor(allFour, true, VARIABLES);
        char **envc = envbuf_mutcopy(allFour);
        jbSearchPathSet(&envc, VARIABLES, &st);
        check("set, all four present: all four still there", countWanted(envc) == 4);
        envbuf_free(envc);
    }
    {
        jbSearchPathState st = jbSearchPathStateFor(thirdParty, true, VARIABLES);
        char **envc = envbuf_mutcopy(thirdParty);
        jbSearchPathSet(&envc, VARIABLES, &st);
        const char *v = envbuf_getenv((const char **)envc, "DYLD_FRAMEWORK_PATH");
        check("set, third-party framework value: replaced with ours", v && !strcmp(v, FRAMEWORK));
        check("set, third-party framework value: the other three added", countWanted(envc) == 4);
        envbuf_free(envc);
    }
    {
        jbSearchPathState st = jbSearchPathStateFor(staleLibrary, true, VARIABLES);
        char **envc = envbuf_mutcopy(staleLibrary);
        jbSearchPathSet(&envc, VARIABLES, &st);
        const char *v = envbuf_getenv((const char **)envc, "DYLD_LIBRARY_PATH");
        check("set, stale shared-dir value: replaced with the dedicated dir", v && !strcmp(v, LIBRARY));
        envbuf_free(envc);
    }
    {
        jbSearchPathState st = jbSearchPathStateFor(allFour, true, VARIABLES);
        char **envc = envbuf_mutcopy(allFour);
        jbSearchPathUnset(&envc, VARIABLES, &st);
        check("unset, switch on, all four ours: all four removed", countAny(envc) == 0);
        check("unset, switch on: DYLD_INSERT_LIBRARIES kept",
              envbuf_getenv((const char **)envc, "DYLD_INSERT_LIBRARIES") != NULL);
        envbuf_free(envc);
    }
    {
        jbSearchPathState st = jbSearchPathStateFor(allFour, false, VARIABLES);
        char **envc = envbuf_mutcopy(allFour);
        jbSearchPathUnset(&envc, VARIABLES, &st);
        check("unset, switch off: all four inherited values kept", countWanted(envc) == 4);
        envbuf_free(envc);
    }
    {
        jbSearchPathState st = jbSearchPathStateFor(sharedDir, true, VARIABLES);
        char **envc = envbuf_mutcopy(sharedDir);
        jbSearchPathUnset(&envc, VARIABLES, &st);
        const char *v = envbuf_getenv((const char **)envc, "DYLD_LIBRARY_PATH");
        check("unset, third-party value: not removed", v && !strcmp(v, "/var/jb/usr/lib"));
        envbuf_free(envc);
    }
    {
        jbSearchPathState st = jbSearchPathStateFor(frameworkOnly, true, VARIABLES);
        char **envc = envbuf_mutcopy(frameworkOnly);
        jbSearchPathUnset(&envc, VARIABLES, &st);
        check("unset, framework only: the two present removed", countAny(envc) == 0);
        envbuf_free(envc);
    }
    {
        jbSearchPathState st = jbSearchPathStateFor(allFour, false, VARIABLES);
        char **envc = envbuf_mutcopy(allFour);
        jbSearchPathSet(&envc, VARIABLES, &st);
        jbSearchPathUnset(&envc, VARIABLES, &st);
        check("null root, both loops: environment unchanged", countWanted(envc) == 4);
        envbuf_free(envc);
    }

    /* Which spawns the paths are written for.  The list holds the fixed tail of each helper, from
       /WebKit.framework onwards, and the same helper reaches the hook under three roots on this
       install, so each root is exercised against the one list. */
    static const char *const helperTails[] = {
        "/WebKit.framework/XPCServices/com.apple.WebKit.WebContent.xpc/com.apple.WebKit.WebContent",
        "/WebKit.framework/XPCServices/com.apple.WebKit.GPU.xpc/com.apple.WebKit.GPU",
        "/WebKit.framework/XPCServices/com.apple.WebKit.Networking.xpc/com.apple.WebKit.Networking",
        "/WebKit.framework/XPCServices/com.apple.WebKit.WebContent.CaptivePortal.xpc/com.apple.WebKit.WebContent.CaptivePortal",
    };
    stub_helper_list(helperTails, 4);
    stub_ui_list_none();

    check("helper under /System/Library: listed tail matches", spawn_path_selects_webkit_helper(
        "/System/Library/Frameworks/WebKit.framework/XPCServices/com.apple.WebKit.WebContent.xpc/com.apple.WebKit.WebContent"));
    check("helper under the cryptex: listed tail matches", spawn_path_selects_webkit_helper(
        "/private/preboot/Cryptexes/OS/System/Library/Frameworks/WebKit.framework/XPCServices/com.apple.WebKit.GPU.xpc/com.apple.WebKit.GPU"));
    check("helper under the procursus tree: listed tail matches", spawn_path_selects_webkit_helper(
        "/private/preboot/1365C5F0-6C4E-4B1A-A9A7-3A5B5E1C9D42/dopamine-ML13U0/procursus/Library/Frameworks/WebKit.framework/XPCServices/com.apple.WebKit.Networking.xpc/com.apple.WebKit.Networking"));
    check("helper in PrivateFrameworks: listed tail matches", spawn_path_selects_webkit_helper(
        "/System/Library/PrivateFrameworks/WebKit.framework/XPCServices/com.apple.WebKit.WebContent.CaptivePortal.xpc/com.apple.WebKit.WebContent.CaptivePortal"));

    /* A helper the list does not name stays on the firmware's WebKit. */
    static const char *const gpuOnly[] = {
        "/WebKit.framework/XPCServices/com.apple.WebKit.GPU.xpc/com.apple.WebKit.GPU",
    };
    stub_helper_list(gpuOnly, 1);
    check("helper not in the list: refused", !spawn_path_selects_webkit_helper(
        "/System/Library/Frameworks/WebKit.framework/XPCServices/com.apple.WebKit.WebContent.xpc/com.apple.WebKit.WebContent"));
    check("helper in the list: admitted", spawn_path_selects_webkit_helper(
        "/System/Library/Frameworks/WebKit.framework/XPCServices/com.apple.WebKit.GPU.xpc/com.apple.WebKit.GPU"));

    /* Everything carrying WebKit in its path that is not one of these executables. */
    stub_helper_list(helperTails, 4);
    check("not a helper: Safari UI", !spawn_path_selects_webkit_helper("/Applications/MobileSafari.app/MobileSafari"));
    check("not a helper: WebKit framework binary", !spawn_path_selects_webkit_helper(
        "/System/Library/Frameworks/WebKit.framework/WebKit"));
    check("not a helper: a WebKit-prefixed service outside the listed tails", !spawn_path_selects_webkit_helper(
        "/System/Library/Frameworks/WebKit.framework/XPCServices/com.apple.WebKitLegacy.Foo.xpc/com.apple.WebKitLegacy.Foo"));
    check("not a helper: the root alone has no tail", !spawn_path_selects_webkit_helper(
        "/x/WebKit.framework/XPCServices/"));
    check("not a helper: empty path", !spawn_path_selects_webkit_helper(""));

    /* No key, an empty array, and a list of empty strings all leave every helper alone. */
    stub_helper_list_none();
    check("helper, no key: refused", !spawn_path_selects_webkit_helper(
        "/System/Library/Frameworks/WebKit.framework/XPCServices/com.apple.WebKit.WebContent.xpc/com.apple.WebKit.WebContent"));
    stub_helper_list_empty_array();
    check("helper, empty array: refused", !spawn_path_selects_webkit_helper(
        "/System/Library/Frameworks/WebKit.framework/XPCServices/com.apple.WebKit.WebContent.xpc/com.apple.WebKit.WebContent"));
    static const char *const emptyEntry[] = { "" };
    stub_helper_list(emptyEntry, 1);
    check("helper, empty entry: refused", !spawn_path_selects_webkit_helper(
        "/System/Library/Frameworks/WebKit.framework/XPCServices/com.apple.WebKit.WebContent.xpc/com.apple.WebKit.WebContent"));

    /* The named-UI escape hatch.  With no list installed nothing matches.  With a list installed
       only the exact paths in it match: the comparison is per whole path, not a prefix or a
       bundle identifier. */
    stub_ui_list_none();
    check("named UI: no key selects nothing",
          !spawn_path_selects_named_ui("/Applications/MobileSafari.app/MobileSafari"));

    stub_ui_list_empty_array();
    check("named UI: an empty array selects nothing",
          !spawn_path_selects_named_ui("/Applications/MobileSafari.app/MobileSafari"));

    static const char *const safariOnly[] = { "/Applications/MobileSafari.app/MobileSafari" };
    stub_ui_list(safariOnly, 1);
    check("named UI: the listed path matches",
          spawn_path_selects_named_ui("/Applications/MobileSafari.app/MobileSafari"));
    check("named UI: another app does not match",
          !spawn_path_selects_named_ui(
              "/var/containers/Bundle/Application/25D51062-B818-4434-94C6-1D163B9C6C06/stable.app/Chrome"));
    check("named UI: the bundle directory is not a prefix match",
          !spawn_path_selects_named_ui("/Applications/MobileSafari.app"));
    check("named UI: a longer path does not match",
          !spawn_path_selects_named_ui("/Applications/MobileSafari.app/MobileSafariHelper"));

    /* The decision the caller makes: admitted by a listed helper tail, or by being a named UI. */
    stub_helper_list(helperTails, 4);
    stub_ui_list_none();
    check("decision: listed helper with no UI list is admitted",
          spawn_path_selects_webkit_helper(
              "/System/Library/Frameworks/WebKit.framework/XPCServices/com.apple.WebKit.WebContent.xpc/com.apple.WebKit.WebContent")
          || spawn_path_selects_named_ui(
              "/System/Library/Frameworks/WebKit.framework/XPCServices/com.apple.WebKit.WebContent.xpc/com.apple.WebKit.WebContent"));

    stub_helper_list(gpuOnly, 1);
    stub_ui_list_none();
    check("decision: an unlisted helper is refused",
          !spawn_path_selects_webkit_helper(
              "/System/Library/Frameworks/WebKit.framework/XPCServices/com.apple.WebKit.WebContent.xpc/com.apple.WebKit.WebContent")
          && !spawn_path_selects_named_ui(
              "/System/Library/Frameworks/WebKit.framework/XPCServices/com.apple.WebKit.WebContent.xpc/com.apple.WebKit.WebContent"));

    stub_helper_list(gpuOnly, 1);
    stub_ui_list(safariOnly, 1);
    check("decision: helper tail and UI path admitted side by side",
          spawn_path_selects_webkit_helper(
              "/System/Library/Frameworks/WebKit.framework/XPCServices/com.apple.WebKit.GPU.xpc/com.apple.WebKit.GPU")
          && spawn_path_selects_named_ui("/Applications/MobileSafari.app/MobileSafari")
          && !spawn_path_selects_webkit_helper("/Applications/MobileSafari.app/MobileSafari")
          && !spawn_path_selects_named_ui(
              "/System/Library/Frameworks/WebKit.framework/XPCServices/com.apple.WebKit.GPU.xpc/com.apple.WebKit.GPU"));

    stub_helper_list_none();
    stub_ui_list_none();
    check("decision: neither list matches, so nothing is admitted",
          !spawn_path_selects_webkit_helper("/Applications/MobileSafari.app/MobileSafari")
          && !spawn_path_selects_named_ui("/Applications/MobileSafari.app/MobileSafari"));

    printf(failures ? "\nFAILURES: %d\n" : "\nALL PASS\n", failures);
    return failures != 0;
}
"""


def extract_functions(source: str) -> str:
    """Pull the helper block out of common.c exactly as the patch leaves it.

    The block is contiguous: the match helper, the count, both structs, and the three
    functions, immediately above the numbered comment that heads spawn_exec_hook_common.
    Taking the whole span verbatim keeps the harness honest about what ships; slicing per
    function would silently drop a struct if one were added.
    """
    lines = source.splitlines()
    start = next(
        (i for i, line in enumerate(lines) if line.startswith("static bool envbuf_variable_matches(")),
        None,
    )
    if start is None:
        raise SystemExit("missing in common.c: static bool envbuf_variable_matches(")
    end = next(
        (i for i in range(start, len(lines)) if lines[i].startswith("// 1. Ensure the binary about to be spawned")),
        None,
    )
    if end is None:
        raise SystemExit("missing in common.c: the comment heading spawn_exec_hook_common")
    while end > start and lines[end - 1].strip() == "":
        end -= 1
    if lines[end - 1] != "}":
        raise SystemExit("helper block does not end on a closing brace")
    return "\n".join(lines[start:end]) + "\n"


def check_source_pairing(source: str) -> int:
    """Assert the patched array binds each name to the directory its purpose requires.

    The compiled cases drive this file's own table, so they stay green even if the patch swapped a
    value.  Reading the two lines that define the paths and the array out of common.c closes that:
    a swap there fails here.  Structural rather than textual, so indentation and spacing may vary.
    """
    failures = 0
    def check(name: str, ok: bool) -> None:
        nonlocal failures
        if not ok:
            print(f"FAIL: {name}")
            failures += 1
        else:
            print(f"PASS: {name}")

    framework = re.search(r'const char \*jbFrameworkPath\s*=\s*JBROOT_PATH\("([^"]+)"\)', source)
    library = re.search(r'const char \*jbLibraryPath\s*=\s*JBROOT_PATH\("([^"]+)"\)', source)
    check("common.c defines jbFrameworkPath", framework is not None)
    check("common.c defines jbLibraryPath", library is not None)
    if framework is None or library is None:
        return failures
    check("the framework directory is /Library/WebKitOverride", framework.group(1) == "/Library/WebKitOverride")
    check(
        "the library directory sits under the framework directory",
        library.group(1) == "/Library/WebKitOverride/usr/lib",
    )

    expected = {
        "DYLD_FRAMEWORK_PATH": "jbFrameworkPath",
        "__XPC_DYLD_FRAMEWORK_PATH": "jbFrameworkPath",
        "DYLD_LIBRARY_PATH": "jbLibraryPath",
        "__XPC_DYLD_LIBRARY_PATH": "jbLibraryPath",
    }
    for name, pointer in expected.items():
        bound = re.search(
            r'\{\s*"' + name + r'"\s*,\s*(\w+)\s*\}', source
        )
        check(
            f"common.c binds {name} to {pointer}",
            bound is not None and bound.group(1) == pointer,
        )

    # The harness table must agree with the patch, or the behavioural cases would be testing a
    # pairing nobody ships.
    for name, pointer in expected.items():
        macro = "FRAMEWORK" if pointer == "jbFrameworkPath" else "LIBRARY"
        check(
            f"run.py binds {name} to {macro}",
            re.search(r'\{\s*"' + name + r'"\s*,\s*' + macro + r'\s*\}', HARNESS_C) is not None,
        )
    return failures


def main() -> int:
    if len(sys.argv) != 2:
        print(f"usage: {sys.argv[0]} <Dopamine tree>", file=sys.stderr)
        return 1
    tree = Path(sys.argv[1]).resolve()
    common = tree / REL_COMMON
    for required in (common, tree / REL_ENVBUF_C, tree / REL_ENVBUF_H):
        if not required.is_file():
            print(f"missing: {required}", file=sys.stderr)
            return 1

    with tempfile.TemporaryDirectory(prefix="jb-search-path-logic-") as tmp:
        work = Path(tmp) / "tree"
        shutil.copytree(tree, work)

        source = (work / REL_COMMON).read_text()
        # Only the patches that touch common.c belong to this harness.  Later patches touch other
        # files (0003 rewrites jbdomain_systemwide.c), and applying one here would fail for a reason
        # that says nothing about the search-path logic.
        common_patches = [
            patch
            for patch in sorted(HERE.parent.glob("*.patch"))
            if not patch.name.startswith("0001-dyldhook") and str(REL_COMMON) in patch.read_text()
        ]

        # The caller may hand in a stock tree or one the build already patched; CI hands in the
        # latter.  A name-based skip list went stale the moment a third patch touched common.c: 0004
        # was neither 0001 nor 0002, so it was applied onto a tree that already carried it and the
        # harness died on `patch does not apply` at line 311.  A per-patch reverse check does not
        # work either -- the patches stack, and 0004 rewrites a line 0002 added, so reversing 0001
        # alone fails on a fully patched tree.  What does work is asking whether the whole stack
        # reverses in order: only then is the tree already patched.
        probe = Path(tmp) / "probe"
        shutil.copytree(tree, probe)
        already_patched = True
        for patch in reversed(common_patches):
            reversed_stack = subprocess.run(
                ["git", "apply", "--reverse", str(patch)],
                cwd=probe,
                capture_output=True,
                text=True,
                check=False,
            )
            if reversed_stack.returncode != 0:
                already_patched = False
                break

        if not already_patched:
            for patch in common_patches:
                applied = subprocess.run(
                    ["git", "apply", str(patch)], cwd=work, capture_output=True, text=True, check=False
                )
                if applied.returncode != 0:
                    print(
                        f"git apply failed for {patch.name}: {applied.stderr}"
                        "\nThe tree is partly patched: the whole stack neither reverses nor applies."
                        " Pass a stock 3.0.13 tree or one with every patch in dopamine-basebin/ already"
                        " applied.",
                        file=sys.stderr,
                    )
                    return 1
            source = (work / REL_COMMON).read_text()

        build = Path(tmp) / "build"
        build.mkdir()
        (build / "helpers.inc").write_text(extract_functions(source))
        shutil.copy(work / REL_ENVBUF_C, build / "envbuf.c")
        shutil.copy(work / REL_ENVBUF_H, build / "envbuf.h")
        (build / "harness.c").write_text(HARNESS_C)

        cc = shutil.which("cc") or shutil.which("clang") or shutil.which("gcc")
        if not cc:
            print("no C compiler on PATH", file=sys.stderr)
            return 1

        compiled = subprocess.run(
            [cc, "-std=gnu11", "-Wall", "-Wextra", "-Werror", "-o", "harness", "harness.c", "envbuf.c"],
            cwd=build, capture_output=True, text=True, check=False,
        )
        if compiled.returncode != 0:
            print(f"compile failed:\n{compiled.stderr}", file=sys.stderr)
            return 1

        run = subprocess.run([str(build / "harness")], capture_output=True, text=True, check=False)
        print(run.stdout, end="")
        if run.returncode != 0:
            print(run.stderr, file=sys.stderr)

        pairing_failures = check_source_pairing(source)
        if pairing_failures:
            print(f"\n{pairing_failures} pairing failure(s)", file=sys.stderr)
        return 1 if run.returncode != 0 or pairing_failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
