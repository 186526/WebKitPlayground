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
unrecognized selector on the device. Unlike the AllowedSPI.toml audit, nothing outside the
preprocessor interprets this macro: the compiler reads PlatformHave.h directly and the workflow
passes no -DHAVE_UI_GLASS_EFFECT, so the block is the only switch.

Usage:
  scripts/check-ui-glass-effect-gate.py --platform-have WebKit/Source/WTF/wtf/PlatformHave.h

  # exit 0: every case answers as iOS 26 asks, or the tree never defines the macro (SKIP)
  # exit 1: a case disagrees, the block cannot be read, or PlatformHave.h is missing

  scripts/check-ui-glass-effect-gate.py --needs-gate --platform-have ...

  # exit 0: the tree needs the patch
  # exit 1: the answer cannot be read
  # exit 3: nothing to do, so the workflow may skip the patch

A tree with no HAVE_UI_GLASS_EFFECT block prints SKIP and exits 0: that is the shape of the 18.3.1
tree, where the macro, WKPDFPageNumberIndicator.mm and the PDF page number indicator do not exist, so
the patch cannot apply.
"""
from __future__ import annotations

import argparse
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


def extract_block(header: Path) -> str | None:
    """Return the #if/#endif block that defines MACRO, or None when the header has no such macro.

    Anchored on the #define rather than on a fixed condition, so a ref that rewrites the condition,
    or a patch that rewords it, still yields the block the compiler would read. None is a legitimate
    answer: the 18.3.1 tree never defines this macro, which is why the patch cannot apply there and
    the workflow skips it.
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


def needs_gate(header: Path, clang: str) -> int:
    """Answer whether an unpatched ref needs the patch, for the workflow's precheck loop.

    The answer is read from the tree, never from a ref name, so a tag and a commit sha decide the
    same question the same way. Three codes, kept distinct on purpose: sharing one between "no gate
    needed" and "could not tell" would let the precheck loop read a parse failure as a legitimate
    skip and build for hours before the device aborts.
    """
    block = extract_block(header)
    if block is None:
        print(f"not needed: {header} never defines {MACRO}")
        return NOT_NEEDED
    with tempfile.TemporaryDirectory(prefix="ui-glass-effect-gate-") as tmp:
        work = Path(tmp)
        for label, defines, expected in CASES:
            if not any(defines.get(name) for name in GATED_PLATFORMS):
                continue
            if expected != "0":
                continue
            value, diagnostics = evaluate_block(block, defines, work, clang)
            if not value:
                print(f"cannot tell: {label} could not be evaluated ({diagnostics})")
                return CANNOT_TELL
            if value != "0":
                print(f"needed: {label} evaluates {MACRO} to {value}, expected 0")
                return NEEDED
    print("not needed: every iOS-family deployment-target case below 26.0 already answers 0")
    return NOT_NEEDED


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=f"Require {MACRO} to be off below iOS 26.0."
    )
    parser.add_argument("--platform-have", type=Path, required=True, help="PlatformHave.h")
    parser.add_argument(
        "--needs-gate",
        action="store_true",
        help="decide whether an unpatched tree needs the patch, for the workflow's precheck",
    )
    args = parser.parse_args(argv)

    if not args.platform_have.is_file():
        raise SystemExit(f"Error: {args.platform_have} not found")

    clang = find_clang()
    if args.needs_gate:
        return needs_gate(args.platform_have, clang)

    block = extract_block(args.platform_have)
    if block is None:
        print(f"SKIP: {args.platform_have} never defines {MACRO}, so there is no arm to select")
        print("\nResult: PASS (skipped)")
        return 0

    print(f"== {MACRO} block from {args.platform_have}")
    print(block.rstrip())

    with tempfile.TemporaryDirectory(prefix="ui-glass-effect-gate-") as tmp:
        failures, passes = compare_cases(block, clang, Path(tmp))
    for failure in failures:
        print(f"FAIL {failure}")
    for passed in passes:
        print(f"ok   {passed}")

    if failures:
        print(f"\nResult: FAIL ({len(failures)} finding(s))", file=sys.stderr)
        return 1
    print("\nResult: PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
