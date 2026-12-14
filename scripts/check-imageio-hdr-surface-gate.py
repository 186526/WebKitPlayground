#!/usr/bin/env python3
"""Require every ImageIO and CoreGraphics name the 16.1 system lacks to be unreachable there.

IMAGEIO_EXTERN is not defined anywhere under Source/ in the 626 tree. It comes from the SDK's
ImageIO/ImageIOBase.h, which expands it to `extern "C" __attribute__((visibility("default")))`, and
no build setting in Configurations/, Source/**.xcconfig or Tools/ passes -DIMAGEIO_EXTERN. So every
name behind it is a strong dyld import: a missing one stops the load instead of reading as null.

The 626 tree reads 23 names that the 16.1 system does not export. Sixteen of them come from
Source/WebCore/PAL/pal/spi/cg/ImageIOSPI.h; the other seven appear in no header of the local 16.2 SDK
and in no local tbd, and are called from WebCore. Each was measured absent on iPad14,4 (iPadOS 16.1,
20B82) by dlsym against the loaded handle, and independently from the iPhoneOS16.2.sdk ImageIO.tbd and
CoreGraphics.tbd export lists, which agree name for name. The seven IMAGEIO_EXTERN names that 16.2
does export -- kCGImageAuxiliaryDataInfoMetadata, kCGImageSourceShouldCacheImmediately,
kCGImageSourceShouldPreferRGB32, kCGImageSourceSkipMetadata, kCGImageSourceSubsampleFactor,
kCGImageSourceUseHardwareAcceleration and CGImageCreateFromIOSurface -- are not in the list and stay
bare. Two further names from the same header, CGImageSourceGetTypeWithData and
CGImageSourceSetAllowableTypes, are bare declarations at ImageIOSPI.h:71-72 with no IMAGEIO_EXTERN at
all; the 16.2 SDK exports both, so they stay bare too.

Four things make those names reachable on a 16.1 build:

  * Source/WTF/wtf/PlatformHave.h defines HAVE_SUPPORT_HDR_DISPLAY_APIS for every PLATFORM(IOS) build
    with no deployment-target test, and 31 sites treat that macro as the gate for the HDR display
    surface, so a 16.1 target compiles them.
  * The same header defines HAVE_SUPPORT_HDR_DISPLAY from the platform list alone. The 626 block
    carries no version test on iOS or macCatalyst at all, which is why the 18.0 clause is new rather
    than copied. That macro guards the kIOSurfaceContentHeadroom declaration in
    WTF/wtf/spi/cocoa/IOSurfaceSPI.h, which IOSurface.partial.sdkdb records at introduced 18 and the
    16.2 IOSurface.tbd does not export, and it also guards the CGImageGetContentHeadroom read at
    platform/graphics/cg/NativeImageCG.cpp:289. IOSurface.mm and CVPixelBufferUtilities.cpp read the
    constant.
  * Source/WebCore/platform/graphics/cocoa/ShareableGainMap.cpp sits inside `#if PLATFORM(COCOA)`
    alone and is listed in WebCore/SourcesCocoa.txt, so its ImageIO calls compile with no
    availability test at all. It does not exist in the 18.3.1 tree, so there is no upstream gate to
    copy for it.
  * Source/WebKit/WebProcess/WebPage/WebPage.cpp:796 and
    Source/WebKit/WebProcess/cocoa/WebProcessCocoa.mm:464 call CGImageSourceDisableHardwareDecoding
    and CGImageSourceEnableRestrictedDecoding under ENABLE(WEBGL) and USE(CG) alone: uses with no
    availability gate, so the two 17.0 macros are new too.

This script answers two questions and nothing else:

  * Does each PlatformHave.h block answer the way the device asks, for every platform and deployment
    target the macro covers? The blocks are evaluated with clang once per platform and deployment
    target, the same way scripts/check-liquid-glass-gate.py evaluates its block, so a rewritten
    condition is read rather than matched textually.
  * Does each reference to one of the 23 names sit inside a branch where its guard is off, or inside
    no guard at all? The walk tracks the condition of the branch each line sits in, so a reference in
    an `#elif` arm counts where it lands and one under `#if !HAVE(...)` reports.

Usage:
  scripts/check-imageio-hdr-surface-gate.py \\
    --platform-have WebKit/Source/WTF/wtf/PlatformHave.h \\
    --source-root WebKit/Source

  # exit 0: every case answers as the device asks and every reference is unreachable (or the tree
  #         never defines the macro, which is the 18.3.1 shape)
  # exit 1: a case disagrees, a reference is reachable, the block cannot be read, or a required
  #         input is missing

  scripts/check-imageio-hdr-surface-gate.py --needs-gate --platform-have ... --source-root ...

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

HDR_MACRO = "HAVE_SUPPORT_HDR_DISPLAY_APIS"
DISPLAY_MACRO = "HAVE_SUPPORT_HDR_DISPLAY"
DISABLE_MACRO = "HAVE_CGIMAGESOURCE_DISABLE_HARDWARE_DECODING"
ENABLE_MACRO = "HAVE_CGIMAGESOURCE_ENABLE_RESTRICTED_DECODING"
HEADROOM_MACRO = "HAVE_CGIMAGE_GET_CONTENT_HEADROOM"
GATE_MACROS = (HDR_MACRO, DISPLAY_MACRO, DISABLE_MACRO, ENABLE_MACRO, HEADROOM_MACRO)

# --needs-gate's three answers. NOT_NEEDED is distinct from 1 so that a parse failure cannot be
# mistaken for a skip.
NEEDED = 0
CANNOT_TELL = 1
NOT_NEEDED = 3

# The 23 names the 16.1 system lacks. Sixteen are declared in ImageIOSPI.h and are listed in the
# order it declares them; the last seven are not declared by ImageIOSPI.h, appear in no header under
# the local 16.2 SDK, and are absent from both the 16.2 ImageIO.tbd and CoreGraphics.tbd. Each is
# called from WebCore, and the seven IMAGEIO_EXTERN names that 16.2 does export are not here.
ABSENT_NAMES: tuple[str, ...] = (
    "CGImageSourceDisableHardwareDecoding",
    "CGImageSourceEnableRestrictedDecoding",
    "CGImageGetContentAverageLightLevelNits",
    "CGImageSourceCopyAuxiliaryDataInfoAtIndexWithOptions",
    "CGImageApplyHDRGainMap",
    "CGImageGetHDRGainMapHeadroom",
    "CGImageCreatePixelBufferAttributesForHDRTarget",
    "kCGImageAuxiliaryDataInfoColorSpace",
    "kCGImageAuxiliaryDataTypeISOGainMap",
    "kCGImageAuxiliaryDataInfoPixelBuffer",
    "kCGImageAuxiliaryDataRepresentation",
    "kCGImageAuxiliaryDataRepresentationPixelBuffer",
    "kCGTargetPixelFormat",
    "kCGTargetHeadroom",
    "kCGTargetColorSpace",
    "kCGFlexRangeAlternateColorSpace",
    "CGImageGetContentHeadroom",
    "CGImageCreateWithContentHeadroom",
    "CGContextSetContentToneMappingInfo",
    "CGContextGetEDRTargetHeadroom",
    "CGContextSetEDRTargetHeadroom",
    "kCGImageSourceDecodeRequest",
    "kCGImageSourceDecodeToHDR",
)

# The guards whose being off makes a name unreachable, per name. A name is fenced when some enclosing
# arm turns at least one of its guards on, because that arm is dead on the 16.1 target. Two names
# accept more than one guard: CGImageGetContentHeadroom is read under HAVE(SUPPORT_HDR_DISPLAY_APIS)
# in _WKThumbnailView.mm and under its own macro in NativeImageCG.cpp, and the HDR display surface as
# a whole answers 0 at 16.1 either way.
NAME_GUARDS: dict[str, tuple[str, ...]] = {name: (HDR_MACRO,) for name in ABSENT_NAMES}
NAME_GUARDS["CGImageSourceDisableHardwareDecoding"] = (DISABLE_MACRO,)
NAME_GUARDS["CGImageSourceEnableRestrictedDecoding"] = (ENABLE_MACRO,)
NAME_GUARDS["CGImageGetContentHeadroom"] = (HDR_MACRO, HEADROOM_MACRO)

# The guard is on only at or above each platform's release that introduced the API. iOS 26.0 carries
# the HDR display surface: QuartzCore.partial.sdkdb records contentsHeadroom and preferredDynamicRange
# at 26, UIKitCore.partial.sdkdb records UITraitHDRHeadroomUsageLimit and hdrHeadroomUsageLimit at 26,
# and the 626 tree's own macOS arm already keys on 260000. iOS 17.0 carries the two CGImageSource
# entry points, which is the condition 18.3.1 sets for them.
# (label, macro, defines, expected value)
CASES: tuple[tuple[str, str, dict[str, str], str], ...] = (
    ("iOS 16.1", HDR_MACRO, {"WTF_PLATFORM_IOS": "1", "WTF_PLATFORM_IOS_FAMILY": "1",
                             "WTF_PLATFORM_COCOA": "1", "__IPHONE_OS_VERSION_MIN_REQUIRED": "160100"}, "0"),
    # HAVE_SUPPORT_HDR_DISPLAY reaches kIOSurfaceContentHeadroom, which IOSurface.partial.sdkdb records
    # at introduced 18 and the 16.2 IOSurface.tbd does not export. The new clause is 18.0 rather than
    # 26.0 for that reason, and it names macCatalyst, which the older bare list also named: the two
    # macCatalyst cases below pin that widening rather than leaving it to the iOS cases.
    ("iOS 16.1 display", DISPLAY_MACRO, {"WTF_PLATFORM_IOS": "1", "WTF_PLATFORM_IOS_FAMILY": "1",
                                         "WTF_PLATFORM_COCOA": "1", "__IPHONE_OS_VERSION_MIN_REQUIRED": "160100"}, "0"),
    ("iOS 17.5 display", DISPLAY_MACRO, {"WTF_PLATFORM_IOS": "1", "WTF_PLATFORM_IOS_FAMILY": "1",
                                         "WTF_PLATFORM_COCOA": "1", "__IPHONE_OS_VERSION_MIN_REQUIRED": "170500"}, "0"),
    ("iOS 18.0 display", DISPLAY_MACRO, {"WTF_PLATFORM_IOS": "1", "WTF_PLATFORM_IOS_FAMILY": "1",
                                         "WTF_PLATFORM_COCOA": "1", "__IPHONE_OS_VERSION_MIN_REQUIRED": "180000"}, "1"),
    ("macCatalyst 16.1 display", DISPLAY_MACRO, {"WTF_PLATFORM_MACCATALYST": "1",
                                                 "WTF_PLATFORM_IOS_FAMILY": "1", "WTF_PLATFORM_COCOA": "1",
                                                 "__IPHONE_OS_VERSION_MIN_REQUIRED": "160100"}, "0"),
    ("macCatalyst 18.0 display", DISPLAY_MACRO, {"WTF_PLATFORM_MACCATALYST": "1",
                                                 "WTF_PLATFORM_IOS_FAMILY": "1", "WTF_PLATFORM_COCOA": "1",
                                                 "__IPHONE_OS_VERSION_MIN_REQUIRED": "180000"}, "1"),
    ("macOS 15 display", DISPLAY_MACRO, {"WTF_PLATFORM_MAC": "1", "WTF_PLATFORM_COCOA": "1",
                                         "__MAC_OS_X_VERSION_MIN_REQUIRED": "150000"}, "0"),
    ("macOS 26 display", DISPLAY_MACRO, {"WTF_PLATFORM_MAC": "1", "WTF_PLATFORM_COCOA": "1",
                                         "__MAC_OS_X_VERSION_MIN_REQUIRED": "260000"}, "1"),
    ("visionOS 1.0 display", DISPLAY_MACRO, {"WTF_PLATFORM_VISION": "1", "WTF_PLATFORM_IOS_FAMILY": "1",
                                             "WTF_PLATFORM_COCOA": "1",
                                             "__VISION_OS_VERSION_MIN_REQUIRED": "100000"}, "1"),
    ("visionOS 26.0 display", DISPLAY_MACRO, {"WTF_PLATFORM_VISION": "1", "WTF_PLATFORM_IOS_FAMILY": "1",
                                              "WTF_PLATFORM_COCOA": "1",
                                              "__VISION_OS_VERSION_MIN_REQUIRED": "260000"}, "1"),
    ("iOS 17.0", HDR_MACRO, {"WTF_PLATFORM_IOS": "1", "WTF_PLATFORM_IOS_FAMILY": "1",
                             "WTF_PLATFORM_COCOA": "1", "__IPHONE_OS_VERSION_MIN_REQUIRED": "170000"}, "0"),
    ("iOS 18.4", HDR_MACRO, {"WTF_PLATFORM_IOS": "1", "WTF_PLATFORM_IOS_FAMILY": "1",
                             "WTF_PLATFORM_COCOA": "1", "__IPHONE_OS_VERSION_MIN_REQUIRED": "180400"}, "0"),
    ("iOS 25.0", HDR_MACRO, {"WTF_PLATFORM_IOS": "1", "WTF_PLATFORM_IOS_FAMILY": "1",
                             "WTF_PLATFORM_COCOA": "1", "__IPHONE_OS_VERSION_MIN_REQUIRED": "250000"}, "0"),
    ("iOS 26.0", HDR_MACRO, {"WTF_PLATFORM_IOS": "1", "WTF_PLATFORM_IOS_FAMILY": "1",
                             "WTF_PLATFORM_COCOA": "1", "__IPHONE_OS_VERSION_MIN_REQUIRED": "260000"}, "1"),
    # PLATFORM(IOS) is iOS only (PlatformLegacy.h:60-63), and the 626 block never named
    # PLATFORM(MACCATALYST), so macCatalyst takes the macro-off arm at every version. Both cases
    # pin that: the patch must not widen the surface to a platform the tree never gave it to.
    ("macCatalyst 16.1", HDR_MACRO, {"WTF_PLATFORM_MACCATALYST": "1", "WTF_PLATFORM_IOS_FAMILY": "1",
                                     "WTF_PLATFORM_COCOA": "1", "__IPHONE_OS_VERSION_MIN_REQUIRED": "160100"}, "0"),
    ("macCatalyst 26.0", HDR_MACRO, {"WTF_PLATFORM_MACCATALYST": "1", "WTF_PLATFORM_IOS_FAMILY": "1",
                                     "WTF_PLATFORM_COCOA": "1", "__IPHONE_OS_VERSION_MIN_REQUIRED": "260000"}, "0"),
    ("macOS 15", HDR_MACRO, {"WTF_PLATFORM_MAC": "1", "WTF_PLATFORM_COCOA": "1",
                             "__MAC_OS_X_VERSION_MIN_REQUIRED": "150000"}, "0"),
    ("macOS 26", HDR_MACRO, {"WTF_PLATFORM_MAC": "1", "WTF_PLATFORM_COCOA": "1",
                             "__MAC_OS_X_VERSION_MIN_REQUIRED": "260000"}, "1"),
    # The visionOS arm keeps upstream's answer at every version: the 626 block tested no version
    # there, visionOS 1.0 already ships on an HDR display, and nothing measured here supports
    # narrowing it. The patch touches the iOS arm only, so both cases pin 1.
    ("visionOS 1.0", HDR_MACRO, {"WTF_PLATFORM_VISION": "1", "WTF_PLATFORM_IOS_FAMILY": "1",
                                 "WTF_PLATFORM_COCOA": "1", "__VISION_OS_VERSION_MIN_REQUIRED": "100000"}, "1"),
    ("visionOS 26.0", HDR_MACRO, {"WTF_PLATFORM_VISION": "1", "WTF_PLATFORM_IOS_FAMILY": "1",
                                  "WTF_PLATFORM_COCOA": "1", "__VISION_OS_VERSION_MIN_REQUIRED": "260000"}, "1"),
    ("iOS 16.1 disable", DISABLE_MACRO, {"WTF_PLATFORM_IOS": "1", "WTF_PLATFORM_IOS_FAMILY": "1",
                                         "WTF_PLATFORM_COCOA": "1", "__IPHONE_OS_VERSION_MIN_REQUIRED": "160100"}, "0"),
    ("iOS 17.0 disable", DISABLE_MACRO, {"WTF_PLATFORM_IOS": "1", "WTF_PLATFORM_IOS_FAMILY": "1",
                                         "WTF_PLATFORM_COCOA": "1", "__IPHONE_OS_VERSION_MIN_REQUIRED": "170000"}, "1"),
    ("iOS 16.1 enable", ENABLE_MACRO, {"WTF_PLATFORM_IOS": "1", "WTF_PLATFORM_IOS_FAMILY": "1",
                                       "WTF_PLATFORM_COCOA": "1", "__IPHONE_OS_VERSION_MIN_REQUIRED": "160100"}, "0"),
    ("iOS 17.0 enable", ENABLE_MACRO, {"WTF_PLATFORM_IOS": "1", "WTF_PLATFORM_IOS_FAMILY": "1",
                                       "WTF_PLATFORM_COCOA": "1", "__IPHONE_OS_VERSION_MIN_REQUIRED": "170000"}, "1"),
    ("macOS 13 disable", DISABLE_MACRO, {"WTF_PLATFORM_MAC": "1", "WTF_PLATFORM_COCOA": "1",
                                         "__MAC_OS_X_VERSION_MIN_REQUIRED": "130000"}, "0"),
    ("macOS 14 disable", DISABLE_MACRO, {"WTF_PLATFORM_MAC": "1", "WTF_PLATFORM_COCOA": "1",
                                         "__MAC_OS_X_VERSION_MIN_REQUIRED": "140000"}, "1"),
    # CGImageGetContentHeadroom arrives in iOS 18.0 and in the macOS 26.0 the same CoreGraphics
    # generation ships as. CoreGraphics.partial.sdkdb records it at introduced 18, and the
    # iPhoneOS16.2.sdk CoreGraphics.tbd does not export it.
    ("iOS 16.1 headroom", HEADROOM_MACRO, {"WTF_PLATFORM_IOS": "1", "WTF_PLATFORM_IOS_FAMILY": "1",
                                           "WTF_PLATFORM_COCOA": "1", "__IPHONE_OS_VERSION_MIN_REQUIRED": "160100"}, "0"),
    ("iOS 17.5 headroom", HEADROOM_MACRO, {"WTF_PLATFORM_IOS": "1", "WTF_PLATFORM_IOS_FAMILY": "1",
                                           "WTF_PLATFORM_COCOA": "1", "__IPHONE_OS_VERSION_MIN_REQUIRED": "170500"}, "0"),
    ("iOS 18.0 headroom", HEADROOM_MACRO, {"WTF_PLATFORM_IOS": "1", "WTF_PLATFORM_IOS_FAMILY": "1",
                                           "WTF_PLATFORM_COCOA": "1", "__IPHONE_OS_VERSION_MIN_REQUIRED": "180000"}, "1"),
    ("macOS 15 headroom", HEADROOM_MACRO, {"WTF_PLATFORM_MAC": "1", "WTF_PLATFORM_COCOA": "1",
                                           "__MAC_OS_X_VERSION_MIN_REQUIRED": "150000"}, "0"),
    ("macOS 26 headroom", HEADROOM_MACRO, {"WTF_PLATFORM_MAC": "1", "WTF_PLATFORM_COCOA": "1",
                                           "__MAC_OS_X_VERSION_MIN_REQUIRED": "260000"}, "1"),
)

PROLOGUE = """\
#define WTF_PLATFORM_GUARD_AGAINST_INDIRECT_INCLUSION 1
#define HAVE(x) (defined HAVE_##x && HAVE_##x)
#define PLATFORM(x) (defined WTF_PLATFORM_##x && WTF_PLATFORM_##x)
"""

# The files that may reference an absent name, relative to --source-root, and the guards of the names
# each one can carry. ImageIOSPI.h is where the names are declared, so its own references must sit
# inside the guard. The guard list decides what an absent file means: a file whose name class is
# still live in the tree cannot be checked, while a file whose name class the tree never shows is
# legitimately absent, which is ShareableGainMap.cpp in 18.3.1.
CONSUMERS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("WebCore/PAL/pal/spi/cg/ImageIOSPI.h", (HDR_MACRO, DISABLE_MACRO, ENABLE_MACRO)),
    ("WebCore/platform/graphics/cg/ImageDecoderCG.cpp", (HDR_MACRO,)),
    ("WebCore/platform/graphics/cg/GraphicsContextCG.cpp", (HDR_MACRO,)),
    ("WebCore/platform/graphics/cg/NativeImageCG.cpp", (HDR_MACRO, HEADROOM_MACRO)),
    ("WebCore/platform/graphics/cg/ShareableBitmapCG.mm", (HDR_MACRO,)),
    ("WebCore/platform/graphics/cocoa/ShareableGainMap.cpp", (HDR_MACRO,)),
    ("WebKit/UIProcess/API/Cocoa/_WKThumbnailView.mm", (HDR_MACRO, HEADROOM_MACRO)),
    ("WebKit/WebProcess/WebPage/WebPage.cpp", (DISABLE_MACRO,)),
    ("WebKit/WebProcess/cocoa/WebProcessCocoa.mm", (ENABLE_MACRO,)),
)

CONDITIONAL = re.compile(r"^\s*#\s*(if|ifdef|ifndef|elif|else|endif)\b(.*)$")
NAME = re.compile(r"\b(" + "|".join(ABSENT_NAMES) + r")\b")


def strip_comments(text: str) -> list[str]:
    """Return `text` with comments blanked out, one output line per input line.

    Line numbers must survive, so a block comment is replaced by spaces rather than removed. Both
    spellings have to be stripped: ImageDecoderCG.cpp:414 and ImageIOSPI.h's own header block name
    every one of the absent names in prose, and a scan that read those as references would report
    the documentation as the defect.
    """
    result: list[str] = []
    in_block = False
    for line in text.splitlines():
        kept: list[str] = []
        index = 0
        while index < len(line):
            if in_block:
                end = line.find("*/", index)
                if end < 0:
                    break
                in_block = False
                index = end + 2
                continue
            block = line.find("/*", index)
            single = line.find("//", index)
            if single >= 0 and (block < 0 or single < block):
                kept.append(line[index:single])
                break
            if block >= 0:
                kept.append(line[index:block])
                in_block = True
                index = block + 2
                continue
            kept.append(line[index:])
            break
        result.append("".join(kept))
    return result


def feature(macro: str) -> str:
    """Return a pattern matching every spelling of `macro`, bare or through HAVE().

    The alternation is grouped, because callers splice this pattern into larger expressions where an
    ungrouped `|` would split the whole expression and let a bare macro name match as a negation.
    """
    short = macro.removeprefix("HAVE_")
    return r"(?:HAVE\s*\(\s*" + short + r"\s*\)|\b" + macro + r"\b)"


def negated(branch: str, macro: str) -> bool:
    """Return True when `branch` opens by turning `macro` off, so the branch is the macro-0 arm."""
    pat = feature(macro)
    return (
        re.match(r"^#(?:if|elif)\b\s*\(*\s*(?:!\s*\(*\s*(?:defined\s*\(?\s*" + macro + r"\b|" + pat + r")\s*\)*|"
                 + pat + r"\s*==\s*0\b|0\s*==\s*" + pat + r")", branch)
        is not None
    )


def opens(branch: str, macro: str) -> bool:
    """Return True when `branch` is an arm in which `macro` can be on."""
    if negated(branch, macro):
        return False
    return re.search(feature(macro), branch) is not None


def guard_state(branch: str, macro: str) -> str | None:
    """Return "on" when the arm requires `macro`, "off" when it requires the macro absent.

    An arm that `#ifdef`s or `#if HAVE(...)`s the macro only compiles where the macro is on, which is
    where the name exists. An arm that `#ifndef`s or negates it compiles where the macro is off, which
    is where the name is absent and the reference reaches the loader.
    """
    if branch.startswith("#ifndef") and re.search(r"\b" + macro + r"\b", branch):
        return "off"
    if negated(branch, macro):
        return "off"
    if opens(branch, macro):
        return "on"
    return None


def find_clang() -> str:
    """Resolve clang, preferring Xcode's copy on macOS."""
    if shutil.which("xcrun"):
        found = subprocess.run(["xcrun", "--find", "clang"], capture_output=True, text=True, check=False)
        candidate = found.stdout.strip()
        if found.returncode == 0 and candidate:
            return candidate
    resolved = shutil.which("clang")
    if not resolved:
        raise SystemExit("Error: clang not found in PATH")
    return resolved


def extract_block(header: Path, macro: str) -> str | None:
    """Return the #if/#endif block that defines `macro`, or None when the header has no such macro.

    Anchored on the #define rather than on a fixed condition, so a ref that rewrites the condition,
    or a patch that rewords it, still yields the block the compiler would read. None is a legitimate
    answer: the 18.3.1 tree never defines this macro, which is why the patch cannot apply there.
    """
    lines = header.read_text(encoding="utf-8", errors="replace").splitlines()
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
    return "\n".join(lines[start : end + 1]) + "\n"


def evaluate_block(block: str, macro: str, defines: dict[str, str], work: Path, clang: str) -> tuple[str, str]:
    """Preprocess the block under `defines` and return the macro's value and clang's diagnostics."""
    source = work / "probe.cpp"
    # The #define line is kept and a marker is emitted after it, so the marker only exists when the
    # block's own condition held. A trailing #ifndef writes 0 for the other arm.
    source.write_text(
        PROLOGUE
        + block.replace(f"#define {macro} 1", f"#define {macro} 1\nMARK_VALUE 1", 1)
        + f"#ifndef {macro}\nMARK_VALUE 0\n#endif\n",
        encoding="utf-8",
    )
    args = [clang, "-E", "-P", "-x", "c++", str(source)]
    args += [f"-D{name}={value}" for name, value in defines.items()]
    result = subprocess.run(args, capture_output=True, text=True, check=False)
    if result.returncode != 0:
        return "", result.stderr.strip() or f"clang exited {result.returncode}"
    for line in result.stdout.splitlines():
        if line.startswith("MARK_VALUE "):
            return line.split()[1], result.stderr.strip()
    return "", "clang produced no MARK_VALUE line"


def compare_cases(header: Path, clang: str, work: Path) -> tuple[list[str], list[str]]:
    """Return (failures, passes) for every case, comparing each block's value with the table."""
    blocks: dict[str, str | None] = {}
    failures: list[str] = []
    passes: list[str] = []
    for label, macro, defines, expected in CASES:
        if macro not in blocks:
            blocks[macro] = extract_block(header, macro)
        block = blocks[macro]
        if block is None:
            # A tree that never defines this macro cannot open the surface it guards at any version,
            # so every case below already answers as the device asks. That is the 18.3.1 shape for
            # HAVE_SUPPORT_HDR_DISPLAY_APIS, which the older tree does not carry at all.
            passes.append(f"{label}: {macro} is not defined, so it cannot be on")
            continue
        value, diagnostics = evaluate_block(block, macro, defines, work, clang)
        if not value:
            failures.append(f"{label}: could not evaluate the block ({diagnostics})")
        elif value != expected:
            failures.append(f"{label}: {macro} is {value}, expected {expected}")
        else:
            passes.append(f"{label}: {macro} is {value}")
    return failures, passes


def reachable_references(source_root: Path) -> list[str]:
    """Return each reference to an absent name that no enclosing branch keeps off the 16.1 target.

    The walk tracks the condition of the branch each line sits in, so a reference in an `#elif` arm
    counts where it lands. A reference is fenced only when some enclosing arm requires its guard to be
    on, because on the 16.1 target that arm is dead and the name never reaches the loader. An arm that
    negates the guard is the arm that compiles on 16.1, so it never fences: that is the shape a scan
    keyed on "mentions the macro" would certify by mistake. `#ifndef` is one more of those off arms.
    """
    findings: list[str] = []
    for relative, _ in CONSUMERS:
        path = source_root / relative
        if not path.is_file():
            continue
        branches: list[str] = []
        text = path.read_text(encoding="utf-8", errors="replace")
        original = text.splitlines()
        for number, line in enumerate(strip_comments(text), 1):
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
            for name in NAME.findall(line):
                guards = NAME_GUARDS[name]
                if not any(guard_state(branch, guard) == "on" for guard in guards for branch in branches):
                    findings.append(
                        f"{relative}:{number}: {original[number - 1].strip()} needs "
                        + " or ".join(guards) + " off"
                    )
    return findings


def names_a_file_can_carry(guards: tuple[str, ...]) -> set[str]:
    """Return the absent names whose guards make them reachable through a file with `guards`."""
    return {name for name, name_guards in NAME_GUARDS.items() if set(name_guards) & set(guards)}


def live_names(source_root: Path) -> set[str]:
    """Return every absent name some listed file that exists still spells outside a comment."""
    live: set[str] = set()
    for relative, _ in CONSUMERS:
        path = source_root / relative
        if not path.is_file():
            continue
        text = "\n".join(strip_comments(path.read_text(encoding="utf-8", errors="replace")))
        live.update(NAME.findall(text))
    return live


def missing_consumers(source_root: Path, header: Path) -> list[str]:
    """Return each CONSUMER file that is absent while the tree still shows its names are live.

    A file is excused only when the tree holds no trace of the names it can carry: neither a gate
    macro of those names has a block, nor does any listed file that exists still spell one of them.
    The 18.3.1 tree is the shape that is excused -- it carries the two CGImageSource blocks, no HDR
    block, and no HDR name anywhere, so its absent ShareableGainMap.cpp has nothing to miss. A tree
    that does spell one of those names while the file is gone cannot be checked, so the caller names
    the file instead of letting its references leave coverage unseen.
    """
    defined = {macro for macro in GATE_MACROS if extract_block(header, macro) is not None}
    live = live_names(source_root)
    missing: list[str] = []
    for relative, guards in CONSUMERS:
        if (source_root / relative).is_file():
            continue
        if any(guard in defined for guard in guards):
            missing.append(relative)
        elif names_a_file_can_carry(guards) & live:
            missing.append(relative)
    return missing


def absent_consumers(source_root: Path, header: Path) -> list[str]:
    """Return every CONSUMER file that is absent, for the note printed in the skip shape."""
    return [relative for relative, _ in CONSUMERS if not (source_root / relative).is_file()]


def needs_gate(header: Path, source_root: Path | None, clang: str) -> int:
    """Answer whether an unpatched ref needs the patch, for the workflow's precheck loop.

    The answer is read from the tree, never from a ref name, so a tag and a commit sha decide the
    same question the same way. Three codes, kept distinct on purpose: sharing one between "no gate
    needed" and "could not tell" would let the precheck loop read a parse failure as a legitimate
    skip and build for hours before the device aborts.

    A CONSUMER file that is absent while the tree still shows its names are live is CANNOT_TELL:
    the gate cannot say whether that file references an absent name. "Live" means one of the file's
    gate macros has a block, or a listed file that exists still spells a name the absent file can
    carry. In the 18.3.1 shape the absent ShareableGainMap.cpp passes neither test, so only a note
    is printed.
    """
    macro_failures: list[str] = []
    with tempfile.TemporaryDirectory(prefix="imageio-hdr-gate-") as tmp:
        macro_failures, _ = compare_cases(header, clang, Path(tmp))
    findings = reachable_references(source_root) if source_root is not None else []
    missing = missing_consumers(source_root, header) if source_root is not None else []
    # Both groups are reported before the answer is returned: a ref that fails both is the shape
    # that reaches the build, and stopping at the macro would hide the call sites the caller has to
    # fix in the same pass.
    for failure in macro_failures:
        print(f"needed: {failure}")
    for finding in findings:
        print(f"needed: reachable ImageIO name at {finding}")
    if macro_failures or findings:
        return NEEDED
    if missing:
        for relative in missing:
            print(f"cannot tell: {relative} is not under {source_root}, so it cannot be checked for "
                  f"an absent ImageIO name")
        return CANNOT_TELL
    print("not needed: every deployment-target case already answers the way the device asks")
    if source_root is not None:
        absent = absent_consumers(source_root, header)
        for relative in absent:
            print(f"note: {relative} is not under {source_root}: none of its guards has a block "
                  f"in {header}, and no listed file that exists still spells a name it can carry, "
                  f"so there is nothing to check there")
        if len(absent) == len(CONSUMERS):
            print(f"not needed: no listed consumer file exists under {source_root}")
        elif absent:
            print(f"not needed: only {len(CONSUMERS) - len(absent)} of the {len(CONSUMERS)} listed "
                  f"consumer files were read under {source_root}")
        else:
            print("not needed: every absent ImageIO name already sits behind a guard that is off")
    return NOT_NEEDED


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Require every ImageIO name the 16.1 device lacks to be unreachable at a 16.1 "
            "deployment target."
        )
    )
    parser.add_argument("--platform-have", type=Path, required=True, help="PlatformHave.h")
    parser.add_argument(
        "--source-root",
        type=Path,
        help="WebKit/Source, to check that each absent ImageIO name sits behind its guard",
    )
    parser.add_argument(
        "--needs-gate",
        action="store_true",
        help="decide whether an unpatched tree needs the patch, for the workflow's precheck",
    )
    args = parser.parse_args(argv)

    if not args.platform_have.is_file():
        # Fail closed. The marker file the workflow tests for is the one this script reads, so its
        # absence is a broken checkout or a path the caller got wrong, never "nothing to do".
        raise SystemExit(f"Error: {args.platform_have} not found")
    if args.source_root is not None and not args.source_root.is_dir():
        raise SystemExit(f"Error: {args.source_root} not found")

    clang = find_clang()
    if args.needs_gate:
        return needs_gate(args.platform_have, args.source_root, clang)

    findings = reachable_references(args.source_root) if args.source_root is not None else []
    missing = missing_consumers(args.source_root, args.platform_have) if args.source_root is not None else []
    blocks = {macro: extract_block(args.platform_have, macro) for macro in GATE_MACROS}
    header_text = args.platform_have.read_text(encoding="utf-8", errors="replace")
    if all(block is None for block in blocks.values()):
        # Distinguish "this tree has no such surface" from "this file names the macro and the block
        # could not be read". The first is the 18.3.1 shape and skips; the second is a broken read,
        # and skipping it would certify a gate that never ran. extract_block raises on an unbalanced
        # block, so a header that still spells the macro here has one the caller must look at.
        if any(macro in header_text for macro in GATE_MACROS):
            raise SystemExit(
                f"Error: {args.platform_have} names a gate macro but no #define line was found for "
                f"any of {', '.join(GATE_MACROS)}"
            )
        print(f"SKIP: {args.platform_have} defines none of {', '.join(GATE_MACROS)}")
        # A clause-free note: this branch never evaluates live_names(), so it cannot claim the tree
        # holds no trace of the names an absent file carries. The SKIP line above names every macro
        # this header lacks, and that is the only evidence this branch has.
        for relative in absent_consumers(args.source_root, args.platform_have) if args.source_root else []:
            print(f"note: {relative} is not under {args.source_root}, and this header defines no "
                  f"gate macro, so there is no guard to check it against")
        if findings:
            print("FAIL: an ImageIO name exists in a tree that never defines its guard:")
            for finding in findings:
                print(f"  {finding}")
            print("\nResult: FAIL", file=sys.stderr)
            return 1
        print("\nResult: PASS (skipped)")
        return 0

    failures: list[str] = []
    with tempfile.TemporaryDirectory(prefix="imageio-hdr-gate-") as tmp:
        case_failures, passes = compare_cases(args.platform_have, clang, Path(tmp))
        failures.extend(case_failures)
        for failure in case_failures:
            print(f"FAIL {failure}")
        for passed in passes:
            print(f"ok   {passed}")

    if args.source_root is not None:
        print(f"== ImageIO names under {args.source_root}")
        for finding in findings:
            failures.append(f"reachable ImageIO name at {finding}")
            print(f"FAIL reachable ImageIO name at {finding}")
        for relative in missing:
            failures.append(f"{relative}: not found under {args.source_root}, so its absent ImageIO "
                            f"names are not checked")
            print(f"FAIL {relative}: not found under {args.source_root}, so its absent ImageIO "
                  f"names are not checked")
        absent = absent_consumers(args.source_root, args.platform_have)
        excused = [relative for relative in absent if relative not in missing]
        if len(absent) == len(CONSUMERS):
            if not missing:
                failures.append(f"no listed consumer file exists under {args.source_root}")
            print(f"FAIL no listed consumer file exists under {args.source_root}")
        elif not findings and not missing and not excused:
            print("ok   every absent ImageIO name sits behind a guard that is off")
        else:
            for relative in excused:
                print(f"note: {relative} is not under {args.source_root}: none of its guards "
                      f"has a block in {args.platform_have}, and no listed file that exists still "
                      f"spells a name it can carry, so there is nothing to check there")

    if failures:
        print(f"\nResult: FAIL ({len(failures)} finding(s))", file=sys.stderr)
        return 1
    print("\nResult: PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
