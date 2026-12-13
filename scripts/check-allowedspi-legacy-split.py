#!/usr/bin/env python3
"""Require the six legacy SPI names to sit in their own iOS 17.0-gated blocks.

CI run 49002233461 stopped at PhaseScriptExecution "Audit SPI use" for target WebCore with four
errors, all from Source/WebCore/Configurations/AllowedSPI-legacy.toml:

  error: allowed class "PKDisbursementPaymentRequest" is not used
  error: allowed selector "initWithMediaEnvironment:" is not used
  error: allowed symbol "UIAccessibilityAcceptedInlineTextCompletion" is not used
  error: allowed symbol "UIAccessibilityInlineTextCompletion" is not used

All four sat in one 765-line [[legacy]] block with no version clause. A fifth and sixth name, the
NSMutableURLRequest privacy selectors, sat in the same block and were live until the advanced privacy
protections macro was gated: patches/ios16-advanced-privacy-protections-deployment-gate.patch keys
HAVE(SYSTEM_SUPPORT_FOR_ADVANCED_PRIVACY_PROTECTIONS) on the deployment target, so at 16.1 every send
compiles out and the audit reports both as unused, the same error one stage later. The audit answers
"is not used" for an entry that no compiled unit imports, and every reference to these names is
preprocessed out at a 16.1 deployment target:

  PKDisbursementPaymentRequest              PAL/pal/cocoa/PassKitSoftLink.{h,mm} and WebKit's
                                            Shared/ApplePay/cocoa/DisbursementRequestCocoa.mm, both
                                            inside #if HAVE(PASSKIT_DISBURSEMENTS), which
                                            patches/ios16-platform-have-deployment-gates.patch raises
                                            to __IPHONE_OS_VERSION_MIN_REQUIRED >= 170000
  initWithMediaEnvironment:                 platform/mediastream/cocoa/AVVideoCaptureSource.mm, inside
                                            #if ENABLE(EXTENSION_CAPABILITIES), which PlatformEnable.h
                                            turns on from USE(EXTENSIONKIT); the build passes
                                            -DUSE_EXTENSIONKIT=0
  UIAccessibilityAcceptedInlineTextCompletion    accessibility/ios/AccessibilityObjectIOS.mm:286
  UIAccessibilityInlineTextCompletion            same file :298, both inside #if HAVE(INLINE_PREDICTIONS)
                                                 raised to >= 170000 by the same patch
  _useEnhancedPrivacyMode                   platform/network/cocoa/ResourceRequestCocoa.mm:55 and :254
  _setUseEnhancedPrivacyMode:               and NetworkProcess/cocoa/NetworkDataTaskCocoa.mm:92 and :95,
                                            all four inside #if HAVE(SYSTEM_SUPPORT_FOR_ADVANCED_PRIVACY_PROTECTIONS)
                                            keyed on __IPHONE_OS_VERSION_MIN_REQUIRED >= 170000 by
                                            patches/ios16-advanced-privacy-protections-deployment-gate.patch

patches/ios16-spi-audit-legacy-allowlist-split.patch deletes the six names from that block and
re-adds them in four blocks, each carrying requires-os = ["iOS >= 17.00"]. sdkdb.py materialises an
allowlist condition into active_cond only when the chain is satisfied, and _query_allowed_imports
keeps a row only when allow_found > 0, so a gated entry that is not active never reaches the
unused-name report. The clause is requires-os rather than requires because the audit reads ENABLE_*
from GCC_PREPROCESSOR_DEFINITIONS alone: a -D passed in OTHER_CFLAGS, which is where the build puts
-DUSE_EXTENSIONKIT=0, is invisible to the audit side, while __OS_VERSION_iOS comes from the audited
binary's own dyld platform minos, i.e. IPHONEOS_DEPLOYMENT_TARGET.

This script reads the patched TOML and asserts, without importing webkitapipy (the 18.3.1 tree has no
Tools/Scripts/libraries/webkitapipy at all, and the checker runs on both trees):

  * each of the six names appears exactly once in the file, so the audit's duplicate check
    ("already mentioned in allowlist", allow.py:232) cannot fire, and it is nowhere in a block
    without a version clause;
  * the owning block carries requires-os naming exactly "iOS >= 17.00", and carries no requires
    clause, which would be a switch the audit cannot read;
  * the names are grouped the way the patch groups them: the class in the class list, the selector
    in the selector list, the two symbols together in one symbol list, and the two privacy
    selectors together in one selector list.

The two privacy selectors are the pair the advanced privacy gate turns off. A single block for the
pair is what the audit needs: the two are sent from the same four guarded sites, so they compile out
together, and gating them in two blocks would satisfy a per-name check while letting a future edit
split one of them back out of the gate.

Exit codes:
  0  every requirement holds, or the ref has no AllowedSPI-legacy.toml (the 18.3.1 tree)
  1  a requirement fails, so a run that stops in Audit SPI use would ship, the file cannot be
     read as the flat [[legacy]] table array this checker understands, or it exists and cannot be
     opened at all
  3  --needs-patch was asked and the file already satisfies every requirement, so a skip is correct

--needs-patch exists for the workflow's pre-apply gate, the way check-asc-selector-guards.py
--needs-guard does: exit 0 says the ref needs the patch, exit 3 says it does not. The skip is not
decided by that answer alone; the post-apply run of the plain mode is what proves the patch landed.

Usage:
  scripts/check-allowedspi-legacy-split.py --toml WebKit/Source/WebCore/Configurations/AllowedSPI-legacy.toml
  scripts/check-allowedspi-legacy-split.py --needs-patch --toml <file>
"""
from __future__ import annotations

import argparse
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path

# The gate every block must carry. "iOS >= 17.00" parses through VERSION_REQ (allow.py:46) and maps
# to semver_to_int("17.00") == 17 * 10000 + 0 * 100 == 170000 (sdkdb.py:86), which is exactly
# __IPHONE_OS_VERSION_MIN_REQUIRED >= 170000 in the deployment-gates patch.
GATE = "iOS >= 17.00"

# name -> the list the split files it under.
REQUIRED = {
    "PKDisbursementPaymentRequest": "classes",
    "initWithMediaEnvironment:": "selectors",
    "UIAccessibilityAcceptedInlineTextCompletion": "symbols",
    "UIAccessibilityInlineTextCompletion": "symbols",
    "_useEnhancedPrivacyMode": "selectors",
    "_setUseEnhancedPrivacyMode:": "selectors",
}

# Groups that share one block because they share one guard. Each group is asserted to sit in a
# single block, with exactly the listed names in the owning list.
GROUPS = (
    {
        "members": ("UIAccessibilityAcceptedInlineTextCompletion", "UIAccessibilityInlineTextCompletion"),
        "section": "symbols",
        "why": "both uses sit under the same HAVE(INLINE_PREDICTIONS) guard",
    },
    {
        "members": ("_useEnhancedPrivacyMode", "_setUseEnhancedPrivacyMode:"),
        "section": "selectors",
        "why": "both are sent from the same four sites under the one advanced privacy protections macro",
    },
)

BLOCK_HEADER = re.compile(r"^\[\[legacy\]\]\s*$")
SECTION = re.compile(r"^([A-Za-z][A-Za-z0-9-]*)\s*=\s*\[(.*)$")
STRING_ITEM = re.compile(r'^\s*"([^"]*)"\s*,?\s*$')
SELECTOR_ITEM = re.compile(r'^\s*\{\s*name\s*=\s*"([^"]*)"\s*,\s*class\s*=\s*"([^"]*)"\s*\}\s*,?\s*$')
TOML_STRING = re.compile(r'"([^"]*)"')

# Sections whose values this file spells as a bracketed list. Any other key in a block is a shape
# this checker does not understand, and it fails closed instead of passing the block unread.
LIST_SECTIONS = {"classes": "classes", "selectors": "selectors", "symbols": "symbols",
                 "requires": "requires", "requires-os": "requires_os",
                 "requires-sdk": "requires_sdk", "swift-decls": None}


@dataclass
class Block:
    line: int
    classes: list[str] = field(default_factory=list)
    selectors: list[str] = field(default_factory=list)
    symbols: list[str] = field(default_factory=list)
    requires: list[str] | None = None
    requires_os: list[str] | None = None
    requires_sdk: list[str] | None = None
    unknown: list[str] = field(default_factory=list)


def closing_bracket(lines: list[str], start: int) -> int | None:
    """Return the line index of the ']' that ends the list opened at `start`."""
    depth = 0
    for index in range(start, len(lines)):
        code = lines[index].split("#", 1)[0]
        depth += code.count("[") - code.count("]")
        if depth <= 0:
            return index
    return None


def parse_blocks(lines: list[str]) -> list[Block]:
    """Read the flat [[legacy]] table array into one Block per table.

    Only the shapes this file uses are understood: a key assigned a bracketed list that continues
    until the matching ']', plain string items, and { name = "...", class = "..." } selector items.
    A key outside LIST_SECTIONS, or a list that never closes, raises ValueError so the caller can
    report the file instead of half-reading it.
    """
    blocks: list[Block] = []
    index = 0
    while index < len(lines):
        if not BLOCK_HEADER.match(lines[index]):
            index += 1
            continue
        block = Block(line=index + 1)
        index += 1
        while index < len(lines) and not BLOCK_HEADER.match(lines[index]):
            section = SECTION.match(lines[index])
            if section is None:
                index += 1
                continue
            key, rest = section.group(1), section.group(2)
            if key not in LIST_SECTIONS:
                block.unknown.append(key)
                index += 1
                continue
            end = closing_bracket(lines, index)
            if end is None:
                raise ValueError(f"line {index + 1}: list {key} is never closed")
            body = [rest] + lines[index + 1:end]
            strings = TOML_STRING.findall(" ".join(body))
            if key == "classes":
                block.classes = strings
            elif key == "selectors":
                selectors = []
                for item in body:
                    if not item.strip() or item.strip().startswith("#"):
                        continue
                    match = SELECTOR_ITEM.match(item)
                    if match is None:
                        raise ValueError(
                            f"line {index + 1}: selectors item {item.strip()!r} is not "
                            f'{{ name = "...", class = "..." }}, which this checker cannot read')
                    selectors.append(match.group(1))
                block.selectors = selectors
            elif key == "symbols":
                block.symbols = strings
            elif key == "requires-os":
                block.requires_os = strings
            elif key == "requires":
                block.requires = strings
            elif key == "requires-sdk":
                block.requires_sdk = strings
            index = end + 1
        blocks.append(block)
    return blocks


def occurrences(block: Block, name: str) -> list[str]:
    """Return the list names a name appears in, counting the audit's implicit leading underscore.

    allow.py prepends "_" to every symbol (allow.py:148) and the file spells the constant without
    it, so both spellings have to count as the same entry here.
    """
    spellings = {name, name.removeprefix("_"), f"_{name}"}
    return [section for section in ("classes", "selectors", "symbols")
            if any(item in spellings for item in getattr(block, section))]


def inspect(toml: Path) -> tuple[list[str], list[Block]]:
    """Return the failures against every requirement, and the parsed blocks.

    An OSError from the read is left to propagate: main() catches it and answers 1, the code this
    script documents for a file it cannot read. Folding it into the failure list would be wrong in
    --needs-patch mode, where a failure list means "the patch is needed" (exit 0) and an unreadable
    file means "neither answer is known".
    """
    try:
        blocks = parse_blocks(toml.read_text(encoding="utf-8").splitlines())
    except ValueError as error:
        return ([f"{toml}: cannot read the [[legacy]] blocks: {error}"], [])

    failures: list[str] = []
    for block in blocks:
        if block.unknown:
            failures.append(
                f"{toml}: the [[legacy]] block at line {block.line} carries "
                f"{', '.join(block.unknown)}, which this checker cannot classify; teach it the key "
                f"or move the entry")

    owners: dict[str, Block] = {}
    for name, expected_section in REQUIRED.items():
        hits = [(block, section) for block in blocks for section in occurrences(block, name)]
        if not hits:
            failures.append(
                f"{toml}: {name} appears in no [[legacy]] block; either the patch was not applied, or "
                f"the entry was dropped instead of gated")
            continue
        if len(hits) > 1:
            where = ", ".join(f"line {block.line} ({section})" for block, section in hits)
            failures.append(
                f"{toml}: {name} appears {len(hits)} times ({where}); the audit rejects a repeat when "
                f"both entries carry the same requires list (allow.py:232), and a second ungated copy "
                f"is exactly the entry the run reports as not used")
            continue
        block, section = hits[0]
        if section != expected_section:
            failures.append(
                f"{toml}: {name} is in the {section} list at line {block.line}; the split files it "
                f"under {expected_section}")
        elif block.requires_os is None:
            failures.append(
                f"{toml}: {name} sits in the block at line {block.line}, which has no requires-os "
                f"clause; an ungated entry is compiled in at 16.1 and reported as not used")
        elif block.requires_os != [GATE]:
            failures.append(
                f"{toml}: {name} sits in the block at line {block.line} with requires-os = "
                f"{block.requires_os!r}, not {[GATE]!r}")
        elif block.requires is not None:
            failures.append(
                f"{toml}: {name} sits in the block at line {block.line}, which also carries "
                f"requires = {block.requires!r}; the audit reads ENABLE_* from "
                f"GCC_PREPROCESSOR_DEFINITIONS only, so a -D the build passes in OTHER_CFLAGS cannot "
                f"gate this entry")
        else:
            owners[name] = block

    # Each group shares one block because it shares one guard. Two gated blocks holding one name each
    # would satisfy every per-name check above and still not be the shape the patch writes, so
    # grouping is asserted once every member has already passed its own checks.
    for group in GROUPS:
        members = group["members"]
        if not all(name in owners for name in members):
            continue
        lines = sorted(owners[name].line for name in members)
        if len(set(lines)) > 1:
            failures.append(
                f"{toml}: {', '.join(members)} are in different blocks ({lines}); the split puts "
                f"them together because {group['why']}")
            continue
        block = owners[members[0]]
        listed = getattr(block, group["section"])
        if sorted(listed) != sorted(members):
            failures.append(
                f"{toml}: the block at line {block.line} must hold exactly "
                f"{', '.join(sorted(members))} in its {group['section']} list, not {listed!r}")
    return (failures, blocks)


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Require the six legacy SPI names to be gated behind iOS 17.0.",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    parser.add_argument("--toml", required=True, type=Path,
                        help="AllowedSPI-legacy.toml in the patched WebKit tree")
    parser.add_argument("--needs-patch", action="store_true",
                        help="exit 0 when the file still needs the patch, 3 when it already satisfies it")
    args = parser.parse_args()

    if not args.toml.is_file():
        # The 18.3.1 tree has no Source/WebCore/Configurations/AllowedSPI-legacy.toml, and no
        # WK_AUDIT_SPI in its WebCore.xcconfig either, so this ref has no audit to pass. Both
        # modes answer "not needed" there: a missing file cannot be patched, and reporting it as
        # needing the patch would make the precheck contradict the apply loop's --check.
        if args.needs_patch:
            print(f"not needed: {args.toml} does not exist at this ref, so this tag runs no WebCore SPI audit")
            return 3
        print(f"SKIP: {args.toml} does not exist at this ref, so this tag runs no WebCore SPI audit")
        return 0

    try:
        failures, blocks = inspect(args.toml)
    except OSError as error:
        print(f"cannot read {args.toml}: {error.strerror or error}", file=sys.stderr)
        if args.needs_patch:
            print("neither answer is known, so the precheck loop must not read this as a skip "
                  "(exit 3 would mean that)", file=sys.stderr)
        return 1
    gated = sum(1 for block in blocks if block.requires_os == [GATE])
    print(f"{args.toml}: {len(blocks)} [[legacy]] block(s), {gated} with requires-os = [{GATE!r}]")

    if args.needs_patch:
        if failures:
            print(f"NEEDS PATCH: {len(failures)} requirement(s) fail")
            for failure in failures:
                print(f"  - {failure}")
            return 0
        print("no patch needed: the six names already sit in their own gated blocks")
        return 3

    if failures:
        for failure in failures:
            print(f"FAIL: {failure}", file=sys.stderr)
        return 1
    print(f"OK: the six names sit in their groups in blocks gated at {GATE}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
