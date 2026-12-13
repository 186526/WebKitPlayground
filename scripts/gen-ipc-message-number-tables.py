#!/usr/bin/env python3
"""Generate the IPC message-number translation tables between two WebKit trees.

`MessageName` is one enumeration covering every message in a tree, and the wire
format carries its ordinal. Two trees with different message sets therefore
disagree on the number of every message past the first divergence, even where
the message names match. This script emits the two lookup functions that let a
build of the newer tree talk to a process running the older enumeration, plus
the predicates that tell a caller whether an unmapped number is a known gap
between the two trees or a defect in these tables.

The hard part is that the two generated headers are not equally readable.

The iOS 16.1 generator (`generate_message_names_header` in that tree's
`Source/WebKit/Scripts/webkit/messages.py`) joins its enumerators with
`'\\n    , '.join(str(e) for e in message_enumerators)` and emits no
preprocessor conditionals at all: its `get_message_enumerators` never consults
`message.condition()`. Every message exists in every configuration, so counting
positions in the file gives the value the compiler assigns, and that value does
not depend on the configuration the file is compiled in. Measured on the
shipped 16.1 header: zero `#if` blocks, and `Last` reads 3184. Those positions
are safe to write as integer literals, and `scripts/regen-ipc-message-number-headers.py`
asserts the zero before a header it produced is used.

The 18.3 generator groups enumerators with
`itertools.groupby(..., lambda e: (e.condition(), e.synchronous()))` and wraps
each group in `#if <condition>`; there are 703 such blocks in the generated
header. A position counted in the file is therefore *not* the value the
compiler assigns: a configuration removes the entries it excludes and every
later entry shifts down by that many. `InitializeConnection` is the clearest
case, since it sits under `#if PLATFORM(COCOA)` at flat position 3076 and every
build that does not enable Cocoa numbers it lower.

So the 18.3 side never appears as a number. Each case names the enumerator -
`MessageName::Some_Message` - and the compiler supplies the value under whatever
conditionals are in force. The 16.1 side is an integer literal, which is
correct precisely because that generator emits no conditionals.

Two newer sides are in use, because this project ships a patch per tree
shape and each newer side is read from the tree that patch is applied to. For
scale, and stated in the only caliber this script can read off the two files:

* 16.1 against 18.3: the older enumeration has 3185 messages, largest 3184,
  synchronous section starting at 2946; the newer has 4086 messages, largest
  4085, `Count` at 4086, `FirstSynchronous` at 3838. 2911 messages are shared,
  274 exist only in 16.1, 1175 only in 18.3; of the 2911 shared names 5 carry
  the same number on both sides and 2906 do not.
* 16.1 against 626: the newer enumeration has 4993 messages, largest 4992, 721
  `#if` blocks. 2616 messages are shared, 569 exist only in 16.1, 2377 only in
  626, and 943 older numbers are unmapped. This pair is the one the
  `-626.patch` carries; generating it from 18.3 instead is the defect that made
  that patch reference 419 enumerators the 626 enum never declares.

Those figures are the values the compiler assigns when every guard is
satisfied, not the values of any single build: a build removes the entries its
configuration excludes and every later value shifts down.

Both inputs are build products, so `scripts/regen-ipc-message-number-headers.py`
produces them from the tags and this script reads what it writes. The tags are
`releases/Apple/Safari-16.1-iOS-16.1` (`d81f16c5`) and
`releases/Apple/Safari-18.3.1-iOS-18.3.2` (`1b670a0c`); each header comes from
that tag's own `generate-message-receiver.py` over the receivers its
`DerivedSources.make` lists. The 626 newer side is not a tag: its header comes
from a 626 tree's own `generate-message-receiver.py` over the receivers that
tree's `DerivedSources.make` lists.

A build-caliber count is deliberately absent, because reading one requires
evaluating 703 `#if` conditions against a real toolchain, and a number measured
by hand here would describe the configuration that happened to be measured
rather than the ones this header ships in. That is also why the emitted cases
name enumerators instead of numbers: whatever a build computes is what the case
compiles to.

Three consequences follow, and the script enforces all three:

* Every case whose newer enumerator sits under an `#if` is emitted under that
  same `#if`. Reusing the guard verbatim makes the case exist exactly when the
  enumerator it names exists, so a configuration that drops a message drops its
  case too instead of failing to compile.
* Both directions switch over the same 2911 shared names, so the two functions
  are mutual inverses on that set. The script checks the round trip rather than
  relying on the construction.
* Every emitted 16.1 literal is asserted to be no larger than the 18.3
  enumeration's `Last`. A 16.1 number above that would be rejected by
  `isValidEnum`, so the check guards an invariant that the data satisfies today
  but that a future enumeration could break silently. With shipped 16.1 and
  this 18.3 tree the invariant holds with room to spare: the largest 16.1
  number is 3184 and the 18.3 `Last` is 4085, so no 16.1 number is above it.

The two functions never answer unmapped input with the input itself, and never
with `MessageName::Invalid` on the outgoing side. Returning the input looks safe
and is not: older numbering is dense and total, so an unchanged number is a
*valid* older message and would run whichever handler owns that number.
Returning `Invalid` is wrong for a different reason: `Invalid` is `Count`, which
compares greater than `FirstSynchronous`, and `receiverName(Invalid)` clamps to
`Last` and so names a real receiver, so the number would be dispatched as a
synchronous message under a name the peer never sent. Both directions therefore
answer `MessageName::Invalid`, and the caller *must* consult the predicates first:

* `isKnownUnmappedOutgoingName` / `isKnownUnmappedIncomingNumber` answer true for
  names and numbers that exist in one tree and cannot exist in the other: the 274
  messages only 16.1 has, the 1175 only 18.3 has, and the shared messages whose
  18.3 enumerator a build may compile out. On the outgoing side the caller skips
  the send; on the incoming side it drops the message before any dispatch
  decision. The peer provably cannot handle a message it does not have, and
  refusing is not free for the sender, though the cost differs by section. In the
  file's own numbering, with every guard satisfied, 323 of the 1175 names carry an
  18.3 value above the older enumeration's `Last`: the 49 that sit in the newer
  enumeration's synchronous section, and 274 of the asynchronous ones. The 49 cost
  the most, and sending one would not help. Its number is above `Last`, so the
  older process rejects it while decoding and never replies, and `sendSync`'s
  default infinite timeout would hold the main thread; refusing instead reaches
  `didFailToSendSyncMessage`, which ends an armed WebContent process rather than
  blocking it. The other 1126 names are asynchronous and split in two. 852 carry a
  number at or below `Last`, so the older process would not reject them at all: it
  would accept the number as a valid older message and run whichever handler owns
  it, a different message. The remaining 274 carry a number above `Last` and are
  rejected without a reply, which for an asynchronous sender only means the
  message had no effect. That is the trade, not an absence of cost.
* Anything else reaching `default` means these tables disagree with the
  enumeration they were generated from. That is a defect, and the caller should
  turn it into an invalid-message report so it surfaces during development rather
  than being silently absorbed.

`firstSynchronousOldMessageNumber` is the older tree's own synchronous boundary,
read from its `messageIsSync` comparison rather than counted here: the shipped
16.1 header spells it as a comparison against
`GPUConnectionToWebProcess_EnsureAudioSession`, which is number 2946. The number
is needed because a dropped message still carries the older tree's number, which
is below the newer tree's own `FirstSynchronous` at 3838; testing against the
newer boundary would classify every dropped message as asynchronous and skip the
reply the older sender is waiting for. A caller uses it to send that sender an
empty reply, so the split between dropped-sync and dropped-async is the residual
risk this layer cannot remove: the sender decodes a default value instead of no
reply at all.

The output is complete function bodies rather than arrays: a `switch` lets each
`case` carry its own `#if`, and the compiler folds the whole thing into a jump
table, so there is no runtime search and no ordering constraint to maintain.

The script exits non-zero, with the reason on stderr, when the inputs cannot be
parsed, when either side repeats a name, when a 16.1 number is reused, when a
guarded case would be emitted without its `#if`, when a 16.1 literal exceeds
the 18.3 `Last`, or when a shared message does not survive the round trip.

Both inputs have to be given. There is no default path for either: the headers
are build products of specific tags, and a default would let a run silently read
a header left over from a different tag, which is exactly the defect that put a
16.0-generation snapshot in this file's tables in the first place.

Usage:
    gen-ipc-message-number-tables.py --names-old PATH --names-new PATH
                                     [--output PATH] [--newer-label LABEL]

`--newer-label` names the newer tree in the emitted comments. Omitted, they say
"newer" / "this build", which is what the 626 patch carries. `--newer-label 18.3`
reproduces the 18.3.1 patch's comment text verbatim, so both shipped patches can
be regenerated from this script and compared against the committed file.
"""

from __future__ import annotations

import argparse
import re
import sys
from dataclasses import dataclass
from pathlib import Path

# Protocol sentinels and compiler-generated names. They occupy a slot in the
# enumeration but name no message, so they never appear on the wire.
NON_MESSAGE_NAMES = frozenset({
    'Count',
    'Invalid',
    'Last',
    'FirstSynchronous',
    'LastAsynchronous',
})

ENUM_BODY_PATTERN = re.compile(
    r'enum\s+class\s+MessageName\s*:\s*uint16_t\s*\{(?P<body>.*?)\n\};',
    re.DOTALL,
)

# Conditions that hold for every iOS build this translation layer ships in. A
# case guarded by one of these needs no `#if` of its own: the enumerator it
# names is always present. Keeping the guard would still compile, but it would
# wrap 265 of the 924 guarded messages for no reason.
GUARDS_ALWAYS_TRUE_ON_IOS = frozenset({
    'PLATFORM(COCOA)',
    'PLATFORM(IOS)',
    'PLATFORM(IOS_FAMILY)',
    'OS(DARWIN)',
})


class TableError(Exception):
    """Raised when the inputs cannot produce a usable table pair."""


@dataclass(frozen=True)
class Entry:
    """One enumerator of a generated `MessageName`, in declaration order.

    `value` is the slot the compiler assigns under a configuration that keeps
    every entry, explicit right-hand sides included: an enumerator with no `=`
    takes one past its predecessor's value, and one with `=` takes the value its
    right-hand side names. `explicit` holds that right-hand side uninterpreted,
    so a sentinel stays distinguishable from a message.
    """

    name: str
    value: int
    guards: tuple[str, ...]
    explicit: str | None

    @property
    def is_message(self) -> bool:
        return self.explicit is None and self.name not in NON_MESSAGE_NAMES


@dataclass(frozen=True)
class SharedMessage:
    """A name both trees enumerate, carrying each side's own facts.

    The two are separate entries, not one merged record, because the number
    comes from the older tree and the guard comes from the newer one. Reading a
    shared message's guard off the older entry yields nothing - that generator
    emits no conditionals - and emitting a guarded case without it fails to
    compile wherever the newer enumerator is absent.
    """

    old: Entry
    new: Entry

    @property
    def name(self) -> str:
        return self.old.name


@dataclass(frozen=True)
class Table:
    """Both enumerations, joined on message name."""

    shared: tuple[SharedMessage, ...]
    old_only: tuple[Entry, ...]
    new_only: tuple[Entry, ...]
    first_synchronous_old: int
    old_last: int
    new_last: int
    old_count: int
    new_count: int
    guard_blocks: int


def read_enum_body(path: Path) -> str:
    try:
        text = path.read_text(encoding='utf-8')
    except OSError as error:
        raise TableError('cannot read %s: %s' % (path, error.strerror)) from error

    match = ENUM_BODY_PATTERN.search(text)
    if not match:
        raise TableError('%s does not contain an `enum class MessageName : uint16_t`' % path)
    return match.group('body')


def parse_enum(path: Path, *, require_unguarded: bool) -> list[Entry]:
    """Return every enumerator of a generated header, in declaration order.

    Explicitly valued entries keep their right-hand side uninterpreted here and
    are resolved by `resolve_explicit_values` once the whole file is read; that
    pass needs every entry, because an explicit entry re-bases the ones after it.
    """
    body = read_enum_body(path)
    entries: list[Entry] = []
    guards: list[str] = []
    next_value = 0
    guard_blocks = 0

    for raw_line in body.split('\n'):
        line = raw_line.strip()
        if not line:
            continue
        if line.startswith('#if'):
            guard_blocks += 1
            guards.append(line[len('#if'):].strip())
            continue
        if line.startswith('#endif'):
            if not guards:
                raise TableError('%s closes a conditional it never opened' % path)
            guards.pop()
            continue
        if line.startswith('#else') or line.startswith('#elif'):
            raise TableError(
                '%s uses %s, which this script does not model; the generated '
                'headers emit only #if/#endif' % (path, line.split()[0])
            )
        if line.startswith('//'):
            continue

        line = line.lstrip(',').rstrip(',').strip()
        if not line:
            continue
        if require_unguarded and guards:
            raise TableError(
                '%s guards %s with `#if %s`, but the older tree is expected to '
                'emit no conditionals, so its numbers cannot be read by position'
                % (path, line, guards[0])
            )

        name, separator, explicit = line.partition('=')
        name = name.strip()
        explicit = explicit.strip() if separator else None
        if explicit is None:
            entries.append(Entry(name, next_value, tuple(guards), None))
            next_value += 1
        else:
            entries.append(Entry(name, -1, tuple(guards), explicit))

    if guards:
        raise TableError('%s leaves %d conditional(s) unclosed' % (path, len(guards)))
    if not entries:
        raise TableError('%s enumerates no messages' % path)

    resolved = resolve_explicit_values(entries, path)
    return resolved


def resolve_explicit_values(entries: list[Entry], path: Path) -> list[Entry]:
    """Assign every enumerator the value the compiler gives it, explicit or not.

    An enumerator without `=` takes one past the *previous* enumerator's value,
    whichever form that previous one had. An explicit enumerator therefore resets
    the running count to its own value plus one, and the entries after it shift
    with it. Resolving the explicit right-hand sides without re-basing that count
    leaves every later implicit entry one too high, which is exactly what the
    unconditional `LastAsynchronous = FirstSynchronous - 1` in the newer
    enumeration would do to all 251 entries that follow it: the 249 implicit
    ones and the two explicit sentinels, `Invalid = Count` and `Last = Count - 1`,
    which derive from `Count` and so inherit its shift.

    The generated headers only use explicit values for sentinels, and only in
    the forms `Count - 1`, `FirstSynchronous - 1` and a bare enumerator name,
    each naming an entry declared above it. Anything else is a change this
    script has not been taught to read.
    """
    known: dict[str, int] = {}
    resolved: list[Entry] = []
    next_value = 0

    for entry in entries:
        expression = entry.explicit
        if expression is None:
            value = next_value
        else:
            match = re.fullmatch(r'(\w+)\s*-\s*1', expression)
            if match:
                base = match.group(1)
                if base not in known:
                    raise TableError(
                        '%s: %s is defined as `%s`, whose base %s is not yet known'
                        % (path, entry.name, expression, base)
                    )
                value = known[base] - 1
            elif expression in known:
                value = known[expression]
            else:
                raise TableError(
                    '%s: %s has the explicit value `%s`, which this script cannot '
                    'resolve' % (path, entry.name, expression)
                )

        known[entry.name] = value
        resolved.append(Entry(entry.name, value, entry.guards, expression))
        next_value = value + 1

    return resolved


def build_table(
    old_entries: list[Entry],
    new_entries: list[Entry],
    old_path: Path,
    new_path: Path,
) -> Table:
    old_messages = {entry.name: entry for entry in old_entries if entry.is_message}
    new_messages = {entry.name: entry for entry in new_entries if entry.is_message}
    if len(old_messages) != len([e for e in old_entries if e.is_message]):
        raise TableError('%s repeats a message name' % old_path)
    if len(new_messages) != len([e for e in new_entries if e.is_message]):
        raise TableError('%s repeats a message name' % new_path)

    shared_names = sorted(set(old_messages) & set(new_messages))
    if not shared_names:
        raise TableError('the two enumerations share no message name')

    first_synchronous = next(
        (entry for entry in old_entries if entry.name == 'FirstSynchronous'), None
    )
    if first_synchronous is not None:
        first_synchronous_old = first_synchronous.value
    else:
        # The 16.1 header has no FirstSynchronous enumerator; it spells the
        # boundary as a comparison against the first synchronous message, so
        # that message's value is the boundary.
        first_synchronous_old = first_synchronous_boundary(old_path)

    count_entry = next((entry for entry in new_entries if entry.name == 'Count'), None)
    if count_entry is not None and count_entry.value >= 0:
        new_last = count_entry.value - 1
    else:
        last_entry = next((entry for entry in new_entries if entry.name == 'Last'), None)
        if last_entry is None or last_entry.value < 0:
            raise TableError('%s has no resolvable Count or Last' % new_path)
        new_last = last_entry.value

    old_last_entry = next((entry for entry in old_entries if entry.name == 'Last'), None)
    if old_last_entry is None or old_last_entry.value < 0:
        raise TableError('%s has no resolvable Last' % old_path)

    guard_blocks = count_guard_blocks(new_path)

    return Table(
        shared=tuple(
            SharedMessage(old=old_messages[name], new=new_messages[name])
            for name in shared_names
        ),
        old_only=tuple(
            old_messages[name] for name in sorted(set(old_messages) - set(new_messages),
                                                 key=lambda name: old_messages[name].value)
        ),
        new_only=tuple(
            new_messages[name] for name in sorted(set(new_messages) - set(old_messages),
                                                  key=lambda name: new_messages[name].value)
        ),
        first_synchronous_old=first_synchronous_old,
        old_last=old_last_entry.value,
        new_last=new_last,
        old_count=len(old_messages),
        new_count=len(new_messages),
        guard_blocks=guard_blocks,
    )


def first_synchronous_boundary(old_path: Path) -> int:
    """Read the message a 16.1 header compares against to test for synchrony.

    The older generator emits `return name >= MessageName::<first synchronous
    message>;`, so that message's value is the boundary. The script needs it to
    tell a dropped synchronous message from a dropped asynchronous one: the
    former has a sender waiting for a reply, the latter does not.
    """
    text = old_path.read_text(encoding='utf-8')
    match = re.search(
        r'constexpr\s+bool\s+messageIsSync\s*\(\s*MessageName\s+name\s*\)\s*'
        r'\{\s*return\s+name\s*>=\s*MessageName::(\w+)\s*;\s*\}',
        text,
    )
    if not match:
        raise TableError(
            '%s does not spell messageIsSync as a comparison against a message, '
            'so the synchronous boundary cannot be read' % old_path
        )
    entries = parse_enum(old_path, require_unguarded=True)
    for entry in entries:
        if entry.name == match.group(1):
            return entry.value
    raise TableError(
        '%s compares against MessageName::%s, which it does not enumerate'
        % (old_path, match.group(1))
    )


def count_guard_blocks(path: Path) -> int:
    return sum(
        1 for line in read_enum_body(path).split('\n') if line.strip().startswith('#if')
    )


def effective_guards(entry: Entry) -> tuple[str, ...]:
    """Drop conditions that hold for every iOS build."""
    return tuple(guard for guard in entry.guards if guard not in GUARDS_ALWAYS_TRUE_ON_IOS)


def assert_numbers_unique(table: Table) -> None:
    seen: dict[int, str] = {}
    for message in table.shared:
        if message.old.value in seen:
            raise TableError(
                'older enumeration number %d is claimed by both %s and %s'
                % (message.old.value, seen[message.old.value], message.name)
            )
        seen[message.old.value] = message.name


def assert_names_unique(table: Table) -> None:
    seen: set[str] = set()
    for message in table.shared:
        if message.name in seen:
            raise TableError('message %s appears twice' % message.name)
        seen.add(message.name)


def assert_guards_are_one_level(table: Table) -> None:
    """Nested guards would need nested `#if`, which the generator never emits."""
    entries = [message.new for message in table.shared] + list(table.new_only)
    for entry in entries:
        if len(entry.guards) > 1:
            raise TableError(
                'message %s sits under %d stacked conditions, which the '
                'generator does not emit' % (entry.name, len(entry.guards))
            )


def section_lines(document: str, function_signature: str) -> list[str]:
    """The body lines of one emitted function, excluding the next one."""
    start = document.index(function_signature)
    end = document.find('\n\n', document.index('{', start))
    return document[start:end].split('\n')


def rendered_outgoing_pairs(document: str) -> dict[str, int]:
    """The name -> older number pairs the emitted outgoing switch actually has."""
    pattern = re.compile(
        r'case MessageName::(\w+): return static_cast<MessageName>\((\d+)\);'
    )
    pairs: dict[str, int] = {}
    for line in section_lines(document, 'MessageName translateOutgoingMessageName(MessageName name)'):
        for name, number in pattern.findall(line):
            if name in pairs:
                raise TableError('the outgoing switch emits %s twice' % name)
            pairs[name] = int(number)
    return pairs


def rendered_incoming_pairs(document: str) -> dict[int, str]:
    """The older number -> name pairs the emitted incoming switch actually has."""
    pattern = re.compile(r'case (\d+): return MessageName::(\w+);')
    pairs: dict[int, str] = {}
    for line in section_lines(document, 'MessageName translateIncomingMessageName(MessageName name)'):
        for number, name in pattern.findall(line):
            if int(number) in pairs:
                raise TableError('the incoming switch emits %s twice' % number)
            pairs[int(number)] = name
    return pairs


def assert_round_trip(table: Table, document: str) -> None:
    """The two emitted switches must be inverses of each other and of the table.

    Both sides are read back from the rendered `case` labels, not from the table
    they came from: comparing the table with itself cannot fail, and would pass a
    renderer that emitted the wrong number for every message.
    """
    outgoing = rendered_outgoing_pairs(document)
    incoming = rendered_incoming_pairs(document)
    expected = {message.name: message.old.value for message in table.shared}

    if outgoing != expected:
        missing = sorted(set(expected) - set(outgoing))[:3]
        extra = sorted(set(outgoing) - set(expected))[:3]
        wrong = sorted(
            (name, expected[name], outgoing[name])
            for name in set(expected) & set(outgoing)
            if expected[name] != outgoing[name]
        )[:3]
        raise TableError(
            'the outgoing switch names %d messages, the table %d; missing %s, '
            'unexpected %s, wrong number %s'
            % (len(outgoing), len(expected), missing, extra, wrong)
        )

    inverted = {number: name for name, number in expected.items()}
    if incoming != inverted:
        missing = sorted(set(inverted) - set(incoming))[:3]
        extra = sorted(set(incoming) - set(inverted))[:3]
        wrong = sorted(
            (number, inverted[number], incoming[number])
            for number in set(inverted) & set(incoming)
            if inverted[number] != incoming[number]
        )[:3]
        raise TableError(
            'the incoming switch maps %d numbers, the outgoing switch has %d; '
            'missing %s, unexpected %s, wrong name %s'
            % (len(incoming), len(inverted), missing, extra, wrong)
        )


def assert_old_numbers_fit_new_enum(table: Table) -> None:
    """A 16.1 literal above 18.3's Last would fail the receiver's range check."""
    highest = max(entry.value for entry in table.old_only)
    highest = max(highest, max(message.old.value for message in table.shared))
    if highest > table.new_last:
        raise TableError(
            'older enumeration number %d exceeds the newer enumeration Last %d, '
            'so the receiver would reject it as out of range' % (highest, table.new_last)
        )


def assert_guarded_cases_are_wrapped(table: Table, document: str) -> None:
    """Every case naming a conditionally compiled enumerator must sit in its `#if`.

    A case without its guard names an enumerator the configuration does not
    declare, and the document does not compile. A case under the wrong `#if`
    compiles only in configurations its enumerator is absent from, which is the
    same failure with a different trigger. The check reads the emitted text so it
    fails on the artefact a reader gets, and compares the condition itself rather
    than the nesting depth: any non-zero depth would satisfy the depth alone.
    """
    guards_by_name = {message.name: effective_guards(message.new) for message in table.shared}
    guards_by_name.update(
        {entry.name: effective_guards(entry) for entry in table.new_only}
    )

    open_guards: list[str] = []
    for line in document.split('\n'):
        stripped = line.strip()
        if stripped.startswith('#if '):
            open_guards.append(stripped[len('#if '):].strip())
            continue
        if stripped == '#endif':
            if not open_guards:
                raise TableError('the emitted document closes an #if it never opened')
            open_guards.pop()
            continue
        match = re.match(r'case MessageName::(\w+):', stripped)
        if not match:
            continue
        name = match.group(1)
        expected_guard = guards_by_name.get(name)
        if expected_guard is None:
            continue
        emitted = open_guards[-1] if open_guards else ''
        wanted = ' && '.join(expected_guard)
        if emitted != wanted:
            raise TableError(
                'case %s is emitted under %r, but its enumerator needs %r'
                % (name, emitted, wanted)
            )
        if len(open_guards) > 1:
            raise TableError(
                'case %s sits under %d stacked conditions; the generator emits '
                'each guard as a single `#if`' % (name, len(open_guards))
            )
    if open_guards:
        raise TableError('the emitted document leaves the #if %r open' % open_guards[-1])


def render_cases(rows: list[tuple[str, tuple[str, ...]]]) -> list[str]:
    """Emit case labels, grouping consecutive rows that share a guard."""
    lines: list[str] = []
    index = 0
    while index < len(rows):
        label, guards = rows[index]
        run = [label]
        index += 1
        while index < len(rows) and rows[index][1] == guards:
            run.append(rows[index][0])
            index += 1

        if guards:
            lines.append('#if %s' % ' && '.join(guards))
            lines.extend(run)
            lines.append('#endif')
        else:
            lines.extend(run)
    return lines


def unmapped_incoming_numbers(table: Table) -> list[int]:
    """16.1 numbers that no configuration of this build maps to a message.

    That is every message only 16.1 has, plus every shared message whose newer
    enumerator a build may compile out - the latter is unmapped exactly in the
    configurations that drop it, and listing it unconditionally is harmless
    because the lookup function answers before `default` is reached.
    """
    numbers = [entry.value for entry in table.old_only]
    numbers += [message.old.value for message in table.shared
                if effective_guards(message.new)]
    return sorted(numbers)


def unmapped_outgoing_names(table: Table) -> list[Entry]:
    """Messages only the newer tree has, keeping their own guards.

    Only `new_only` qualifies: a shared name exists in both enumerations, so the
    older process has a handler for it and the translator has a case for it.
    Listing a shared name here would refuse a send the translator can perform.
    Each entry is emitted only under the condition that keeps its enumerator
    present, so the name compiles in exactly the configurations that have it.
    """
    return sorted(table.new_only, key=lambda entry: entry.name)


def newer_side_phrase(newer_label: str | None) -> str:
    """How the emitted comments name the newer tree.

    With no label the comments say "newer" / "this build" and name neither tree,
    which is what the 626 patch carries. With a label the comments name that
    version instead, so `--newer-label 18.3` reproduces the 18.3.1 patch's
    comment text, which was written before the 626 pair existed.
    """
    return newer_label or 'newer'


def render_unmapped_incoming(table: Table, newer_label: str | None) -> str:
    """The incoming predicate names no symbol, so it needs no `#if`."""
    rows = [('    case %d:' % number, ()) for number in unmapped_incoming_numbers(table)]
    body: list[str] = []
    for index in range(0, len(rows), 8):
        body.append(' '.join(label.strip() for label, _ in rows[index:index + 8]))
    return '\n'.join([
        '// True for a 16.1 number that this build cannot map in any configuration:',
        '// a message only 16.1 has, or a shared message whose %s enumerator a'
        % newer_side_phrase(newer_label),
        '// build may compile out. A caller that reaches `default` can use this to',
        '// tell an expected gap between the two trees from a defect in these tables.',
        'bool isKnownUnmappedIncomingNumber(uint16_t number)',
        '{',
        '    switch (number) {',
        *('    ' + line for line in body),
        '        return true;',
        '    default:',
        '        return false;',
        '    }',
        '}',
    ])


def render_unmapped_outgoing(table: Table, newer_label: str | None) -> str:
    rows = [
        ('    case MessageName::%s:' % entry.name, effective_guards(entry))
        for entry in unmapped_outgoing_names(table)
    ]
    grouped: list[tuple[str, tuple[str, ...]]] = []
    for label, guards in rows:
        if grouped and grouped[-1][1] == guards:
            grouped[-1] = (grouped[-1][0] + ' ' + label.strip(), guards)
        else:
            grouped.append((label, guards))
    if newer_label:
        heading = [
            '// True for an %s message with no 16.1 counterpart. Every case carries the'
            % newer_label,
            '// guard that keeps its enumerator present, so this compiles in exactly the',
            '// configurations that have the message.',
        ]
    else:
        heading = [
            '// True for a message this build has and the older enumeration does not.',
            '// Every case carries the guard that keeps its enumerator present, so this',
            '// compiles in exactly the configurations that have the message.',
        ]
    return '\n'.join([
        *heading,
        'bool isKnownUnmappedOutgoingName(MessageName name)',
        '{',
        '    switch (name) {',
        *render_cases(grouped),
        '    default:',
        '        return false;',
        '    }',
        '}',
    ])


def render_outgoing(table: Table, newer_label: str | None) -> str:
    """Newer build sending to an older process: message name -> old number."""
    # The switch is over `MessageName` itself, not its underlying integer: a
    # scoped enumeration's case labels must be enumerators of the switched type,
    # so `case MessageName::X` needs `switch (name)`. Switching on
    # `static_cast<uint16_t>(name)` would reject every label below.
    rows = [
        ('    case MessageName::%s: return static_cast<MessageName>(%d);'
         % (message.name, message.old.value), effective_guards(message.new))
        for message in table.shared
    ]
    if newer_label:
        passthrough = [
            '        // Not an unchanged pass-through: the 16.1 number space starts over at',
            '        // zero, so an %s number sent unchanged would read as a different 16.1'
            % newer_label,
        ]
    else:
        passthrough = [
            '        // Not an unchanged pass-through: the 16.1 number space starts over at',
            '        // zero, so a newer number sent unchanged would read as a different 16.1',
        ]
    return '\n'.join([
        'MessageName translateOutgoingMessageName(MessageName name)',
        '{',
        '    switch (name) {',
        *render_cases(rows),
        '    default:',
        *passthrough,
        '        // message. The caller checks isKnownUnmappedOutgoingName first, which',
        '        // separates the expected gaps from a table that has fallen out of sync.',
        '        return MessageName::Invalid;',
        '    }',
        '}',
    ])


def render_incoming(table: Table, newer_label: str | None) -> str:
    """Receiving from an older process: old number -> message name."""
    # The incoming switch is over the integer, because its labels are the older
    # tree's numbers. Those are unwrapped from the parameter once, here.
    rows = [
        ('    case %d: return MessageName::%s;' % (message.old.value, message.name),
         effective_guards(message.new))
        for message in sorted(table.shared, key=lambda message: message.old.value)
    ]
    if newer_label:
        below_last = [
            '        // is below %s Last, so returning it unchanged would deliver it to'
            % newer_label,
            '        // whichever %s receiver owns that number instead of failing.'
            % newer_label,
        ]
    else:
        below_last = [
            '        // is below this build\'s Last, so returning it unchanged would deliver',
            '        // it to whichever receiver this build owns that number for, not failing.',
        ]
    return '\n'.join([
        'MessageName translateIncomingMessageName(MessageName name)',
        '{',
        '    switch (static_cast<uint16_t>(name)) {',
        *render_cases(rows),
        '    default:',
        '        // Same reasoning as the outgoing direction. A 16.1 number this build',
        '        // does not map is either a message only 16.1 has or a shared message',
        '        // this configuration compiles out, and %d - the largest 16.1 number -'
        % table.old_last,
        *below_last,
        '        return MessageName::Invalid;',
        '    }',
        '}',
    ])


def render_constant(table: Table) -> str:
    # `const` rather than `constexpr`: the header declares this `extern`, and a
    # constexpr definition would be internal to this file and leave the header's
    # declaration unresolved.
    return '\n'.join([
        '// The first synchronous message number in the 16.1 enumeration. A caller',
        '// uses it to tell, among the messages it drops, the ones whose sender is',
        '// waiting for a reply from the ones whose sender is not. Read from the 16.1',
        '// header\'s own messageIsSync comparison rather than counted here.',
        'const uint16_t firstSynchronousOldMessageNumber = %d;'
        % table.first_synchronous_old,
    ])


def render(table: Table, newer_label: str | None) -> str:
    return '\n\n'.join([
        render_constant(table),
        render_unmapped_incoming(table, newer_label),
        render_unmapped_outgoing(table, newer_label),
        render_outgoing(table, newer_label),
        render_incoming(table, newer_label),
    ])


def parse_arguments(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            'Generate the IPC message-number translation functions from two '
            'generated MessageNames.h files.'
        ),
    )
    parser.add_argument(
        '--names-old',
        required=True,
        type=Path,
        help=(
            'MessageNames.h of the older tree; produce it with '
            'scripts/regen-ipc-message-number-headers.py rather than keeping a copy'
        ),
    )
    parser.add_argument(
        '--names-new',
        required=True,
        type=Path,
        help=(
            'MessageNames.h of the newer tree; produce it with '
            'scripts/regen-ipc-message-number-headers.py rather than keeping a copy'
        ),
    )
    parser.add_argument(
        '--output',
        type=Path,
        help='write the functions to this file instead of stdout',
    )
    parser.add_argument(
        '--newer-label',
        metavar='LABEL',
        help=(
            'name the newer tree in the emitted comments, so the 18.3.1 patch '
            'still reproduces verbatim with `--newer-label 18.3`; omit it for the '
            'generic "newer" / "this build" wording the 626 patch carries'
        ),
    )
    return parser.parse_args(argv)


def main(argv: list[str]) -> int:
    arguments = parse_arguments(argv)
    try:
        old_entries = parse_enum(arguments.names_old, require_unguarded=True)
        new_entries = parse_enum(arguments.names_new, require_unguarded=False)
        table = build_table(old_entries, new_entries, arguments.names_old, arguments.names_new)

        assert_names_unique(table)
        assert_numbers_unique(table)
        assert_guards_are_one_level(table)
        assert_old_numbers_fit_new_enum(table)
        document = render(table, arguments.newer_label)
        assert_round_trip(table, document)
        assert_guarded_cases_are_wrapped(table, document)
    except TableError as error:
        print('gen-ipc-message-number-tables: %s' % error, file=sys.stderr)
        return 1

    print(
        'gen-ipc-message-number-tables: %d shared, %d only older, %d only newer, '
        '%d unmapped incoming, %d unmapped outgoing'
        % (len(table.shared), len(table.old_only), len(table.new_only),
           len(unmapped_incoming_numbers(table)), len(unmapped_outgoing_names(table))),
        file=sys.stderr,
    )

    if arguments.output:
        arguments.output.write_text(document, encoding='utf-8')
    else:
        sys.stdout.write(document)
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
