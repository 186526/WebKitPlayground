#!/var/jb/usr/bin/python3
"""Recover the patched basebin for the current booted session.

Dopamine deletes the whole `/var/jb/basebin` tree on every jailbreak
(`DOBootstrapper.m:341`, unconditional) and re-extracts it from the tar inside
its own app bundle (`:381`).  Only after that does `basebin_gen.m:112` read the
`dyldhook_merge.*.dylib` that extraction just put back and `:153` merge it into
`gen/dyld`; `DOJailbreaker.m:724` ends the flow with a userspace reboot, so this
daemon's `RunAtLoad` start is strictly later.

The consequence is the reachable end state, and this tool does not change it:
`gen/dyld` is composed from the factory hook on every jailbreak, so it is factory
on every boot and the WebKit override never activates through this path.  What
this script restores is `systemhook.dylib` and `basebin.tc` for the session that
is already running; the two dylibs it puts in `<JB>/basebin` are deleted before
anything reads them.

What it does on each run, in this order:

  1. Read the state of the four files that matter and log it.
  2. If `dyldhook_merge.arm64e.iOS16-17.dylib` or `systemhook.dylib` is not the
     patched build, restore it from `<JB>/usr/libexec/custombasebin/saved/`, or
     from the member of `/var/mobile/Documents/basebin.tar`.  Only bytes whose
     SHA-256 equals the pinned digest are accepted.
  3. If `gen/dyld` does not carry the four `_MACHOMERGER_HOOK_` tokens as
     `1 1 1 1`, say so and stop.  Only with `--rebuild-dyld` does it run the
     rebuild tool (tools/basebin-restore/rebuild-gen-dyld.py) and verify its
     output; the rebuilt file is then left in the staging directory.  Moving it
     over the live `gen/dyld` additionally needs `--install-rebuilt-dyld`.

Step 3 stops at staging by default for a reason that is written out in README.md
under "what this does not do": replacing `gen/dyld` while it is mapped is the
mechanism behind the panics in `build-state.md`, and this tool has no successful
run of it.  A swap made with the switch lasts only until the next jailbreak.

Every write goes through rename, never through an in-place overwrite of a file
that may be mapped.  See "the five kernel panics" in README.md.

Exit status:
  0  the target state is in place, or there was nothing to do
  1  usage error
  3  a guard refused: the scene was kept and nothing was replaced
  4  an input is missing or failed its pinned digest
  5  the rebuild tool failed, or its output failed verification
  6  a replacement could not be completed
"""

import argparse
import errno
import hashlib
import os
import re
import struct
import subprocess
import sys
import tarfile
import time

JOB_LABEL = "com.custombasebin.restore"
DEFAULT_JB_ROOT = "/var/jb"

DYLDHOOK_NAME = "dyldhook_merge.arm64e.iOS16-17.dylib"
SYSTEMHOOK_NAME = "systemhook.dylib"
GEN_DYLD_NAME = "dyld"
GEN_DYLD_ORIG_NAME = "dyld.orig"
GEN_DYLD_OLD_NAME = "dyld.old"
VERSION_NAME = ".version"

# The two members that differ between the factory tar and the patched tar.  The
# digest is the whole check: a hybrid tar that ships a patched member beside a
# factory basebin.tc has the right size and the wrong bytes, and size alone
# cannot tell the two apart.
PATCHED_LIBRARIES = (
    (DYLDHOOK_NAME, 75952,
     "9fb3b9c0e2ae128b54ae3151b9f97505622140280152d01e3977a143513970c4"),
    (SYSTEMHOOK_NAME, 234336,
     "d7045cd4850eb0c7498d0a63a4de797aeffc7577a21379fd774c4bc219fbe13f"),
)

# `basebin.tc` is restored too.  Dopamine uploads this file as the basebin
# trustcache and never recomputes it (DOJailbreaker.m:347-355), so restoring the
# two dylibs alone would leave the cache describing the factory files instead of
# the ones on disk.  The restore keeps the pair consistent with what Dopamine
# itself would upload; it is not measured to gate library loading on this device
# (the composed `gen/dyld` carries Dopamine's `getAMFI` stub, and a tampered and
# a never-signed dylib both mapped through DYLD_INSERT_LIBRARIES).
#
# The bytes here are NOT the `basebin.tc` from the patched tar.  That one
# describes all 16 members of that tar, and restoring two of them beside it
# leaves 24 entries naming files that are not on disk (measured: verify-basebin-
# trustcache.py reports 24 uncovered / 24 orphan).  This file is the factory
# trustcache with only the two factory `systemhook.dylib` entries replaced by the
# two patched ones, then sorted by cdhash: 28 entries either way, so every other
# member keeps the entry it already had, and `launchdhook.dylib` is never touched.
TRUSTCACHE_NAME = "basebin.tc"
PATCHED_TRUSTCACHE = (TRUSTCACHE_NAME, 640,
                      "2ff0e674cf4e4a874006273528dd3659abfe004b17e2af3ab83f71263a46ba96")
FACTORY_TRUSTCACHE = (TRUSTCACHE_NAME, 640,
                      "12bdb75e696230aa89c941a1e045158341582fb904f27831f42acb8a59878739")

FACTORY_LIBRARIES = (
    (DYLDHOOK_NAME, 74352,
     "1e90c5a3840534de61afb78e07308656bb1d63ddbf05eec4383136c61aa7735f"),
    (SYSTEMHOOK_NAME, 233520,
     "6f16c545abda8b0eabfdf8b03542f90587956b825d9500df67889c98c50df432"),
)

# What the default path restores: the two libraries and the trustcache that
# covers them.
RESTORED_FILES = PATCHED_LIBRARIES + (PATCHED_TRUSTCACHE,)
FACTORY_FILES = FACTORY_LIBRARIES + (FACTORY_TRUSTCACHE,)

# The two patched `systemhook.dylib` cdhashes, and the ones they replace.  Both
# carry hash_type 2; the entry is cdhash(20) + hash_type(1) + flags(1).
TRUSTCACHE_ENTRY_SIZE = 22
TRUSTCACHE_HEADER_SIZE = 24
PATCHED_SYSTEMHOOK_CDHASHES = (
    "14d05a3f395a5f28d69a2f61e02a9042fe7d5750",
    "d468b1fb963f87126eaa4251e3149ebbf274b601",
)
FACTORY_SYSTEMHOOK_CDHASHES = (
    "d3c4e949ddb149072bfef1d225eabbd4caab28e7",
    "dd3f99c4a4ba13daf631e1f2fd1acd0a84883c35",
)

HOOK_TOKEN_PATTERN = re.compile(rb"_MACHOMERGER_HOOK_[A-Za-z0-9_$]+")
HOOK_ORDER = (b"dlopen_from", b"isOverridablePath",
              b"isAlwaysOverridablePath", b"__fcntl")
TARGET_TUPLE = (1, 1, 1, 1)

SIGNATURE_DATASIZE = 25600
DYLD_ORIG_MIN_SIZE = 500000
# A hung rebuilder must not hang the boot, so the call is bounded.  A rebuild
# measured on this device is tens of seconds; the margin is for a slow card.
REBUILD_TIMEOUT_SECONDS = 600

LC_CODE_SIGNATURE = 0x1D
CSSLOT_CODEDIRECTORY = 0x0
CSSLOT_ALTERNATE_CODEDIRECTORIES = 0x1000
MH_MAGIC_64 = 0xFEEDFACF
FAT_MAGIC = 0xCAFEBABE
FAT_MAGIC_64 = 0xCAFEBABF

TAR_MEMBER_PREFIX = "basebin/"


class Refused(Exception):
    """A guard said no. `code` is the exit status this maps to."""

    def __init__(self, code, message):
        Exception.__init__(self, message)
        self.code = code


def hook_tuple(blob):
    """The four `_MACHOMERGER_HOOK_` counts, in the order build-state.md fixes."""
    tokens = HOOK_TOKEN_PATTERN.findall(blob)
    return tuple(sum(1 for token in tokens if name in token) for name in HOOK_ORDER)


def digest_of(blob):
    return hashlib.sha256(blob).hexdigest()


def read_file(path):
    with open(path, "rb") as handle:
        return handle.read()


def read_optional(path):
    try:
        return read_file(path)
    except (IOError, OSError):
        return None


def code_signature_slot(blob):
    """(dataoff, datasize) from LC_CODE_SIGNATURE, or None if the file has none."""
    if len(blob) < 32:
        return None
    magic = struct.unpack_from("<I", blob, 0)[0]
    if magic in (FAT_MAGIC, FAT_MAGIC_64):
        return None
    if magic != MH_MAGIC_64:
        return None
    command_count = struct.unpack_from("<I", blob, 16)[0]
    offset = 32
    for _ in range(command_count):
        if offset + 8 > len(blob):
            return None
        command, size = struct.unpack_from("<II", blob, offset)
        if command == LC_CODE_SIGNATURE and size >= 16:
            return struct.unpack_from("<II", blob, offset + 8)
        if size < 8:
            return None
        offset += size
    return None


class Journal(object):
    """Writes the same lines to stdout and to the log file launchd points at."""

    def __init__(self, log_path, echo):
        self.path = log_path
        self.echo = echo

    def line(self, text):
        stamped = "%s %s" % (time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), text)
        if self.echo:
            print(stamped)
        if not self.path:
            return
        try:
            directory = os.path.dirname(self.path)
            if directory:
                os.makedirs(directory, exist_ok=True)
            with open(self.path, "a") as handle:
                handle.write(stamped + "\n")
        except (IOError, OSError):
            # A read-only log volume must not fail the run; stdout still has it.
            pass


class Layout(object):
    """Every path this tool reads or writes, resolved from one jailbreak root."""

    def __init__(self, jb_root):
        self.jb_root = os.path.abspath(jb_root)
        self.basebin = os.path.join(self.jb_root, "basebin")
        self.gen = os.path.join(self.basebin, "gen")
        self.gen_dyld = os.path.join(self.gen, GEN_DYLD_NAME)
        self.gen_dyld_orig = os.path.join(self.gen, GEN_DYLD_ORIG_NAME)
        self.gen_dyld_old = os.path.join(self.gen, GEN_DYLD_OLD_NAME)
        self.version = os.path.join(self.basebin, VERSION_NAME)
        self.saved = os.path.join(self.jb_root, "usr", "libexec",
                                  "custombasebin", "saved")
        self.previous = os.path.join(self.jb_root, "usr", "libexec",
                                     "custombasebin", "previous")
        self.staging = os.path.join(self.jb_root, "usr", "libexec",
                                    "custombasebin", "staging")
        self.work = os.path.join(self.jb_root, "var", "tmp", "custombasebin-restore")
        self.log = os.path.join(self.jb_root, "usr", "libexec", "custombasebin",
                                "restore.log")

    def basebin_file(self, name):
        return os.path.join(self.basebin, name)

    def saved_file(self, name):
        return os.path.join(self.saved, name)

    def previous_file(self, name):
        return os.path.join(self.previous, name)


class State(object):
    """The four readings that decide what this run does."""

    def __init__(self, layout):
        self.jailbroken = os.path.isdir(layout.basebin)
        self.dyld_blob = read_optional(layout.gen_dyld) if self.jailbroken else None
        self.dyld_tuple = hook_tuple(self.dyld_blob) if self.dyld_blob else None
        self.libraries = {}
        for name, _size, _sha in RESTORED_FILES:
            blob = read_optional(layout.basebin_file(name)) if self.jailbroken else None
            self.libraries[name] = blob

    def dyld_ok(self):
        return self.dyld_tuple == TARGET_TUPLE

    def library_ok(self, name):
        blob = self.libraries.get(name)
        expected_size, expected_sha = pinned_expectation(name, RESTORED_FILES)
        return blob is not None and len(blob) == expected_size \
            and digest_of(blob) == expected_sha


def trustcache_entry_count(blob):
    if blob is None or len(blob) < TRUSTCACHE_HEADER_SIZE:
        return 0
    return struct.unpack_from("<I", blob, 20)[0]


def trustcache_entries(blob):
    """(cdhash, hash_type) pairs.  Each entry is 22 bytes: 20 + type + flags."""
    count = trustcache_entry_count(blob)
    entries = set()
    for index in range(count):
        start = TRUSTCACHE_HEADER_SIZE + index * TRUSTCACHE_ENTRY_SIZE
        if start + TRUSTCACHE_ENTRY_SIZE > len(blob):
            break
        entries.add((blob[start:start + 20], blob[start + 20]))
    return entries


def derive_systemhook_cdhashes(blob):
    """The cdhash of every slice in a Mach-O, read from its CodeDirectory.

    A thin or fat image is handled the same way: each slice's LC_CODE_SIGNATURE
    superblob names an alternate (0x1000) CodeDirectory when it has one, and the
    digest that blob's own hashType names is the cdhash.  Returns [] when the
    file carries no signature, which is a refusal rather than a fallback.
    """
    if len(blob) < 8:
        return []
    if struct.unpack_from(">I", blob, 0)[0] in (FAT_MAGIC, FAT_MAGIC_64):
        slices = []
        count = struct.unpack_from(">I", blob, 4)[0]
        for index in range(count):
            _cpu, _sub, offset, size, _align = struct.unpack_from(
                ">iiIII", blob, 8 + index * 20)
            slices.append(blob[offset:offset + size])
    else:
        slices = [blob]

    hashes = []
    for image in slices:
        cdhash = slice_cdhash(image)
        if cdhash:
            hashes.append(cdhash)
    return hashes


def slice_cdhash(image):
    if len(image) < 32 or struct.unpack_from("<I", image, 0)[0] != MH_MAGIC_64:
        return None
    command_count = struct.unpack_from("<I", image, 16)[0]
    offset = 32
    signature = None
    for _ in range(command_count):
        if offset + 8 > len(image):
            return None
        command, size = struct.unpack_from("<II", image, offset)
        if command == LC_CODE_SIGNATURE and size >= 16:
            signature = struct.unpack_from("<II", image, offset + 8)
        if size < 8:
            return None
        offset += size
    if signature is None:
        return None
    data_offset, data_size = signature
    superblob = image[data_offset:data_offset + data_size]
    if len(superblob) < 12:
        return None
    _magic, _length, count = struct.unpack_from(">III", superblob, 0)
    cursor = 12
    primary = alternate = None
    for _ in range(count):
        if cursor + 8 > len(superblob):
            break
        blob_type, blob_offset = struct.unpack_from(">II", superblob, cursor)
        cursor += 8
        if blob_type not in (CSSLOT_CODEDIRECTORY,
                             CSSLOT_ALTERNATE_CODEDIRECTORIES):
            continue
        if blob_offset + 8 > len(superblob):
            continue
        length = struct.unpack_from(">I", superblob, blob_offset + 4)[0]
        candidate = superblob[blob_offset:blob_offset + length]
        if len(candidate) != length or len(candidate) < 38:
            continue
        hash_type = candidate[37]
        algorithm = {1: hashlib.sha1, 2: hashlib.sha256, 3: hashlib.sha256}.get(hash_type)
        if algorithm is None:
            continue
        digest = algorithm(candidate).digest()[:20]
        if blob_type == CSSLOT_ALTERNATE_CODEDIRECTORIES:
            alternate = digest
        else:
            primary = digest
    return alternate if alternate is not None else primary


def check_trustcache_covers_patch(journal, trustcache_blob, systemhook_blob=None):
    """The patched systemhook cdhashes must be in the file, the factory ones out.

    This is the guard the tower asked for, and it is deliberately not a call to
    verify-basebin-trustcache.py: that script compares the trustcache against the
    members on disk, and on the default path the members on disk are the ones
    this tool just wrote, so it would be checking the file against itself.  What
    is checked instead is the two pairs of cdhashes that change, stated as
    constants because they are the two sides of the one substitution.
    """
    entries = trustcache_entries(trustcache_blob)
    if not entries:
        raise Refused(4, "%s has no readable entries" % TRUSTCACHE_NAME)
    present = set(cdhash for cdhash, _type in entries)
    wanted = [bytes.fromhex(h) for h in PATCHED_SYSTEMHOOK_CDHASHES]
    unwanted = [bytes.fromhex(h) for h in FACTORY_SYSTEMHOOK_CDHASHES]
    if systemhook_blob is not None:
        # When the patched systemhook itself is one of the files being installed,
        # the expected cdhashes are read out of that file, not out of a constant.
        derived = derive_systemhook_cdhashes(systemhook_blob)
        if derived:
            wanted = list(derived)
    missing = [h.hex() for h in wanted if h not in present]
    stale = [h.hex() for h in unwanted if h in present]
    if missing or stale:
        raise Refused(4, "%s does not describe the patched systemhook: %d of the "
                         "patched cdhashes are missing (%s), %d factory cdhashes are "
                         "still in it (%s). Nothing was replaced."
                      % (TRUSTCACHE_NAME,
                         len(missing), " ".join(missing) or "none",
                         len(stale), " ".join(stale) or "none"))
    journal.line("%s covers the patched systemhook: %d patched cdhashes present, "
                 "%d factory cdhashes gone, %d entries"
                 % (TRUSTCACHE_NAME, len(wanted), len(unwanted), len(entries)))
    return True


def expected_trustcache_entries(factory_blob):
    """The factory trustcache with only the systemhook entries swapped.

    Returns None when the factory trustcache is not the shape this substitution
    assumes, which is a refusal, not a fallback: the whole point is that the 26
    other entries are the factory ones unchanged.
    """
    if factory_blob is None:
        return None
    if digest_of(factory_blob) != FACTORY_TRUSTCACHE[2]:
        return None
    entries = trustcache_entries(factory_blob)
    factory_keys = set((bytes.fromhex(h), 2) for h in FACTORY_SYSTEMHOOK_CDHASHES)
    if not factory_keys.issubset(entries):
        return None
    kept = entries - factory_keys
    patched_keys = set((bytes.fromhex(h), 2) for h in PATCHED_SYSTEMHOOK_CDHASHES)
    return sorted(kept | patched_keys)


def build_patched_trustcache(factory_blob, systemhook_blob):
    """Recompute the patched trustcache from the factory one.

    The set substitution of `expected_trustcache_entries`, written as a file: the
    factory's 24-byte header (version, uuid, entry count) followed by its other 26
    entries plus the two cdhashes the patched `systemhook.dylib` actually has.
    The cdhashes are derived from the file about to be installed, not read from a
    constant, so a different build cannot be paired with the pinned entries.

    Returns None when the factory trustcache is not the shape this assumes, which
    is a refusal rather than a fallback.
    """
    if factory_blob is None or len(factory_blob) < TRUSTCACHE_HEADER_SIZE:
        return None
    if digest_of(factory_blob) != FACTORY_TRUSTCACHE[2]:
        return None
    entries = trustcache_entries(factory_blob)
    factory_keys = set((bytes.fromhex(h), 2) for h in FACTORY_SYSTEMHOOK_CDHASHES)
    if not factory_keys.issubset(entries):
        return None
    derived = derive_systemhook_cdhashes(systemhook_blob)
    if not derived:
        return None
    kept = entries - factory_keys
    patched_keys = set((cdhash, 2) for cdhash in derived)
    rebuilt = sorted(kept | patched_keys)
    header = factory_blob[0:TRUSTCACHE_HEADER_SIZE - 4] \
        + struct.pack("<I", len(rebuilt))
    body = b"".join(cdhash + bytes([hash_type, 0])
                    for cdhash, hash_type in rebuilt)
    return header + body


def check_trustcache_against_factory(journal, trustcache_blob, factory_blob):
    """Compare the restored file against the factory tar's own trustcache.

    The tower's rule: do not compare the trustcache to the members on disk,
    because on the default path those members are the ones this tool just wrote.
    Compare it to what the factory tar says instead, with only the two
    `systemhook.dylib` entries substituted.
    """
    expected = expected_trustcache_entries(factory_blob)
    if expected is None:
        journal.line("%s cross-check skipped: no factory trustcache to compare "
                     "against; the pinned digest in this script is the only check"
                     % TRUSTCACHE_NAME)
        return True
    actual = sorted(trustcache_entries(trustcache_blob))
    if actual != expected:
        missing = [e[0].hex() for e in expected if e not in actual]
        extra = [e[0].hex() for e in actual if e not in expected]
        raise Refused(4, "%s does not equal the factory trustcache with only the two "
                         "systemhook entries swapped: %d missing (%s), %d unexpected "
                         "(%s). Nothing was replaced."
                      % (TRUSTCACHE_NAME, len(missing), " ".join(missing) or "none",
                         len(extra), " ".join(extra) or "none"))
    journal.line("%s equals the factory trustcache with only the two systemhook "
                 "entries swapped (%d entries)" % (TRUSTCACHE_NAME, len(expected)))
    return True


def pinned_expectation(name, manifest):
    for candidate, size, digest in manifest:
        if candidate == name:
            return size, digest
    raise KeyError(name)


def describe_state(state):
    lines = []
    if not state.jailbroken:
        return ["/var/jb/basebin does not exist, so this boot is not jailbroken yet"]
    if state.dyld_blob is None:
        lines.append("gen/dyld            missing")
    else:
        lines.append("gen/dyld            %d bytes, hooks %s, sha256 %s"
                     % (len(state.dyld_blob), list(state.dyld_tuple),
                        digest_of(state.dyld_blob)[:16]))
    for name, _size, _sha in RESTORED_FILES:
        blob = state.libraries.get(name)
        if blob is None:
            lines.append("%-19s missing" % name)
        elif name == TRUSTCACHE_NAME:
            lines.append("%-19s %d bytes, %d entries, sha256 %s"
                         % (name, len(blob), trustcache_entry_count(blob),
                            digest_of(blob)[:16]))
        else:
            lines.append("%-19s %d bytes, hooks %s, sha256 %s"
                         % (name, len(blob), list(hook_tuple(blob)),
                            digest_of(blob)[:16]))
    return lines


def read_tar_member(tar_path, name):
    """The bytes of one member, or None when the tar or the member is absent."""
    try:
        archive = tarfile.open(tar_path, "r:*")
    except (IOError, OSError, tarfile.TarError):
        return None
    try:
        for member in archive.getmembers():
            if member.name != TAR_MEMBER_PREFIX + name or not member.isfile():
                continue
            handle = archive.extractfile(member)
            if handle is None:
                return None
            return handle.read()
    except tarfile.TarError:
        return None
    finally:
        archive.close()
    return None


def load_patched_library(layout, name, tar_paths, manifest, factory_tars=()):
    """The patched bytes of one member from the first source that has them.

    Sources are tried in order and each candidate is accepted only when its size
    and SHA-256 equal the manifest entry.  A source that fails the check does
    not fall through silently: it is reported, because it means the file on the
    device is not the artifact this build was pinned against.

    `basebin.tc` is the one member no tar ships in the shape this tool needs, so
    when it is not in `saved/` it is recomputed from a factory tar's own copy;
    the recomputed bytes are then held to the same pinned digest as any other
    source.
    """
    expected_size, expected_sha = pinned_expectation(name, manifest)
    problems = []

    saved_blob = read_optional(layout.saved_file(name))
    if saved_blob is not None:
        if len(saved_blob) == expected_size and digest_of(saved_blob) == expected_sha:
            return saved_blob, layout.saved_file(name)
        problems.append("%s is %d bytes, sha256 %s"
                        % (layout.saved_file(name), len(saved_blob),
                           digest_of(saved_blob)[:16]))

    for tar_path in tar_paths:
        blob = read_tar_member(tar_path, name)
        if blob is None:
            problems.append("%s has no member %s%s" % (tar_path, TAR_MEMBER_PREFIX, name))
            continue
        if len(blob) == expected_size and digest_of(blob) == expected_sha:
            return blob, "%s:%s%s" % (tar_path, TAR_MEMBER_PREFIX, name)
        problems.append("%s:%s%s is %d bytes, sha256 %s"
                        % (tar_path, TAR_MEMBER_PREFIX, name, len(blob),
                           digest_of(blob)[:16]))

    if name == TRUSTCACHE_NAME:
        systemhook_blob = load_patched_library(
            layout, SYSTEMHOOK_NAME, tar_paths, manifest, factory_tars)
        for factory_tar_path in factory_tars:
            factory_blob = read_tar_member(factory_tar_path, TRUSTCACHE_NAME)
            if factory_blob is None:
                problems.append("%s has no member %s%s"
                                % (factory_tar_path, TAR_MEMBER_PREFIX,
                                   TRUSTCACHE_NAME))
                continue
            rebuilt = build_patched_trustcache(factory_blob, systemhook_blob[0])
            if rebuilt is None:
                problems.append("%s:%s%s is not the factory trustcache this "
                                "substitution assumes"
                                % (factory_tar_path, TAR_MEMBER_PREFIX,
                                   TRUSTCACHE_NAME))
                continue
            if len(rebuilt) == expected_size and digest_of(rebuilt) == expected_sha:
                return rebuilt, "recomputed from %s:%s%s" % (
                    factory_tar_path, TAR_MEMBER_PREFIX, TRUSTCACHE_NAME)
            problems.append("recomputed from %s:%s%s is %d bytes, sha256 %s"
                            % (factory_tar_path, TAR_MEMBER_PREFIX,
                               TRUSTCACHE_NAME, len(rebuilt),
                               digest_of(rebuilt)[:16]))

    raise Refused(4, "no source holds %s at %d bytes / sha256 %s; tried: %s"
                  % (name, expected_size, expected_sha[:16], "; ".join(problems)))


def write_staged(directory, name, blob, mode=0o755):
    """Write `blob` to a fresh file in `directory` and return the path."""
    os.makedirs(directory, exist_ok=True)
    staged = os.path.join(directory, name + ".staged-%d" % os.getpid())
    with open(staged, "wb") as handle:
        handle.write(blob)
    os.chmod(staged, mode)
    return staged


def swap_into_place(staged_path, live_path, previous_path, keep_previous):
    """Rename the staged file onto the live path, keeping the old inode alive.

    Renaming the live file aside and then renaming the new one in keeps the
    already-mapped inode of the old file reachable, which is what
    basebin_gen.m:159-166 does for the same reason.  Nothing ever opens a live
    file for writing.

    `keep_previous` keeps the first copy this tool ever parked at
    `previous_path`: later runs replace the live file again but leave that copy
    alone, so it always holds the state from before the first restore.
    """
    os.makedirs(os.path.dirname(previous_path), exist_ok=True)
    parked = os.path.exists(previous_path)
    if parked and not keep_previous:
        os.unlink(previous_path)
        parked = False
    discarded = None
    if parked:
        # Keep the first parked copy; move the current live file aside instead
        # and drop it, still by rename so no inode is written in place.
        discarded = previous_path + ".discarded-%d" % os.getpid()
        try:
            os.rename(live_path, discarded)
        except OSError as error:
            if error.errno != errno.ENOENT:
                os.unlink(staged_path)
                raise
    else:
        try:
            os.rename(live_path, previous_path)
        except OSError as error:
            if error.errno != errno.ENOENT:
                os.unlink(staged_path)
                raise
    try:
        os.rename(staged_path, live_path)
    except OSError:
        # Put the original back before reporting, so the live path is never
        # left empty.
        if discarded is not None and not os.path.exists(live_path):
            os.rename(discarded, live_path)
        elif os.path.exists(previous_path) and not os.path.exists(live_path):
            os.rename(previous_path, live_path)
        raise
    if discarded is not None:
        try:
            os.unlink(discarded)
        except OSError:
            pass
    return previous_path if not parked else None


def staging_name(hook_blob, orig_blob):
    """A rebuild artifact name that cannot be mistaken for a stale one."""
    return "%s.patched-%s-%s" % (GEN_DYLD_NAME,
                                 digest_of(hook_blob)[:8], digest_of(orig_blob)[:8])


def find_rebuilder(layout, explicit):
    candidates = []
    if explicit:
        candidates.append(explicit)
    candidates.extend([
        os.path.join(layout.jb_root, "usr", "libexec", "custombasebin",
                     "rebuild-gen-dyld.py"),
        os.path.join(layout.jb_root, "usr", "local", "bin", "rebuild-gen-dyld.py"),
        os.path.join(layout.jb_root, "usr", "bin", "rebuild-gen-dyld.py"),
    ])
    for candidate in candidates:
        if os.path.exists(candidate):
            return candidate
    return None


def find_resigner(layout):
    for candidate in (os.path.join(layout.jb_root, "usr", "local", "bin", "seccodesign"),
                      os.path.join(layout.jb_root, "usr", "bin", "seccodesign"),
                      os.path.join(layout.jb_root, "usr", "libexec", "custombasebin",
                                   "seccodesign.py")):
        if os.path.exists(candidate):
            return candidate
    return None


def verify_rebuilt(blob):
    """What the rebuilt gen/dyld must satisfy before it may replace the live one."""
    problems = []
    if hook_tuple(blob) != TARGET_TUPLE:
        problems.append("hooks are %s, expected %s"
                        % (list(hook_tuple(blob)), list(TARGET_TUPLE)))
    slot = code_signature_slot(blob)
    if slot is None:
        problems.append("no LC_CODE_SIGNATURE")
    else:
        data_offset, data_size = slot
        if data_size != SIGNATURE_DATASIZE:
            problems.append("signature slot is %d bytes, expected %d"
                            % (data_size, SIGNATURE_DATASIZE))
        if data_offset + data_size != len(blob):
            problems.append("signature ends at %d, file is %d bytes"
                            % (data_offset + data_size, len(blob)))
    return problems


def build_staged_dyld(layout, journal, python_bin, rebuilder, resigner, dry_run):
    """Run the rebuild tool and return the verified staged path."""
    hook_blob = read_file(layout.basebin_file(DYLDHOOK_NAME))
    orig_blob = read_file(layout.gen_dyld_orig)
    if hook_tuple(hook_blob) != TARGET_TUPLE:
        raise Refused(3, "%s still has hooks %s after the library step, so a rebuild "
                         "would produce another factory dyld; refusing to rebuild"
                      % (DYLDHOOK_NAME, list(hook_tuple(hook_blob))))
    if len(orig_blob) < DYLD_ORIG_MIN_SIZE:
        raise Refused(4, "%s is %d bytes, shorter than %d; it is not the system dyld"
                      % (layout.gen_dyld_orig, len(orig_blob), DYLD_ORIG_MIN_SIZE))

    staged = os.path.join(layout.staging, staging_name(hook_blob, orig_blob))
    if os.path.exists(staged):
        problems = verify_rebuilt(read_file(staged))
        if not problems:
            journal.line("reusing the rebuilt dyld at %s" % staged)
            return staged
        journal.line("discarding %s: %s" % (staged, "; ".join(problems)))
        os.unlink(staged)

    if rebuilder is None:
        raise Refused(4, "no rebuild tool found. Expected "
                         "<JB>/usr/libexec/custombasebin/rebuild-gen-dyld.py or "
                         "<JB>/usr/local/bin/rebuild-gen-dyld.py")
    if resigner is None:
        raise Refused(4, "no secreodesign found. Expected <JB>/usr/local/bin/seccodesign "
                         "or <JB>/usr/bin/seccodesign")

    command = [python_bin, rebuilder, "--apply", "--force",
               "--basebin", layout.basebin,
               "--output", staged,
               "--work-dir", layout.work,
               "--signer", resigner]
    journal.line("running %s" % " ".join(command))
    if dry_run:
        journal.line("dry run: not running the rebuild tool")
        return None
    try:
        result = subprocess.run(command, stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT, universal_newlines=True,
                                timeout=REBUILD_TIMEOUT_SECONDS)
    except subprocess.TimeoutExpired:
        raise Refused(5, "the rebuild tool did not finish within %d seconds"
                      % REBUILD_TIMEOUT_SECONDS)
    for line in (result.stdout or "").splitlines():
        journal.line("  rebuild| " + line)
    if result.returncode != 0:
        raise Refused(5, "the rebuild tool exited %d" % result.returncode)
    if not os.path.exists(staged):
        raise Refused(5, "the rebuild tool exited 0 but wrote no %s" % staged)

    problems = verify_rebuilt(read_file(staged))
    if problems:
        raise Refused(5, "the rebuilt dyld does not verify: " + "; ".join(problems))
    return staged


def restore_libraries(layout, journal, state, tar_paths, dry_run, factory_tar):
    """Replace whichever of the restored files is not the patched build.

    Every source is resolved and checked before the first write, so a failure on
    the third file cannot leave the first two already swapped in.
    """
    pending = []
    factory_tars = list(factory_tar_candidates(layout, factory_tar))
    for name, expected_size, expected_sha in RESTORED_FILES:
        if state.library_ok(name):
            journal.line("%s already matches" % name)
            continue
        blob, origin = load_patched_library(layout, name, tar_paths, RESTORED_FILES,
                                           factory_tars)
        journal.line("%s: %d bytes / %s from %s"
                     % (name, len(blob), digest_of(blob)[:16], origin))
        pending.append((name, blob))

    if not pending:
        return []

    # The trustcache describes the patched systemhook that will be on disk after
    # this run, so it is written in the same pass as the libraries.  The cdhashes
    # to expect are derived from that systemhook, which is the pending one when
    # it is being installed and the live one otherwise.  This keeps the cache
    # consistent with the files Dopamine itself would upload; it is not measured
    # to gate library loading (see the note above PATCHED_LIBRARIES).
    trustcache_blob = dict(pending).get(TRUSTCACHE_NAME)
    if trustcache_blob is None:
        trustcache_blob = read_file(layout.basebin_file(TRUSTCACHE_NAME))
    systemhook_blob = dict(pending).get(SYSTEMHOOK_NAME)
    if systemhook_blob is None:
        systemhook_blob = read_optional(layout.basebin_file(SYSTEMHOOK_NAME))
    check_trustcache_covers_patch(journal, trustcache_blob, systemhook_blob)

    # Cross-check against the factory tar, which is read-only and outside
    # /var/jb/basebin, so this cannot be the restored tree vouching for itself.
    factory_blob = None
    for candidate in factory_tar_candidates(layout, factory_tar):
        factory_blob = read_tar_member(candidate, TRUSTCACHE_NAME)
        if factory_blob is not None:
            journal.line("factory trustcache read from %s" % candidate)
            break
    else:
        journal.line("no Dopamine.app basebin.tar was readable, so the trustcache "
                     "was checked only against the pinned digest and the two "
                     "systemhook cdhash pairs")
    check_trustcache_against_factory(journal, trustcache_blob, factory_blob)

    replaced = []
    for name, blob in pending:
        expected_size, expected_sha = pinned_expectation(name, RESTORED_FILES)
        if dry_run:
            journal.line("dry run: would stage and swap %s" % name)
            replaced.append(name)
            continue
        try:
            staged = write_staged(layout.staging, name, blob)
            previous = swap_into_place(staged, layout.basebin_file(name),
                                       layout.previous_file(name), keep_previous=True)
            journal.line("%s replaced; the previous bytes are at %s"
                         % (name, previous or layout.previous_file(name)))
            replaced.append(name)
        except (IOError, OSError) as error:
            raise Refused(6, "could not replace %s: %s" % (name, error))
        if not os.path.exists(layout.saved_file(name)):
            try:
                os.makedirs(layout.saved, exist_ok=True)
                saved_staged = write_staged(layout.saved, name, blob)
                os.replace(saved_staged, layout.saved_file(name))
                journal.line("%s saved to %s for the next boot" % (name, layout.saved))
            except (IOError, OSError) as error:
                raise Refused(6, "could not save %s to %s: %s"
                              % (name, layout.saved, error))

    if not dry_run and replaced:
        for name in replaced:
            blob = read_file(layout.basebin_file(name))
            expected_size, expected_sha = pinned_expectation(name, RESTORED_FILES)
            if len(blob) != expected_size or digest_of(blob) != expected_sha:
                raise Refused(6, "%s does not hold the pinned bytes after the swap"
                              % name)
            if name == DYLDHOOK_NAME and hook_tuple(blob) != TARGET_TUPLE:
                raise Refused(6, "%s does not carry the four patched hooks after the "
                                 "swap" % name)
    return replaced


def live_dyld_swap_allowed(journal, what, staged=None):
    """True when the operator has explicitly opted into replacing the live dyld.

    Replacing the file `/usr/lib/dyld` resolves to is the operation the four
    pmap panics in build-state.md 第十二轮 §3 happened during, so every path that
    does it - a rebuild and a rollback alike - needs the same opt-in.
    """
    if os.environ.get("CUSTOMBASEBIN_UNSAFE_LIVE_DYLD_SWAP") == "1":
        return True
    journal.line("%s: REFUSED (3): replacing the file /usr/lib/dyld resolves to is "
                 "the operation the four pmap_mark_page_as_ppl_page_internal panics "
                 "in build-state.md 第十二轮 §3 happened during (at four different "
                 "addresses, alongside one initproc exited). This tool has not replaced "
                 "that path successfully, so gen/dyld is left as it is.%s To override, "
                 "set CUSTOMBASEBIN_UNSAFE_LIVE_DYLD_SWAP=1."
                 % (what, " The verified rebuild stays at %s." % staged if staged else ""))
    return False


def install_rebuilt_dyld(layout, journal, staged, dry_run):
    """Swap the verified rebuild over the live gen/dyld, keeping the old one aside.

    Refused unconditionally unless CUSTOMBASEBIN_UNSAFE_LIVE_DYLD_SWAP=1 is set
    in the environment.  Four `pmap_mark_page_as_ppl_page_internal: page still
    has mappings @pmap_data.c:1101` panics happened during replacements of the
    path `/usr/lib/dyld` resolves to (build-state.md, 第十二轮 §3), and this tool
    has not replaced that path successfully, so the default is to refuse and the
    code below stays as the mechanism, not as a supported operation.
    """
    if not live_dyld_swap_allowed(journal, "gen/dyld rebuild install", staged):
        raise Refused(3, "refusing to replace the live gen/dyld; see the line above")
    before = read_file(layout.gen_dyld)
    before_tuple = hook_tuple(before)
    journal.line("live gen/dyld before the swap: %d bytes, hooks %s"
                 % (len(before), list(before_tuple)))
    if before_tuple == TARGET_TUPLE:
        journal.line("live gen/dyld already carries the patched hooks; not swapping")
        return False
    if dry_run:
        journal.line("dry run: would move gen/dyld to gen/dyld.old and put %s in place"
                     % staged)
        return True

    # The guard the mission asks for: gen/dyld.old must end up holding the file
    # that is live right now, byte for byte, before anything else moves.
    previous = swap_into_place(staged, layout.gen_dyld, layout.gen_dyld_old,
                               keep_previous=False)
    kept = read_file(layout.gen_dyld_old)
    if len(kept) != len(before) or digest_of(kept) != digest_of(before):
        # Put the original back; the swap did not leave a usable rollback copy.
        try:
            os.rename(layout.gen_dyld, staged)
            os.rename(layout.gen_dyld_old, layout.gen_dyld)
        except OSError as error:
            raise Refused(6, "gen/dyld.old does not hold the previous bytes and the "
                             "swap could not be undone: %s" % error)
        raise Refused(3, "gen/dyld.old did not hold the previous bytes; the swap was "
                         "undone and the live dyld is unchanged")

    after = read_file(layout.gen_dyld)
    after_tuple = hook_tuple(after)
    journal.line("live gen/dyld after the swap: %d bytes, hooks %s"
                 % (len(after), list(after_tuple)))
    if after_tuple != TARGET_TUPLE:
        os.rename(layout.gen_dyld, staged)
        os.rename(layout.gen_dyld_old, layout.gen_dyld)
        raise Refused(3, "the live dyld has hooks %s after the swap; the swap was undone"
                      % list(after_tuple))
    journal.line("the running kernel still maps the previous dyld; the swapped file is "
                 "used by the next exec, and this boot's already-mapped images are "
                 "unchanged")
    journal.line("rollback without a reboot: %s --rollback --jb %s"
                 % (os.path.basename(sys.argv[0]), layout.jb_root))
    return True


def run_check(layout, journal, state, target_reached_code, libraries_only):
    """Report the four readings.  With `libraries_only`, only the restored files count.

    The default daemon restores the two dylibs and the recomputed trustcache and
    leaves `gen/dyld` at the factory hooks, which is where every boot composes
    it, so requiring `1 1 1 1` on `gen/dyld` would make the install gate fail on
    the very state it targets.  That is what `--libraries-only` is for: it
    requires the three restored files, not the live dyld.
    """
    journal.line("jailbreak root %s%s"
                 % (layout.jb_root, " (libraries only)" if libraries_only else ""))
    for line in describe_state(state):
        journal.line(line)
    if not state.jailbroken:
        journal.line("%s does not exist, so the target state cannot be shown to be "
                     "in place; a mistyped --jb reads the same way"
                     % layout.basebin)
        return target_reached_code
    libraries_ok = all(state.library_ok(name) for name, _size, _sha in RESTORED_FILES)
    if libraries_only:
        return 0 if libraries_ok else target_reached_code
    return 0 if libraries_ok and state.dyld_ok() else target_reached_code


def run_restore(layout, journal, args, tar_paths):
    state = State(layout)
    journal.line("restore run: jailbreak root %s%s"
                 % (layout.jb_root, " (dry run)" if args.dry_run else ""))
    for line in describe_state(state):
        journal.line(line)
    if not state.jailbroken:
        journal.line("nothing to do: /var/jb/basebin does not exist")
        return 0

    replaced = restore_libraries(layout, journal, state, tar_paths, args.dry_run,
                                 args.factory_tar)
    if replaced:
        journal.line("restored %d library file(s): %s"
                     % (len(replaced), ", ".join(replaced)))
    else:
        journal.line("the restored files already match the pinned patched build")

    if state.dyld_ok():
        journal.line("gen/dyld already carries hooks %s" % list(TARGET_TUPLE))
        return 0

    if not args.rebuild_dyld:
        journal.line("gen/dyld has hooks %s, not %s; the rebuild step is off by default"
                     % (list(state.dyld_tuple) if state.dyld_tuple else "no file",
                        list(TARGET_TUPLE)))
        journal.line("gen/dyld is composed at every jailbreak from the factory hook "
                     "DOBootstrapper.m:381 re-extracts, so it stays factory on every "
                     "boot; the WebKit override does not activate through this path. "
                     "This run restored systemhook.dylib and basebin.tc for the current "
                     "session. Pass --rebuild-dyld to stage a rebuild now.")
        return 0

    python_bin = args.python
    rebuilder = find_rebuilder(layout, args.rebuilder)
    resigner = find_resigner(layout)
    staged = build_staged_dyld(layout, journal, python_bin, rebuilder, resigner,
                               args.dry_run)
    if staged is None:
        return 0
    journal.line("rebuilt dyld staged at %s" % staged)

    if not args.install_rebuilt_dyld:
        journal.line("live gen/dyld left unchanged. gen/dyld stays factory on every "
                     "boot because the hook it is composed from is re-extracted by "
                     "DOBootstrapper.m:381 before basebin_gen.m:112 reads it, so this "
                     "staged rebuild does not make the override take effect; the "
                     "library and trustcache restores do, for this session. "
                     "To swap now, rerun with --install-rebuilt-dyld.")
        return 0

    install_rebuilt_dyld(layout, journal, staged, args.dry_run)
    return 0


def factory_tar_candidates(layout, explicit):
    candidates = []
    if explicit:
        candidates.append(explicit)
    bundle_root = "/var/containers/Bundle/Application"
    try:
        entries = sorted(os.listdir(bundle_root))
    except OSError:
        entries = []
    for entry in entries:
        candidate = os.path.join(bundle_root, entry, "Dopamine.app", "basebin.tar")
        if os.path.exists(candidate):
            candidates.append(candidate)
    return candidates


def run_rollback(layout, journal, args):
    """Undo this tool's writes, using only renames, without a reboot.

    Two phases, the same shape as `restore_libraries`: every one of the three
    files is resolved to a source before the first write, so a file that cannot
    be recovered refuses the whole rollback instead of leaving the tree half
    rolled back.  All three sources are held to the same pinned factory size and
    digest — the parked copy in `previous/` is not trusted just because this
    tool is the only thing that writes there — so a corrupted or foreign parked
    file refuses the rollback rather than being installed.  `--dry-run` prints
    the same lines and writes nothing.  The `gen/dyld` leg runs only after that
    gate, is gated on CUSTOMBASEBIN_UNSAFE_LIVE_DYLD_SWAP=1, and leaves
    `gen/dyld.old` in place so a second rollback still has the copy it needs.
    """
    journal.line("rollback: jailbreak root %s%s"
                 % (layout.jb_root, " (dry run)" if args.dry_run else ""))
    if not os.path.isdir(layout.basebin):
        journal.line("nothing to roll back: /var/jb/basebin does not exist")
        return 0

    # Phase 1: resolve.  No write happens until all three names have a source.
    plan = []
    unresolved = []
    factory_paths = None

    for name, _, _ in RESTORED_FILES:
        previous_path = layout.previous_file(name)
        live_path = layout.basebin_file(name)
        factory_size, factory_sha = pinned_expectation(name, FACTORY_FILES)
        if os.path.exists(previous_path):
            blob = read_file(previous_path)
            if len(blob) == factory_size and digest_of(blob) == factory_sha:
                journal.line("%s: restoring %d bytes / %s from %s"
                             % (name, len(blob), digest_of(blob)[:16], previous_path))
                plan.append((name, blob, previous_path + ".rolled-forward", live_path))
                continue
            journal.line("%s: the copy parked at %s is %d bytes / %s, not the pinned "
                         "factory %d bytes / %s, so it is not a source the rollback "
                         "will install"
                         % (name, previous_path, len(blob), digest_of(blob)[:16],
                            factory_size, factory_sha[:16]))
            unresolved.append(name)
            continue
        live_blob = read_optional(live_path)
        if live_blob is not None and len(live_blob) == factory_size \
                and digest_of(live_blob) == factory_sha:
            journal.line("%s: no copy in %s, but the live file already holds the "
                         "factory bytes, so there is nothing to restore"
                         % (name, layout.previous))
            continue
        if factory_paths is None:
            factory_paths = factory_tar_candidates(layout, args.factory_tar)
        journal.line("%s: no copy in %s" % (name, layout.previous))
        blob = None
        for tar_path in factory_paths:
            candidate = read_tar_member(tar_path, name)
            if candidate is not None and len(candidate) == factory_size \
                    and digest_of(candidate) == factory_sha:
                blob = candidate
                journal.line("%s: factory bytes from %s" % (name, tar_path))
                break
        if blob is None:
            journal.line("%s: no factory bytes found either" % name)
            unresolved.append(name)
            continue
        plan.append((name, blob, layout.previous_file(name + ".factory"), live_path))

    if unresolved:
        journal.line("rollback incomplete: %s could not be recovered from %s or from "
                     "a factory tar; nothing was replaced beyond what the log shows "
                     "above, so the scene is left as it is for inspection"
                     % (", ".join(unresolved), layout.previous))
        raise Refused(4, "rollback could not recover %d of the three files, so no "
                      "file was replaced" % len(unresolved))

    # Phase 2: write.  Every source above is verified, so a failure here is an
    # I/O failure after the decision, not a half-rollback discovered late.  Each
    # file is logged as it is replaced, so an I/O failure part-way through says
    # which of the three are already factory again.
    replaced = []
    for name, blob, previous_name, live_path in plan:
        if args.dry_run:
            journal.line("dry run: would stage and swap %s" % name)
            continue
        try:
            staged = write_staged(layout.staging, name, blob)
            parked = swap_into_place(staged, live_path, previous_name,
                                     keep_previous=False)
        except (IOError, OSError) as error:
            journal.line("%s could not be replaced: %s; replaced so far in this run: %s"
                         % (name, error, ", ".join(replaced) or "none"))
            raise
        journal.line("%s replaced; the bytes it replaced are at %s"
                     % (name, parked or previous_name))
        replaced.append(name)

    if os.path.exists(layout.gen_dyld_old):
        if live_dyld_swap_allowed(journal, "gen/dyld rollback"):
            blob = read_file(layout.gen_dyld_old)
            journal.line("gen/dyld: putting back %d bytes, hooks %s from gen/dyld.old; "
                         "gen/dyld.old itself is left in place"
                         % (len(blob), list(hook_tuple(blob))))
            if args.dry_run:
                journal.line("dry run: would copy gen/dyld.old over gen/dyld and keep "
                             "gen/dyld.old")
            else:
                staged = write_staged(layout.staging, "dyld-rollback", blob)
                swap_into_place(staged, layout.gen_dyld, layout.gen_dyld_old,
                                keep_previous=True)
    else:
        journal.line("gen/dyld: no gen/dyld.old, so gen/dyld is left as it is")

    journal.line("rollback done. Unload the job so it does not run again: "
                 "launchctl bootout system/%s" % JOB_LABEL)
    journal.line("then remove the plist from <JB>/Library/LaunchDaemons")
    state = State(layout)
    for line in describe_state(state):
        journal.line(line)
    return 0


def parse_arguments(argv):
    parser = argparse.ArgumentParser(
        description="Restore the patched basebin after a boot or a userspace reboot.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="Install and rollback steps: tools/basebin-persist/README.md")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true",
                      help="read the four files and report; change nothing")
    parser.add_argument("--libraries-only", action="store_true",
                        help="with --check, require the restored files (the two dylibs "
                             "and the recomputed trustcache) to be the pinned patched "
                             "build; gen/dyld is expected to stay at the factory hooks "
                             "on every boot")
    mode.add_argument("--rollback", action="store_true",
                      help="undo this tool's writes without rebooting")
    parser.add_argument("--jb", default="/var/jb", help="jailbreak root (default /var/jb)")
    parser.add_argument("--dry-run", action="store_true",
                        help="print every action and write nothing")
    parser.add_argument("--rebuild-dyld", action="store_true",
                        help="also rebuild gen/dyld and stage it (off by default; the "
                             "composition uses a hook this tool cannot change)")
    parser.add_argument("--install-rebuilt-dyld", action="store_true",
                        help="with --rebuild-dyld, also move the verified rebuild over "
                             "the live gen/dyld after gen/dyld.old is confirmed")
    parser.add_argument("--python", default="/var/jb/usr/bin/python3",
                        help="interpreter for the rebuild tool")
    parser.add_argument("--rebuilder", default=None,
                        help="path to rebuild-gen-dyld.py")
    parser.add_argument("--tar", action="append", default=None,
                        help="tar to take the patched libraries from; repeatable")
    parser.add_argument("--factory-tar", default=None,
                        help="factory basebin.tar, for --rollback when no previous copy exists")
    parser.add_argument("--log", default=None,
                        help="log file (default <jb>/usr/libexec/custombasebin/"
                             "restore.log, outside /var)")
    parser.add_argument("--quiet", action="store_true", help="do not echo log lines")
    return parser.parse_args(argv)


def main(argv):
    args = parse_arguments(argv)
    layout = Layout(args.jb)
    journal = Journal(args.log if args.log is not None else layout.log,
                      echo=not args.quiet)

    # A non-root run cannot tell "matches already" from "cannot read": every
    # os.access-style probe returns False and a stat of a 0700 file raises
    # EACCES.  Silently treating that as "nothing to do" would report the
    # patched state as present when it was never checked.  So a non-root run
    # that cannot write <JB>/basebin refuses instead of guessing; a non-root run
    # that can write it is a staging tree somebody owns, and proceeds.
    euid = os.geteuid()
    if euid != 0 and not args.check and not args.dry_run \
            and os.path.isdir(layout.basebin) and not os.access(layout.basebin, os.W_OK):
        journal.line("REFUSED: running as uid %d and %s is not writable, so this run "
                     "cannot restore or prove the state already matches; launchd "
                     "starts this job as root"
                     % (euid, layout.basebin))
        return 1
    journal.line("uid %d" % euid)

    tar_paths = args.tar or [
        os.path.abspath(os.path.join(layout.jb_root, os.pardir, "mobile", "Documents",
                                     "basebin.tar")),
    ]
    tar_paths = [os.path.abspath(path) for path in tar_paths]

    try:
        if args.libraries_only and not args.check:
            journal.line("--libraries-only only means something with --check")
            return 1
        if args.check:
            return run_check(layout, journal, State(layout), 3, args.libraries_only)
        if args.rollback:
            return run_rollback(layout, journal, args)
        return run_restore(layout, journal, args, tar_paths)
    except Refused as refusal:
        journal.line("REFUSED (%d): %s" % (refusal.code, refusal))
        journal.line("nothing was replaced beyond what the log shows above; the scene "
                     "is kept for inspection")
        return refusal.code
    except (IOError, OSError) as error:
        journal.line("FAILED: %s" % error)
        return 6


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
