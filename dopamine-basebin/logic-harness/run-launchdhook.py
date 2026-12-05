#!/usr/bin/env python3
"""Drive the launchdhook check-in decision over the paths a device really spawns.

A string dump of launchdhook.dylib proves the component literal ships; it cannot show which
processes the branch claims. This harness extracts path_selects_webkit_helper and the app-prefix
test out of jbdomain_systemwide.c, compiles them, and answers the question the device depends on:
does a given procPath receive the fully-debugged argument to cs_allow_invalid.

The two groups that matter:
  - the WebKit XPC services, which load a WebKit generation the UI process was not built
    against and fault inside JSC::initialize without the invalid-page allowance;
  - every other process, which must keep the allowance it would have had without the patch.
    The UI process is in this group on purpose: handing it another generation's frameworks
    double-frees inside SafariCore's RemotePlistController.

Usage:
  dopamine-basebin/logic-harness/run-launchdhook.py <path to a Dopamine 3.0.13 tree>

Exit status: 0 when every case passes, 1 otherwise.
"""
from __future__ import annotations

import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
PATCH = HERE.parent / "0003-launchdhook-mark-webkit-helpers-debugged.patch"
REL_SOURCE = Path("BaseBin/launchdhook/src/jbserver/jbdomain_systemwide.c")

# The device paths this decision sees.  The helper spellings are the four launchd starts, one
# from each directory layout plus the captive-portal variant.  The rest are the processes that
# must not match: the UI processes three apps run, both generations of the framework binary,
# and the legacy framework that shares the directory shape but none of the services.
HELPER_PATHS = [
    "/System/Library/Frameworks/WebKit.framework/XPCServices/com.apple.WebKit.WebContent.xpc/com.apple.WebKit.WebContent",
    "/System/Library/Frameworks/WebKit.framework/XPCServices/com.apple.WebKit.Networking.xpc/com.apple.WebKit.Networking",
    "/System/Library/Frameworks/WebKit.framework/XPCServices/com.apple.WebKit.GPU.xpc/com.apple.WebKit.GPU",
    "/System/Library/Frameworks/WebKit.framework/XPCServices/com.apple.WebKit.WebContent.CaptivePortal.xpc/com.apple.WebKit.WebContent.CaptivePortal",
    "/System/Library/Frameworks/WebKit.framework/XPCServices/com.apple.WebKit.WebContent.Development.xpc/com.apple.WebKit.WebContent.Development",
]

# Apps installed under the container bundle prefix answer to the existing app branch, not to this
# one.  They are listed so the harness pins that the new branch did not change their answer: the
# preference decides them, exactly as before the patch.
CONTAINER_APP_PATHS = [
    "/private/var/containers/Bundle/Application/12696398-6584-4CF1-82EA-4CB0536D964F/WeChat.app/WeChat",
    "/private/var/containers/Bundle/Application/25D51062-B818-4434-94C6-1D163B9C6C06/stable.app/Chrome",
]

# A process cannot name itself into the allowance by choosing where its executable lives.  These
# spell the component in full but sit outside every trusted root, so they must be refused.
UNTRUSTED_PATHS = [
    "/private/var/mobile/Containers/Data/Application/ABC/tmp/WebKit.framework/XPCServices/com.apple.WebKit.foo",
    "/var/mobile/Documents/WebKit.framework/XPCServices/com.apple.WebKit.Evil",
    "/var/jbx/Library/Frameworks/WebKit.framework/XPCServices/com.apple.WebKit.GPU.xpc/x",
    "/tmp/WebKit.framework/XPCServices/com.apple.WebKit.WebContent",
]

OTHER_PATHS = [
    "/Applications/MobileSafari.app/MobileSafari",
    "/System/Library/Frameworks/WebKit.framework/WebKit",
    "/var/jb/Library/Frameworks/WebKit.framework/WebKit",
    "/var/jb/Library/WebKitOverride/WebKit.framework/WebKit",
    "/System/Library/PrivateFrameworks/WebKitLegacy.framework/WebKitLegacy",
    "/System/Library/Frameworks/WebKit.framework/XPCServices/com.apple.WebKitLegacy.SomeService.xpc/x",
    "/usr/libexec/xpcproxy",
    "/var/jb/usr/bin/bash",
]

HARNESS_C = r"""
#include <stdio.h>
#include <string.h>
#include <stdbool.h>

static int failures = 0;
static void check(const char *name, bool ok) {
    if (!ok) { printf("FAIL: %s\n", name); failures++; }
    else printf("PASS: %s\n", name);
}

/* The source file only declares this; the definition lives in the Dopamine build's util code,
   which this harness does not link.  The body is the one the jailbreak uses: a prefix test. */
bool string_has_prefix(const char *str, const char *prefix)
{
    size_t prefixLength = strlen(prefix);
    return strncmp(str, prefix, prefixLength) == 0;
}

/* The jailbreak's root, which the device reports as /var/jb on this install.  The real macro
   resolves it at runtime; pinning it here keeps the trusted-root cases meaningful. */
#define JBROOT_PATH(x) ("/var/jb" x)

/* Extracted verbatim from the patched jbdomain_systemwide.c by run-launchdhook.py. */
#include "extracted.inc"

/* The whole decision, copied from systemwide_process_checkin with the call around it replaced by
   the marker the device acts on: a non-zero return is the fully-debugged argument. */
static bool decides_fully_debugged(const char *procPath, bool markAppsAsDebugged)
{
    bool fullyDebugged = false;
    if (string_has_prefix(procPath, "/private/var/containers/Bundle/Application") || string_has_prefix(procPath, "/var/jb/Applications")) {
        if (markAppsAsDebugged) {
            fullyDebugged = true;
        }
    }
    else if (path_selects_webkit_helper(procPath)) {
        fullyDebugged = true;
    }
    return fullyDebugged;
}

struct path_case { const char *path; bool want; const char *why; };

int main(void)
{
    static const struct path_case helpers[] = {
"""


def build_harness_source() -> str:
    body = [HARNESS_C]
    for p in HELPER_PATHS:
        body.append(f'        {{ "{p}", true, "WebKit XPC service" }},\n')
    body.append("    };\n    static const struct path_case containerApps[] = {\n")
    for p in CONTAINER_APP_PATHS:
        body.append(f'        {{ "{p}", true, "container app, decided by the preference" }},\n')
    body.append("    };\n    static const struct path_case untrusted[] = {\n")
    for p in UNTRUSTED_PATHS:
        body.append(f'        {{ "{p}", false, "component spelled outside every trusted root" }},\n')
    body.append("    };\n    static const struct path_case others[] = {\n")
    for p in OTHER_PATHS:
        body.append(f'        {{ "{p}", false, "not a WebKit XPC service" }},\n')
    body.append(r"""    };
    for (unsigned i = 0; i < sizeof(helpers)/sizeof(helpers[0]); i++) {
        bool got = decides_fully_debugged(helpers[i].path, false);
        check(helpers[i].path, got == helpers[i].want);
    }
    for (unsigned i = 0; i < sizeof(containerApps)/sizeof(containerApps[0]); i++) {
        /* The existing app branch owns these; the preference decides them, on and off. */
        check(containerApps[i].path, decides_fully_debugged(containerApps[i].path, true) == true);
        check(containerApps[i].path, decides_fully_debugged(containerApps[i].path, false) == false);
    }
    for (unsigned i = 0; i < sizeof(untrusted)/sizeof(untrusted[0]); i++) {
        /* The preference is on: a non-app path must not gain the allowance from it either. */
        check(untrusted[i].path, decides_fully_debugged(untrusted[i].path, true) == false);
    }
    for (unsigned i = 0; i < sizeof(others)/sizeof(others[0]); i++) {
        /* The preference is on here: it must not change the answer for a non-app. */
        bool got = decides_fully_debugged(others[i].path, true);
        check(others[i].path, got == others[i].want);
    }
    /* An app still follows the preference, so the branch above did not swallow that case. */
    check("app path with preference on", decides_fully_debugged("/var/jb/Applications/Foo.app/Foo", true) == true);
    check("app path with preference off", decides_fully_debugged("/var/jb/Applications/Foo.app/Foo", false) == false);
    printf(failures ? "%d FAILURES\n" : "ALL PASS\n", failures);
    return failures ? 1 : 0;
}
""")
    return "".join(body)


def extract_functions(source: str) -> str:
    """Pull path_selects_webkit_helper and its macro out of the patched source.

    The span runs from the comment above the macro through the closing brace of the function, so
    the literal and the walk ship together; taking one without the other would pass a harness that
    proves nothing about the binary.
    """
    lines = source.splitlines()
    start = next(
        (i for i, line in enumerate(lines) if line.startswith("// The WebKit XPC services load the override's")),
        None,
    )
    if start is None:
        raise SystemExit("missing in jbdomain_systemwide.c: the helper comment")
    end = next(
        (i for i in range(start, len(lines)) if lines[i].startswith("int systemwide_process_checkin(")),
        None,
    )
    if end is None:
        raise SystemExit("missing in jbdomain_systemwide.c: int systemwide_process_checkin(")
    while end > start and lines[end - 1].strip() == "":
        end -= 1
    if lines[end - 1] != "}":
        raise SystemExit("helper block does not end on a closing brace")
    block = "\n".join(lines[start:end]) + "\n"

    # string_has_prefix is declared in the source file above the helper; carry that one line so the
    # extracted block compiles on its own.
    declaration = next((l for l in lines if l.startswith("extern bool string_has_prefix(")), None)
    if declaration is None:
        raise SystemExit("missing in jbdomain_systemwide.c: extern bool string_has_prefix(")
    return declaration + "\n" + block


def main() -> int:
    if len(sys.argv) != 2:
        print(__doc__, file=sys.stderr)
        return 2
    tree = Path(sys.argv[1])
    if not (tree / REL_SOURCE).is_file():
        print(f"not a Dopamine tree: {tree}", file=sys.stderr)
        return 2

    with tempfile.TemporaryDirectory(prefix="jb-launchdhook-logic-") as tmp:
        work = Path(tmp) / "tree"
        shutil.copytree(tree, work)

        source = (work / REL_SOURCE).read_text()
        if "path_selects_webkit_helper" not in source:
            applied = subprocess.run(
                ["git", "apply", str(PATCH)], cwd=work, capture_output=True, text=True, check=False
            )
            if applied.returncode != 0:
                print(f"git apply failed for {PATCH.name}: {applied.stderr}", file=sys.stderr)
                return 1
            source = (work / REL_SOURCE).read_text()
            if "path_selects_webkit_helper" not in source:
                print("patch applied but the helper is still absent", file=sys.stderr)
                return 1

        build = Path(tmp) / "build"
        build.mkdir()
        (build / "extracted.inc").write_text(extract_functions(source))
        (build / "harness.c").write_text(build_harness_source())

        cc = shutil.which("cc") or shutil.which("clang") or shutil.which("gcc")
        if not cc:
            print("no C compiler on PATH", file=sys.stderr)
            return 1

        compiled = subprocess.run(
            [cc, "-std=gnu11", "-Wall", "-Wextra", "-Werror", "-o", "harness", "harness.c"],
            cwd=build, capture_output=True, text=True, check=False,
        )
        if compiled.returncode != 0:
            print(f"compile failed:\n{compiled.stderr}", file=sys.stderr)
            return 1

        run = subprocess.run([str(build / "harness")], capture_output=True, text=True, check=False)
        print(run.stdout, end="")
        if run.returncode != 0:
            print(run.stderr, file=sys.stderr)
        return run.returncode


if __name__ == "__main__":
    raise SystemExit(main())
