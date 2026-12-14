#!/usr/bin/env python3
"""Regression tests for scripts/check-cgalphagate-deployment-gates.py.

The first case is the shape the patches remove: the three 626 conditions, written out as the tree
ships them, must fail. Every later case changes one thing about a passing tree, so a failure names
the part that stopped being checked.

The threshold cases matter most. HAVE_CG_PATH_CONTINUOUS_ROUNDED_RECT is 18.0 upstream, while
HAVE_CTFONTMANAGER_CREATEMEMORYSAFEFONTDESCRIPTORFROMDATA and HAVE_IOSURFACE_ALPHA_CHANNEL_MODE are
26.0 because no upstream commit records their version. A table that quietly moved one number would
still pass every consumer and allowlist check, so these cases read the numbers back through clang
instead of comparing text.

Two cases pin the negated-arm scan. `#if !HAVE(X)` and `#ifndef HAVE_X` open the arm where the macro
is 0, which is where the symbol is missing, so a reference there is unguarded. The `#ifdef` case is
the counterpart the grouped pattern has to keep accepting.

Every fixture writes its own PlatformHave.h, consumers and allowlists into a temporary directory, so
nothing here reads a WebKit checkout.

Usage: python3 scripts/test-check-cgalphagate-deployment-gates.py
"""
from __future__ import annotations

import subprocess
import sys
import tempfile
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent / "check-cgalphagate-deployment-gates.py"

PROLOGUE = """\
#pragma once

#define WTF_PLATFORM_GUARD_AGAINST_INDIRECT_INCLUSION 1
#define HAVE(x) (defined HAVE_##x && HAVE_##x)
#define PLATFORM(x) (defined WTF_PLATFORM_##x && WTF_PLATFORM_##x)

"""

# `{watch}` is the watchOS arm or nothing, so one template writes both the patched shape and the
# shape a patch that kept the arm would produce.
IOSURFACE_BLOCK = """\
#if !defined(HAVE_IOSURFACE_ALPHA_CHANNEL_MODE) \\
    && ((PLATFORM(MAC) && __MAC_OS_X_VERSION_MIN_REQUIRED >= {iosurface_mac}) \\
    || ((PLATFORM(IOS) || PLATFORM(MACCATALYST)) && __IPHONE_OS_VERSION_MIN_REQUIRED >= {iosurface_ios}) \\
    || (PLATFORM(VISION) && __VISION_OS_VERSION_MIN_REQUIRED >= {iosurface_vision}) \\
{watch}    || (PLATFORM(APPLETV) && __TV_OS_VERSION_MIN_REQUIRED >= {iosurface_tv}))
#define HAVE_IOSURFACE_ALPHA_CHANNEL_MODE 1
#endif

"""

ANY_COCOA_BLOCK = """\
#if !defined(HAVE_{macro}) \\
    && ((PLATFORM(MAC) && __MAC_OS_X_VERSION_MIN_REQUIRED >= {mac}) \\
    || ((PLATFORM(IOS) || PLATFORM(MACCATALYST)) && __IPHONE_OS_VERSION_MIN_REQUIRED >= {ios}) \\
    || (PLATFORM(VISION) && __VISION_OS_VERSION_MIN_REQUIRED >= {vision}) \\
    || (PLATFORM(WATCHOS) && __WATCH_OS_VERSION_MIN_REQUIRED >= {watch}) \\
    || (PLATFORM(APPLETV) && __TV_OS_VERSION_MIN_REQUIRED >= {tv}))
#define HAVE_{macro} 1
#endif

"""

CT_MACRO = "CTFONTMANAGER_CREATEMEMORYSAFEFONTDESCRIPTORFROMDATA"
CG_MACRO = "CG_PATH_CONTINUOUS_ROUNDED_RECT"

WATCH_ARM = "    || (PLATFORM(WATCHOS) && __WATCH_OS_VERSION_MIN_REQUIRED >= 260000) \\\n"

THRESHOLDS = {
    "iosurface_mac": 260000,
    "iosurface_ios": 260000,
    "iosurface_vision": 260000,
    "iosurface_tv": 260000,
    "watch": "",
    "ct_mac": 260000,
    "ct_ios": 260000,
    "ct_vision": 260000,
    "ct_watch": 260000,
    "ct_tv": 260000,
    "cg_mac": 150000,
    "cg_ios": 180000,
    "cg_vision": 20000,
    "cg_watch": 110000,
    "cg_tv": 180000,
}


def patched_header(**overrides: object) -> str:
    values = dict(THRESHOLDS, **overrides)
    return (
        PROLOGUE
        + IOSURFACE_BLOCK.format(**values)
        + ANY_COCOA_BLOCK.format(
            macro=CT_MACRO,
            mac=values["ct_mac"],
            ios=values["ct_ios"],
            vision=values["ct_vision"],
            watch=values["ct_watch"],
            tv=values["ct_tv"],
        )
        + ANY_COCOA_BLOCK.format(
            macro=CG_MACRO,
            mac=values["cg_mac"],
            ios=values["cg_ios"],
            vision=values["cg_vision"],
            watch=values["cg_watch"],
            tv=values["cg_tv"],
        )
    )


# The three 626 conditions, verbatim apart from line wrapping.
UNPATCHED_HEADER = PROLOGUE + """\
#if PLATFORM(COCOA) && !PLATFORM(WATCHOS)
#define HAVE_IOSURFACE_ALPHA_CHANNEL_MODE 1
#endif

#if PLATFORM(COCOA)
#define HAVE_CTFONTMANAGER_CREATEMEMORYSAFEFONTDESCRIPTORFROMDATA 1
#endif

#if !defined(HAVE_CG_PATH_CONTINUOUS_ROUNDED_RECT) && PLATFORM(COCOA)
#define HAVE_CG_PATH_CONTINUOUS_ROUNDED_RECT 1
#endif
"""

# The 18.3.1 tree defines none of the three, so every patch is skipped there.
ABSENT_HEADER = PROLOGUE + """\
#if PLATFORM(COCOA)
#define HAVE_SOMETHING_ELSE 1
#endif
"""

CONSUMERS = {
    "WebCore/PAL/pal/spi/cg/CoreGraphicsSPI.h": """\
#pragma once
#if HAVE(CG_PATH_CONTINUOUS_ROUNDED_RECT)
extern "C" void CGPathAddContinuousRoundedRect(CGMutablePathRef, const CGAffineTransform *,
                                              CGFloat, CGFloat, const CGSize *, CGPathDrawingMode);
#endif
""",
    "WebCore/platform/graphics/cg/PathCG.cpp": """\
void PathCG::addRoundedRect(const FloatRoundedRect &rect)
{
#if HAVE(CG_PATH_CONTINUOUS_ROUNDED_RECT)
    CGPathAddContinuousRoundedRect(m_path.get(), nullptr, rect.x(), rect.y(), rect.size(),
                                   kCGPathFill);
#else
    CGPathAddRoundedRect(m_path.get(), nullptr, rect.rect(), 0, 0);
#endif
}
""",
    "WebCore/PAL/pal/spi/cf/CoreTextSPI.h": """\
#pragma once
#if HAVE(CTFONTMANAGER_CREATEMEMORYSAFEFONTDESCRIPTORFROMDATA)
extern "C" CTFontDescriptorRef CTFontManagerCreateMemorySafeFontDescriptorFromData(CFDataRef);
extern "C" FPFontRef FPFontCreateMemorySafeFontsFromData(CFDataRef, CFDictionaryRef);
#endif
""",
    "WebCore/platform/graphics/coretext/FontCustomPlatformDataCoreText.cpp": """\
std::unique_ptr<FontCustomPlatformData> createFromData(const SharedBuffer &buffer)
{
#if HAVE(CTFONTMANAGER_CREATEMEMORYSAFEFONTDESCRIPTORFROMDATA)
    auto descriptor = adoptCF(CTFontManagerCreateMemorySafeFontDescriptorFromData(buffer.data()));
    auto fonts = adoptCF(FPFontCreateMemorySafeFontsFromData(buffer.data(), nullptr));
    return std::unique_ptr<FontCustomPlatformData>(new FontCustomPlatformData(WTFMove(fonts)));
#else
    return createFromFontBuffer(buffer);
#endif
}
""",
    "WTF/wtf/spi/cocoa/IOSurfaceSPI.h": """\
#pragma once
#if HAVE(IOSURFACE_ALPHA_CHANNEL_MODE)
WTF_EXTERN_C_BEGIN
extern NSString *const kIOSurfaceAlphaChannelMode;
extern NSString *const kIOSurfaceAlphaChannelMode_PremultipliedAlpha;
extern NSString *const kIOSurfaceAlphaChannelMode_StraightAlpha;
WTF_EXTERN_C_END
#endif
""",
    "WebCore/platform/graphics/cocoa/IOSurface.mm": """\
void IOSurface::setAlphaChannelMode(bool premultiplied)
{
#if HAVE(IOSURFACE_ALPHA_CHANNEL_MODE)
    auto mode = premultiplied ? kIOSurfaceAlphaChannelMode_PremultipliedAlpha
                              : kIOSurfaceAlphaChannelMode_StraightAlpha;
    IOSurfaceSetValue(m_ioSurface.get(), kIOSurfaceAlphaChannelMode, mode);
#endif
}
""",
}

LEGACY_PATCHED = """\
[[legacy]]
requires = [ "HAVE_CG_PATH_CONTINUOUS_ROUNDED_RECT" ]
symbols = [
    "CGPathAddContinuousRoundedRect",
]

[[legacy]]
requires = [ "HAVE_CTFONTMANAGER_CREATEMEMORYSAFEFONTDESCRIPTORFROMDATA" ]
symbols = [
    "CTFontManagerCreateMemorySafeFontDescriptorFromData",
]
"""

LEGACY_UNCONDITIONAL = """\
[[legacy]]
symbols = [
    "CGPathAddContinuousRoundedRect",
]

[[legacy]]
symbols = [
    "CTFontManagerCreateMemorySafeFontDescriptorFromData",
]
"""

SPI_PATCHED = """\
[[temporary-usage]]
requires = [ "HAVE_IOSURFACE_ALPHA_CHANNEL_MODE" ]
symbols = [
    "kIOSurfaceAlphaChannelMode",
    "kIOSurfaceAlphaChannelMode_PremultipliedAlpha",
    "kIOSurfaceAlphaChannelMode_StraightAlpha",
]

[[temporary-usage]]
requires = [ "HAVE_CTFONTMANAGER_CREATEMEMORYSAFEFONTDESCRIPTORFROMDATA" ]
symbols = [
    "FPFontCreateMemorySafeFontsFromData",
]
"""

SPI_UNCONDITIONAL = """\
[[temporary-usage]]
symbols = [
    "kIOSurfaceAlphaChannelMode",
    "kIOSurfaceAlphaChannelMode_PremultipliedAlpha",
    "kIOSurfaceAlphaChannelMode_StraightAlpha",
]

[[temporary-usage]]
symbols = [
    "FPFontCreateMemorySafeFontsFromData",
]
"""

# The three alpha constants share one macro and one block, so a patch that split them leaves one
# name in a block of its own with no condition.
SPI_SPLIT_ALPHA = """\
[[temporary-usage]]
requires = [ "HAVE_IOSURFACE_ALPHA_CHANNEL_MODE" ]
symbols = [
    "kIOSurfaceAlphaChannelMode",
    "kIOSurfaceAlphaChannelMode_PremultipliedAlpha",
]

[[temporary-usage]]
symbols = [
    "kIOSurfaceAlphaChannelMode_StraightAlpha",
]

[[temporary-usage]]
requires = [ "HAVE_CTFONTMANAGER_CREATEMEMORYSAFEFONTDESCRIPTORFROMDATA" ]
symbols = [
    "FPFontCreateMemorySafeFontsFromData",
]
"""

failures: list[str] = []


class Tree:
    def __init__(self, root: Path) -> None:
        self.source = root / "Source"
        self.platform_have = self.source / "WTF/wtf/PlatformHave.h"
        self.legacy = self.source / "WebCore/Configurations/AllowedSPI-legacy.toml"
        self.spi = self.source / "WebCore/Configurations/AllowedSPI.toml"


def write_tree(root: Path, header: str, consumers: dict[str, str], legacy: str, spi: str) -> Tree:
    tree = Tree(root)
    tree.platform_have.parent.mkdir(parents=True)
    tree.platform_have.write_text(header, encoding="utf-8")
    for relative, text in consumers.items():
        path = tree.source / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    tree.legacy.parent.mkdir(parents=True, exist_ok=True)
    tree.legacy.write_text(legacy, encoding="utf-8")
    tree.spi.write_text(spi, encoding="utf-8")
    return tree


def run(tree: Tree, *arguments: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [
            sys.executable,
            str(SCRIPT),
            "--platform-have",
            str(tree.platform_have),
            "--source-root",
            str(tree.source),
            "--allowed-spi",
            str(tree.spi),
            "--allowed-spi-legacy",
            str(tree.legacy),
            *arguments,
        ],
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


def case(
    label: str,
    expected_status: int,
    expected: str | tuple[str, ...],
    *,
    absent: str | None = None,
    arguments: tuple[str, ...] = (),
    header: str | None = None,
    consumers: dict[str, str] | None = None,
    legacy: str = LEGACY_PATCHED,
    spi: str = SPI_PATCHED,
) -> None:
    with tempfile.TemporaryDirectory(prefix="cgalphagate-test-") as directory:
        tree = write_tree(
            Path(directory),
            header if header is not None else patched_header(),
            CONSUMERS if consumers is None else consumers,
            legacy,
            spi,
        )
        check(label, run(tree, *arguments), expected_status, expected, absent)


def without(relative: str) -> dict[str, str]:
    return {path: text for path, text in CONSUMERS.items() if path != relative}


def replacing(relative: str, text: str) -> dict[str, str]:
    return dict(CONSUMERS, **{relative: text})


def main() -> int:
    # The tree the three patches rewrite must fail, or the gate certifies nothing.
    case("the 626 conditions fail", 1,
         ["HAVE_IOSURFACE_ALPHA_CHANNEL_MODE iOS 16.1: is 1, expected 0",
          "HAVE_CTFONTMANAGER_CREATEMEMORYSAFEFONTDESCRIPTORFROMDATA iOS 16.1: is 1, expected 0",
          "HAVE_CG_PATH_CONTINUOUS_ROUNDED_RECT iOS 16.1: is 1, expected 0",
          "Result: FAIL"],
         header=UNPATCHED_HEADER)

    # The patched tree passes every case, consumer and allowlist check.
    case("the patched tree passes", 0,
         ["every consumer sits under HAVE_IOSURFACE_ALPHA_CHANNEL_MODE",
          "sits in its own block with requires",
          "Result: PASS"])

    # Each threshold, moved one version down, is invisible to the consumer and allowlist checks.
    case("a 26.0 CoreText threshold lowered to 18.0 fails", 1,
         "HAVE_CTFONTMANAGER_CREATEMEMORYSAFEFONTDESCRIPTORFROMDATA iOS 18.0: is 1, expected 0",
         header=patched_header(ct_ios=180000))
    case("an 18.0 CoreGraphics threshold lowered to 17.0 fails", 1,
         "HAVE_CG_PATH_CONTINUOUS_ROUNDED_RECT iOS 17.0: is 1, expected 0",
         header=patched_header(cg_ios=170000))
    case("a 26.0 IOSurface threshold lowered to 25.0 fails", 1,
         "HAVE_IOSURFACE_ALPHA_CHANNEL_MODE iOS 25.0: is 1, expected 0",
         header=patched_header(iosurface_ios=250000))
    case("a 15.0 macOS CoreGraphics threshold raised to 16.0 fails", 1,
         "HAVE_CG_PATH_CONTINUOUS_ROUNDED_RECT macOS 15.0: is 0, expected 1",
         header=patched_header(cg_mac=160000))

    # IOSurface's patch drops watchOS from the condition instead of raising its floor, so a patch
    # that kept the arm has to fail.
    case("an IOSurface arm for watchOS fails", 1,
         "HAVE_IOSURFACE_ALPHA_CHANNEL_MODE watchOS 26.0: is 1, expected 0",
         header=patched_header(watch=WATCH_ARM))

    # 18.3.1 defines none of the three, and every patch is skipped there.
    case("a tree without the three macros skips", 0,
         ["SKIP: ", "Result: PASS (skipped)"], header=ABSENT_HEADER)

    # A file the run needs must fail closed rather than read as "nothing to check".
    with tempfile.TemporaryDirectory(prefix="cgalphagate-test-") as directory:
        tree = write_tree(Path(directory), patched_header(), CONSUMERS, LEGACY_PATCHED, SPI_PATCHED)
        tree.platform_have.unlink()
        check("a missing PlatformHave.h fails", run(tree), 1, "not found")
    with tempfile.TemporaryDirectory(prefix="cgalphagate-test-") as directory:
        tree = write_tree(Path(directory), patched_header(), CONSUMERS, LEGACY_PATCHED, SPI_PATCHED)
        tree.spi.unlink()
        check("a missing AllowedSPI.toml fails", run(tree), 1, "is missing")

    # Consumers. A reference outside every arm where the macro is 1 is the shape that links a
    # missing symbol, and both negated spellings open that arm.
    case("an unguarded consumer fails", 1,
         "WebCore/platform/graphics/cg/PathCG.cpp:3 is outside HAVE_CG_PATH_CONTINUOUS_ROUNDED_RECT",
         consumers=replacing("WebCore/platform/graphics/cg/PathCG.cpp", """\
void PathCG::addRoundedRect(const FloatRoundedRect &rect)
{
    CGPathAddContinuousRoundedRect(m_path.get(), nullptr, rect.x(), rect.y(), rect.size(),
                                   kCGPathFill);
}
"""))
    case("a consumer under #if !HAVE(X) fails", 1,
         "WTF/wtf/spi/cocoa/IOSurfaceSPI.h:3 is outside HAVE_IOSURFACE_ALPHA_CHANNEL_MODE",
         consumers=replacing("WTF/wtf/spi/cocoa/IOSurfaceSPI.h", """\
#pragma once
#if !HAVE(IOSURFACE_ALPHA_CHANNEL_MODE)
extern NSString *const kIOSurfaceAlphaChannelMode;
#endif
"""))
    case("a consumer under #ifndef HAVE_X fails", 1,
         "CoreTextSPI.h:3 is outside HAVE_CTFONTMANAGER_CREATEMEMORYSAFEFONTDESCRIPTORFROMDATA",
         consumers=replacing("WebCore/PAL/pal/spi/cf/CoreTextSPI.h", """\
#pragma once
#ifndef HAVE_CTFONTMANAGER_CREATEMEMORYSAFEFONTDESCRIPTORFROMDATA
extern "C" CTFontDescriptorRef CTFontManagerCreateMemorySafeFontDescriptorFromData(CFDataRef);
#endif
"""))
    case("a consumer in the #else arm fails", 1,
         "is outside HAVE_CG_PATH_CONTINUOUS_ROUNDED_RECT",
         consumers=replacing("WebCore/platform/graphics/cg/PathCG.cpp", """\
void PathCG::addRoundedRect(const FloatRoundedRect &rect)
{
#if HAVE(CG_PATH_CONTINUOUS_ROUNDED_RECT)
    CGPathAddRoundedRect(m_path.get(), nullptr, rect.rect(), 0, 0);
#else
    CGPathAddContinuousRoundedRect(m_path.get(), nullptr, rect.x(), rect.y(), rect.size(),
                                   kCGPathFill);
#endif
}
"""))
    # The positive shapes must keep passing: the bare macro, a conjunction, and a nested #else.
    case("a consumer under #ifdef HAVE_X is guarded", 0,
         "every consumer sits under HAVE_CG_PATH_CONTINUOUS_ROUNDED_RECT",
         consumers=replacing("WebCore/PAL/pal/spi/cg/CoreGraphicsSPI.h", """\
#pragma once
#ifdef HAVE_CG_PATH_CONTINUOUS_ROUNDED_RECT
extern "C" void CGPathAddContinuousRoundedRect();
#endif
"""))
    case("a conjunctive guard is guarded", 0, "Result: PASS",
         consumers=replacing("WTF/wtf/spi/cocoa/IOSurfaceSPI.h", """\
#pragma once
#if HAVE(IOSURFACE_ALPHA_CHANNEL_MODE) && PLATFORM(IOS_FAMILY)
extern NSString *const kIOSurfaceAlphaChannelMode;
#endif
"""))
    case("a #else inside a positive #if is guarded", 0, "Result: PASS",
         consumers=replacing("WebCore/platform/graphics/cg/PathCG.cpp", """\
void PathCG::addRoundedRect(const FloatRoundedRect &rect)
{
#if HAVE(CG_PATH_CONTINUOUS_ROUNDED_RECT)
#if ENABLE(UNIFIED_PATHS)
    CGPathAddContinuousRoundedRect(m_path.get(), nullptr, rect.x(), rect.y(), rect.size(),
                                   kCGPathFill);
#else
    CGPathAddContinuousRoundedRect(m_path.get(), nullptr, rect.x(), rect.y(), rect.size(),
                                   kCGPathFill);
#endif
#endif
}
"""))
    # A listed consumer file that is absent is two answers. While the macro is defined, the file
    # cannot be scanned at all, so the run names it, prints no coverage sentence for that gate, and
    # exits 1; a ref that moved the file is still caught here rather than after a build.
    case("a consumer file that is absent under a defined macro fails", 1,
         ["WebCore/platform/graphics/cg/PathCG.cpp: not found under",
          "so its HAVE_CG_PATH_CONTINUOUS_ROUNDED_RECT consumer is not checked",
          "Result: FAIL"],
         absent="ok   every consumer sits under HAVE_CG_PATH_CONTINUOUS_ROUNDED_RECT",
         consumers=without("WebCore/platform/graphics/cg/PathCG.cpp"))
    # A partial read checks what it read and names the rest; the other gate's coverage sentence is
    # still printed, because that gate did read both of its files.
    case("a partial consumer read names the file it did not read", 1,
         ["FAIL WTF/wtf/spi/cocoa/IOSurfaceSPI.h: not found under",
          "so its HAVE_IOSURFACE_ALPHA_CHANNEL_MODE consumer is not checked",
          "ok   every consumer sits under HAVE_CG_PATH_CONTINUOUS_ROUNDED_RECT"],
         absent="ok   every consumer sits under HAVE_IOSURFACE_ALPHA_CHANNEL_MODE",
         consumers=without("WTF/wtf/spi/cocoa/IOSurfaceSPI.h"))
    # Zero files read for a gate never reads as full coverage.
    case("a gate with no consumer file read fails instead of claiming coverage", 1,
         "FAIL no listed consumer file for HAVE_IOSURFACE_ALPHA_CHANNEL_MODE exists under",
         absent="every consumer sits under HAVE_IOSURFACE_ALPHA_CHANNEL_MODE",
         consumers={path: text for path, text in CONSUMERS.items()
                    if "IOSurface" not in path})

    # Without the macro the absent files are the 18.3.1 shape: one note per file, then the skip.
    case("absent consumer files in a tree with no macro are noted and skipped", 0,
         ["note: WebCore/platform/graphics/cg/PathCG.cpp is not under",
          "never defined, so there is no consumer to check there",
          "Result: PASS (skipped)"],
         absent="FAIL", header=ABSENT_HEADER, consumers={})

    # Allowlists. An entry with no requires is reported as an unused name at a 16.1 target.
    case("an unconditional legacy entry fails", 1,
         'does not carry requires = [ "HAVE_CG_PATH_CONTINUOUS_ROUNDED_RECT" ]',
         legacy=LEGACY_UNCONDITIONAL)
    case("an unconditional SPI entry fails", 1,
         'does not carry requires = [ "HAVE_IOSURFACE_ALPHA_CHANNEL_MODE" ]',
         spi=SPI_UNCONDITIONAL)
    case("a split alpha group fails", 1,
         "does not list kIOSurfaceAlphaChannelMode_StraightAlpha",
         spi=SPI_SPLIT_ALPHA)
    case("an alpha block with a fourth name fails", 1, "shares its block with",
         spi=SPI_PATCHED.replace(
             '    "kIOSurfaceAlphaChannelMode_StraightAlpha",\n]',
             '    "kIOSurfaceAlphaChannelMode_StraightAlpha",\n'
             '    "kIOSurfaceAlphaChannelMode_Unrelated",\n]',
             1,
         ))

    # --needs-gate is what the workflow's precheck reads: 0 means the ref still needs a patch, so
    # the build applies it; 3 means every gate already answers correctly and the patch is skipped.
    case("--needs-gate reports the 626 tree as needing the patches", 0,
         ["needed: HAVE_IOSURFACE_ALPHA_CHANNEL_MODE iOS 16.1: is 1, expected 0",
          "needed: unguarded consumer"],
         arguments=("--needs-gate",),
         header=UNPATCHED_HEADER,
         legacy=LEGACY_UNCONDITIONAL,
         spi=SPI_UNCONDITIONAL,
         consumers=replacing("WTF/wtf/spi/cocoa/IOSurfaceSPI.h", """\
#pragma once
extern NSString *const kIOSurfaceAlphaChannelMode;
"""))
    case("--needs-gate reports the patched tree as needing nothing", 3,
         "not needed: every deployment-target case", arguments=("--needs-gate",))
    case("--needs-gate reports a tree without the macros as needing nothing", 3,
         "never defines HAVE_CG_PATH_CONTINUOUS_ROUNDED_RECT",
         arguments=("--needs-gate",), header=ABSENT_HEADER)
    # An absent consumer file under a defined macro leaves the consumer check unanswered. Answering
    # 3 there would let the workflow skip the patch on evidence it never read.
    case("--needs-gate cannot tell when a consumer file is absent", 1,
         ["cannot tell: WebCore/platform/graphics/cg/PathCG.cpp is not under",
          "cannot tell: only 1 of the 2 listed consumer files for HAVE_CG_PATH_CONTINUOUS_ROUNDED_RECT"],
         arguments=("--needs-gate",),
         consumers=without("WebCore/platform/graphics/cg/PathCG.cpp"))
    case("--needs-gate cannot tell when no consumer file was read", 1,
         "cannot tell: no listed consumer file for HAVE_IOSURFACE_ALPHA_CHANNEL_MODE exists under",
         arguments=("--needs-gate",),
         consumers={path: text for path, text in CONSUMERS.items()
                    if "IOSurface" not in path})
    # The 18.3.1 shape keeps its answer: no macro, no consumer file, one note, and 3 for the skip.
    case("--needs-gate notes absent consumer files in a tree with no macro", 3,
         ["note: WebCore/platform/graphics/cg/PathCG.cpp is not under",
          "not needed: every deployment-target case"],
         absent="cannot tell", arguments=("--needs-gate",), header=ABSENT_HEADER, consumers={})
    # One gate still wrong is enough: the precheck must not skip the patch.
    case("--needs-gate reports one wrong gate as needing the patch", 0,
         'the CGPathAddContinuousRoundedRect block does not carry requires',
         arguments=("--needs-gate",), legacy=LEGACY_UNCONDITIONAL)

    if failures:
        print(f"\n{len(failures)} failure(s):", file=sys.stderr)
        for failure in failures:
            print(f"- {failure}", file=sys.stderr)
        return 1
    print("\nall cases pass")
    return 0


if __name__ == "__main__":
    sys.exit(main())
