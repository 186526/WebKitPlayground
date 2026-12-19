#!/usr/bin/env python3
"""Require the Writing Tools, text cursor and conversation context names to be out of a 16.1 build.

CI run 49838223356 stopped `Build` on fourteen `-Wunguarded-availability-new` errors. clang from
Xcode 27.2 targeted arm64e-apple-ios16.1, and every site is a type name in a declaration rather than
a message send, so no runtime test can clear any of them:

  Source/WebKit/UIProcess/API/Cocoa/WKWebViewConfiguration.h:244:23   UIWritingToolsBehavior (18.0)
  WebCore.framework/PrivateHeaders/CocoaWritingToolsTypes.h
      :36:35  UIWritingToolsBehavior                                 (18.0)
      :38:48  UIWritingToolsBehaviorNone                             (18.0)
      :39:51  UIWritingToolsBehaviorDefault                          (18.0)
      :40:51  UIWritingToolsBehaviorLimited                          (18.0)
      :41:52  UIWritingToolsBehaviorComplete                         (18.0)
      :45:51  UIWritingToolsResultPlainText                          (18.0)
      :46:50  UIWritingToolsResultRichText                           (18.0)
      :47:46  UIWritingToolsResultList                               (18.0)
      :48:47  UIWritingToolsResultTable                              (18.0)
  Source/WebKit/UIProcess/ios/WKContentViewInteraction.h:662:22       UITextCursorView (17.0)
  Source/WebKit/UIProcess/ios/WKContentViewInteraction.h:663:15       UITextCursorDropPositionAnimator (17.4)
  Source/WebKit/UIProcess/ios/WKContentViewInteraction.h:1061:64      UIConversationContext (18.4)
  Source/WebKit/UIProcess/API/Cocoa/WKWebViewInternal.h:442:15        UIConversationContext (18.4)

The nine CocoaWritingToolsTypes.h sites sit in a WebCore PrivateHeader, so they are reported once per
translation unit that includes it and gating individual call sites would not reach them. That file
opens with `#if ENABLE(WRITING_TOOLS)`, and so does every consumer of the two aliases, so the switch
that covers all ten of those names is ENABLE_WRITING_TOOLS itself:

  PlatformEnableCocoa.h:1096-1099  626 keys it on PLATFORM(MAC) || PLATFORM(IOS) ||
                                   PLATFORM(MACCATALYST) || PLATFORM(VISION), with no
                                   deployment-target term
  18.3.1 PlatformEnableCocoa.h:1029-1034
                                   keys it on __MAC_OS_X_VERSION_MIN_REQUIRED >= 150000 and
                                   __IPHONE_OS_VERSION_MIN_REQUIRED >= 180000, with
                                   __has_include(<WritingTools/WritingTools.h>)

Two names need a HAVE_* macro of their own, because their consumers already sit inside one:

  PlatformHave.h:1477-1482  626 HAVE_UI_TEXT_CURSOR_DROP_POSITION_ANIMATOR is
                            `!PLATFORM(APPLETV) && !PLATFORM(WATCHOS) && __has_include(...)`, true at
                            every iOS target. WKContentViewInteraction.h:661-664 declares both names
                            as ivar types inside that macro.
  PlatformHave.h:1736-1738  626 HAVE_UI_CONVERSATION_CONTEXT is `!defined(...) && PLATFORM(IOS)`.
                            WKWebViewInternal.h:441-443 and WKContentViewInteraction.h:1060-1062
                            declare the name inside that macro.

`__has_include` decides nothing here: the 27.2 SDK carries both UIKit headers, and an include test
asks whether the SDK has the header rather than whether the deployment target has the name. The
deployment target is what clang checks, and that is what these blocks have to carry. For the same
reason this script never expects `__IPHONE_OS_VERSION_MAX_ALLOWED` to close anything: MAX_ALLOWED
answers "does this SDK carry the name", which is true for all fourteen sites, so a MAX_ALLOWED test is
true at a 16.1 target and clears nothing.

The header declaration is measured separately from the macro. WKWebViewConfiguration.h:240 in 626 is
`#if TARGET_OS_IOS || (defined(TARGET_OS_VISION) && ...)`, which is true at a 16.1 target and is the
one site among the fourteen that the macro does not cover. The patched arm is
`(TARGET_OS_IOS && __IPHONE_OS_VERSION_MIN_REQUIRED >= 180000) || (visionOS 2.4)`, and the macOS
`#elif` arm has to keep answering yes on macOS 15 so nothing is lost on that platform.

Two implementations are hoisted out of the ENABLE(WRITING_TOOLS) block rather than gated, because both
are public API their headers declare with no guard at all, and gating the macro would otherwise delete
them at 16.1:

  WKWebView.h:705              writingToolsActive, implemented at WKWebView.mm:2666 inside the
                               ENABLE(WRITING_TOOLS) block the patch moves it out of
  WKWebViewConfiguration.h:238 supportsAdaptiveImageGlyph, implemented at
                               WKWebViewConfiguration.mm:618-634 in the same position

Losing either would not be a compile error: clang would auto-synthesise the declared property, giving
an ivar and a getter that return 0. That is a silent behaviour change, which is why it is asserted
here rather than left to the build.

Closing the macro has a second effect one stage later. WebCore's SPI audit reads
Configurations/AllowedSPI.toml, where the same two classes are allowed in a [[temporary-usage]] block
with no condition, and webkitapipy answers "allowed class ... is not used" for an allowed name that no
compiled unit imports (sdkdb.py:577-583 yields UnusedAllowedName, reporter.py:71 formats it, and
program.py has --errors on by default). Both references spell the name only as #className inside
objc_getClass at SoftLinking.h:485-511, inside the file body #if ENABLE(WRITING_TOOLS) at
WritingToolsUISoftLink.mm:28 drops, so a 16.1 build imports neither. The patch therefore puts
requires = [ "ENABLE_WRITING_TOOLS" ] on that block, and --allowed-spi asserts it:

  * both names sit once each, in classes, in the same block;
  * that block's requires is exactly [ "ENABLE_WRITING_TOOLS" ];
  * it carries no requires-os and no requires-sdk.

The gate is the macro rather than a version, because the audit reads ENABLE_* from the same
preprocessor defines the compiler saw: generate-platform-args writes every truthy macro into
platform-enabled-swift-args.<arch>.resp and audit-spi reads that back through an @file. A requires-os
clause keys on the audited binary's minos, which follows the deployment target rather than the macro,
so it would stay active on an 18.0 build that passed -DENABLE_WRITING_TOOLS=0 and report both names
unused there. A repeat is rejected because allow.py refuses an item already mentioned under the same
requires list.

Usage:
  scripts/check-writing-tools-gate.py \\
      --platform-have WebKit/Source/WTF/wtf/PlatformHave.h \\
      --platform-enable WebKit/Source/WTF/wtf/PlatformEnableCocoa.h \\
      --configuration-header WebKit/Source/WebKit/UIProcess/API/Cocoa/WKWebViewConfiguration.h \\
      --configuration-source WebKit/Source/WebKit/UIProcess/API/Cocoa/WKWebViewConfiguration.mm \\
      --web-view-source WebKit/Source/WebKit/UIProcess/API/Cocoa/WKWebView.mm \\
      --common-base-xcconfig WebKit/Configurations/CommonBase.xcconfig \\
      --allowed-spi WebKit/Source/WebCore/Configurations/AllowedSPI.toml

  # --allowed-spi is optional: a ref without that file runs no audit over these two names. When it
  # is given it has to be readable, and the workflow passes it only when the file exists.

  # exit 0: every case holds, or the tree defines none of the three macros and has no hoisted
  #         implementation to check (SKIP -- the 18.3.1 tree, which carries neither
  #         CocoaWritingToolsTypes.h nor HAVE_UI_CONVERSATION_CONTEXT)
  # exit 1: a case disagrees, a hoisted implementation sits inside the gate, or a file cannot be read

  scripts/check-writing-tools-gate.py --needs-gate ...
  # exit 0: the tree needs the patches
  # exit 1: the answer cannot be read; the workflow stops on this code rather than reading it as a skip
  # exit 3: nothing to do, so the workflow may skip the patches
"""
from __future__ import annotations

import argparse
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

# --needs-gate's three answers. NOT_NEEDED is distinct from 1 so that a parse failure cannot be
# mistaken for a skip.
NEEDED = 0
CANNOT_TELL = 1
NOT_NEEDED = 3

DIRECTIVE = re.compile(r"\s*#\s*(if|ifdef|ifndef|elif|else|endif)\b")
IF_START = re.compile(r"\s*#\s*if")
ENDIF = re.compile(r"\s*#\s*endif")

# Platform.h spells PLATFORM(x) as `defined WTF_PLATFORM_##x && WTF_PLATFORM_##x`, and the blocks are
# written in terms of PLATFORM, HAVE and ENABLE, so the prologue has to define all three.
#
# __has_include is pinned to 1 because the SDK the gate exists for (Xcode 27.2) carries every header
# these blocks name, and this script runs where those headers do not exist. Leaving it to the host
# would answer a question the build never asks.
PROLOGUE = """\
#define PLATFORM(x) (defined WTF_PLATFORM_##x && WTF_PLATFORM_##x)
#define HAVE(x) (defined HAVE_##x && HAVE_##x)
#define ENABLE(x) (defined ENABLE_##x && ENABLE_##x)
#undef __has_include
#define __has_include(x) 1
"""

IOS = {"WTF_PLATFORM_IOS": "1", "WTF_PLATFORM_IOS_FAMILY": "1", "WTF_PLATFORM_COCOA": "1"}
MACCATALYST = {
    "WTF_PLATFORM_MACCATALYST": "1",
    "WTF_PLATFORM_IOS_FAMILY": "1",
    "WTF_PLATFORM_COCOA": "1",
}
WATCHOS = {"WTF_PLATFORM_WATCHOS": "1", "WTF_PLATFORM_IOS_FAMILY": "1", "WTF_PLATFORM_COCOA": "1"}
TVOS = {"WTF_PLATFORM_APPLETV": "1", "WTF_PLATFORM_IOS_FAMILY": "1", "WTF_PLATFORM_COCOA": "1"}
VISION = {"WTF_PLATFORM_VISION": "1", "WTF_PLATFORM_IOS_FAMILY": "1", "WTF_PLATFORM_COCOA": "1"}
MACOS = {"WTF_PLATFORM_MAC": "1", "WTF_PLATFORM_COCOA": "1"}


def ios(minimum: str) -> dict[str, str]:
    return dict(IOS, __IPHONE_OS_VERSION_MIN_REQUIRED=minimum, __IPHONE_OS_VERSION_MAX_ALLOWED="270200")


def catalyst(minimum: str) -> dict[str, str]:
    return dict(
        MACCATALYST,
        __IPHONE_OS_VERSION_MIN_REQUIRED=minimum,
        __IPHONE_OS_VERSION_MAX_ALLOWED="270200",
    )


# Each case is (label, defines, expected value). The threshold in every expectation is the
# introduction the fourteen errors state.
#
# macCatalyst and visionOS carry no TARGET_OS_* here, and that is deliberate: PlatformLegacy.h:57-70
# sets WTF_PLATFORM_IOS only under OS(IOS), so PLATFORM(IOS) is 0 on both and neither block's iOS term
# can reach them. What each platform answers therefore comes from the term that names it, and the
# macCatalyst case proves PLATFORM(MACCATALYST) is the term that keeps the name out at 16.1; the
# visionOS case proves PLATFORM(VISION) is the term that keeps it in. No __has_include is left for the
# preprocessor to answer, because PROLOGUE pins it; the macOS cases are the ones where that matters.
#
# UITextCursorView is 17.0 but UITextCursorDropPositionAnimator is 17.4, and the two share one macro,
# so that macro's threshold has to be the later of the two or the animator stays an error.
#
# watchOS and tvOS pass __IPHONE_OS_VERSION_MIN_REQUIRED because AvailabilityInternal.h defines it
# there; leaving it undefined would make the identifier evaluate to 0 and hide a real difference. Their
# own version macros are passed for the same reason.
TEXT_CURSOR_CASES = (
    ("iOS 16.1", ios("160100"), "0"),
    ("iOS 17.3", ios("170300"), "0"),
    ("iOS 17.4", ios("170400"), "1"),
    ("iOS 18.0", ios("180000"), "1"),
    ("macCatalyst 16.1", catalyst("160100"), "0"),
    ("macCatalyst 17.4", catalyst("170400"), "1"),
    ("watchOS 9.0", dict(WATCHOS, __IPHONE_OS_VERSION_MIN_REQUIRED="90000", __WATCH_OS_VERSION_MIN_REQUIRED="90000"), "0"),
    ("tvOS 16.1", dict(TVOS, __IPHONE_OS_VERSION_MIN_REQUIRED="90000", __TV_OS_VERSION_MIN_REQUIRED="160100"), "0"),
    ("visionOS 2.4", dict(VISION, __VISION_OS_VERSION_MIN_REQUIRED="24000"), "1"),
    ("macOS 15", dict(MACOS, __MAC_OS_X_VERSION_MIN_REQUIRED="150000"), "1"),
)

CONVERSATION_CONTEXT_CASES = (
    ("iOS 16.1", ios("160100"), "0"),
    ("iOS 18.0", ios("180000"), "0"),
    ("iOS 18.3", ios("180300"), "0"),
    ("iOS 18.4", ios("184000"), "1"),
    ("macCatalyst 18.4", catalyst("184000"), "0"),
    ("watchOS 11.0", dict(WATCHOS, __IPHONE_OS_VERSION_MIN_REQUIRED="90000", __WATCH_OS_VERSION_MIN_REQUIRED="110000"), "0"),
    ("tvOS 18.4", dict(TVOS, __IPHONE_OS_VERSION_MIN_REQUIRED="90000", __TV_OS_VERSION_MIN_REQUIRED="180400"), "0"),
    ("visionOS 2.4", dict(VISION, __VISION_OS_VERSION_MIN_REQUIRED="24000"), "0"),
    ("macOS 15", dict(MACOS, __MAC_OS_X_VERSION_MIN_REQUIRED="150000"), "0"),
)

WRITING_TOOLS_CASES = (
    ("iOS 16.1", ios("160100"), "0"),
    ("iOS 17.4", ios("170400"), "0"),
    ("iOS 18.0", ios("180000"), "1"),
    ("iOS 18.4", ios("184000"), "1"),
    ("macCatalyst 16.1", catalyst("160100"), "0"),
    ("macCatalyst 18.0", catalyst("180000"), "1"),
    ("watchOS 11.0", dict(WATCHOS, __IPHONE_OS_VERSION_MIN_REQUIRED="90000", __WATCH_OS_VERSION_MIN_REQUIRED="110000"), "0"),
    ("tvOS 18.0", dict(TVOS, __IPHONE_OS_VERSION_MIN_REQUIRED="90000", __TV_OS_VERSION_MIN_REQUIRED="180000"), "0"),
    ("visionOS 2.4", dict(VISION, __VISION_OS_VERSION_MIN_REQUIRED="24000"), "1"),
    ("macOS 15", dict(MACOS, __MAC_OS_X_VERSION_MIN_REQUIRED="150000"), "1"),
    ("macOS 14", dict(MACOS, __MAC_OS_X_VERSION_MIN_REQUIRED="140000"), "0"),
    ("macOS 26", dict(MACOS, __MAC_OS_X_VERSION_MIN_REQUIRED="260000"), "1"),
)

# TARGET_OS_* are plain 0/1 macros from TargetConditionals.h, so a case has to supply each one the
# header's condition reads. TARGET_OS_IPHONE is 1 on every UIKit platform including Catalyst.
TARGET_IOS = {"TARGET_OS_IOS": "1", "TARGET_OS_IPHONE": "1", "TARGET_OS_MACCATALYST": "0", "TARGET_OS_OSX": "0"}
TARGET_CATALYST = {"TARGET_OS_IOS": "1", "TARGET_OS_IPHONE": "1", "TARGET_OS_MACCATALYST": "1", "TARGET_OS_OSX": "0"}
TARGET_VISION = {"TARGET_OS_IOS": "0", "TARGET_OS_IPHONE": "1", "TARGET_OS_MACCATALYST": "0", "TARGET_OS_VISION": "1", "TARGET_OS_OSX": "0"}
TARGET_OSX = {"TARGET_OS_IOS": "0", "TARGET_OS_IPHONE": "0", "TARGET_OS_MACCATALYST": "0", "TARGET_OS_OSX": "1"}

UIKIT_PROPERTY = "UIWritingToolsBehavior writingToolsBehavior"
APPKIT_PROPERTY = "NSWritingToolsBehavior writingToolsBehavior"
ADAPTIVE_GLYPH_PROPERTY = "BOOL supportsAdaptiveImageGlyph"

# Each case carries the expectation for the two arms of the #if/#elif chain in the header. The UIKit
# arm is the one that carries UIWritingToolsBehavior, and the AppKit arm carries NSWritingToolsBehavior;
# exactly one of them answers 1 on each platform, and on iOS or Catalyst below 18.0 neither does.
#
# A case that names a UIKit platform also supplies TARGET_OS_IOS and its siblings, because the arm is
# written in terms of TARGET_OS_* rather than PLATFORM. visionOS and macOS carry their own TARGET_*
# terms in the case itself, since their conditions read different macros.
HEADER_CASES = tuple(
    (
        label,
        dict(
            defines,
            **(
                TARGET_CATALYST
                if label.startswith("macCatalyst")
                else TARGET_IOS
                if label.startswith("iOS")
                else {}
            ),
        ),
        uikit,
        appkit,
    )
    for label, defines, uikit, appkit in (
        ("iOS 16.1", ios("160100"), "0", "0"),
        ("iOS 17.4", ios("170400"), "0", "0"),
        ("iOS 18.0", ios("180000"), "1", "0"),
        ("macCatalyst 16.1", catalyst("160100"), "0", "0"),
        ("macCatalyst 18.0", catalyst("180000"), "1", "0"),
        ("visionOS 2.4", dict(VISION, **TARGET_VISION, __VISION_OS_VERSION_MIN_REQUIRED="24000"), "1", "0"),
        ("macOS 15", dict(MACOS, **TARGET_OSX, __MAC_OS_X_VERSION_MIN_REQUIRED="150000"), "0", "1"),
        ("macOS 14", dict(MACOS, **TARGET_OSX, __MAC_OS_X_VERSION_MIN_REQUIRED="140000"), "0", "0"),
    )
)


class Block:
    """One #if/#endif block that defines a macro, with the cases it has to answer."""

    def __init__(self, macro: str, argument: str, cases: tuple) -> None:
        self.macro = macro
        self.argument = argument
        self.cases = cases


TEXT_CURSOR = Block("HAVE_UI_TEXT_CURSOR_DROP_POSITION_ANIMATOR", "platform_have", TEXT_CURSOR_CASES)
CONVERSATION_CONTEXT = Block("HAVE_UI_CONVERSATION_CONTEXT", "platform_have", CONVERSATION_CONTEXT_CASES)
WRITING_TOOLS = Block("ENABLE_WRITING_TOOLS", "platform_enable", WRITING_TOOLS_CASES)

BLOCKS = (TEXT_CURSOR, CONVERSATION_CONTEXT, WRITING_TOOLS)

# The two patches split the tree along this line, and so does the measurement: one patch owns
# PlatformHave.h's two blocks, the other owns ENABLE_WRITING_TOOLS together with the header arm and
# the two hoisted implementations.
SCOPES = {
    "all": BLOCKS,
    "platform-have": (TEXT_CURSOR, CONVERSATION_CONTEXT),
    "writing-tools": (WRITING_TOOLS,),
}

# How each scope names its half of the tree in the one-line answer, so the workflow log says which
# patch the answer is about.
SCOPE_LABEL = {
    "all": "the tree",
    "platform-have": "PlatformHave.h",
    "writing-tools": "ENABLE_WRITING_TOOLS",
}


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


def read_lines(path: Path) -> list[str]:
    """Return the file's lines, exiting 1 with its name when it cannot be read."""
    try:
        return path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError as error:
        print(f"FAIL: cannot read {path}: {error.strerror or error}", file=sys.stderr)
        raise SystemExit(1) from error


def enclosing_if(lines: list[str], target: int) -> tuple[int, int] | None:
    """Return the (start, end) of the outermost #if block holding line `target`, or None.

    Walking outwards rather than stopping at the nearest #if matters for both headers: the block that
    carries a name is often nested one level inside an outer platform test, and the outer test is
    what decides whether the name reaches a given build.

    None means the line sits under no condition at all. That is a shape worth measuring rather than
    rejecting: an unconditional `#define ENABLE_WRITING_TOOLS 1` or an unguarded declaration always
    reaches a 16.1 build, so the case matrix reports it as 1 where 0 was expected.
    """
    start = target
    while start >= 0 and not IF_START.match(lines[start]):
        start -= 1
    if start < 0:
        return None
    depth = 0
    for end in range(start, len(lines)):
        if IF_START.match(lines[end]):
            depth += 1
        elif ENDIF.match(lines[end]):
            depth -= 1
            if depth == 0:
                return start, end
    raise SystemExit(f"Error: the #if block starting at line {start + 1} never closes")


def extract_block(lines: list[str], macro: str) -> str | None:
    """Return the #if/#endif block that defines `macro`, or None when it never defines it.

    Anchored on the #define so a ref that rewords the condition still yields the block the compiler
    reads. None is a legitimate answer: a tree that predates the macro has nothing for the patch to
    change, which is why the caller notes SKIP.

    A define outside every #if comes back as that one line, so the case matrix measures it as an
    unconditional 1 instead of skipping it.
    """
    define = next(
        (index for index, line in enumerate(lines) if line.strip().startswith(f"#define {macro} ")),
        None,
    )
    if define is None:
        return None
    block = enclosing_if(lines, define)
    if block is None:
        return lines[define] + "\n"
    return "\n".join(lines[block[0] : block[1] + 1]) + "\n"


def evaluate_macro(
    block: str, macro: str, defines: dict[str, str], work: Path, label: str, clang: str
) -> tuple[str, str]:
    """Return the value `block` gives `macro` under `defines`, plus clang's diagnostics.

    The block is marked with a bare token after its `#define` and a second token after an `#ifndef` of
    the same macro. The preprocessor drops the `#define` line itself, so only the tokens can say which
    side of the conditions the macro landed on.
    """
    define = f"#define {macro} 1"
    if define not in block:
        return "", f"the block never defines {macro} as 1"
    marked = block.replace(define, f"{define}\nW3_MACRO_SET", 1)
    result = preprocess(
        PROLOGUE + marked + f"#ifndef {macro}\nW3_MACRO_UNSET\n#endif\n",
        defines,
        work,
        f"macro-{macro}",
        clang,
    )
    if result.returncode != 0:
        return "", result.stderr.strip() or f"clang exited {result.returncode}"
    if "W3_MACRO_SET" in result.stdout:
        return "1", result.stderr.strip()
    if "W3_MACRO_UNSET" in result.stdout:
        return "0", result.stderr.strip()
    return "", "clang produced neither marker"


def preprocess(
    text: str, defines: dict[str, str], work: Path, name: str, clang: str
) -> subprocess.CompletedProcess[str]:
    """Write `text` to a probe and preprocess it under `defines`."""
    source = work / f"probe-{name}.c"
    source.write_text(text, encoding="utf-8")
    arguments = [clang, "-E", "-P", "-x", "c", str(source)]
    arguments += [f"-D{key}={value}" for key, value in defines.items()]
    return subprocess.run(arguments, capture_output=True, text=True, check=False)


def compare_cases(
    block_text: str, block: Block, clang: str, work: Path
) -> tuple[list[str], list[str]]:
    """Return (failures, notes) for one macro block across its cases."""
    failures: list[str] = []
    notes: list[str] = []
    for label, defines, expected in block.cases:
        value, diagnostics = evaluate_macro(block_text, block.macro, defines, work, label, clang)
        if not value:
            failures.append(f"{block.macro} {label}: could not be evaluated ({diagnostics})")
        elif value != expected:
            failures.append(f"{block.macro} {label}: is {value}, expected {expected}")
        else:
            notes.append(f"{block.macro} {label}: is {value}")
    return failures, notes


def header_arm(lines: list[str], declaration: str) -> list[str] | None:
    """Return the lines that decide whether `declaration` is declared, or None when absent.

    A declaration under an #if comes back as that block. One under no condition comes back as the
    declaration line alone, so the case matrix measures it as present everywhere rather than
    crashing: an unguarded UIWritingToolsBehavior is exactly the 626 defect.
    """
    site = next(
        (index for index, line in enumerate(lines) if declaration in line and line.lstrip().startswith("@property")),
        None,
    )
    if site is None:
        return None
    block = enclosing_if(lines, site)
    if block is None:
        return [lines[site]]
    return lines[block[0] : block[1] + 1]


def evaluate_declaration(
    block: str, declaration: str, defines: dict[str, str], clang: str, work: Path, name: str
) -> tuple[str, str]:
    """Return whether `declaration` survives `block` under `defines`, plus clang's diagnostics."""
    if declaration not in block:
        return "", f"the block does not hold {declaration}"
    marked = block.replace(
        next(line for line in block.splitlines() if declaration in line),
        next(line for line in block.splitlines() if declaration in line) + "\nW3_DECLARED",
        1,
    )
    result = preprocess(PROLOGUE + marked, defines, work, name, clang)
    if result.returncode != 0:
        return "", result.stderr.strip() or f"clang exited {result.returncode}"
    return ("1" if "W3_DECLARED" in result.stdout else "0"), result.stderr.strip()


def header_findings(lines: list[str], clang: str, work: Path) -> tuple[list[str], list[str]]:
    """Return (failures, notes) for the two writingToolsBehavior declarations and the glyph property."""
    failures: list[str] = []
    notes: list[str] = []
    uikit = header_arm(lines, UIKIT_PROPERTY)
    appkit = header_arm(lines, APPKIT_PROPERTY)
    if uikit is None:
        failures.append(
            f"the header declares no {UIKIT_PROPERTY}, so the iOS arm the patch gates is gone and "
            f"the check would pass on a tree that dropped the API"
        )
        return failures, notes
    if appkit is None:
        # The AppKit arm is what the macOS term in ENABLE_WRITING_TOOLS exists to preserve. Losing it
        # would drop writingToolsBehavior on macOS with no warning, so its absence is a finding
        # rather than a reason to skip the macOS cases.
        failures.append(
            f"the header declares no {APPKIT_PROPERTY}, so macOS 15 loses the property the macOS "
            f"term in ENABLE_WRITING_TOOLS keeps in step"
        )
        return failures, notes
    block = "\n".join(uikit) + "\n"
    appkit_block = "\n".join(appkit) + "\n"
    for label, defines, expected_uikit, expected_appkit in HEADER_CASES:
        value, diagnostics = evaluate_declaration(
            block, UIKIT_PROPERTY, defines, clang, work, f"uikit-{label}"
        )
        if not value:
            failures.append(f"{UIKIT_PROPERTY} {label}: could not be evaluated ({diagnostics})")
        elif value != expected_uikit:
            failures.append(
                f"{UIKIT_PROPERTY} {label}: is {value}, expected {expected_uikit}"
            )
        else:
            notes.append(f"{UIKIT_PROPERTY} {label}: is {value}")
        value, diagnostics = evaluate_declaration(
            appkit_block, APPKIT_PROPERTY, defines, clang, work, f"appkit-{label}"
        )
        if not value:
            failures.append(f"{APPKIT_PROPERTY} {label}: could not be evaluated ({diagnostics})")
        elif value != expected_appkit:
            failures.append(
                f"{APPKIT_PROPERTY} {label}: is {value}, expected {expected_appkit}"
            )
    return failures, notes


def frames(lines: list[str]) -> list[list[str]]:
    """Return the open #if conditions at each line, in file order.

    A continuation line carries the frames of the directive it continues, and a line that is itself a
    continuation opens nothing.
    """
    stack: list[str] = []
    open_frames: list[list[str]] = []
    continuing = False
    for text in lines:
        if continuing:
            open_frames.append(list(stack))
            continuing = text.rstrip().endswith("\\")
            continue
        directive = DIRECTIVE.match(text)
        if directive is None:
            open_frames.append(list(stack))
            continue
        keyword = directive.group(1)
        if keyword in ("if", "ifdef", "ifndef"):
            stack.append(text.strip())
        elif keyword == "elif":
            if stack:
                stack[-1] = text.strip()
        elif keyword == "else":
            if stack:
                stack[-1] = f"#else of {stack[-1]}"
        elif keyword == "endif":
            if stack:
                stack.pop()
        open_frames.append(list(stack))
        continuing = text.rstrip().endswith("\\")
    return open_frames


WRITING_TOOLS_TEST = re.compile(r"ENABLE\s*\(\s*WRITING_TOOLS\s*\)")


def gated_by_writing_tools(frame: list[str]) -> bool:
    """Return True when one of the open conditions is a positive ENABLE(WRITING_TOOLS) test.

    Only a positive mention counts. An `#if !ENABLE(WRITING_TOOLS)` arm keeps a declaration at 16.1,
    which is exactly what the hoist is for, so it must not be reported.
    """
    for condition in frame:
        if condition.startswith("#else of") or condition.startswith("#ifndef"):
            continue
        if WRITING_TOOLS_TEST.search(condition) and not re.search(
            r"!\s*ENABLE\s*\(\s*WRITING_TOOLS\s*\)|ENABLE\s*\(\s*WRITING_TOOLS\s*\)\s*==\s*0",
            condition,
        ):
            return True
    return False


IMPLEMENTATION = re.compile(r"^-\s*\(\s*[^)]*\)\s*{selector}")


def hoisted_findings(lines: list[str], selector: str, label: str) -> list[str]:
    """Return findings when the implementation of `selector` sits inside ENABLE(WRITING_TOOLS).

    Both selectors are implementations of public properties their headers declare with no guard, so a
    16.1 build that loses them would leave each property to auto-synthesis: an ivar and a getter that
    return 0, with no warning. A declared API losing its stated implementation is what this checks.
    """
    pattern = re.compile(IMPLEMENTATION.pattern.format(selector=re.escape(selector)))
    sites = [number for number, text in enumerate(lines, 1) if pattern.match(text)]
    if not sites:
        return [f"no implementation of -{selector} exists, so {label} has no stated behaviour"]
    open_frames = frames(lines)
    return [
        f"-{selector} sits inside an ENABLE(WRITING_TOOLS) arm at line {number}: "
        f"{lines[number - 1].strip()}; {label} is declared with no guard, so a 16.1 build would "
        f"leave it to auto-synthesis"
        for number in sites
        if gated_by_writing_tools(open_frames[number - 1])
    ]


def adaptive_glyph_findings(lines: list[str]) -> list[str]:
    """Return findings when the supportsAdaptiveImageGlyph declaration sits under any condition.

    The property is public API with no API_AVAILABLE version gate beyond its own annotation, and both
    its implementation and its declaration are unconditional in the tree the patch produces. A
    condition here would mean the declaration and the implementation disagree about which builds get
    the property.
    """
    sites = [
        number
        for number, text in enumerate(lines, 1)
        if ADAPTIVE_GLYPH_PROPERTY in text and text.lstrip().startswith("@property")
    ]
    if not sites:
        return [f"the header declares no {ADAPTIVE_GLYPH_PROPERTY} property"]
    open_frames = frames(lines)
    return [
        f"the {ADAPTIVE_GLYPH_PROPERTY} declaration at line {number} sits under a condition: "
        f"{lines[number - 1].strip()}; its implementation is unconditional, so the two would "
        f"disagree about which builds get the property"
        for number in sites
        if open_frames[number - 1]
    ]


def check(
    args: argparse.Namespace, clang: str, work: Path
) -> tuple[list[str], list[str], int]:
    """Return (failures, notes, number of macro blocks measured).

    Zero blocks means the tree carries none of the macros this scope reads, so none of the names the
    matching patch gates can be declared there and there is nothing to measure. That is the only
    shape that skips entirely, and it is decided before anything else is measured.

    `--scope` splits the measurement the way the two patches split the tree: the text cursor and
    conversation context blocks live in PlatformHave.h, and Writing Tools carries the macro plus the
    header arm and the two hoisted implementations. Each patch therefore has its own answer, which
    is what lets the workflow give each one its own flag.

    A tree that carries the text cursor macro but not ENABLE_WRITING_TOOLS predates Writing Tools,
    so it declares neither writingToolsBehavior nor the two properties the patches hoist. Only the
    macro that is there is measured; the header and implementation checks are noted as skipped.
    """
    failures: list[str] = []
    notes: list[str] = []
    present = 0
    writing_tools: str | None = None

    blocks = SCOPES[args.scope]
    for block in blocks:
        path = getattr(args, block.argument)
        text = extract_block(read_lines(path), block.macro)
        if text is None:
            notes.append(f"SKIP {block.macro}: {path} never defines it")
            continue
        present += 1
        if block is WRITING_TOOLS:
            writing_tools = text
        block_failures, block_notes = compare_cases(text, block, clang, work)
        failures += block_failures
        notes += block_notes

    if not present:
        return [], notes, 0
    if args.scope == "platform-have":
        return failures, notes, present
    if writing_tools is None:
        notes.append(
            f"SKIP the header and implementation checks: {args.platform_enable} never defines "
            f"ENABLE_WRITING_TOOLS"
        )
        return failures, notes, present

    header_lines = read_lines(args.configuration_header)
    header_failures, header_notes = header_findings(header_lines, clang, work)
    failures += header_failures
    notes += header_notes
    failures += adaptive_glyph_findings(header_lines)

    for selector, path, label in (
        ("isWritingToolsActive", args.web_view_source, "WKWebView.h:705 writingToolsActive"),
        (
            "supportsAdaptiveImageGlyph",
            args.configuration_source,
            "WKWebViewConfiguration.h:238 supportsAdaptiveImageGlyph",
        ),
        (
            "setSupportsAdaptiveImageGlyph:",
            args.configuration_source,
            "WKWebViewConfiguration.h:238 supportsAdaptiveImageGlyph",
        ),
    ):
        failures += hoisted_findings(read_lines(path), selector, label)

    # --allowed-spi is left out on a ref without the file, because such a ref runs no audit over these
    # names. When the workflow passes it the file exists, and an unreadable one is a finding rather
    # than a skip: it is the same file the audit reads, so silence there would hide the entries.
    if args.allowed_spi is not None:
        failures += allowed_spi_findings(args.allowed_spi)

    return failures, notes, present


ALLOWED_SPI_BLOCK = re.compile(r"^\s*\[\[([A-Za-z][A-Za-z0-9_-]*)\]\]\s*$")
# The only table kinds this file uses. An array of any other name is a shape the audit would read and
# this reader cannot, so it fails closed instead of being walked past.
ALLOWED_SPI_TABLES = {"temporary-usage", "staging", "not-web-essential"}
ALLOWED_SPI_KEY = re.compile(r"^\s*([A-Za-z][A-Za-z0-9-]*)\s*=\s*\[(.*)$")
ALLOWED_SPI_SCALAR = re.compile(r'^\s*[A-Za-z][A-Za-z0-9-]*\s*=\s*"[^"]*"\s*$')
ALLOWED_SPI_QUOTED = re.compile(r'"([^"]*)"')
ALLOWED_SPI_GATE = "ENABLE_WRITING_TOOLS"
WRITING_TOOLS_CLASSES = ("_WTTextEffectManager", "_WTTextPreview")


def allowed_spi_blocks(lines: list[str]) -> list[dict[str, list[str]]]:
    """Read the flat table arrays of AllowedSPI.toml into one dict of string lists per table.

    Written by hand rather than with tomllib because the CI runner's python3 is 3.9 and tomllib
    arrived in 3.11. Only the shapes this file uses are understood: a table header, and keys assigned
    a bracketed list of quoted strings. Anything else raises ValueError, so a shape this reader does
    not understand fails closed instead of being skipped over.
    """
    blocks: list[dict[str, list[str]]] = []
    index = 0
    while index < len(lines):
        header = ALLOWED_SPI_BLOCK.match(lines[index])
        if header is None:
            index += 1
            continue
        if header.group(1) not in ALLOWED_SPI_TABLES:
            raise ValueError(
                f"line {index + 1}: table array {header.group(1)!r} is not one this reader knows")
        block: dict[str, list[str]] = {}
        index += 1
        while index < len(lines) and not ALLOWED_SPI_BLOCK.match(lines[index]):
            line = lines[index]
            if not line.strip() or line.lstrip().startswith("#"):
                index += 1
                continue
            assignment = ALLOWED_SPI_KEY.match(line)
            if assignment is None:
                # request and cleanup are plain strings in every block; they say nothing this check
                # reads, so they are accepted and dropped. Anything else is a shape the reader does
                # not understand, and fails closed.
                if ALLOWED_SPI_SCALAR.match(line):
                    index += 1
                    continue
                raise ValueError(f"line {index + 1}: {line.strip()!r} is not a key assignment")
            key, rest = assignment.group(1), assignment.group(2)
            depth = 1 + rest.count("[") - rest.count("]")
            body = [rest]
            end = index
            while depth > 0:
                end += 1
                if end >= len(lines):
                    raise ValueError(f"line {index + 1}: list {key} is never closed")
                body.append(lines[end].split("#", 1)[0])
                depth += body[-1].count("[") - body[-1].count("]")
            block[key] = ALLOWED_SPI_QUOTED.findall(" ".join(body))
            index = end + 1
        blocks.append(block)
    return blocks


def allowed_spi_findings(toml: Path) -> list[str]:
    """Return every requirement the two Writing Tools entries break, empty when the block is gated.

    The audit answers "allowed class ... is not used" for an allowed name that no compiled unit
    imports, so a 16.1 build that compiles neither reference fails PhaseScriptExecution "Audit SPI
    use" unless the entry says which builds it applies to. Both names therefore have to sit once
    each, in classes, in one block whose requires is exactly [ "ENABLE_WRITING_TOOLS" ], and that
    block must carry neither requires-os nor requires-sdk: those key on other quantities, and a
    version clause would leave the entry active on a build that turned the macro off by hand.
    """
    try:
        lines = toml.read_text(encoding="utf-8").splitlines()
    except OSError as error:
        return [f"cannot read {toml}: {error.strerror or error}"]
    try:
        blocks = allowed_spi_blocks(lines)
    except ValueError as error:
        return [f"{toml}: cannot read the table arrays: {error}"]

    owners: dict[str, list[tuple[int, str]]] = {name: [] for name in WRITING_TOOLS_CLASSES}
    for ordinal, block in enumerate(blocks):
        for key in ("classes", "selectors", "symbols"):
            for item in block.get(key, ()):
                if item in owners:
                    owners[item].append((ordinal, key))

    failures: list[str] = []
    for name, sites in owners.items():
        if not sites:
            failures.append(
                f"{toml}: {name} appears in no allowed table; either the patch was not applied, or "
                f"the entry was dropped instead of gated")
        elif len(sites) > 1:
            where = ", ".join(f"block {ordinal + 1} ({key})" for ordinal, key in sites)
            failures.append(
                f"{toml}: {name} appears {len(sites)} times ({where}); allow.py refuses an item "
                f"already mentioned under the same requires list, and a second ungated copy is the "
                f"entry the audit reports as not used")
    if failures:
        return failures

    ordinal = owners[WRITING_TOOLS_CLASSES[0]][0][0]
    other = owners[WRITING_TOOLS_CLASSES[1]][0][0]
    if other != ordinal:
        failures.append(
            f"{toml}: {WRITING_TOOLS_CLASSES[0]} sits in block {ordinal + 1} and "
            f"{WRITING_TOOLS_CLASSES[1]} in block {other + 1}; one requires clause cannot gate both, "
            f"and allow.py would see two separate entries")
        return failures
    block = blocks[ordinal]
    if block.get("classes") != list(WRITING_TOOLS_CLASSES):
        failures.append(
            f"{toml}: block {ordinal + 1} lists classes {block.get('classes')!r}, not "
            f"{list(WRITING_TOOLS_CLASSES)!r}; the two names belong to one entry")
    if block.get("requires") != [ALLOWED_SPI_GATE]:
        failures.append(
            f"{toml}: block {ordinal + 1} carries requires {block.get('requires')!r}, not "
            f"{[ALLOWED_SPI_GATE]!r}; without it the audit reports both classes as not used at a "
            f"16.1 target")
    for key in ("requires-os", "requires-sdk"):
        if key in block:
            failures.append(
                f"{toml}: block {ordinal + 1} also carries {key} = {block[key]!r}; that clause keys "
                f"on something other than the macro the compiler read, so the entry would stay "
                f"active on a build that passed -DENABLE_WRITING_TOOLS=0")
    return failures


def promotes_unguarded_availability(lines: list[str]) -> bool:
    """Return True when this tree turns -Wunguarded-availability into an error.

    The fourteen sites are errors only because Configurations/CommonBase.xcconfig lists
    -Werror=unguarded-availability in WK_COMMON_WARNING_CFLAGS. 626 does at line 119; 18.3.1 does
    not at line 62, which is why scripts/check-workflow-anchors.py and the workflow's own downgrade
    gate read this same flag from this same file. Where the group is a warning, a 16.1 target
    compiles these names and prints diagnostics rather than stopping, so there is no gate to add
    and the patches' hunks do not even locate on that tree's lines.
    """
    return any(
        re.search(r"(?<!-Wno)-Werror=unguarded-availability(?![\w-])", line) for line in lines
    )


def needs_gate(args: argparse.Namespace, clang: str) -> int:
    """Answer whether an unpatched ref needs the patches, for the workflow's precheck loop.

    The answer is read from the tree, never from a ref name, so a tag and a commit sha decide the same
    question the same way. Three codes, kept distinct on purpose: sharing one between "no gate needed"
    and "could not tell" would let the precheck loop read a parse failure as a legitimate skip and
    build for hours before the compile stops.
    """
    if not promotes_unguarded_availability(read_lines(args.common_base_xcconfig)):
        print(
            "not needed: CommonBase.xcconfig leaves -Wunguarded-availability a warning, so these "
            "names cannot stop a 16.1 build"
        )
        return NOT_NEEDED
    with tempfile.TemporaryDirectory(prefix="writing-tools-gate-") as tmp:
        failures, _, present = check(args, clang, Path(tmp))
    if not present:
        print(f"not needed: {SCOPE_LABEL[args.scope]} defines none of the macros this patch gates")
        return NOT_NEEDED
    if not failures:
        print(f"not needed: {SCOPE_LABEL[args.scope]} already answers the way the deployment targets ask")
        return NOT_NEEDED
    for failure in failures:
        print(f"needed: {failure}")
    return NEEDED


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Require the Writing Tools names to be out of a 16.1 build while the two public "
            "properties that share their block keep an implementation there."
        )
    )
    parser.add_argument("--platform-have", type=Path, required=True, help="PlatformHave.h")
    parser.add_argument("--platform-enable", type=Path, required=True, help="PlatformEnableCocoa.h")
    parser.add_argument(
        "--configuration-header", type=Path, required=True, help="WKWebViewConfiguration.h"
    )
    parser.add_argument(
        "--configuration-source", type=Path, required=True, help="WKWebViewConfiguration.mm"
    )
    parser.add_argument("--web-view-source", type=Path, required=True, help="WKWebView.mm")
    parser.add_argument(
        "--common-base-xcconfig",
        type=Path,
        required=True,
        help="Configurations/CommonBase.xcconfig, which decides whether the group is an error",
    )
    parser.add_argument(
        "--allowed-spi",
        type=Path,
        help=(
            "Source/WebCore/Configurations/AllowedSPI.toml, whose Writing Tools entry has to carry "
            "requires = [ \"ENABLE_WRITING_TOOLS\" ]; omit it on a ref without that file"
        ),
    )
    parser.add_argument(
        "--needs-gate",
        action="store_true",
        help="decide whether an unpatched tree needs the patches, for the workflow's precheck",
    )
    parser.add_argument(
        "--scope",
        choices=tuple(SCOPES),
        default="all",
        help="measure one patch's half of the tree; --needs-gate answers for that half alone",
    )
    args = parser.parse_args(argv)

    for path in (
        args.platform_have,
        args.platform_enable,
        args.configuration_header,
        args.configuration_source,
        args.web_view_source,
        args.common_base_xcconfig,
    ):
        if not path.is_file():
            print(f"FAIL: {path} does not exist, so the gate cannot be checked", file=sys.stderr)
            return 1
    if args.allowed_spi is not None and not args.allowed_spi.is_file():
        print(
            f"FAIL: {args.allowed_spi} does not exist, so whether the audit can still see the two "
            f"Writing Tools classes cannot be checked",
            file=sys.stderr,
        )
        return 1

    clang = find_clang()
    if args.needs_gate:
        return needs_gate(args, clang)
    if not promotes_unguarded_availability(read_lines(args.common_base_xcconfig)):
        # Nothing here can stop a build, so there is no gate to verify. This is the 18.3.1 tree:
        # its blocks are the 626 blame and its hoisted implementations sit inside the macro, but its
        # CommonBase.xcconfig leaves the group a warning, and the patches' hunks do not even locate.
        print(
            "SKIP: CommonBase.xcconfig leaves -Wunguarded-availability a warning, so these names "
            "cannot stop a 16.1 build"
        )
        print("\nResult: PASS (skipped)")
        return 0

    print(f"== {args.platform_have}")
    print(f"== {args.platform_enable}")
    if args.scope != "platform-have":
        print(f"== {args.configuration_header}")
    with tempfile.TemporaryDirectory(prefix="writing-tools-gate-") as tmp:
        failures, notes, found = check(args, clang, Path(tmp))
    for note in notes:
        print(f"   {note}")
    if not found:
        print(f"SKIP: {SCOPE_LABEL[args.scope]} defines none of the macros this patch gates")
        print("\nResult: PASS (skipped)")
        return 0
    for failure in failures:
        print(f"FAIL {failure}")
    if failures:
        print(f"\nResult: FAIL ({len(failures)} finding(s))", file=sys.stderr)
        return 1
    if args.scope != "writing-tools":
        print(
            "ok   HAVE_UI_TEXT_CURSOR_DROP_POSITION_ANIMATOR answers 0 at every iOS and macCatalyst "
            "target below 17.4 and HAVE_UI_CONVERSATION_CONTEXT answers 0 below 18.4, while each "
            "stays 1 on the platforms its name was introduced for"
        )
    if args.scope != "platform-have":
        print(
            "ok   ENABLE_WRITING_TOOLS answers 0 at an iOS 16.1 target and 1 at 18.0, the "
            "writingToolsBehavior declaration follows it, both public properties keep an "
            "implementation at 16.1"
            + (
                ", and the SPI allowlist entry carries requires = [ \"ENABLE_WRITING_TOOLS\" ]"
                if args.allowed_spi is not None
                else ""
            )
        )
    print("\nResult: PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
