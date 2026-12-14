#!/usr/bin/env python3
"""Require three CoreGraphics, CoreText and IOSurface switches to be off below their own version.

Source/WTF/wtf/PlatformHave.h in the 626 tree opens each of these macros for every Cocoa port with
no deployment-target test:

  :390  #if PLATFORM(COCOA) && !PLATFORM(WATCHOS)    HAVE_IOSURFACE_ALPHA_CHANNEL_MODE
  :1372 #if PLATFORM(COCOA)                           HAVE_CTFONTMANAGER_CREATEMEMORYSAFEFONTDESCRIPTORFROMDATA
  :1695 #if !defined(...) && PLATFORM(COCOA)          HAVE_CG_PATH_CONTINUOUS_ROUNDED_RECT

Measured 2026-12-13 on iPad14,4 (Darwin 22.1.0, iOS 16.1) with one probe run: each of
CGPathAddContinuousRoundedRect, CTFontManagerCreateMemorySafeFontDescriptorFromData and the three
kIOSurfaceAlphaChannelMode constants is absent from the framework it would be imported from, while
the positive controls in the same run, CGPathAddRoundedRect, CTFontManagerCreateFontDescriptorFromData
and kIOSurfacePixelFormat, are present. The 16.2 SDK agrees: CoreGraphics.tbd exports
_CGPathAddRoundedRect and not _CGPathAddContinuousRoundedRect, IOSurface.tbd exports
_kIOSurfacePixelFormat and none of the three kIOSurfaceAlphaChannelMode names, and CoreText.tbd
exports neither spelling. WebKitLibraries/SDKs carries the private pairing
_FPFontCreateMemorySafeFontsFromData only from iphoneos26.0-additions.

The three macros have different upstream answers, so they carry different thresholds:

  HAVE_CG_PATH_CONTINUOUS_ROUNDED_RECT  upstream 52716b6f551e (bug 288127) states iOS and
                                        macCatalyst 18.0, macOS 15, visionOS 2, watchOS 11, tvOS 18.
  HAVE_CTFONTMANAGER_CREATEMEMORYSAFEFONTDESCRIPTORFROMDATA
                                        no upstream commit records the version. The SDK additions
                                        place it after 18.0 and no later than 26.0, so 26.0 is the
                                        earliest version this tree can evidence.
  HAVE_IOSURFACE_ALPHA_CHANNEL_MODE     upstream 3e12766ced21 added the macro together with the
                                        three extern declarations and no version test, so no commit
                                        records the version; 26.0, for the same reason.

Turning a macro off is safe for the code that consumes it, and this script proves that rather than
assuming it: every reference to one of the symbols has to sit in an arm where the macro is 1. In the
626 tree each reference already does, because upstream added the guard with the symbol:

  WebCore/PAL/pal/spi/cg/CoreGraphicsSPI.h:512
  WebCore/platform/graphics/cg/PathCG.cpp:245        (its #else arm draws the plain rounded rect)
  WebCore/PAL/pal/spi/cf/CoreTextSPI.h:270, :271
  WebCore/platform/graphics/coretext/FontCustomPlatformDataCoreText.cpp:112, :141
  WTF/wtf/spi/cocoa/IOSurfaceSPI.h:136-138
  WebCore/platform/graphics/cocoa/IOSurface.mm:246, :897, :900

What is not safe is the SPI audit. Source/WebCore/Configurations/AllowedSPI-legacy.toml:98 and :589
and Source/WebCore/Configurations/AllowedSPI.toml:40-42 and :121 list these names with no condition.
The audit asks whether every allowed name was imported by a compiled unit, and at a 16.1 deployment
target these references are preprocessed out, so each name would be reported as
"allowed symbol ... is not used" and stop PhaseScriptExecution "Audit SPI use". The patches therefore
split each name, or each group that shares one macro, into its own block with a requires clause:
sdkdb.py:_add_allowlist stores that clause as a condition_chain row, _materialize_active_conditions
inserts the entry into active_cond only when every condition holds, and _query_allowed_imports keeps
a row only under HAVING allow_found > 0, so a name whose macro is 0 never reaches the unused-name
report. requires works here because the audit reads HAVE_* from the -D arguments
generate-platform-args writes into platform-enabled-swift-args.<arch>.resp.

usage: scripts/check-cgalphagate-deployment-gates.py \
         --platform-have WebKit/Source/WTF/wtf/PlatformHave.h \
         --source-root WebKit/Source \
         --allowed-spi WebKit/Source/WebCore/Configurations/AllowedSPI.toml \
         --allowed-spi-legacy WebKit/Source/WebCore/Configurations/AllowedSPI-legacy.toml

exit 0  every case matches the table, every consumer sits under its macro, and every allowlist entry
        carries the macro's requires clause; or the tree defines none of the three macros (SKIP)
exit 1  a case disagrees, a consumer is unguarded, an allowlist entry is wrong, or a file that
        should be readable is missing: in particular a listed consumer file that is absent while
        the header still defines its macro
exit 3  --needs-gate was asked and the tree needs none of the patches, so the workflow may skip them

A listed consumer file that is absent is two different answers. The 18.3.1 tree defines none of the
three macros, so one note per absent file and the documented SKIP / Result: PASS (skipped) stand.
A tree that still defines a macro and has lost one of that gate's consumer files cannot be checked,
so each absent file is a finding and the run exits 1; the gate never prints "every consumer sits
under" for files it did not read, and a partial read names the files it skipped.

--needs-gate answers 0 when any of the three still needs its patch, 1 when the tree cannot be
decided (a listed consumer file is absent under a defined macro), and 3 when all three already
answer the way the table asks; an unreadable tree exits 1 from the file checks. It never reads a ref
name, so a tag and a commit sha decide the same question the same way.
"""
from __future__ import annotations

import argparse
import re
import shutil
import subprocess
import sys
import tempfile
import tomllib
from dataclasses import dataclass
from pathlib import Path

NEEDED = 0
CANNOT_TELL = 1
NOT_NEEDED = 3

# Each case carries the platform and deployment-target macros PlatformLegacy.h and the SDK's own
# Availability.h would supply. The expected value is the answer the patch states.
IOS_16_1 = {
    "WTF_PLATFORM_IOS": "1",
    "WTF_PLATFORM_IOS_FAMILY": "1",
    "WTF_PLATFORM_COCOA": "1",
    "__IPHONE_OS_VERSION_MIN_REQUIRED": "160100",
}
IOS_17_0 = dict(IOS_16_1, __IPHONE_OS_VERSION_MIN_REQUIRED="170000")
IOS_18_0 = dict(IOS_16_1, __IPHONE_OS_VERSION_MIN_REQUIRED="180000")
IOS_25_0 = dict(IOS_16_1, __IPHONE_OS_VERSION_MIN_REQUIRED="250000")
IOS_26_0 = dict(IOS_16_1, __IPHONE_OS_VERSION_MIN_REQUIRED="260000")
CATALYST_18_0 = {
    "WTF_PLATFORM_MACCATALYST": "1",
    "WTF_PLATFORM_IOS_FAMILY": "1",
    "WTF_PLATFORM_COCOA": "1",
    "__IPHONE_OS_VERSION_MIN_REQUIRED": "180000",
}
CATALYST_26_0 = dict(CATALYST_18_0, __IPHONE_OS_VERSION_MIN_REQUIRED="260000")
MAC_15_0 = {
    "WTF_PLATFORM_MAC": "1",
    "WTF_PLATFORM_COCOA": "1",
    "__MAC_OS_X_VERSION_MIN_REQUIRED": "150000",
}
MAC_26_0 = dict(MAC_15_0, __MAC_OS_X_VERSION_MIN_REQUIRED="260000")
VISION_2_0 = {
    "WTF_PLATFORM_VISION": "1",
    "WTF_PLATFORM_IOS_FAMILY": "1",
    "WTF_PLATFORM_COCOA": "1",
    "__VISION_OS_VERSION_MIN_REQUIRED": "20000",
}
VISION_26_0 = dict(VISION_2_0, __VISION_OS_VERSION_MIN_REQUIRED="260000")
WATCH_11_0 = {
    "WTF_PLATFORM_WATCHOS": "1",
    "WTF_PLATFORM_IOS_FAMILY": "1",
    "WTF_PLATFORM_COCOA": "1",
    "__WATCH_OS_VERSION_MIN_REQUIRED": "110000",
}
WATCH_26_0 = dict(WATCH_11_0, __WATCH_OS_VERSION_MIN_REQUIRED="260000")
TV_18_0 = {
    "WTF_PLATFORM_APPLETV": "1",
    "WTF_PLATFORM_IOS_FAMILY": "1",
    "WTF_PLATFORM_COCOA": "1",
    "__TV_OS_VERSION_MIN_REQUIRED": "180000",
}
TV_26_0 = dict(TV_18_0, __TV_OS_VERSION_MIN_REQUIRED="260000")


@dataclass(frozen=True)
class SpiEntry:
    """One allowlist table that must hold exactly `symbols` and require `macro`.

    file_attr names the argparse attribute holding the path, section is the TOML array name, and
    symbols is the whole group: the three kIOSurfaceAlphaChannelMode constants share one macro and
    one block, so they are gated together and must stay together.
    """

    file_attr: str
    section: str
    symbols: tuple[str, ...]


@dataclass(frozen=True)
class Gate:
    macro: str
    patch: str
    label: str
    cases: tuple[tuple[str, dict[str, str], str], ...]
    consumers: tuple[tuple[str, tuple[str, ...]], ...]
    spi: tuple[SpiEntry, ...]


GATES: tuple[Gate, ...] = (
    Gate(
        macro="HAVE_CG_PATH_CONTINUOUS_ROUNDED_RECT",
        patch="ios16-cg-path-continuous-rounded-rect-gate.patch",
        label="CGPathAddContinuousRoundedRect",
        cases=(
            ("iOS 16.1", IOS_16_1, "0"),
            ("iOS 17.0", IOS_17_0, "0"),
            ("iOS 18.0", IOS_18_0, "1"),
            ("iOS 26.0", IOS_26_0, "1"),
            ("macCatalyst 18.0", CATALYST_18_0, "1"),
            ("macOS 15.0", MAC_15_0, "1"),
            ("macOS 26.0", MAC_26_0, "1"),
            ("visionOS 2.0", VISION_2_0, "1"),
            ("watchOS 11.0", WATCH_11_0, "1"),
            ("tvOS 18.0", TV_18_0, "1"),
        ),
        consumers=(
            ("WebCore/PAL/pal/spi/cg/CoreGraphicsSPI.h", ("CGPathAddContinuousRoundedRect",)),
            ("WebCore/platform/graphics/cg/PathCG.cpp", ("CGPathAddContinuousRoundedRect",)),
        ),
        spi=(
            SpiEntry(
                "allowed_spi_legacy",
                "legacy",
                ("CGPathAddContinuousRoundedRect",),
            ),
        ),
    ),
    Gate(
        macro="HAVE_CTFONTMANAGER_CREATEMEMORYSAFEFONTDESCRIPTORFROMDATA",
        patch="ios16-ctfontmanager-memory-safe-gate.patch",
        label="CTFontManagerCreateMemorySafeFontDescriptorFromData",
        cases=(
            ("iOS 16.1", IOS_16_1, "0"),
            ("iOS 18.0", IOS_18_0, "0"),
            ("iOS 25.0", IOS_25_0, "0"),
            ("iOS 26.0", IOS_26_0, "1"),
            ("macCatalyst 26.0", CATALYST_26_0, "1"),
            ("macOS 26.0", MAC_26_0, "1"),
            ("visionOS 26.0", VISION_26_0, "1"),
            ("watchOS 26.0", WATCH_26_0, "1"),
            ("tvOS 26.0", TV_26_0, "1"),
        ),
        consumers=(
            ("WebCore/PAL/pal/spi/cf/CoreTextSPI.h",
             ("CTFontManagerCreateMemorySafeFontDescriptorFromData",
              "FPFontCreateMemorySafeFontsFromData")),
            ("WebCore/platform/graphics/coretext/FontCustomPlatformDataCoreText.cpp",
             ("CTFontManagerCreateMemorySafeFontDescriptorFromData",
              "FPFontCreateMemorySafeFontsFromData")),
        ),
        spi=(
            SpiEntry(
                "allowed_spi_legacy",
                "legacy",
                ("CTFontManagerCreateMemorySafeFontDescriptorFromData",),
            ),
            SpiEntry(
                "allowed_spi",
                "temporary-usage",
                ("FPFontCreateMemorySafeFontsFromData",),
            ),
        ),
    ),
    Gate(
        macro="HAVE_IOSURFACE_ALPHA_CHANNEL_MODE",
        patch="ios16-iosurface-alpha-channel-mode-gate.patch",
        label="kIOSurfaceAlphaChannelMode",
        cases=(
            ("iOS 16.1", IOS_16_1, "0"),
            ("iOS 25.0", IOS_25_0, "0"),
            ("iOS 26.0", IOS_26_0, "1"),
            ("macCatalyst 26.0", CATALYST_26_0, "1"),
            ("macOS 26.0", MAC_26_0, "1"),
            ("visionOS 26.0", VISION_26_0, "1"),
            ("watchOS 26.0", WATCH_26_0, "0"),
            ("tvOS 26.0", TV_26_0, "1"),
        ),
        consumers=(
            ("WTF/wtf/spi/cocoa/IOSurfaceSPI.h", ("kIOSurfaceAlphaChannelMode",)),
            ("WebCore/platform/graphics/cocoa/IOSurface.mm", ("kIOSurfaceAlphaChannelMode",)),
        ),
        spi=(
            SpiEntry(
                "allowed_spi",
                "temporary-usage",
                (
                    "kIOSurfaceAlphaChannelMode",
                    "kIOSurfaceAlphaChannelMode_PremultipliedAlpha",
                    "kIOSurfaceAlphaChannelMode_StraightAlpha",
                ),
            ),
        ),
    ),
)

PROLOGUE = """\
#define WTF_PLATFORM_GUARD_AGAINST_INDIRECT_INCLUSION 1
#define HAVE(x) (defined HAVE_##x && HAVE_##x)
#define PLATFORM(x) (defined WTF_PLATFORM_##x && WTF_PLATFORM_##x)
"""

CONDITIONAL = re.compile(r"^\s*#\s*(if|ifdef|ifndef|elif|else|endif)\b(.*)$")


def guard_pattern(macro: str) -> str:
    """Return a grouped pattern for either spelling Platform.h accepts."""
    return (
        r"(?:HAVE\s*\(\s*" + macro.removeprefix("HAVE_") + r"\s*\)|\b" + macro + r"\b)"
    )


def find_clang() -> str:
    if shutil.which("xcrun"):
        found = subprocess.run(
            ["xcrun", "--find", "clang"], capture_output=True, text=True, check=False
        )
        if found.returncode == 0 and found.stdout.strip():
            return found.stdout.strip()
    resolved = shutil.which("clang")
    if not resolved:
        raise SystemExit("Error: clang not found in PATH")
    return resolved


def extract_block(header: Path, macro: str) -> str | None:
    """Return the #if/#endif block that defines `macro`, or None when the header never defines it.

    Anchored on the #define so a ref that rewrites or rewords the condition still yields the block
    the compiler reads. None is a legitimate answer: the 18.3.1 tree defines none of the three
    macros, which is why every patch skips there.
    """
    lines = header.read_text(encoding="utf-8").splitlines()
    defines = [
        index for index, line in enumerate(lines) if line.strip().startswith(f"#define {macro} ")
    ]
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
        raise SystemExit(f"Error: could not find the #if/#endif block around {macro} in {header}")
    return "\n".join(lines[start : end + 1]) + "\n"


def evaluate_block(
    block: str, macro: str, defines: dict[str, str], work: Path, clang: str
) -> tuple[str, str]:
    """Preprocess one block under `defines` and return the macro's value and clang's diagnostics."""
    source = work / f"probe-{macro}.cpp"
    source.write_text(
        PROLOGUE
        + block.replace(f"#define {macro} 1", f"#define {macro} 1\nH1_VALUE 1", 1)
        + f"#ifndef {macro}\nH1_VALUE 0\n#endif\n",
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


def compare_cases(block: str, gate: Gate, clang: str, work: Path) -> tuple[list[str], list[str]]:
    failures: list[str] = []
    passes: list[str] = []
    for label, defines, expected in gate.cases:
        value, diagnostics = evaluate_block(block, gate.macro, defines, work, clang)
        if not value:
            failures.append(f"{gate.macro} {label}: could not evaluate the block ({diagnostics})")
        elif value != expected:
            failures.append(f"{gate.macro} {label}: is {value}, expected {expected}")
        else:
            passes.append(f"{gate.macro} {label}: is {value}")
    return failures, passes


def fences(branch: str, macro: str) -> bool:
    """Return True when `branch` is an arm in which the macro can be 1.

    The macro can be turned off as `!HAVE(X)`, `!defined(HAVE_X)`, `HAVE(X) == 0`, `0 == HAVE(X)` or
    `#ifndef HAVE_X`, and every one of those opens the arm where the symbol is unavailable, so none
    of them may fence. Only the first term is read: a later `|| !HAVE(...)` widens a positive arm
    rather than turning it off.
    """
    if branch.lstrip().startswith("#ifndef"):
        return False
    pattern = guard_pattern(macro)
    if re.search(pattern, branch) is None:
        return False
    negated = re.compile(
        r"^#\s*(?:if|elif)\b\s*\(*\s*(?:"
        r"!\s*\(*\s*(?:defined\s*\(?\s*" + macro + r"\b|" + pattern + r")\s*\)*"
        r"|" + pattern + r"\s*==\s*0\b"
        r"|0\s*==\s*" + pattern +
        r")"
    )
    return negated.match(branch) is None


def unguarded_consumers(source_root: Path, gate: Gate) -> list[str]:
    """Return each line holding one of the gate's tokens that sits in no arm where the macro is 1.

    Only files that exist are scanned. Which listed files were absent is a separate answer, because
    an absent file is expected in the 18.3.1 tree and a finding in a tree that still defines the
    macro; `missing_consumers()` names them and the caller decides.
    """
    findings: list[str] = []
    for relative, tokens in gate.consumers:
        path = source_root / relative
        if not path.is_file():
            continue
        branches: list[str] = []
        for number, line in enumerate(
            path.read_text(encoding="utf-8", errors="replace").splitlines(), 1
        ):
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
            if not any(fences(branch, gate.macro) for branch in branches):
                findings.append(f"{relative}:{number} is outside {gate.macro}: {line.strip()}")
    return findings


def missing_consumers(source_root: Path, gate: Gate) -> list[str]:
    """Return every listed consumer file this gate needs that does not exist under `source_root`.

    The 18.3.1 tree defines none of the three macros, so its consumer files carry no reference this
    gate would check and an absent one there is expected; the caller only notes it. A tree that
    still defines the macro and has lost a listed file cannot be scanned at all, and reading that
    empty scan as "all guarded" is what this function prevents.
    """
    return [
        relative for relative, _ in gate.consumers
        if not (source_root / relative).is_file()
    ]


def allowed_spi_findings(path: Path, gate: Gate, entry: SpiEntry) -> list[str]:
    """Return findings for the table that must hold exactly `entry.symbols` under `gate.macro`."""
    if not path.is_file():
        return [f"{path} is missing, so the audit allowlist cannot be checked"]
    document = tomllib.loads(path.read_text(encoding="utf-8"))
    want = set(entry.symbols)
    holders = [
        table
        for table in (document.get(entry.section) or [])
        if isinstance(table, dict) and want & set(table.get("symbols") or [])
    ]
    if not holders:
        return [f"{path}: no [[{entry.section}]] entry lists {', '.join(entry.symbols)}"]
    findings: list[str] = []
    for table in holders:
        symbols = table.get("symbols") or []
        if set(symbols) != want:
            extra = sorted(set(symbols) - want)
            missing = sorted(want - set(symbols))
            detail = []
            if extra:
                detail.append(f"shares its block with {', '.join(extra)}")
            if missing:
                detail.append(f"does not list {', '.join(missing)}")
            findings.append(f"{path}: the {gate.label} block " + "; ".join(detail))
        if gate.macro not in (table.get("requires") or []):
            findings.append(
                f'{path}: the {gate.label} block does not carry requires = [ "{gate.macro}" ]'
            )
    return findings


def check_header(header: Path, gate: Gate, clang: str) -> tuple[str | None, list[str], list[str]]:
    block = extract_block(header, gate.macro)
    if block is None:
        return None, [], []
    with tempfile.TemporaryDirectory(prefix="cgalphagate-") as tmp:
        failures, passes = compare_cases(block, gate, clang, Path(tmp))
    return block, failures, passes


def needs_gate(args: argparse.Namespace, clang: str) -> int:
    """Answer whether an unpatched ref needs any of the three patches.

    Every gate is reported before the code is returned: a ref that needs two of them is the shape
    that reaches the build, and stopping at the first would hide the others. A listed consumer file
    that is absent while the header still defines the gate's macro leaves the consumer check
    unanswered, so that case exits CANNOT_TELL rather than NOT_NEEDED: the workflow reads 3 as
    permission to skip the patch, and a file it could not read is no evidence for that.
    """
    needed = False
    cannot_tell = False
    for gate in GATES:
        block, failures, _ = check_header(args.platform_have, gate, clang)
        if block is None:
            print(f"not needed: {args.platform_have} never defines {gate.macro}")
            if args.source_root is not None:
                for relative in missing_consumers(args.source_root, gate):
                    print(f"note: {relative} is not under {args.source_root}, and {gate.macro} is "
                          f"never defined, so there is no consumer to check there")
            continue
        for failure in failures:
            print(f"needed: {failure}")
            needed = True
        if args.source_root is not None:
            for finding in unguarded_consumers(args.source_root, gate):
                print(f"needed: unguarded consumer {finding}")
                needed = True
            missing = missing_consumers(args.source_root, gate)
            for relative in missing:
                # The header still opens the surface, so a lost file could hide a reference the
                # patch has to guard. Neither answer is known, and guessing "not needed" would let
                # the precheck skip the patch.
                print(f"cannot tell: {relative} is not under {args.source_root}, so its "
                      f"{gate.macro} consumer is not checked")
                cannot_tell = True
            if missing and len(missing) == len(gate.consumers):
                print(f"cannot tell: no listed consumer file for {gate.macro} exists under "
                      f"{args.source_root}")
            elif missing:
                print(f"cannot tell: only {len(gate.consumers) - len(missing)} of the "
                      f"{len(gate.consumers)} listed consumer files for {gate.macro} were read "
                      f"under {args.source_root}")
        for entry in gate.spi:
            path = getattr(args, entry.file_attr)
            if path is None:
                continue
            for finding in allowed_spi_findings(path, gate, entry):
                print(f"needed: {finding}")
                needed = True
    if needed:
        return NEEDED
    if cannot_tell:
        return CANNOT_TELL
    print("not needed: every deployment-target case, every consumer and every allowlist block "
          "already answers the way the table asks")
    return NOT_NEEDED


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Require three CoreGraphics, CoreText and IOSurface switches to be off at 16.1."
    )
    parser.add_argument("--platform-have", type=Path, required=True, help="PlatformHave.h")
    parser.add_argument("--source-root", type=Path, help="WebKit/Source, to check the consumers")
    parser.add_argument("--allowed-spi", type=Path, help="Source/WebCore/Configurations/AllowedSPI.toml")
    parser.add_argument(
        "--allowed-spi-legacy", type=Path,
        help="Source/WebCore/Configurations/AllowedSPI-legacy.toml",
    )
    parser.add_argument(
        "--needs-gate",
        action="store_true",
        help="decide whether an unpatched tree needs the patches, for the workflow's precheck",
    )
    args = parser.parse_args(argv)

    if not args.platform_have.is_file():
        raise SystemExit(f"Error: {args.platform_have} not found")
    if args.source_root is not None and not args.source_root.is_dir():
        raise SystemExit(f"Error: {args.source_root} not found")

    clang = find_clang()
    if args.needs_gate:
        return needs_gate(args, clang)

    failures: list[str] = []
    skipped: list[str] = []
    for gate in GATES:
        block, gate_failures, passes = check_header(args.platform_have, gate, clang)
        if block is None:
            skipped.append(gate.macro)
            if args.source_root is not None:
                for relative in missing_consumers(args.source_root, gate):
                    print(f"note: {relative} is not under {args.source_root}, and {gate.macro} is "
                          f"never defined, so there is no consumer to check there")
            continue
        print(f"== {gate.macro} block from {args.platform_have}")
        print(block.rstrip())
        for failure in gate_failures:
            print(f"FAIL {failure}")
            failures.append(failure)
        for passed in passes:
            print(f"ok   {passed}")

        if args.source_root is not None:
            print(f"== {gate.macro} consumers under {args.source_root}")
            findings = unguarded_consumers(args.source_root, gate)
            missing = missing_consumers(args.source_root, gate)
            for finding in findings:
                print(f"FAIL {finding}")
                failures.append(finding)
            for relative in missing:
                detail = f"{relative}: not found under {args.source_root}, so its {gate.macro} " \
                         f"consumer is not checked"
                print(f"FAIL {detail}")
                failures.append(detail)
            if not findings and not missing:
                print(f"ok   every consumer sits under {gate.macro}")
            elif len(missing) == len(gate.consumers):
                detail = f"no listed consumer file for {gate.macro} exists under {args.source_root}"
                print(f"FAIL {detail}")
                failures.append(detail)

        for entry in gate.spi:
            path = getattr(args, entry.file_attr)
            if path is None:
                continue
            print(f"== {gate.macro} allowlist {path}")
            findings = allowed_spi_findings(path, gate, entry)
            for finding in findings:
                print(f"FAIL {finding}")
                failures.append(finding)
            if not findings:
                print(f'ok   {gate.label} sits in its own block with '
                      f'requires = [ "{gate.macro}" ]')

    if len(skipped) == len(GATES):
        print(f"SKIP: {args.platform_have} defines none of {', '.join(skipped)}")
        print("\nResult: PASS (skipped)")
        return 0
    if skipped:
        print(f"\nnote: {args.platform_have} never defines {', '.join(skipped)}")

    if failures:
        print(f"\nResult: FAIL ({len(failures)} finding(s))", file=sys.stderr)
        return 1
    print("\nResult: PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
