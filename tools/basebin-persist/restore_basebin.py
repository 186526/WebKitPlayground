#!/var/jb/usr/bin/python3
"""Recover the patched basebin after every boot and every userspace reboot.

Dopamine deletes the whole `/var/jb/basebin` tree and re-extracts it from the
tar inside its own app bundle on every jailbreak (DOBootstrapper.m:340-381),
then recomposes `gen/dyld` from whatever `dyldhook_merge.*.dylib` is now on
disk (DOJailbreaker.m:434).  So the patched state does not survive a re-jailbreak
on its own.  This script puts it back, from a copy that jailbreak never touches.

What it does on each run, in this order:

  1. Read the state of the four files that matter and log it.
  2. If `dyldhook_merge.arm64e.iOS16-17.dylib` or `systemhook.dylib` is not the
     patched build, restore it from `<JB>/usr/libexec/custombasebin/saved/`, or
     from the member of `/var/mobile/Documents/basebin.tar`.  Only bytes whose
     SHA-256 equals the pinned digest are accepted.
  3. If `gen/dyld` does not carry the four `_MACHOMERGER_HOOK_` tokens as
     `1 1 1 1`, run the rebuild tool (tools/basebin-restore/rebuild-gen-dyld.py)
     and verify its output.  The rebuilt file is left in the staging directory.
     Moving it over the live `gen/dyld` needs `--install-rebuilt-dyld`.

Step 3 stops at staging by default for a reason that is written out in README.md
under "what this does not do": replacing `gen/dyld` while it is mapped is the
mechanism behind the closed paths in `build-state.md`, and no device reading
shows it is safe.  Restoring the two libraries is enough for the next jailbreak
to recompose a patched dyld by itself.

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
FACTORY_LIBRARIES = (
    (DYLDHOOK_NAME, 74352,
     "1e90c5a3840534de61afb78e07308656bb1d63ddbf05eec4383136c61aa7735f"),
    (SYSTEMHOOK_NAME, 233520,
     "6f16c545abda8b0eabfdf8b03542f90587956b825d9500df67889c98c50df432"),
)

HOOK_TOKEN_PATTERN = re.compile(rb"_MACHOMERGER_HOOK_[A-Za-z0-9_$]+")
HOOK_ORDER = (b"dlopen_from", b"isOverridablePath",
              b"isAlwaysOverridablePath", b"__fcntl")
TARGET_TUPLE = (1, 1, 1, 1)

SIGNATURE_DATASIZE = 25600
DYLD_ORIG_MIN_SIZE = 500000

LC_CODE_SIGNATURE = 0x1D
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
        for name, _size, _sha in PATCHED_LIBRARIES:
            blob = read_optional(layout.basebin_file(name)) if self.jailbroken else None
            self.libraries[name] = blob

    def dyld_ok(self):
        return self.dyld_tuple == TARGET_TUPLE

    def library_ok(self, name):
        blob = self.libraries.get(name)
        expected_size, expected_sha = pinned_expectation(name, PATCHED_LIBRARIES)
        return blob is not None and len(blob) == expected_size \
            and digest_of(blob) == expected_sha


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
    for name, _size, _sha in PATCHED_LIBRARIES:
        blob = state.libraries.get(name)
        if blob is None:
            lines.append("%-19s missing" % name)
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


def load_patched_library(layout, name, tar_paths, manifest):
    """The patched bytes of one member from the first source that has them.

    Sources are tried in order and each candidate is accepted only when its size
    and SHA-256 equal the manifest entry.  A source that fails the check does
    not fall through silently: it is reported, because it means the file on the
    device is not the artifact this build was pinned against.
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
    result = subprocess.run(command, stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT, universal_newlines=True)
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


def restore_libraries(layout, journal, state, tar_paths, dry_run):
    """Replace whichever of the two libraries is not the patched build."""
    replaced = []
    for name, expected_size, expected_sha in PATCHED_LIBRARIES:
        if state.library_ok(name):
            journal.line("%s already matches" % name)
            continue
        blob, origin = load_patched_library(layout, name, tar_paths, PATCHED_LIBRARIES)
        journal.line("%s: %d bytes / %s from %s"
                     % (name, len(blob), digest_of(blob)[:16], origin))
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
            if hook_tuple(blob) != TARGET_TUPLE or not state.library_ok(name):
                expected_size, expected_sha = pinned_expectation(name, PATCHED_LIBRARIES)
                if len(blob) != expected_size or digest_of(blob) != expected_sha:
                    raise Refused(6, "%s does not hold the pinned bytes after the swap"
                                  % name)
    return replaced


def install_rebuilt_dyld(layout, journal, staged, dry_run):
    """Swap the verified rebuild over the live gen/dyld, keeping the old one aside.

    Refused unconditionally unless CUSTOMBASEBIN_UNSAFE_LIVE_DYLD_SWAP=1 is set
    in the environment.  Every recorded attempt to put a different file at the
    path `/usr/lib/dyld` resolves to - five kernel panics in nine minutes, four
    of them `pmap_mark_page_as_ppl_page_internal: page still has mappings
    @pmap_data.c:1101` (build-state.md, 第十二轮 §3).  Nothing in this repository
    has a successful run of it, so the default is to refuse and the code below
    stays as the mechanism, not as a supported operation.
    """
    if os.environ.get("CUSTOMBASEBIN_UNSAFE_LIVE_DYLD_SWAP") != "1":
        raise Refused(3, "refusing to replace the live gen/dyld. Five kernel panics "
                         "were four `pmap_mark_page_as_ppl_page_internal: page still "
                         "has mappings @pmap_data.c:1101` plus one `initproc exited`, "
                         "all during a replacement of the file /usr/lib/dyld resolves "
                         "to (build-state.md 第十二轮 §3). This repository has no "
                         "successful run of it. gen/dyld is left as it is; the "
                         "verified rebuild stays at %s. To override anyway, set "
                         "CUSTOMBASEBIN_UNSAFE_LIVE_DYLD_SWAP=1." % staged)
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


def run_check(layout, journal, state, target_reached_code):
    journal.line("jailbreak root %s" % layout.jb_root)
    for line in describe_state(state):
        journal.line(line)
    if not state.jailbroken:
        return 0
    ok = state.dyld_ok() and all(state.library_ok(name)
                                 for name, _size, _sha in PATCHED_LIBRARIES)
    return 0 if ok else target_reached_code


def run_restore(layout, journal, args, tar_paths):
    state = State(layout)
    journal.line("restore run: jailbreak root %s%s"
                 % (layout.jb_root, " (dry run)" if args.dry_run else ""))
    for line in describe_state(state):
        journal.line(line)
    if not state.jailbroken:
        journal.line("nothing to do: /var/jb/basebin does not exist")
        return 0

    replaced = restore_libraries(layout, journal, state, tar_paths, args.dry_run)
    if replaced:
        journal.line("restored %d library file(s): %s"
                     % (len(replaced), ", ".join(replaced)))
    else:
        journal.line("both libraries already match the pinned patched build")

    if state.dyld_ok():
        journal.line("gen/dyld already carries hooks %s" % list(TARGET_TUPLE))
        return 0

    if not args.rebuild_dyld:
        journal.line("gen/dyld has hooks %s, not %s; the rebuild step is off by default"
                     % (list(state.dyld_tuple) if state.dyld_tuple else "no file",
                        list(TARGET_TUPLE)))
        journal.line("the two libraries are now the patched build, so the next jailbreak "
                     "recomposes a patched gen/dyld by itself (DOJailbreaker.m:434) and "
                     "uploads its cdhash to the DYLD trustcache. This boot keeps the "
                     "factory dyld. Pass --rebuild-dyld to rebuild now.")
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
        journal.line("live gen/dyld left unchanged. Restoring the two libraries is "
                     "enough for the next jailbreak to recompose a patched dyld "
                     "(DOJailbreaker.m:434); this boot keeps the factory dyld. "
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
    """Undo this tool's writes, using only renames, without a reboot."""
    journal.line("rollback: jailbreak root %s" % layout.jb_root)
    if not os.path.isdir(layout.basebin):
        journal.line("nothing to roll back: /var/jb/basebin does not exist")
        return 0

    restored = []

    for name, expected_size, expected_sha in PATCHED_LIBRARIES:
        previous_path = layout.previous_file(name)
        live_path = layout.basebin_file(name)
        if os.path.exists(previous_path):
            blob = read_file(previous_path)
            journal.line("%s: restoring %d bytes / %s from %s"
                         % (name, len(blob), digest_of(blob)[:16], previous_path))
            staged = write_staged(layout.staging, name, blob)
            swap_into_place(staged, live_path, previous_path + ".rolled-forward",
                            keep_previous=False)
            restored.append(name)
        else:
            journal.line("%s: no copy in %s; skipping" % (name, layout.previous))

    if not restored:
        tar_paths = factory_tar_candidates(layout, args.factory_tar)
        for name, expected_size, expected_sha in FACTORY_LIBRARIES:
            blob = None
            for tar_path in tar_paths:
                candidate = read_tar_member(tar_path, name)
                if candidate is not None and len(candidate) == expected_size \
                        and digest_of(candidate) == expected_sha:
                    blob = candidate
                    journal.line("%s: factory bytes from %s" % (name, tar_path))
                    break
            if blob is None:
                journal.line("%s: no factory bytes found; left as it is" % name)
                continue
            staged = write_staged(layout.staging, name, blob)
            swap_into_place(staged, layout.basebin_file(name),
                            layout.previous_file(name + ".factory"),
                            keep_previous=False)
            restored.append(name)

    if os.path.exists(layout.gen_dyld_old):
        blob = read_file(layout.gen_dyld_old)
        journal.line("gen/dyld: putting back %d bytes, hooks %s from gen/dyld.old"
                     % (len(blob), list(hook_tuple(blob))))
        staged = write_staged(layout.staging, "dyld-rollback", blob)
        swap_into_place(staged, layout.gen_dyld, layout.gen_dyld_old, keep_previous=False)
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
    mode.add_argument("--rollback", action="store_true",
                      help="undo this tool's writes without rebooting")
    parser.add_argument("--jb", default="/var/jb", help="jailbreak root (default /var/jb)")
    parser.add_argument("--dry-run", action="store_true",
                        help="print every action and write nothing")
    parser.add_argument("--rebuild-dyld", action="store_true",
                        help="also rebuild gen/dyld and stage it (off by default; the "
                             "next jailbreak recomposes it by itself)")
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
    parser.add_argument("--log", default=None, help="log file (default <jb>/var/log/...)")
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
        if args.check:
            return run_check(layout, journal, State(layout), 3)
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
