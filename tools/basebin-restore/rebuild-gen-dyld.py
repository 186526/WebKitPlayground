#!/usr/bin/env python3
"""Rebuild /var/jb/basebin/gen/dyld the way Dopamine builds it, dry run by default.

The reference is <Dopamine>/BaseBin/libjailbreak/src/basebin_gen.m:99-170
(`basebin_generate_internal`).  That function does five things in this order:

  1. carbonCopy(gen/dyld.orig, gen/dyld.inflight)
  2. apply_dyld_patch(): write `mov x0, 0xff; ret` over getAMFI, and prefix the
     LC_UUID with "DOPA<dopamine version>\\0"
  3. merge_dyldhook(): run MachOMerger <inflight> <dyldhook_merge.*.dylib> <inflight>
  4. resign_file(<inflight>, "com.apple.dyld", preserveMetadata = true)
  5. move <inflight> to gen/dyld

This script performs the same five steps against the files already on the
device, writes the result to gen/dyld.new, and verifies it.  It never touches
the in-use gen/dyld and never uploads anything to the kernel: replacing the
live file and uploading the new cdhash are the caller's steps, and the run
summary always says so.

Without --apply nothing is written.  Every step still prints what it would do
and the path it would write, and every input that already exists is read and
checked, so a dry run answers "can this device do the rebuild right now".

The dyldhook dylib is chosen from the running iOS version, which is read as
kern.osproductversion only when hw.machine or hw.model names an iPhone, iPad or
iPod.  On a Mac that key answers with the host's macOS version, so without the
identifier check it would name a dylib no device runs; the run refuses there
instead.

Exit status:
  0  the chain is complete (dry run: every prerequisite resolved;
     apply: gen/dyld.new written and verified)
  1  usage error, or an input file is missing or not the expected shape
  2  the getAMFI patch step failed, as basebin_generate_internal returns 2
  3  the MachOMerger step could not run or failed, as it returns 3
  4  no resigner is available, or it failed, as it returns 4
  5  a file could not be written safely, or the produced file did not verify
"""

import argparse
import ctypes
import errno
import hashlib
import os
import struct
import subprocess
import sys

MH_MAGIC_64 = 0xFEEDFACF
FAT_MAGIC = 0xCAFEBABE
FAT_MAGIC_64 = 0xCAFEBABF

CPU_TYPE_ARM64 = 0x0100000C
CPU_SUBTYPE_ARM64E = 2
CPU_SUBTYPE_MASK = 0xFF000000

LC_SYMTAB = 0x2
LC_SEGMENT_64 = 0x19
LC_UUID = 0x1B
LC_CODE_SIGNATURE = 0x1D

N_STAB = 0xE0
N_TYPE = 0x0E
N_UNDF = 0x0
N_INDR = 0xA

CSMAGIC_EMBEDDED_SIGNATURE = 0xFADE0CC0
CSMAGIC_CODEDIRECTORY = 0xFADE0C02
CSSLOT_CODEDIRECTORY = 0x0
CSSLOT_ALTERNATE_CODEDIRECTORIES = 0x1000

# hashType byte of the CodeDirectory -> the digest it names. Type 3 is SHA-256
# truncated to 20 bytes per slot; the cdhash is always 20 bytes.
HASH_ALGORITHMS = {1: "sha1", 2: "sha256", 3: "sha256", 4: "sha384"}
CDHASH_LENGTH = 20

GET_AMFI_SYMBOL = ("__ZN5dyld413ProcessConfig8Security7getAMFI"
                   "ERKNS0_7ProcessERNS_15SyscallDelegateE")
# mov x0, 0xff; ret
GET_AMFI_PATCH = struct.pack("<II", 0xD2801FE0, 0xD65F03C0)
HOOK_SYMBOL_PREFIX = "_MACHOMERGER_HOOK_"
UUID_PREFIX_LENGTH = 16
SIGNATURE_IDENTIFIER = "com.apple.dyld"

STEPS = 7

# Both subprocesses are bounded: --apply is meant to be safe to leave alone, and a
# MachOMerger or signer waiting on something that never arrives would otherwise hold
# the run open with no output. A dyld merge takes seconds; the signer is a local
# Security.framework call.
MERGER_TIMEOUT = 120
SIGNER_TIMEOUT = 120


class Failure(Exception):
    """A step cannot proceed. `code` is the exit status this maps to."""

    def __init__(self, code, message):
        Exception.__init__(self, message)
        self.code = code


class MachO(object):
    """A thin 64-bit little-endian Mach-O, held as bytes that may be patched."""

    def __init__(self, path, data):
        self.path = path
        self.data = bytearray(data)
        self.commands = []
        self.segments = []
        self.symtab = None
        self.uuid_offset = None
        self.code_signature = None
        self.cputype, self.cpusubtype = self._parse_header()

    @classmethod
    def load(cls, path):
        try:
            with open(path, "rb") as handle:
                data = handle.read()
        except IOError as error:
            raise Failure(1, "cannot read %s: %s" % (path, error.strerror))
        if len(data) < 32:
            raise Failure(1, "%s is %d bytes, shorter than a 64-bit Mach-O header"
                          % (path, len(data)))
        leading = struct.unpack_from(">I", data, 0)[0]
        if leading in (FAT_MAGIC, FAT_MAGIC_64):
            raise Failure(1, "%s is a universal binary; MachOMerger and this "
                             "script read a thin Mach-O" % path)
        return cls(path, data)

    def _parse_header(self):
        magic, cputype, cpusubtype, _filetype, ncmds, _size, _flags, _reserved = \
            struct.unpack_from("<IIIIIIII", self.data, 0)
        if magic != MH_MAGIC_64:
            raise Failure(1, "%s is not a 64-bit little-endian Mach-O (magic %#x)"
                          % (self.path, magic))
        offset = 32
        for _ in range(ncmds):
            if offset + 8 > len(self.data):
                raise Failure(1, "%s: load commands run past the file" % self.path)
            command, size = struct.unpack_from("<II", self.data, offset)
            if size < 8 or offset + size > len(self.data):
                raise Failure(1, "%s: load command %#x has size %d"
                              % (self.path, command, size))
            self.commands.append((command, size, offset))
            if command == LC_SEGMENT_64:
                self._read_segment(offset)
            elif command == LC_SYMTAB:
                self.symtab = struct.unpack_from("<IIII", self.data, offset + 8)
            elif command == LC_UUID:
                self.uuid_offset = offset + 8
            elif command == LC_CODE_SIGNATURE:
                self.code_signature = struct.unpack_from("<II", self.data, offset + 8)
            offset += size
        return cputype, cpusubtype

    def _read_segment(self, offset):
        name = bytes(self.data[offset + 8:offset + 24]).split(b"\0")[0].decode("ascii", "replace")
        vmaddr, vmsize, fileoff, filesize = struct.unpack_from("<QQQQ", self.data, offset + 24)
        self.segments.append((name, vmaddr, vmsize, fileoff, filesize))

    @property
    def is_arm64e(self):
        return (self.cpusubtype & ~CPU_SUBTYPE_MASK) == CPU_SUBTYPE_ARM64E

    def file_offset_for_vmaddr(self, vmaddr):
        for name, seg_vmaddr, vmsize, fileoff, filesize in self.segments:
            if seg_vmaddr <= vmaddr < seg_vmaddr + vmsize:
                inner = vmaddr - seg_vmaddr
                if inner >= filesize:
                    raise Failure(1, "%s: vmaddr %#x falls in %s's zero fill, which has "
                                     "no bytes on disk" % (self.path, vmaddr, name))
                return fileoff + inner
        raise Failure(1, "%s: vmaddr %#x belongs to no segment" % (self.path, vmaddr))

    def symbols(self):
        """Yield (name, n_value, n_type) for every entry of the symbol table."""
        if not self.symtab:
            return
        symoff, nsyms, stroff, strsize = self.symtab
        if symoff + nsyms * 16 > len(self.data) or stroff + strsize > len(self.data):
            raise Failure(1, "%s: the symbol table runs past the file" % self.path)
        for index in range(nsyms):
            strx, ntype, _sect, _desc, value = struct.unpack_from(
                "<IBBHQ", self.data, symoff + index * 16)
            if strx == 0 or ntype & N_STAB:
                continue
            end = self.data.find(b"\0", stroff + strx)
            if end < 0:
                continue
            name = bytes(self.data[stroff + strx:end]).decode("utf-8", "replace")
            yield name, value, ntype

    def defined_symbol_values(self, name):
        values = []
        for symbol, value, ntype in self.symbols():
            if symbol != name:
                continue
            if (ntype & N_TYPE) in (N_UNDF, N_INDR):
                continue
            values.append(value)
        return values

    def defined_symbol_names(self, prefix):
        names = []
        for symbol, _value, ntype in self.symbols():
            if not symbol.startswith(prefix):
                continue
            if (ntype & N_TYPE) in (N_UNDF, N_INDR):
                continue
            names.append(symbol)
        return names

    def uuid(self):
        if self.uuid_offset is None:
            raise Failure(1, "%s carries no LC_UUID" % self.path)
        return bytes(self.data[self.uuid_offset:self.uuid_offset + 16])

    def write(self, path, mode=0o755):
        return write_bytes(path, self.data, mode)


class Write(object):
    """A file this run created, as the run found it right after writing.

    Identified by device and inode rather than by path: a planted link can make two
    paths name one file, and `gen/dyld` may be replaced under a path this run never
    wrote.
    """

    def __init__(self, path, device, inode):
        self.path = path
        self.device = device
        self.inode = inode

    def describes(self, other):
        return other is not None and (self.device, self.inode) == other


def write_bytes(path, data, mode=0o755):
    """Create `path` fresh, refusing to write through anything already there.

    Every intermediate and every result goes through here: the names are
    predictable and the work directory sits under a world-writable parent, so a
    link planted at one of them would otherwise redirect the write into another
    file. Removing whatever is there first drops a planted link itself rather than
    following it, and O_EXCL|O_NOFOLLOW covers the remaining window.
    """
    try:
        os.unlink(path)
    except OSError as error:
        if error.errno != errno.ENOENT:
            raise Failure(5, "cannot clear %s: %s" % (path, error.strerror))
    try:
        handle = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                         mode)
    except OSError as error:
        raise Failure(5, "cannot create %s: %s" % (path, error.strerror))
    try:
        with os.fdopen(handle, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fchmod(stream.fileno(), mode)
    except OSError as error:
        raise Failure(5, "cannot write %s: %s" % (path, error.strerror))
    return Write(path, *identify(path))


def identify(path):
    try:
        found = os.lstat(path)
    except OSError as error:
        raise Failure(5, "cannot stat %s: %s" % (path, error.strerror))
    return found.st_dev, found.st_ino


def identify_or_none(path):
    """(device, inode) of `path`, or None when nothing is there."""
    try:
        found = os.lstat(path)
    except OSError:
        return None
    return found.st_dev, found.st_ino


def from_scratch(path):
    """Remove whatever is at `path` so a child process creates it anew.

    MachOMerger and the signer both open their target for writing, so a planted
    link or a hard link there would redirect them the same way a plain open()
    would redirect us. Nothing can be a legitimate earlier result at this point:
    each of them is given a path this run has not filled yet.
    """
    try:
        os.unlink(path)
    except OSError as error:
        if error.errno != errno.ENOENT:
            raise Failure(5, "cannot clear %s: %s" % (path, error.strerror))


class CodeDirectory(object):
    """The CodeDirectory blob the kernel hashes to get an image's cdhash."""

    def __init__(self, blob, slot):
        self.slot = slot
        if len(blob) < 40:
            raise Failure(5, "the CodeDirectory blob is %d bytes" % len(blob))
        magic, length = struct.unpack_from(">II", blob, 0)
        if magic != CSMAGIC_CODEDIRECTORY:
            raise Failure(5, "slot %#x is not a CodeDirectory (magic %#x)" % (slot, magic))
        # The cdhash covers this blob and nothing after it, so the slice has to end
        # at `length`; a superblob tail would otherwise be hashed along with it.
        if length < 40 or length > len(blob):
            raise Failure(5, "slot %#x declares a %d-byte CodeDirectory in %d bytes"
                          % (slot, length, len(blob)))
        self.blob = bytes(blob[:length])
        self.length = length
        (self.version, self.flags, self.hash_offset, ident_offset,
         self.special_slots, self.code_slots, self.code_limit) = struct.unpack_from(
            ">IIIIIII", self.blob, 8)
        self.hash_size = self.blob[36]
        self.hash_type = self.blob[37]
        self.page_bits = self.blob[39]
        end = self.blob.find(b"\0", ident_offset)
        self.identifier = self.blob[ident_offset:end if end >= 0 else None].decode(
            "utf-8", "replace")

    @property
    def cdhash(self):
        algorithm = HASH_ALGORITHMS.get(self.hash_type)
        if not algorithm:
            raise Failure(5, "the CodeDirectory declares hashType %d" % self.hash_type)
        return hashlib.new(algorithm, self.blob).digest()[:CDHASH_LENGTH]

    def unmatched_pages(self, data):
        """Page indices whose stored hash is not the hash of the file's bytes."""
        algorithm = HASH_ALGORITHMS.get(self.hash_type)
        if not algorithm:
            raise Failure(5, "the CodeDirectory declares hashType %d" % self.hash_type)
        page = 1 << self.page_bits
        # hashOffset points at the first code-page slot; the special slots sit
        # immediately before it, so the code slots end at hashOffset itself plus
        # code_slots entries and the special ones need no room after it.
        slots_end = self.hash_offset + self.code_slots * self.hash_size
        if slots_end > len(self.blob) or self.code_limit > len(data):
            return ["structure", ]
        bad = []
        for index in range(self.code_slots):
            start = index * page
            stored_at = self.hash_offset + index * self.hash_size
            stored = self.blob[stored_at:stored_at + self.hash_size]
            page_bytes = data[start:min(start + page, self.code_limit)]
            if hashlib.new(algorithm, page_bytes).digest()[:self.hash_size] != stored:
                bad.append(index)
        return bad


class Signature(object):
    """The embedded signature of a Mach-O, read from LC_CODE_SIGNATURE."""

    def __init__(self, macho):
        if not macho.code_signature:
            raise Failure(5, "%s carries no LC_CODE_SIGNATURE" % macho.path)
        self.data_offset, self.data_size = macho.code_signature
        data = bytes(macho.data)
        if self.data_size == 0 or self.data_offset + self.data_size > len(data):
            raise Failure(5, "%s: LC_CODE_SIGNATURE dataoff %d datasize %d runs past "
                             "the %d-byte file" % (macho.path, self.data_offset,
                                                   self.data_size, len(data)))
        blob = data[self.data_offset:self.data_offset + self.data_size]
        magic, length, count = struct.unpack_from(">III", blob, 0)
        if magic != CSMAGIC_EMBEDDED_SIGNATURE:
            raise Failure(5, "%s: the signature is not an embedded-signature "
                             "superblob (magic %#x)" % (macho.path, magic))
        self.slots = []
        for index in range(count):
            slot, offset = struct.unpack_from(">II", blob, 12 + index * 8)
            self.slots.append((slot, offset))
        self.code_directories = []
        for slot, offset in self.slots:
            slot_magic = struct.unpack_from(">I", blob, offset)[0]
            if slot_magic == CSMAGIC_CODEDIRECTORY:
                self.code_directories.append(CodeDirectory(blob[offset:], slot))
        if not self.code_directories:
            raise Failure(5, "%s: the signature holds no CodeDirectory" % macho.path)
        preferred = [cd for cd in self.code_directories
                     if cd.slot == CSSLOT_ALTERNATE_CODEDIRECTORIES]
        self.primary = preferred[0] if preferred else self.code_directories[0]
        self.data = data


# The two keys that carry a device identifier, and the families iOS devices use.
# hw.machine is the uname identifier there ("iPad14,4"); hw.model is the same
# identifier on most builds but a board name ("d79ap") on some, which is why the
# answer is the first of the two that names an iOS device. On macOS both answer
# with something outside these families: hw.machine is the CPU ("arm64", "x86_64")
# and hw.model names the Mac ("Mac14,2") or the virtual machine it runs in
# ("VMware7,1"). Only the iOS families are listed, because the macOS side is not a
# closed set.
DEVICE_KEYS = ("hw.machine", "hw.model")
IOS_MODEL_FAMILIES = ("iPhone", "iPad", "iPod")


def sysctl_value(name):
    """The string sysctl `name` reports, or None when it cannot be read.

    Only Darwin provides libSystem, so on any other host the load fails and every
    key reads as None; a key that is absent or unreadable reads as None the same way.
    """
    try:
        libc = ctypes.CDLL("libSystem.B.dylib")
        size = ctypes.c_size_t(0)
        if libc.sysctlbyname(name.encode("ascii"), None, ctypes.byref(size),
                             None, 0) != 0:
            return None
        buffer = ctypes.create_string_buffer(size.value)
        if libc.sysctlbyname(name.encode("ascii"), buffer, ctypes.byref(size),
                             None, 0) != 0:
            return None
        return buffer.raw[:size.value].split(b"\0")[0].decode("ascii", "replace")
    except (OSError, AttributeError):
        return None


def version_tuple(text):
    """MAJOR.MINOR from a version string, or None when it does not have that shape."""
    if text is None:
        return None
    parts = text.split(".")
    if len(parts) < 2:
        return None
    try:
        return int(parts[0]), int(parts[1])
    except ValueError:
        return None


def is_ios_model(model):
    return model is not None and model.startswith(IOS_MODEL_FAMILIES)


def device_identifier(read):
    """The first of DEVICE_KEYS that names an iOS device, or None on any other host."""
    for key in DEVICE_KEYS:
        model = read(key)
        if is_ios_model(model):
            return model
    return None


def ios_version(read=None):
    """The running iOS version as (major, minor), or None when this host is not iOS.

    kern.osproductversion alone cannot answer this: on macOS the same call succeeds
    and returns the host's macOS version (14.2, 27.0, ...), which reads as a
    plausible iOS version and names the wrong dyldhook dylib. The device identifier
    is what separates the two hosts, so a version counts only when one of
    DEVICE_KEYS names an iOS device family. `read` stands in for libSystem, so a
    test can present the keys a Mac reports without a Mac.
    """
    read = read or sysctl_value
    if device_identifier(read) is None:
        return None
    return version_tuple(read("kern.osproductversion"))


def off_device_refusal(read=None):
    """The refusal for a host the dylib cannot be picked on, worded by what was read.

    A device whose kern.osproductversion cannot be read and a Mac reporting its own
    version both land here; naming the readings keeps the Mac case from being
    reported as if the key had failed.
    """
    read = read or sysctl_value
    product = read("kern.osproductversion")
    if version_tuple(product) is None:
        return ("cannot read kern.osproductversion off the device; this script "
                "selects the dyldhook dylib by the running iOS version. Pass "
                "--assume-ios MAJOR.MINOR only to rehearse off a device")
    return ("kern.osproductversion reads %s, but no device identifier does: %s. This "
            "host is not an iOS device, and this script selects the dyldhook dylib by "
            "the running iOS version. Pass --assume-ios MAJOR.MINOR only to rehearse "
            "off a device" % (product, ", ".join(
                "%s reads %s" % (key, read(key)) for key in DEVICE_KEYS)))


def dyldhook_name(is_arm64e, version):
    """The same name dyldhook_dylib_for_platform() chooses (basebin_gen.m:9-36)."""
    arch = "arm64e" if is_arm64e else "arm64"
    major = version[0]
    if major >= 18:
        profile = "iOS18+"
    elif major >= 16:
        profile = "iOS16-17"
    else:
        profile = "iOS15"
    return "dyldhook_merge.%s.%s.dylib" % (arch, profile)


def find_resigner(explicit):
    """The program that stands in for resign_file(), or None when none is installed."""
    if explicit:
        return explicit
    for candidate in ("/var/jb/usr/local/bin/seccodesign",
                      "/var/jb/usr/bin/seccodesign",
                      "/var/jb/basebin/seccodesign",
                      "/var/mobile/Documents/seccodesign"):
        if os.path.exists(candidate):
            return candidate
    return None


def signer_command(program, python_bin):
    if program.endswith(".py"):
        return [python_bin, program]
    return [program]


def record_written(path):
    """A Write for a file a child process created, taken as soon as it lands."""
    return Write(path, *identify(path))


def check_work_dir(work):
    """Refuse a work directory that cannot be used, without touching anything.

    The default sits under world-writable `/private/var/tmp`, so a directory
    another user created there, or a symlink pointing anywhere, would redirect
    every file this run writes. Anything that already exists is checked rather
    than adopted: it must be a directory, owned by this uid, with mode 0700. The
    mode is compared, never rewritten, because the caller may legitimately have
    named a directory that other things also use.

    A path that does not exist yet passes when its parent is a directory: `--apply`
    creates it 0700 there, and a dry run cannot tell whether that will succeed
    without trying. A parent that is not a directory fails both branches, because
    `mkdir` cannot reach it either; `prepare_work_dir()` calls this first, so
    `--apply` reports the same refusal instead of the bare `ENOENT` `mkdir` would
    have raised.
    """
    try:
        found = os.lstat(work)
    except OSError as error:
        if error.errno not in (errno.ENOENT, errno.ENOTDIR):
            raise Failure(5, "cannot stat %s: %s" % (work, error.strerror))
        refuse_missing_parent(work, "create")
        return
    if os.path.islink(work):
        raise Failure(5, "%s is a symlink; refusing to write inside it" % work)
    if not os.path.isdir(work):
        raise Failure(5, "%s exists and is not a directory" % work)
    if found.st_uid != os.geteuid():
        raise Failure(5, "%s is owned by uid %d, not by this run's uid %d"
                      % (work, found.st_uid, os.geteuid()))
    mode = found.st_mode & 0o777
    if mode != 0o700:
        raise Failure(5, "%s exists with mode %04o, not 0700; pass another --work-dir"
                      % (work, mode))


def prepare_work_dir(work):
    """Create the work directory 0700, or accept one `check_work_dir()` passed."""
    check_work_dir(work)
    try:
        os.mkdir(work, 0o700)
    except OSError as error:
        if error.errno != errno.EEXIST:
            raise Failure(5, "cannot create %s: %s" % (work, error.strerror))


def execute(command, code, what, timeout):
    try:
        result = subprocess.run(command, stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT, universal_newlines=True,
                                timeout=timeout)
    except OSError as error:
        raise Failure(code, "%s could not start: %s" % (what, error.strerror))
    except subprocess.TimeoutExpired:
        raise Failure(code, "%s did not finish within %d seconds" % (what, timeout))
    if result.returncode != 0:
        output = (result.stdout or "").strip()
        raise Failure(code, "%s exited %d%s" % (
            what, result.returncode, "\n" + output if output else ""))
    return (result.stdout or "").strip()


class Run(object):
    """Prints each step as it is planned or performed, and counts what it wrote."""

    def __init__(self, apply_changes):
        self.apply_changes = apply_changes
        self.written = []
        self.notes = []
        self.step = 0

    def head(self, title):
        self.step += 1
        print("[%d/%d] %s" % (self.step, STEPS, title))

    def detail(self, label, value):
        print("      %-18s %s" % (label, value))

    def would(self, action):
        print("      %-18s %s" % ("would run" if not self.apply_changes else "run", action))

    def did(self, written):
        self.written.append(written)
        print("      %-18s %s" % ("wrote", written.path))

    def note(self, text):
        self.notes.append(text)
        print("      %-18s %s" % ("NOTE", text))


def step_platform(run, basebin, dyld, assumed, read=None):
    run.head("read the Dopamine version and pick the dyldhook dylib")
    version_path = os.path.join(basebin, ".version")
    try:
        with open(version_path, "r") as handle:
            version = handle.read().strip()
    except IOError as error:
        raise Failure(1, "cannot read %s: %s" % (version_path, error.strerror))
    if not version:
        raise Failure(1, "%s is empty" % version_path)

    detected = ios_version(read)
    if assumed:
        run.note("--assume-ios %d.%d overrides kern.osproductversion for rehearsal; the "
                 "dylib named below is only the right one on a device running that "
                 "version" % assumed)
        detected = assumed
    if detected is None:
        raise Failure(1, off_device_refusal(read))
    name = dyldhook_name(dyld.is_arm64e, detected)
    dylib_path = os.path.join(basebin, name)
    if not os.path.exists(dylib_path):
        raise Failure(1, "%s does not exist; dyldhook_dylib_for_platform() on arm64e "
                         "iOS %d.%d asks for that name" % (dylib_path, detected[0], detected[1]))

    run.detail("dopamine", "%s  (%s)" % (version, version_path))
    run.detail("platform", "%s, iOS %d.%d" % ("arm64e" if dyld.is_arm64e else "arm64",
                                              detected[0], detected[1]))
    run.detail("dylib", "%s  (%d bytes)" % (dylib_path, os.path.getsize(dylib_path)))

    hooks = sorted(MachO.load(dylib_path).defined_symbol_names(HOOK_SYMBOL_PREFIX))
    run.detail("hook symbols", "%d  %s" % (len(hooks), " ".join(
        hook[len(HOOK_SYMBOL_PREFIX):] for hook in hooks) or "(none)"))

    override_hooks = [hook for hook in hooks
                      if "isOverridablePath" in hook or "isAlwaysOverridablePath" in hook]
    if not override_hooks:
        run.note("the dylib defines neither isOverridablePath nor "
                 "isAlwaysOverridablePath, so the rebuilt dyld will not carry the "
                 "framework-override hooks; this is the stock dyldhook")
    return version, dylib_path, hooks


def step_copy(run, source, inflight, source_data):
    run.head("copy the source dyld to the inflight file")
    run.detail("source", "%s  (%d bytes)" % (source, os.path.getsize(source)))
    run.would("write %s from the bytes already read" % inflight)
    if run.apply_changes:
        run.did(write_bytes(inflight, source_data))


def step_patch(run, inflight, source_data, version):
    """apply_dyld_patch(): the getAMFI body and the LC_UUID prefix."""
    run.head("patch getAMFI and prefix LC_UUID  (apply_dyld_patch)")
    macho = MachO(inflight, source_data)

    addresses = sorted(set(macho.defined_symbol_values(GET_AMFI_SYMBOL)))
    if not addresses:
        raise Failure(2, "%s defines no %s" % (inflight, GET_AMFI_SYMBOL))
    if len(addresses) > 1:
        raise Failure(2, "%s defines getAMFI at %s; basebin_gen.m takes the last one "
                         "its enumeration sees" % (inflight,
                                                   ", ".join(hex(a) for a in addresses)))
    address = addresses[0]
    offset = macho.file_offset_for_vmaddr(address)
    run.detail("getAMFI", "vmaddr %#x, file offset %#x" % (address, offset))
    if bytes(macho.data[offset:offset + 8]) == GET_AMFI_PATCH:
        run.note("the getAMFI body is already mov x0, 0xff; ret, so this source dyld "
                 "has been patched before")
    run.would("write 0xd2801fe0 0xd65f03c0 at %#x" % offset)

    prefix = ("DOPA" + version).encode("utf-8") + b"\0"
    if len(prefix) > UUID_PREFIX_LENGTH:
        raise Failure(2, "DOPA%s needs %d bytes with its nul, and LC_UUID holds %d"
                      % (version, len(prefix), UUID_PREFIX_LENGTH))
    old_uuid = macho.uuid()
    new_uuid = prefix + old_uuid[len(prefix):]
    run.detail("LC_UUID", "%s -> %s" % (old_uuid.hex(), new_uuid.hex()))
    run.would("write %d bytes at %#x" % (len(prefix), macho.uuid_offset))

    if run.apply_changes:
        macho.data[offset:offset + 8] = GET_AMFI_PATCH
        macho.data[macho.uuid_offset:macho.uuid_offset + len(prefix)] = prefix
        run.did(macho.write(inflight))


def step_merge(run, basebin, inflight, dylib_path, merged, hooks):
    run.head("merge the dyldhook dylib  (merge_dyldhook)")
    merger = os.path.join(basebin, "MachOMerger")
    if not os.path.exists(merger):
        raise Failure(3, "%s does not exist" % merger)
    command = [merger, inflight, dylib_path, merged]
    run.detail("command", " ".join(command))
    run.would("run MachOMerger and chmod 0755 the result")
    if not run.apply_changes:
        run.detail("post-condition", "every %s* symbol the dylib defines must appear "
                                     "in the merged output" % HOOK_SYMBOL_PREFIX)
        return
    from_scratch(merged)
    execute(command, 3, "MachOMerger", MERGER_TIMEOUT)
    written = record_written(merged)
    os.chmod(merged, 0o755)
    run.did(written)
    merged_macho = MachO.load(merged)
    merged_hooks = set(merged_macho.defined_symbol_names(HOOK_SYMBOL_PREFIX))
    missing = [hook for hook in hooks if hook not in merged_hooks]
    if missing:
        raise Failure(3, "the merged dyld lost %d hook(s): %s"
                      % (len(missing), ", ".join(missing)))
    run.detail("hooks kept", "%d of %d" % (len(hooks), len(hooks)))
    run.detail("merged size", "%d bytes" % os.path.getsize(merged))
    return bytes(merged_macho.data)


MISSING_SIGNER = (
    "no resigner found. resign_file() is a Security.framework call "
    "(SecCodeSignerCreate + SecCodeSignerAddSignatureWithErrors) with no system CLI "
    "on this device; pass --signer PATH. Searched: /var/jb/usr/local/bin/seccodesign, "
    "/var/jb/usr/bin/seccodesign, /var/jb/basebin/seccodesign, "
    "/var/mobile/Documents/seccodesign")


def step_sign(run, resigner, python_bin, merged, merged_data):
    """Report the missing signer, or sign.

    In a dry run a missing signer is a gap in the chain, not a reason to stop: the
    caller still needs to see what steps 6 and 7 would do and where they would write,
    so the run records the gap and continues. Under --apply the same gap stops the
    chain with exit 4, because an unsigned dyld cannot replace the in-use one.
    """
    run.head("sign the result  (resign_file, identifier com.apple.dyld)")
    gap = None
    if not resigner:
        gap = MISSING_SIGNER
    elif not os.path.exists(resigner):
        gap = "%s does not exist" % resigner
    if gap:
        if run.apply_changes:
            raise Failure(4, gap)
        run.detail("resigner", "MISSING")
        run.note(gap)
        run.note("the chain cannot finish without this step; steps 6 and 7 below are "
                 "shown as they would run against a signed result")
        return
    command = signer_command(resigner, python_bin) + [merged, SIGNATURE_IDENTIFIER, "1"]
    run.detail("resigner", resigner)
    run.detail("command", " ".join(command))
    run.detail("arguments", "path, identifier, preserveMetadata -- resign_file's order")
    run.would("rewrite %s from the merged bytes, then sign it in place" % merged)
    if not run.apply_changes:
        return
    run.did(write_bytes(merged, merged_data))
    execute(command, 4, "the resigner", SIGNER_TIMEOUT)
    os.chmod(merged, 0o755)
    run.did(record_written(merged))


def verify_output(macho, version, hooks):
    """Everything the five steps must leave behind, checked on the real bytes.

    getAMFI is located again rather than compared against the address found before
    the merge: MachOMerger grows the image, so a function's vmaddr legitimately
    moves between the input and the output.
    """
    problems = []

    expected_prefix = ("DOPA" + version).encode("utf-8") + b"\0"
    actual_uuid = macho.uuid()
    if actual_uuid[:len(expected_prefix)] != expected_prefix:
        problems.append("LC_UUID begins %s, not %s" % (actual_uuid.hex(),
                                                       expected_prefix.hex()))

    addresses = sorted(set(macho.defined_symbol_values(GET_AMFI_SYMBOL)))
    if len(addresses) != 1:
        problems.append("%s appears at %d vmaddrs" % (GET_AMFI_SYMBOL, len(addresses)))
    else:
        offset = macho.file_offset_for_vmaddr(addresses[0])
        if bytes(macho.data[offset:offset + 8]) != GET_AMFI_PATCH:
            problems.append("the bytes at getAMFI are not mov x0, 0xff; ret")

    signature = Signature(macho)
    if signature.primary.identifier != SIGNATURE_IDENTIFIER:
        problems.append("the CodeDirectory identifier is %r, not %r"
                        % (signature.primary.identifier, SIGNATURE_IDENTIFIER))
    if signature.data_offset < signature.primary.code_limit:
        problems.append("the signature at %d starts before the sealed bytes end at %d"
                        % (signature.data_offset, signature.primary.code_limit))
    unmatched = signature.primary.unmatched_pages(signature.data)
    if unmatched:
        problems.append("%d of %d sealed pages do not match their stored hash"
                        % (len(unmatched), signature.primary.code_slots))

    present = set(macho.defined_symbol_names(HOOK_SYMBOL_PREFIX))
    lost = [hook for hook in hooks if hook not in present]
    if lost:
        problems.append("the signature-carrying file lost %d hook symbol(s)" % len(lost))
    return signature, problems


def in_use_dyld(basebin):
    """The path launchd's exec actually opens: `.fakelib/dyld`, not `gen/dyld`."""
    return os.path.join(basebin, "gen", "dyld")


def same_file(left, right):
    """Whether two paths name the same file, following symlinks and hard links."""
    try:
        return os.path.samefile(left, right)
    except OSError:
        return os.path.realpath(left) == os.path.realpath(right)


def refuse_unprotected_output(output, basebin, source):
    """Refuse an --output that would overwrite the loader or the script's own input.

    `gen/dyld` is what launchd's exec goes through, by way of the
    `<basebin>/.fakelib/dyld` symlink, so writing it here would replace the running
    loader with no `gen/dyld.old` behind it and no trustcache entry in front of it.
    `gen/dyld.orig` is the one-time source copy `basebin_generate_internal()` makes
    and never rewrites; overwriting it with a patched result makes every later
    reproduction meaningless, so it is refused whether or not `--dyld` happens to
    name it. Every comparison resolves symlinks, so `--output` may not reach any of
    them through `.fakelib/dyld`, a relative path or a hard link.
    """
    protected = [
        (in_use_dyld(basebin), "the dyld in use; replacing it needs gen/dyld.old "
                               "and a trustcache upload this script does not do"),
        (os.path.join(basebin, "gen", "dyld.old"),
         "the rollback copy of the previously patched dyld"),
        (source, "this run's own source dyld"),
        (os.path.join(basebin, "gen", "dyld.orig"),
         "the one-time source copy every later reproduction reads"),
    ]
    for path, reason in protected:
        if same_file(output, path):
            raise Failure(1, "--output resolves to %s, which is %s" % (path, reason))


def refuse_missing_parent(path, verb="write"):
    """A missing parent fails the write itself, so the dry run must report it too.

    Nothing here creates directories: the caller owns the layout, and `--apply`
    cannot stand in for a `mkdir` it was never told to make. `--work-dir` is the
    one path this run does create, so it passes `create` and gets the same
    refusal worded the same way.
    """
    parent = os.path.dirname(os.path.abspath(path))
    if not os.path.isdir(parent):
        raise Failure(5, "cannot %s %s: its directory %s is not a directory"
                      % (verb, path, parent))


def step_install(run, merged, output, basebin, source, version, hooks, force, skip_verify):
    run.head("verify and write the result")
    refuse_unprotected_output(output, basebin, source)
    if os.path.isdir(output):
        raise Failure(1, "%s is a directory; pass another --output" % output)
    if os.path.exists(output) and not force:
        raise Failure(1, "%s already exists; pass --force to replace it" % output)
    refuse_missing_parent(output)
    if not run.apply_changes:
        run.detail("checks", "identifier com.apple.dyld, the seal over every page, the "
                             "getAMFI body, the LC_UUID prefix, and all %d hook symbols"
                             % len(hooks))
        run.would("write %s" % output)
        return None

    macho = MachO.load(merged)
    signature, problems = verify_output(macho, version, hooks)
    run.detail("identifier", signature.primary.identifier)
    run.detail("cdhash", signature.primary.cdhash.hex())
    run.detail("hashType", str(signature.primary.hash_type))
    run.detail("LC_CODE_SIGNATURE", "dataoff %d datasize %d (file %d bytes)"
               % (signature.data_offset, signature.data_size, len(macho.data)))
    run.detail("size", "%d bytes" % len(macho.data))
    if problems:
        if skip_verify:
            run.note("--skip-verify is set, so these problems are reported and ignored: "
                     + "; ".join(problems))
        else:
            raise Failure(5, "the built file does not verify: " + "; ".join(problems))
    else:
        run.detail("checks", "identifier, seal over %d pages, getAMFI body, LC_UUID "
                             "prefix, %d hook symbols"
                   % (signature.primary.code_slots, len(hooks)))

    staging = output + ".tmp"
    try:
        written = macho.write(staging)
    except Failure:
        discard_staging(staging)
        raise
    publish(staging, output)
    run.did(Write(output, written.device, written.inode))
    return signature.primary.cdhash.hex()


def publish(staging, output):
    """Rename the finished result into place, leaving nothing behind on failure."""
    try:
        os.replace(staging, output)
    except OSError as error:
        raise Failure(5, "cannot move %s to %s: %s%s"
                      % (staging, output, error.strerror, discard_staging(staging)))


def discard_staging(path):
    """Remove a partial `<output>.tmp`, and say what happened in the failure text.

    The staging file sits beside `--output`, outside the work directory, so a run
    that dies between writing it and renaming it would leave a full-sized file
    where the failure message promises none. The removal is best effort: if it
    fails too, the message has to name the file rather than claim the tree is
    clean.
    """
    try:
        os.unlink(path)
    except OSError as error:
        if error.errno == errno.ENOENT:
            return ""
        return "; %s was left behind: %s" % (path, error.strerror)
    return "; removed %s" % path


def step_trustcache(run, basebin, cdhash):
    run.head("trust the new cdhash  (DOJailbreaker.m:444-453)")
    jbctl = os.path.join(basebin, "jbctl")
    shown = cdhash or "<the cdhash the previous step computes under --apply>"
    run.detail("uuid sought", 'DYLD_TRUSTCACHE_UUID ("DYL\\0..."), from tc.h')
    run.note("no command on this device writes a trustcache under "
             "DYLD_TRUSTCACHE_UUID. Dopamine does it in-process through "
             "trustcache_file_build_from_cdhashes + trustcache_file_upload_with_uuid, "
             "which has no CLI.")
    run.note("`jbctl trustcache add` is the nearest CLI, and it is NOT equivalent: it "
             "calls jb_trustcache_add_cdhashes (libjailbreak/src/tc.c:225), which "
             "appends to the jailbreak trustcache marked JB_MAGIC with hash_type 1 "
             "(tc.c:230), rather than uploading a file keyed by DYLD_TRUSTCACHE_UUID "
             "with the cdhash's own hash_type 2. Whether the kernel admits the image "
             "from the JB_MAGIC list on iOS 16.1 is NOT verified.")
    run.detail("run these", "%s trustcache info" % jbctl)
    run.detail("", "%s trustcache add %s" % (jbctl, shown))
    run.detail("", "%s trustcache info" % jbctl)
    run.note("`jbctl trustcache info` reads jb_trustcache_info (tc.c:252), which "
             "enumerates only the caches carrying JB_MAGIC (tc.c:140-159), and "
             "trustcache_file_upload() never writes that magic into the UUID-keyed "
             "cache it creates (tc.c:301-370). A DYLD_TRUSTCACHE_UUID cache therefore "
             "cannot appear in that listing, so it can show whether the jbctl add "
             "landed in the JB_MAGIC list and nothing more; it cannot show what "
             "Dopamine's own upload does. `jbctl trustcache info` needs root, so a "
             "dry run cannot read it either.")


def main(argv):
    parser = argparse.ArgumentParser(
        description="Rebuild basebin/gen/dyld the way Dopamine does. Dry run by default.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="Full instructions: tools/basebin-restore/README.md")
    parser.add_argument("--apply", action="store_true",
                        help="perform the steps; without it nothing is written")
    parser.add_argument("--basebin", default="/var/jb/basebin",
                        help="basebin root (default /var/jb/basebin)")
    parser.add_argument("--dyld", default=None,
                        help="source dyld (default <basebin>/gen/dyld.orig)")
    parser.add_argument("--output", default=None,
                        help="where to write the result (default <basebin>/gen/dyld.new)")
    parser.add_argument("--work-dir", default="/tmp/basebin-restore",
                        help="scratch directory for the intermediates (default "
                             "/tmp/basebin-restore)")
    parser.add_argument("--signer", default=None,
                        help="program standing in for resign_file(); it is called as "
                             "PROGRAM PATH com.apple.dyld 1")
    parser.add_argument("--python", default="/var/jb/usr/bin/python3",
                        help="interpreter for a .py signer (default "
                             "/var/jb/usr/bin/python3)")
    parser.add_argument("--assume-ios", default=None, metavar="MAJOR.MINOR",
                        help="rehearsal only: use this iOS version instead of the "
                             "one kern.osproductversion reports on a device")
    parser.add_argument("--force", action="store_true",
                        help="replace the output file if it already exists")
    parser.add_argument("--skip-verify", action="store_true",
                        help="write the result even when verification finds problems; "
                             "the problems are still printed. Only for exercising a "
                             "failure path in a test, never for a result you intend to "
                             "install")
    args = parser.parse_args(argv)

    basebin = os.path.abspath(args.basebin)
    source = os.path.abspath(args.dyld or os.path.join(basebin, "gen", "dyld.orig"))
    output = os.path.abspath(args.output or os.path.join(basebin, "gen", "dyld.new"))
    work = os.path.abspath(args.work_dir)
    assumed = None
    if args.assume_ios:
        parts = args.assume_ios.split(".")
        if len(parts) != 2 or not all(part.isdigit() for part in parts):
            print("--assume-ios wants MAJOR.MINOR, not %r" % args.assume_ios)
            return 1
        assumed = (int(parts[0]), int(parts[1]))
    inflight = os.path.join(work, "dyld.inflight")
    merged = os.path.join(work, "dyld.merged")

    run = Run(args.apply)
    print("basebin-restore: rebuild gen/dyld%s" % ("" if args.apply else " (dry run)"))
    for label, value in (("basebin", basebin), ("source dyld", source),
                         ("output", output), ("work dir", work)):
        print("  %-12s %s" % (label, value))
    print("")

    loader_before = identify_or_none(in_use_dyld(basebin))

    try:
        refuse_unprotected_output(output, basebin, source)
        dyld = MachO.load(source)
        version, dylib_path, hooks = step_platform(run, basebin, dyld, assumed)
        if args.apply:
            prepare_work_dir(work)
        else:
            check_work_dir(work)
        step_copy(run, source, inflight, bytes(dyld.data))
        step_patch(run, inflight, dyld.data, version)
        merged_data = step_merge(run, basebin, inflight, dylib_path, merged, hooks)
        step_sign(run, find_resigner(args.signer), args.python, merged, merged_data)
        cdhash = step_install(run, merged, output, basebin, source, version, hooks,
                              args.force, args.skip_verify)
        step_trustcache(run, basebin, cdhash)
    except Failure as failure:
        print("\nFAILED: %s" % failure)
        print("\nA failed run writes nothing outside the work directory %s." % work)
        return failure.code

    print("\nsummary")
    if run.written:
        print("  wrote            %s" % ", ".join(sorted(
            set(written.path for written in run.written))))
    else:
        print("  wrote            nothing (dry run)")
        print("  would write      %s, %s, %s" % (inflight, merged, output))
    loader_after = identify_or_none(in_use_dyld(basebin))
    touched = (loader_after != loader_before
               or any(written.describes(loader_before) for written in run.written))
    if touched:
        print("  in-use dyld      %s WAS REPLACED (this should be unreachable)"
              % in_use_dyld(basebin))
    else:
        print("  in-use dyld      %s not written by this run" % in_use_dyld(basebin))
    print("  next             replace gen/dyld yourself once the trustcache holds the "
          "new cdhash; keep the replaced file as gen/dyld.old (basebin_gen.m:162-166)")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
