#!/usr/bin/env python3
"""Require HAVE(LIQUID_GLASS) to be off below iOS 26.0 and every scroll-pocket send to sit behind it.

Source/WTF/wtf/PlatformHave.h:1769-1776 in the 626 tree defines that macro for every Apple platform
with no deployment-target test. Two things then compile into a 16.1 build:

  * the scroll-pocket sends. WKWebView.mm:3766 sends -[UIScrollView
    _setPrefersSolidColorHardPocket:forEdge:], and WKScrollView.mm:626-751 implements -topEdgeEffect
    and -_setPocketColor:forEdge: by sending them to super. Measured 2026-12-13 on iPad14,4
    (Darwin 22.1.0, iOS 16.1): class UIScrollEdgeEffect does not exist, and sending
    -topEdgeEffect, -_setPocketColor:forEdge: or -_setPrefersSolidColorHardPocket:forEdge: to a
    freshly allocated UIScrollView each raises NSInvalidArgumentException and terminates the process,
    while the positive control -setBounces: succeeds in the same harness. The 626 tree's own
    WebKitLibraries/SDKDBs/iphoneos/UIKitCore.partial.sdkdb records "UIScrollEdgeEffect" and the
    "topEdgeEffect" getter with "introduced": "26", and the HAVE_LIQUID_GLASS block already keys its
    macOS arm on __MAC_OS_X_VERSION_MIN_REQUIRED >= 260000.
  * a WebKit-side SPI import the audit cannot account for. Source/WebKit/Configurations/AllowedSPI.toml:182
    allows _setPrefersSolidColorHardPocket:forEdge: with requires = ["HAVE_LIQUID_GLASS"]. Turning the
    macro off deactivates that entry: sdkdb.py:_add_allowlist (:395-400) stores the requirement as a
    condition_chain row, _materialize_active_conditions (:478-493) walks the chain and inserts the
    entry into active_cond only when every condition holds, and _query_allowed_imports (:520-539)
    joins allow.cond_id to active_cond and keeps a row only under HAVING allow_found > 0. So an entry
    whose macro is absent from the defines simply never reaches the unused-name report. The same
    mechanism means a send left compiled would still put a selref in the binary, and
    _query_missing_imports (:495-506) would then report it as an unrecognized selector: the gate has
    to remove the sends, not merely deactivate the allowlist entry.

The seam is the macro because that is where upstream states the platform answer, and because the
WKScrollView methods it guards are sent from seven other files. Gating the macro alone does not
compile, though: WKScrollView.h:58-66 declares _usesHardTopScrollEdgeEffect, _didChangeTopScrollEdgeEffectStyle,
_setInternalTopPocketColor: and the four _wk_*EdgeEffect methods inside #if HAVE(LIQUID_GLASS), while
these sends sit in code guarded only by ENABLE(CONTENT_INSET_BACKGROUND_FILL), which
PlatformEnableCocoa.h:1156-1161 defines unconditionally for iOS:

  WKWebView.mm:3494, :3503, :3508, :3765, :3766, :3774-3777
  WKWebViewIOS.mm:2358, :2381
  WKContentViewInteraction.mm:8722

patches/ios16-liquid-glass-deployment-gate.patch therefore gates the macro and those sends together,
and this script checks both: the #if block is evaluated once per platform and deployment target with
clang, and every matching source line is required to sit under a HAVE(LIQUID_GLASS) branch.

Usage:
  scripts/check-liquid-glass-gate.py \
    --platform-have WebKit/Source/WTF/wtf/PlatformHave.h \
    --source-root WebKit/Source

  # exit 0: every case answers as iOS 26 asks, every send is guarded, or the tree never defines the
  #         macro (SKIP)
  # exit 1: a case disagrees, a send is unguarded, the block cannot be read, or PlatformHave.h is
  #         missing

  scripts/check-liquid-glass-gate.py --needs-gate --platform-have ... --source-root ...

  # exit 0: the tree needs the patch
  # exit 1: the answer cannot be read
  # exit 3: nothing to do, so the workflow may skip the patch

A tree with no HAVE_LIQUID_GLASS block prints SKIP and exits 0: that is the shape of the 18.3.1 tree,
where the macro and its consumers do not exist and the patch cannot apply.
"""
from __future__ import annotations

import argparse
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

MACRO = "HAVE_LIQUID_GLASS"

# --needs-gate's three answers. NOT_NEEDED is distinct from 1 so that a parse failure cannot be
# mistaken for a skip.
NEEDED = 0
CANNOT_TELL = 1
NOT_NEEDED = 3

# (label, defines, expected value). Each entry carries exactly the WTF_PLATFORM_* macros
# PlatformLegacy.h defines for that platform, so no term is supplied that the real build would not
# supply. iOS 16.1 is the deployment target this build ships; 17.0, 18.4 and 25.x are the versions a
# reader might expect the feature to appear on, and the SDK database says it appears on none of them;
# 26.0 is where UIKitCore.partial.sdkdb records UIScrollEdgeEffect. The macOS arm already in the
# tree keys on 260000, so the same release number is used for every platform.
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
        "iOS 18.4",
        {
            "WTF_PLATFORM_IOS": "1",
            "WTF_PLATFORM_IOS_FAMILY": "1",
            "WTF_PLATFORM_COCOA": "1",
            "__IPHONE_OS_VERSION_MIN_REQUIRED": "180400",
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
        "macOS 15",
        {"WTF_PLATFORM_MAC": "1", "WTF_PLATFORM_COCOA": "1", "__MAC_OS_X_VERSION_MIN_REQUIRED": "150000"},
        "0",
    ),
    (
        "macOS 26",
        {"WTF_PLATFORM_MAC": "1", "WTF_PLATFORM_COCOA": "1", "__MAC_OS_X_VERSION_MIN_REQUIRED": "260000"},
        "1",
    ),
    (
        "visionOS 26.0",
        {
            "WTF_PLATFORM_VISION": "1",
            "WTF_PLATFORM_IOS_FAMILY": "1",
            "WTF_PLATFORM_COCOA": "1",
            "__VISION_OS_VERSION_MIN_REQUIRED": "260000",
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
        "0",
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
        "watchOS 25",
        {
            "WTF_PLATFORM_WATCHOS": "1",
            "WTF_PLATFORM_IOS_FAMILY": "1",
            "WTF_PLATFORM_COCOA": "1",
            "__WATCH_OS_VERSION_MIN_REQUIRED": "250000",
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
        "1",
    ),
)

PROLOGUE = """\
#define WTF_PLATFORM_GUARD_AGAINST_INDIRECT_INCLUSION 1
#define HAVE(x) (defined HAVE_##x && HAVE_##x)
#define PLATFORM(x) (defined WTF_PLATFORM_##x && WTF_PLATFORM_##x)
"""

# Source files that send a WKScrollView method the macro guards, relative to --source-root, and the
# tokens that identify such a send. A tree that never defines the macro has none of these lines; the
# scan is then empty and the tree passes.
SEND_SOURCES: tuple[tuple[str, tuple[str, ...]], ...] = (
    (
        "WebKit/UIProcess/API/Cocoa/WKWebView.mm",
        (
            "_usesHardTopScrollEdgeEffect",
            "_setInternalTopPocketColor:",
            "_setPrefersSolidColorHardPocket:useSolidColor",
            "_wk_topEdgeEffect",
            "_wk_leftEdgeEffect",
            "_wk_rightEdgeEffect",
            "_wk_bottomEdgeEffect",
        ),
    ),
    ("WebKit/UIProcess/API/ios/WKWebViewIOS.mm", ("_usesHardTopScrollEdgeEffect",)),
    ("WebKit/UIProcess/ios/WKContentViewInteraction.mm", ("_usesHardTopScrollEdgeEffect",)),
    ("WebKit/UIProcess/ios/forms/WKFormAccessoryView.mm", ("isLiquidGlassEnabled()",)),
    (
        "WebKit/Shared/Cocoa/WebPreferencesDefaultValuesCocoa.mm",
        ("return isLiquidGlassEnabled();",),
    ),
    ("WebKit/UIProcess/Cocoa/WebProcessPoolCocoa.mm", ("isLiquidGlassEnabled()",)),
    ("WebKit/UIProcess/ios/forms/WKFormSelectPicker.mm", ("isLiquidGlassEnabled()",)),
    ("WebKit/UIProcess/ios/forms/WKFormSelectPopover.mm", ("isLiquidGlassEnabled()",)),
    ("WebKit/UIProcess/mac/WebDataListSuggestionsDropdownMac.mm", ("isLiquidGlassEnabled()",)),
    ("WebKit/WebProcess/cocoa/WebProcessCocoa.mm", ("setLiquidGlassEnabled(",)),
)

CONDITIONAL = re.compile(r"^\s*#\s*(if|ifdef|ifndef|elif|else|endif)\b(.*)$")
# The macro may be spelled HAVE(LIQUID_GLASS) or HAVE_LIQUID_GLASS; Platform.h expands the first to
# the second, and a patch is free to write either inside an #if or an #elif arm.
GUARD = re.compile(r"HAVE\s*\(\s*" + MACRO.removeprefix("HAVE_") + r"\s*\)|\b" + MACRO + r"\b")
# The macro can be turned off in more than one syntax, and every one of them opens the arm where the
# macro is 0 — the arm that compiles the sends on a 16.1 target — so every one must stop the branch
# from fencing. The forms are a leading negation with the argument bare (`!HAVE_LIQUID_GLASS`), with
# the argument parenthesised (`!(HAVE(LIQUID_GLASS))`), or behind `defined`
# (`!defined(HAVE_LIQUID_GLASS)`, `!defined HAVE_LIQUID_GLASS`), and a comparison against zero in
# either order (`HAVE(LIQUID_GLASS) == 0`, `0 == HAVE(LIQUID_GLASS)`). The bare HAVE_LIQUID_GLASS
# spelling is covered by the same feature group because GUARD accepts it. Only the first term is
# read: a later `|| !HAVE(...)` widens a positive arm instead of turning it off.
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


def fences(branch: str) -> bool:
    """Return True when `branch` is an arm in which the macro can be 1.

    `#ifndef HAVE_LIQUID_GLASS` is the canonical off arm, so it never fences either.
    """
    if branch.startswith("#ifndef"):
        return False
    return GUARD.search(branch) is not None and NEGATED_GUARD.match(branch) is None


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


def unguarded_sends(source_root: Path) -> list[str]:
    """Return each line that consumes a macro-guarded symbol without sitting under HAVE(LIQUID_GLASS).

    The walk tracks the condition of the branch each line sits in, not merely the outer #if, so a
    send placed in an `#elif HAVE(LIQUID_GLASS)` arm counts as guarded and one placed in the
    `#if PLATFORM(MAC)` arm it replaces does not match a send token anyway. A branch that opens by
    negating the macro is the arm where it is off, so it does not fence; without that check a send
    under `#if !HAVE(LIQUID_GLASS)` would pass as guarded.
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


def missing_consumers(source_root: Path) -> list[str]:
    """Return every SEND_SOURCES file that does not exist under `source_root`.

    The 18.3.1 tree has none of these files and no macro, so an absent file is expected there and the
    caller only notes it. A tree that still defines the macro and has lost one of the files cannot be
    checked there at all, so the caller names it instead of letting its tokens leave coverage.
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


def needs_gate(header: Path, source_root: Path | None, clang: str) -> int:
    """Answer whether an unpatched ref needs the patch, for the workflow's precheck loop.

    The answer is read from the tree, never from a ref name, so a tag and a commit sha decide the
    same question the same way. Three codes, kept distinct on purpose: sharing one between "no gate
    needed" and "could not tell" would let the precheck loop read a parse failure as a legitimate
    skip and build for hours before the device aborts.
    """
    block = extract_block(header)
    macro_failures: list[str] = []
    if block is not None:
        with tempfile.TemporaryDirectory(prefix="liquid-glass-gate-") as tmp:
            macro_failures, _ = compare_cases(block, clang, Path(tmp))
    send_findings: list[str] = []
    missing: list[str] = []
    if source_root is not None:
        send_findings = unguarded_sends(source_root)
        missing = missing_consumers(source_root)
    # Both groups are reported before the answer is returned: a ref that fails both is the shape
    # that reaches the build, and stopping at the macro would hide the call sites the caller has to
    # fix in the same pass.
    for failure in macro_failures:
        print(f"needed: {failure}")
    for finding in send_findings:
        print(f"needed: unguarded HAVE(LIQUID_GLASS) consumer at {finding}")
    if macro_failures or send_findings:
        return NEEDED
    if block is not None and missing:
        # The header still opens the surface, so a lost consumer file could hide a send the patch has
        # to guard. Neither answer is known, and guessing "not needed" would skip the patch.
        for relative in missing:
            print(f"cannot tell: {relative} is not under {source_root}, so its "
                  f"HAVE(LIQUID_GLASS) consumers cannot be checked")
        return CANNOT_TELL
    if block is None:
        print(f"not needed: {header} never defines {MACRO}")
    else:
        print("not needed: every deployment-target case already answers the way iOS 26 asks")
    if source_root is not None:
        for relative in missing:
            print(f"note: {relative} is not under {source_root}, and {MACRO} is never defined, so "
                  f"there is no consumer to check there")
        if len(missing) == len(SEND_SOURCES):
            print(f"not needed: no listed consumer file exists under {source_root}")
        elif missing:
            print(f"not needed: only {len(SEND_SOURCES) - len(missing)} of the {len(SEND_SOURCES)} "
                  f"listed consumer files were read under {source_root}")
        else:
            print("not needed: every guarded send already sits behind HAVE(LIQUID_GLASS)")
    return NOT_NEEDED


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            f"Require {MACRO} to be off below iOS 26.0 and every scroll-pocket send to sit behind it."
        )
    )
    parser.add_argument("--platform-have", type=Path, required=True, help="PlatformHave.h")
    parser.add_argument(
        "--source-root",
        type=Path,
        help="WebKit/Source, to check that the guarded sends sit behind the macro",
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
        return needs_gate(args.platform_have, args.source_root, clang)

    findings = unguarded_sends(args.source_root) if args.source_root is not None else []
    missing = missing_consumers(args.source_root) if args.source_root is not None else []
    block = extract_block(args.platform_have)
    if block is None:
        print(f"SKIP: {args.platform_have} never defines {MACRO}, so there is no arm to select")
        for relative in missing:
            print(f"note: {relative} is not under {args.source_root}, and {MACRO} is never defined, "
                  f"so there is no consumer to check there")
        if findings:
            print("FAIL: a scroll-pocket send exists in a tree that never defines the macro:")
            for finding in findings:
                print(f"  {finding}")
            print("\nResult: FAIL", file=sys.stderr)
            return 1
        print("\nResult: PASS (skipped)")
        return 0

    print(f"== {MACRO} block from {args.platform_have}")
    print(block.rstrip())

    failures: list[str] = []
    with tempfile.TemporaryDirectory(prefix="liquid-glass-gate-") as tmp:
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
            failures.append(f"{relative}: not found under {args.source_root}, so its {MACRO} "
                            f"consumers are not checked")
            print(f"FAIL {relative}: not found under {args.source_root}, so its {MACRO} "
                  f"consumers are not checked")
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
