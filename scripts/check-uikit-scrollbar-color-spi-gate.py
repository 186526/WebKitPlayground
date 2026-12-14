#!/usr/bin/env python3
"""Require HAVE_UIKIT_SCROLLBAR_COLOR_SPI to stay off below iOS 26.0, where UIKit does not implement the four selectors.

Source/WTF/wtf/PlatformHave.h:1800-1805 in the 626 tree defines the macro for every iOS, macCatalyst,
watchOS and tvOS build with no deployment-target test, and five files use the four UIScrollView
indicator-color selectors it guards:

  * WebKit/UIProcess/API/ios/WKWebViewIOS.mm:1079-1089, inside -[WKWebView
    _updateScrollViewForTransaction:]. -[WKWebView _didCommitLayerTree:...] calls that method at
    :1279, so every layer tree commit reaches the two setters, and the block is not inside
    BEGIN_BLOCK_OBJC_EXCEPTIONS.
  * WebKit/UIProcess/RemoteLayerTree/ios/ScrollingTreeScrollingNodeDelegateIOS.mm:463-481, in the
    ScrollingStateNode::Property::ScrollbarColor branch. That block is inside
    BEGIN_BLOCK_OBJC_EXCEPTIONS, so the throw is logged instead of terminating the process, and the
    preference that reaches it defaults to on: UnifiedWebPreferences.yaml:1108-1115 gives
    CSSScrollbarColorEnabled the WebKit-side default defaultScrollbarColorEnabled(), which
    WebPreferencesDefaultValues.cpp:500-507 answers true precisely when this macro is set.
  * Six lines reading the two getters, in ScrollingTreeFrameScrollingNodeRemoteIOS.mm:178 and :180,
    ScrollingTreeOverflowScrollingNodeIOS.mm:107 and :109, and WKWebViewTestingIOS.mm:378 and :380.

Every one of those lines already sits inside #if HAVE(UIKIT_SCROLLBAR_COLOR_SPI). What was missing was
the deployment-target term: at IPHONEOS_DEPLOYMENT_TARGET=16.1 the macro was 1, so all eight sends
and all six reads compiled against selectors the device does not implement. The gate is the macro,
because one rewrite removes every line at once. The respondsToSelector: arm M85 adds inside the
WKWebViewIOS.mm block stays as a second line of defence for a tree that forces the macro on; this
checker accepts either form and reports which one each send carries.

Measured 2026-12-13 on iPad14,4 at mobile@<device-ip> (Darwin 22.1.0, iOS 16.1) with
/var/jb/usr/bin/python3 and ctypes against /usr/lib/libobjc.A.dylib:

  -[UIScrollView _setHorizontalScrollIndicatorColor:]   respondsToSelector: false,
                                                        class_getInstanceMethod NULL
  -[UIScrollView _setVerticalScrollIndicatorColor:]     same
  -[UIScrollView _horizontalScrollIndicatorColor]       same (getter of the same property)
  -[UIScrollView _verticalScrollIndicatorColor]         same
  -[UIScrollView setBounces:]                           respondsToSelector: true — positive control

The version is 26.0, not 17.0. WebKitLibraries/SDKDBs/iphoneos/UIKitCore.partial.sdkdb records no
introduced: date for these four at all, but the same SDKDB records the sibling liquid-glass selectors
with "introduced": "26", PlatformHave.h:1769-1776 already keys HAVE_LIQUID_GLASS on a 260000
deployment target, and the AppKit twin block at :1795-1798 keys HAVE_APPKIT_SCROLLBAR_COLOR_SPI on
__MAC_OS_X_VERSION_MIN_REQUIRED >= 260000. The 18.3.1 tree at .tmp183/wk183 has no
HAVE_UIKIT_SCROLLBAR_COLOR_SPI and no scrollbar colour code at all, so there is no upstream shape to
copy and the version gate is the only correct fix.

patches/ios16-uikit-scrollbar-color-spi-deployment-gate.patch rewrites the block as

  #if !defined(HAVE_UIKIT_SCROLLBAR_COLOR_SPI) \\
      && (((PLATFORM(IOS) || PLATFORM(MACCATALYST)) && __IPHONE_OS_VERSION_MIN_REQUIRED >= 260000) \\
      || (PLATFORM(WATCHOS) && __WATCH_OS_VERSION_MIN_REQUIRED >= 260000) \\
      || (PLATFORM(APPLETV) && __TV_OS_VERSION_MIN_REQUIRED >= 260000))

which keeps the existing !defined guard and the four platform arms and adds the version term each
one needs. Turning the macro off does not disturb the SPI audit either:
Source/WebKit/Configurations/AllowedSPI.toml:251-259 registers the four names with requires =
["HAVE_UIKIT_SCROLLBAR_COLOR_SPI"], sdkdb.py stores that as a condition_chain row when the allowlist
loads, _materialize_active_conditions walks the chain and keeps an entry in active_cond only when
every condition holds, and _query_allowed_imports keeps a row only under HAVING allow_found > 0. A
name whose macro is absent from the defines is therefore never reported as unused.

Usage:
  scripts/check-uikit-scrollbar-color-spi-gate.py --platform-have WebKit/Source/WTF/wtf/PlatformHave.h

  # exit 0: every deployment-target case answers the way iOS 26 asks, or the tree never defines the
  #         macro (SKIP)
  # exit 1: a case disagrees, the block cannot be read, or PlatformHave.h is missing

  scripts/check-uikit-scrollbar-color-spi-gate.py --platform-have ... --source-root WebKit/Source

  # also walks the five files above and reports every line that uses one of the four selectors: one
  # row per line, naming the file and line number. A line passes when it sits inside a macro block
  # that answers 0 at iOS 16.1; a line that sits outside the block, or that compiles because the
  # unpatched block answers 1 at 16.1, is a finding. A send that is also behind
  # respondsToSelector: says so in its row.

  scripts/check-uikit-scrollbar-color-spi-gate.py --needs-gate --platform-have ...
  # exit 0: the tree needs the patch
  # exit 1: the answer cannot be read
  # exit 3: nothing to do, so the workflow may skip the patch
"""
from __future__ import annotations

import argparse
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

MACRO = "HAVE_UIKIT_SCROLLBAR_COLOR_SPI"

# --needs-gate's three answers. NOT_NEEDED is distinct from 1 so that a parse failure cannot be
# mistaken for a skip.
NEEDED = 0
CANNOT_TELL = 1
NOT_NEEDED = 3

# (label, defines, expected value). Each entry carries exactly the WTF_PLATFORM_* macros
# PlatformLegacy.h defines for that platform, so no term is supplied that the real build would not
# supply. 16.1 is the deployment target this build ships; 17.0 and 25.0 are the two versions a reader
# might expect the feature to appear on, and neither the device readings nor the SDK database date
# the selectors there; 26.0 is where the sibling UIKit APIs the same SDKDB records carry
# "introduced": "26" begin, and where the AppKit twin block already sits. macOS 26 is present as a
# negative case: this macro is not for AppKit, so the macOS arm must stay off whatever the target.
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
        "macOS 26",
        {"WTF_PLATFORM_MAC": "1", "WTF_PLATFORM_COCOA": "1", "__MAC_OS_X_VERSION_MIN_REQUIRED": "260000"},
        "0",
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

PROLOGUE = """\
#define WTF_PLATFORM_GUARD_AGAINST_INDIRECT_INCLUSION 1
#define HAVE(x) (defined HAVE_##x && HAVE_##x)
#define PLATFORM(x) (defined WTF_PLATFORM_##x && WTF_PLATFORM_##x)
"""

# The five files that use the four selectors, relative to --source-root. The order is the one the
# checker prints, so the two send blocks come before the three read sites.
SITE_SOURCES: tuple[str, ...] = (
    "WebKit/UIProcess/API/ios/WKWebViewIOS.mm",
    "WebKit/UIProcess/RemoteLayerTree/ios/ScrollingTreeScrollingNodeDelegateIOS.mm",
    "WebKit/UIProcess/RemoteLayerTree/ios/ScrollingTreeFrameScrollingNodeRemoteIOS.mm",
    "WebKit/UIProcess/RemoteLayerTree/ios/ScrollingTreeOverflowScrollingNodeIOS.mm",
    "WebKit/UIProcess/API/ios/WKWebViewTestingIOS.mm",
)

# A send or a read is `[receiver selector...]`. The `@selector(...)` spellings in a capability test
# are not sends: the character before the selector there is `(`, not whitespace, so the pattern
# cannot match them. The two setter alternatives come first so a setter line is never read as its
# getter.
SITE_PATTERN = re.compile(
    r"\[[^\[\]]*\s"
    r"(_setHorizontalScrollIndicatorColor:|_setVerticalScrollIndicatorColor:"
    r"|_horizontalScrollIndicatorColor|_verticalScrollIndicatorColor)"
)

CONDITIONAL = re.compile(r"^\s*#\s*(if|ifdef|ifndef|elif|else|endif)\b(.*)$")
# The macro may be spelled HAVE(UIKIT_SCROLLBAR_COLOR_SPI) or HAVE_UIKIT_SCROLLBAR_COLOR_SPI;
# Platform.h expands the first to the second, and a patch is free to write either.
GUARD = re.compile(r"HAVE\s*\(\s*UIKIT_SCROLLBAR_COLOR_SPI\s*\)|\bHAVE_UIKIT_SCROLLBAR_COLOR_SPI\b")


class Site:
    """One source line that uses one of the four selectors."""

    __slots__ = ("relative", "line", "selector", "kind", "in_macro", "guarded")

    def __init__(self, relative: str, line: int, selector: str, kind: str, in_macro: bool, guarded: bool):
        self.relative = relative
        self.line = line
        self.selector = selector
        self.kind = kind
        self.in_macro = in_macro
        self.guarded = guarded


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


def case_defines(label: str) -> dict[str, str]:
    for case_label, defines, _ in CASES:
        if case_label == label:
            return defines
    raise SystemExit(f"Error: no {label} case in the table")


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
    line or an earlier defining block would win. The patch and README both promise the guard, so the
    checker has to see it. `#ifndef MACRO` is the same guard written the other way.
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


def blank_comments(text: str) -> str:
    """Replace comment characters with spaces, keeping offsets and newlines unchanged.

    The comments around the patched blocks name `-[UIScrollView _setHorizontalScrollIndicatorColor:]`
    and its twin, so a scan for message sends finds comment text unless the comments are blanked
    first. Blanking rather than removing keeps every offset, and therefore every line number this
    script prints, equal to the file's.
    """
    characters = list(text)
    index = 0
    while index < len(text):
        character = text[index]
        if character in "\"'":
            index += 1
            while index < len(text):
                if text[index] == "\\":
                    index += 2
                    continue
                if text[index] == character:
                    index += 1
                    break
                if text[index] == "\n":
                    break
                index += 1
            continue
        if character == "/" and index + 1 < len(text) and text[index + 1] == "/":
            while index < len(text) and text[index] != "\n":
                characters[index] = " "
                index += 1
            continue
        if character == "/" and index + 1 < len(text) and text[index + 1] == "*":
            characters[index] = " "
            characters[index + 1] = " "
            index += 2
            while index < len(text):
                if text[index] == "*" and index + 1 < len(text) and text[index + 1] == "/":
                    characters[index] = " "
                    characters[index + 1] = " "
                    index += 2
                    break
                if text[index] != "\n":
                    characters[index] = " "
                index += 1
            continue
        index += 1
    return "".join(characters)


def macro_block(text: str) -> tuple[int, int] | None:
    """Return the offsets of the `#if`/`#endif` pair that tests MACRO, or None when there is none."""
    lines = text.splitlines(keepends=True)
    offsets = [0]
    for line in lines:
        offsets.append(offsets[-1] + len(line))
    for index, line in enumerate(lines):
        if not re.match(r"^[ \t]*#[ \t]*if\b", line):
            continue
        if not GUARD.search(line):
            continue
        depth = 1
        for following in range(index + 1, len(lines)):
            directive = re.match(r"^[ \t]*#[ \t]*(if|ifdef|ifndef|endif)\b", lines[following])
            if not directive:
                continue
            if directive.group(1) == "endif":
                depth -= 1
                if depth == 0:
                    return offsets[index], offsets[following + 1]
            else:
                depth += 1
        return None
    return None


def selector_tests(region: str, sender: str) -> list[int]:
    """Return the offsets of every respondsToSelector: test naming `sender`."""
    pattern = rf"respondsToSelector\s*:\s*@selector\s*\(\s*{re.escape(sender)}\s*\)"
    return [match.start() for match in re.finditer(pattern, region)]


def match_brace(text: str, opening: int) -> int | None:
    """Return the offset of the `}` matching the `{` at `opening`, or None when it never closes."""
    depth = 0
    for index in range(opening, len(text)):
        if text[index] == "{":
            depth += 1
        elif text[index] == "}":
            depth -= 1
            if depth == 0:
                return index
    return None


def guarded_ranges(region: str, test: int) -> list[tuple[int, int]]:
    """Return the offset ranges the capability test at `test` protects.

    Two shapes count. The block shape puts the sends in the braces the test's `if` opens, so the
    whole brace range is protected. The `&&` shape keeps them in the same condition, so the rest of
    that statement is protected. The patched site is the block shape.
    """
    ranges: list[tuple[int, int]] = []
    index = test
    depth = 0
    while index < len(region):
        character = region[index]
        if character in "([":
            depth += 1
        elif character in ")]":
            depth = max(0, depth - 1)
        elif depth == 0 and character == "{":
            end = match_brace(region, index)
            if end is not None:
                ranges.append((index, end))
            break
        elif depth == 0 and character in ";}":
            break
        index += 1
    statement_end = region.find(";", test)
    if statement_end >= 0:
        brace_after_test = region.find("{", test, statement_end)
        limit = brace_after_test if brace_after_test >= 0 else statement_end
        ranges.append((test, limit))
    return ranges


def behind_responds_to_selector(region: str, offset: int, sender: str) -> bool:
    """Whether the send of `sender` at `offset` runs only where that setter exists."""
    return any(
        start <= offset < end
        for test in selector_tests(region, sender)
        for start, end in guarded_ranges(region, test)
    )


def scan_file(source_root: Path, relative: str) -> list[Site]:
    """Return one Site per line in `relative` that uses one of the four selectors."""
    path = source_root / relative
    if not path.is_file():
        return []
    code = blank_comments(path.read_text(encoding="utf-8", errors="replace"))
    block = macro_block(code)
    region = "" if block is None else code[block[0] : block[1]]
    sites: list[Site] = []
    seen: set[tuple[int, str]] = set()
    branches: list[str] = []
    in_macro = False
    offset = 0
    for number, line in enumerate(code.splitlines(keepends=True), 1):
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
            # A line inside the block is protected only when the branch it sits in names the macro.
            in_macro = any(GUARD.search(branch) for branch in branches)
            offset += len(line)
            continue
        for match in SITE_PATTERN.finditer(line):
            selector = match.group(1)
            if (number, selector) in seen:
                continue
            seen.add((number, selector))
            kind = "send" if selector.endswith(":") else "read"
            guarded = False
            if block is not None and kind == "send":
                relative_offset = offset + match.start() - block[0]
                if 0 <= relative_offset < len(region):
                    guarded = behind_responds_to_selector(region, relative_offset, selector)
            sites.append(Site(relative, number, selector, kind, in_macro, guarded))
        offset += len(line)
    return sites


def scan_sites(source_root: Path) -> list[Site]:
    sites: list[Site] = []
    for relative in SITE_SOURCES:
        sites.extend(scan_file(source_root, relative))
    return sites


def missing_sites(source_root: Path) -> list[str]:
    """Return every SITE_SOURCES file that does not exist under `source_root`.

    A listed file that is gone from a tree that still defines the macro is a finding, not an empty
    scan: the gate cannot see the lines it exists to check, and the old empty answer read as a pass.
    The whole missing --source-root already fails closed, so this covers the layer below it.
    """
    return [relative for relative in SITE_SOURCES if not (source_root / relative).is_file()]


def site_findings(sites: list[Site], macro_value_at_device: str) -> list[str]:
    """Return one finding per line that compiles at the shipped 16.1 deployment target.

    A line passes when it sits inside a macro block that answers 0 at 16.1: the preprocessor then
    removes it, whatever selector it names. A line outside the block compiles at every target. A line
    inside a block that answers 1 at 16.1 compiles there, and that is the unpatched shape.
    """
    findings: list[str] = []
    for site in sites:
        location = f"{site.relative}:{site.line}"
        if not site.in_macro:
            findings.append(f"{location}: {site.selector} sits outside every {MACRO} block")
        elif macro_value_at_device == "1":
            findings.append(
                f"{location}: {site.selector} compiles at iOS 16.1, which does not implement it, "
                f"because {MACRO} is 1 there"
            )
        elif macro_value_at_device == "":
            findings.append(f"{location}: cannot tell whether {MACRO} removes the line at iOS 16.1")
    return findings


def report_sites(missing: list[str], sites: list[Site], macro_value_at_device: str,
                 source_root: Path) -> list[str]:
    """Print one row per read file and per absent file, and return the findings.

    An absent listed file is a finding: its lines cannot be checked, so the run cannot certify them.
    The one sentence that would claim coverage, "no line uses any of the four selectors", is printed
    only when every listed file was read; with any file absent the report says which file is gone and
    never speaks about the whole set.
    """
    findings = site_findings(sites, macro_value_at_device)
    for relative in missing:
        findings.append(f"{relative}: not found under {source_root}, so its use of the four selectors "
                        f"is not checked")
        print(f"FAIL {relative}: not found under {source_root}, so its use of the four selectors "
              f"is not checked")
    for site in sites:
        location = f"{site.relative}:{site.line}"
        if not site.in_macro:
            print(f"FAIL {location}: {site.selector} sits outside every {MACRO} block")
        elif macro_value_at_device == "1":
            print(
                f"FAIL {location}: {site.selector} compiles at iOS 16.1, which does not implement "
                f"it, because {MACRO} is 1 there"
            )
        elif macro_value_at_device == "":
            print(f"FAIL {location}: cannot tell whether {MACRO} removes the line at iOS 16.1")
        elif site.guarded:
            print(f"ok   {location}: {site.selector} is compiled out at iOS 16.1 and behind respondsToSelector:")
        else:
            print(f"ok   {location}: {site.selector} is compiled out at iOS 16.1")
    if not sites and not missing:
        print("ok   no line uses any of the four selectors")
    elif not sites and len(missing) == len(SITE_SOURCES):
        print(f"FAIL no listed source file exists under {source_root}")
    return findings


def report_absent_when_skipped(missing: list[str], source_root: Path) -> None:
    """Say which listed files are absent in a tree that never defines the macro.

    The 18.3.1 tree has neither the macro nor the five files, and the patch cannot apply there, so an
    absent file is expected rather than a finding. The note keeps the absence visible so a reader of
    a PASS (skipped) run is not told the scan covered a file that is not in the tree.
    """
    for relative in missing:
        print(f"note: {relative} is not under {source_root}, and {MACRO} is never defined, so there "
              f"is nothing to check there")


def needs_gate(header: Path, source_root: Path | None, clang: str) -> int:
    """Answer whether an unpatched ref needs the patch, for the workflow's precheck loop.

    The answer is read from the tree, never from a ref name, so a tag and a commit sha decide the
    same question the same way. Three codes, kept distinct on purpose: sharing one between "no gate
    needed" and "could not tell" would let the precheck loop read a parse failure as a legitimate
    skip and build for hours before the device aborts.

    A listed file that is absent while the header still defines the macro is CANNOT_TELL: the gate
    cannot say whether that file holds a send. In the 18.3.1 shape, where no macro exists, the file is
    legitimately absent and only a note is printed.
    """
    block = extract_block(header)
    if block is not None:
        with tempfile.TemporaryDirectory(prefix="uikit-scrollbar-color-gate-") as tmp:
            failures, _ = compare_cases(block, clang, Path(tmp))
        if failures:
            for failure in failures:
                print(f"needed: {failure}")
            return NEEDED
    missing = missing_sites(source_root) if source_root is not None else []
    sites: list[Site] = []
    if source_root is not None:
        sites = scan_sites(source_root)
        if block is None:
            value = ""
        else:
            with tempfile.TemporaryDirectory(prefix="uikit-scrollbar-color-gate-") as tmp:
                value, _ = evaluate_block(block, case_defines("iOS 16.1"), Path(tmp), clang)
        findings = site_findings(sites, value)
        if findings:
            for finding in findings:
                print(f"needed: {finding}")
            return NEEDED
    if block is not None and missing:
        for relative in missing:
            print(f"cannot tell: {relative} is not under {source_root}, so it cannot be checked for "
                  f"a use of the four selectors")
        return CANNOT_TELL
    if block is None:
        print(f"not needed: {header} never defines {MACRO}")
    else:
        print("not needed: every deployment-target case already answers the way iOS 26 asks")
    if source_root is not None:
        if missing:
            report_absent_when_skipped(missing, source_root)
        if sites:
            print("not needed: every use of the four selectors is compiled out at iOS 16.1")
        elif len(missing) == len(SITE_SOURCES):
            print(f"not needed: no listed source file exists under {source_root}")
        elif missing:
            print(f"not needed: only {len(SITE_SOURCES) - len(missing)} of the {len(SITE_SOURCES)} "
                  f"listed source files were read under {source_root}")
        else:
            print(f"not needed: no listed source file under {source_root} uses the four selectors")
    return NOT_NEEDED


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            f"Require {MACRO} to be off below iOS 26.0, where UIKit implements neither the two "
            "indicator-color setters nor the two getters."
        )
    )
    parser.add_argument("--platform-have", type=Path, required=True, help="PlatformHave.h")
    parser.add_argument(
        "--source-root",
        type=Path,
        help="WebKit/Source, to report every line that uses one of the four selectors",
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

    sites = scan_sites(args.source_root) if args.source_root is not None else []
    missing = missing_sites(args.source_root) if args.source_root is not None else []
    block = extract_block(args.platform_have)
    if block is None:
        print(f"SKIP: {args.platform_have} never defines {MACRO}, so there is no arm to select")
        if missing:
            report_absent_when_skipped(missing, args.source_root)
        findings = site_findings(sites, "")
        if findings:
            print("FAIL: a line uses one of the four selectors in a tree that never defines the macro:")
            for finding in findings:
                print(f"  {finding}")
            sys.stdout.flush()
            print("\nResult: FAIL", file=sys.stderr)
            return 1
        print("\nResult: PASS (skipped)")
        return 0

    print(f"== {MACRO} block from {args.platform_have}")
    print(block.rstrip())

    failures: list[str] = []
    with tempfile.TemporaryDirectory(prefix="uikit-scrollbar-color-gate-") as tmp:
        case_failures, passes = compare_cases(block, clang, Path(tmp))
        failures.extend(case_failures)
        for failure in case_failures:
            print(f"FAIL {failure}")
        for passed in passes:
            print(f"ok   {passed}")
        macro_value_at_device, _ = evaluate_block(block, case_defines("iOS 16.1"), Path(tmp), clang)

    if args.source_root is not None:
        print(f"== the four UIScrollView selectors under {args.source_root}")
        failures.extend(report_sites(missing, sites, macro_value_at_device, args.source_root))

    if failures:
        sys.stdout.flush()
        print(f"\nResult: FAIL ({len(failures)} finding(s))", file=sys.stderr)
        return 1
    print("\nResult: PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
