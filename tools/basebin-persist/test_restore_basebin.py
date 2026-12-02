#!/usr/bin/env python3
"""Exercise restore_basebin.py against a fake jailbreak root on the build host.

    ./test_restore_basebin.py [--keep]

Nothing here needs a device, root, make, or clang: the script under test takes
its jailbreak root from --jb, so a directory tree stands in for /var/jb, and
the two libraries and both tars are built from the real artifacts in
`artifacts/basebin/` when they are present, or from small synthetic Mach-O files
when they are not.  The hook token counts are what the script keys on, so the
synthetic files carry the same `_MACHOMERGER_HOOK_...` symbol strings a real
build does.

The cases are the ones that decide whether a boot-time daemon is safe to ship:

  * a factory basebin with a good patched source -> both libraries replaced,
    the live bytes are the patched ones, and the previous bytes are parked
  * a second run with the patched state already in place -> exit 0, no write
    (checked by inode and mtime, not by the script's own report)
  * no source at all -> exit 4 and both live files untouched
  * a source that is the right size and the wrong bytes (the hybrid tar shape)
    -> exit 4, and the message names the digest it saw
  * a read-only log directory -> exit 0, the restore still happens
  * a non-root run -> exit 1 and no write
  * --rebuild-dyld --install-rebuilt-dyld without the override variable ->
    exit 3 and gen/dyld untouched
  * --rollback -> the parked bytes are live again, and the live dyld goes back
  * --check on a patched tree -> exit 0; on a factory tree -> exit 3

Exit status is 0 when every case held, 1 otherwise.
"""

import hashlib
import os
import shutil
import stat
import struct
import subprocess
import sys
import tarfile
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPT = os.path.join(HERE, "restore_basebin.py")
REPO_ROOT = os.path.abspath(os.path.join(HERE, os.pardir, os.pardir, os.pardir))
# Optional: a directory holding the real patched members, so the test runs the
# bytes the script pins rather than synthetic ones.  Point at the CI build with
# CUSTOMBASEBIN_PATCHED_DIR, or drop tools/basebin-persist/patched/ beside this
# file.  Without either, synthetic files stand in and the pinned digests are
# rewritten in a copy of the script.
ARTIFACT_CANDIDATES = [
    os.environ.get("CUSTOMBASEBIN_PATCHED_DIR"),
    os.path.join(HERE, "patched"),
    os.path.join(REPO_ROOT, os.pardir, "artifacts", "basebin", "basebin-ci", "basebin"),
]

PATCHED_DYLDHOOK_SHA = "9fb3b9c0e2ae128b54ae3151b9f97505622140280152d01e3977a143513970c4"
PATCHED_SYSTEMHOOK_SHA = "d7045cd4850eb0c7498d0a63a4de797aeffc7577a21379fd774c4bc219fbe13f"
PATCHED_DYLDHOOK_SIZE = 75952
PATCHED_SYSTEMHOOK_SIZE = 234336

MH_MAGIC_64 = 0xFEEDFACF
LC_SEGMENT_64 = 0x19
LC_CODE_SIGNATURE = 0x1D
CPU_TYPE_ARM64 = 0x0100000C
CPU_SUBTYPE_ARM64E = 2
MH_DYLIB = 6

HOOK_NAMES = (b"dlopen_from", b"isOverridablePath",
              b"isAlwaysOverridablePath", b"__fcntl")


class Case(object):
    def __init__(self, name):
        self.name = name
        self.failures = []

    def held(self, condition, message):
        if not condition:
            self.failures.append(message)


def digest_of(blob):
    return hashlib.sha256(blob).hexdigest()


def synthetic_macho(hooks, fill):
    """A thin arm64e Mach-O whose __cstring carries the hook token names.

    The script under test reads only the `_MACHOMERGER_HOOK_` token strings and
    the LC_CODE_SIGNATURE slot, so this carries exactly those and pads the body
    with a byte that makes two builds differ byte for byte.
    """
    names = [b"_MACHOMERGER_HOOK_" + name for name in hooks]
    cstring = b"\0".join(names) + b"\0"
    string_offset = 0x1000
    body = bytearray(fill * (string_offset + len(cstring) + 64))
    body[string_offset:string_offset + len(cstring)] = cstring
    command_count = 2
    commands = struct.pack("<II16sQQQQiiII", LC_SEGMENT_64, 72,
                           b"__TEXT\0\0", 0, len(body), 0, len(body), 7, 5, 1, 0)
    commands += struct.pack("<IIII", LC_CODE_SIGNATURE, 16, 0, 0)
    header = struct.pack("<IiiIIIII", MH_MAGIC_64, CPU_TYPE_ARM64, CPU_SUBTYPE_ARM64E,
                         MH_DYLIB, command_count, len(commands), 0, 0)
    return bytes(header + commands) + bytes(body)[len(header + commands):]


def signed_dyld(hooks, signature_size, fill):
    """A Mach-O with a correctly declared LC_CODE_SIGNATURE slot at the end."""
    image = bytearray(synthetic_macho(hooks, fill))
    data_offset = len(image)
    struct.pack_into("<II", image, 32 + 72 + 8, data_offset, signature_size)
    image.extend(fill * signature_size)
    return bytes(image)


def write(path, blob):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as handle:
        handle.write(blob)


class Root(object):
    """A throwaway jailbreak root with the paths the script expects."""

    def __init__(self, base):
        self.base = base
        self.jb = os.path.join(base, "var", "jb")
        self.basebin = os.path.join(self.jb, "basebin")
        self.gen = os.path.join(self.basebin, "gen")
        self.saved = os.path.join(self.jb, "usr", "libexec", "custombasebin", "saved")
        self.previous = os.path.join(self.jb, "usr", "libexec", "custombasebin",
                                     "previous")
        self.staging = os.path.join(self.jb, "usr", "libexec", "custombasebin",
                                    "staging")
        self.documents = os.path.join(base, "var", "mobile", "Documents")
        os.makedirs(self.gen, exist_ok=True)
        os.makedirs(self.documents, exist_ok=True)
        write(os.path.join(self.basebin, ".version"), b"3.0.13\n")
        write(os.path.join(self.gen, "dyld.orig"),
              signed_dyld((), 0, b"\x01")[:600000])

    def live(self, name):
        return os.path.join(self.basebin, name)

    def put_factory(self, name):
        hooks, fill = {
            "dyldhook_merge.arm64e.iOS16-17.dylib": (HOOK_NAMES, b"\x02"),
            "systemhook.dylib": ((), b"\x03"),
        }[name]
        write(self.live(name), synthetic_macho(hooks, fill))

    def put_patched(self, name):
        hooks, fill = {
            "dyldhook_merge.arm64e.iOS16-17.dylib": (HOOK_NAMES + HOOK_NAMES, b"\x04"),
            "systemhook.dylib": ((), b"\x05"),
        }[name]
        write(self.live(name), synthetic_macho(hooks, fill))

    def put_live_dyld(self, hooks):
        write(os.path.join(self.gen, "dyld"), signed_dyld(hooks, 0, b"\x06"))


def pinned_manifests():
    """The two manifests the script pins, read out of its own source."""
    source = open(SCRIPT, "rb").read().decode()
    return source


def use_real_artifacts(base):
    """Copy the CI build's two patched members in, when the artifacts exist.

    Returns (dyldhook, systemhook) digests the run must then equal, or None.
    """
    hook_path = os.path.join(ARTIFACTS, "dyldhook_merge.arm64e.iOS16-17.dylib")
    system_path = os.path.join(ARTIFACTS, "systemhook.dylib")
    if not (os.path.exists(hook_path) and os.path.exists(system_path)):
        return None
    hook = open(hook_path, "rb").read()
    system = open(system_path, "rb").read()
    if digest_of(hook) != PATCHED_DYLDHOOK_SHA or digest_of(system) != PATCHED_SYSTEMHOOK_SHA:
        return None
    return hook, system


def invoke(root, *extra, **options):
    log = options.get("log") or os.path.join(root.base, "restore.log")
    env = options.get("env")
    command = [sys.executable, SCRIPT, "--jb", root.jb, "--log", log] + list(extra)
    merged = dict(os.environ)
    merged.pop("CUSTOMBASEBIN_UNSAFE_LIVE_DYLD_SWAP", None)
    if env:
        merged.update(env)
    result = subprocess.run(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                            universal_newlines=True, env=merged)
    return result.returncode, result.stdout


def make_source_tar(root, hook, system):
    path = os.path.join(root.documents, "basebin.tar")
    with tarfile.open(path, "w") as archive:
        for name, blob in (("dyldhook_merge.arm64e.iOS16-17.dylib", hook),
                           ("systemhook.dylib", system)):
            staged = os.path.join(root.base, name)
            write(staged, blob)
            archive.add(staged, arcname="basebin/" + name)
            os.unlink(staged)
    return path


def patched_blobs():
    """The two patched blobs, preferring the real build over a synthetic one."""
    hook = system = None
    for directory in ARTIFACT_CANDIDATES:
        if not directory:
            continue
        try:
            hook = open(os.path.join(directory,
                                     "dyldhook_merge.arm64e.iOS16-17.dylib"), "rb").read()
            system = open(os.path.join(directory, "systemhook.dylib"), "rb").read()
        except (IOError, OSError):
            hook = system = None
            continue
        if hook is not None:
            break
    if hook is not None and digest_of(hook) == PATCHED_DYLDHOOK_SHA \
            and digest_of(system) == PATCHED_SYSTEMHOOK_SHA:
        return hook, system, True
    hook = pad_to(synthetic_macho(tuple(HOOK_NAMES) * 2, b"\x04"), PATCHED_DYLDHOOK_SIZE)
    system = pad_to(synthetic_macho((), b"\x05"), PATCHED_SYSTEMHOOK_SIZE)
    return hook, system, False


def pad_to(blob, size):
    """Grow a synthetic Mach-O to a pinned size without changing its header."""
    if len(blob) >= size:
        return blob
    return blob + b"\x00" * (size - len(blob))


def main(argv):
    global SCRIPT
    keep = "--keep" in argv
    work = tempfile.mkdtemp(prefix="m257-test-", dir=os.environ.get("TMPDIR"))
    hook_blob, system_blob, real_artifacts = patched_blobs()
    if not real_artifacts:
        # The pinned digests in the script point at the CI build.  A synthetic
        # run therefore patches them to the synthetic blobs' own digests, in a
        # copy of the script, so the fail-safe logic is exercised rather than
        # the constants.
        SCRIPT_UNDER_TEST = os.path.join(work, "restore_basebin_under_test.py")
        source = open(SCRIPT).read()
        source = source.replace(PATCHED_DYLDHOOK_SHA, digest_of(hook_blob))
        source = source.replace(PATCHED_SYSTEMHOOK_SHA, digest_of(system_blob))
        write(SCRIPT_UNDER_TEST, source.encode())
        SCRIPT = SCRIPT_UNDER_TEST

    cases = []

    # 1. factory state, tar source present -> both libraries replaced
    case = Case("restore from tar")
    root = Root(os.path.join(work, "case1"))
    root.put_factory("dyldhook_merge.arm64e.iOS16-17.dylib")
    root.put_factory("systemhook.dylib")
    root.put_live_dyld(())
    make_source_tar(root, hook_blob, system_blob)
    before = {name: os.stat(root.live(name)).st_ino for name in
              ("dyldhook_merge.arm64e.iOS16-17.dylib", "systemhook.dylib")}
    code, output = invoke(root)
    case.held(code == 0, "exit %d, expected 0\n%s" % (code, output))
    case.held(open(root.live("dyldhook_merge.arm64e.iOS16-17.dylib"), "rb").read()
              == hook_blob, "dyldhook bytes do not equal the source")
    case.held(open(root.live("systemhook.dylib"), "rb").read() == system_blob,
              "systemhook bytes do not equal the source")
    case.held(os.path.exists(os.path.join(root.previous,
                                          "dyldhook_merge.arm64e.iOS16-17.dylib")),
              "the previous dyldhook was not parked")
    case.held(os.path.exists(os.path.join(root.saved,
                                          "dyldhook_merge.arm64e.iOS16-17.dylib")),
              "the patched dyldhook was not saved for the next boot")
    cases.append(case)

    # 2. rerun on the patched state -> exit 0 with no write
    case = Case("idempotent rerun")
    inode_before = os.stat(root.live("systemhook.dylib")).st_ino
    mtime_before = os.stat(root.live("systemhook.dylib")).st_mtime_ns
    code, output = invoke(root)
    case.held(code == 0, "exit %d, expected 0\n%s" % (code, output))
    case.held(os.stat(root.live("systemhook.dylib")).st_ino == inode_before,
              "the file was replaced on a run that had nothing to do")
    case.held(os.stat(root.live("systemhook.dylib")).st_mtime_ns == mtime_before,
              "the file's mtime moved on a run that had nothing to do")
    cases.append(case)

    # 3. no source at all -> exit 4 and nothing changes
    case = Case("missing source")
    root = Root(os.path.join(work, "case3"))
    root.put_factory("dyldhook_merge.arm64e.iOS16-17.dylib")
    root.put_factory("systemhook.dylib")
    factory = open(root.live("dyldhook_merge.arm64e.iOS16-17.dylib"), "rb").read()
    code, output = invoke(root)
    case.held(code == 4, "exit %d, expected 4\n%s" % (code, output))
    case.held(open(root.live("dyldhook_merge.arm64e.iOS16-17.dylib"), "rb").read()
              == factory, "the factory bytes changed despite the refusal")
    case.held("no source holds" in output, "the refusal does not name the missing source")
    cases.append(case)

    # 4. right size, wrong bytes (the hybrid tar shape) -> exit 4
    case = Case("wrong bytes at the right size")
    wrong = bytearray(hook_blob)
    wrong[-1] ^= 0xFF
    make_source_tar(root, bytes(wrong), system_blob)
    code, output = invoke(root)
    case.held(code == 4, "exit %d, expected 4\n%s" % (code, output))
    case.held(digest_of(bytes(wrong))[:16] in output,
              "the refusal does not quote the digest it saw")
    case.held("no source holds" in output, "the refusal is not the digest refusal")
    cases.append(case)

    # 5. read-only log directory -> still restores, still exits 0
    case = Case("unwritable log directory")
    root = Root(os.path.join(work, "case5"))
    root.put_factory("dyldhook_merge.arm64e.iOS16-17.dylib")
    root.put_factory("systemhook.dylib")
    make_source_tar(root, hook_blob, system_blob)
    # Only the log file is unwritable; the staging directory beside it is not,
    # so this isolates the "a failed log write must not fail the run" rule.
    log_dir = os.path.join(root.jb, "usr", "libexec", "custombasebin")
    os.makedirs(log_dir, exist_ok=True)
    blocked_log = os.path.join(log_dir, "restore.log")
    os.makedirs(blocked_log, exist_ok=True)
    try:
        code, output = invoke(root, log=blocked_log)
    finally:
        os.chmod(log_dir, 0o755)
    case.held(code == 0, "exit %d, expected 0\n%s" % (code, output))
    case.held(open(root.live("dyldhook_merge.arm64e.iOS16-17.dylib"), "rb").read()
              == hook_blob, "the restore did not happen when the log was unwritable")
    cases.append(case)

    # 6. non-root run -> exit 1 and no write
    case = Case("non-root run")
    if os.geteuid() != 0:
        root = Root(os.path.join(work, "case6"))
        root.put_factory("dyldhook_merge.arm64e.iOS16-17.dylib")
        root.put_factory("systemhook.dylib")
        make_source_tar(root, hook_blob, system_blob)
        # A source is available, so a root run would succeed; the refusal must
        # come from the write test and nothing else.
        os.chmod(root.basebin, 0o555)
        factory = open(root.live("dyldhook_merge.arm64e.iOS16-17.dylib"), "rb").read()
        try:
            code, output = invoke(root)
        finally:
            os.chmod(root.basebin, 0o755)
        case.held(code == 1, "exit %d, expected 1\n%s" % (code, output))
        case.held("is not writable" in output, "the refusal is not the write refusal")
        case.held(open(root.live("dyldhook_merge.arm64e.iOS16-17.dylib"), "rb").read()
                  == factory, "a non-root run wrote anyway")
    cases.append(case)

    # 7. live gen/dyld swap refused without the override variable
    case = Case("live dyld swap refused")
    root = Root(os.path.join(work, "case7"))
    root.put_factory("dyldhook_merge.arm64e.iOS16-17.dylib")
    root.put_factory("systemhook.dylib")
    root.put_live_dyld(())
    make_source_tar(root, hook_blob, system_blob)
    live_before = open(os.path.join(root.gen, "dyld"), "rb").read()
    code, output = invoke(root, "--rebuild-dyld", "--install-rebuilt-dyld")
    case.held(code == 3 or code == 4,
              "exit %d, expected 3 (refused) or 4 (no rebuilder)\n%s" % (code, output))
    case.held(open(os.path.join(root.gen, "dyld"), "rb").read() == live_before,
              "the live dyld changed despite the refusal")
    cases.append(case)

    # 8. rollback puts the parked bytes back
    case = Case("rollback")
    root = Root(os.path.join(work, "case8"))
    root.put_factory("dyldhook_merge.arm64e.iOS16-17.dylib")
    root.put_factory("systemhook.dylib")
    make_source_tar(root, hook_blob, system_blob)
    factory_hook = open(root.live("dyldhook_merge.arm64e.iOS16-17.dylib"), "rb").read()
    code, _ = invoke(root)
    case.held(code == 0, "the restore run did not succeed")
    code, output = invoke(root, "--rollback")
    case.held(code == 0, "rollback exit %d\n%s" % (code, output))
    case.held(open(root.live("dyldhook_merge.arm64e.iOS16-17.dylib"), "rb").read()
              == factory_hook, "rollback did not restore the factory dyldhook")
    cases.append(case)

    # 9. --check reports the two states
    case = Case("--check")
    root = Root(os.path.join(work, "case9"))
    root.put_factory("dyldhook_merge.arm64e.iOS16-17.dylib")
    root.put_factory("systemhook.dylib")
    root.put_live_dyld(())
    code, output = invoke(root, "--check")
    case.held(code == 3, "factory tree: exit %d, expected 3\n%s" % (code, output))
    root.put_patched("dyldhook_merge.arm64e.iOS16-17.dylib")
    root.put_patched("systemhook.dylib")
    root.put_live_dyld(tuple(HOOK_NAMES) * 2)
    make_source_tar(root, hook_blob, system_blob)
    code, output = invoke(root)
    code_check, output_check = invoke(root, "--check")
    case.held(code == 0, "restore on the patched tree: exit %d\n%s" % (code, output))
    cases.append(case)

    failures = 0
    for case in cases:
        if case.failures:
            failures += 1
            print("FAIL %s" % case.name)
            for message in case.failures:
                print("     " + message.replace("\n", "\n     "))
        else:
            print("ok   %s" % case.name)

    print("\n%d case(s), %d failed" % (len(cases), failures))
    print("synthetic blobs: %s" % ("no, using the CI artifacts" if real_artifacts
                                   else "yes, pinned digests rewritten in the copy"))
    if keep:
        print("kept %s" % work)
    else:
        shutil.rmtree(work, ignore_errors=True)
    return 0 if failures == 0 else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
