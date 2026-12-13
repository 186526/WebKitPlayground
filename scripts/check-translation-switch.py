#!/usr/bin/env python3
"""Require the iOS 16 message number translation to be switched on in exactly one guarded place.

Each file of the translation family adds three things: the translation tables, a switch member that
decides whether a connection uses them, and one call that sets it. The call sits in
AuxiliaryProcess::initialize, between creating the connection and opening it, guarded by
peerIsOlderGeneration(), which reads the width of the SDK aligned behavior bitmap the UI process sent.
The 18.3.1 file takes the predicate from patches/ios16-xpc-bootstrap-compat.patch; the 626 file
defines it inline, because the bootstrap patch is skipped on that tree (see the family note below).
This script fails when the call moves, is duplicated, loses its guard, or when the member is written
any other way.

Two topologies need opposite answers, and that is why the guard exists rather than a blanket on or
off:

  route B, both sides this build: the UI process loads our own WebKit.framework through
    scripts/install-webkit-override.sh, so both sides number messages identically and the flag must
    stay false. Switching translation on here renumbers messages that were correct, because both
    incoming tables are keyed by the shipped 16.1 numbering, which ends at 3184, while
    `InitializeConnection` is number 3076 on the 18.3.1 tree and 4729 on the 626 tree. 3076 is itself
    a 16.1 number, so 18.3.1's table renames the handshake to the message that number belongs to,
    MessageName::RemoteMediaPlayerProxy_VideoFrameForCurrentTimeIfChanged; 3076 is not in
    isKnownUnmappedIncomingNumber, so nothing flags the rename, the comparison against
    `MessageName::InitializeConnection` never fires, m_isConnected stays false and the page renders
    blank instead of reporting anything. 626's 4729 is past the table's last case, so
    translateIncomingMessageName answers MessageName::Invalid and ConnectionCocoa.mm tags the decoder
    droppedByTranslation while leaving its number as sent. That member's own handshake comparison
    still matches, because 4729 was never renamed. What translation on breaks there is the traffic
    after it: a 626 number the table has a case for is renamed to whichever 16.1 message carries that
    number, and one it has no case for is tagged, logged by processIncomingMessage as a number the
    table cannot map, and dropped before dispatch.

  route A, mixed generations: the UI process keeps the system framework, which is the shipped 16.1
    build, and only the helpers load this one, so the two sides number messages differently and the
    flag must be true. Measured on the device: MobileSafari loading /System against WebContent and
    Networking loading /var/jb. A 16.1 UI process sends an eight-byte SDK aligned behavior bitmap
    where this build's is sixteen, so peerIsOlderGeneration() answers true there and false on route B,
    which is the whole reason the call is guarded by it rather than by the deployment target.

  Neither answer can come from IOS_16_MESSAGE_NUMBER_TRANSLATION: it keys on
  __IPHONE_OS_VERSION_MIN_REQUIRED, which is below 180000 for every build this project makes, so it
  is constant 1 and says how the binary was built, not what its peer runs.

What it refuses, and why each combination is a defect rather than a preference:

  - A call to setShouldTranslateMessageNames anywhere other than the one permitted site, and more
    than one call there. The permitted site is a statement in
    Source/WebKit/Shared/AuxiliaryProcess.cpp that calls the setter and sits under an `if` on
    peerIsOlderGeneration(). A call split across lines is still one statement and is still counted,
    so folding it after the opening parenthesis does not hide it. A call in any other file, a second
    call, or the same call with its guard removed is a defect: without the guard the flag is turned
    on for route B, which is the failure the first paragraph describes; anywhere else it turns on a
    connection whose peer was never asked.

  - A member initialiser other than `{ false }` in Connection.h. IPC::Connection::Connection does
    not include MessageNumberTranslation.h, so an initialiser written as a macro name would be an
    undeclared identifier or, worse, a same-named macro from elsewhere; either way the member's
    actual default stops being visible where it is read. The patch keeps the literal.

  - Removal of the rationale. The patch's own comment is the only place that names the measured
    numbers and the wrong-16.1-tag defect. A future edit that deletes the comment and re-adds the
    switch would look like a small change; the anchors checked below make that edit fail here. Each
    anchor is a phrase that occurs exactly once in the prose, and the tests assert that, because a
    bare number occurs many times and would keep matching after its sentence was rewritten.

  - A table entry that disagrees with the prose. The prose check reads comments only, so a renumbered
    `case` or a mapping retargeted at another real message would otherwise pass. The tables are what
    a translated connection dispatches on, so the anchor pairs the prose names are read back out of
    the added code and compared. Three of the nine pairs are not named in the prose at all: they are
    read from the tables themselves and pinned because they are the neighbours of the pairs the prose
    does name, and a silent rename would move them instead.

  - Prose that sends a reader back to the 16.0-generation snapshot as the tables' basis. The tables
    were once rendered from Safari-614.1.9, and that basis is what translated the handshake to an
    unrelated message. A line that names 614.1.9 is allowed only when the same line, or the line
    after, calls it superseded, earlier or wrongly based.

  - A translation call that does not sit under the member. The switch is a setter call and two
    reads; guarding only the call leaves the reads, and a read is the cheapest place to make
    translation unconditional. Every added statement that calls `translateOutgoingMessageName` or
    `translateIncomingMessageName` must sit under an `if` whose condition cannot hold while the switch
    is off. A bare `{` runs the block always, and `IOS_16_MESSAGE_NUMBER_TRANSLATION` is 1 in this
    build because the deployment target is 16.1, so substituting the macro is the same as a bare brace
    with a reassuring name. The condition is read by its boolean structure rather than searched for the
    member's name, because `!m_shouldTranslateMessageNames`, `m_shouldTranslateMessageNames == false`
    and `m_shouldTranslateMessageNames || fallback` all mention the member and all run the block
    exactly when the switch is off. `UNLIKELY(...)`, `LIKELY(...)` and `static_cast<bool>(...)` are
    transparent: they return their argument's boolean value, and the guard is a hot-path check that a
    future edit would plausibly wrap in one, so they are read as the condition they wrap rather than
    refused. A guard written with its body on the same line — `if (m) { return; }`, `if (m) { }`,
    `if (m) goto done;` — is a complete statement that guards nothing after it, and so is one whose
    body does not open where the statement ends: `if (m) { } else if (ok) {` and `if (m) { x(); } do {`
    end with a brace that belongs to a branch which runs with the member false. Only two shapes put
    the guarded body right after the condition — nothing at all (the next statement is the body) or an
    opening `{`. A comment between the two is not part of the shape. An `else if (m) {` guards its own
    branch, and the last branch is the one read, so `if (ready) { } else if (m) {` is correctly
    guarded; the closing braces in front of it are stripped whatever their spacing, so a branch headed
    by `} } else if (m) {` is read as the same branch. A guard block ends where its `}` sits, not where
    its line ends: `if (m) { ... return; }` and `if (m) { ... } }` both close the block for the
    statements after them. An identifier that ends in `if` is not a branch head, so `m && notif(x)` is
    read as the conjunction it is. Comments and literals are read through one lexical view rather than
    at each site, so a `}` inside `"..."`, `'...'` or a comment does not close a block and a `{` inside
    one does not hide the closure that follows it; a `//` inside a string does not cut the statement
    short. A caller added to a third file is checked too, because the rule is a property of the call and
    not a list of the two files that first had one; only the two functions' own definitions and their
    header declarations are exempt, and that is decided by the file plus the declaration, so a new
    caller inside an exempt file still has to be guarded.

  - An assignment to the member outside the setter. It may only be written from the setter's own
    parameter. `= true`, a compound `|=`, and a parenthesised `(member) =` all compile and all turn
    the flag on; each is refused, while `==` stays a comparison.

  - A permitted call inside a preprocessor conditional. The call compiles unconditionally, because
    both declarations it needs are added without one, so a `#if` around it can only subtract. That is
    the shape this round's P1 took: `#if IOS_16_MESSAGE_NUMBER_TRANSLATION` wrapped the call, the
    macro is defined in MessageNumberTranslation.h, AuxiliaryProcess.cpp does not include that header,
    and `#if` on an identifier the translation unit cannot see is 0 — so the block was deleted by the
    preprocessor and the file read as wired while peerIsOlderGeneration() was never called. Every
    enclosing `#if`/`#ifdef`/`#ifndef` is reported by name and with the statement it surrounds, so a
    `#if 1`, a `#ifdef` on an unknown macro and a nested pair all fail the same way.

  - A permitted call that lands after `m_connection->open(`. `open` sends `InitializeConnection`
    immediately (ConnectionCocoa.mm:186-192), so a flag set after it leaves the first message
    untranslated on the link the flag exists for. The order is read from physical lines in the patch,
    not from the added-statement list, because `m_connection->open(*this)` is a context line: it is
    already in the file, so it carries a leading space and never appears among the `+` lines.

  - A predicate the call names but nothing defines, or one whose width branches do not store an
    answer. The source depends on the tree, so it is selected by what the translation file adds. The
    18.3.1 file adds neither half; `--bootstrap-patch` is read for it, for `bool
    peerIsOlderGeneration()`, for the `length == ownLength` and `length < ownLength` comparisons,
    and for the writes each branch makes: `= true` on the narrower branch, `= false` on the equal one
    and again on the wider `else`. The 626 file adds both halves, because that tree takes no
    bootstrap patch, so the same three facts are read from the translation file: the inline
    definition, one `if (<received width> < ownLength)` and the `else` that follows it, each writing
    the flag. A call to something nothing defines used to pass, which is the other half of the same
    P1; a 626 file whose inline definition was deleted used to pass too, because only the bootstrap
    patch was read and that patch does not apply on 626.

The script reads the patch files, not a checkout, so it runs before the build has a tree and cannot
be satisfied by a tree that happens to be patched differently from the deb. Two inputs are read: the
translation patch family, and the bootstrap patch, which is the predicate's source on the one tree
that takes it.

The family is two files, `ios16-ipc-message-number-translation.patch` for the 18.3.1 tree and
`ios16-ipc-message-number-translation-626.patch` for the 626 tree, because the two trees spell the
three hunks around the connection differently and no single file locates on both. Each file is a
complete patch for its own tree, so both carry the setter call and both carry the tables. That is not
two call sites in one binary: a checkout takes exactly one of the two files and skips the other on
tree shape, so the shipped tree contains one of them. The invariant this check enforces is therefore
per file, not per family: every file in the family that carries the call must satisfy every rule on
its own. A file that carries the call and breaks a rule fails the run; a family where no file carries
the call fails the run; two clean files pass, because they are alternate spellings and only one is
ever applied.

Usage:
  scripts/check-translation-switch.py
  scripts/check-translation-switch.py --patch patches/ios16-ipc-message-number-translation.patch
  scripts/check-translation-switch.py --patch patches/ios16-ipc-message-number-translation-626.patch
  scripts/check-translation-switch.py \\
      --bootstrap-patch patches/ios16-xpc-bootstrap-compat.patch

`--patch` may be repeated, and defaults to both files of the family resolved from this script's own
location. `--bootstrap-patch` defaults to patches/ios16-xpc-bootstrap-compat.patch resolved the same
way, not from wherever `--patch` points. `--patch` may name a translation patch outside `patches/`,
and a file that adds only the call is still held to the repository's own bootstrap patch, so a bad
copy sitting next to an outside patch is not what gets checked. A file that adds the predicate or the
width record instead is checked against itself, because on that tree it is the only source. CI passes
neither path, which is why the delivered pair is the one under test.

Exit 0 when every translation patch that carries the setter call has it as the single guarded one,
outside every preprocessor conditional and before `m_connection->open(`, with its predicate defined
with all three width branches writing the flag, its reads asking the member, its rationale present and
its table anchors holding, and every hunk header matching its body, and when at least one file carries
the call; 1 on any violation, including a bootstrap patch that cannot be read or decoded, because
check_predicate_is_defined reports that as a violation rather than as a usage error; 2 when a
translation patch named by `--patch` cannot be read or decoded. A file that is not UTF-8 fails each
check the same way a missing one does: both are read errors, so neither escapes as a traceback.
"""
from __future__ import annotations

import argparse
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import NamedTuple

PATCHES = Path(__file__).resolve().parent.parent / "patches"
# The family, in the order the apply loop walks it. The loop walks a glob, and `-626.patch` sorts
# first there because `-` (0x2D) precedes `.` (0x2E); this tuple puts `.patch` first anyway, because
# its order is the family's rather than the glob's. It sets the order the default and repeated
# `--patch` are checked in, and the first is the 18.3.1 tree's, the second the 626 tree's. Both are
# default because they are alternate complete patches and exactly one is applied per checkout, so
# checking the one the run happens to build would leave the other unverified.
DEFAULT_PATCH = (
    PATCHES / "ios16-ipc-message-number-translation.patch",
    PATCHES / "ios16-ipc-message-number-translation-626.patch",
)
# The patch that defines the predicate the call is guarded by. Read as well as the translation patch,
# because a call to a function nothing defines passes a check that only looks at the call.
DEFAULT_BOOTSTRAP_PATCH = PATCHES / "ios16-xpc-bootstrap-compat.patch"

# The setter the patch adds to Connection.h. Any uncommented mention of a call is a violation; the
# declaration and the member stay, because the flag has to exist to be read.
SETTER = re.compile(r"\bsetShouldTranslateMessageNames\s*\(")
# A whole statement that sets the flag: an object, the call, and one argument. The object is not
# pinned to `m_connection`, because `m_connection.get()->...` and a named local are the same call
# and the file is already restricted to the one helper connection.
SETTER_CALL_STATEMENT = re.compile(
    r"^(?P<object>[A-Za-z_][A-Za-z_0-9]*(?:\s*(?:->|\.|\s)\s*[A-Za-z_][A-Za-z_0-9]*)*)\s*"
    r"->\s*setShouldTranslateMessageNames\s*\(\s*(?P<argument>[^()]*?)\s*\)$")
# The predicate, as a condition the guard reader has to see. The evaluator below is written for the
# member's name; this one is a call with no arguments, so it is matched as a token rather than
# evaluated, and any condition containing it counts as the guard.
PEER_CONDITION_TOKEN = "peerIsOlderGeneration"
# The two width comparisons, matched whole so `<=` is not read as `<` and a longer `==` expression is
# not read as the equal-width test.
EQUAL_WIDTH = re.compile(r"\blength\s*==\s*ownLength\b")
NARROWER_WIDTH = re.compile(r"\blength\s*<\s*ownLength\b")
# The width record itself, which says which source owns the predicate. The 626 tree takes no bootstrap
# patch, so on that tree the translation file records the width in XPCServiceEntryPoint.mm and defines
# the predicate inline in MessageNumberTranslation.h. The 18.3.1 file has no such line: its width
# record is in the bootstrap patch. Selecting on the record rather than on the definition keeps a file
# whose definition was deleted under the inline rules, where it fails, instead of falling back to the
# bootstrap patch and passing on a definition its own tree never sees.
WIDTH_RECORD = re.compile(
    r"ownLength\s*=\s*[A-Za-z_][A-Za-z_0-9]*(?:->|\.)\s*storageLengthInBytes\s*\(\s*\)")
# The narrower test in the inline form, which is braceless and has no equal-width branch. `<=` does
# not match, because the `<` is anchored between spaces.
INLINE_NARROWER = re.compile(r"^if\s*\(.*\s<\s*ownLength\s*\)$")

# A call, as opposed to the declaration whose parameter list follows the same name. The declaration
# has a parameter; a call has an argument or no argument at all and is not preceded by a return type.
DECLARATION_HINTS = ("void setShouldTranslateMessageNames", "bool setShouldTranslateMessageNames")

# The member initialiser, which must stay a literal false. Written as a macro it depends on a header
# Connection.h does not include.
MEMBER = re.compile(r"\bbool\s+m_shouldTranslateMessageNames\s*\{([^}]*)\}")

# Text the patch must keep. Each entry is a claim a reader relies on to judge a future change.
#
# Every needle must occur exactly once in the patch's added comment prose. A needle that is a bare
# number or a bare tag name occurs several times in this file, so altering or deleting the sentence
# it came from would leave other occurrences matching and the check would pass: `2478` alone appears
# both as a prose anchor and as a table case label, and the releases tag appears three times. Each
# needle therefore carries the words that make it unique, and `test-check-translation-switch.py`
# asserts the uniqueness as an invariant rather than leaving it to be re-checked by eye.
#
# The needles are matched against the added comment prose only, never against code. Several of the
# numbers below are also real case labels in the tables (`case 2478:`, `return 3086`), so a search
# over the whole patch would match them whatever the prose said.
#
# The sentences split along the family's own seam. Both members are generated against the shipped
# 16.1 tag as the older side, so the older tag's identity, its size, the four anchors its header
# yields and the handshake case that reads its number are the same sentence in both files and live
# in `SHARED_RATIONALE`. The newer side is each member's own tree, so every count that mentions it
# differs: 18.3.1 has 4086 numbers and 2911 shared names, 626 has 4993 and 2616. Those sentences,
# and the whole handshake narrative around the newer side's number for `InitializeConnection`, live
# in `FAMILY_RATIONALE` per member. Which member a patch is comes from the same judgement that
# decides who owns the predicate, `owns_predicate`: a file that defines the predicate or records the
# width is the 626 file, and one that adds neither is the 18.3.1 file. A single list would have to
# name both trees' numbers, and then neither file could satisfy it.
#
# The older tag is the whole point of the table: an earlier table was rendered from a 16.0-generation
# snapshot and translated the handshake to an unrelated message, so a needle naming the tag is what
# keeps that regression from coming back unnoticed.
SHARED_RATIONALE = (
    ("the shipped 16.1 number for InitializeConnection and the incoming case that reads it",
     "puts it at 2478, and 2478 is the entry the incoming table needs"),
    ("that incoming case written out", "`case 2478: return MessageName::InitializeConnection;`"),
    ("the handshake comparison that then never fires",
     "`decoder->messageName() == MessageName::InitializeConnection`"),
    ("the count of 16.1 numbers past this enumeration's end", "no 16.1 number falls off this enumeration's end"),
    ("the shipped 16.1 enumeration's size and tag",
     "shipped 16.1 enumeration (releases/Apple/Safari-16.1-iOS-16.1) has 3185"),
    ("the tag the tables were generated from", "generated from that shipped 16.1 tag"),
    ("one unmapped incoming message, by number", "`Terminate` is number 2483"),
    ("the first anchor the older tag produces",
     "Read from the 16.1 header's own messageIsSync comparison rather than counted here"),
    ("the tag's own version, which identifies the build on the device",
     "releases/Apple/Safari-16.1-iOS-16.1 (614.2.9.0.10), the same build the system"),
    ("the three anchors read out of the tag's header", "2946, InitializeConnection 2478 and Last 3184"),
    ("the generator's exit status and the four counts it prints",
     "`scripts/gen-ipc-message-number-tables.py` exits 0 (rc=0) and reports four"),
)

# The counts each member's newer side produces, and where the handshake lands on it. Keyed by member
# name, which is the tree tag the file is generated for rather than a path, so a copy of a file under
# another name is still read as the member its own content says it is.
FAMILY_RATIONALE = {
    "18.3.1": (
        ("InitializeConnection is 3076 in this tree", "`InitializeConnection` is number 3076 in this tree"),
        ("the message 3076 is read as against the shipped 16.1 enumeration",
         "is MessageName::RemoteMediaPlayerProxy_VideoFrameForCurrentTimeIfChanged"),
        ("the same-number count of the index comparison",
         "5 happen to carry the same number on both sides"),
        ("the different-number count", "and 2906 do not"),
        ("the entry-count difference, written as a subtraction", "4086 - 3185 = 901 entries were inserted"),
        ("the two one-sided counts", "274 names exist only in 16.1 and 1175 only in this tree"),
        ("the tree's own size", "This tree has 4086 numbers"),
        ("the split of the 1175 one-sided names around the synchronous boundary",
         "852 of the 1126 that are outside it"),
        ("the shared, one-sided and unmapped counts the generator prints",
         "2911 shared, 274 only older, 1175 only newer"),
        ("the unmapped-incoming count, stated as a count",
         "1175 only newer, and 708 unmapped"),
    ),
    "626": (
        ("InitializeConnection is 4729 in this tree", "`InitializeConnection` is number 4729 in this tree"),
        ("the message the 16.1 handshake number reads as on this tree",
         "MessageName::VideoPresentationManager_SetRequiresTextTrackRepresentation"),
        ("the same-number count of the index comparison",
         "1 happens to carry the same number on both sides"),
        ("the different-number count", "and 2615 do not"),
        ("the entry-count difference, written as a subtraction", "4993 - 3185 = 1808 entries were inserted"),
        ("the two one-sided counts", "569 names exist only in 16.1 and 2377 only in this tree"),
        ("the tree's own size", "This tree has 4993 numbers"),
        ("the split of the 2377 one-sided names around the synchronous boundary",
         "1717 of the 2297 that are outside it"),
        ("the shared, one-sided and unmapped counts the generator prints",
         "2616 shared, 569 only older, 2377 only newer, and 943 unmapped"),
        ("that 3076 is not the handshake on this tree",
         "it is WebInspectorUIProxy_SendMessageToBackend"),
    ),
}

# A mention of the setter inside a comment is documentation, not a call. The patch's added lines all
# start with '+', so anchoring the match on the code form keeps comments out of the count without
# trying to parse C++ comments.
ADDED_LINE = re.compile(r"^\+(.*)$")


@dataclass
class Violation:
    reason: str
    detail: str


# The one lexical view every structural decision reads. C++ comments and literals are file-wide rules,
# and the checks below used to re-derive them at each site: `strip_comment` cut at the first `//` even
# when it sat inside a string, and the brace counters read a `{` inside a literal as a block. That made
# every round of review find a new spelling on the same seam. The scan below is the only place that
# reads a character of the raw statement as lexical structure.
#
# The order is the rule, not a preference. A comment is skipped before a literal is looked for, because
# an apostrophe in ordinary prose — `/* don't */`, `// it's` — would otherwise open a character literal
# and swallow the rest of the line. A literal is skipped before a `//` or a `/*` inside it is looked for,
# because `log("http://x")` and `"a /* b"` carry those sequences as data.
#
# What a literal's content is replaced with. `?` is not a token the condition grammar knows, not an
# operator, and not a brace or parenthesis, so a condition that contains a literal stays unreadable to
# the evaluator and is refused — which is the direction that matters. The quotes go too: leaving `"`
# in place would let the next literal's opening quote be found inside the replacement.
LITERAL_SENTINEL = "?"
# A comment becomes a single space, which is what separates the code on either side of it without
# joining two tokens into one.
COMMENT_SENTINEL = " "
# `R"delimiter(`, with an empty delimiter allowed. Matched at the position the scan is on, so the anchor
# is the caller's loop rather than `^`.
RAW_STRING_HEAD = re.compile(r'R"(?P<delimiter>[^()\\\s]{0,16})\(')
# A pp-number as C++14 spells a digit separator: `1'000`, `0xFF'FF`, `1'000'000`. The apostrophe there
# is punctuation inside a number, not a quote, and reading it as one swallowed the rest of the
# statement: `RELEASE_LOG(IPC, "%d", 1'000); }` counted no closer, so a setter call written after it
# passed the whole check.
#
# The rule is the one the standard states for a pp-number, evaluated left of the apostrophe. Everything
# from the start of the identifier-like run must be `[0-9A-Za-z_.]` and the run must start with a
# digit; the character after the apostrophe must be alphanumeric. `u8'1'` is a character constant
# because its prefix starts with `u`, and `'}'` is one because the character before it is not part of a
# digit-leading run.
PP_NUMBER_RUN = re.compile(r"[0-9A-Za-z_.]+$")
DIGIT = re.compile(r"[0-9]")
ALPHANUMERIC = re.compile(r"[0-9A-Za-z]")


class LexicalRegion(NamedTuple):
    """One run of comment or literal text, by raw offset, and whether its delimiter pair closed."""

    kind: str
    start: int
    end: int
    closed: bool


def is_digit_separator(statement: str, position: int) -> bool:
    """True when the apostrophe at `position` sits inside a pp-number, as `1'000` does.

    C++14 lets a digit separator appear between digits of a number. The test is the pp-number rule read
    from the left: the run of identifier-like characters ending just before the apostrophe must be
    non-empty, must consist of `[0-9A-Za-z_.]`, and must start with a digit; the character after the
    apostrophe must be alphanumeric. Every other apostrophe opens a character constant.

    Both halves are load-bearing, on different shapes. The start-digit half keeps `u8'1'` a character
    constant, because `u8` is an encoding marker rather than a number, and it is also what refuses
    `'1'`, whose run before the quote is empty. The following-character half keeps `1';` a quote: a
    run that starts with a digit is not enough on its own, because the character after the apostrophe
    decides whether a number continues there.
    """
    run = PP_NUMBER_RUN.search(statement, 0, position)
    if not run or not DIGIT.match(run.group(0), 0):
        return False
    following = position + 1
    return following < len(statement) and bool(ALPHANUMERIC.match(statement, following))


def lexical_regions(statement: str) -> list[LexicalRegion]:
    """The spans of the statement that are comment or literal text.

    A statement is a fragment of a line, so a `/*` with no `*/` runs to the end of the fragment and a
    quote with no partner does the same; `closed` records which happened, because an unterminated
    block comment makes the fragment malformed in a way callers still refuse.

    A raw string is read by its own rule — `R"delim( ... )delim"` — and before the plain literal case,
    because `R"x(})x"` would otherwise be read as `R` followed by the literal `"x(}"`, leaving the `)x"`
    that follows as code. The delimiter is copied out of the opener, so a quote or a brace between the
    parentheses is text here exactly as it is text to the compiler.
    """
    regions: list[LexicalRegion] = []
    position = 0
    length = len(statement)
    while position < length:
        if statement.startswith("/*", position):
            end = statement.find("*/", position + 2)
            closed = end >= 0
            end = length if not closed else end + 2
            regions.append(LexicalRegion("comment", position, end, closed))
            position = end
            continue
        if statement.startswith("//", position):
            regions.append(LexicalRegion("comment", position, length, True))
            position = length
            continue
        raw = RAW_STRING_HEAD.match(statement, position)
        if raw:
            terminator = ")" + raw.group("delimiter") + '"'
            end = statement.find(terminator, raw.end())
            closed = end >= 0
            end = length if not closed else end + len(terminator)
            regions.append(LexicalRegion("literal", position, end, closed))
            position = end
            continue
        opener = statement[position]
        if opener in ('"', "'"):
            if opener == "'" and is_digit_separator(statement, position):
                position += 1
                continue
            cursor = position + 1
            while cursor < length:
                if statement[cursor] == "\\":
                    cursor += 2
                    continue
                if statement[cursor] == opener:
                    cursor += 1
                    break
                cursor += 1
            closed = cursor <= length and cursor > position + 1 and statement[cursor - 1] == opener
            end = min(cursor, length)
            regions.append(LexicalRegion("literal", position, end, closed))
            position = end
            continue
        position += 1
    return regions


def code_view(statement: str) -> str:
    """The statement with comments and literal contents replaced, so structure can be read from it.

    Length is not preserved: a region becomes one sentinel character, which is all the brace counters
    and the condition evaluator need. The result is what `count_unmatched_closers`, `if_parts`,
    `condition_implies_member`, `strip_comment` and the condition tokeniser read; none of them look at
    the raw statement again.
    """
    view: list[str] = []
    cursor = 0
    for region in lexical_regions(statement):
        view.append(statement[cursor:region.start])
        view.append(COMMENT_SENTINEL if region.kind == "comment" else LITERAL_SENTINEL)
        cursor = region.end
    view.append(statement[cursor:])
    return "".join(view)


def has_unterminated_block_comment(statement: str) -> bool:
    """True when a `/*` in the statement has no `*/` before the statement ends."""
    return any(region.kind == "comment" and not region.closed
               for region in lexical_regions(statement))


def strip_comment(line: str) -> str:
    """Drop a trailing comment so a mention in prose is not read as code.

    Reads the lexical regions rather than searching the raw text, so a `//` inside a string is left
    alone: `log("http://x")` used to be cut at the `//` and lose the rest of the line, including the
    brace that closed a guard.
    """
    for region in lexical_regions(line):
        if region.kind == "comment" and line.startswith("//", region.start):
            return line[:region.start]
    return line



def added_code_lines(patch: str) -> list[str]:
    """The lines the patch adds, with comments removed and the leading '+' stripped."""
    lines = []
    for raw in patch.splitlines():
        match = ADDED_LINE.match(raw)
        if not match:
            continue
        code = strip_comment(match.group(1)).strip()
        if code:
            lines.append(code)
    return lines


# A statement is what a call has to be read as: `setShouldTranslateMessageNames` and its argument may
# sit on different lines, and a check that reads one line at a time misses the call the moment it is
# wrapped. The added code is joined back into statements with the usual continuation shapes: an
# unclosed parenthesis, a trailing comma or arrow, or a next line that opens with a call or member
# access. Measured against the committed patch: 7670 added lines become 7662 statements, so 8 joins,
# and all 8 fall in two places — the licence header (7) and a project.pbxproj list (1). None of the
# 5953 `case` statements is joined into its neighbour, which is what keeps a correct patch from being
# read as a violation.
CONTINUES_AFTER = (",", "\\", "&&", "||", "->", ".", "=")
# `=` is in this set too: `m_shouldTranslateMessageNames\n    = true;` puts the operator at the head of
# the second line, and splitting there leaves a statement with no member in it to check.
CONTINUES_BEFORE = ("(", ".", "->", ",", "=")
FILE_HEADER = re.compile(r"^diff --git a/(\S+) b/")


def added_code_statements(patch: str) -> list[tuple[str, str]]:
    """The patch's added code as (file, statement) pairs, with wrapped statements joined.

    Statements are joined within one file only: a call split across a file boundary is not a call.
    """
    per_file: list[tuple[str, str]] = []
    path = ""
    for raw in patch.splitlines():
        header = FILE_HEADER.match(raw)
        if header:
            path = header.group(1)
            continue
        match = ADDED_LINE.match(raw)
        if not match:
            continue
        code = strip_comment(match.group(1)).strip()
        if code:
            per_file.append((path, code))

    statements: list[tuple[str, str]] = []
    current_path, current, depth = "", "", 0
    for index, (line_path, code) in enumerate(per_file):
        if current and line_path != current_path:
            statements.append((current_path, current))
            current, depth = "", 0
        current_path = line_path
        # A preprocessor directive is one line by definition, and the line after it is a statement of
        # its own even when it opens with `(`. Joining across that boundary would report an assignment
        # as part of the enclosing `#if` and could hide which statement actually carried it.
        if code.startswith("#"):
            if current:
                statements.append((current_path, current))
                current, depth = "", 0
            statements.append((line_path, code))
            continue
        current = code if not current else current + " " + code
        depth = max(0, depth + code.count("(") - code.count(")"))
        following = per_file[index + 1][1] if index + 1 < len(per_file) and per_file[index + 1][0] == line_path else ""
        # A line that opens or closes a block ends the statement there. Without this a body written as
        # `{` on its own line is joined to the first line of that body whenever the body starts with a
        # `(` — the argument of a `(void)param;` or a `(Type)value` cast — and the `{` then never opens
        # the block, so everything inside it is read as unguarded and unsettered.
        if current.endswith("{"):
            statements.append((current_path, current))
            current, depth = "", 0
            continue
        if depth > 0 or current.endswith(CONTINUES_AFTER) or (following and following.startswith(CONTINUES_BEFORE)):
            continue
        statements.append((current_path, current))
        current, depth = "", 0
    if current:
        statements.append((current_path, current))
    return statements


# The one file the setter call may live in. It is the file whose single createClientConnection call
# produces the helper-to-UI connection, so it is the only place where "the peer across this
# connection" is the UI process the SDK aligned behavior bitmap described.
SETTER_CALL_FILE = "Source/WebKit/Shared/AuxiliaryProcess.cpp"

# The predicate the call has to sit under. Pinned as a name rather than accepted as "any condition"
# because the condition is the whole fix: the setter is correct only when it asks whether the peer is
# older, and any other condition either drops the translation route A needs or turns it on for
# route B. Its definition and the width record are added by patches/ios16-xpc-bootstrap-compat.patch
# on the 18.3.1 tree and by the translation file itself on the 626 tree, which takes no bootstrap
# patch; `check_predicate_is_defined` selects between the two from the translation file's own lines.


# A preprocessor conditional, which decides whether the lines beneath it exist at all. Read because a
# call wrapped in one is a call the compiler may never see: `#if IOS_16_MESSAGE_NUMBER_TRANSLATION`
# around the permitted block dropped it, since the macro is defined in a header
# AuxiliaryProcess.cpp does not include, and the file then read as though it were wired.
CONDITIONAL_OPEN = re.compile(r"^#\s*(if|ifdef|ifndef)\b(.*)$")
CONDITIONAL_MIDDLE = re.compile(r"^#\s*(elif|else)\b")
CONDITIONAL_CLOSE = re.compile(r"^#\s*endif\b")

# The statements the call has to sit between, in this order. `createClientConnection` makes the
# helper-to-UI connection, and `open` sends `InitializeConnection` on it immediately
# (ConnectionCocoa.mm:186-192), so a flag set after `open` leaves the first message untranslated and
# the handshake compares a number the peer never wrote.
CREATES_CONNECTION = "createClientConnection"
OPENS_CONNECTION = "->open("


def conditional_stack_at(statements: list[tuple[str, str]], path: str) -> dict[int, tuple[str, ...]]:
    """The preprocessor conditionals enclosing each statement of `path`, as a stack of conditions.

    Only the added lines are walked, so a conditional that already exists in the file being patched is
    not seen. That is the right boundary: the check can only judge what the patch itself writes, and a
    wrapper the patch adds is the failure this rule is for.
    """
    stacks: dict[int, tuple[str, ...]] = {}
    stack: list[str] = []
    for index, (statement_path, statement) in enumerate(statements):
        if statement_path != path:
            stacks[index] = ()
            continue
        opened = CONDITIONAL_OPEN.match(statement)
        if opened:
            stacks[index] = tuple(stack)
            stack.append(statement)
            continue
        if CONDITIONAL_MIDDLE.match(statement) or CONDITIONAL_CLOSE.match(statement):
            stacks[index] = tuple(stack)
            if CONDITIONAL_CLOSE.match(statement) and stack:
                stack.pop()
            continue
        stacks[index] = tuple(stack)
    return stacks


def statement_index_of(statements: list[tuple[str, str]], path: str, needle: str) -> int | None:
    for index, (statement_path, statement) in enumerate(statements):
        if statement_path == path and needle in code_view(statement):
            return index
    return None


def statement_is_permitted_setter_statement(statement: str) -> bool:
    """True when the statement is `m_connection->setShouldTranslateMessageNames(true);` and no other.

    Both halves matter. The call has to set the flag on: `setShouldTranslateMessageNames(false)` is
    harmless but is also not the translation route A needs, and accepting it would let a patch pass
    while translating nothing. The argument is therefore read, and a call whose argument is anything
    other than `true` is reported.
    """
    stripped = code_view(statement).strip().rstrip(";").strip()
    found = SETTER_CALL_STATEMENT.match(stripped)
    return bool(found) and found.group("argument").strip() == "true"


def check_setter_call(patch: str) -> list[Violation]:
    """Allow exactly one setter call, in AuxiliaryProcess.cpp, under the peer-generation predicate.

    Every other occurrence is a violation, and so is a permitted file with no call at all. The rule
    used to be "no call anywhere", because both sides of the connection ran this build; it is now
    "one call, guarded", because route A has a 16.1 UI process on the other end and the guard is what
    tells the two topologies apart at run time.

    A statement is joined across lines before it is read, so a call folded after the opening
    parenthesis is the same one statement. Two calls in one file are two violations of the "exactly
    one" rule, which is why the count is compared at the end rather than only per statement.
    """
    statements = added_code_statements(patch)
    blocks = enclosing_blocks(statements)
    violations = []
    permitted = []

    for index, (path, statement) in enumerate(statements):
        view = code_view(statement)
        if not SETTER.search(view):
            continue
        if any(hint in view for hint in DECLARATION_HINTS):
            continue
        if path != SETTER_CALL_FILE:
            violations.append(
                Violation(
                    "the patch calls setShouldTranslateMessageNames outside %s" % SETTER_CALL_FILE,
                    "only the helper-to-UI connection may translate, and only that file creates it; "
                    "a call here would ask some other connection's peer and turn translation on "
                    "where both sides already agree: %s: %s" % (path, statement),
                )
            )
            continue
        if not statement_is_permitted_setter_statement(statement):
            violations.append(
                Violation(
                    "the patch calls setShouldTranslateMessageNames with something other than true",
                    "the permitted call has to turn translation on; a call that passes false is a "
                    "no-op that would let a patch pass this check while translating nothing: "
                    "%s: %s" % (path, statement),
                )
            )
            continue
        permitted.append((index, statement))

    if not permitted:
        violations.append(
            Violation(
                "the patch no longer calls setShouldTranslateMessageNames",
                "expected one call in %s under peerIsOlderGeneration(); without it route A, where "
                "a 16.1 UI process talks to this build, never translates and the handshake fails"
                % SETTER_CALL_FILE,
            )
        )
        return violations

    if len(permitted) > 1:
        violations.append(
            Violation(
                "the patch calls setShouldTranslateMessageNames more than once",
                "expected exactly one call in %s, found %d; a second call is a second route to "
                "translation that this check cannot reason about"
                % (SETTER_CALL_FILE, len(permitted)),
            )
        )

    for index, statement in permitted:
        if not guarded_by_peer_predicate(blocks[index], statements, index):
            chain = blocks[index]
            found = "no enclosing block" if not chain else "the blocks `%s`" % "` < `".join(chain)
            violations.append(
                Violation(
                    "the setter call in %s is not guarded by peerIsOlderGeneration()"
                    % SETTER_CALL_FILE,
                    "expected `if (peerIsOlderGeneration())` around %s, found %s; unguarded, the flag "
                    "is on for route B as well, where both sides run this build and the tables "
                    "renumber messages that already agree, including InitializeConnection"
                    % (statement.strip(), found),
                )
            )

    violations += check_call_is_not_conditional(statements, permitted)
    violations += check_call_precedes_open(patch, permitted, statements)
    return violations


def check_call_is_not_conditional(
    statements: list[tuple[str, str]], permitted: list[tuple[int, str]]
) -> list[Violation]:
    """Refuse a permitted call that sits inside a preprocessor conditional.

    The call compiles unconditionally: the setter is declared in Connection.h and the predicate in
    AuxiliaryProcess.h, both added by these patches without a condition. Wrapping it in `#if` can
    therefore only subtract: `#if IOS_16_MESSAGE_NUMBER_TRANSLATION` around it dropped the whole block,
    because that macro is defined in MessageNumberTranslation.h, which AuxiliaryProcess.cpp does not
    include, and `#if` on an undefined identifier is 0. CI does not catch it either, since the
    workflow passes `GCC_TREAT_WARNINGS_AS_ERRORS=NO` with `-Wno-error`, so the `-Wundef` diagnostic
    that would name it is only a warning. The block then read as if it were wired while
    `peerIsOlderGeneration()` was never called.
    """
    stacks = conditional_stack_at(statements, SETTER_CALL_FILE)
    violations = []
    for index, statement in permitted:
        enclosing = stacks.get(index, ())
        if not enclosing:
            continue
        violations.append(
            Violation(
                "the setter call in %s is inside a preprocessor conditional, so it may not compile"
                % SETTER_CALL_FILE,
                "the call needs no condition: the setter and peerIsOlderGeneration() are both added "
                "unconditionally, so `#if` can only remove the call. Found it under `%s`, around %s; "
                "an `#if` on a macro this file cannot see evaluates to 0 and drops the block, which "
                "leaves route A untranslated while the file reads as though it were wired"
                % ("` then `".join(enclosing), statement.strip()),
            )
        )
    return violations


def check_call_precedes_open(patch: str, permitted: list[tuple[int, str]], statements) -> list[Violation]:
    """Refuse a permitted call that lands after `m_connection->open(`.

    `open` sends `InitializeConnection` immediately (ConnectionCocoa.mm:186-192), so the flag has to be
    set before it. After it, the first message leaves untranslated and the handshake compares a number
    the peer never wrote, which is the failure the guard exists to prevent.

    The comparison is by physical line in the patch text, because `m_connection->open(*this)` is a
    context line: it already exists in the file, so it carries a leading space rather than a `+` and is
    absent from the added-statement list. Reading ordering from that list alone silently compared the
    call to nothing, which is how a call moved after `open` kept passing.
    """
    in_file = False
    call_lines: list[int] = []
    create_line = None
    open_line = None
    for physical, raw in enumerate(patch.splitlines(), 1):
        header = FILE_HEADER.match(raw)
        if header:
            in_file = header.group(1) == SETTER_CALL_FILE
            continue
        if not in_file or not raw:
            continue
        marker, body = raw[:1], raw[1:]
        if marker == "-":
            continue
        if OPENS_CONNECTION in body and open_line is None:
            open_line = physical
        if CREATES_CONNECTION in body and create_line is None:
            create_line = physical
        if marker != "+":
            continue
        view = strip_comment(body)
        if not SETTER.search(view) or any(hint in view for hint in DECLARATION_HINTS):
            continue
        if statement_is_permitted_setter_statement(body):
            call_lines.append(physical)

    violations = []
    for call_line in call_lines:
        if create_line is not None and call_line < create_line:
            violations.append(
                Violation(
                    "the setter call in %s runs before the connection it configures exists"
                    % SETTER_CALL_FILE,
                    "expected the call after `%s` and before `%s`, found it at line %d, before the "
                    "connection is created at line %d"
                    % (CREATES_CONNECTION, OPENS_CONNECTION, call_line, create_line),
                )
            )
        if open_line is not None and call_line > open_line:
            violations.append(
                Violation(
                    "the setter call in %s runs after m_connection->open(" % SETTER_CALL_FILE,
                    "expected the call before `%s` at line %d, found it at line %d; open sends "
                    "InitializeConnection immediately, so a flag set afterwards leaves the handshake "
                    "untranslated" % (OPENS_CONNECTION, open_line, call_line),
                )
            )
    return violations


# The flag is read at exactly these two places, and each read guards one translation call. Pinning the
# guard by the call it wraps rather than by a line number is what makes "the condition is unchanged"
# a fact about the code: replacing the condition with a bare `{` removes the `if` statement, and
# replacing it with IOS_16_MESSAGE_NUMBER_TRANSLATION keeps an `if` but not this one.
READ_SITES = (
    ("Source/WebKit/Platform/IPC/Connection.cpp", "translateOutgoingMessageName(",
     "the send path that rewrites an outgoing message number"),
    ("Source/WebKit/Platform/IPC/cocoa/ConnectionCocoa.mm", "translateIncomingMessageName(",
     "the receive path that rewrites an incoming message number"),
)

# The member may be written from one place only: the setter's own body, from its parameter. Any other
# assignment reaches the same state without a call, which is the path check_setter_call cannot see.
#
# The left side allows any number of parentheses: `((m_shouldTranslateMessageNames)) = true` compiles
# and turns the flag on exactly as the single-parenthesis form does. The operator is a plain or
# compound assignment; `(?<![=!<>+\-*/%&|^])` keeps `==` a comparison and refuses to read `<=`/`>=`/
# `!=` as an assignment to a member named on the right of them. `\s*` spans a newline, so an operator
# on the next line is still the same assignment once the statements are joined.
ASSIGNMENT = re.compile(
    r"\(*\s*\bm_shouldTranslateMessageNames\s*\)*\s*"
    r"(?<![=!<>+\-*/%&|^])(?:[|&^+\-*/%]|<<|>>)?=(?!=)\s*([^=;]+);"
)
# The setter's definition is matched by shape, not by one literal line: written across three lines it
# still opens a block, and the assignment inside it is legitimate. The `{` is optional because the
# statement may be the declaration line with the body beginning on the next one.
SETTER_DEFINITION = re.compile(
    r"^void\s+setShouldTranslateMessageNames\s*\([^)]*\)\s*[;{]?$")
# The one-line form keeps the definition and the assignment in a single statement, so no block chain
# holds the definition. The head is what identifies it, and the body has to follow it.
SETTER_HEADER = re.compile(r"^void\s+setShouldTranslateMessageNames\s*\(")

# The two functions are declared in MessageNumberTranslation.h and defined in Encoder.cpp. Inside
# them the call is the translation rather than a use of it, and the header's two lines declare them,
# so those statements are the only ones whose enclosing block does not have to be the guard. The test
# is the file plus the declaration shape, with the return type required: a bare `translateX(name);`
# at the head of a statement has no `MessageName` in front of it and is therefore still a call. Adding
# a caller in either file still has to be guarded; a list of call sites would have the hole this check
# was rewritten to close.
TRANSLATION_DEFINITION = re.compile(
    r"^MessageName\s+translate(?:Outgoing|Incoming)MessageName\s*\([^)]*\)\s*[;{]?$")
DEFINITION_FILES = (
    "Source/WebKit/Platform/IPC/MessageNumberTranslation.h",
    "Source/WebKit/Platform/IPC/MessageNumberTranslation.cpp",
    "Source/WebKit/Platform/IPC/Encoder.cpp",
)
TRANSLATE_CALL = re.compile(r"\btranslate(?:Outgoing|Incoming)MessageName\s*\(")


def unmatched_closer_offsets(view: str) -> list[int]:
    """Offsets, in a lexical view, of the `}` that close a block opened before the statement started.

    A `}` is paired against a `{` from the same statement first, so a braced initialiser or a one-line
    function body contributes nothing. Each surviving `}` closes something that was already open, and
    `count_unmatched_closers` and `last_unmatched_closer` are two readings of this one list.
    """
    offsets = []
    opened = 0
    for offset, character in enumerate(view):
        if character == "{":
            opened += 1
        elif character == "}":
            if opened:
                opened -= 1
            else:
                offsets.append(offset)
    return offsets


def count_unmatched_closers(statement: str) -> int:
    """How many `}` in the statement close a block that was open before the statement started.

    A brace that the same statement opened is matched to it, so a braced initialiser or a one-line
    function body contributes nothing. Every `}` that survives that pairing closes something outside:
    `}`, `} else if (m) {`, `x(); }`, `} }` and `}}` all count, which is the point — the closure of a
    guard block ends a statement wherever the brace sits on the line, and counting only the leading run
    let a guard stay on the stack after `return; }` had closed it.

    The braces are read from the lexical view, so a `{` or `}` that is literal or comment text is not
    counted. `RELEASE_LOG(IPC, "closing {"); }` closes one block; without the view its string's `{`
    cancelled the real `}`, the guard stayed on the stack, and the call that followed was accepted.
    """
    return len(unmatched_closer_offsets(code_view(statement)))


def last_unmatched_closer(view: str) -> int:
    """Offset of the last `}` in the view that closes a block opened before the statement, or -1.

    A call after this offset has left every block the statement started inside, so the enclosing chain
    no longer describes where the call is. `enclosing_blocks` samples the stack before the statement's
    closers pop it, which is right for a call at the statement's head and wrong for one written after
    `pending(); }` on the same statement.
    """
    offsets = unmatched_closer_offsets(view)
    return offsets[-1] if offsets else -1


def enclosing_blocks(statements: list[tuple[str, str]]) -> list[list[str]]:
    """For each statement, the chain of blocks around it, innermost first.

    A chain rather than the innermost block alone: a call wrapped in a `for` inside the guard is still
    guarded, and comparing only the innermost block reported `for (...)` and failed correct code. The
    guard is satisfied when the chain contains it at any depth.

    A statement opens a block when it *ends* with `{`, and closes one for every `}` in it that no `{`
    of the same statement closes. That matters: `Locker locker { reportedUnmappedNamesLock };` and
    `bool m_x { false };` carry braces but end with `;`, so a naive brace count would treat the braced
    initialiser as a block and report the wrong guard. Counting the `}` anywhere rather than only the
    leading run is what keeps `if (m) { ... return; }` from leaving the guard on the stack: the closure
    ends the statement, not the line, so a `}` at the end or in the middle closes the block exactly as
    one at the start does, and `} }` closes two.

    A statement can do both. `} else if (m) {` closes the branch above it and opens the branch it heads,
    so the leading `}` is counted and the block is still opened. Treating "starts with `}`" as
    "closes and opens nothing" left the `else if` body outside any block, so a call inside it read as
    unguarded.

    A body opened on its own line is recorded as its definition, not as the bare `{`: the setter may
    be written as three lines, and the chain would otherwise hold a `{` that says nothing about what
    opens it.
    """
    blocks: list[list[str]] = []
    stack: list[str] = []
    current_path = None
    for index, (path, statement) in enumerate(statements):
        if path != current_path:
            stack = []
            current_path = path
        blocks.append(list(reversed(stack)))
        for _ in range(min(count_unmatched_closers(statement), len(stack))):
            stack.pop()
        if code_view(statement).endswith("{"):
            opener = statement
            if statement == "{" and index > 0 and statements[index - 1][0] == path:
                previous = statements[index - 1][1]
                if SETTER_DEFINITION.match(code_view(previous)):
                    opener = previous
            stack.append(opener)
    return blocks


# The member as the condition can spell it. `this->m_shouldTranslateMessageNames` is the same member.
MEMBER_NAME = "m_shouldTranslateMessageNames"
# `this->` is the same object as the implicit one, so the prefix is dropped before the condition is
# parsed. Any other object's member keeps its `->`, which makes the tokeniser fail and the condition
# be refused, which is the safe answer for a read on some other connection.
THIS_PREFIX = re.compile(r"\bthis\s*->\s*")
# `else if (m) {` guards its own block exactly as `if (m) {` does, so the head accepts both. The
# pattern matches the head and its opening parenthesis, so `if_parts` can take the last one in the
# statement: a chain whose last branch is an `else if` on the member is correct code, and it is that
# branch's condition, not the first one's, that decides whether the call is guarded.
#
# The `\b` before `if` is what keeps an identifier that ends in `if` from being read as a branch head.
# `notif(x)`, `find_if(...)` and `std::count_if(...)` all contain `if(`, and without the boundary the
# last of them wins `heads[-1]` and the condition is cut inside the callee's name.
IF_HEAD = re.compile(r"^(?:else\s+)?if\b")
IF_BRANCH = re.compile(r"(?:else\s+)?\bif\s*\(")

# The three wrappers that return their argument's boolean value, so a guard written with one asks the
# same question as the bare condition and has to be read the same way.
BOOLEAN_WRAPPER = re.compile(
    r"(?:\b(?:UN)?LIKELY\s*|\bstatic_cast\s*<\s*bool\s*>\s*)\(")

# A guard is not "a condition that mentions the member": `!m`, `m == false`, `m != true` and
# `m || fallback` all run the block exactly when the switch is off. The condition has to imply the
# member, so it is parsed and evaluated with the member false, and accepted only when the result is
# definitely false. The values are three-valued: `True`, `False`, and `UNKNOWN` for anything the
# grammar does not cover, so an unhandled shape is a refused patch rather than an unchecked one.
UNKNOWN = None
CONDITION_TOKEN = re.compile(
    r"\s*(?:(?P<operator>==|!=|&&|\|\||!|\(|\))|(?P<name>[A-Za-z_][A-Za-z_0-9]*))")


def if_parts(statement: str) -> tuple[str, str] | None:
    """The last `if`'s condition and the text after its closing parenthesis, or None.

    The remainder is what separates the shapes the guard check has to tell apart: a braceless guard is
    an `if` with nothing after the parenthesis (`""`), an ordinary block guard is one whose body opens
    where the statement ends (`"{"`), and anything else — `{ return; }`, `goto done;`, `{ } else if
    (ok) {`, `{ x(); } do {` — is a complete statement that guards nothing after it.

    The last branch is the one that guards what follows. In `if (ready) { } else if (m) {` the body is
    that of the `else if`, so it is `m` and not `ready` that has to imply the member. Reading the first
    branch instead refused this correct code, and reading only "does the statement end with `{`" let
    the `else` block through.

    Block comments are stripped from the remainder before it is returned, because `if (m) /* guard */`
    is a braceless guard that a comment happens to follow. `//` comments never reach here: whole-line
    comments are dropped when the patch is read, and a trailing one is cut before statements are
    joined. An unterminated block comment means the statement is malformed and the answer is None.

    Comments and literals are read through `code_view`, so a `}` inside `"..."`, `'...'` or a comment
    cannot close a branch and a `/*` inside a string cannot be mistaken for a comment. The condition is
    taken from the raw statement but cut at offsets the view agrees on, because the condition text has
    to keep its identifiers; a literal in the condition becomes the sentinel, which the evaluator
    refuses.
    """
    view = code_view(statement)
    stripped = view.strip()
    # A branch that follows a closing brace starts with it: `} else if (m) {` heads the branch it
    # opens, and the leading `}` belongs to the branch above. Dropping it here is what lets the chain
    # read that branch as a guard; `} else {` still fails the head test below.
    #
    # The braces are stripped as a pair, whitespace and all, because the statement joiner puts a space
    # between two lines: `} } else if (m) {` closes two blocks and heads the third, and `lstrip("}")`
    # left the space and the second brace in place, so the head test saw `} else if` and refused the
    # branch that guards the call.
    while stripped[:1] == "}":
        stripped = stripped[1:].lstrip()
    if not IF_HEAD.match(stripped):
        return None
    heads = list(IF_BRANCH.finditer(stripped))
    if not heads:
        return None
    open_paren = heads[-1].end() - 1
    close = matching_paren(stripped, open_paren)
    if close < 0:
        return None
    remainder = stripped[close + 1:].strip()
    # A comment region is one space in the view, so ``if (m) /* guard */`` arrives here with an empty
    # remainder. An unterminated one still has to be refused: the view cannot tell it from no comment
    # at all, so the raw statement is asked.
    if has_unterminated_block_comment(statement):
        return None
    return stripped[open_paren + 1:close], remainder


def matching_paren(text: str, open_index: int) -> int:
    """The index of the `)` that closes the `(` at `open_index`, or -1."""
    depth = 0
    for index in range(open_index, len(text)):
        if text[index] == "(":
            depth += 1
        elif text[index] == ")":
            depth -= 1
            if depth == 0:
                return index
    return -1


def strip_boolean_wrappers(condition: str) -> str | None:
    """Rewrite `UNLIKELY(x)`, `LIKELY(x)` and `static_cast<bool>(x)` as `(x)`.

    These three wrappers return their argument's boolean value, so a guard written with one asks the
    same question as the bare condition. They are not hypothetical here: Connection.h has five
    `if (UNLIKELY(...))`, Decoder.h two and Connection.cpp three, so a send hot path that wraps the
    guard in `UNLIKELY` is the obvious future edit. Only these three are transparent; any other call
    still reaches the evaluator as an unknown name and is refused.

    The wrapper is replaced in place and the argument kept in parentheses, so `m && UNLIKELY(x)`
    becomes `m && (x)` and precedence is unchanged. The text is rewritten recursively, so a nested
    wrapper is stripped too. A `(` with no closing `)` means the condition is malformed and the answer
    is None.
    """
    result = []
    position = 0
    while position < len(condition):
        match = BOOLEAN_WRAPPER.match(condition, position)
        if not match:
            result.append(condition[position])
            position += 1
            continue
        close = matching_paren(condition, match.end() - 1)
        if close < 0:
            return None
        inner = strip_boolean_wrappers(condition[match.end():close])
        if inner is None:
            return None
        result.append("(" + inner + ")")
        position = close + 1
    return "".join(result)


def tokenise_condition(condition: str) -> list[str] | None:
    """The condition as tokens, or None when a character is outside the grammar."""
    tokens = []
    position = 0
    while position < len(condition):
        if condition[position].isspace():
            position += 1
            continue
        match = CONDITION_TOKEN.match(condition, position)
        if not match:
            return None
        tokens.append(match.group("operator") or match.group("name"))
        position = match.end()
    return tokens


def combine_not(value: bool | None) -> bool | None:
    return UNKNOWN if value is UNKNOWN else not value


def combine_binary(operator: str, left: bool | None, right: bool | None) -> bool | None:
    """The three-valued truth table: a side that settles the answer does so even if the other is
    unknown, which is what lets `m && anything` pass while `m || anything` does not."""
    if operator == "&&":
        if left is False or right is False:
            return False
        if left is True and right is True:
            return True
        return UNKNOWN
    if operator == "||":
        if left is True or right is True:
            return True
        if left is False and right is False:
            return False
        return UNKNOWN
    if left is UNKNOWN or right is UNKNOWN:
        return UNKNOWN
    return (left == right) if operator == "==" else (left != right)


def split_top_level(tokens: list[str], operator: str) -> list[list[str]]:
    """Split the tokens at `operator` wherever it is not inside parentheses.

    Splitting rather than parsing by position is what makes an unreadable conjunct tolerable: in
    `m && someCall(x)` the second half cannot be evaluated, but the split still produces it as its own
    factor, so the conjunction can be settled by the half that can.
    """
    parts: list[list[str]] = []
    current: list[str] = []
    depth = 0
    for token in tokens:
        if token == "(":
            depth += 1
        elif token == ")":
            depth -= 1
        if token == operator and depth == 0:
            parts.append(current)
            current = []
            continue
        current.append(token)
    parts.append(current)
    return parts


def encloses_whole(tokens: list[str]) -> bool:
    """True when the first `(` matches the last token, so the tokens are one parenthesised group."""
    if len(tokens) < 2 or tokens[0] != "(" or tokens[-1] != ")":
        return False
    depth = 0
    for index, token in enumerate(tokens):
        if token == "(":
            depth += 1
        elif token == ")":
            depth -= 1
            if depth == 0:
                return index == len(tokens) - 1
    return False


def evaluate_disjunction(tokens: list[str]) -> bool | None:
    value = False
    for part in split_top_level(tokens, "||"):
        value = combine_binary("||", value, evaluate_conjunction(part))
    return value


def evaluate_conjunction(tokens: list[str]) -> bool | None:
    value = True
    for factor in split_top_level(tokens, "&&"):
        value = combine_binary("&&", value, evaluate_factor(factor))
    return value


def evaluate_factor(tokens: list[str]) -> bool | None:
    if not tokens:
        return UNKNOWN
    if tokens[0] == "!":
        return combine_not(evaluate_factor(tokens[1:]))
    if encloses_whole(tokens):
        return evaluate_disjunction(tokens[1:-1])
    for operator in ("==", "!="):
        parts = split_top_level(tokens, operator)
        if len(parts) == 2:
            return combine_binary(operator, evaluate_factor(parts[0]), evaluate_factor(parts[1]))
        if len(parts) > 2:
            return UNKNOWN
    # The whole evaluation is under the assumption that the switch is off, which is the state the
    # member has by default and the state this check exists to keep it in.
    if tokens == [MEMBER_NAME]:
        return False
    if tokens == ["true"]:
        return True
    if tokens == ["false"]:
        return False
    return UNKNOWN


def condition_implies_member(statement: str) -> bool:
    """True when the `if` condition cannot hold while the switch is off.

    `if (m_shouldTranslateMessageNames)` passes, and so does `m && !m_inDispatchTesting`: a false
    member settles a conjunction whatever else is in it, including a conjunct the parser cannot read.
    `!m`, `m == false`, `m != true`, `!this->m` and `m || fallbackOn` are refused, because each can be
    true with the member false, which runs the translation exactly when the switch is supposed to be
    off. So are `UNLIKELY(m)`, `LIKELY(m)` and `static_cast<bool>(m)`, which are read as the condition
    they wrap. Anything outside the grammar — a comma operator, another object's member, a call where
    the member's value is still needed — is unknown, and an unknown top-level result is refused.

    The statement's shape is checked before its condition, and the condition alone is not enough:
    `if (m) { } else { call }` has a condition that implies the member, and the call runs when the
    switch is off all the same. Only two shapes put the statement's own body right after the
    condition — nothing at all (the following statement is the body) and an opening `{` (the body
    starts here). `if (m) { } else if (ok) {`, `if (m) { return; } else {` and `if (m) { x(); } do {`
    all end in a brace and are refused by their remainder.
    """
    parts = if_parts(statement)
    if parts is None:
        return False
    condition, remainder = parts
    if remainder not in ("", "{"):
        return False
    unwrapped = strip_boolean_wrappers(condition)
    if unwrapped is None:
        return False
    tokens = tokenise_condition(THIS_PREFIX.sub("", unwrapped))
    if tokens is None:
        return False
    return evaluate_disjunction(tokens) is False


def condition_asks_peer_generation(statement: str) -> bool:
    """True when the `if` condition calls peerIsOlderGeneration() positively.

    Read as a token rather than evaluated, because the evaluator below answers a different question:
    whether the *member* is false, which is how a read site is validated. The predicate is a call
    with no arguments, so `if (peerIsOlderGeneration())` and `if (UNLIKELY(peerIsOlderGeneration()))`
    both have to pass, while `if (!peerIsOlderGeneration())` has to fail: a negated predicate turns
    translation on for exactly the peers that do not need it.

    The shape test is shared with the member guard, so a condition written with its body on the same
    line, or one whose body belongs to another branch, is refused here too.
    """
    parts = if_parts(statement)
    if parts is None:
        return False
    condition, remainder = parts
    if remainder not in ("", "{"):
        return False
    unwrapped = strip_boolean_wrappers(condition)
    if unwrapped is None:
        return False
    tokens = tokenise_condition(THIS_PREFIX.sub("", unwrapped))
    if tokens is None:
        return False
    return condition_tokens_ask_peer_generation(tokens)


def condition_tokens_ask_peer_generation(tokens: list[str]) -> bool:
    """The predicate appears as a factor, with no `!` in front of the group that contains it."""
    if not tokens:
        return False
    if tokens[0] == "!":
        return False
    if encloses_whole(tokens):
        return condition_tokens_ask_peer_generation(tokens[1:-1])
    for part in split_top_level(tokens, "&&"):
        if tokens_are_peer_predicate_call(part):
            return True
        if part and part[0] == "(" and encloses_whole(part) and condition_tokens_ask_peer_generation(part[1:-1]):
            return True
    return False


def tokens_are_peer_predicate_call(tokens: list[str]) -> bool:
    """`peerIsOlderGeneration()` as a token run, with or without a wrapping pair of parentheses.

    `strip_boolean_wrappers` turns `UNLIKELY(peerIsOlderGeneration())` into
    `(peerIsOlderGeneration())`, so the wrapped spelling arrives as five tokens and the bare one as
    three. Both are the predicate; `!peerIsOlderGeneration()` is refused before this is asked,
    because the `!` is checked at the head of the factor.
    """
    if tokens == [PEER_CONDITION_TOKEN, "(", ")"]:
        return True
    if len(tokens) == 5 and tokens[0] == "(" and tokens[3] == ")" and tokens[4] == ")":
        return tokens[1] == PEER_CONDITION_TOKEN and tokens[2] == "("
    if len(tokens) == 5 and tokens[0] == "(" and tokens[-1] == ")":
        return tokens[1:-1] == [PEER_CONDITION_TOKEN, "(", ")"]
    return False


def chain_has_guard(chain: list[str]) -> bool:
    """True when any block in the chain is an `if` whose condition implies the member."""
    return any(condition_implies_member(block) for block in chain)


def chain_has_peer_guard(chain: list[str]) -> bool:
    """True when any block in the chain is an `if` on peerIsOlderGeneration()."""
    return any(condition_asks_peer_generation(block) for block in chain)


def guarded_by_peer_predicate(chain: list[str], statements: list[tuple[str, str]], index: int) -> bool:
    """True when the peer-generation predicate covers the statement at `index`.

    The chain covers a call inside a braced guard. A braceless guard on its own line is not part of
    any chain, and that is the shape the patch writes, so the statement just before it is checked
    too.
    """
    if chain_has_peer_guard(chain):
        return True
    if index == 0:
        return False
    previous_path, previous = statements[index - 1][0], statements[index - 1][1]
    if previous_path != statements[index][0]:
        return False
    return condition_asks_peer_generation(previous)


def chain_has_setter(chain: list[str]) -> bool:
    """True when the statement sits inside the setter's body, judged by the block chain.

    The definition line may be written on one line or split across three, so it is matched by shape
    (`SETTER_DEFINITION`) rather than compared to one literal statement. `enclosing_blocks` attributes a
    body opened on its own line to the definition above it, so both spellings arrive here as the same
    chain element.
    """
    return any(SETTER_DEFINITION.match(code_view(block)) for block in chain)


def assignment_in_setter(chain: list[str], statement: str, value: str) -> bool:
    """True when this assignment is the setter doing its job.

    Two facts have to hold together: the statement is inside the setter's body (from the chain), and the
    value assigned is the setter's own parameter. The parameter alone is not enough — any function that
    happens to take a `bool shouldTranslate` could assign the member and turn the flag on from a place
    this check cannot see through. The one-line spelling keeps the definition and the assignment in one
    statement, so there the chain is empty and the statement's own head is what says which body it is.
    """
    if value != "shouldTranslate":
        return False
    if chain_has_setter(chain):
        return True
    return bool(SETTER_HEADER.match(code_view(statement)))


def inline_guard_covers(view: str, call_start: int) -> bool:
    """True when a member `if` opens a block that is still open at `call_start`.

    A one-line form such as `void f() { if (m_shouldTranslateMessageNames) { call(x); } }` is a
    correctly guarded call, but it is a single statement, so the brace stack has no enclosing block to
    report. Counting depth from the guard's `{` to the call keeps that case passing without accepting
    `if (m_shouldTranslateMessageNames) { } call(x);`, where the block has already closed.

    Both arguments are in `code_view` coordinates: the caller finds the call in the view, so a brace in
    a literal or a comment is not a depth change here.
    """
    for offset, block in brace_opens(view):
        if offset >= call_start or not condition_implies_member(block):
            continue
        depth = 0
        for character in view[offset:call_start]:
            if character == "{":
                depth += 1
            elif character == "}":
                depth -= 1
                if depth == 0:
                    break
        if depth > 0:
            return True
    return False


def brace_opens(view: str) -> list[tuple[int, str]]:
    """Every `{` in the view, paired with the clause that opens it.

    Nested braces are included: a function written on one line still has its guard's `{` inside the
    function's `{`, and the inner one is the brace that decides whether the call is guarded. The clause
    is the text since the previous `;` or `}` at the same nesting, so a guard that follows another
    statement is read as the `if` rather than as everything before it.

    Takes a `code_view` string, not a raw statement: an offset returned here is compared against call
    offsets found in the same view, and a brace that is literal text must not open a block.
    """
    opens = []
    clause_starts = [0]
    paren_depth = 0
    for index, character in enumerate(view):
        if character == "(":
            paren_depth += 1
        elif character == ")":
            paren_depth = max(0, paren_depth - 1)
        elif character == "{":
            opens.append((index, view[clause_starts[-1]:index].strip()))
            clause_starts.append(index + 1)
        elif character == "}":
            if len(clause_starts) > 1:
                clause_starts.pop()
            clause_starts[-1] = index + 1
        elif character == ";" and paren_depth == 0:
            clause_starts[-1] = index + 1
    return opens


def braceless_guard_before(statements: list[tuple[str, str]], index: int) -> bool:
    """True when the statement just before `index` is a member `if` with no body of its own.

    `if (m_shouldTranslateMessageNames)` on its own line guards the next statement, and that guard is
    not part of any block the chain can see.

    Nothing may follow the closing parenthesis. `if (m_shouldTranslateMessageNames) { return; }` and
    `if (m_shouldTranslateMessageNames) goto done;` are complete statements with their own body: what
    comes after them is not guarded by them, however short the body is. Telling them apart by "does the
    line end with `{`" accepted all of these, because a body written on the same line ends with `}` or
    `;` and the condition was then read as the guard of the following statement.
    """
    if index == 0:
        return False
    previous_path, previous = statements[index - 1][0], statements[index - 1][1]
    if previous_path != statements[index][0]:
        return False
    parts = if_parts(previous)
    if parts is None:
        return False
    _condition, remainder = parts
    return remainder == "" and condition_implies_member(previous)


def check_read_sites(patch: str) -> list[Violation]:
    statements = added_code_statements(patch)
    blocks = enclosing_blocks(statements)
    violations = []

    def is_exempt(path: str, view: str) -> bool:
        """True for the translation's own definition and for the header's declarations.

        These are the statements where the call is the translation rather than a use of it. The test
        is the file plus the declaration shape, so adding a caller in either file still has to be
        guarded; a list of call sites would have the hole this check was rewritten to close.
        """
        return path in DEFINITION_FILES and bool(TRANSLATION_DEFINITION.match(view))

    def guarded(index: int, call_start: int) -> bool:
        """True when the member's guard covers the call at `call_start`.

        A call written after a closer in the same statement has left the block the chain describes.
        `enclosing_blocks` samples the stack before the statement's own closers pop it, which is right
        for a call at the statement's head and wrong for one written after `pending(); }` on the same
        statement: the chain still names the guard the statement just closed, so the call was accepted
        as guarded. Past the last closer only the call's own statement can decide, and
        `inline_guard_covers` asks exactly that.
        """
        view = code_view(statements[index][1])
        closer = last_unmatched_closer(view)
        if closer == -1 or call_start < closer:
            if chain_has_guard(blocks[index]):
                return True
            if braceless_guard_before(statements, index):
                return True
        return inline_guard_covers(view, call_start)

    # Every added statement that calls the translation has to sit under the member, not just the two
    # files that were the read sites when this check was written. Every call in a statement is checked,
    # not only the first: two calls on one line would otherwise pass on the strength of one guard.
    #
    # The call is found in the lexical view, so a mention of the function inside a string or a comment
    # is not a call, and the offset it carries is in the same coordinates as `brace_opens`.
    for index, (path, statement) in enumerate(statements):
        view = code_view(statement)
        if is_exempt(path, view):
            continue
        for call in TRANSLATE_CALL.finditer(view):
            if guarded(index, call.start()):
                continue
            chain = blocks[index]
            found = "no enclosing block" if not chain else "the blocks `%s`" % "` < `".join(chain)
            violations.append(
                Violation(
                    "the patch calls the translation outside the member's guard",
                    "expected an `if` on `m_shouldTranslateMessageNames` around `%s` in %s, found %s; "
                    "a translation call anywhere else runs on every message, which is the switch "
                    "turned on without anyone flipping it" % (statement.strip(), path, found),
                )
            )

    for path, call, description in READ_SITES:
        matches = [(index, found.start(), statement)
                   for index, (line_path, statement) in enumerate(statements)
                   if line_path == path
                   for found in [TRANSLATE_CALL.search(code_view(statement))] if found]
        if not matches:
            violations.append(
                Violation(
                    "%s no longer calls %s" % (description, call),
                    "expected %s in %s; the translation has to happen somewhere, and this check pins "
                    "that it happens under the member" % (call, path),
                )
            )
            continue
        for index, call_start, statement in matches:
            if guarded(index, call_start):
                continue
            chain = blocks[index]
            found = "no enclosing block" if not chain else "the blocks `%s`" % "` < `".join(chain)
            violations.append(
                Violation(
                    "%s is guarded by something other than the member" % description,
                    "expected an `if` on `m_shouldTranslateMessageNames` around %s in %s, found %s; "
                    "IOS_16_MESSAGE_NUMBER_TRANSLATION is 1 in every build this project makes "
                    "because the deployment target is 16.1, so a macro condition here is a bare "
                    "brace with a reassuring name; the guard has to name the member"
                    % (call, path, found),
                )
            )

    for index, (path, statement) in enumerate(statements):
        for found in ASSIGNMENT.finditer(code_view(statement)):
            if assignment_in_setter(blocks[index], statement, found.group(1).strip()):
                continue
            violations.append(
                Violation(
                    "the patch assigns m_shouldTranslateMessageNames outside the setter",
                    "the flag may only be set from the setter's parameter, so that every route to "
                    "translation is a call this check can see; found `%s` in %s"
                    % (statement.strip(), path),
                )
            )
    return violations


def check_member_initialiser(patch: str) -> list[Violation]:
    # Every declaration of the member, not just the first: a patch that keeps the literal one and
    # adds a macro-initialised duplicate would otherwise pass on the first match alone.
    declarations = list(MEMBER.finditer(patch))
    if not declarations:
        return [
            Violation(
                "the flag member is missing from the patch",
                "Connection.h must carry `bool m_shouldTranslateMessageNames { false };`; without it "
                "the patch's reads do not compile",
            )
        ]
    violations = []
    for found in declarations:
        initialiser = found.group(1).strip()
        if initialiser != "false":
            violations.append(
                Violation(
                    "the flag's initialiser is not the literal false",
                    "Connection.h does not include MessageNumberTranslation.h, so an initialiser "
                    "written as a macro never sees that macro and does not mean what it says; "
                    "found {%s}" % initialiser,
                )
            )
    return violations


def added_comment_prose(patch: str) -> str:
    """The comment text the patch adds, as one whitespace-normalised string for the needles.

    Code is left out on purpose: `case 3135:` and `return 946` are real table entries, so allowing
    them into the haystack would let every count needle match even after the prose around it had
    been changed to a wrong value. Line breaks are collapsed too, so a needle that a comment
    rewrap splits across two lines still matches while its wording stays the same.
    """
    prose = []
    for raw in patch.splitlines():
        match = ADDED_LINE.match(raw)
        if not match:
            continue
        line = match.group(1)
        index = line.find("//")
        if index < 0:
            continue
        prose.append(line[index + 2:])
    return " ".join(" ".join(prose).split())


def owns_predicate(patch: str) -> bool:
    """True when the patch belongs to the tree that defines the predicate in the translation file.

    The same judgement `check_predicate_is_defined` uses to pick between the inline rules and the
    bootstrap patch: a definition of `peerIsOlderGeneration()`, or a width record calling
    `storageLengthInBytes()`, means the file carries both halves, which is what the 626 tree does.
    The 18.3.1 file adds neither and takes the predicate from the bootstrap patch.
    """
    code = added_code_lines(patch)
    return any(PEER_DEFINITION.match(line) for line in code) or any(
        WIDTH_RECORD.search(line) for line in code)


def family_member(patch: str) -> str:
    """The tree the patch is generated for, by the name its own added code gives it."""
    return "626" if owns_predicate(patch) else "18.3.1"


def required_rationale(patch: str) -> tuple[tuple[str, str], ...]:
    """The needles one family member has to keep: the shared sentences plus its own counts."""
    return SHARED_RATIONALE + FAMILY_RATIONALE[family_member(patch)]


def check_rationale(patch: str) -> list[Violation]:
    violations = []
    prose = added_comment_prose(patch)
    for description, needle in required_rationale(patch):
        if needle not in prose:
            violations.append(
                Violation(
                    "the patch no longer records %s" % description,
                    "expected the text %r in the patch; a reader needs it to judge the next change "
                    "to the switch" % needle,
                )
            )
    return violations


# The two tables, read from the patch's added code rather than its prose. The prose check above
# deliberately excludes code, so without this one a table entry can be renumbered and the run stays
# green. That is the same silent rename this whole check exists to prevent, reachable from the table
# side: the tables are what a translated connection actually dispatches on.
OUTGOING = re.compile(r"case\s+MessageName::(\w+)\s*:\s*return\s+static_cast<MessageName>\((\d+)\);")
INCOMING = re.compile(r"case\s+(\d+)\s*:\s*return\s+MessageName::(\w+);")

# (description, direction, key, expected). `key` is a message name for the outgoing table and a
# number for the incoming one.
#
# The anchors describe the shipped 16.1 side and the shared names, both of which are the same in
# every family member, so one tuple serves both files. Three of the nine pairs are named in each
# patch's prose, so a change to either side is a change to a claim a reader relies on:
#
#   The shipped 16.1 numbering translates `InitializeConnection` to 2478 and the incoming table reads
#   case 2478 back as it. The incoming table also reads 3076 as
#   RemoteMediaPlayerProxy_VideoFrameForCurrentTimeIfChanged, the shipped 16.1 message that occupies
#   3076, which is why a connection with the flag off dispatches the handshake as that message.
#
# Three pairs are not in the prose at all: `2444`, `3184`'s incoming case and `2946`. They are pinned
# because they are what the tables hold next to the named ones, and a silent rename shifts them even
# when the prose still reads correctly. `2444` is the number that made the earlier, wrongly based
# table translate `InitializeConnection` to `WebSharedWorkerServerConnection_SuspendForBackForwardCache`;
# pinning it records that 2444 now belongs to that message and to nothing else.
TABLE_ANCHORS = (
    ("InitializeConnection translates to its shipped 16.1 number", "outgoing", "InitializeConnection", 2478),
    ("the incoming table reads 2478 back as InitializeConnection", "incoming", 2478,
     "InitializeConnection"),
    ("3076 declares RemoteMediaPlayerProxy_VideoFrameForCurrentTimeIfChanged, not the handshake",
     "incoming", 3076, "RemoteMediaPlayerProxy_VideoFrameForCurrentTimeIfChanged"),
    ("that message's own outgoing number is 3076", "outgoing",
     "RemoteMediaPlayerProxy_VideoFrameForCurrentTimeIfChanged", 3076),
    ("the message that owns the number the handshake used to be translated to", "incoming", 2444,
     "WebSharedWorkerServerConnection_SuspendForBackForwardCache"),
    ("that message's own outgoing number is 2444", "outgoing",
     "WebSharedWorkerServerConnection_SuspendForBackForwardCache", 2444),
    ("the outgoing table's largest number is the tag's Last of 3184", "outgoing",
     "WrappedAsyncMessageForTesting", 3184),
    ("the incoming table's largest case is that same message", "incoming", 3184,
     "WrappedAsyncMessageForTesting"),
    ("the incoming table's first synchronous number is the anchor node", "incoming", 2946,
     "GPUConnectionToWebProcess_EnsureAudioSession"),
)


def table_entries(patch: str) -> tuple[dict[str, int], dict[int, str]]:
    """The outgoing and incoming mappings the patch adds, read from its non-comment code lines.

    A patch that carries two different numbers for one name keeps the last one read, which is what
    the later `case` would do at run time only if the first were unreachable; the anchor check
    reports the mismatch rather than modelling that, because a duplicate key is itself the defect.
    """
    outgoing: dict[str, int] = {}
    incoming: dict[int, str] = {}
    for code in added_code_lines(patch):
        if code.startswith("case") is False:
            continue
        found = OUTGOING.match(code)
        if found:
            outgoing[found.group(1)] = int(found.group(2))
            continue
        found = INCOMING.match(code)
        if found:
            incoming[int(found.group(1))] = found.group(2)
    return outgoing, incoming


def check_table_anchors(patch: str) -> list[Violation]:
    outgoing, incoming = table_entries(patch)
    violations = []
    for description, direction, key, expected in TABLE_ANCHORS:
        if direction == "outgoing":
            table, label = outgoing, "outgoing"
        else:
            table, label = incoming, "incoming"
        if key not in table:
            violations.append(
                Violation(
                    "the %s table has no entry for %s" % (label, description),
                    "expected case %s -> %s in the %s table the patch adds; without it the rename "
                    "this check exists to prevent is unguarded from the table side"
                    % (key, expected, label),
                )
            )
            continue
        if table[key] != expected:
            violations.append(
                Violation(
                    "the %s table disagrees with the prose about %s" % (label, description),
                    "expected %s -> %s, found %s -> %s; the table is what a translated connection "
                    "dispatches on, so a mismatch here is the rename, not a comment error"
                    % (key, expected, key, table[key]),
                )
            )
    return violations


# The opposite claim from the one this check used to make. The tables were once rendered from the
# Safari-614.1.9 snapshot, which is the iOS 16.0 generation, and that basis is what translated
# `InitializeConnection` to an unrelated message. They now come from the shipped 16.1 tag, so prose
# that sends a reader back to the snapshot describes a table this file no longer carries. A mention
# is allowed when the same line, or the line after, calls it superseded, earlier or wrongly based.
STALE_BASIS = re.compile(r"614\.1\.9|16\.0-generation", re.IGNORECASE)
SUPERSEDED = ("earlier", "superseded", "wrongly", "used to", "no longer", "regression")


def check_no_stale_table_basis(patch: str) -> list[Violation]:
    lines = patch.splitlines()
    violations = []
    for index, raw in enumerate(lines):
        match = ADDED_LINE.match(raw)
        if not match:
            continue
        text = match.group(1)
        if not STALE_BASIS.search(text):
            continue
        window = " ".join(lines[index:index + 2]).lower()
        if any(marker in window for marker in SUPERSEDED):
            continue
        violations.append(
            Violation(
                "the patch describes the tables as coming from the 16.0-generation snapshot",
                "the tables carry the shipped 16.1 numbering from "
                "releases/Apple/Safari-16.1-iOS-16.1; naming 614.1.9 as their basis is the defect "
                "this whole check exists to keep out: %s" % text.strip(),
            )
        )
    return violations


# A `@@` header states how many body lines follow it, one count per side, and `git apply` streams the
# body against those counts instead of deriving them. `parse_fragment` in git's `apply.c` holds the
# two counts as unsigned counters and decrements them line by line, so a wrong count is never
# reported as a wrong count.
#
# What the counters themselves do was measured in two shapes: a counter decremented after it reached
# zero wraps, and a counter still positive when the body ends stays positive. Both stop the parse
# with `corrupt patch at <patch>:<line>` and rc 128. A third shape leaves the parse cleanly: the read
# stops at the body line that takes the second counter to zero, and every line after it is never
# parsed — not read and rejected, never looked at. Two counters reaching zero on the same line is not
# required for that: `@@ -1,1 +1,2 @@` over `-a` / `+A` / `+B` parses because the old counter
# reaches zero on the first of those lines and no later line decrements it again.
#
# Those three are what the rows below measure. They are not the whole of `parse_fragment`, and this
# comment does not claim to be: besides the two counter failures it returns from an unparsable `@@`
# header, from a last body line with no newline, from a body line that begins with anything other
# than a space, `+`, `-` or nothing at all — an empty line is a context line, which `case '\n'`
# accepts — and from `if (!patch->recount && !deleted && !added) return -1;` — a hunk whose counts
# the read satisfied but whose parsed region held no `+` or `-` line at all. Measured, on a file of
# `a` / `b` / `c`: `@@ -1,2 +1,2 @@` over ` a` / ` b` / `-c` / `+C` exits 128, because the first
# two lines take both counters to zero, the loop exits, `-c` and `+C` are never parsed, and `deleted`
# and `added` never leave 0. The same body under `@@ -1,3 +1,3 @@` exits 0, and so does the first
# header under `--recount`; that failure never consults a counter. One more lives a stage up, in
# `parse_single_patch`, and there the hunk's kind does decide: `new file %s depends on old contents`
# fires when a new-file hunk carries any old-side line, so the `@@ -1,1 +1,2 @@` shape above is fatal
# as a new file even though the same counts and body parse and apply as a modification.
#
# Everything below was measured on a scratch repo with git 2.55.0. Each row names the file it was
# applied to, the header and the body, so it can be re-run. The body lines are written in backticks,
# where the leading space of a context line shows as the first character:

#   file `a` `b` `c` `d` `e`
#   @@ -1,3 +1,3 @@  ` a` `-b` `+B` ` c`                     rc 0    f.txt -> a B c d e
#   @@ -1,3 +1,3 @@  ` a` `-b` `+B` ` c` ` d`                rc 0    the ` d` is never parsed
#   @@ -1,3 +1,3 @@  ... ` c` ` ZZZZ-not-in-the-file`         rc 0    that line is not in the file
#   @@ -1,3 +1,2 @@  ` a` `-b` `+B` ` c`                     rc 128  ` c` decrements a zero count
#   @@ -1,3 +1,4 @@  ` a` `-b` `+B` ` c`                     rc 128  new count still 1 at the end
#   @@ -1,4 +1,3 @@  ` a` `-b` `+B` ` c`                     rc 128  old count still 1 at the end
#
# A parse that succeeds still has to land. With no trailing context line the fragment must end at the
# end of the file, because `apply.c` sets `match_end = !state->unidiff_zero && !trailing`. Measured
# with the body ` a` / `-b` / `+B` under `@@ -1,2 +1,2 @@`: rc 0 against a file of `a` and `b`, and
# rc 1 `patch does not apply` against `a b c`, the same fragment that parsed cleanly a file earlier.
# The same body under `@@ -1,3 +1,3 @@` with ` c` / ` d` after it parses as a 3-line fragment and
# then exits 0 against `a b c d e` but 1 against `z z z`, so rc 128 tracks the counts and rc 1 tracks
# the tree.
#
# So a wrong count does not have one outcome, and the rows above are the ones measured: it applies
# correctly, applies with a later edit never parsed, reports `patch does not apply`, or stops with
# `corrupt patch`. Hunk kind decides none of the four, but it does decide whether the patch gets that
# far: the new-file check in `parse_single_patch` above turns a shape that applies as a modification
# into a fatal new-file hunk.
#
# Both hunks that prompted this check had a header their body outgrew, and the two did not share an
# outcome. The new-file hunk at b70ce36 declared `@@ -0,0 +1,184 @@` over a 194-line body: its old
# count starts at 0 and every body line is `+`, so the read stops at line 184 and the last 10 lines
# are never parsed; applied on its own it exits 0 and writes 184 of the 194 lines. The
# AuxiliaryProcess hunk declared `@@ -106,6 +106,27 @@` over 28 lines, and its 28th line ` }` is
# context: it decrements the new counter that line 27 had already taken to zero, wraps it, and exits
# 128. Applied as one patch, the file stops at line 8297, the second hunk, so the first hunk's
# truncated output was never reached.
#
# That is what earns this check its place. `git apply` reports a consequence — a corrupt patch, a
# refused context, or nothing at all — and one of the four outcomes leaves a short file and a success
# status. `check_hunk_counts` is the only gate that reports the header itself, with its line number
# and both counts, so the diagnosis names the line to edit.
#
# That parse stage does not consult the tree. A header whose counters cannot be satisfied reports
# `corrupt` whatever file it is pointed at: both the overcount row above and a zero-decrementing one
# exit 128 against a file of `z` lines as well. A header whose fragment merely fails to match is the
# case that reports `patch does not apply` instead, so this check runs before any hunk is checked
# against the tree.
HUNK_HEADER = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")


def check_hunk_counts(patch: str) -> list[Violation]:
    """Compare every `@@` header's declared counts against the body it introduces.

    The walk mirrors what `git apply` does: a line starting with `+` is a new-side line, `-` an
    old-side line, and a line starting with a space or empty a context line counted on both sides.

    Where a body ends is the part worth stating, because the obvious rule is wrong. A body ends only
    at the next `@@` header or at the next `diff --git` line, never at a `---` or `+++` line: the
    lines a patch deletes and adds can themselves begin with those characters, so `--- x` inside a
    body is a deleted line whose text starts with `--`, not a file header. Outside a body every line
    is a file header or patch preamble and belongs to no count, which is where `index`, `new file
    mode`, `---` and `+++` do live. A `\\ No newline at end of file` marker is not a body line and
    is counted on neither side.

    Both directions are violations, and the check reports the numbers rather than predicting what
    `git apply` will do with them. What it does is not settled by the counts alone — a hunk can also
    fail for carrying no `+` or `-` line at all, or for a new-file hunk that carries an old-side line
    — so the diagnosis a reader needs is which header is wrong and by how much, and that is the same
    whatever the apply then does.

    A header this function cannot parse is a violation, not an exception. `git apply` accepts combined
    diffs and a `@@` line is only recognised as a header by its prefix, so a header the regex does not
    match is reachable from any patch this file is pointed at. Every other unmatched shape here is
    reported rather than guessed at, and a traceback would replace the diagnosis this function exists
    to produce, so an unmatched header is reported with its line and text and its counts are not
    compared.
    """
    lines = patch.split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    hunks = []
    current = None
    old_count = new_count = 0
    header_line = 0
    in_body = False

    def close_hunk() -> None:
        if current is not None:
            hunks.append((header_line, current, old_count, new_count))

    for index, raw in enumerate(lines, start=1):
        if raw.startswith("diff --git "):
            close_hunk()
            current, in_body = None, False
            continue
        if raw.startswith("@@"):
            close_hunk()
            current, header_line, in_body = raw, index, True
            old_count = new_count = 0
            continue
        if not in_body or raw.startswith("\\"):
            continue
        if raw.startswith("+"):
            new_count += 1
        elif raw.startswith("-"):
            old_count += 1
        elif raw.startswith(" ") or raw == "":
            old_count += 1
            new_count += 1
    close_hunk()

    violations = []
    for header_line, header, old_count, new_count in hunks:
        match = HUNK_HEADER.match(header)
        if match is None:
            violations.append(
                Violation(
                    "a hunk header is not one this check can read, at patch line %d" % header_line,
                    "the header is %r, which does not carry the `@@ -old,count +new,count @@` "
                    "counts every other hunk in this file does. A combined diff writes `@@@` and "
                    "this patch format is a plain unified diff, so the counts cannot be compared "
                    "and the hunk is reported rather than skipped" % (header,),
                )
            )
            continue
        declared_old = int(match.group(2)) if match.group(2) is not None else 1
        declared_new = int(match.group(4)) if match.group(4) is not None else 1
        if (old_count, new_count) != (declared_old, declared_new):
            violations.append(
                Violation(
                    "a hunk header disagrees with the lines it introduces, at patch line %d"
                    % header_line,
                    "the header declares %d old and %d new lines but its body has %d and %d. "
                    "git apply never derives these counts, so it does not report the header: too "
                    "large stops the apply with `patch is corrupt`, and too small can apply with "
                    "exit 0 and leave the file missing whatever fell past the count: %s"
                    % (declared_old, declared_new, old_count, new_count, header),
                )
            )
    return violations


def branch_region(code: list[str], head: int) -> list[str]:
    """The lines of the branch headed at `head`, from its `if` through its first closing brace at depth 0.

    The brace count starts at the head line so a body opened and closed on the same line is one region.
    A `return;` inside the branch ends it too: the patch's equal-width branch copies the bitmap and
    returns, and the write that matters sits above that return.
    """
    region = [code[head]]
    depth = code[head].count("{") - code[head].count("}")
    for line in code[head + 1:]:
        region.append(line)
        depth += line.count("{") - line.count("}")
        if depth <= 0 and ("}" in line or line.startswith("return")):
            break
    return region


PEER_DEFINITION = re.compile(
    r"^(?:inline\s+)?bool\s+%s\s*\(\s*\)\s*(?:\{|$|return\b)" % PEER_CONDITION_TOKEN)


def check_inline_predicate(code: list[str]) -> list[Violation]:
    """The predicate rules for a tree the bootstrap patch does not apply to.

    The 626 build takes no bootstrap patch (`ref_needs_xpc_bootstrap_compat` is 0 there), so the
    translation file is the only source of both halves: the definition in MessageNumberTranslation.h
    and the width record in XPCServiceEntryPoint.mm. The shape differs from the bootstrap patch's and
    so do the rules: there is no equal-width branch, because the inline form compares narrower first
    and lets the `else` carry everything from equal width upwards, and one `else` stores false where
    the bootstrap patch stores it twice.

    Only lines are read, so a branch is the statement after its head and the alternative is the
    statement after the `else`. A `{` on its own line is skipped, so the braced spelling of the same
    shape is read the same way.
    """
    violations = []
    if not any(PEER_DEFINITION.match(line) for line in code):
        violations.append(
            Violation(
                "the translation patch defines no peerIsOlderGeneration() and does not rely on the "
                "bootstrap patch",
                "this file records the width itself, which is what the 626 tree does, so it also has "
                "to define the predicate inline; without it the call in %s would not link, and with "
                "warnings downgraded the build would say nothing about it" % SETTER_CALL_FILE,
            )
        )

    narrower = next((index for index, line in enumerate(code) if INLINE_NARROWER.match(line)), None)
    if narrower is None:
        violations.append(
            Violation(
                "the translation patch has no narrower-width branch",
                "expected `if (<received width> < ownLength)`; that comparison is the one run-time "
                "signal that separates generations on this tree, and `<=` would include the equal case",
            )
        )
        return violations

    body = [line for line in code[narrower + 1:] if line not in ("{", "}")]
    writes_true = bool(body) and bool(re.search(r"Flag\s*\(\s*\)\s*=\s*true", body[0]))
    if not writes_true:
        violations.append(
            Violation(
                "the translation patch's narrower-width branch does not record the predicate as true",
                "expected `<peerIsOlderGenerationFlag()> = true;` right after `if (... < ownLength)`; "
                "without it an older peer reads as same-generation and route A is not translated",
            )
        )

    alternative = body[1:]
    writes_false = (len(alternative) > 1 and alternative[0].startswith("else")
                    and bool(re.search(r"Flag\s*\(\s*\)\s*=\s*false", alternative[1])))
    if not writes_false:
        violations.append(
            Violation(
                "the translation patch's else branch does not record the predicate as false",
                "expected `<peerIsOlderGenerationFlag()> = false;` immediately after the narrower "
                "branch's `else`; without it an equal-width or wider peer keeps whatever the "
                "previous branch stored",
            )
        )
    return violations


def check_predicate_is_defined(patch: str, bootstrap_patch: Path) -> list[Violation]:
    """Require the predicate the call uses to exist, and to be written by every width branch.

    The translation patch calls `peerIsOlderGeneration()`; the definition is in one of two places,
    and which one follows the tree. The 18.3.1 tree takes the bootstrap patch, which defines it and
    records the width in `getClientSDKAlignedBehaviors`. The 626 tree takes no bootstrap patch and
    the translation file carries both halves, so the rule has to read that file instead of a patch
    the tree never applies: reading only the bootstrap patch left a 626 file free to delete its own
    definition, invert its comparison or write the wrong value and still pass.

    The source is selected by what the translation file adds, not by which file it is: a definition
    of the predicate, or a width record calling `storageLengthInBytes()`, means the file owns both
    halves even when one of them was deleted, which is how a deletion fails rather than falling back
    to the bootstrap patch and passing on a definition its tree does not have. A file that adds
    neither is the 18.3.1 shape and is held to the bootstrap patch.

    Three facts are required of the bootstrap patch, and each is a separate failure:

      a `bool peerIsOlderGeneration()` definition, so the call links;
      a comparison of the received width against this build's, so there is a branch to write from;
      a write of the flag in every branch that comparison produces, so the answer is recorded rather
      than left at whatever the previous branch stored.

    The write is spelled `peerIsOlderGenerationFlag() = ...`. The wider case is an `else`, not its own
    `length > ownLength` test, because the source compares equal first and narrower second; that shape
    is what the branch walk below reads, and pinning `>` would fail a correct patch.
    """
    code = added_code_lines(patch)
    if owns_predicate(patch):
        return check_inline_predicate(code)

    try:
        bootstrap = bootstrap_patch.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as error:
        return [
            Violation(
                "the predicate's definition patch cannot be read",
                "%s: %s; without it this check cannot tell whether peerIsOlderGeneration() exists"
                % (bootstrap_patch, error),
            )
        ]

    code = added_code_lines(bootstrap)

    violations = []
    if not any(PEER_DEFINITION.match(line) for line in code):
        violations.append(
            Violation(
                "the bootstrap patch does not define peerIsOlderGeneration()",
                "%s adds no `bool peerIsOlderGeneration()`; the call in %s would not link, and with "
                "warnings downgraded the build would say nothing about it"
                % (bootstrap_patch.name, SETTER_CALL_FILE),
            )
        )

    # A branch head compares the received width against this build's. `return length < ownLength;` also
    # mentions both, so heads are taken to be the `if` lines only. The comparisons are matched whole
    # rather than by substring, because `<` also matches `<=` and `==` also matches `== ownLength)` in
    # a longer expression: `<` widened to `<=` would call an equal-width peer older and translate a
    # peer whose numbering already agrees.
    widths = [line for line in code if "ownLength" in line and line.startswith("if")]

    if not any(EQUAL_WIDTH.search(line) for line in widths):
        violations.append(
            Violation(
                "the bootstrap patch has no equal-width branch",
                "expected `if (length == ownLength)`; that branch is the one that copies the bitmap "
                "and is the only one where both sides share a layout",
            )
        )
    if not any(NARROWER_WIDTH.search(line) for line in widths):
        violations.append(
            Violation(
                "the bootstrap patch has no narrower-width branch",
                "expected `if (length < ownLength)`, not `<=`; that is the branch the predicate "
                "answers true on, and `<=` would include the equal case",
            )
        )

    # The values are what the predicate means, so they are pinned rather than counted: the narrower
    # branch records true and the equal and wider branches record false. A branch that wrote nothing,
    # or wrote the opposite, changes which peer gets translated.
    narrower = next((index for index, line in enumerate(code)
                     if line.startswith("if") and "<" in line and "ownLength" in line), None)
    if narrower is None:
        writes_true = False
    else:
        region = branch_region(code, narrower)
        writes_true = any(re.search(r"Flag\s*\(\s*\)\s*=\s*true", line) for line in region)
    if not writes_true:
        violations.append(
            Violation(
                "the bootstrap patch's narrower-width branch does not record the predicate as true",
                "expected `<peerIsOlderGenerationFlag()> = true;` inside `if (length < ownLength)`; "
                "without it an older peer reads as same-generation and route A is not translated",
            )
        )

    for description, comparison in (("equal-width", "=="), ("wider", None)):
        if comparison is None:
            # The wider case is the `else` of the narrower test, so its write has to be found in that
            # branch's alternative rather than in a head of its own.
            continue
        index = next((i for i, line in enumerate(code)
                      if line.startswith("if") and comparison in line and "ownLength" in line), None)
        if index is None:
            continue
        region = branch_region(code, index)
        if not any(re.search(r"Flag\s*\(\s*\)\s*=\s*false", line) for line in region):
            violations.append(
                Violation(
                    "the bootstrap patch's %s branch does not record the predicate as false" % description,
                    "expected `peerIsOlderGenerationFlag() = false;` inside `if (length %s ownLength)`; "
                    "without it the equal-width case keeps whatever the previous branch stored"
                    % comparison,
                )
            )

    false_writes = [line for line in code if re.search(r"Flag\s*\(\s*\)\s*=\s*false", line)]
    if len(false_writes) < 2:
        violations.append(
            Violation(
                "the bootstrap patch records the predicate as false fewer than twice",
                "found %d; the equal-width and wider branches both answer false, and a branch that "
                "stores nothing keeps the previous branch's value" % len(false_writes),
            )
        )
    return violations



def carries_setter_call(patch: str) -> bool:
    """True when the patch adds a setter call, as opposed to only the declaration or the member.

    The test is the same one `check_setter_call` uses to decide a statement is a call: the name, not
    a declaration spelling. It decides whether a family member is one the structural rules apply to,
    so a file that carries only the tables (were such a split ever made) is not reported as violating
    the call rules for lacking a call it was never meant to carry.
    """
    for _path, statement in added_code_statements(patch):
        view = code_view(statement)
        if not SETTER.search(view):
            continue
        if any(hint in view for hint in DECLARATION_HINTS):
            continue
        return True
    return False


def check_one_patch(patch: str, bootstrap_patch: Path) -> list[Violation]:
    """Every structural rule, applied to one family member that carries the setter call."""
    violations = []
    violations += check_setter_call(patch)
    violations += check_read_sites(patch)
    violations += check_member_initialiser(patch)
    violations += check_rationale(patch)
    violations += check_table_anchors(patch)
    violations += check_no_stale_table_basis(patch)
    violations += check_hunk_counts(patch)
    violations += check_predicate_is_defined(patch, bootstrap_patch)
    return violations


def run(patch_paths: list[Path], bootstrap_patch: Path | None = None) -> int:
    """Check each family member that carries the setter call, and fail when none does.

    The family is two alternate complete patches, one per tree shape, and a checkout applies exactly
    one of them. The rule is therefore per file: a member that carries the call has to satisfy every
    rule on its own, so a broken file cannot hide behind a clean sibling. Two clean members pass,
    because both are shipped and the run that builds one of the trees never sees the other; none
    carrying the call fails, because then neither tree would be translated.
    """
    patches = []
    for patch_path in patch_paths:
        try:
            patches.append((patch_path, patch_path.read_text(encoding="utf-8")))
        except (OSError, UnicodeDecodeError) as error:
            print("check-translation-switch: cannot read %s: %s" % (patch_path, error), file=sys.stderr)
            return 2

    carrying = [(path, text) for path, text in patches if carries_setter_call(text)]
    if not carrying:
        print("check-translation-switch: none of the translation patches calls "
              "setShouldTranslateMessageNames", file=sys.stderr)
        print("  read %s; without the call in at least one file no tree is translated, and route A, "
              "where a 16.1 UI process talks to this build, never renumbers the handshake"
              % ", ".join(str(path) for path, _ in patches), file=sys.stderr)
        return 1

    resolved_bootstrap = bootstrap_patch or DEFAULT_BOOTSTRAP_PATCH
    violations = []
    for path, text in carrying:
        for violation in check_one_patch(text, resolved_bootstrap):
            violations.append((path, violation))

    if violations:
        for path, violation in violations:
            print("check-translation-switch: %s: %s" % (path.name, violation.reason), file=sys.stderr)
            print("  %s" % violation.detail, file=sys.stderr)
        return 1

    print("check-translation-switch: %s: one setter call in AuxiliaryProcess.cpp under "
          "peerIsOlderGeneration(), both reads ask the member, the flag keeps its false initialiser, "
          "the rationale is intact and the table anchors hold"
          % ", ".join(path.name for path, _ in carrying))
    return 0


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(
        description="Require the iOS 16 message number translation to be switched on in exactly one "
                    "guarded place per family member, and to stay off everywhere else."
    )
    parser.add_argument(
        "--patch",
        type=Path,
        action="append",
        default=None,
        help="a translation patch to read; may be repeated (default: both files of the family, %s)"
             % " and ".join(str(path) for path in DEFAULT_PATCH),
    )
    parser.add_argument(
        "--bootstrap-patch",
        type=Path,
        default=DEFAULT_BOOTSTRAP_PATCH,
        help="the patch that defines peerIsOlderGeneration() (default: %(default)s)",
    )
    arguments = parser.parse_args(argv)
    return run(arguments.patch if arguments.patch is not None else list(DEFAULT_PATCH),
               arguments.bootstrap_patch)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
