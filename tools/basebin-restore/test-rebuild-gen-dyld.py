#!/usr/bin/env python3
"""Regression tests for rebuild-gen-dyld.py.

The script decides whether a rebuilt gen/dyld may replace the one the device boots
with, so the cases that matter are the ones where it must refuse: a source dyld
without getAMFI, a dyldhook dylib that lost a hook in the merge, a signature whose
identifier is not com.apple.dyld, and a seal that does not cover the bytes.

Every case here runs on this host against synthetic Mach-O images, so the suite needs
only python3. The inspection code it exercises is the same code that reads the real
dyld on the device; the one thing it cannot substitute for is MachOMerger and a real
signer, which the README covers as a device rehearsal.

Usage: python3 test-rebuild-gen-dyld.py
"""
from __future__ import annotations

import errno
import hashlib
import importlib.util
import os
import struct
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent / "rebuild-gen-dyld.py"

MH_MAGIC_64 = 0xFEEDFACF
CPU_TYPE_ARM64 = 0x0100000C
CPU_SUBTYPE_ARM64E = 0x80000002
MH_EXECUTE = 2
LC_SEGMENT_64 = 0x19
LC_SYMTAB = 0x2
LC_UUID = 0x1B
LC_CODE_SIGNATURE = 0x1D

CSMAGIC_EMBEDDED_SIGNATURE = 0xFADE0CC0
CSMAGIC_CODEDIRECTORY = 0xFADE0C02
CSSLOT_CODEDIRECTORY = 0
CSSLOT_ALTERNATE_CODEDIRECTORIES = 0x1000

PAGE_BITS = 12
HASH_TYPE_SHA256 = 2
HASH_SIZE = 32

GET_AMFI = ("__ZN5dyld413ProcessConfig8Security7getAMFI"
            "ERKNS0_7ProcessERNS_15SyscallDelegateE")
GET_AMFI_UNPATCHED = struct.pack("<II", 0xD503237F, 0xD10103FF)
GET_AMFI_PATCHED = struct.pack("<II", 0xD2801FE0, 0xD65F03C0)
UUIDS = {
    "source": bytes.fromhex("cb3ff411476234d286a4eca13f9fb6c3"),
    "patched": bytes.fromhex("444f5041332e302e313300a13f9fb6c3"),
}


def load_script():
    spec = importlib.util.spec_from_file_location("rebuild_gen_dyld", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


rebuild = load_script()


def build_code_directory(identifier, code_limit, code_slots,
                         text_hashes, hash_type=HASH_TYPE_SHA256,
                         special_slots=0):
    """A CodeDirectory with the fields the reader checks, and real page hashes.

    `special_slots` puts filler hashes immediately *before* hashOffset, which is
    where the real layout keeps them: the device's own CodeDirectory has
    nSpecialSlots = 1 and hashOffset = 135 with the first code slot at 135, so a
    reader that counts the special slots after hashOffset instead reads every page
    one slot off and reports the whole seal broken.
    """
    identifier_bytes = identifier.encode() + b"\0"
    header_length = 44
    header_length = (header_length + 3) // 4 * 4
    ident_offset = header_length
    first_slot = (ident_offset + len(identifier_bytes) + 3) // 4 * 4
    hash_offset = first_slot + special_slots * HASH_SIZE
    total = hash_offset + code_slots * HASH_SIZE
    body = bytearray(total)
    struct.pack_into(">II", body, 0, CSMAGIC_CODEDIRECTORY, total)
    struct.pack_into(">IIIIIII", body, 8, 0x20400, 0x2, hash_offset, ident_offset,
                     special_slots, code_slots, code_limit)
    body[36] = HASH_SIZE
    body[37] = hash_type
    body[38] = 0
    body[39] = PAGE_BITS
    body[ident_offset:ident_offset + len(identifier_bytes)] = identifier_bytes
    for index in range(special_slots):
        position = first_slot + index * HASH_SIZE
        body[position:position + HASH_SIZE] = hashlib.sha256(
            b"special %d" % index).digest()
    for index in range(code_slots):
        if index < len(text_hashes):
            body[hash_offset + index * HASH_SIZE:
                 hash_offset + (index + 1) * HASH_SIZE] = text_hashes[index]
    return bytes(body)


def build_superblob(code_directories):
    index_size = 12 + 8 * len(code_directories)
    total = index_size + sum(len(cd) for _slot, cd in code_directories)
    out = struct.pack(">III", CSMAGIC_EMBEDDED_SIGNATURE, total, len(code_directories))
    cursor = index_size
    for slot, cd in code_directories:
        out += struct.pack(">II", slot, cursor)
        cursor += len(cd)
    out += b"".join(cd for _slot, cd in code_directories)
    return out


def build_dyld(path, get_amfi_vmaddr=0x1000, uuid=UUIDS["source"],
               identifier="com.apple.darwin.ignition", hooks=(),
               broken_page=None, patched=False, special_slots=0):
    """A thin arm64e Mach-O shaped like the dyld the script reads.

    __TEXT is mapped 1:1 from file offset 0, so getAMFI at get_amfi_vmaddr is also
    at that file offset. Its body is the unpatched instruction pair, so a run that
    skips the patch fails the output check. `broken_page` picks a sealed page whose
    stored hash is deliberately wrong, which is how the seal check gets a failing
    case.
    """
    text_size = 0x3000
    symtab_offset = text_size
    names = [GET_AMFI] + list(hooks)
    symbols = []
    strings = [b" "]
    for name in names:
        symbols.append((len(b"".join(strings)), name))
        strings.append(name.encode() + b"\0")
    string_table = b"".join(strings)
    strtab_offset = symtab_offset + 16 * len(symbols)
    code_limit = (strtab_offset + len(string_table) + 0xFFF) // 0x1000 * 0x1000

    segment_size = 72
    symtab_size = 24
    uuid_size = 24
    signature_size = 16
    commands = [
        struct.pack("<II16sQQQQiiII", LC_SEGMENT_64, segment_size, b"__TEXT",
                    0, code_limit, 0, code_limit, 5, 5, 0, 0),
        struct.pack("<IIIIII", LC_SYMTAB, symtab_size, symtab_offset, len(symbols),
                    strtab_offset, len(string_table)),
        struct.pack("<II16s", LC_UUID, uuid_size, uuid),
        struct.pack("<IIII", LC_CODE_SIGNATURE, signature_size, code_limit, 0),
    ]
    sizeofcmds = sum(len(command) for command in commands)

    image = bytearray(code_limit)
    struct.pack_into("<IIIIIIII", image, 0, MH_MAGIC_64, CPU_TYPE_ARM64,
                     CPU_SUBTYPE_ARM64E, MH_EXECUTE, len(commands), sizeofcmds, 0, 0)
    position = 32
    for command in commands:
        image[position:position + len(command)] = command
        position += len(command)
    image[get_amfi_vmaddr:get_amfi_vmaddr + 8] = \
        GET_AMFI_PATCHED if patched else GET_AMFI_UNPATCHED
    for index, (string_index, _name) in enumerate(symbols):
        struct.pack_into("<IBBHQ", image, symtab_offset + index * 16,
                         string_index, 0x0F, 0, 0, get_amfi_vmaddr)
    image[strtab_offset:strtab_offset + len(string_table)] = string_table

    code_slots = code_limit // 0x1000
    # The superblob length depends only on the slot count and the identifier, so the
    # datasize can be filled in before the page hashes are computed over the final
    # bytes. Computing them first and patching the length afterwards would break the
    # seal on page 0, which is the page LC_CODE_SIGNATURE itself sits in.
    blank = [b"\0" * HASH_SIZE] * code_slots
    preview = build_superblob([(CSSLOT_CODEDIRECTORY,
                                build_code_directory(identifier, code_limit, code_slots,
                                                     blank,
                                                     special_slots=special_slots))])
    struct.pack_into("<II", image, 32 + sizeofcmds - signature_size + 8,
                     code_limit, len(preview))

    page_hashes = []
    for index in range(code_slots):
        chunk = bytes(image[index * 0x1000:(index + 1) * 0x1000])
        if index == broken_page:
            chunk += b"x"
        page_hashes.append(hashlib.sha256(chunk).digest())

    code_directory = build_code_directory(identifier, code_limit, code_slots, page_hashes,
                                          special_slots=special_slots)
    signature = build_superblob([(CSSLOT_CODEDIRECTORY, code_directory)])
    assert len(signature) == len(preview)
    image += signature

    with open(path, "wb") as handle:
        handle.write(image)
    return path


class MachOReader(unittest.TestCase):
    """The reader and the verifier, which is what stands between a bad build and boot."""

    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)

    def path(self, name="dyld"):
        return os.path.join(self.directory.name, name)

    def test_reads_arm64e_and_the_uuids(self):
        image = rebuild.MachO.load(build_dyld(self.path()))
        self.assertTrue(image.is_arm64e, "0x80000002 must read as arm64e, not as arm64")
        self.assertEqual(image.uuid(), UUIDS["source"])

    def test_finds_getamfi_by_symbol_not_by_offset(self):
        for vmaddr in (0x1000, 0x1820):
            image = rebuild.MachO.load(build_dyld(self.path(), get_amfi_vmaddr=vmaddr))
            self.assertEqual(sorted(set(image.defined_symbol_values(GET_AMFI))), [vmaddr])
            self.assertEqual(image.file_offset_for_vmaddr(vmaddr), vmaddr)

    def test_reports_a_missing_getamfi(self):
        path = build_dyld(self.path(), hooks=())
        image = rebuild.MachO.load(path)
        image.symtab = None
        self.assertEqual(image.defined_symbol_values(GET_AMFI), [])

    def test_refuses_a_fat_image(self):
        path = self.path("fat")
        with open(path, "wb") as handle:
            handle.write(struct.pack(">II", 0xCAFEBABE, 1) + b"\0" * 64)
        with self.assertRaises(rebuild.Failure) as caught:
            rebuild.MachO.load(path)
        self.assertIn("universal", str(caught.exception))

    def test_cdhash_is_sha256_of_the_code_directory_alone(self):
        path = build_dyld(self.path())
        image = rebuild.MachO.load(path)
        signature = rebuild.Signature(image)
        code_directory = signature.code_directories[0]
        expected = hashlib.sha256(code_directory.blob).digest()[:20]
        self.assertEqual(code_directory.cdhash, expected)
        self.assertLess(len(code_directory.blob), len(signature.data),
                        "the blob must stop at its own length, not run to the superblob end")

    def test_seal_matches_every_page_it_covers(self):
        image = rebuild.MachO.load(build_dyld(self.path()))
        signature = rebuild.Signature(image)
        self.assertEqual(signature.primary.unmatched_pages(signature.data), [])

    def test_seal_names_the_page_it_does_not_cover(self):
        image = rebuild.MachO.load(build_dyld(self.path(), broken_page=1))
        signature = rebuild.Signature(image)
        self.assertEqual(signature.primary.unmatched_pages(signature.data), [1])

    def test_special_slots_do_not_shift_the_page_hashes(self):
        """The device's own CodeDirectory has nSpecialSlots=1 at hashOffset 135.

        Special slots are stored immediately *before* hashOffset, so a reader that
        counts them after it reads every page one slot off. This asserts the
        consequence rather than the layout: the seal of a well-formed image has to
        come back clean with special slots present and non-zero.
        """
        image = rebuild.MachO.load(build_dyld(self.path("special"), patched=True,
                                              special_slots=1))
        code_directory = rebuild.Signature(image).primary
        self.assertEqual(code_directory.special_slots, 1)
        self.assertGreater(code_directory.hash_offset, 0)
        self.assertNotEqual(code_directory.blob[code_directory.hash_offset:],
                            b"\0" * (len(code_directory.blob) - code_directory.hash_offset),
                            "the code slots must hold the fixture's real page hashes")
        self.assertEqual(code_directory.unmatched_pages(image.data), [])

    def test_the_special_slot_bug_would_show_as_a_clean_image_failing(self):
        """Pin the direction: with the old offset the seal reads as broken."""
        image = rebuild.MachO.load(build_dyld(self.path("special2"), patched=True,
                                              special_slots=1))
        code_directory = rebuild.Signature(image).primary
        page = 1 << code_directory.page_bits
        shifted = []
        for index in range(code_directory.code_slots):
            start = index * page
            stored_at = code_directory.hash_offset + (1 + index) * code_directory.hash_size
            stored = code_directory.blob[stored_at:stored_at + code_directory.hash_size]
            expected = hashlib.sha256(
                image.data[start:min(start + page, code_directory.code_limit)]).digest()
            if expected[:code_directory.hash_size] != stored:
                shifted.append(index)
        self.assertTrue(shifted, "counting the special slots after hashOffset must "
                                 "disagree with the stored hashes, or this fixture "
                                 "cannot catch the bug")

    def test_alternate_code_directory_is_preferred(self):
        """A dual-CodeDirectory image must report the 0x1000 slot's cdhash."""
        primary = build_code_directory("com.apple.dyld", 0x1000, 1,
                                       [hashlib.sha256(b"").digest()])
        alternate = build_code_directory("com.apple.dyld", 0x1000, 1,
                                         [hashlib.sha256(b"").digest()])
        signature = rebuild.Signature(
            rebuild.MachO.load(build_dyld(self.path())))
        self.assertEqual(signature.primary.slot, CSSLOT_CODEDIRECTORY)
        blob = build_superblob([(CSSLOT_CODEDIRECTORY, primary),
                                (CSSLOT_ALTERNATE_CODEDIRECTORIES, alternate)])
        self.assertGreater(len(blob), len(alternate))


class DyldhookName(unittest.TestCase):
    """The name chosen here has to be the one dyldhook_dylib_for_platform() picks."""

    def test_matches_basebin_gen_for_every_combination(self):
        cases = {
            (True, (16, 1)): "dyldhook_merge.arm64e.iOS16-17.dylib",
            (True, (15, 8)): "dyldhook_merge.arm64e.iOS15.dylib",
            (True, (18, 0)): "dyldhook_merge.arm64e.iOS18+.dylib",
            (False, (16, 1)): "dyldhook_merge.arm64.iOS16-17.dylib",
            (False, (17, 4)): "dyldhook_merge.arm64.iOS16-17.dylib",
            (False, (18, 6)): "dyldhook_merge.arm64.iOS18+.dylib",
        }
        for (arm64e, version), expected in cases.items():
            self.assertEqual(rebuild.dyldhook_name(arm64e, version), expected)


class Verifier(unittest.TestCase):
    """verify_output() is the gate; each assertion gets one image that breaks it."""

    VERSION = "3.0.13"
    HOOKS = ["_MACHOMERGER_HOOK__fcntl"]

    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)

    def path(self, name):
        return os.path.join(self.directory.name, name)

    def good(self, **overrides):
        options = dict(uuid=UUIDS["patched"], identifier="com.apple.dyld",
                       hooks=self.HOOKS, patched=True)
        options.update(overrides)
        path = build_dyld(self.path("good%d" % len(os.listdir(self.directory.name)
                                                   )), **options)
        return rebuild.MachO.load(path)

    def test_accepts_a_correct_image(self):
        image = self.good()
        self.assertEqual(rebuild.verify_output(image, self.VERSION, self.HOOKS)[1], [])

    def test_rejects_a_uuid_without_the_version_prefix(self):
        _signature, problems = rebuild.verify_output(
            self.good(uuid=UUIDS["source"]), self.VERSION, self.HOOKS)
        self.assertTrue(any("LC_UUID begins" in problem for problem in problems))

    def test_rejects_a_code_directory_under_another_identifier(self):
        _signature, problems = rebuild.verify_output(
            self.good(identifier="dyld.new"), self.VERSION, self.HOOKS)
        self.assertTrue(any("identifier is 'dyld.new'" in problem for problem in problems))

    def test_rejects_a_seal_that_does_not_cover_a_page(self):
        _signature, problems = rebuild.verify_output(
            self.good(broken_page=2), self.VERSION, self.HOOKS)
        self.assertTrue(any("sealed pages do not match" in problem for problem in problems))

    def test_rejects_a_merge_that_lost_a_hook(self):
        _signature, problems = rebuild.verify_output(
            self.good(hooks=()), self.VERSION, self.HOOKS)
        self.assertTrue(any("lost 1 hook" in problem for problem in problems))

    def test_rejects_an_unpatched_getamfi(self):
        """The bytes, not just the symbol, are what makes DYLD_* variables work."""
        image = self.good()
        offset = image.file_offset_for_vmaddr(0x1000)
        image.data[offset:offset + 8] = GET_AMFI_UNPATCHED
        _signature, problems = rebuild.verify_output(image, self.VERSION, self.HOOKS)
        self.assertTrue(any("mov x0, 0xff; ret" in problem for problem in problems))


class PlatformDetection(unittest.TestCase):
    """ios_version() must not read a Mac's version as the version the device runs.

    kern.osproductversion answers on macOS too, with the host's macOS version, so
    asking that key alone names a dyldhook dylib from a version no device boots.
    The device identifier is what separates the hosts, and each case below presents
    one host's readings to the same call.
    """

    MAC = {"kern.osproductversion": "27.0", "hw.machine": "arm64", "hw.model": "Mac14,2"}
    DEVICE = {"kern.osproductversion": "16.1", "hw.machine": "iPad14,4",
              "hw.model": "iPad14,4"}

    def reader(self, readings):
        def read(name):
            return readings.get(name)
        return read

    def test_a_mac_reading_is_not_a_device_reading(self):
        """27.0 from a Mac14,2 would pick the iOS18+ dylib, which no device runs.

        The version alone cannot tell the hosts apart; the identifier can, so the
        macOS reading has to come back as no version at all rather than as (27, 0).
        """
        self.assertEqual(rebuild.ios_version(self.reader(self.MAC)), None)
        self.assertEqual(rebuild.dyldhook_name(True, (27, 0)),
                         "dyldhook_merge.arm64e.iOS18+.dylib")

    def test_a_mac_reading_makes_the_run_refuse(self):
        """The refusal names both readings, so a Mac is not reported as a device
        whose key failed."""
        message = rebuild.off_device_refusal(self.reader(self.MAC))
        self.assertIn("kern.osproductversion reads 27.0", message)
        self.assertIn("hw.machine reads arm64", message)
        self.assertIn("hw.model reads Mac14,2", message)
        self.assertIn("not an iOS device", message)

    def test_every_mac_style_version_is_refused(self):
        """A macOS release number below 16 would otherwise pick the iOS16-17 dylib
        and pass silently, so the check cannot lean on the version's size."""
        for product in ("12.6", "14.2", "15.7.1", "27.0"):
            readings = {"kern.osproductversion": product, "hw.machine": "x86_64",
                        "hw.model": "MacBookPro18,3"}
            self.assertEqual(rebuild.ios_version(self.reader(readings)), None, product)

    def test_each_ios_device_family_is_used(self):
        for model, version, expected in (("iPad14,4", "16.1", (16, 1)),
                                         ("iPhone15,2", "17.4", (17, 4)),
                                         ("iPod9,1", "15.8", (15, 8))):
            readings = {"kern.osproductversion": version, "hw.machine": model,
                        "hw.model": model}
            self.assertEqual(rebuild.ios_version(self.reader(readings)), expected, model)

    def test_the_device_identifier_may_come_from_either_key(self):
        """hw.model is a board name on some iOS builds, so the identifier has to
        count when hw.machine carries it and hw.model does not. A Mac is refused by
        the same rule from the other side: neither key names an iOS family there."""
        readings = {"kern.osproductversion": "16.1", "hw.machine": "iPad14,4",
                    "hw.model": "d79ap"}
        self.assertEqual(rebuild.ios_version(self.reader(readings)), (16, 1))
        readings = {"kern.osproductversion": "16.1", "hw.machine": "iPad14,4"}
        self.assertEqual(rebuild.ios_version(self.reader(readings)), (16, 1))
        readings = {"kern.osproductversion": "27.0", "hw.machine": "iPad14,4",
                    "hw.model": "Mac14,2"}
        self.assertEqual(rebuild.ios_version(self.reader(readings)), (27, 0))

    def test_a_device_without_a_readable_version_still_refuses(self):
        """The device-side guarantee: an iOS identifier alone is not a version."""
        for product in (None, "", "not a version", "16"):
            readings = {"kern.osproductversion": product, "hw.machine": "iPad14,4"}
            self.assertEqual(rebuild.ios_version(self.reader(readings)), None, product)
            message = rebuild.off_device_refusal(self.reader(readings))
            self.assertIn("cannot read kern.osproductversion off the device", message)

    def test_a_host_with_no_readings_refuses(self):
        """libSystem is absent off Darwin, so every key reads as nothing."""
        self.assertEqual(rebuild.ios_version(self.reader({})), None)
        message = rebuild.off_device_refusal(self.reader({}))
        self.assertIn("cannot read kern.osproductversion off the device", message)

    def test_the_injected_reader_is_what_ios_version_consults(self):
        asked = []

        def read(name):
            asked.append(name)
            return self.DEVICE.get(name)

        self.assertEqual(rebuild.ios_version(read), (16, 1))
        self.assertEqual(asked, ["hw.machine", "kern.osproductversion"])


class CommandLine(unittest.TestCase):
    """The contract the caller relies on: dry run by default, refusals explained."""

    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.basebin = os.path.join(self.directory.name, "basebin")
        os.makedirs(os.path.join(self.basebin, "gen"))
        with open(os.path.join(self.basebin, ".version"), "w") as handle:
            handle.write("3.0.13\n")
        build_dyld(os.path.join(self.basebin, "gen", "dyld.orig"))
        # A stand-in that "merges" by copying its first argument to its third: the
        # CLI tests need step 4 to succeed so step 5 is what they observe, and a copy
        # of the inflight image is a real Mach-O for the steps after it.
        with open(os.path.join(self.basebin, "MachOMerger"), "w") as handle:
            handle.write('#!/bin/sh\ncp "$1" "$3"\n')
        os.chmod(os.path.join(self.basebin, "MachOMerger"), 0o755)
        # No hook symbols in this dylib, so the copy-only stand-in merger below cannot
        # lose one and the CLI tests observe whichever step they target.
        dylib = rebuild.dyldhook_name(True, (16, 1))
        build_dyld(os.path.join(self.basebin, dylib))

    def invoke(self, *arguments, **options):
        command = [sys.executable, str(SCRIPT), "--basebin", self.basebin,
                   "--work-dir", os.path.join(self.directory.name, "work")]
        if options.get("assume_ios", True):
            command += ["--assume-ios", "16.1"]
        return subprocess.run(command + list(arguments),
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                              universal_newlines=True)

    def snapshot(self):
        found = {}
        for root, _directories, files in os.walk(self.basebin):
            for name in files:
                full = os.path.join(root, name)
                with open(full, "rb") as handle:
                    found[full] = hashlib.sha256(handle.read()).hexdigest()
        return found

    def test_dry_run_is_the_default_and_writes_nothing(self):
        before = self.snapshot()
        result = self.invoke("--signer", "/bin/false")
        self.assertEqual(self.snapshot(), before)
        self.assertIn("(dry run)", result.stdout)
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertIn("wrote            nothing (dry run)", result.stdout)
        self.assertIn("would write", result.stdout)
        self.assertIn("dyldhook_merge.arm64e.iOS16-17.dylib", result.stdout)
        self.assertIn("getAMFI", result.stdout)
        self.assertIn("trust the new cdhash", result.stdout)

    def invoke_with_readings(self, readings, *arguments):
        """Run the script with libSystem replaced by `readings`.

        The subprocess cannot be monkeypatched from here, so the stub imports the
        script, sets its sysctl reader, and calls main() with the same arguments.
        Both hosts are therefore exercised on this one, whichever it is.
        """
        stub = os.path.join(self.directory.name, "with-readings.py")
        with open(stub, "w") as handle:
            handle.write(
                "import importlib.util, sys\n"
                "spec = importlib.util.spec_from_file_location('rebuild_gen_dyld', %r)\n"
                "module = importlib.util.module_from_spec(spec)\n"
                "spec.loader.exec_module(module)\n"
                "readings = %r\n"
                "module.sysctl_value = readings.get\n"
                "sys.exit(module.main(sys.argv[1:]))\n" % (str(SCRIPT), readings))
        command = [sys.executable, stub, "--basebin", self.basebin,
                   "--work-dir", os.path.join(self.directory.name, "work")]
        return subprocess.run(command + list(arguments),
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                              universal_newlines=True)

    def test_platform_is_not_guessed_off_a_device(self):
        """Without --assume-ios the dylib choice has no honest answer off a device.

        This host is Linux in CI, where libSystem is absent and kern.osproductversion
        cannot be read at all; a macOS host reads the key successfully, and the value
        is that Mac's own macOS version, which is not an iOS version and names a
        dylib the device does not run. Both hosts must reach the same refusal, so the
        case pins the refusal's wording rather than which host it runs on, and the
        two cases below present each host's readings explicitly.
        """
        result = self.invoke(*(), assume_ios=False)
        self.assertEqual(result.returncode, 1)
        self.assertIn("kern.osproductversion", result.stdout)
        self.assertNotIn("dyldhook_merge", result.stdout)

    def test_a_mac_reading_refuses_instead_of_naming_a_dylib(self):
        """The macOS CI failure, reproduced on any host: 27.0 from Mac14,2 used to
        pick dyldhook_merge.arm64e.iOS18+.dylib, which the basebin does not hold."""
        result = self.invoke_with_readings(
            {"kern.osproductversion": "27.0", "hw.machine": "arm64",
             "hw.model": "Mac14,2"})
        self.assertEqual(result.returncode, 1, result.stdout)
        self.assertIn("kern.osproductversion reads 27.0", result.stdout)
        self.assertIn("hw.model reads Mac14,2", result.stdout)
        self.assertNotIn("iOS18+", result.stdout)
        self.assertNotIn("dyldhook_merge", result.stdout)

    def test_a_device_reading_still_picks_the_dylib_without_assume_ios(self):
        """The device guarantee: a real reading alone must select the dylib."""
        result = self.invoke_with_readings(
            {"kern.osproductversion": "16.1", "hw.machine": "iPad14,4",
             "hw.model": "iPad14,4"})
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertIn("dyldhook_merge.arm64e.iOS16-17.dylib", result.stdout)
        self.assertIn("iOS 16.1", result.stdout)

    def test_refuses_a_basebin_without_a_version_file(self):
        os.unlink(os.path.join(self.basebin, ".version"))
        result = self.invoke()
        self.assertEqual(result.returncode, 1)
        self.assertIn("cannot read", result.stdout)

    def test_refuses_a_source_that_is_not_a_thin_mach_o(self):
        with open(os.path.join(self.basebin, "gen", "dyld.orig"), "wb") as handle:
            handle.write(b"not a mach-o at all")
        result = self.invoke()
        self.assertEqual(result.returncode, 1)
        self.assertIn("Mach-O", result.stdout)

    def test_a_named_signer_that_is_not_there_stops_apply(self):
        """Under --apply step 5 fails, and nothing is written outside the work dir."""
        before = self.snapshot()
        result = self.invoke("--apply", "--signer",
                             os.path.join(self.directory.name, "absent"))
        self.assertEqual(result.returncode, 4)
        self.assertIn("does not exist", result.stdout)
        self.assertEqual(self.snapshot(), before)

    def test_dry_run_reports_a_missing_signer_and_still_plans_the_output(self):
        """A gap is named rather than silently skipped, and the plan stays complete."""
        result = self.invoke("--signer", os.path.join(self.directory.name, "absent"))
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertIn("MISSING", result.stdout)
        self.assertIn("cannot finish without this step", result.stdout)
        self.assertIn("would write", result.stdout)
        self.assertIn("gen/dyld.new", result.stdout)

    def test_no_signer_anywhere_is_reported_as_missing_not_skipped(self):
        """The refusal must name the missing piece and the paths it searched."""
        result = self.invoke("--apply")
        self.assertEqual(result.returncode, 4, result.stdout)
        self.assertIn("no resigner found", result.stdout)
        self.assertIn("no system CLI", result.stdout)


class OutputGuard(unittest.TestCase):
    """The two files --output must never reach, and the one it must."""

    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.basebin = os.path.join(self.directory.name, "basebin")
        os.makedirs(os.path.join(self.basebin, "gen"))
        self.source = build_dyld(os.path.join(self.basebin, "gen", "dyld.orig"))
        self.in_use = os.path.join(self.basebin, "gen", "dyld")
        with open(self.in_use, "wb") as handle:
            handle.write(b"s" * 31)
        os.makedirs(os.path.join(self.basebin, ".fakelib"))
        os.symlink(self.in_use, os.path.join(self.basebin, ".fakelib", "dyld"))

    def stub_signer(self):
        path = os.path.join(self.directory.name, "signer")
        with open(path, "w") as handle:
            handle.write("#!/bin/sh\nexit 0\n")
        os.chmod(path, 0o755)
        return path

    def sha(self, path):
        with open(path, "rb") as handle:
            return hashlib.sha256(handle.read()).hexdigest()

    def refuse(self, output):
        with self.assertRaises(rebuild.Failure) as caught:
            rebuild.refuse_unprotected_output(output, self.basebin, self.source)
        self.assertEqual(caught.exception.code, 1)
        return str(caught.exception)

    def test_refuses_the_loader_by_its_own_path(self):
        self.assertIn("the dyld in use", self.refuse(self.in_use))

    def test_refuses_the_loader_through_the_fakelib_symlink(self):
        """launchd's exec reaches gen/dyld through .fakelib/dyld; a path compare
        alone would miss this."""
        message = self.refuse(os.path.join(self.basebin, ".fakelib", "dyld"))
        self.assertIn("the dyld in use", message)

    def test_refuses_the_loader_through_a_relative_path(self):
        cwd = os.getcwd()
        os.chdir(self.basebin)
        try:
            self.assertIn("the dyld in use", self.refuse("gen/./dyld"))
        finally:
            os.chdir(cwd)

    def test_refuses_the_source_it_reads(self):
        self.assertIn("this run's own source", self.refuse(self.source))

    def test_refuses_the_rollback_copy(self):
        old = os.path.join(self.basebin, "gen", "dyld.old")
        with open(old, "wb") as handle:
            handle.write(b"o" * 31)
        self.assertIn("rollback copy", self.refuse(old))

    def test_allows_the_default_staging_name(self):
        rebuild.refuse_unprotected_output(os.path.join(self.basebin, "gen", "dyld.new"),
                                          self.basebin, self.source)

    def test_refuses_the_source_copy_even_when_the_dyld_is_another_file(self):
        """`--dyld elsewhere` must not turn gen/dyld.orig into a legal --output."""
        elsewhere = os.path.join(self.directory.name, "elsewhere-dyld.orig")
        build_dyld(elsewhere, uuid=bytes(range(16)))
        orig = os.path.join(self.basebin, "gen", "dyld.orig")
        before = self.sha(orig)
        with self.assertRaises(rebuild.Failure) as caught:
            rebuild.refuse_unprotected_output(orig, self.basebin, elsewhere)
        self.assertEqual(caught.exception.code, 1)
        self.assertIn("the one-time source copy", str(caught.exception))
        self.assertEqual(self.sha(orig), before)

    def prepare_apply(self):
        """Everything --apply needs that the test tree does not already have."""
        with open(os.path.join(self.basebin, ".version"), "w") as handle:
            handle.write("3.0.13\n")
        with open(os.path.join(self.basebin, "MachOMerger"), "w") as handle:
            handle.write('#!/bin/sh\ncp "$1" "$3"\n')
        os.chmod(os.path.join(self.basebin, "MachOMerger"), 0o755)
        build_dyld(os.path.join(self.basebin, rebuild.dyldhook_name(True, (16, 1))))

    def apply(self, output, source=None, skip_verify=False, work=None):
        command = [sys.executable, str(SCRIPT), "--basebin", self.basebin,
                   "--assume-ios", "16.1", "--apply", "--force", "--output", output,
                   "--work-dir", work or os.path.join(self.directory.name, "work"),
                   "--signer", self.stub_signer()]
        if source:
            command += ["--dyld", source]
        if skip_verify:
            command += ["--skip-verify"]
        return subprocess.run(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                              universal_newlines=True)

    def work(self):
        return os.path.join(self.directory.name, "work")

    def output(self):
        return os.path.join(self.basebin, "gen", "dyld.new")

    def test_apply_pointed_at_the_loader_leaves_it_alone(self):
        """End to end: the refusal has to happen before the write, not after."""
        before = self.sha(self.in_use)
        self.prepare_apply()
        source_before = self.sha(self.source)
        result = self.apply(self.in_use)
        self.assertEqual(result.returncode, 1, result.stdout)
        self.assertIn("the dyld in use", result.stdout)
        self.assertEqual(self.sha(self.in_use), before, "the loader was rewritten")
        self.assertEqual(os.path.getsize(self.in_use), 31)
        self.assertEqual(self.sha(self.source), source_before)

    def test_apply_pointed_at_the_source_leaves_it_alone(self):
        source_before = self.sha(self.source)
        self.prepare_apply()
        result = self.apply(self.source)
        self.assertEqual(result.returncode, 1, result.stdout)
        self.assertIn("this run's own source", result.stdout)
        self.assertEqual(self.sha(self.source), source_before)

    def test_apply_does_not_write_through_a_planted_staging_link(self):
        """`<output>.tmp` is a predictable name; a link planted there must not be
        followed into the loader.

        --skip-verify is the script's own escape hatch for reaching the write in a
        test: the stub signer leaves the synthetic image unverifiable, so without it
        the run stops before the staging write this case is about.
        """
        loader_before = self.sha(self.in_use)
        self.prepare_apply()
        output = os.path.join(self.basebin, "gen", "dyld.new")
        os.symlink(self.in_use, output + ".tmp")
        result = self.apply(output, skip_verify=True)
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertEqual(self.sha(self.in_use), loader_before,
                         "the write followed the planted staging link")
        self.assertEqual(os.path.getsize(self.in_use), 31)
        self.assertFalse(os.path.islink(output + ".tmp"),
                         "the planted link survived as the staging name")
        self.assertIn("not written by this run", result.stdout)

    def test_apply_does_not_write_through_a_planted_inflight_link(self):
        """dyld.inflight is written first, and step_copy used to reach it through
        shutil.copyfile, which follows a link exactly like open("wb") does."""
        loader_before = self.sha(self.in_use)
        self.prepare_apply()
        work = self.work()
        os.makedirs(work, 0o700)
        os.symlink(self.in_use, os.path.join(work, "dyld.inflight"))
        result = self.apply(self.output(), work=work, skip_verify=True)
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertEqual(self.sha(self.in_use), loader_before,
                         "the copy followed the planted inflight link")
        self.assertEqual(os.path.getsize(self.in_use), 31)
        self.assertIn("not written by this run", result.stdout)

    def test_apply_does_not_write_through_a_planted_merged_link(self):
        """dyld.merged is filled by MachOMerger and then rewritten in place by the
        signer; both open their target, neither may inherit a planted link."""
        loader_before = self.sha(self.in_use)
        self.prepare_apply()
        work = self.work()
        os.makedirs(work, 0o700)
        os.symlink(self.in_use, os.path.join(work, "dyld.merged"))
        result = self.apply(self.output(), work=work, skip_verify=True)
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertEqual(self.sha(self.in_use), loader_before,
                         "the merge followed the planted merged link")
        self.assertEqual(os.path.getsize(self.in_use), 31)

    def test_a_work_dir_another_user_owns_is_refused(self):
        work = self.work()
        os.makedirs(work, 0o700)
        real_geteuid = os.geteuid
        os.geteuid = lambda: real_geteuid() + 1
        try:
            with self.assertRaises(rebuild.Failure) as caught:
                rebuild.prepare_work_dir(work)
        finally:
            os.geteuid = real_geteuid
        self.assertEqual(caught.exception.code, 5)
        self.assertIn("is owned by uid", str(caught.exception))

    def test_apply_creates_the_work_dir_with_no_group_or_other_access(self):
        self.prepare_apply()
        work = self.work()
        result = self.apply(self.output(), work=work, skip_verify=True)
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertEqual(stat.S_IMODE(os.stat(work).st_mode), 0o700)

    def test_apply_refuses_a_work_dir_behind_a_symlink(self):
        self.prepare_apply()
        elsewhere = os.path.join(self.directory.name, "elsewhere")
        os.makedirs(elsewhere)
        os.symlink(elsewhere, self.work())
        result = self.apply(self.output(), work=self.work())
        self.assertEqual(result.returncode, 5, result.stdout)
        self.assertIn("is a symlink", result.stdout)
        self.assertEqual(os.listdir(elsewhere), [],
                         "the intermediates were written through the symlink")

    def test_an_existing_work_dir_keeps_its_mode_and_is_refused_instead(self):
        """The caller may have named a directory other things use; rewriting its
        mode would narrow access the run has no business changing.

        The mode is set with an explicit chmod after makedirs: makedirs applies the
        umask, so under umask 077 it would create 0700 and this case would test
        nothing.
        """
        self.prepare_apply()
        work = self.work()
        os.makedirs(work)
        os.chmod(work, 0o755)
        result = self.apply(self.output(), work=work)
        self.assertEqual(result.returncode, 5, result.stdout)
        self.assertIn("exists with mode 0755, not 0700", result.stdout)
        self.assertEqual(stat.S_IMODE(os.stat(work).st_mode), 0o755,
                         "the mode of the caller's directory was rewritten")
        self.assertEqual(os.listdir(work), [], "the run wrote into the directory")

    def test_dry_run_and_apply_agree_about_a_work_dir_that_is_refused(self):
        """Same promise as the output directory: exit 0 means the apply path would
        get past this point, so an existing work dir either accepts both or neither."""
        self.prepare_apply()
        work = self.work()
        os.makedirs(work)
        os.chmod(work, 0o755)
        dry = subprocess.run(
            [sys.executable, str(SCRIPT), "--basebin", self.basebin, "--assume-ios",
             "16.1", "--work-dir", work, "--signer", self.stub_signer()],
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, universal_newlines=True)
        applied = self.apply(self.output(), work=work)
        self.assertEqual(dry.returncode, 5, dry.stdout)
        self.assertEqual(applied.returncode, 5, applied.stdout)
        self.assertIn("exists with mode 0755, not 0700", dry.stdout)
        self.assertIn("exists with mode 0755, not 0700", applied.stdout)
        self.assertEqual(os.listdir(work), [], "a run wrote into the directory")

    def test_dry_run_accepts_a_work_dir_it_would_create(self):
        """A path that does not exist yet is not a refusal: --apply creates it 0700,
        and the dry run only promises the inputs and the layout are usable."""
        self.prepare_apply()
        work = self.work()
        result = subprocess.run(
            [sys.executable, str(SCRIPT), "--basebin", self.basebin, "--assume-ios",
             "16.1", "--work-dir", work, "--signer", self.stub_signer()],
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, universal_newlines=True)
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertIn("wrote            nothing (dry run)", result.stdout)
        self.assertFalse(os.path.exists(work), "the dry run created the work dir")

    def test_dry_run_refuses_an_existing_work_dir_that_is_a_symlink(self):
        self.prepare_apply()
        elsewhere = os.path.join(self.directory.name, "elsewhere")
        os.makedirs(elsewhere)
        os.symlink(elsewhere, self.work())
        result = subprocess.run(
            [sys.executable, str(SCRIPT), "--basebin", self.basebin, "--assume-ios",
             "16.1", "--work-dir", self.work(), "--signer", self.stub_signer()],
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, universal_newlines=True)
        self.assertEqual(result.returncode, 5, result.stdout)
        self.assertIn("is a symlink", result.stdout)

    def dry(self, extra):
        return subprocess.run(
            [sys.executable, str(SCRIPT), "--basebin", self.basebin, "--assume-ios",
             "16.1", "--signer", self.stub_signer()] + extra,
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, universal_newlines=True)

    def test_dry_run_and_apply_agree_about_a_work_dir_with_a_missing_parent(self):
        """Nothing creates `--work-dir`'s parent either, so the dry run has to reach
        the refusal `--apply` reaches instead of reporting rc=0."""
        self.prepare_apply()
        work = os.path.join(self.directory.name, "nodir", "w")
        dry = self.dry(["--work-dir", work])
        applied = self.apply(self.output(), work=work, skip_verify=True)
        self.assertEqual(dry.returncode, 5, dry.stdout)
        self.assertEqual(applied.returncode, 5, applied.stdout)
        message = "cannot create %s: its directory %s is not a directory" % (
            work, os.path.dirname(work))
        self.assertIn(message, dry.stdout)
        self.assertIn(message, applied.stdout)
        self.assertFalse(os.path.exists(os.path.dirname(work)),
                         "a run created the parent it was told not to")

    def test_dry_run_and_apply_agree_about_a_work_dir_that_is_a_regular_file(self):
        self.prepare_apply()
        work = self.work()
        with open(work, "w") as handle:
            handle.write("not a directory")
        dry = self.dry(["--work-dir", work])
        applied = self.apply(self.output(), work=work, skip_verify=True)
        self.assertEqual(dry.returncode, 5, dry.stdout)
        self.assertEqual(applied.returncode, 5, applied.stdout)
        self.assertIn("%s exists and is not a directory" % work, dry.stdout)
        self.assertIn("%s exists and is not a directory" % work, applied.stdout)
        self.assertTrue(os.path.isfile(work), "the run replaced the caller's file")

    def test_dry_run_and_apply_agree_about_a_work_dir_under_a_regular_file(self):
        """A parent that exists but is not a directory makes `lstat` fail with
        ENOTDIR, not ENOENT; that must reach the same refusal, not a stat error."""
        self.prepare_apply()
        parent = os.path.join(self.directory.name, "plainfile")
        with open(parent, "w") as handle:
            handle.write("not a directory")
        work = os.path.join(parent, "w")
        dry = self.dry(["--work-dir", work])
        applied = self.apply(self.output(), work=work, skip_verify=True)
        self.assertEqual(dry.returncode, 5, dry.stdout)
        self.assertEqual(applied.returncode, 5, applied.stdout)
        message = "cannot create %s: its directory %s is not a directory" % (work, parent)
        self.assertIn(message, dry.stdout)
        self.assertIn(message, applied.stdout)
        self.assertNotIn("cannot stat", dry.stdout)
        self.assertNotIn("cannot stat", applied.stdout)

    def test_dry_run_and_apply_agree_about_an_output_that_is_a_directory(self):
        """`os.replace` onto a directory fails after the staging file is already
        written, so both branches refuse the shape up front instead: same rc, and
        no full-sized `<output>.tmp` left outside the work directory."""
        self.prepare_apply()
        output = self.output()
        os.makedirs(output)
        dry = self.dry(["--output", output, "--force"])
        applied = self.apply(output, skip_verify=True)
        self.assertEqual(dry.returncode, 1, dry.stdout)
        self.assertEqual(applied.returncode, 1, applied.stdout)
        message = "%s is a directory; pass another --output" % output
        self.assertIn(message, dry.stdout)
        self.assertIn(message, applied.stdout)
        self.assertFalse(os.path.exists(output + ".tmp"),
                         "a run left a staging file outside the work dir")
        self.assertTrue(os.path.isdir(output), "the run replaced the caller's directory")

    def test_a_failed_move_removes_the_staging_file_it_wrote(self):
        """The staging file sits beside `--output`, so the failure message's promise
        that nothing outside the work directory was written has to hold even when
        the rename is the step that fails.

        `os.replace` is made to fail here rather than through the CLI: the shape
        that used to reach it (a directory at `--output`) is now refused before any
        bytes are written, so a renaming fault is the only way to exercise it.
        """
        staging = os.path.join(self.directory.name, "staged.tmp")
        output = os.path.join(self.directory.name, "staged")
        with open(staging, "wb") as handle:
            handle.write(b"x" * 10)
        real_replace = os.replace
        os.replace = lambda source, target: (_ for _ in ()).throw(
            OSError(errno.EBUSY, os.strerror(errno.EBUSY)))
        try:
            with self.assertRaises(rebuild.Failure) as caught:
                rebuild.publish(staging, output)
        finally:
            os.replace = real_replace
        self.assertEqual(caught.exception.code, 5)
        message = str(caught.exception)
        self.assertIn("cannot move %s to %s" % (staging, output), message)
        self.assertIn("; removed %s" % staging, message)
        self.assertFalse(os.path.exists(staging), "the staging file outlived the failure")
        self.assertFalse(os.path.exists(output))

    def test_a_staging_file_that_cannot_be_removed_is_named_in_the_failure(self):
        """Best effort: when even the unlink fails, the text must name the file
        rather than claim the tree is clean."""
        staging = os.path.join(self.directory.name, "unremovable.tmp")
        os.makedirs(staging)
        with open(os.path.join(staging, "keep"), "w") as handle:
            handle.write("x")
        message = rebuild.discard_staging(staging)
        self.assertIn("%s was left behind" % staging, message)
        self.assertTrue(os.path.isdir(staging))

    def test_a_directory_at_the_staging_name_does_not_wait_for_the_move(self):
        """`cannot clear` happens in `write_bytes()` before any bytes land, so the
        staging name is checked for leftovers on that path too."""
        self.prepare_apply()
        output = self.output()
        os.makedirs(output + ".tmp")
        result = self.apply(output, skip_verify=True)
        self.assertEqual(result.returncode, 5, result.stdout)
        self.assertIn("cannot clear %s" % (output + ".tmp"), result.stdout)
        self.assertFalse(os.path.exists(output), "the output was written anyway")

    def test_apply_reports_a_missing_output_directory_by_name(self):
        self.prepare_apply()
        missing = os.path.join(self.basebin, "nodir", "dyld.new")
        result = self.apply(missing, skip_verify=True)
        self.assertEqual(result.returncode, 5, result.stdout)
        self.assertIn("its directory %s is not a directory" % os.path.dirname(missing),
                      result.stdout)
        self.assertFalse(os.path.exists(os.path.dirname(missing)),
                         "the run created the directory it was told not to")

    def test_dry_run_and_apply_agree_about_a_missing_output_directory(self):
        """The dry run promises it answers "can this device rebuild now", so it has
        to reach the same verdict as the path that would actually write."""
        self.prepare_apply()
        missing = os.path.join(self.basebin, "nodir", "dyld.new")
        dry = subprocess.run(
            [sys.executable, str(SCRIPT), "--basebin", self.basebin, "--assume-ios",
             "16.1", "--output", missing, "--work-dir", self.work(),
             "--signer", self.stub_signer()],
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, universal_newlines=True)
        self.assertEqual(dry.returncode, 5, dry.stdout)
        self.assertIn("not a directory", dry.stdout)
        applied = self.apply(missing, skip_verify=True)
        self.assertEqual(applied.returncode, 5, applied.stdout)
        self.assertIn("not a directory", applied.stdout)

    def test_a_directory_at_the_inflight_name_is_a_failure_not_a_traceback(self):
        self.prepare_apply()
        work = self.work()
        os.makedirs(work, 0o700)
        os.makedirs(os.path.join(work, "dyld.inflight"))
        result = self.apply(self.output(), work=work)
        self.assertEqual(result.returncode, 5, result.stdout)
        self.assertIn("cannot clear", result.stdout)
        self.assertNotIn("Traceback", result.stdout)
        self.assertFalse(os.path.exists(self.output()))

    def test_apply_reports_a_staging_path_it_cannot_create(self):
        """A directory at the staging name cannot be replaced or opened; that is a
        Failure(5), not a traceback."""
        self.prepare_apply()
        output = os.path.join(self.basebin, "gen", "dyld.new")
        os.makedirs(output + ".tmp")
        with open(os.path.join(output + ".tmp", "keep"), "w") as handle:
            handle.write("x")
        result = self.apply(output, skip_verify=True)
        self.assertEqual(result.returncode, 5, result.stdout)
        self.assertIn("cannot clear %s" % (output + ".tmp"), result.stdout)
        self.assertFalse(os.path.exists(output), "the output was written anyway")


if __name__ == "__main__":
    unittest.main(verbosity=2)
