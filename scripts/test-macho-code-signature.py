#!/usr/bin/env python3
"""Regression tests for scripts/macho-code-signature.py.

STEP 6 of package-webkit-device-deb.sh brackets the signing pass with `survey` and `compare`, so
the readings are only worth something when the tool refuses the runs where it read nothing. Before
this suite, four input shapes went through silently:

  `survey /nonexistent-xyz` walked an iterator with zero entries and exited 0 with no output, so a
  root spelled wrong was indistinguishable from a clean payload;
  `survey <empty dir>` did the same, which is the shape a signer that never touched the payload
  produces, and the run reported success having read no signature at all;
  `compare --before /nonexistent-xyz` raised FileNotFoundError from `open` instead of naming the
  file it could not read;
  `compare --before <non-UTF-8 file>` raised UnicodeDecodeError, which is not an OSError, so the
  first fix for the line above still let it reach the caller as a traceback with exit 1.

Each case runs the real script in a subprocess, because the defect is in the exit path and an
in-process import would not see it. Every fixture lives in a TemporaryDirectory, so nothing here
writes to the checkout, and `dopamine-basebin/macho_fixture.py` builds the Mach-O images, so no
clang, SDK or device is needed.

The positive cases are asserted too, because a checker that fails everything proves nothing: a tree
holding a signed image must survey, an image carrying no signature must still get an absent row and
exit 0, a seal that covers its image must read as valid, and comparing a survey against itself must
pass with the note that the run cannot tell a signer ran.  The absent-row case pins behaviour that
already held at main, so it guards the docstring's distinction between reading no image and reading
an unsigned one rather than a fix from this branch.

Usage: python3 scripts/test-macho-code-signature.py
"""
from __future__ import annotations

import hashlib
import struct
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCRIPT = HERE / "macho-code-signature.py"

sys.path.insert(0, str(HERE.parent / "dopamine-basebin"))

from macho_fixture import build_macho  # noqa: E402

MH_MAGIC_64 = 0xFEEDFACF
LC_CODE_SIGNATURE = 0x1D
CSMAGIC_EMBEDDED_SIGNATURE = 0xFADE0CC0
CSMAGIC_CODEDIRECTORY = 0xFADE0C02
CODE_LIMIT = 48  # the header plus the one load command; the signature starts there
PAGE_SIZE = 0x1000
# Bytes that are not UTF-8. `readlines` raises `UnicodeDecodeError` on them rather than `OSError`,
# which is a second way for the --before file to be unreadable and used to escape the exit code as
# a traceback.
NOT_UTF8 = b"\xff\xfe\x00bad"

failures: list[str] = []


def run(*argv: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run([sys.executable, str(SCRIPT), *argv],
                          capture_output=True, text=True, timeout=60)


def check(label: str, problems: list[str], detail: str = "") -> None:
    if problems:
        failures.append(f"{label}: {'; '.join(problems)}\n{detail}")
        return
    print(f"PASS {label}")


def sealed_image() -> bytes:
    """One thin Mach-O whose SHA-1 CodeDirectory covers every byte before the signature.

    Encoded here rather than taken from macho_fixture.py because that encoder zero-fills the
    CodeDirectory's hashOffset, nCodeSlots and codeLimit: its images survey as `broken` by design,
    which is what the trustcache suite wants and what the `valid` reading here cannot use.
    """
    covered = struct.pack("<IiiIIIII", MH_MAGIC_64, 0x0100000C, 2, 6, 1, 16, 0, 0)
    # The signature has to reach the end of the file, so its size is known before it is written:
    # the index entry points past the superblob header at the CodeDirectory's own offset.
    digest_slots = CODE_LIMIT // PAGE_SIZE + (1 if CODE_LIMIT % PAGE_SIZE else 0)
    directory_length = 44 + digest_slots * 20
    signature_length = 12 + 8 + directory_length
    covered += struct.pack("<IIII", LC_CODE_SIGNATURE, 16, CODE_LIMIT, signature_length)
    digest = hashlib.sha1(covered[:CODE_LIMIT]).digest()
    directory = struct.pack(
        ">IIIIIIIIIBBBBI",
        CSMAGIC_CODEDIRECTORY, directory_length, 0x20400, 0, 44, directory_length, 0,
        digest_slots, CODE_LIMIT, 20, 1, 0, 12, 0,
    ) + b"".join([digest] * digest_slots)
    superblob = struct.pack(">III", CSMAGIC_EMBEDDED_SIGNATURE,
                            12 + 8 + directory_length, 1)
    superblob += struct.pack(">II", 0, 20) + directory
    if len(covered) + len(superblob) != CODE_LIMIT + signature_length:
        raise AssertionError("fixture sizes drifted from the plan")
    return covered + superblob


def write_tree(root: Path, images: dict[str, bytes], extra: dict[str, str] | None = None) -> Path:
    for relative, data in images.items():
        destination = root / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(data)
    for relative, text in (extra or {}).items():
        destination = root / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_text(text, encoding="utf-8")
    return root


def case_missing_root() -> None:
    """A root that is not there has to be named, because os.walk answers it with an empty walk."""
    with tempfile.TemporaryDirectory() as work:
        absent = Path(work) / "nonexistent-xyz"
        result = run("survey", str(absent))
    problems = []
    if result.returncode != 2:
        problems.append(f"exit {result.returncode}, expected 2")
    if str(absent) not in result.stderr:
        problems.append("stderr does not name the missing root")
    if result.stdout:
        problems.append("a failed survey printed rows")
    if "Traceback" in result.stdout + result.stderr:
        problems.append("the failure is an uncaught traceback")
    check("survey of a missing root exits 2 naming it", problems, result.stderr)


def case_root_is_a_file() -> None:
    """The same guard answers a path that exists and is not a directory, which os.walk also skips."""
    with tempfile.TemporaryDirectory() as work:
        regular = Path(work) / "payload.tar"
        regular.write_bytes(b"not a directory")
        result = run("survey", str(regular))
    problems = []
    if result.returncode != 2:
        problems.append(f"exit {result.returncode}, expected 2")
    if str(regular) not in result.stderr:
        problems.append("stderr does not name the path")
    if "Traceback" in result.stdout + result.stderr:
        problems.append("the failure is an uncaught traceback")
    check("survey of a path that is not a directory exits 2 naming it", problems, result.stderr)


def case_empty_root() -> None:
    """An existing root with nothing under it is the shape a signer that did nothing leaves."""
    with tempfile.TemporaryDirectory() as work:
        result = run("survey", work)
    problems = []
    if result.returncode != 2:
        problems.append(f"exit {result.returncode}, expected 2: an empty reading is not a pass")
    if result.stdout:
        problems.append("a failed survey printed rows")
    if "no signed image was read" not in result.stderr:
        problems.append("stderr does not say that no signed image was read")
    if work not in result.stderr:
        problems.append("stderr does not name the root")
    if "Traceback" in result.stdout + result.stderr:
        problems.append("the failure is an uncaught traceback")
    check("survey of an empty root exits 2 saying no signature was read", problems, result.stderr)


def case_root_with_no_macho() -> None:
    """A payload of plain files reads no image, so the survey cannot vouch for the signing pass."""
    with tempfile.TemporaryDirectory() as work:
        write_tree(Path(work), {}, {"README.txt": "no images here\n"})
        result = run("survey", work)
    problems = []
    if result.returncode != 2:
        problems.append(f"exit {result.returncode}, expected 2")
    if "no signed image was read" not in result.stderr:
        problems.append("stderr does not say that no signed image was read")
    check("survey of a root holding no Mach-O image exits 2", problems, result.stderr)


def case_missing_before_survey() -> None:
    """compare has to name the --before file, and must not reach open's traceback."""
    with tempfile.TemporaryDirectory() as work:
        absent = Path(work) / "nonexistent-xyz"
        write_tree(Path(work), {"payload/Image.dylib": build_macho(("code",))})
        result = run("compare", "--before", str(absent), str(Path(work) / "payload"))
    problems = []
    if result.returncode != 2:
        problems.append(f"exit {result.returncode}, expected 2")
    if str(absent) not in result.stderr:
        problems.append("stderr does not name the unreadable file")
    if "cannot read the before survey" not in result.stderr:
        problems.append("stderr does not say which input it could not read")
    if "Traceback" in result.stdout + result.stderr:
        problems.append("a traceback replaced the message")
    if "violation:" in result.stderr:
        problems.append("a missing input was reported as a violation")
    check("compare with a missing --before file exits 2 naming it", problems, result.stderr)


def case_before_survey_is_not_utf8() -> None:
    """A --before file that is not UTF-8 must take the same exit as one that is missing.

    `UnicodeDecodeError` is not an `OSError`, so a `except OSError` alone lets this shape reach
    the caller as a traceback with exit 1 — the defect the checker exists to refuse.
    """
    with tempfile.TemporaryDirectory() as work:
        root = write_tree(Path(work), {"payload/Image.dylib": build_macho(("code",))})
        before = Path(work) / "before.bin"
        before.write_bytes(NOT_UTF8)
        result = run("compare", "--before", str(before), str(root / "payload"))
    problems = []
    if result.returncode != 2:
        problems.append(f"exit {result.returncode}, expected 2")
    if str(before) not in result.stderr:
        problems.append("stderr does not name the unreadable file")
    if "cannot read the before survey" not in result.stderr:
        problems.append("stderr does not say which input it could not read")
    if "Traceback" in result.stdout + result.stderr:
        problems.append("a traceback replaced the message")
    check("compare with a --before file that is not UTF-8 exits 2 naming it", problems,
          result.stderr)


def case_unsigned_image_still_gets_a_row() -> None:
    """A Mach-O with no LC_CODE_SIGNATURE reads `absent` and exits 0, not 2.

    The survey's refusal is for a root it read no image under, not for a root whose images carry
    no signature: the absent row is a reading, and compare is what turns it into a violation.  The
    distinction matters because the two clauses read the same way, and a survey that exited 2 here
    would stop the packaging run before compare could say which image is unsigned.
    """
    with tempfile.TemporaryDirectory() as work:
        root = write_tree(Path(work), {"payload/Image.dylib": build_macho(("code",))})
        result = run("survey", str(root / "payload"))
        before = Path(work) / "before.txt"
        before.write_text(result.stdout, encoding="utf-8")
        compare = run("compare", "--before", str(before), str(root / "payload"))
    rows = [line.split("\t") for line in result.stdout.splitlines() if "\t" in line]
    problems = []
    if result.returncode != 0:
        problems.append(f"survey exit {result.returncode}, expected 0: {result.stderr}")
    if [(row[0], row[1], row[3]) for row in rows] != [("Image.dylib", "thin", "absent")]:
        problems.append(f"the row reads {rows}, not Image.dylib thin absent")
    if compare.returncode != 1:
        problems.append(f"compare exit {compare.returncode}, expected 1 for a never-signed image")
    if "no code signature" not in compare.stderr:
        problems.append("compare did not report the absent row as a violation")
    check("an image with no signature still gets an absent row and survey exits 0", problems,
          result.stdout + result.stderr + compare.stderr)


def case_compare_missing_root() -> None:
    """The root guard answers compare's re-survey too, rather than reporting every image gone."""
    with tempfile.TemporaryDirectory() as work:
        root = write_tree(Path(work), {"payload/Image.dylib": build_macho(("code",))})
        before = Path(work) / "before.txt"
        survey = run("survey", str(root / "payload"))
        before.write_text(survey.stdout, encoding="utf-8")
        absent = Path(work) / "nonexistent-xyz"
        result = run("compare", "--before", str(before), str(absent))
    problems = []
    if survey.returncode != 0:
        problems.append(f"the control survey exited {survey.returncode}: {survey.stderr}")
    if result.returncode != 2:
        problems.append(f"exit {result.returncode}, expected 2")
    if str(absent) not in result.stderr:
        problems.append("stderr does not name the missing root")
    if "Traceback" in result.stdout + result.stderr:
        problems.append("a traceback replaced the message")
    check("compare against a missing root exits 2 naming it", problems, result.stderr)


def case_survey_reads_a_signed_image() -> None:
    """The control: the fixture encoder's LC_CODE_SIGNATURE image must produce rows and exit 0.

    Its CodeDirectory leaves hashOffset, nCodeSlots and codeLimit zero, so the seal reads `broken`;
    the row is still a reading, which is what makes the survey non-empty, and it is the reading
    package-webkit-device-deb.sh fails on.
    """
    with tempfile.TemporaryDirectory() as work:
        root = write_tree(Path(work), {"payload/Framework.dylib": build_macho(("WTF",),
                                                                           code_directory=b"\0" * 512)})
        result = run("survey", str(root / "payload"))
    rows = [line.split("\t") for line in result.stdout.splitlines() if "\t" in line]
    problems = []
    if result.returncode != 0:
        problems.append(f"exit {result.returncode}: {result.stderr}")
    if not rows:
        problems.append("the survey printed no rows for an image carrying LC_CODE_SIGNATURE")
    if [row[3] for row in rows] != ["broken"]:
        problems.append(f"the fixture read as {[row[3] for row in rows]}, not broken")
    check("survey of a tree holding a signed image exits 0 with rows", problems,
          result.stdout + result.stderr)


def case_valid_seal_reads_valid() -> None:
    """A seal that covers every byte has to read as valid, or the compare control proves nothing."""
    with tempfile.TemporaryDirectory() as work:
        root = write_tree(Path(work), {"payload/Image.dylib": sealed_image()})
        result = run("survey", str(root / "payload"))
    problems = []
    if result.returncode != 0:
        problems.append(f"exit {result.returncode}: {result.stderr}")
    if "\tvalid\t" not in result.stdout:
        problems.append(f"the sealed fixture did not read as valid:\n{result.stdout}")
    check("survey reads a seal that covers its image as valid", problems, result.stdout)


def case_compare_against_itself() -> None:
    """The compare control: an unchanged payload passes and says the run cannot tell a signer ran."""
    with tempfile.TemporaryDirectory() as work:
        root = write_tree(Path(work), {"payload/Image.dylib": sealed_image()})
        survey = run("survey", str(root / "payload"))
        before = Path(work) / "before.txt"
        before.write_text(survey.stdout, encoding="utf-8")
        result = run("compare", "--before", str(before), str(root / "payload"))
    problems = []
    if survey.returncode != 0:
        problems.append(f"the control survey exited {survey.returncode}: {survey.stderr}")
    if result.returncode != 0:
        problems.append(f"exit {result.returncode}: {result.stderr}")
    if "all 1 signed images are byte-identical" not in result.stderr:
        problems.append("the note did not name the byte-identical images")
    if "cannot tell that a signer ran" not in result.stderr:
        problems.append("the note did not say what it cannot tell")
    check("compare of a survey against itself exits 0 with the byte-identical note", problems,
          result.stdout + result.stderr)


def case_compare_keeps_empty_payload_semantics() -> None:
    """Compare of an empty payload exits 0, which is the asymmetry the docstring states.

    The survey side rejects an empty reading, so compare's zero-row payload can only follow a
    survey that already passed; keeping its own semantics means an empty --before file and an
    empty payload report no violation rather than a second, differently worded failure.
    """
    with tempfile.TemporaryDirectory() as work:
        before = Path(work) / "before.txt"
        before.write_text("", encoding="utf-8")
        payload = Path(work) / "payload"
        payload.mkdir()
        result = run("compare", "--before", str(before), str(payload))
    problems = []
    if result.returncode != 0:
        problems.append(f"exit {result.returncode}, expected 0: {result.stderr}")
    if "violation:" in result.stderr:
        problems.append("an empty payload was reported as a violation")
    if "Traceback" in result.stdout + result.stderr:
        problems.append("a traceback replaced the output")
    check("compare over an empty payload keeps its own semantics and exits 0", problems,
          result.stdout + result.stderr)


def case_usage_exit() -> None:
    """The usage branch keeps exit 2, so a missing argument still reads as a usage error."""
    result = run("survey")
    problems = []
    if result.returncode != 2:
        problems.append(f"exit {result.returncode}, expected 2")
    if "usage: macho-code-signature.py" not in result.stderr:
        problems.append("the usage line is gone")
    check("a survey with no root still exits 2 with the usage line", problems, result.stderr)


def main() -> int:
    case_missing_root()
    case_root_is_a_file()
    case_empty_root()
    case_root_with_no_macho()
    case_missing_before_survey()
    case_before_survey_is_not_utf8()
    case_compare_missing_root()
    case_unsigned_image_still_gets_a_row()
    case_compare_keeps_empty_payload_semantics()
    case_survey_reads_a_signed_image()
    case_valid_seal_reads_valid()
    case_compare_against_itself()
    case_usage_exit()
    if failures:
        print(f"\n{len(failures)} case(s) failed:", file=sys.stderr)
        for failure in failures:
            print(f"FAIL {failure}", file=sys.stderr)
        return 1
    print("\nall cases passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
