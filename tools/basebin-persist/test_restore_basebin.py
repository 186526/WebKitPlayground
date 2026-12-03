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

  * a factory basebin with a good patched source -> the three restored files
    replaced, the live bytes are the patched ones, and the previous bytes are
    parked
  * a second run with the patched state already in place -> exit 0, no write
    (checked by inode and mtime, not by the script's own report)
  * no source at all -> exit 4 and all three live files untouched
  * a source that is the right size and the wrong bytes (the hybrid tar shape)
    -> exit 4, and the message names the digest it saw
  * a read-only log directory -> exit 0, the restore still happens
  * a non-root run -> exit 1 and no write
  * --rebuild-dyld --install-rebuilt-dyld without the override variable ->
    exit 3 and gen/dyld untouched
  * --rollback -> the parked bytes are live again, and gen/dyld is only touched
    when CUSTOMBASEBIN_UNSAFE_LIVE_DYLD_SWAP=1 is set; --rollback --dry-run
    writes nothing, staging included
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
INNER_ROOT = os.path.abspath(os.path.join(HERE, os.pardir, os.pardir))
OUTER_ROOT = os.path.abspath(os.path.join(INNER_ROOT, os.pardir))
# Optional: a directory holding the real patched members, so the test runs the
# bytes the script pins rather than synthetic ones.  Point at the CI build with
# CUSTOMBASEBIN_PATCHED_DIR, or drop tools/basebin-persist/patched/ beside this
# file.  Without either, synthetic files stand in and the pinned digests are
# rewritten in a copy of the script.
ARTIFACT_CANDIDATES = [
    os.environ.get("CUSTOMBASEBIN_PATCHED_DIR"),
    os.path.join(HERE, "patched"),
    os.path.join(OUTER_ROOT, "artifacts", "basebin", "basebin-ci", "basebin"),
]

PATCHED_DYLDHOOK_SHA = "9fb3b9c0e2ae128b54ae3151b9f97505622140280152d01e3977a143513970c4"
PATCHED_SYSTEMHOOK_SHA = "d7045cd4850eb0c7498d0a63a4de797aeffc7577a21379fd774c4bc219fbe13f"
PATCHED_DYLDHOOK_SIZE = 75952
PATCHED_SYSTEMHOOK_SIZE = 234336

MH_MAGIC_64 = 0xFEEDFACF
FAT_MAGIC = 0xCAFEBABE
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
        if name == "systemhook.dylib":
            write(self.live(name), synthetic_systemhook(b"\x03"))
            return
        write(self.live(name), synthetic_macho(HOOK_NAMES, b"\x02"))

    def put_patched(self, name):
        if name == "systemhook.dylib":
            write(self.live(name), synthetic_systemhook(b"\x05"))
            return
        write(self.live(name), synthetic_macho(HOOK_NAMES, b"\x04"))

    def put_patched_all(self, hook, system, trustcache):
        """Lay down the fully patched state without going through the tool."""
        write(self.live("dyldhook_merge.arm64e.iOS16-17.dylib"), hook)
        write(self.live("systemhook.dylib"), system)
        write(self.live("basebin.tc"), trustcache)

    def put_live_dyld(self, hooks):
        write(os.path.join(self.gen, "dyld"), signed_dyld(hooks, 0, b"\x06"))


def invoke(root, *extra, **options):
    log = options.get("log") or os.path.join(root.base, "restore.log")
    env = options.get("env")
    script = options.get("script") or SCRIPT
    command = [sys.executable, script, "--jb", root.jb, "--log", log] + list(extra)
    merged = dict(os.environ)
    merged.pop("CUSTOMBASEBIN_UNSAFE_LIVE_DYLD_SWAP", None)
    if env:
        merged.update(env)
    result = subprocess.run(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                            universal_newlines=True, env=merged, timeout=120)
    return result.returncode, result.stdout


def failing_staged_wrapper(directory, call_number):
    """A launcher that fails the n-th `write_staged` the script makes.

    The failure is a real OSError raised from the same call the device would
    fail on, so the run reaches the same exit-6 path rather than a simulated
    one.  Everything else delegates to the script under test.
    """
    path = os.path.join(directory, "invoke_with_failing_write.py")
    write(path, ("""import errno
import importlib.util
import sys

spec = importlib.util.spec_from_file_location("under_test", %r)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)
real_write_staged = module.write_staged
calls = [0]


def flaky_write_staged(staging, name, blob, mode=0o755):
    calls[0] += 1
    if calls[0] == %d:
        raise OSError(errno.ENOSPC,
                      "No space left on device (injected on the %d staged write)")
    return real_write_staged(staging, name, blob, mode)


module.write_staged = flaky_write_staged
sys.exit(module.main(sys.argv[1:]))
""" % (SCRIPT, call_number, call_number)).encode())
    return path


def make_source_tar(root, hook, system, trustcache):
    path = os.path.join(root.documents, "basebin.tar")
    with tarfile.open(path, "w") as archive:
        for name, blob in (("dyldhook_merge.arm64e.iOS16-17.dylib", hook),
                           ("systemhook.dylib", system),
                           ("basebin.tc", trustcache)):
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
    hook = pad_to(synthetic_macho(HOOK_NAMES, b"\x04"), PATCHED_DYLDHOOK_SIZE)
    system = pad_to(synthetic_systemhook(b"\x05"), PATCHED_SYSTEMHOOK_SIZE)
    return hook, system, False


def signed_macho(fill, cdhash_seed):
    """A thin arm64e Mach-O with a CodeDirectory whose digest is deterministic.

    `restore_basebin.py` derives a slice's cdhash from that blob, so a fixture
    that has to be named by a trustcache entry must carry one.
    """
    code_directory = bytearray(600)
    struct.pack_into(">II", code_directory, 0, 0xFADE0C02, len(code_directory))
    code_directory[37] = 2  # hashType sha256
    code_directory[100:100 + 32] = hashlib.sha256(cdhash_seed).digest()
    superblob_length = 12 + 8 + len(code_directory)
    superblob = struct.pack(">III", 0xFADE0CC0, superblob_length, 1)
    superblob += struct.pack(">II", 0, 20)
    superblob += bytes(code_directory)
    image = bytearray(synthetic_macho((), fill))
    data_offset = len(image)
    struct.pack_into("<II", image, 32 + 72 + 8, data_offset, len(superblob))
    image.extend(superblob)
    return bytes(image)


def fat_macho(slices):
    """A fat container holding the given thin images, aligned to 0x1000."""
    header_size = 8 + 20 * len(slices)
    offsets = []
    cursor = (header_size + 0xFFF) & ~0xFFF
    for image in slices:
        offsets.append(cursor)
        cursor += (len(image) + 0xFFF) & ~0xFFF
    header = struct.pack(">II", FAT_MAGIC, len(slices))
    for image, offset in zip(slices, offsets):
        header += struct.pack(">iiIII", CPU_TYPE_ARM64, CPU_SUBTYPE_ARM64E,
                              offset, len(image), 12)
    blob = bytearray(cursor)
    blob[0:len(header)] = header
    for image, offset in zip(slices, offsets):
        blob[offset:offset + len(image)] = image
    return bytes(blob)


def synthetic_systemhook(fill):
    """A fat dylib with two signed slices, like the real systemhook.dylib."""
    return fat_macho([signed_macho(fill, b"systemhook-%s-arm64" % fill),
                      signed_macho(fill, b"systemhook-%s-arm64e" % fill)])


def build_trustcache(entries):
    """A version-1 trustcache: 24-byte header, then 22-byte entries, sorted."""
    body = b"".join(cdhash + bytes([hash_type, 0]) for cdhash, hash_type in sorted(entries))
    return struct.pack("<I", 1) + b"F" * 16 + struct.pack("<I", len(entries)) + body


def trustcache_pair(factory_image, patched_image):
    """A factory trustcache and the same file with the systemhook entries swapped.

    `factory_image` and `patched_image` are the `systemhook.dylib` blobs each
    side names, so a run against the real CI artifacts gets a trustcache that
    describes those artifacts' own cdhashes rather than synthetic ones.  The 26
    other entries are derived from a seed so they are stable across runs, and
    28 entries is what the real file carries.
    """
    import importlib.util
    spec = importlib.util.spec_from_file_location("under_test", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    others = [(hashlib.sha256(b"other-%d" % i).digest()[:20], 2) for i in range(26)]
    factory_system = [(h, 2) for h in module.derive_systemhook_cdhashes(factory_image)]
    patched_system = [(h, 2) for h in module.derive_systemhook_cdhashes(patched_image)]
    factory_tc = build_trustcache(others + factory_system)
    patched_tc = build_trustcache(others + patched_system)
    return (factory_tc, patched_tc,
            [h.hex() for h, _t in factory_system],
            [h.hex() for h, _t in patched_system])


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
    (factory_tc, patched_tc,
     factory_system_hashes, patched_system_hashes) = trustcache_pair(
        synthetic_systemhook(b"\x03"), system_blob)
    # The trustcache this repository ships in the CI tar is the one that names
    # 16 members the device does not have, so neither run can use it: both use
    # the recomputed 28-entry file this fixture builds.  Its digests, and the
    # four cdhash constants, are therefore always rewritten in a copy of the
    # script.  The two library digests are rewritten only for a synthetic run;
    # against the real artifacts they already equal the pinned values.
    SCRIPT_UNDER_TEST = os.path.join(work, "restore_basebin_under_test.py")
    source = open(SCRIPT).read()
    source = source.replace(PATCHED_DYLDHOOK_SHA, digest_of(hook_blob))
    source = source.replace(PATCHED_SYSTEMHOOK_SHA, digest_of(system_blob))
    source = source.replace(
        "2ff0e674cf4e4a874006273528dd3659abfe004b17e2af3ab83f71263a46ba96",
        digest_of(patched_tc))
    source = source.replace(
        "12bdb75e696230aa89c941a1e045158341582fb904f27831f42acb8a59878739",
        digest_of(factory_tc))
    # The rollback's factory-tar fallback accepts only members whose size and
    # digest equal the pinned factory values.  Root.put_factory writes synthetic
    # factory blobs, so those two digests and their two sizes are rewritten as
    # well, from the same deterministic fills every root uses; without the sizes
    # the size gate would reject both dylibs before the dry-run guard is reached.
    source = source.replace(
        "1e90c5a3840534de61afb78e07308656bb1d63ddbf05eec4383136c61aa7735f",
        digest_of(synthetic_macho(HOOK_NAMES, b"\x02")))
    source = source.replace(
        "6f16c545abda8b0eabfdf8b03542f90587956b825d9500df67889c98c50df432",
        digest_of(synthetic_systemhook(b"\x03")))
    source = source.replace("74352,", "%d," % len(synthetic_macho(HOOK_NAMES, b"\x02")))
    source = source.replace("233520,", "%d," % len(synthetic_systemhook(b"\x03")))
    # Replace through placeholders: the factory and patched hashes may
    # overlap in ordering, and a direct replace can rewrite a value twice.
    constants = ("14d05a3f395a5f28d69a2f61e02a9042fe7d5750",
                 "d468b1fb963f87126eaa4251e3149ebbf274b601",
                 "d3c4e949ddb149072bfef1d225eabbd4caab28e7",
                 "dd3f99c4a4ba13daf631e1f2fd1acd0a84883c35")
    replacements = patched_system_hashes + factory_system_hashes
    for index, old in enumerate(constants):
        source = source.replace(old, "PLACEHOLDER_%d" % index)
    for index, new in enumerate(replacements):
        source = source.replace("PLACEHOLDER_%d" % index, new)
    write(SCRIPT_UNDER_TEST, source.encode())
    SCRIPT = SCRIPT_UNDER_TEST

    cases = []

    # 1. factory state, tar source present -> the three restored files replaced
    case = Case("restore from tar")
    root = Root(os.path.join(work, "case1"))
    root.put_factory("dyldhook_merge.arm64e.iOS16-17.dylib")
    root.put_factory("systemhook.dylib")
    root.put_live_dyld(())
    make_source_tar(root, hook_blob, system_blob, patched_tc)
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
    make_source_tar(root, bytes(wrong), system_blob, patched_tc)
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
    make_source_tar(root, hook_blob, system_blob, patched_tc)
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
        make_source_tar(root, hook_blob, system_blob, patched_tc)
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
    make_source_tar(root, hook_blob, system_blob, patched_tc)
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
    write(root.live("basebin.tc"), factory_tc)
    make_source_tar(root, hook_blob, system_blob, patched_tc)
    factory_hook = open(root.live("dyldhook_merge.arm64e.iOS16-17.dylib"), "rb").read()
    factory_tc_before = open(root.live("basebin.tc"), "rb").read()
    code, _ = invoke(root)
    case.held(code == 0, "the restore run did not succeed")
    case.held(open(root.live("basebin.tc"), "rb").read() == patched_tc,
              "the restore did not write the patched trustcache")
    code, output = invoke(root, "--rollback")
    case.held(code == 0, "rollback exit %d\n%s" % (code, output))
    case.held(open(root.live("dyldhook_merge.arm64e.iOS16-17.dylib"), "rb").read()
              == factory_hook, "rollback did not restore the factory dyldhook")
    case.held(open(root.live("basebin.tc"), "rb").read() == factory_tc_before,
              "rollback did not restore the parked trustcache")
    cases.append(case)

    # 8a. --rollback --dry-run writes nothing (P2-1)
    case = Case("rollback --dry-run")
    root = Root(os.path.join(work, "case8a"))
    root.put_factory("dyldhook_merge.arm64e.iOS16-17.dylib")
    root.put_factory("systemhook.dylib")
    write(root.live("basebin.tc"), factory_tc)
    make_source_tar(root, hook_blob, system_blob, patched_tc)
    code, _ = invoke(root)
    patched_live = open(root.live("dyldhook_merge.arm64e.iOS16-17.dylib"), "rb").read()
    inode_before = os.stat(root.live("dyldhook_merge.arm64e.iOS16-17.dylib")).st_ino
    staging_before = sorted(os.listdir(root.staging)) if os.path.isdir(root.staging) else []
    code, output = invoke(root, "--rollback", "--dry-run")
    case.held(code == 0, "exit %d\n%s" % (code, output))
    case.held("dry run" in output, "the output does not say it was a dry run")
    case.held(open(root.live("dyldhook_merge.arm64e.iOS16-17.dylib"), "rb").read()
              == patched_live, "a dry-run rollback wrote the live library")
    case.held(os.stat(root.live("dyldhook_merge.arm64e.iOS16-17.dylib")).st_ino
              == inode_before, "a dry-run rollback replaced the live inode")
    staging_after = sorted(os.listdir(root.staging)) if os.path.isdir(root.staging) else []
    case.held(staging_after == staging_before,
              "a dry-run rollback wrote into staging: %r -> %r"
              % (staging_before, staging_after))
    cases.append(case)

    # 8c. --rollback --dry-run on the factory-tar fallback leg: no parked copy,
    #     so the rollback falls back to the tar, and that leg must be dry too.
    case = Case("rollback --dry-run from the factory tar")
    root = Root(os.path.join(work, "case8c"))
    factory_tar = os.path.join(root.documents, "factory.tar")
    with tarfile.open(factory_tar, "w") as archive:
        for name, blob in (("dyldhook_merge.arm64e.iOS16-17.dylib",
                            synthetic_macho(HOOK_NAMES, b"\x02")),
                           ("systemhook.dylib", synthetic_systemhook(b"\x03")),
                           ("basebin.tc", factory_tc)):
            staged = os.path.join(root.base, name)
            write(staged, blob)
            archive.add(staged, arcname="basebin/" + name)
            os.unlink(staged)
    # A fully patched tree with no parked copy is the state the fallback exists
    # for; with the tree already factory there would be nothing to restore.
    root.put_patched_all(hook_blob, system_blob, patched_tc)
    os.makedirs(root.staging, exist_ok=True)
    write(os.path.join(root.staging, "unrelated-mark"), b"keep me")
    live_before = {name: digest_of(open(root.live(name), "rb").read())
                   for name in ("dyldhook_merge.arm64e.iOS16-17.dylib",
                                "systemhook.dylib", "basebin.tc")}
    staging_before = sorted(os.listdir(root.staging))
    code, output = invoke(root, "--rollback", "--dry-run", "--factory-tar", factory_tar)
    case.held(code == 0, "exit %d\n%s" % (code, output))
    case.held("factory bytes from %s" % factory_tar in output,
              "the rollback did not reach the factory-tar fallback\n%s" % output)
    # All three members must reach the fallback; the two dylibs are the leg the
    # size-and-digest gate would reject first if the fixture drifted.
    case.held(output.count("factory bytes from %s" % factory_tar) == 3,
              "only %d of the three members reached the fallback\n%s"
              % (output.count("factory bytes from %s" % factory_tar), output))
    case.held("no factory bytes found" not in output,
              "a member was rejected before the fallback\n%s" % output)
    for name, digest in live_before.items():
        case.held(digest_of(open(root.live(name), "rb").read()) == digest,
                  "a dry-run fallback rollback wrote %s" % name)
    staging_after = sorted(os.listdir(root.staging))
    case.held(staging_after == staging_before,
              "a dry-run fallback rollback wrote into staging: %r -> %r"
              % (staging_before, staging_after))
    case.held(not os.path.exists(os.path.join(root.previous,
                                              "dyldhook_merge.arm64e.iOS16-17.dylib")),
              "a dry-run fallback rollback parked a copy")
    cases.append(case)

    # 8b. rollback does not touch gen/dyld without the override, and keeps
    #     gen/dyld.old (P1-2).  The stale dyld.old is the shape build-state.md
    #     records the device reaching.
    case = Case("rollback leaves the live dyld alone")
    root = Root(os.path.join(work, "case8b"))
    root.put_factory("dyldhook_merge.arm64e.iOS16-17.dylib")
    root.put_factory("systemhook.dylib")
    write(root.live("basebin.tc"), factory_tc)
    root.put_live_dyld(())
    make_source_tar(root, hook_blob, system_blob, patched_tc)
    code, _ = invoke(root)
    stale_old = signed_dyld(HOOK_NAMES, 0, b"\x77")
    write(os.path.join(root.gen, "dyld.old"), stale_old)
    live_before = open(os.path.join(root.gen, "dyld"), "rb").read()
    live_sha_before = digest_of(live_before)
    code, output = invoke(root, "--rollback")
    case.held(code == 0, "exit %d\n%s" % (code, output))
    case.held("REFUSED" in output,
              "the rollback does not say the gen/dyld leg was refused\n%s" % output)
    case.held(digest_of(open(os.path.join(root.gen, "dyld"), "rb").read())
              == live_sha_before, "the live gen/dyld changed without the override")
    case.held(os.path.exists(os.path.join(root.gen, "dyld.old")),
              "gen/dyld.old was consumed")

    # With the override the swap happens, and gen/dyld.old survives it.
    code, output = invoke(root, "--rollback",
                          env={"CUSTOMBASEBIN_UNSAFE_LIVE_DYLD_SWAP": "1"})
    case.held(code == 0, "override run exit %d\n%s" % (code, output))
    case.held(digest_of(open(os.path.join(root.gen, "dyld"), "rb").read())
              == digest_of(stale_old), "the override run did not install dyld.old")
    case.held(os.path.exists(os.path.join(root.gen, "dyld.old")),
              "the override run consumed gen/dyld.old")
    case.held(digest_of(open(os.path.join(root.gen, "dyld.old"), "rb").read())
              == digest_of(stale_old), "gen/dyld.old lost its bytes in the override run")
    cases.append(case)

    # 9. --check reports the two states, and --libraries-only passes on the
    #    default library-only path while requiring gen/dyld still fails there
    case = Case("--check")
    root = Root(os.path.join(work, "case9"))
    root.put_factory("dyldhook_merge.arm64e.iOS16-17.dylib")
    root.put_factory("systemhook.dylib")
    root.put_live_dyld(())
    code, output = invoke(root, "--check")
    case.held(code == 3, "factory tree: exit %d, expected 3\n%s" % (code, output))
    code, output = invoke(root, "--check", "--libraries-only")
    case.held(code == 3,
              "factory tree, --libraries-only: exit %d, expected 3\n%s" % (code, output))

    # The default path: patched libraries, factory gen/dyld.  This is the very
    # state the install gate has to accept, and the one P1-1 was about.
    root.put_patched_all(hook_blob, system_blob, patched_tc)
    root.put_live_dyld(())
    make_source_tar(root, hook_blob, system_blob, patched_tc)
    code, output = invoke(root)
    case.held(code == 0, "default restore: exit %d\n%s" % (code, output))
    code, output = invoke(root, "--check", "--libraries-only")
    case.held(code == 0,
              "default path, --check --libraries-only: exit %d, expected 0\n%s"
              % (code, output))
    code, output = invoke(root, "--check")
    case.held(code == 3,
              "default path, plain --check: exit %d, expected 3 (gen/dyld is factory)"
              "\n%s" % (code, output))

    # Now the fully patched tree, hooks 1 1 1 1 everywhere.
    root.put_live_dyld(HOOK_NAMES)
    code, output = invoke(root, "--check")
    case.held(code == 0, "patched tree, --check: exit %d, expected 0\n%s" % (code, output))
    cases.append(case)

    # 10. no tar ships the patched trustcache, so it is recomputed from the
    #     factory tar's own copy and held to the pinned digest.  The source tar
    #     below carries only the two dylibs, which is the shape the tower
    #     required: the tc is never read out of a tar that ships it.
    case = Case("trustcache recomputed from the factory tar")
    root = Root(os.path.join(work, "case10"))
    root.put_factory("dyldhook_merge.arm64e.iOS16-17.dylib")
    root.put_factory("systemhook.dylib")
    root.put_live_dyld(())
    source = os.path.join(root.documents, "basebin.tar")
    with tarfile.open(source, "w") as archive:
        for name, blob in (("dyldhook_merge.arm64e.iOS16-17.dylib", hook_blob),
                           ("systemhook.dylib", system_blob)):
            staged = os.path.join(root.base, name)
            write(staged, blob)
            archive.add(staged, arcname="basebin/" + name)
            os.unlink(staged)
    factory_tar = os.path.join(root.documents, "factory.tar")
    with tarfile.open(factory_tar, "w") as archive:
        staged = os.path.join(root.base, "factory-basebin.tc")
        write(staged, factory_tc)
        archive.add(staged, arcname="basebin/basebin.tc")
        os.unlink(staged)
    code, output = invoke(root, "--factory-tar", factory_tar)
    case.held(code == 0, "exit %d, expected 0\n%s" % (code, output))
    case.held("recomputed from %s:basebin/basebin.tc" % factory_tar in output,
              "the trustcache was not reported as recomputed\n%s" % output)
    case.held(open(root.live("basebin.tc"), "rb").read() == patched_tc,
              "the restored trustcache is not the pinned recomputed file")
    case.held(os.path.exists(os.path.join(root.saved, "basebin.tc")),
              "the recomputed trustcache was not saved for the next boot")
    # A factory tar whose tc does not produce the pinned digest must be refused
    # rather than written: a stale or wrong factory tar cannot half-install.
    # The uuid byte is used because the entry flags byte is normalised to 0 by
    # the rebuild and would not change the output.
    wrong_source = os.path.join(root.documents, "wrong-factory.tar")
    with tarfile.open(wrong_source, "w") as archive:
        staged = os.path.join(root.base, "wrong.tc")
        tampered = bytearray(factory_tc)
        tampered[5] ^= 0xFF
        write(staged, bytes(tampered))
        archive.add(staged, arcname="basebin/basebin.tc")
        os.unlink(staged)
    root2 = Root(os.path.join(work, "case10b"))
    root2.put_factory("dyldhook_merge.arm64e.iOS16-17.dylib")
    root2.put_factory("systemhook.dylib")
    root2.put_live_dyld(())
    wrong_tar = os.path.join(root2.documents, "basebin.tar")
    with tarfile.open(wrong_tar, "w") as archive:
        for name, blob in (("dyldhook_merge.arm64e.iOS16-17.dylib", hook_blob),
                           ("systemhook.dylib", system_blob)):
            staged = os.path.join(root2.base, name)
            write(staged, blob)
            archive.add(staged, arcname="basebin/" + name)
            os.unlink(staged)
    wrong_factory = os.path.join(root2.documents, "wrong-factory.tar")
    with tarfile.open(wrong_factory, "w") as archive:
        staged = os.path.join(root2.base, "wrong.tc")
        tampered = bytearray(factory_tc)
        tampered[5] ^= 0xFF
        write(staged, bytes(tampered))
        archive.add(staged, arcname="basebin/basebin.tc")
        os.unlink(staged)
    factory_systemhook = open(root2.live("systemhook.dylib"), "rb").read()
    code, output = invoke(root2, "--factory-tar", wrong_factory)
    case.held(code == 4, "wrong factory tar: exit %d, expected 4\n%s" % (code, output))
    case.held(open(root2.live("systemhook.dylib"), "rb").read() == factory_systemhook,
              "a file was replaced despite the trustcache refusal")
    case.held(not os.path.exists(os.path.join(root2.previous, "systemhook.dylib")),
              "a previous copy was parked despite the trustcache refusal")
    cases.append(case)

    # 11. a rollback from a partially filled previous/: the shape a restore
    #     that failed on its later files leaves.  The files with no parked copy
    #     must come from the factory tar one by one; the run must not print
    #     "rollback done" for a rollback that left part of the tree patched.
    case = Case("rollback completes a partial previous/ from the factory tar")
    root = Root(os.path.join(work, "case11"))
    root.put_factory("dyldhook_merge.arm64e.iOS16-17.dylib")
    root.put_factory("systemhook.dylib")
    root.put_live_dyld(())
    os.makedirs(root.previous, exist_ok=True)
    write(os.path.join(root.previous, "systemhook.dylib"),
          open(root.live("systemhook.dylib"), "rb").read())
    factory_tar = os.path.join(root.documents, "partial-factory.tar")
    with tarfile.open(factory_tar, "w") as archive:
        for name in ("dyldhook_merge.arm64e.iOS16-17.dylib", "systemhook.dylib",
                     "basebin.tc"):
            staged = os.path.join(root.base, name)
            write(staged, factory_tc if name == "basebin.tc"
                  else open(root.live(name), "rb").read())
            archive.add(staged, arcname="basebin/" + name)
            os.unlink(staged)
    root.put_patched_all(hook_blob, system_blob, patched_tc)
    code, output = invoke(root, "--rollback", "--factory-tar", factory_tar)
    case.held(code == 0, "exit %d, expected 0\n%s" % (code, output))
    case.held(open(root.live("dyldhook_merge.arm64e.iOS16-17.dylib"), "rb").read()
              == synthetic_macho(HOOK_NAMES, b"\x02"),
              "the dyldhook was not rolled back from the factory tar")
    case.held(open(root.live("basebin.tc"), "rb").read() == factory_tc,
              "the trustcache was not rolled back from the factory tar")
    case.held("no factory bytes found either" not in output,
              "a parked-or-tar member was reported as unrecoverable\n%s" % output)
    cases.append(case)

    # 11b. when neither previous/ nor a factory tar can supply a member, the
    #      run must say which one and exit non-zero, not print "rollback done".
    case = Case("rollback refuses to call a partial rollback done")
    root = Root(os.path.join(work, "case11b"))
    root.put_factory("dyldhook_merge.arm64e.iOS16-17.dylib")
    root.put_factory("systemhook.dylib")
    root.put_live_dyld(())
    os.makedirs(root.previous, exist_ok=True)
    write(os.path.join(root.previous, "systemhook.dylib"),
          open(root.live("systemhook.dylib"), "rb").read())
    root.put_patched_all(hook_blob, system_blob, patched_tc)
    code, output = invoke(root, "--rollback")
    case.held(code == 4, "exit %d, expected 4\n%s" % (code, output))
    case.held("rollback done" not in output,
              "a partial rollback printed the success line\n%s" % output)
    case.held("dyldhook_merge.arm64e.iOS16-17.dylib" in output
              and "basebin.tc" in output,
              "the refusal does not name the files it could not recover\n%s" % output)
    cases.append(case)

    # 11c. resolve-then-write: when one of the three cannot be recovered, no
    #      file may be replaced, and the gated gen/dyld leg must not run either.
    #      This is the reviewer's repro: previous/ parks two libraries, the live
    #      basebin.tc is the patched one, and no tar is supplied.
    case = Case("rollback writes nothing when one file cannot be recovered")
    root = Root(os.path.join(work, "case11c"))
    root.put_factory("dyldhook_merge.arm64e.iOS16-17.dylib")
    root.put_factory("systemhook.dylib")
    root.put_live_dyld(())
    make_source_tar(root, hook_blob, system_blob, patched_tc)
    code, _ = invoke(root)
    case.held(code == 0, "the restore run did not succeed")
    stale_old = signed_dyld(HOOK_NAMES, 0, b"\x77")
    write(os.path.join(root.gen, "dyld.old"), stale_old)
    live_before = {name: digest_of(open(root.live(name), "rb").read())
                   for name in ("dyldhook_merge.arm64e.iOS16-17.dylib",
                                "systemhook.dylib", "basebin.tc")}
    gen_before = digest_of(open(os.path.join(root.gen, "dyld"), "rb").read())
    code, output = invoke(root, "--rollback",
                          env={"CUSTOMBASEBIN_UNSAFE_LIVE_DYLD_SWAP": "1"})
    case.held(code == 4, "exit %d, expected 4\n%s" % (code, output))
    for name, digest in live_before.items():
        case.held(digest_of(open(root.live(name), "rb").read()) == digest,
                  "%s was replaced before the rollback knew it could finish" % name)
    case.held(digest_of(open(os.path.join(root.gen, "dyld"), "rb").read()) == gen_before,
              "the gated gen/dyld leg ran before the rollback knew it could finish")
    case.held("rollback done" not in output,
              "a refused rollback printed the success line\n%s" % output)
    cases.append(case)

    # 11d. the "already factory bytes" line: nothing parked, every live file
    #      already at its factory value, so the run must exit 0 and write
    #      nothing at all (not even a staging file).
    case = Case("rollback is a no-op when every file already holds factory bytes")
    root = Root(os.path.join(work, "case11d"))
    root.put_factory("dyldhook_merge.arm64e.iOS16-17.dylib")
    root.put_factory("systemhook.dylib")
    write(root.live("basebin.tc"), factory_tc)
    os.makedirs(root.staging, exist_ok=True)
    live_before = {name: digest_of(open(root.live(name), "rb").read())
                   for name in ("dyldhook_merge.arm64e.iOS16-17.dylib",
                                "systemhook.dylib", "basebin.tc")}
    staging_before = sorted(os.listdir(root.staging))
    code, output = invoke(root, "--rollback")
    case.held(code == 0, "exit %d, expected 0\n%s" % (code, output))
    case.held(output.count("already holds the factory bytes") == 3,
              "the run did not take the already-factory path for all three\n%s" % output)
    for name, digest in live_before.items():
        case.held(digest_of(open(root.live(name), "rb").read()) == digest,
                  "%s changed on a no-op rollback" % name)
    case.held(sorted(os.listdir(root.staging)) == staging_before,
              "a no-op rollback wrote into staging")
    cases.append(case)

    # 11e. a damaged parked copy must not be installed.  This is the reviewer's
    #      repro: that one previous/ file has the factory size but the wrong
    #      bytes, and the digest is what tells a real build from a hybrid tar.
    #      The other two parked copies are the right bytes, so the damaged one
    #      is the only reason this run may refuse.
    case = Case("rollback refuses a parked copy that is not the factory bytes")
    root = Root(os.path.join(work, "case11e"))
    root.put_factory("dyldhook_merge.arm64e.iOS16-17.dylib")
    root.put_factory("systemhook.dylib")
    os.makedirs(root.previous, exist_ok=True)
    factory_hook = open(root.live("dyldhook_merge.arm64e.iOS16-17.dylib"), "rb").read()
    factory_system = open(root.live("systemhook.dylib"), "rb").read()
    write(os.path.join(root.previous, "dyldhook_merge.arm64e.iOS16-17.dylib"),
          pad_to(synthetic_macho(HOOK_NAMES, b"\x09"), len(factory_hook)))
    write(os.path.join(root.previous, "systemhook.dylib"), factory_system)
    write(os.path.join(root.previous, "basebin.tc"), factory_tc)
    root.put_patched_all(hook_blob, system_blob, patched_tc)
    live_before = {name: digest_of(open(root.live(name), "rb").read())
                   for name in ("dyldhook_merge.arm64e.iOS16-17.dylib",
                                "systemhook.dylib", "basebin.tc")}
    code, output = invoke(root, "--rollback")
    case.held(code == 4, "exit %d, expected 4\n%s" % (code, output))
    case.held("is not a source the rollback will install" in output,
              "the refusal does not say the parked copy was rejected\n%s" % output)
    case.held("rollback could not recover 1 of the three files" in output,
              "the two healthy parked copies were refused along with the damaged one\n%s"
              % output)
    case.held("rollback done" not in output,
              "a refused rollback printed the success line\n%s" % output)
    for name, digest in live_before.items():
        case.held(digest_of(open(root.live(name), "rb").read()) == digest,
                  "%s was replaced from a parked copy that did not match" % name)
    cases.append(case)

    # 11f. an I/O failure part-way through Phase 2 must say which files were
    #      already replaced.  The second staged write is the one that fails, so
    #      the log has to show the first file replaced and the other two still
    #      patched, which is the scene the runbook asks the operator to repair.
    case = Case("a failed rollback names the files it already replaced")
    root = Root(os.path.join(work, "case11f"))
    root.put_factory("dyldhook_merge.arm64e.iOS16-17.dylib")
    root.put_factory("systemhook.dylib")
    write(root.live("basebin.tc"), factory_tc)
    make_source_tar(root, hook_blob, system_blob, patched_tc)
    factory_hook = open(root.live("dyldhook_merge.arm64e.iOS16-17.dylib"), "rb").read()
    code, _ = invoke(root)
    case.held(code == 0, "the restore run did not succeed")
    wrapper = failing_staged_wrapper(work, 2)
    code, output = invoke(root, "--rollback", script=wrapper)
    case.held(code == 6, "exit %d, expected 6\n%s" % (code, output))
    case.held("No space left on device" in output,
              "the output does not carry the I/O error\n%s" % output)
    case.held(output.count("replaced; the bytes it replaced are at") == 1,
              "the run did not log exactly the one file it replaced\n%s" % output)
    case.held("dyldhook_merge.arm64e.iOS16-17.dylib replaced; the bytes it replaced"
              in output,
              "the replaced file is not the one Phase 2 wrote first\n%s" % output)
    case.held("replaced so far in this run: dyldhook_merge.arm64e.iOS16-17.dylib"
              in output,
              "the failure line does not list what was already replaced\n%s" % output)
    case.held(open(root.live("dyldhook_merge.arm64e.iOS16-17.dylib"), "rb").read()
              == factory_hook, "the first file was not actually replaced")
    case.held(open(root.live("systemhook.dylib"), "rb").read() == system_blob
              and open(root.live("basebin.tc"), "rb").read() == patched_tc,
              "a file past the failed write was replaced anyway")
    case.held("rollback done" not in output,
              "a failed rollback printed the success line\n%s" % output)
    cases.append(case)

    # 12. --check against a --jb that has no basebin must not exit 0: a mistyped
    #     root would otherwise pass the install gate in README step 3.
    case = Case("--check refuses a missing basebin")
    root = Root(os.path.join(work, "case12"))
    shutil.rmtree(root.basebin)
    code, output = invoke(root, "--check", "--libraries-only")
    case.held(code == 3, "missing basebin, --libraries-only: exit %d, expected 3\n%s"
              % (code, output))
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
