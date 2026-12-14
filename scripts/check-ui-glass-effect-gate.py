#!/usr/bin/env python3
"""Require HAVE(UI_GLASS_EFFECT) to be off below iOS 26.0.

Source/WTF/wtf/PlatformHave.h:1740-1744 in the 626 tree defines that macro for PLATFORM(IOS),
PLATFORM(MACCATALYST) and PLATFORM(APPLETV) with no deployment-target test, so a 16.1 build compiles
both of the tree's only two consumers, in Source/WebKit/UIProcess/PDF/WKPDFPageNumberIndicator.mm:

  :68  #if HAVE(UI_GLASS_EFFECT)
  :69      bool shouldUseBlurEffectForBackdrop = PAL::currentUserInterfaceIdiomIsVision();
  :70  #else
  :71      bool shouldUseBlurEffectForBackdrop = true;
  :72  #endif
  :79  #if HAVE(UI_GLASS_EFFECT)
  :80      buttonConfiguration = [UIButtonConfiguration glassButtonConfiguration];
  :81  #endif

The :79 block is the crash. On iOS currentUserInterfaceIdiomIsVision() is false (the definition at
Source/WebCore/PAL/pal/system/ios/UserInterfaceIdiom.mm:69 asks
UIDevice.currentDevice.userInterfaceIdiom == UIUserInterfaceIdiomVision), so the `if` at :75 takes the
`else` at :78 and :80 is the only configuration the button ever gets. Measured 2026-12-13 on iPad14,4
(Darwin 22.1.0, iOS 16.1) with /var/jb/usr/bin/python3 and ctypes against
/usr/lib/libobjc.A.dylib:

  class_getClassMethod(UIButtonConfiguration, glassButtonConfiguration)  null
  class_getClassMethod(UIButtonConfiguration, plainButtonConfiguration)  non-null (positive control)

so the 16.1 device raises +[UIButtonConfiguration glassButtonConfiguration]: unrecognized selector.
The 626 tree's own WebKitLibraries/SDKDBs/iphoneos/UIKitCore.partial.sdkdb records the selector twice,
at :8054 and :28678, both as {"access": "public", "introduced": "26", "name":
"glassButtonConfiguration"}, which is where the 26.0 threshold comes from. The HAVE_LIQUID_GLASS block
at PlatformHave.h:1769-1775 already keys its macOS arm on __MAC_OS_X_VERSION_MIN_REQUIRED >= 260000
for the same UIKit release, and HAVE_WEBTRANSPORT at :1992-1996 is the tree's own spelling of the
iOS-family arm: ((PLATFORM(IOS) || PLATFORM(MACCATALYST)) && __IPHONE_OS_VERSION_MIN_REQUIRED >=
260000).

The seam is the macro, not the two send sites, because both consumers already spell a fallback for the
macro-off case and neither needs an edit: the :68 block's #else sets shouldUseBlurEffectForBackdrop to
true, which takes the plainButtonConfiguration path at :76, and the :79 block's #endif leaves the
buttonConfiguration RetainPtr at whatever :76 assigned, so with the macro off every arm of the `if` at
:75 has already written a configuration. There is no third consumer anywhere else in the tree
(grep -rn UI_GLASS_EFFECT Source/ returns the two preprocessor lines above and no other file), and
there is no AllowedSPI entry for glassButtonConfiguration in any Configurations directory, so gating
the macro cannot leave an allowlist entry the SPI audit would report as unused.

This script evaluates that #if block with clang's preprocessor once per platform and deployment
target, the way check-advanced-privacy-protections-gate.py and check-liquid-glass-gate.py do, so a ref
that rewrites the block, or a patch that stops applying, fails here in seconds instead of as an
unrecognized selector on the device. With --source-root it also requires every glass-button send to
sit in a branch where the macro can be 1. Unlike the AllowedSPI.toml audit, nothing outside the
preprocessor interprets this macro: the compiler reads PlatformHave.h directly and the workflow
passes no -DHAVE_UI_GLASS_EFFECT, so the block is the only switch.

Usage:
  scripts/check-ui-glass-effect-gate.py \
    --platform-have WebKit/Source/WTF/wtf/PlatformHave.h \
    --source-root WebKit/Source

  # exit 0: every case answers as iOS 26 asks, every glass-button send sits behind the macro, or
  #         the tree never defines the macro (SKIP)
  # exit 1: a case disagrees, a send is unguarded, the block cannot be read, or PlatformHave.h is
  #         missing

  scripts/check-ui-glass-effect-gate.py --needs-gate --platform-have ... --source-root ...

  # exit 0: the tree needs the patch
  # exit 1: the answer cannot be read
  # exit 3: nothing to do, so the workflow may skip the patch

A tree with no HAVE_UI_GLASS_EFFECT block prints SKIP and exits 0: that is the shape of the 18.3.1
tree, where the macro, WKPDFPageNumberIndicator.mm and the PDF page number indicator do not exist, so
the patch cannot apply.
"""
from __future__ import annotations

import argparse
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

MACRO = "HAVE_UI_GLASS_EFFECT"

# --needs-gate's three answers. NOT_NEEDED is distinct from 1 so that a parse failure cannot be
# mistaken for a skip.
NEEDED = 0
CANNOT_TELL = 1
NOT_NEEDED = 3

# (label, defines, expected value). Each entry carries exactly the WTF_PLATFORM_* macros
# PlatformLegacy.h defines for that platform, so no term is supplied that the real build would not
# supply. The 626 tree keys the macro on three platforms, so each of them gets a below-26 and an
# at-26 case; 16.1 is the deployment target this build ships, and 25.0 is the release immediately
# before the SDK database records glassButtonConfiguration, so an off-by-one on the threshold shows up
# as a failing 25.0 case rather than as a device crash. 17.0 is in the table because the sibling
# missions on this tree are 17.0 gates and a reader may expect the same release here; the SDK database
# says this selector is not on it.
CASES: tuple[tuple[str, dict[str, str], str], ...] = (
    (
        "iOS 16.1",
        {
            "WTF_PLATFORM_IOS": "1",
            "WTF_PLATFORM_IOS_FAMILY": "1",
            "WTF_PLATFORM_COCOA": "1",
            "__IPHONE_OS_VERSION_MIN_REQUIRED": "160100",
        },
        "0",
    ),
    (
        "iOS 17.0",
        {
            "WTF_PLATFORM_IOS": "1",
            "WTF_PLATFORM_IOS_FAMILY": "1",
            "WTF_PLATFORM_COCOA": "1",
            "__IPHONE_OS_VERSION_MIN_REQUIRED": "170000",
        },
        "0",
    ),
    (
        "iOS 25.0",
        {
            "WTF_PLATFORM_IOS": "1",
            "WTF_PLATFORM_IOS_FAMILY": "1",
            "WTF_PLATFORM_COCOA": "1",
            "__IPHONE_OS_VERSION_MIN_REQUIRED": "250000",
        },
        "0",
    ),
    (
        "iOS 26.0",
        {
            "WTF_PLATFORM_IOS": "1",
            "WTF_PLATFORM_IOS_FAMILY": "1",
            "WTF_PLATFORM_COCOA": "1",
            "__IPHONE_OS_VERSION_MIN_REQUIRED": "260000",
        },
        "1",
    ),
    (
        "macCatalyst 16.1",
        {
            "WTF_PLATFORM_MACCATALYST": "1",
            "WTF_PLATFORM_IOS_FAMILY": "1",
            "WTF_PLATFORM_COCOA": "1",
            "__IPHONE_OS_VERSION_MIN_REQUIRED": "160100",
        },
        "0",
    ),
    (
        "macCatalyst 25.0",
        {
            "WTF_PLATFORM_MACCATALYST": "1",
            "WTF_PLATFORM_IOS_FAMILY": "1",
            "WTF_PLATFORM_COCOA": "1",
            "__IPHONE_OS_VERSION_MIN_REQUIRED": "250000",
        },
        "0",
    ),
    (
        "macCatalyst 26.0",
        {
            "WTF_PLATFORM_MACCATALYST": "1",
            "WTF_PLATFORM_IOS_FAMILY": "1",
            "WTF_PLATFORM_COCOA": "1",
            "__IPHONE_OS_VERSION_MIN_REQUIRED": "260000",
        },
        "1",
    ),
    (
        "tvOS 25",
        {
            "WTF_PLATFORM_APPLETV": "1",
            "WTF_PLATFORM_IOS_FAMILY": "1",
            "WTF_PLATFORM_COCOA": "1",
            "__TV_OS_VERSION_MIN_REQUIRED": "250000",
        },
        "1",
    ),
    (
        "tvOS 26",
        {
            "WTF_PLATFORM_APPLETV": "1",
            "WTF_PLATFORM_IOS_FAMILY": "1",
            "WTF_PLATFORM_COCOA": "1",
            "__TV_OS_VERSION_MIN_REQUIRED": "260000",
        },
        "1",
    ),
    (
        "macOS 15",
        {
            "WTF_PLATFORM_MAC": "1",
            "WTF_PLATFORM_COCOA": "1",
            "__MAC_OS_X_VERSION_MIN_REQUIRED": "150000",
        },
        "0",
    ),
    (
        "macOS 26",
        {
            "WTF_PLATFORM_MAC": "1",
            "WTF_PLATFORM_COCOA": "1",
            "__MAC_OS_X_VERSION_MIN_REQUIRED": "260000",
        },
        "0",
    ),
    (
        "watchOS 26",
        {
            "WTF_PLATFORM_WATCHOS": "1",
            "WTF_PLATFORM_IOS_FAMILY": "1",
            "WTF_PLATFORM_COCOA": "1",
            "__WATCH_OS_VERSION_MIN_REQUIRED": "260000",
        },
        "0",
    ),
    (
        "visionOS 26.0",
        {
            "WTF_PLATFORM_VISION": "1",
            "WTF_PLATFORM_IOS_FAMILY": "1",
            "WTF_PLATFORM_COCOA": "1",
            "__VISION_OS_VERSION_MIN_REQUIRED": "260000",
        },
        "0",
    ),
)

# The platforms the 626 block names. A ref whose macro is already platform-independent (macOS,
# watchOS, visionOS) answers 0 for every case and never needs the patch, which is why --needs-gate
# only reads the cases of the three arms the block is about. tvOS stays at 1 at every version: the
# patch leaves PLATFORM(APPLETV) unconditional, so tvOS does not witness the deployment-target test.
GATED_PLATFORMS = ("WTF_PLATFORM_IOS", "WTF_PLATFORM_MACCATALYST", "WTF_PLATFORM_APPLETV")

PROLOGUE = """\
#define WTF_PLATFORM_GUARD_AGAINST_INDIRECT_INCLUSION 1
#define HAVE(x) (defined HAVE_##x && HAVE_##x)
#define PLATFORM(x) (defined WTF_PLATFORM_##x && WTF_PLATFORM_##x)
"""

# The one file that consumes the macro, relative to --source-root, and the tokens that mark a line as
# a consumer. The patch does not touch this file: both uses already sit inside #if HAVE(UI_GLASS_EFFECT)
# and both spell a working fallback when the macro is 0. The scan exists so a future edit that moves a
# use out of the guard, or writes it into the inverted arm, fails here instead of on a 16.1 device.
SEND_SOURCES: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("WebKit/UIProcess/PDF/WKPDFPageNumberIndicator.mm", ("glassButtonConfiguration",)),
)

CONDITIONAL = re.compile(r"^\s*#\s*(if|ifdef|ifndef|elif|else|endif)\b(.*)$")
# The macro may be spelled HAVE(UI_GLASS_EFFECT) or HAVE_UI_GLASS_EFFECT; Platform.h expands the first
# to the second, and a patch is free to write either inside an #if or an #elif arm.
GUARD = re.compile(r"HAVE\s*\(\s*" + MACRO.removeprefix("HAVE_") + r"\s*\)|\b" + MACRO + r"\b")
# The macro can be turned off in more than one syntax, and every one of them opens the arm where the
# macro is 0 — the arm that compiles the send on a 16.1 target — so every one must stop the branch
# from fencing. The forms are a leading negation with the argument bare (`!HAVE_UI_GLASS_EFFECT`),
# with the argument parenthesised (`!(HAVE(UI_GLASS_EFFECT))`), or behind `defined`
# (`!defined(HAVE_UI_GLASS_EFFECT)`, `!defined HAVE_UI_GLASS_EFFECT`), and a comparison against zero
# in either order (`HAVE(UI_GLASS_EFFECT) == 0`, `0 == HAVE(UI_GLASS_EFFECT)`). Padding parentheses
# around the negation cover `(!HAVE(UI_GLASS_EFFECT))`. The bare HAVE_UI_GLASS_EFFECT spelling is
# covered by the same feature group because GUARD accepts it. Only the first term is read: a later
# `|| !HAVE(...)` widens a positive arm instead of turning it off.
_FEATURE = "(?:" + GUARD.pattern + ")"
NEGATED_GUARD = re.compile(
    r"^#(?:if|elif)\b\s*\(*\s*(?:"
    r"!\s*\(*\s*(?:defined\s*\(?\s*"
    + MACRO
    + r"\b|"
    + _FEATURE
    + r")\s*\)*"
    r"|"
    + _FEATURE
    + r"\s*==\s*0\b"
    r"|0\s*==\s*"
    + _FEATURE
    + r")"
)


def find_clang() -> str:
    """Resolve clang, preferring Xcode's copy on macOS."""
    if shutil.which("xcrun"):
        found = subprocess.run(
            ["xcrun", "--find", "clang"], capture_output=True, text=True, check=False
        )
        candidate = found.stdout.strip()
        if found.returncode == 0 and candidate:
            return candidate
    resolved = shutil.which("clang")
    if not resolved:
        raise SystemExit("Error: clang not found in PATH")
    return resolved


def if_condition(lines: list[str], start: int) -> str:
    """Fold the #if at `start` and its backslash continuations into one line."""
    parts: list[str] = []
    for line in lines[start:]:
        stripped = line.strip()
        if stripped.endswith("\\"):
            parts.append(stripped[:-1])
            continue
        parts.append(stripped)
        break
    return " ".join(parts)


def require_not_defined_guard(condition: str, header: Path) -> None:
    """Fail unless the block's condition keeps the "only define when not already defined" guard.

    Without this assertion a header that gates the macro correctly on deployment target but drops
    `!defined(...)` still passes: every case below evaluates as intended, yet a `-D` on the command
    line or an earlier defining block would win. The 626 block and the patch both keep the guard, so
    the checker has to see it. `#ifndef MACRO` is the same guard written the other way.
    """
    if f"!defined({MACRO})" in condition or f"#ifndef {MACRO}" in condition:
        return
    raise SystemExit(
        f"Error: the #if block around {MACRO} in {header} no longer carries the "
        f"!defined({MACRO}) guard: {condition}"
    )


def extract_block(header: Path) -> str | None:
    """Return the #if/#endif block that defines MACRO, or None when the header has no such macro.

    Anchored on the #define rather than on a fixed condition, so a ref that rewrites the condition,
    or a patch that rewords it, still yields the block the compiler would read. None is a legitimate
    answer: the 18.3.1 tree never defines this macro, which is why the patch cannot apply there and
    the workflow skips it.

    A block that exists but whose condition dropped `!defined(MACRO)` is a failure, not a skip: the
    macro would then be defined on any tree that already set it, including the deployment targets
    this gate is meant to keep it off.
    """
    lines = header.read_text(encoding="utf-8").splitlines()
    defines = [n for n, line in enumerate(lines) if line.strip().startswith(f"#define {MACRO} ")]
    if not defines:
        return None
    define = defines[0]
    start = define
    while start >= 0 and not lines[start].lstrip().startswith("#if"):
        start -= 1
    end = define
    while end < len(lines) and not lines[end].lstrip().startswith("#endif"):
        end += 1
    if start < 0 or end >= len(lines):
        raise SystemExit(f"Error: could not find the #if/#endif block around {MACRO} in {header}")
    condition = re.sub(r"/\*.*?\*/|//.*$", " ", if_condition(lines, start))
    require_not_defined_guard(condition, header)
    return "\n".join(lines[start : end + 1]) + "\n"


def evaluate_block(block: str, defines: dict[str, str], work: Path, clang: str) -> tuple[str, str]:
    """Preprocess the block under `defines` and return the macro's value and clang's diagnostics."""
    source = work / "probe.cpp"
    # The #define line is kept and a marker is emitted after it, so the marker only exists when the
    # block's own condition held. A trailing #ifndef writes 0 for the other arm.
    source.write_text(
        PROLOGUE
        + block.replace(f"#define {MACRO} 1", f"#define {MACRO} 1\nH1_VALUE 1", 1)
        + f"#ifndef {MACRO}\nH1_VALUE 0\n#endif\n",
        encoding="utf-8",
    )
    args = [clang, "-E", "-P", "-x", "c++", str(source)]
    args += [f"-D{name}={value}" for name, value in defines.items()]
    result = subprocess.run(args, capture_output=True, text=True, check=False)
    if result.returncode != 0:
        return "", result.stderr.strip() or f"clang exited {result.returncode}"
    for line in result.stdout.splitlines():
        if line.startswith("H1_VALUE "):
            return line.split()[1], result.stderr.strip()
    return "", "clang produced no H1_VALUE line"


def fences(branch: str) -> bool:
    """Return True when `branch` is an arm in which the macro can be 1.

    `#ifndef HAVE_UI_GLASS_EFFECT` is the canonical off arm, so it never fences either.
    """
    if branch.startswith("#ifndef"):
        return False
    return GUARD.search(branch) is not None and NEGATED_GUARD.match(branch) is None


def unguarded_sends(source_root: Path) -> list[str]:
    """Return each line that sends a macro-guarded selector without sitting under HAVE(UI_GLASS_EFFECT).

    The walk tracks the condition of the branch each line sits in, not merely the outer #if, so a send
    placed in an `#elif HAVE(UI_GLASS_EFFECT)` arm counts as guarded and one in the `#else` arm does
    not. A branch that opens by negating the macro is the arm where it is off, so it does not fence;
    without that check a send under `#if !HAVE(UI_GLASS_EFFECT)` would pass as guarded while being
    compiled exactly on the targets this gate exists to protect.
    """
    findings: list[str] = []
    for relative, tokens in SEND_SOURCES:
        path = source_root / relative
        if not path.is_file():
            continue
        branches: list[str] = []
        for number, line in enumerate(path.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
            conditional = CONDITIONAL.match(line)
            if conditional:
                kind, rest = conditional.group(1), conditional.group(2).strip()
                if kind in ("if", "ifdef", "ifndef"):
                    branches.append(f"#{kind} {rest}")
                elif kind == "elif":
                    if branches:
                        branches[-1] = f"#elif {rest}"
                elif kind == "else":
                    if branches:
                        branches[-1] = "#else"
                elif branches:
                    branches.pop()
                continue
            if not any(token in line for token in tokens):
                continue
            if not any(fences(branch) for branch in branches):
                findings.append(f"{relative}:{number}: {line.strip()}")
    return findings


def missing_sends(source_root: Path) -> list[str]:
    """Return every SEND_SOURCES file that does not exist under `source_root`.

    The 18.3.1 tree has no consumer file and no macro, so an absent file is expected there and the
    caller only notes it. A tree that still defines the macro and has lost the file cannot be checked
    at all, so the caller reports each name here instead of reading an empty scan as "all guarded".
    """
    return [relative for relative, _ in SEND_SOURCES if not (source_root / relative).is_file()]


def compare_cases(block: str, clang: str, work: Path) -> tuple[list[str], list[str]]:
    """Return (failures, passes) for every case, comparing the block's value with the table."""
    failures: list[str] = []
    passes: list[str] = []
    for label, defines, expected in CASES:
        value, diagnostics = evaluate_block(block, defines, work, clang)
        if not value:
            failures.append(f"{label}: could not evaluate the block ({diagnostics})")
        elif value != expected:
            failures.append(f"{label}: {MACRO} is {value}, expected {expected}")
        else:
            passes.append(f"{label}: {MACRO} is {value}")
    return failures, passes


def needs_gate(header: Path, clang: str, source_root: Path | None = None) -> int:
    """Answer whether an unpatched ref needs the patch, for the workflow's precheck loop.

    The answer is read from the tree, never from a ref name, so a tag and a commit sha decide the
    same question the same way. Three codes, kept distinct on purpose: sharing one between "no gate
    needed" and "could not tell" would let the precheck loop read a parse failure as a legitimate
    skip and build for hours before the device aborts.
    """
    block = extract_block(header)
    read_failure: str | None = None
    wrong_value: str | None = None
    if block is not None:
        with tempfile.TemporaryDirectory(prefix="ui-glass-effect-gate-") as tmp:
            work = Path(tmp)
            for label, defines, expected in CASES:
                if not any(defines.get(name) for name in GATED_PLATFORMS):
                    continue
                if expected != "0":
                    continue
                value, diagnostics = evaluate_block(block, defines, work, clang)
                if not value:
                    read_failure = f"{label} could not be evaluated ({diagnostics})"
                    break
                if value != "0":
                    wrong_value = f"{label} evaluates {MACRO} to {value}, expected 0"
                    break
    send_findings = unguarded_sends(source_root) if source_root is not None else []
    missing = missing_sends(source_root) if source_root is not None else []
    # Both groups are reported before the answer is returned: a ref that fails both is the shape
    # that reaches the build, and stopping at the macro would hide the call sites the caller has to
    # fix in the same pass.
    for finding in send_findings:
        print(f"needed: unguarded glass-button send at {finding}")
    if read_failure is not None:
        print(f"cannot tell: {read_failure}")
        return CANNOT_TELL
    if wrong_value is not None:
        print(f"needed: {wrong_value}")
        return NEEDED
    if send_findings:
        return NEEDED
    if block is not None and missing:
        # The header still opens the surface, so a lost consumer file could hide a send the patch
        # has to guard. Neither answer is known, and guessing "not needed" would skip the patch.
        for relative in missing:
            print(f"cannot tell: {relative} is not under {source_root}, so its glass-button send "
                  f"cannot be checked")
        return CANNOT_TELL
    if block is None:
        print(f"not needed: {header} never defines {MACRO}")
    else:
        print("not needed: every iOS-family deployment-target case below 26.0 already answers 0")
    if source_root is not None:
        for relative in missing:
            print(f"note: {relative} is not under {source_root}, and {MACRO} is never defined, so "
                  f"there is no send to check there")
        if len(missing) == len(SEND_SOURCES):
            print(f"not needed: no listed consumer file exists under {source_root}")
        elif missing:
            print(f"not needed: only {len(SEND_SOURCES) - len(missing)} of the {len(SEND_SOURCES)} "
                  f"listed consumer files were read under {source_root}")
        else:
            print(f"not needed: every glass-button send under {source_root} already sits behind {MACRO}")
    return NOT_NEEDED


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=f"Require {MACRO} to be off below iOS 26.0."
    )
    parser.add_argument("--platform-have", type=Path, required=True, help="PlatformHave.h")
    parser.add_argument(
        "--source-root",
        type=Path,
        help="WebKit/Source, to check that every glass-button send sits behind the macro",
    )
    parser.add_argument(
        "--needs-gate",
        action="store_true",
        help="decide whether an unpatched tree needs the patch, for the workflow's precheck",
    )
    args = parser.parse_args(argv)

    if not args.platform_have.is_file():
        raise SystemExit(f"Error: {args.platform_have} not found")
    if args.source_root is not None and not args.source_root.is_dir():
        raise SystemExit(f"Error: {args.source_root} not found")

    clang = find_clang()
    if args.needs_gate:
        return needs_gate(args.platform_have, clang, args.source_root)

    findings = unguarded_sends(args.source_root) if args.source_root is not None else []
    missing = missing_sends(args.source_root) if args.source_root is not None else []
    block = extract_block(args.platform_have)
    if block is None:
        print(f"SKIP: {args.platform_have} never defines {MACRO}, so there is no arm to select")
        for relative in missing:
            print(f"note: {relative} is not under {args.source_root}, and {MACRO} is never defined, "
                  f"so there is no send to check there")
        if findings:
            print("FAIL: a glass-button send exists in a tree that never defines the macro:")
            for finding in findings:
                print(f"  {finding}")
            print("\nResult: FAIL", file=sys.stderr)
            return 1
        print("\nResult: PASS (skipped)")
        return 0

    print(f"== {MACRO} block from {args.platform_have}")
    print(block.rstrip())

    failures: list[str] = []
    with tempfile.TemporaryDirectory(prefix="ui-glass-effect-gate-") as tmp:
        case_failures, passes = compare_cases(block, clang, Path(tmp))
    failures.extend(case_failures)
    for failure in case_failures:
        print(f"FAIL {failure}")
    for passed in passes:
        print(f"ok   {passed}")

    if args.source_root is not None:
        print(f"== {MACRO} consumers under {args.source_root}")
        for finding in findings:
            failures.append(f"unguarded {MACRO} consumer at {finding}")
            print(f"FAIL unguarded {MACRO} consumer at {finding}")
        for relative in missing:
            failures.append(f"{relative}: not found under {args.source_root}, so its consumer lines "
                            f"are not checked")
            print(f"FAIL {relative}: not found under {args.source_root}, so its consumer lines "
                  f"are not checked")
        if not findings and not missing:
            print(f"ok   every consumer sits behind {MACRO}")
        elif not findings and len(missing) == len(SEND_SOURCES):
            print(f"FAIL no listed consumer file exists under {args.source_root}")

    if failures:
        print(f"\nResult: FAIL ({len(failures)} finding(s))", file=sys.stderr)
        return 1
    print("\nResult: PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
