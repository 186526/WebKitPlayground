#!/usr/bin/env python3
"""Require the two CoreGraphics macros to be off at an iOS 16 deployment target.

Source/WTF/wtf/PlatformHave.h defines both macros for every PLATFORM(COCOA) in the 626 tree, with
no deployment-target test, so two CoreGraphics calls compile into a 16.1 build:

  HAVE_CGSTYLE_COLORMATRIX_BLUR             626 :1401-1403 is `#if PLATFORM(COCOA)`.
                                            18.3.1 :1589-1595 keys it on __MAC_OS_X_VERSION_MIN_REQUIRED
                                            >= 140000, (IOS or MACCATALYST) __IPHONE_OS_VERSION_MIN_REQUIRED
                                            >= 170000, VISION, __WATCH_OS_VERSION_MIN_REQUIRED >= 100000
                                            and __TV_OS_VERSION_MIN_REQUIRED >= 170000. No !defined guard.
  HAVE_COREGRAPHICS_WITH_PDF_AREA_OF_INTEREST_SUPPORT
                                            626 :1561-1563 is `#if !defined(...) && PLATFORM(COCOA)`.
                                            18.3.1 :1762-1769 keeps the !defined guard and replaces the
                                            platform term with the same five-platform version clause.

The calls the two switches reach:

  GraphicsContextCG.cpp:1168-1177  setCGColorMatrix builds a CGColorMatrixStyle and sends
                                   CGStyleCreateColorMatrix, then CGContextSetStyle.
  GraphicsContextCG.cpp:1201-1208  setCGStyle dispatches GraphicsContextState::Change::Style.
  GraphicsContextCG.cpp:1251-1252  didUpdateState routes that change to setCGStyle.
  FEColorMatrix.cpp:155-160        offers FilterRenderingMode::GraphicsContext for MATRIX, SATURATE
                                   and HUEROTATE only while the macro is on.
  GraphicsContextSwitcher.cpp:41-42 therefore picks TransparencyLayerContextSwitcher.
  FilterEffect.cpp:207-215         createFilterStyle calls createGraphicsStyle.
  FEColorMatrix.cpp:184-199        createGraphicsStyle returns the GraphicsColorMatrix the CG path
                                   turns into the CGStyleCreateColorMatrix call.
  UnifiedPDFPlugin.mm:2084-2092    pdfElementTypesForPagePoint sends [page pageLayout] and
                                   CGPDFPageLayoutGetAreaOfInterestAtPoint once isTaggedPDF() holds.
  PlatformEnableCocoa.h:731-734    ENABLE_UNIFIED_PDF_BY_DEFAULT 1 on iOS, so that file compiles in.

The trigger is any page using filter: saturate() or filter: hue-rotate(), or any tagged PDF opened in
the unified PDF plugin, so neither call needs unusual input to be reached.

Tower readings from 2026-12-13 on iPad14,4 (Darwin 22.1.0, iOS 16.1), python3 with ctypes against
/usr/lib/libCoreGraphics, report both functions the first macro declares as missing, and the PDF
function the second macro declares as missing. The same run reports CGStyleCreateShadow2,
CGStyleCreateFocusRingWithColor, CGContextSetStyle and CGColorMatrixMake present, and CGPDFPageGetBoxRect
present: the device carries the style SPI and the PDF page layout type, and lacks exactly the three
functions these two macros guard.

patches/ios16-cgstyle-colormatrix-blur-gate.patch and
patches/ios16-coregraphics-pdf-area-of-interest-gate.patch restore the 18.3.1 clauses in the 626 tree,
and this script evaluates each resulting #if block once per platform and deployment target so a ref
that rewrites a block, or a patch that stops applying, fails here instead of as a missing symbol in
the UI process or the WebContent process.

The seam is the macro rather than the call sites because the two patches answer one question each:
"does CoreGraphics on this deployment target implement the function". Both blocks sit in one header
the compiler reads directly, the workflow passes no -D on the command line, and no other file defines
either name, so the block is the only switch.

Only the PDF block carries a !defined guard in both trees, so only that block is required to keep one.
The colour-matrix block never had one, and asserting one there would fail the 18.3.1 tree the patch
copies.

The second question is the SPI audit. Once those two switches compile the calls out of a 16.1 build,
no compiled unit imports CGStyleCreateColorMatrix, CGStyleCreateGaussianBlur or
CGPDFPageLayoutGetAreaOfInterestAtPoint, yet both AllowedSPI-legacy.toml files still allow all three.
webkitapipy answers "allowed symbol ... is not used" for an allowed name that no compiled unit
imports (sdkdb.py:577-583 yields UnusedAllowedName, reporter.py:71 formats it, and program.py has
--errors on by default), so PhaseScriptExecution "Audit SPI use" stops. That is the shape CI run
49002233461 recorded for four other names. patches/ios16-spi-audit-legacy-coregraphics-symbols.patch
deletes the three names from the ungated blocks and re-adds them under
requires-os = ["iOS >= 17.00"], which sdkdb.py materialises into active_cond only when the audited
binary's own platform minos, i.e. IPHONEOS_DEPLOYMENT_TARGET, satisfies the clause.

Both allowlist files are read with a small TOML reader rather than tomllib: the CI runner's python3 is
3.9 and tomllib arrived in 3.11, and the 18.3.1 tree has no Tools/Scripts/libraries/webkitapipy to
import either. Only the shapes these two files use are understood: [[legacy]] tables whose keys are
assigned bracketed lists of quoted strings.

Usage:
  scripts/check-coregraphics-deployment-gates.py --platform-have WebKit/Source/WTF/wtf/PlatformHave.h

  # exit 0: every block that exists answers 0 below iOS 17 and 1 from 17.0, or the header carries
  #         neither block (SKIP)
  # exit 1: a block evaluates the wrong way at a deployment target, or a block cannot be read

  scripts/check-coregraphics-deployment-gates.py --platform-have WebKit/Source/WTF/wtf/PlatformHave.h \
    --macro HAVE_CGSTYLE_COLORMATRIX_BLUR
  # exit 0: the named block answers 0 below iOS 17 and 1 from 17.0 on all 12 cases
  # exit 1: it evaluates the wrong way at a deployment target, it cannot be read, the header does
  #         not define the named macro, or the name is not one of MACROS

  scripts/check-coregraphics-deployment-gates.py --needs-gate \
    --platform-have WebKit/Source/WTF/wtf/PlatformHave.h
  # exit 0: the ref needs the patches
  # exit 3: it does not (both blocks already keyed on the deployment target, or neither present)
  # exit 1: neither answer is known

  scripts/check-coregraphics-deployment-gates.py \
    --webcore-toml WebKit/Source/WebCore/Configurations/AllowedSPI-legacy.toml \
    --webkit-toml WebKit/Source/WebKit/Configurations/AllowedSPI-legacy.toml
  # exit 0: each of the three names sits once, in the symbols list of a block carrying
  #         requires-os = ["iOS >= 17.00"] and no requires clause, or neither file exists (SKIP)
  # exit 1: a name is missing, duplicated, ungated or in a block with a requires clause, or a file
  #         cannot be read as the flat [[legacy]] table array this checker understands

  scripts/check-coregraphics-deployment-gates.py --needs-allowlist \
    --webcore-toml WebKit/Source/WebCore/Configurations/AllowedSPI-legacy.toml \
    --webkit-toml WebKit/Source/WebKit/Configurations/AllowedSPI-legacy.toml
  # exit 0: the ref needs patches/ios16-spi-audit-legacy-coregraphics-symbols.patch
  # exit 3: it does not (all three names already gated, or neither file exists)

--needs-allowlist exists for the workflow's pre-apply gate, the way --needs-gate does: the skip is
not decided by that answer alone, and the plain run after the patch is applied is what proves it
landed.

--macro narrows a plain run to the one MACROS entry it names, because the two macro patches sit at
sorted positions 7 and 13: when the first lands, the second block still carries the 626 clause, and
a run over both blocks would fail on the block that patch has not written yet. A named block the
header does not define is an error rather than a skip, since the run only happens after that patch
applied.

A header carrying neither block prints SKIP and exits 0: a ref that predates both macros has nothing
to gate, so the patches cannot apply and the workflow skips them. The 18.3.1 tree is not that case --
it defines both macros inside the version clauses, so a plain run there evaluates them and reports
each case as ok.
"""
from __future__ import annotations

import argparse
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

# (macro, whether the block must keep the !defined guard). 18.3.1 carries the guard on the PDF macro
# and not on the colour-matrix one, and the patches copy each block from that tree.
MACROS: tuple[tuple[str, bool], ...] = (
    ("HAVE_CGSTYLE_COLORMATRIX_BLUR", False),
    ("HAVE_COREGRAPHICS_WITH_PDF_AREA_OF_INTEREST_SUPPORT", True),
)

# --needs-gate's three answers. NOT_NEEDED is distinct from 1 so that a parse failure cannot be
# mistaken for a skip.
NEEDED = 0
CANNOT_TELL = 1
NOT_NEEDED = 3

# (label, defines, expected value). Both 18.3.1 clauses give the same truth table: macOS from 14.0,
# the iOS family from 17.0, visionOS unconditionally, watchOS from 10.0 and tvOS from 17.0, so one
# table decides both macros. Each entry carries exactly the WTF_PLATFORM_* macros PlatformLegacy.h
# defines for that platform, so no term is supplied that the real build would not supply. iOS 16.1 is
# the deployment target this build ships, and 17.0 is the version CoreGraphics gained the three
# functions.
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
        "iOS 16.7",
        {
            "WTF_PLATFORM_IOS": "1",
            "WTF_PLATFORM_IOS_FAMILY": "1",
            "WTF_PLATFORM_COCOA": "1",
            "__IPHONE_OS_VERSION_MIN_REQUIRED": "160700",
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
        "macCatalyst 17.0",
        {
            "WTF_PLATFORM_MACCATALYST": "1",
            "WTF_PLATFORM_IOS_FAMILY": "1",
            "WTF_PLATFORM_COCOA": "1",
            "__IPHONE_OS_VERSION_MIN_REQUIRED": "170000",
        },
        "1",
    ),
    (
        "macOS 13",
        {"WTF_PLATFORM_MAC": "1", "WTF_PLATFORM_COCOA": "1", "__MAC_OS_X_VERSION_MIN_REQUIRED": "130000"},
        "0",
    ),
    (
        "macOS 14",
        {"WTF_PLATFORM_MAC": "1", "WTF_PLATFORM_COCOA": "1", "__MAC_OS_X_VERSION_MIN_REQUIRED": "140000"},
        "1",
    ),
    (
        "visionOS",
        {"WTF_PLATFORM_VISION": "1", "WTF_PLATFORM_IOS_FAMILY": "1", "WTF_PLATFORM_COCOA": "1"},
        "1",
    ),
    (
        "watchOS 9",
        {
            "WTF_PLATFORM_WATCHOS": "1",
            "WTF_PLATFORM_IOS_FAMILY": "1",
            "WTF_PLATFORM_COCOA": "1",
            "__WATCH_OS_VERSION_MIN_REQUIRED": "90000",
        },
        "0",
    ),
    (
        "watchOS 10",
        {
            "WTF_PLATFORM_WATCHOS": "1",
            "WTF_PLATFORM_IOS_FAMILY": "1",
            "WTF_PLATFORM_COCOA": "1",
            "__WATCH_OS_VERSION_MIN_REQUIRED": "100000",
        },
        "1",
    ),
    (
        "tvOS 16",
        {
            "WTF_PLATFORM_APPLETV": "1",
            "WTF_PLATFORM_IOS_FAMILY": "1",
            "WTF_PLATFORM_COCOA": "1",
            "__TV_OS_VERSION_MIN_REQUIRED": "160000",
        },
        "0",
    ),
    (
        "tvOS 17",
        {
            "WTF_PLATFORM_APPLETV": "1",
            "WTF_PLATFORM_IOS_FAMILY": "1",
            "WTF_PLATFORM_COCOA": "1",
            "__TV_OS_VERSION_MIN_REQUIRED": "170000",
        },
        "1",
    ),
)

PROLOGUE = """\
#define WTF_PLATFORM_GUARD_AGAINST_INDIRECT_INCLUSION 1
#define HAVE(x) (defined HAVE_##x && HAVE_##x)
#define PLATFORM(x) (defined WTF_PLATFORM_##x && WTF_PLATFORM_##x)
"""

# The three names the two macro gates stop importing at a 16.1 deployment target, and the allowlist
# file each one sits in. Both files held them in one [[legacy]] block with no version clause, so the
# audit answered "allowed symbol ... is not used" for each and stopped PhaseScriptExecution
# "Audit SPI use", the shape run 49002233461 recorded for four other names.
ALLOWLIST_NAMES: tuple[tuple[str, tuple[str, ...]], ...] = (
    (
        "WebCore",
        ("CGStyleCreateColorMatrix", "CGStyleCreateGaussianBlur"),
    ),
    (
        "WebKit",
        ("CGPDFPageLayoutGetAreaOfInterestAtPoint",),
    ),
)

# The clause every owning block must carry. sdkdb.py materialises an allowlist condition into
# active_cond only when the chain holds, and _query_allowed_imports keeps a row only when the entry
# is active, so a gated entry that no compiled unit imports never reaches the unused-name report.
GATE = "iOS >= 17.00"

BLOCK_HEADER = re.compile(r"^\[\[legacy\]\]\s*$")

# A key assigned a bracketed list. Names and version clauses in both files are plain quoted strings,
# so the reader never has to understand the selector tables the split checker reads.
LIST_KEY = re.compile(r"^([A-Za-z][A-Za-z0-9-]*)\s*=\s*\[(.*)$")
# The one scalar key either file spells inside a [[legacy]] block (`allow-unused = true`).
SCALAR_KEY = re.compile(r"^[A-Za-z][A-Za-z0-9-]*\s*=\s*(?:true|false)\s*$")
QUOTED = re.compile(r'"([^"]*)"')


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


def require_not_defined_guard(condition: str, header: Path, macro: str) -> None:
    """Fail unless the block's condition keeps the "only define when not already defined" guard.

    Without this assertion a header that gates the macro correctly on deployment target but drops
    `!defined(...)` still passes: every case below evaluates as intended, yet a `-D` on the command
    line or an earlier defining block would win. 18.3.1 carries the guard on the PDF macro and the
    patch copies it, so the checker has to see it. `#ifndef MACRO` is the same guard written the
    other way.
    """
    if f"!defined({macro})" in condition or f"#ifndef {macro}" in condition:
        return
    raise SystemExit(
        f"Error: the #if block around {macro} in {header} no longer carries the "
        f"!defined({macro}) guard: {condition}"
    )


def extract_block(header: Path, macro: str, require_guard: bool) -> str | None:
    """Return the #if/#endif block that defines `macro`, or None when the header has no such macro.

    Anchored on the #define rather than on a fixed condition, so a ref that rewrites the condition,
    or a patch that rewords it, still yields the block the compiler would read. None is a legitimate
    answer: a ref that predates both macros has nothing for the patches to change, which is why the
    caller prints SKIP. The 18.3.1 tree defines both, so it takes the evaluation path instead.
    """
    lines = header.read_text(encoding="utf-8").splitlines()
    defines = [n for n, line in enumerate(lines) if line.strip().startswith(f"#define {macro} ")]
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
    if require_guard:
        condition = re.sub(r"/\*.*?\*/|//.*$", " ", if_condition(lines, start))
        require_not_defined_guard(condition, header, macro)
    return "\n".join(lines[start : end + 1]) + "\n"


def evaluate_block(
    block: str, macro: str, defines: dict[str, str], work: Path, clang: str
) -> tuple[str, str]:
    """Preprocess the block under `defines` and return the macro's value and clang's diagnostics."""
    source = work / "probe.cpp"
    # The #define line is kept and a marker is emitted after it, so the marker only exists when the
    # block's own condition held. A trailing #ifndef writes 0 for the other arm.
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


def needs_gate(blocks: dict[str, str | None], clang: str) -> int:
    """Answer whether an unpatched ref needs the patches, for the workflow's precheck loop.

    The answer is read from the tree, never from a ref name, so a tag and a commit sha decide the
    same question the same way. Three codes, kept distinct on purpose: sharing one between "no gate
    needed" and "could not tell" would let the precheck loop read a parse failure as a legitimate
    skip and build for hours before the device aborts.
    """
    if all(block is None for block in blocks.values()):
        print("not needed: the header defines neither macro")
        return NOT_NEEDED
    with tempfile.TemporaryDirectory(prefix="coregraphics-gate-") as tmp:
        work = Path(tmp)
        for macro, block in blocks.items():
            if block is None:
                continue
            for label, defines, expected in CASES:
                value, diagnostics = evaluate_block(block, macro, defines, work, clang)
                if not value:
                    print(f"cannot tell: {macro} on {label} could not be evaluated ({diagnostics})")
                    return CANNOT_TELL
                if value != expected:
                    print(f"needed: {label} evaluates {macro} to {value}, expected {expected}")
                    return NEEDED
    print("not needed: both blocks already answer the way the 17.0 clauses ask")
    return NOT_NEEDED


def read_legacy_blocks(toml: Path) -> list[dict[str, list[str]]]:
    """Read a flat [[legacy]] table array into one dict of bracketed string lists per table.

    A key whose value is a bracketed list becomes a list of its quoted strings; any other key (both
    files spell `allow-unused = true` in one block) is kept out of the dict. A line that is neither a
    key assignment nor blank, or a list that never closes, raises ValueError so a shape this reader
    does not understand fails closed instead of being skipped over and passing.
    """
    lines = toml.read_text(encoding="utf-8").splitlines()
    blocks: list[dict[str, list[str]]] = []
    index = 0
    while index < len(lines):
        if not BLOCK_HEADER.match(lines[index]):
            index += 1
            continue
        block: dict[str, list[str]] = {}
        index += 1
        while index < len(lines) and not BLOCK_HEADER.match(lines[index]):
            line = lines[index]
            if not line.strip() or line.lstrip().startswith("#"):
                index += 1
                continue
            key_match = LIST_KEY.match(line)
            if key_match is None:
                if SCALAR_KEY.match(line):
                    index += 1
                    continue
                raise ValueError(f"line {index + 1}: {line.strip()!r} is not a key assignment")
            key, rest = key_match.group(1), key_match.group(2)
            depth = 1 + rest.count("[") - rest.count("]")
            body = [rest]
            end = index
            while depth > 0:
                end += 1
                if end >= len(lines):
                    raise ValueError(f"line {index + 1}: list {key} is never closed")
                body.append(lines[end].split("#", 1)[0])
                depth += body[-1].count("[") - body[-1].count("]")
            block[key] = QUOTED.findall(" ".join(body))
            index = end + 1
        blocks.append(block)
    return blocks


def name_owners(blocks: list[dict[str, list[str]]], name: str) -> list[tuple[int, str]]:
    """Return (block ordinal, list key) for every list in `blocks` that names `name`."""
    return [
        (ordinal, key)
        for ordinal, block in enumerate(blocks)
        for key in ("classes", "selectors", "symbols")
        for item in block.get(key, ())
        if item == name
    ]


def allowlist_failures(webcore: Path, webkit: Path) -> list[str]:
    """Return every requirement the two allowlist files break, empty when all three names are gated.

    Each name must appear exactly once, under symbols, in a block that carries
    requires-os = ["iOS >= 17.00"] and no requires clause. A second copy is the exact entry the audit
    reports as unused, an ungated block is compiled in at 16.1, and a requires clause is a switch the
    audit cannot read: it takes ENABLE_* from GCC_PREPROCESSOR_DEFINITIONS alone, so a -D passed in
    OTHER_CFLAGS would gate the C++ side and leave the allowlist entry active.
    """
    failures: list[str] = []
    wanted_by_file = dict(ALLOWLIST_NAMES)
    for label, path in (("WebCore", webcore), ("WebKit", webkit)):
        wanted = wanted_by_file[label]
        if not path.is_file():
            failures.append(f"{path} not found")
            continue
        try:
            blocks = read_legacy_blocks(path)
        except ValueError as error:
            failures.append(f"{path}: cannot read the [[legacy]] blocks: {error}")
            continue
        for name in wanted:
            owners = name_owners(blocks, name)
            if not owners:
                failures.append(
                    f"{path}: {name} appears in no [[legacy]] block; either the patch was not "
                    f"applied, or the entry was dropped instead of gated")
                continue
            if len(owners) > 1:
                where = ", ".join(f"block {ordinal + 1} ({key})" for ordinal, key in owners)
                failures.append(
                    f"{path}: {name} appears {len(owners)} times ({where}); the audit rejects a "
                    f"repeat, and a second ungated copy is the entry the run reports as not used")
                continue
            ordinal, key = owners[0]
            block = blocks[ordinal]
            if key != "symbols":
                failures.append(f"{path}: {name} is in the {key} list of block {ordinal + 1}")
            elif block.get("requires-os") != [GATE]:
                failures.append(
                    f"{path}: {name} sits in block {ordinal + 1} with requires-os = "
                    f"{block.get('requires-os')!r}, not {[GATE]!r}; an ungated entry is compiled in "
                    f"at 16.1 and reported as not used")
            elif "requires" in block:
                failures.append(
                    f"{path}: {name} sits in block {ordinal + 1}, which also carries requires = "
                    f"{block['requires']!r}; the audit reads ENABLE_* from "
                    f"GCC_PREPROCESSOR_DEFINITIONS only")
    return failures


def needs_allowlist(webcore: Path, webkit: Path) -> int:
    """Answer whether an unpatched tree needs the allowlist patch, for the workflow's precheck.

    A ref with neither file runs no audit, and a file that cannot be parsed needs the patch as far as
    this answer goes; the plain run after applying it is what decides whether the patch was enough.
    """
    if not webcore.is_file() and not webkit.is_file():
        print(f"not needed: neither {webcore} nor {webkit} exists at this ref")
        return NOT_NEEDED
    failures = allowlist_failures(webcore, webkit)
    if failures:
        print(f"needed: the three CoreGraphics names are not all gated ({len(failures)} finding(s))")
        for failure in failures:
            print(f"  - {failure}")
        return NEEDED
    print("not needed: all three CoreGraphics names already sit in blocks gated at " + GATE)
    return NOT_NEEDED


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Require HAVE_CGSTYLE_COLORMATRIX_BLUR and "
            "HAVE_COREGRAPHICS_WITH_PDF_AREA_OF_INTEREST_SUPPORT to be off at an iOS 16 deployment "
            "target and on from iOS 17.0, and the three CoreGraphics SPI names those switches stop "
            "importing to be gated behind the same version in both legacy allowlists."
        )
    )
    parser.add_argument("--platform-have", type=Path, help="PlatformHave.h")
    parser.add_argument("--webcore-toml", type=Path, help="WebCore AllowedSPI-legacy.toml")
    parser.add_argument("--webkit-toml", type=Path, help="WebKit AllowedSPI-legacy.toml")
    parser.add_argument(
        "--needs-gate",
        action="store_true",
        help="decide whether an unpatched tree needs the macro patches, for the workflow's precheck",
    )
    parser.add_argument(
        "--needs-allowlist",
        action="store_true",
        help="decide whether an unpatched tree needs the allowlist patch, for the workflow's precheck",
    )
    parser.add_argument(
        "--macro",
        help="restrict a plain --platform-have run to this one macro",
    )
    args = parser.parse_args(argv)

    allowlist_mode = args.webcore_toml is not None or args.webkit_toml is not None
    if allowlist_mode == (args.platform_have is not None):
        parser.error("pass either --platform-have or --webcore-toml/--webkit-toml")
    if allowlist_mode and args.needs_gate:
        parser.error("--needs-gate reads --platform-have")
    if not allowlist_mode and args.needs_allowlist:
        parser.error("--needs-allowlist reads --webcore-toml and --webkit-toml")
    if allowlist_mode and (args.webcore_toml is None or args.webkit_toml is None):
        parser.error("--needs-allowlist and the plain allowlist run read both --webcore-toml and --webkit-toml")
    if args.macro is not None:
        if allowlist_mode:
            parser.error("--macro reads --platform-have")
        if args.needs_gate:
            parser.error("--macro narrows a plain run, not --needs-gate")
        if args.macro not in {macro for macro, _ in MACROS}:
            raise SystemExit(
                f"Error: unknown macro {args.macro}; expected one of "
                + ", ".join(macro for macro, _ in MACROS)
            )

    if allowlist_mode:
        webcore, webkit = args.webcore_toml, args.webkit_toml
        if not webcore.is_file() and not webkit.is_file():
            print(f"SKIP: neither {webcore} nor {webkit} exists at this ref, so this tag runs no "
                  f"CoreGraphics SPI audit")
            return NOT_NEEDED if args.needs_allowlist else 0
        if args.needs_allowlist:
            return needs_allowlist(webcore, webkit)
        failures = allowlist_failures(webcore, webkit)
        if failures:
            for failure in failures:
                print(f"FAIL: {failure}", file=sys.stderr)
            print(f"\nResult: FAIL ({len(failures)} finding(s))", file=sys.stderr)
            return 1
        print(f"OK: the three CoreGraphics names sit once each in symbols blocks gated at {GATE}")
        print("\nResult: PASS")
        return 0

    if not args.platform_have.is_file():
        raise SystemExit(f"Error: {args.platform_have} not found")

    clang = find_clang()
    blocks = {
        macro: extract_block(args.platform_have, macro, require_guard)
        for macro, require_guard in MACROS
        if args.macro is None or macro == args.macro
    }

    if args.needs_gate:
        return needs_gate(blocks, clang)

    if all(block is None for block in blocks.values()):
        if args.macro is not None:
            raise SystemExit(f"Error: {args.platform_have} does not define {args.macro}")
        print(f"SKIP: {args.platform_have} defines neither macro, so there is no arm to select")
        print("\nResult: PASS (skipped)")
        return 0

    failures: list[str] = []
    with tempfile.TemporaryDirectory(prefix="coregraphics-gate-") as tmp:
        work = Path(tmp)
        for macro, block in blocks.items():
            if block is None:
                print(f"skip {macro}: {args.platform_have} does not define it")
                continue
            print(f"== {macro} block from {args.platform_have}")
            print(block.rstrip())
            for label, defines, expected in CASES:
                value, diagnostics = evaluate_block(block, macro, defines, work, clang)
                if not value:
                    failures.append(f"{macro} on {label}: could not evaluate the block ({diagnostics})")
                    print(f"FAIL {macro} {label}: {diagnostics}")
                    continue
                if value != expected:
                    failures.append(f"{macro} on {label}: is {value}, expected {expected}")
                    print(f"FAIL {macro} {label}: {macro} is {value}, expected {expected}")
                else:
                    print(f"ok   {macro} {label}: {macro} is {value}")
            print()

    if failures:
        print(f"\nResult: FAIL ({len(failures)} finding(s))", file=sys.stderr)
        return 1
    print("\nResult: PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
