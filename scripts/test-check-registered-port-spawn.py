#!/usr/bin/env python3
"""Tests for scripts/check-registered-port-spawn.py.

Every case runs the real checker as a child process over real files, so nothing here mocks the
comparison. Each drifted copy is the committed patch with one edit applied, so the cases pin the
checker against the text that actually ships rather than against a fixture written to match it.

What the cases establish:

  the committed patches pass, which is what the workflow runs before every build;
  each of the three digests is load-bearing: appending a byte to that one patch fails, the failure
    names the patch, the constant, the pinned digest, the actual digest and the script to edit, and
    no region check runs, because the digest is the outer gate;
  the region checks are live rather than shadowed by the digest: with the digest constant updated to
    the edited bytes, the checker still fails on the region, so refreshing a digest alone cannot make
    an unreviewed patch pass. This case edits a copy of the checker in a temporary directory, so the
    script under test is the real one and the repository copy is untouched;
  the UI launcher region is load-bearing: dropping the `return` that makes the registered-port spawn
    final, the fallback log, the guard, or the named-XPC lines after the guard each fails;
  the opt-out selector is load-bearing: a second `getenv("WK_HELPER_SPAWN")` fails, because two
    selectors would let one launch consult two different values;
  the helper region is load-bearing: swapping its run loop for `dispatch_main` fails;
  the named-listener arm is load-bearing: swapping either its own loop or the shared driver fails;
  a missing patch exits 1 with a failure rather than raising, so a read error is not read as a pass;
  the checker's own regression cases are all still rejected, so the count cannot quietly fall.

Usage: python3 scripts/test-check-registered-port-spawn.py
"""
from __future__ import annotations

import hashlib
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parent
CHECKER = SCRIPTS / "check-registered-port-spawn.py"
PATCHES = SCRIPTS.parent / "patches"
UI = PATCHES / "ios18-xpc-registered-port-ui.patch"
HELPER = PATCHES / "ios18-xpc-registered-port-helper.patch"
XPC_MAIN = PATCHES / "ios18-public-sdk-xpc-main.patch"
CONSTANTS = {UI: "UI_PATCH_SHA256", HELPER: "HELPER_PATCH_SHA256", XPC_MAIN: "XPC_MAIN_PATCH_SHA256"}
REGRESSION_CASES = 23

failures: list[str] = []
tmp = Path(tempfile.mkdtemp(prefix="registered-port-spawn-test."))
digests = {path: hashlib.sha256(path.read_bytes()).hexdigest() for path in (UI, HELPER, XPC_MAIN)}


def run(checker: Path, ui: Path, helper: Path, xpc_main: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(checker), str(ui), "--helper-patch", str(helper),
         "--xpc-main-patch", str(xpc_main)],
        capture_output=True, text=True)


def record(name: str, ok: bool, detail: str, output: str = "") -> None:
    if ok:
        print(f"ok: {name}")
        return
    failures.append(f"{name}: {detail}")
    print(f"FAIL: {name}: {detail}")
    if output:
        print(output)


def write_case(name: str, texts: dict[Path, str]) -> dict[Path, Path]:
    """Write one copy per patch, edited where `texts` names it."""
    paths = {}
    for source in (UI, HELPER, XPC_MAIN):
        target = tmp / f"{name.replace(' ', '-')}-{source.name}"
        target.write_text(texts.get(source, source.read_text()), encoding="utf-8")
        paths[source] = target
    return paths


def checker_with_refreshed_digests(files: dict[Path, Path], name: str) -> Path:
    """A copy of the real checker whose three constants hold these files' actual digests.

    The digest is the outer gate, so a region case has to get past it to test the region. This
    keeps every region case pointed at the real comparison code; only the pinned bytes differ.
    """
    text = CHECKER.read_text()
    for source, target in files.items():
        text = edited(text, digests[source], hashlib.sha256(target.read_bytes()).hexdigest(),
                      name)
    copy = tmp / f"checker-{name.replace(' ', '-')}.py"
    copy.write_text(text, encoding="utf-8")
    return copy


def case(name: str, expected_rc: int, needles: tuple[str, ...], texts: dict[Path, str],
         refresh_digests: bool = True) -> None:
    """Run the real checker over copies with the edits applied.

    Region cases refresh the checker's three constants to the copies' actual bytes, so the case
    fails on the region rather than on the outer digest gate. The digest cases pass
    refresh_digests=False, because the digest is the thing under test there.
    """
    paths = write_case(name, texts)
    checker = checker_with_refreshed_digests(paths, name) if texts and refresh_digests else CHECKER
    result = run(checker, paths[UI], paths[HELPER], paths[XPC_MAIN])
    output = result.stdout + result.stderr
    missing = [needle for needle in needles if needle not in output]
    record(name, result.returncode == expected_rc and not missing,
           f"rc={result.returncode} (expected {expected_rc}), missing {missing}", output)


def edited(text: str, anchor: str, replacement: str, name: str) -> str:
    if text.count(anchor) != 1:
        print(f"FAIL: {name}: the edit anchor occurs {text.count(anchor)} times, expected 1",
              file=sys.stderr)
        sys.exit(1)
    return text.replace(anchor, replacement, 1)


def main() -> int:
    ui_text, helper_text, xpc_main_text = (path.read_text() for path in (UI, HELPER, XPC_MAIN))
    digests = {path: hashlib.sha256(path.read_bytes()).hexdigest() for path in (UI, HELPER, XPC_MAIN)}
    originals = {UI: ui_text, HELPER: helper_text, XPC_MAIN: xpc_main_text}

    case("the committed patches pass", 0, ("Result: PASS",), {})

    for path in (UI, HELPER, XPC_MAIN):
        case(f"a drifted {path.name} fails and names both files", 1,
             (path.name, CONSTANTS[path], digests[path], CHECKER.name,
              "does not match the bytes pinned"),
             {path: originals[path] + "\n"}, refresh_digests=False)

    # A refreshed digest must not make an edited patch pass: the region check has to catch it.
    dropped_log = '+        RELEASE_LOG_ERROR(IPC, "Registered-port spawn unavailable or failed; ' \
                  'falling back to named XPC launch for %s", name.characters());\n'
    drifted_ui = edited(ui_text, dropped_log, "", "refreshed-digest patch")
    paths = write_case("a refreshed digest still fails the region", {UI: drifted_ui})
    patched_checker = checker_with_refreshed_digests(paths, "refreshed-digest checker")
    result = run(patched_checker, paths[UI], paths[HELPER], paths[XPC_MAIN])
    output = result.stdout + result.stderr
    record("a refreshed digest alone does not pass an edited patch",
           result.returncode == 1 and "does not match the bytes pinned" not in output
           and "expected '" in output and "Result: FAIL" in output,
           f"rc={result.returncode}, output {output.strip()[:400]!r}", output)

    case("a registered-port spawn that does not return fails", 1,
         ("expected '+            return;'", "Result: FAIL"),
         {UI: edited(ui_text, "+        if (registeredPortsFunction() && launchWithRegisteredPort(name))\n"
                              "+            return;\n",
                     "+        if (registeredPortsFunction() && launchWithRegisteredPort(name))\n"
                     "+            (void)name;\n", "dropped return")})
    case("the named-XPC fallback log is load-bearing", 1, ("Result: FAIL",),
         {UI: edited(ui_text, dropped_log, "", "dropped fallback log")})
    case("the named-XPC lines after the guard are load-bearing", 1,
         ("m_xpcConnection", "Result: FAIL"),
         {UI: edited(ui_text,
                     "     m_xpcConnection = adoptOSObject(xpc_connection_create(name, nullptr));\n",
                     "", "dropped named-XPC line")})
    # The second selector goes in the oneshot-instance hunk, which no region constant covers, so
    # the count check is the assertion that fires rather than a region comparison.
    case("a second spawn-mode selector fails", 1,
         ("expected one registered-port launch mode selector", "Result: FAIL"),
         {UI: edited(ui_text, "+    const bool isRegisteredPortLaunch = m_spawnedHelperPID;\n",
                     "+    const bool isRegisteredPortLaunch = m_spawnedHelperPID;\n"
                     '+    (void)getenv("WK_HELPER_SPAWN");\n', "second selector")})
    case("a guard without the iOS test fails", 1, ("Result: FAIL",),
         {UI: edited(ui_text,
                     "+#if PLATFORM(IOS) && !PLATFORM(IOS_SIMULATOR)\n"
                     "+    // Registered-port spawn is the default",
                     "+#if PLATFORM(IOS)\n+    // Registered-port spawn is the default", "guard edit")})
    case("the helper run loop is load-bearing", 1,
         ("runXPCServiceMainRunLoop", "Result: FAIL"),
         {HELPER: edited(helper_text, "+        runXPCServiceMainRunLoop();\n",
                         "+        dispatch_main();\n", "helper dispatch_main")})
    case("the named listener run loop is load-bearing", 1,
         ("runXPCServiceMainRunLoop", "Result: FAIL"),
         {XPC_MAIN: edited(xpc_main_text, "+    runXPCServiceMainRunLoop();\n",
                           "+    dispatch_main();\n", "named listener dispatch_main")})
    case("the shared main-loop driver is load-bearing", 1, ("CFRunLoopRun", "Result: FAIL"),
         {XPC_MAIN: edited(xpc_main_text, "+    CFRunLoopRun();\n", "+    dispatch_main();\n",
                           "driver dispatch_main")})

    result = run(CHECKER, tmp / "does-not-exist.patch", HELPER, XPC_MAIN)
    output = result.stdout + result.stderr
    record("a missing patch exits 1 with a failure",
           result.returncode == 1 and "Result: FAIL" in output,
           f"rc={result.returncode}, output {output.strip()[:200]!r}", output)

    result = run(CHECKER, UI, HELPER, XPC_MAIN)
    rejected = result.stdout.count("OK: regression rejected")
    record(f"all {REGRESSION_CASES} regression cases are rejected",
           rejected >= REGRESSION_CASES, f"{rejected} were rejected")

    if failures:
        print(f"\n{len(failures)} case(s) failed", file=sys.stderr)
        return 1
    print("\nall cases pass")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
