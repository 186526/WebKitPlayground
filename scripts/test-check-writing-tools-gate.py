#!/usr/bin/env python3
"""Regression tests for scripts/check-writing-tools-gate.py.

Every fixture writes all six files the checker reads, so nothing here touches a WebKit checkout. Most
cases start from the patched shape and break one thing, which is what proves the checker notices that
thing rather than merely passing on a well-formed tree:

  * the patched shape passes and --needs-gate answers 3;
  * the 626 shape fails on each of the three macro blocks, and --needs-gate answers 0;
  * a block keyed on __IPHONE_OS_VERSION_MAX_ALLOWED fails instead of passing, which is the mistake
    the mission's second task names: MAX_ALLOWED asks what the SDK carries, so it is true at a 16.1
    target and clears nothing;
  * a block keyed on a version earlier than the name's introduction fails;
  * the header arm without a version term, keyed on the SDK, or missing its AppKit arm fails;
  * either hoisted implementation moved back inside ENABLE(WRITING_TOOLS) fails, because the public
    property would then be left to auto-synthesis at 16.1;
  * an `#if !ENABLE(WRITING_TOOLS)` arm is not reported, and neither is an unconditional
    supportsAdaptiveImageGlyph declaration -- the two shapes the patches produce;
  * a conditional supportsAdaptiveImageGlyph declaration is reported;
  * the SPI allowlist entry passes with requires = [ "ENABLE_WRITING_TOOLS" ], and fails when that
    clause is missing, names another macro, is negated, or is joined by requires-os or requires-sdk;
  * the two classes leaving one block, losing a name, or appearing twice fail;
  * an allowlist that cannot be parsed, or that names a table array this reader does not know, fails
    closed rather than passing;
  * leaving --allowed-spi out passes, because a ref without the file runs no SPI audit;
  * a tree that leaves -Wunguarded-availability a warning skips --needs-gate: the 18.3.1 shape;
  * a missing file fails closed instead of skipping.

Usage: python3 scripts/test-check-writing-tools-gate.py
"""
from __future__ import annotations

import subprocess
import sys
import tempfile
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent / "check-writing-tools-gate.py"

COMMON_BASE = """\
WK_COMMON_WARNING_CFLAGS = -Wall -Wextra -Wvla -Werror=unguarded-availability -Wthread-safety;
"""

# 18.3.1's CommonBase.xcconfig: same group, no -Werror= sub-option.
COMMON_BASE_WARNING_ONLY = """\
WK_COMMON_WARNING_CFLAGS = -Wall -Wextra -Wvla;
"""

# The patched blocks. Each one is what the two patches put in the tree.
TEXT_CURSOR = """\
#if (!(PLATFORM(IOS) || PLATFORM(MACCATALYST)) || __IPHONE_OS_VERSION_MIN_REQUIRED >= 170400) \\
    && !PLATFORM(APPLETV) && !PLATFORM(WATCHOS) && __has_include(<UIKit/UITextCursorDropPositionAnimator.h>)
#define HAVE_UI_TEXT_CURSOR_DROP_POSITION_ANIMATOR 1
#endif
"""

CONVERSATION_CONTEXT = """\
#if !defined(HAVE_UI_CONVERSATION_CONTEXT) && (PLATFORM(IOS) && __IPHONE_OS_VERSION_MIN_REQUIRED >= 180400)
#define HAVE_UI_CONVERSATION_CONTEXT 1
#endif
"""

WRITING_TOOLS = """\
#if !defined(ENABLE_WRITING_TOOLS) \\
    && ((PLATFORM(MAC) && __MAC_OS_X_VERSION_MIN_REQUIRED >= 150000) || PLATFORM(VISION) \\
    || ((PLATFORM(IOS) || PLATFORM(MACCATALYST)) && __IPHONE_OS_VERSION_MIN_REQUIRED >= 180000))
#define ENABLE_WRITING_TOOLS 1
#endif
"""

PLATFORM_HAVE = f"""\
#pragma once

{TEXT_CURSOR}
{CONVERSATION_CONTEXT}
"""

PLATFORM_ENABLE = f"""\
#pragma once

{WRITING_TOOLS}
"""

# The header's two arms. WK_API_AVAILABLE stays on the declarations because that is the annotation
# clang reads for the diagnostics; only the enclosing condition is under test here.
UIKIT_ARM = """\
#if (TARGET_OS_IOS && __IPHONE_OS_VERSION_MIN_REQUIRED >= 180000) \\
    || (defined(TARGET_OS_VISION) && TARGET_OS_VISION && __VISION_OS_VERSION_MIN_REQUIRED >= 20400)
@property (nonatomic) UIWritingToolsBehavior writingToolsBehavior WK_API_AVAILABLE(ios(18.0), visionos(2.4));
#elif TARGET_OS_OSX && __MAC_OS_X_VERSION_MIN_REQUIRED >= 150000
@property (nonatomic) NSWritingToolsBehavior writingToolsBehavior WK_API_AVAILABLE(macos(15.0));
#endif
"""

CONFIGURATION_HEADER = f"""\
#import <Foundation/Foundation.h>

@property (nonatomic) BOOL supportsAdaptiveImageGlyph WK_API_AVAILABLE(macos(15.0), ios(18.0), visionos(2.0));

{UIKIT_ARM}

@end
"""

# The two properties the patch hoists out of the ENABLE(WRITING_TOOLS) block, then the block itself.
# The empty leading block is there so that a case can move the properties back in by widening it.
CONFIGURATION_SOURCE = """\
#import "config.h"

#if ENABLE(WRITING_TOOLS)
#endif

- (void)setSupportsAdaptiveImageGlyph:(BOOL)supportsAdaptiveImageGlyph
{
    [self _setMultiRepresentationHEICInsertionEnabled:supportsAdaptiveImageGlyph];
}

- (BOOL)supportsAdaptiveImageGlyph
{
    return [self _multiRepresentationHEICInsertionEnabled];
}

#if ENABLE(WRITING_TOOLS)

- (void)setWritingToolsBehavior:(CocoaWritingToolsBehavior)writingToolsBehavior
{
    _pageConfiguration->setWritingToolsBehavior(WebKit::convertToWebWritingToolsBehavior(writingToolsBehavior));
}

#endif // ENABLE(WRITING_TOOLS)

@end
"""

WEB_VIEW_SOURCE = """\
#import "config.h"

- (BOOL)isWritingToolsActive
{
#if ENABLE(WRITING_TOOLS)
    return _page->isWritingToolsActive();
#else
    return NO;
#endif
}

#if ENABLE(WRITING_TOOLS)

#pragma mark - Writing Tools API

- (void)_clearWritingToolsPreservedNodes
{
}

#endif // ENABLE(WRITING_TOOLS)

@end
"""

# The Writing Tools entry from AllowedSPI.toml, one block among others so that a case can show the
# reader walking past a table whose names this check does not read.
ALLOWED_SPI = """\
# SPI used by WebCore on iOS.
# More info: https://github.com/WebKit/WebKit/wiki/Using-SPI-on-Apple-platforms

[[temporary-usage]]
request = "rdar://141698311"
cleanup = "rdar://157890302"
classes = ["AXRemoteElement"]
selectors = [
    { name = "setOnClientSide:", class = "?" },
]

[[temporary-usage]]
request = "rdar://165789536"
cleanup = "rdar://173046822"
# Writing Tools is compiled only inside #if ENABLE(WRITING_TOOLS).
requires = [ "ENABLE_WRITING_TOOLS" ]
classes = [
    "_WTTextEffectManager",
    "_WTTextPreview",
]

[[staging]]
request = "rdar://161241270"
cleanup = "rdar://161241477"
symbols = [
    "CTFontGetUIFontType",
]
requires-sdk = ["iOS <= 26.4"]
"""

failures: list[str] = []


def replace_once(label: str, source: str, old: str, new: str) -> str:
    """Replace `old` once, failing loudly when the fixture no longer contains exactly one of it."""
    if source.count(old) != 1:
        raise SystemExit(f"fixture {label!r}: {old!r} appears {source.count(old)} times, expected 1")
    return source.replace(old, new, 1)


def run(*, platform_have: str = PLATFORM_HAVE, platform_enable: str = PLATFORM_ENABLE,
        configuration_header: str = CONFIGURATION_HEADER,
        configuration_source: str = CONFIGURATION_SOURCE, web_view_source: str = WEB_VIEW_SOURCE,
        common_base: str = COMMON_BASE, allowed_spi: str | None = None,
        arguments: tuple[str, ...] = (), omit: str | None = None) -> subprocess.CompletedProcess[str]:
    """Write one fixture tree and run the checker against it.

    `allowed_spi` is written and passed only when a case gives one, because the flag is optional on
    every ref that has no SPI audit.
    """
    with tempfile.TemporaryDirectory(prefix="writing-tools-gate-test-") as directory:
        root = Path(directory)
        files = {
            "PlatformHave.h": (platform_have, "--platform-have"),
            "PlatformEnableCocoa.h": (platform_enable, "--platform-enable"),
            "WKWebViewConfiguration.h": (configuration_header, "--configuration-header"),
            "WKWebViewConfiguration.mm": (configuration_source, "--configuration-source"),
            "WKWebView.mm": (web_view_source, "--web-view-source"),
            "CommonBase.xcconfig": (common_base, "--common-base-xcconfig"),
        }
        if allowed_spi is not None:
            files["AllowedSPI.toml"] = (allowed_spi, "--allowed-spi")
        arguments_list: list[str] = []
        for name, (text, flag) in files.items():
            path = root / name
            if name == omit:
                path = root / "missing" / name
            else:
                path.write_text(text, encoding="utf-8")
            arguments_list += [flag, str(path)]
        return subprocess.run(
            [sys.executable, str(SCRIPT), *arguments_list, *arguments],
            capture_output=True,
            text=True,
            check=False,
        )


def check(label: str, result: subprocess.CompletedProcess[str], expected_status: int,
          expected: str | tuple[str, ...], absent: str | None = None) -> None:
    combined = result.stdout + result.stderr
    if result.returncode != expected_status:
        failures.append(f"{label}: exit {result.returncode}, expected {expected_status}\n{combined}")
        return
    for fragment in (expected,) if isinstance(expected, str) else expected:
        if fragment not in combined:
            failures.append(f"{label}: {fragment!r} missing from output\n{combined}")
            return
    if absent is not None and absent in combined:
        failures.append(f"{label}: {absent!r} should not be in the output\n{combined}")
        return
    print(f"PASS {label}")


def case(label: str, expected_status: int, expected: str | tuple[str, ...],
         absent: str | None = None, **kwargs) -> None:
    check(label, run(**kwargs), expected_status, expected, absent)


def main() -> int:
    # The patched shape: each block answers the way its own introduction version asks, the header arm
    # follows the macro, and both public properties keep an implementation at 16.1.
    case("the patched tree passes", 0,
         ("ENABLE_WRITING_TOOLS iOS 16.1: is 0", "HAVE_UI_CONVERSATION_CONTEXT iOS 16.1: is 0",
          "HAVE_UI_TEXT_CURSOR_DROP_POSITION_ANIMATOR iOS 16.1: is 0",
          "ok   ENABLE_WRITING_TOOLS answers 0", "Result: PASS"))
    case("the patched tree needs no patch", 3,
         "not needed: the tree already answers the way the deployment targets ask", None,
         arguments=("--needs-gate",))

    # --- the text cursor block --------------------------------------------------------------------
    bare_cursor = replace_once(
        "bare cursor", TEXT_CURSOR,
        "(!(PLATFORM(IOS) || PLATFORM(MACCATALYST)) || __IPHONE_OS_VERSION_MIN_REQUIRED >= 170400)",
        "1")
    case("a text cursor block with no version term fails at 16.1", 1,
         ("HAVE_UI_TEXT_CURSOR_DROP_POSITION_ANIMATOR iOS 16.1: is 1, expected 0",
          "HAVE_UI_TEXT_CURSOR_DROP_POSITION_ANIMATOR macCatalyst 16.1: is 1, expected 0",
          "HAVE_UI_TEXT_CURSOR_DROP_POSITION_ANIMATOR macOS 15: is 1"),
         "Result: PASS", platform_have=f"#pragma once\n\n{bare_cursor}\n{CONVERSATION_CONTEXT}\n")

    # 17.0 would clear UITextCursorView and leave UITextCursorDropPositionAnimator an error, which is
    # why the term has to be the later of the two introductions.
    early_cursor = replace_once("early cursor", TEXT_CURSOR, "170400", "170000")
    case("a text cursor block keyed on 17.0 fails at iOS 17.3", 1,
         "HAVE_UI_TEXT_CURSOR_DROP_POSITION_ANIMATOR iOS 17.3: is 1, expected 0",
         "Result: PASS", platform_have=early_cursor)

    sdk_cursor = replace_once("sdk cursor", TEXT_CURSOR, "__IPHONE_OS_VERSION_MIN_REQUIRED",
                              "__IPHONE_OS_VERSION_MAX_ALLOWED")
    case("a text cursor block keyed on the SDK fails at 16.1", 1,
         "HAVE_UI_TEXT_CURSOR_DROP_POSITION_ANIMATOR iOS 16.1: is 1, expected 0",
         "Result: PASS", platform_have=sdk_cursor)

    # --- the conversation context block -----------------------------------------------------------
    bare_context = replace_once(
        "bare context", CONVERSATION_CONTEXT, " && __IPHONE_OS_VERSION_MIN_REQUIRED >= 180400", "")
    case("a conversation context block with no version term fails at 16.1", 1,
         "HAVE_UI_CONVERSATION_CONTEXT iOS 16.1: is 1, expected 0", "Result: PASS",
         platform_have=bare_context)

    early_context = replace_once("early context", CONVERSATION_CONTEXT, "180400", "180000")
    case("a conversation context block keyed on 18.0 fails at iOS 18.3", 1,
         "HAVE_UI_CONVERSATION_CONTEXT iOS 18.3: is 1, expected 0", "Result: PASS",
         platform_have=early_context)

    sdk_context = replace_once("sdk context", CONVERSATION_CONTEXT, "__IPHONE_OS_VERSION_MIN_REQUIRED",
                               "__IPHONE_OS_VERSION_MAX_ALLOWED")
    case("a conversation context block keyed on the SDK fails at 16.1", 1,
         "HAVE_UI_CONVERSATION_CONTEXT iOS 16.1: is 1, expected 0", "Result: PASS",
         platform_have=sdk_context)

    # --- ENABLE_WRITING_TOOLS ---------------------------------------------------------------------
    # 626's condition, which is the one the build read.
    bare_enable = replace_once(
        "bare enable", WRITING_TOOLS,
        """#if !defined(ENABLE_WRITING_TOOLS) \\
    && ((PLATFORM(MAC) && __MAC_OS_X_VERSION_MIN_REQUIRED >= 150000) || PLATFORM(VISION) \\
    || ((PLATFORM(IOS) || PLATFORM(MACCATALYST)) && __IPHONE_OS_VERSION_MIN_REQUIRED >= 180000))""",
        "#if !defined(ENABLE_WRITING_TOOLS) \\\n    && (PLATFORM(MAC) || PLATFORM(IOS) || PLATFORM(MACCATALYST) || PLATFORM(VISION))")
    case("an unkeyed ENABLE_WRITING_TOOLS fails at 16.1 and macCatalyst 16.1", 1,
         ("ENABLE_WRITING_TOOLS iOS 16.1: is 1, expected 0",
          "ENABLE_WRITING_TOOLS iOS 17.4: is 1, expected 0",
          "ENABLE_WRITING_TOOLS macCatalyst 16.1: is 1, expected 0"),
         "Result: PASS", platform_enable=bare_enable)
    case("an unkeyed ENABLE_WRITING_TOOLS needs the patch", 0, "needed: ", None,
         platform_enable=bare_enable, arguments=("--needs-gate",))

    # 18.3.1's shape, which asks the SDK and therefore stays true at a 16.1 target.
    sdk_enable = replace_once("sdk enable", WRITING_TOOLS, "__IPHONE_OS_VERSION_MIN_REQUIRED",
                              "__IPHONE_OS_VERSION_MAX_ALLOWED")
    case("an ENABLE_WRITING_TOOLS keyed on the SDK fails at 16.1", 1,
         "ENABLE_WRITING_TOOLS iOS 16.1: is 1, expected 0", "Result: PASS",
         platform_enable=sdk_enable)

    # The macOS arm's version term: without it the macro is 1 on macOS 14 while the AppKit arm in the
    # header (which requires 15.0) declares nothing, so the implementation would name an undeclared type.
    unversioned_mac = replace_once("unversioned mac", WRITING_TOOLS,
                                   "PLATFORM(MAC) && __MAC_OS_X_VERSION_MIN_REQUIRED >= 150000",
                                   "PLATFORM(MAC)")
    case("an ENABLE_WRITING_TOOLS with no macOS version term fails at macOS 14", 1,
         "ENABLE_WRITING_TOOLS macOS 14: is 1, expected 0", "Result: PASS",
         platform_enable=unversioned_mac)

    # --- the header arm ---------------------------------------------------------------------------
    # 626's arm is `TARGET_OS_IOS` with no version test, which is where :244:23 was reported.
    bare_header = replace_once(
        "bare header", UIKIT_ARM,
        """#if (TARGET_OS_IOS && __IPHONE_OS_VERSION_MIN_REQUIRED >= 180000) \\
    || (defined(TARGET_OS_VISION) && TARGET_OS_VISION && __VISION_OS_VERSION_MIN_REQUIRED >= 20400)""",
        "#if TARGET_OS_IOS || (defined(TARGET_OS_VISION) && TARGET_OS_VISION && __VISION_OS_VERSION_MIN_REQUIRED >= 20400)")
    case("a header arm with no version test fails at 16.1", 1,
         "UIWritingToolsBehavior writingToolsBehavior iOS 16.1: is 1, expected 0", "Result: PASS",
         configuration_header=CONFIGURATION_HEADER.replace(UIKIT_ARM, bare_header))

    sdk_header = replace_once("sdk header", UIKIT_ARM, "__IPHONE_OS_VERSION_MIN_REQUIRED",
                              "__IPHONE_OS_VERSION_MAX_ALLOWED")
    case("a header arm keyed on the SDK fails at 16.1", 1,
         "UIWritingToolsBehavior writingToolsBehavior iOS 16.1: is 1, expected 0", "Result: PASS",
         configuration_header=CONFIGURATION_HEADER.replace(UIKIT_ARM, sdk_header))

    no_appkit = "\n".join(UIKIT_ARM.splitlines()[:3]) + "\n#endif\n"
    case("dropping the AppKit arm fails rather than passing", 1,
         "the header declares no NSWritingToolsBehavior writingToolsBehavior", "Result: PASS",
         configuration_header=CONFIGURATION_HEADER.replace(UIKIT_ARM, no_appkit))

    # A header that lost the UIKit declaration entirely: the case matrix has nothing to gate, so the
    # checker has to say so instead of passing on a tree that dropped the API.
    case("a header with no UIWritingToolsBehavior declaration fails", 1,
         "the header declares no UIWritingToolsBehavior writingToolsBehavior",
         "Result: PASS", configuration_header=CONFIGURATION_HEADER.replace(UIKIT_ARM, "@end\n"))

    # --- the two hoisted implementations ----------------------------------------------------------
    glyph_in_gate = replace_once(
        "glyph in gate", CONFIGURATION_SOURCE,
        """#if ENABLE(WRITING_TOOLS)
#endif

- (void)setSupportsAdaptiveImageGlyph:(BOOL)supportsAdaptiveImageGlyph
{
    [self _setMultiRepresentationHEICInsertionEnabled:supportsAdaptiveImageGlyph];
}

- (BOOL)supportsAdaptiveImageGlyph
{
    return [self _multiRepresentationHEICInsertionEnabled];
}

""",
        "")
    glyph_in_gate = replace_once(
        "glyph in gate", glyph_in_gate,
        """#if ENABLE(WRITING_TOOLS)

- (void)setWritingToolsBehavior:""",
        """#if ENABLE(WRITING_TOOLS)

- (void)setSupportsAdaptiveImageGlyph:(BOOL)supportsAdaptiveImageGlyph
{
    [self _setMultiRepresentationHEICInsertionEnabled:supportsAdaptiveImageGlyph];
}

- (BOOL)supportsAdaptiveImageGlyph
{
    return [self _multiRepresentationHEICInsertionEnabled];
}

- (void)setWritingToolsBehavior:""")
    case("supportsAdaptiveImageGlyph back inside the gate fails", 1,
         ("-supportsAdaptiveImageGlyph sits inside an ENABLE(WRITING_TOOLS) arm",
          "-setSupportsAdaptiveImageGlyph: sits inside an ENABLE(WRITING_TOOLS) arm"),
         "Result: PASS", configuration_source=glyph_in_gate)
    case("supportsAdaptiveImageGlyph back inside the gate needs the patch", 0, "needed: ", None,
         configuration_source=glyph_in_gate, arguments=("--needs-gate",))

    # An implementation that is gone entirely is also a stated behaviour lost, so it is reported.
    case("a missing supportsAdaptiveImageGlyph implementation fails", 1,
         "no implementation of -supportsAdaptiveImageGlyph exists", "Result: PASS",
         configuration_source=CONFIGURATION_SOURCE.replace(
             """- (BOOL)supportsAdaptiveImageGlyph
{
    return [self _multiRepresentationHEICInsertionEnabled];
}

""", ""))

    active_in_gate = replace_once(
        "active in gate", WEB_VIEW_SOURCE,
        """- (BOOL)isWritingToolsActive
{
#if ENABLE(WRITING_TOOLS)
    return _page->isWritingToolsActive();
#else
    return NO;
#endif
}

#if ENABLE(WRITING_TOOLS)

#pragma mark - Writing Tools API
""",
        """#if ENABLE(WRITING_TOOLS)

#pragma mark - Writing Tools API

- (BOOL)isWritingToolsActive
{
    return _page->isWritingToolsActive();
}
""")
    case("isWritingToolsActive back inside the gate fails", 1,
         "-isWritingToolsActive sits inside an ENABLE(WRITING_TOOLS) arm", "Result: PASS",
         web_view_source=active_in_gate)

    # The hoisted shape keeps an `#if !ENABLE(WRITING_TOOLS)` arm inside the method. That arm holds the
    # method at 16.1, which is what the hoist is for, so the case above must not collapse into "any
    # mention of the macro". This fixture is the patched file plus that arm, and only the glyph side
    # is allowed to be clean.
    negated = replace_once(
        "negated", WEB_VIEW_SOURCE,
        """- (BOOL)isWritingToolsActive
{
#if ENABLE(WRITING_TOOLS)
    return _page->isWritingToolsActive();
#else
    return NO;
#endif
}
""",
        """- (BOOL)isWritingToolsActive
{
#if !ENABLE(WRITING_TOOLS)
    return NO;
#else
    return _page->isWritingToolsActive();
#endif
}
""")
    case("an #if !ENABLE(WRITING_TOOLS) arm is not reported", 0, "Result: PASS", None,
         web_view_source=negated)

    # --- the supportsAdaptiveImageGlyph declaration ------------------------------------------------
    # Both shapes the patch produces: declaration and implementation unconditional. This is the whole
    # point of not closing the macro, so it has to pass.
    case("an unguarded supportsAdaptiveImageGlyph declaration passes", 0, "Result: PASS", None,
         configuration_header=CONFIGURATION_HEADER)

    conditional_glyph = replace_once(
        "conditional glyph", CONFIGURATION_HEADER,
        "@property (nonatomic) BOOL supportsAdaptiveImageGlyph",
        "#if ENABLE(WRITING_TOOLS)\n@property (nonatomic) BOOL supportsAdaptiveImageGlyph")
    conditional_glyph = replace_once(
        "conditional glyph close", conditional_glyph,
        'visionos(2.0));', 'visionos(2.0));\n#endif')
    case("a conditional supportsAdaptiveImageGlyph declaration fails", 1,
         "the BOOL supportsAdaptiveImageGlyph declaration at line", "Result: PASS",
         configuration_header=conditional_glyph)

    estimate = replace_once(
        "estimate", CONFIGURATION_HEADER,
        "@property (nonatomic) BOOL supportsAdaptiveImageGlyph",
        "#if !ENABLE(WRITING_TOOLS)\n@property (nonatomic) BOOL supportsAdaptiveImageGlyph")
    estimate = replace_once("estimate close", estimate, 'visionos(2.0));',
                            'visionos(2.0));\n#endif')
    case("a condition on either side of the declaration fails", 1,
         "the BOOL supportsAdaptiveImageGlyph declaration at line", "Result: PASS",
         configuration_header=estimate)

    # --- the two scopes ----------------------------------------------------------------------------
    # Each patch owns one half of the tree, so each gets its own answer. A tree where only the
    # PlatformHave.h patch landed must still ask for the Writing Tools one, and the reverse too.
    patched_have_only = dict(platform_have=PLATFORM_HAVE, platform_enable=f"#pragma once\n\n{bare_enable}")
    case("the PlatformHave half is clean while the Writing Tools half is not", 3,
         "not needed: PlatformHave.h already answers the way the deployment targets ask",
         None, arguments=("--needs-gate", "--scope", "platform-have"), **patched_have_only)
    case("the Writing Tools half is what the unkeyed macro breaks", 0, "needed: ", None,
         arguments=("--needs-gate", "--scope", "writing-tools"), **patched_have_only)
    case("a bare PlatformHave half needs its own patch", 0, "needed: ", None,
         arguments=("--needs-gate", "--scope", "platform-have"),
         platform_have=f"#pragma once\n\n{bare_cursor}\n{bare_context}\n")
    case("a clean PlatformHave half needs nothing", 3,
         "not needed: PlatformHave.h already answers the way the deployment targets ask", None,
         arguments=("--needs-gate", "--scope", "platform-have"))
    case("a clean Writing Tools half needs nothing", 3,
         "not needed: ENABLE_WRITING_TOOLS already answers the way the deployment targets ask", None,
         arguments=("--needs-gate", "--scope", "writing-tools"))

    # --- the theory --------------------------------------------------------------------------------
    # The 18.3.1 shape: 626's blocks, but its CommonBase.xcconfig leaves -Wunguarded-availability a
    # warning, so nothing is an error there and the patches' hunks do not even locate.
    case("a tree that leaves the group a warning skips", 3,
         "not needed: CommonBase.xcconfig leaves -Wunguarded-availability a warning", None,
         platform_have=f"#pragma once\n\n{bare_cursor}\n{bare_context}\n",
         common_base=COMMON_BASE_WARNING_ONLY, arguments=("--needs-gate",))
    # ...and the plain run over that tree has nothing to verify either, rather than reporting the 626
    # shapes as failures the ref cannot fix.
    case("the plain run over a warning-only tree skips too", 0,
         ("SKIP: CommonBase.xcconfig leaves -Wunguarded-availability a warning",
          "Result: PASS (skipped)"), "Result: FAIL",
         platform_have=f"#pragma once\n\n{bare_cursor}\n{bare_context}\n",
         common_base=COMMON_BASE_WARNING_ONLY)

    # A tree that predates all three macros has nothing to gate, and its header cannot carry any of
    # these names either.
    absent = "#pragma once\n"
    case("a tree with none of the three macros skips", 0,
         ("SKIP: ", "Result: PASS (skipped)"), "Result: FAIL",
         platform_have=absent, platform_enable=absent)
    case("a tree with none of the three macros needs no patch", 3, "not needed: ", None,
         platform_have=absent, platform_enable=absent, arguments=("--needs-gate",))

    # A tree that carries the text cursor macro but no Writing Tools predates the header property, so
    # the header and implementation checks are skipped rather than failed.
    old_tree_header = "#pragma once\n"
    case("a tree with only the text cursor macro still measures it", 1,
         "HAVE_UI_TEXT_CURSOR_DROP_POSITION_ANIMATOR iOS 16.1: is 1, expected 0",
         "FAIL the header declares no UIWritingToolsBehavior", platform_have=bare_cursor,
         platform_enable=old_tree_header, configuration_header=old_tree_header,
         configuration_source=old_tree_header, web_view_source=old_tree_header)

    # --- the SPI allowlist entry -------------------------------------------------------------------
    # ENABLE_WRITING_TOOLS is the same switch the SPI audit reads, so the entry has to carry it. All
    # these cases run with the patched macro blocks, so a finding is about the allowlist alone.
    case("the gated allowlist entry passes", 0,
         ("Result: PASS", "the SPI allowlist entry carries requires = [ \"ENABLE_WRITING_TOOLS\" ]"),
         "Result: FAIL", allowed_spi=ALLOWED_SPI)

    no_requires = replace_once("no requires", ALLOWED_SPI,
                               'requires = [ "ENABLE_WRITING_TOOLS" ]\n', "")
    case("an entry with no requires clause fails", 1,
         "carries requires None", "Result: PASS", allowed_spi=no_requires)

    # A clause naming another macro is a gate the compiler turns on for a different reason, and the
    # two names stay unused whenever ENABLE_WRITING_TOOLS itself is 0.
    other_macro = replace_once("other macro", ALLOWED_SPI, 'requires = [ "ENABLE_WRITING_TOOLS" ]',
                               'requires = [ "HAVE_UI_CONVERSATION_CONTEXT" ]')
    case("an entry gated on another macro fails", 1,
         "carries requires ['HAVE_UI_CONVERSATION_CONTEXT']", "Result: PASS", allowed_spi=other_macro)

    # 18.3.1 writes MAX_ALLOWED for the same reason, and the audit reads a negated clause as "the
    # macro is 0", which would keep the entries active at 18.0.
    negated = replace_once("negated", ALLOWED_SPI, 'requires = [ "ENABLE_WRITING_TOOLS" ]',
                           'requires = [ "!ENABLE_WRITING_TOOLS" ]')
    case("an entry gated on !ENABLE_WRITING_TOOLS fails", 1,
         "carries requires ['!ENABLE_WRITING_TOOLS']", "Result: PASS", allowed_spi=negated)

    # sdkdb.py adds a condition per requires entry, so a second clause keys on something other than
    # the macro and can outlive it.
    with_version = replace_once("with version", ALLOWED_SPI,
                                'requires = [ "ENABLE_WRITING_TOOLS" ]',
                                'requires = [ "ENABLE_WRITING_TOOLS" ]\nrequires-os = ["iOS >= 16.1"]')
    case("an entry that also carries requires-os fails", 1,
         "also carries requires-os = ['iOS >= 16.1']", "Result: PASS", allowed_spi=with_version)

    with_sdk = replace_once("with sdk", ALLOWED_SPI, 'requires = [ "ENABLE_WRITING_TOOLS" ]',
                            'requires = [ "ENABLE_WRITING_TOOLS" ]\nrequires-sdk = ["iOS <= 26.4"]')
    case("an entry that also carries requires-sdk fails", 1,
         "also carries requires-sdk = ['iOS <= 26.4']", "Result: PASS", allowed_spi=with_sdk)

    # One name drifting to the next block leaves two entries, and the clause can only gate one.
    split = replace_once(
        "split", ALLOWED_SPI,
        """classes = [
    "_WTTextEffectManager",
    "_WTTextPreview",
]
""",
        """classes = [
    "_WTTextEffectManager",
]

[[temporary-usage]]
request = "rdar://165789536"
cleanup = "rdar://173046822"
classes = [
    "_WTTextPreview",
]
""")
    case("the two classes split across blocks fails", 1,
         "sits in block", "Result: PASS", allowed_spi=split)

    # A name moved to symbols or selectors leaves the audit reading it against a different kind of
    # declaration, and classes no longer holds both.
    drifted = replace_once("drifted", ALLOWED_SPI,
                           '    "_WTTextPreview",\n]', '    "_WTTextPreview",\n]\nsymbols = ["_WTTextPreview"]')
    case("a class listed a second time in symbols fails", 1,
         "appears 2 times", "Result: PASS", allowed_spi=drifted)

    # The entry still owns both names and still sits in one block, but classes lost one of them: the
    # audit reads classes, so the name filed under another key leaves the entry describing one class
    # where two are used.
    dropped = replace_once("dropped", ALLOWED_SPI,
                           '    "_WTTextPreview",\n]', ']\nsymbols = ["_WTTextPreview"]')
    case("an entry that lost one class fails", 1,
         "lists classes ['_WTTextEffectManager']", "Result: PASS", allowed_spi=dropped)

    # The file the workflow points at can exist and still fail to parse; that is not a reason to
    # pass, because the next audit reads it and stops the build.
    case("an allowlist that cannot be parsed fails", 1,
         "is not a key assignment", "Result: PASS",
         allowed_spi=replace_once("unparseable", ALLOWED_SPI, 'classes = ["AXRemoteElement"]',
                                  "classes = AXRemoteElement"))
    case("an allowlist naming an unknown table fails", 1,
         "is not one this reader knows", "Result: PASS",
         allowed_spi=ALLOWED_SPI.replace("[[staging]]", "[[future-table]]", 1))

    # --- files the workflow points at but the ref does not have -----------------------------------
    case("a missing source fails closed", 1,
         "does not exist, so the gate cannot be checked", "Result: PASS",
         omit="CommonBase.xcconfig")
    case("a missing source cannot be told for --needs-gate", 1,
         "does not exist, so the gate cannot be checked", "not needed:",
         omit="PlatformHave.h", arguments=("--needs-gate",))
    case("a missing web view source fails closed", 1,
         "does not exist, so the gate cannot be checked", "Result: PASS", omit="WKWebView.mm")
    case("a missing allowlist fails closed", 1,
         "does not exist, so whether the audit can still see", "Result: PASS",
         allowed_spi=ALLOWED_SPI, omit="AllowedSPI.toml")
    # Leaving the flag out is not a failure: a ref without the file runs no SPI audit over these two
    # names, which is why the workflow passes it only when the file is there.
    case("leaving --allowed-spi out passes", 0, "Result: PASS", "allowlist")

    if failures:
        print(f"\n{len(failures)} failure(s):", file=sys.stderr)
        for failure in failures:
            print(f"- {failure}", file=sys.stderr)
        return 1
    print("\nall cases pass")
    return 0


if __name__ == "__main__":
    sys.exit(main())
