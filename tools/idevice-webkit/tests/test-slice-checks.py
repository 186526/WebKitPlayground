#!/usr/bin/env python3
# Holds each of these checks to the failure it has to report when its input or
# its tool is missing, because every one of them used to answer with a pass.
#
#   tests/run.sh          the four slice checks, the _write_file disassembly
#   build.sh              the same _write_file check, and its skip line
#   check-slice.py        a slice it cannot read
#   sign-adhoc.py         an input it cannot read
#   verify-padding.py     a root that holds no signature
#   matrix.sh             rows that fail
#   reproduce.sh          hooks that fail
#
# Each case states both directions where both exist: a correct arm64 slice still
# passes every check in run.sh and exits 0 through build.sh, so the failure cases
# are not passing just because nothing passes. A tool that is present and fails is
# also told apart from a slice that carries the defect, which is the inversion
# this suite exists for.
#
# The device scripts carry /var/jb paths that do not exist on a build host, so
# the cases run copies of them with those paths rewritten to this interpreter and
# to a stub signer. The copy is the real script; nothing here restates its logic.
#
# Usage: python3 tools/idevice-webkit/tests/test-slice-checks.py
import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
WEBKIT = os.path.dirname(HERE)
RUN_SH = os.path.join(HERE, "run.sh")
BUILD_SH = os.path.join(WEBKIT, "build.sh")
CHECK_SLICE = os.path.join(WEBKIT, "check-slice.py")
SIGN_ADHOC = os.path.join(WEBKIT, "sign-adhoc.py")
RESIGN = os.path.join(os.path.dirname(WEBKIT), "basebin-resign")
VERIFY_PADDING = os.path.join(RESIGN, "verify-padding.py")

# What run.sh and build.sh call between the top of the script and the checks
# under test. A farm of symlinks to these is the only way to make one tool
# absent: dropping a directory from PATH takes /usr/bin with it and every command
# the script calls fails instead.
FARM_TOOLS = ("bash", "sh", "env", "dirname", "basename", "mkdir", "rmdir", "rm",
              "od", "tr", "sed", "grep", "cat", "python3", "ls", "cp", "mv", "uname",
              "find", "cut", "head", "tail", "wc", "sort", "touch", "readlink",
              "clang", "ccache")

failures = []


def check(name, condition, detail=""):
    if condition:
        print("%-72s pass" % name)
    else:
        print("%-72s FAIL %s" % (name, detail))
        failures.append(name)


def report():
    if failures:
        print("\n%d slice-check case(s) failed" % len(failures))
        return 1
    print("\nslice checks: every case passed")
    return 0


def have(tool):
    return shutil.which(tool) is not None


def resolve_tool(tool):
    """The file a farm entry should link to for `tool`.

    `clang` on this host is a ccache symlink, and ccache refuses to run when it
    is itself the only `clang` on PATH, so the farm links the compiler behind it.
    """
    found = shutil.which(tool)
    if found is None:
        return None
    target = os.path.realpath(found)
    if os.path.basename(target) == "ccache":
        for candidate in ("/usr/bin/" + tool, "/usr/local/bin/" + tool):
            if os.path.exists(candidate):
                return candidate
    return target


def tool_farm(directory, extra=(), excluded=()):
    """A PATH of symlinks to the tools the scripts use, minus `excluded`.

    `extra` maps a name to the file that provides it, for tools whose base name
    differs from the file the script calls (ld64.lld).
    """
    os.makedirs(directory, exist_ok=True)
    for tool in FARM_TOOLS:
        if tool in excluded:
            continue
        target = resolve_tool(tool)
        if target is not None and os.path.exists(target):
            os.symlink(target, os.path.join(directory, tool))
    for name, provider in extra:
        os.symlink(os.path.realpath(provider), os.path.join(directory, name))
    return directory


def shim(directory, name, body):
    os.makedirs(directory, exist_ok=True)
    path = os.path.join(directory, name)
    with open(path, "w") as target:
        target.write(body)
    os.chmod(path, 0o755)
    return path


def run(argv, env=None):
    return subprocess.run(argv, capture_output=True, text=True,
                          env=dict(os.environ, **(env or {})))


def run_slice_checks(slice_path, path_value=None):
    environment = {"SLICE": slice_path}
    if path_value is not None:
        environment["PATH"] = path_value
    return run(["bash", RUN_SH], environment)


def write_file_body(slice_path):
    """The instructions llvm-objdump prints for _write_file, and nothing else."""
    disassembly = run(["llvm-objdump", "-d", "--no-show-raw-insn", slice_path]).stdout
    body = []
    inside = False
    for line in disassembly.splitlines():
        if line.endswith("<_write_file>:"):
            inside = True
        elif inside and not line.strip():
            break
        if inside:
            body.append(line)
    return body


def signed_fixture(work):
    """A dylib the ad-hoc signer accepts and signs, built by the sibling suite."""
    spec = importlib_spec()
    unsigned = spec.build_dylib(os.path.join(work, "unsigned.dylib"))
    result = run([sys.executable, SIGN_ADHOC, unsigned, "WebSafeWebKitFilter"])
    return unsigned if result.returncode == 0 else None


def importlib_spec():
    import importlib.util
    spec = importlib.util.spec_from_file_location(
        "signature_test", os.path.join(HERE, "signature_test.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def main():
    with tempfile.TemporaryDirectory() as work:
        # The slice build.sh produces, read by the checks that judge it.
        output = os.path.join(work, "build")
        built = run(["bash", BUILD_SH], {"ARCH": "arm64", "OUTPUT_DIR": output})
        check("build.sh builds the arm64 slice", built.returncode == 0,
              (built.stderr or built.stdout)[-400:])
        if built.returncode != 0:
            return report()
        slice_path = os.path.join(output, "WebSafeWebKit.dylib")

        # --- tests/run.sh: a correct slice still passes every check ---
        if not have("llvm-objdump") or not have("llvm-nm"):
            print("%-72s skip  no llvm-objdump/llvm-nm on this host"
                  % "a correct slice passes every slice check")
        else:
            correct = run_slice_checks(slice_path)
            for message in ("the arm64 slice keeps cpusubtype 0x0, so no pointer is signed pass",
                            "the arm64 slice carries LC_DYLD_CHAINED_FIXUPS and no "
                            "LC_DYLD_INFO_ONLY pass",
                            "the constructor is registered in __init_offsets pass",
                            "the arm64 slice refers to no dyld symbol name the device does "
                            "not export pass",
                            "the report writer passes the file mode the variadic way pass"):
                check("a correct slice passes: %s" % message[:47],
                      message in correct.stdout, (correct.stdout or correct.stderr)[-400:])

            # --- tests/run.sh: no llvm-objdump on the host at all ---
            farm = tool_farm(os.path.join(work, "absent-farm"),
                             excluded=("llvm-objdump", "llvm-nm"))
            absent = run_slice_checks(slice_path, farm)
            check("run.sh fails when llvm-objdump and llvm-nm are absent",
                  absent.returncode != 0 and "missing tool" in absent.stderr and
                  "llvm-objdump" in absent.stderr, absent.stderr[-400:])
            check("and claims nothing about the slice's Mach-O properties",
                  "LC_DYLD_CHAINED_FIXUPS" not in absent.stdout and
                  "variadic way pass" not in absent.stdout, absent.stdout[-400:])

            # --- tests/run.sh: a tool that is present and fails ---
            failing = os.path.join(work, "failing-tools")
            for tool in ("llvm-objdump", "llvm-nm"):
                shim(failing, tool,
                     "#!/bin/sh\necho '%s: simulated failure' >&2\nexit 1\n" % tool)
            broken = run_slice_checks(slice_path, failing + os.pathsep +
                                      os.environ.get("PATH", ""))
            check("run.sh names a failing llvm-objdump as the tool's failure",
                  broken.returncode != 0 and "llvm-objdump" in broken.stderr and
                  "failed on" in broken.stderr, broken.stderr[-400:])
            check("and does not report the slice as carrying no chained fixups",
                  "carries no LC_DYLD_CHAINED_FIXUPS" not in broken.stderr,
                  broken.stderr[-400:])
            check("and does not report the constructor as missing from __init_offsets",
                  "the constructor is not in __init_offsets" not in broken.stderr,
                  broken.stderr[-400:])
            check("and does not report the dyld symbol spelling as clean",
                  "refers to no dyld symbol name" not in broken.stdout, broken.stdout[-400:])

            # --- tests/run.sh: the _write_file read, on a slice without it ---
            check("the fixture reads _write_file's body out of the slice",
                  len(write_file_body(slice_path)) > 3,
                  "%d lines" % len(write_file_body(slice_path)))
            renamed = os.path.join(work, "renamed.dylib")
            with open(slice_path, "rb") as source:
                renamed_bytes = source.read().replace(b"_write_file\0", b"_write_filf\0")
            with open(renamed, "wb") as target:
                target.write(renamed_bytes)
            no_body = run_slice_checks(renamed)
            check("run.sh fails when the slice carries no _write_file symbol",
                  no_body.returncode != 0 and
                  "no disassembly for _write_file" in no_body.stderr, no_body.stderr[-400:])
            check("and does not call that body clean",
                  "the report writer passes the file mode the variadic way pass"
                  not in no_body.stdout, no_body.stdout[-400:])

        # --- build.sh: the same read, the skip line, and the empty answer ---
        printed = built.stdout + built.stderr
        if have("llvm-objdump"):
            check("build.sh reads _write_file where a disassembler exists",
                  "skip: no Mach-O disassembler" not in printed, printed[-300:])
            blank = os.path.join(work, "blank-tools")
            shim(blank, "llvm-objdump",
                 "#!/bin/sh\nif [ \"$1\" = \"--help\" ]; then echo '  --macho'; exit 0; fi\n"
                 "exit 0\n")
            empty = run(["bash", BUILD_SH],
                        {"ARCH": "arm64", "OUTPUT_DIR": os.path.join(work, "blank"),
                         "PATH": blank + os.pathsep + os.environ.get("PATH", "")})
            check("build.sh fails when the disassembly came back empty",
                  empty.returncode != 0 and "no disassembly for _write_file" in empty.stderr,
                  empty.stderr[-300:])
        else:
            print("%-72s skip  no llvm-objdump on this host"
                  % "build.sh reads _write_file where a disassembler exists")

        if have("clang") and have("ld64.lld") and have("llvm-objdump"):
            providers = [("ld64.lld", shutil.which("ld64.lld"))]
            # ccache is left out: build.sh takes CLANG's first word as the
            # compiler, and a ccache symlink named clang in the same directory
            # makes ccache take over the call and fail on the missing compiler.
            no_dump = tool_farm(os.path.join(work, "no-dump-farm"), extra=providers,
                                excluded=("llvm-objdump", "ccache"))
            skipped = run(["bash", BUILD_SH],
                          {"ARCH": "arm64", "OUTPUT_DIR": os.path.join(work, "skipped"),
                           "PATH": no_dump})
            check("build.sh states the skip where no disassembler exists",
                  skipped.returncode == 0 and "skip: no Mach-O disassembler" in skipped.stdout,
                  (skipped.stdout + skipped.stderr)[-400:])
        else:
            print("%-72s skip  no clang/ld64.lld/llvm-objdump on this host"
                  % "build.sh states the skip where no disassembler exists")

        # --- check-slice.py and sign-adhoc.py: an input they cannot read ---
        absent_file = os.path.join(work, "absent.dylib")
        truncated = os.path.join(work, "truncated.dylib")
        with open(truncated, "wb") as target:
            target.write(b"\xcf\xfa\xed\xfe")
        for script, name in ((CHECK_SLICE, "check-slice.py"), (SIGN_ADHOC, "sign-adhoc.py")):
            for path, label in ((absent_file, "a missing file"), (truncated, "a truncated file")):
                argv = [sys.executable, script, path]
                if script == CHECK_SLICE:
                    argv.append("00000000")
                result = run(argv)
                printed = result.stdout + result.stderr
                check("%s exits on %s with a message, not a traceback" % (name, label),
                      result.returncode != 0 and "Traceback" not in printed and
                      ("cannot read" in printed or "shorter than" in printed), printed[-400:])

        good = run([sys.executable, CHECK_SLICE, slice_path, "00000000"])
        check("check-slice.py still accepts a correct arm64 slice", good.returncode == 0,
              good.stderr[-300:])

        # --- verify-padding.py: a root that held no signature ---
        empty_root = run([sys.executable, VERIFY_PADDING, os.path.join(work, "no-such-root")])
        check("verify-padding.py exits 2 when it read no signature",
              empty_root.returncode == 2 and "no signature was read" in empty_root.stderr,
              (empty_root.stdout + empty_root.stderr)[-400:])
        check("and that exit is not the rule-holds answer it used to give",
              "violations:      0" in empty_root.stdout and empty_root.returncode != 0,
              empty_root.stdout[-300:])

        signed = signed_fixture(work)
        empty_dir = os.path.join(work, "empty-root")
        os.makedirs(empty_dir, exist_ok=True)
        check("the suite's own signer produces a file verify-padding.py can read",
              signed is not None, "sign-adhoc.py refused the fixture")
        if signed is not None:
            holds = run([sys.executable, VERIFY_PADDING, os.path.dirname(signed)])
            check("verify-padding.py still reads a directory that holds one signature",
                  "signatures read: 1" in holds.stdout, holds.stdout[-300:])
        empty_but_present = run([sys.executable, VERIFY_PADDING, empty_dir])
        check("verify-padding.py exits 2 for a directory that exists and holds none",
              empty_but_present.returncode == 2, empty_but_present.stdout[-300:])

        # --- matrix.sh: every row fails, and every row signs ---
        matrix = os.path.join(work, "matrix")
        os.makedirs(matrix)
        with open(os.path.join(RESIGN, "matrix.sh")) as handle:
            text = handle.read()
        with open(os.path.join(matrix, "matrix.sh"), "w") as handle:
            handle.write(text.replace("/var/jb/usr/bin/python3", sys.executable))
        os.chmod(os.path.join(matrix, "matrix.sh"), 0o755)
        # matrix.sh invokes its signer through python3, so the stand-in is a
        # Python file. The real seccodesign.py cannot sign without
        # Security.framework; the aggregation is what this case is about, and the
        # signer's own success is exercised on the device.
        with open(os.path.join(matrix, "seccodesign.py"), "w") as handle:
            handle.write("import shutil, sys\nshutil.copyfile(%r, sys.argv[1])\n"
                         % (signed or ""))
        failing_rows = run(["bash", os.path.join(matrix, "matrix.sh"), absent_file,
                            os.path.join(work, "mwork")])
        check("matrix.sh exits non-zero when every row fails",
              failing_rows.returncode != 0 and "4 of 4 rows failed" in failing_rows.stdout,
              (failing_rows.stdout + failing_rows.stderr)[-500:])
        if signed is not None:
            passing_rows = run(["bash", os.path.join(matrix, "matrix.sh"), signed,
                                os.path.join(work, "mgood")])
            check("matrix.sh exits 0 when every row signs",
                  passing_rows.returncode == 0 and "rows failed" not in passing_rows.stdout,
                  (passing_rows.stdout + passing_rows.stderr)[-500:])
            check("and still prints one field line per row",
                  passing_rows.stdout.count("dataoff=") == 4, passing_rows.stdout[-400:])

        # --- reproduce.sh: every hook fails ---
        reproduce = os.path.join(work, "reproduce")
        os.makedirs(reproduce)
        with open(os.path.join(RESIGN, "reproduce.sh")) as handle:
            text = handle.read()
        with open(os.path.join(reproduce, "reproduce.sh"), "w") as handle:
            handle.write(text.replace("/var/jb/usr/bin/python3", sys.executable)
                         .replace("/var/jb/basebin/MachOMerger", "/nonexistent/MachOMerger")
                         .replace("/var/jb/usr/bin/sha256sum", "sha256sum"))
        os.chmod(os.path.join(reproduce, "reproduce.sh"), 0o755)
        failed_hooks = run(["bash", os.path.join(reproduce, "reproduce.sh"),
                            os.path.join(work, "rwork"), absent_file,
                            os.path.join(work, "absent-hook.dylib")])
        check("reproduce.sh exits non-zero when every hook fails",
              failed_hooks.returncode != 0 and "1 of 1 hooks failed" in failed_hooks.stdout,
              (failed_hooks.stdout + failed_hooks.stderr)[-500:])

    return report()


if __name__ == "__main__":
    sys.exit(main())
