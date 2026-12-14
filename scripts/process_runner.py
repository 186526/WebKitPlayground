#!/usr/bin/env python3
"""The one runner a suite uses when it reads a child process's output.

The name is outside the `scripts/test-*.py` glob the workflow runs suites from, because this is a
module the suites import, not a suite: a file the glob matched would be started as a suite, print
nothing and still count toward the step's ran counter.

`subprocess.run(..., text=True)` decodes the child's bytes with the locale encoding and strict
errors, so the first byte outside UTF-8 raises UnicodeDecodeError out of the suite and takes every
later check with it. That is what happened on macos-15 run 49315709459, where one 0xef byte at
offset 110 of packaging/build-override-deb.sh's stderr ended the installed-size suite after one
PASS. `BuildRun` decodes UTF-8 explicitly with errors="replace", which turns such a byte into U+FFFD
in the message, and keeps the raw bytes so `detail` can name each one.
"""
from __future__ import annotations

import subprocess


class BuildRun(subprocess.CompletedProcess[str]):
    """One run's output, decoded as UTF-8 with undecodable bytes replaced, and its stderr kept.

    This is a CompletedProcess, so every call site reads `returncode`, `stdout` and `stderr` as it
    did when the runner asked subprocess for text. It does not ask subprocess for text: see the
    module docstring for the byte that made that fatal.
    """

    raw_stderr: bytes

    def __init__(self, result: subprocess.CompletedProcess[bytes]) -> None:
        stderr = result.stderr or b""
        super().__init__(result.args, result.returncode,
                         (result.stdout or b"").decode("utf-8", errors="replace"),
                         stderr.decode("utf-8", errors="replace"))
        self.raw_stderr = stderr

    @classmethod
    def run(cls, argv: list[str], *, timeout: float | None = None,
            env: dict[str, str] | None = None) -> BuildRun:
        """Run argv with both streams captured as bytes, and decode them here."""
        return cls(subprocess.run(argv, capture_output=True, timeout=timeout, env=env))

    def detail(self) -> str:
        """Both streams decoded, then the raw stderr as escaped bytes and as hex.

        The decoded text cannot carry the undecodable bytes: each one reads as U+FFFD. The repr
        escapes them, and the hex listing names each one as a byte value, which is what a
        `position 110: invalid continuation byte 0xef` in a traceback used to say.
        """
        return "\n".join([f"exit {self.returncode}",
                          f"stdout:\n{self.stdout}",
                          f"stderr:\n{self.stderr}",
                          f"raw stderr ({len(self.raw_stderr)} bytes): {self.raw_stderr!r}",
                          f"raw stderr bytes: {self.raw_stderr.hex(' ')}"])


def checked_output(argv: list[str], *, timeout: float | None = None) -> str:
    """Run argv and return its decoded stdout, raising on a non-zero exit as check_output does."""
    result = BuildRun.run(argv, timeout=timeout)
    if result.returncode != 0:
        raise subprocess.CalledProcessError(result.returncode, argv, output=result.stdout,
                                            stderr=result.raw_stderr)
    return result.stdout
