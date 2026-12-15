#!/usr/bin/env python3
"""Regression tests for scripts/check-doc-references.py.

Both directions are pinned, because a checker that only ever passes proves nothing:

  a document citing a real file must PASS;
  a document citing a file that does not exist must FAIL and name the source line;
  the historical marker must exempt exactly the line it sits on, and no other;
  a full tools/ path must resolve while a truncated one must not;
  a path under patches/, packaging/ or pages/ must be checked like any other prefix;
  a path written from a subdirectory's own viewpoint must resolve from there;
  and the shapes that are not citations (a line range, a glob) must not be read as paths.

Every case builds a synthetic tree in a temporary directory, so the cases need no real
checkout, no build and no device.

Usage: python3 scripts/test-check-doc-references.py
"""
from __future__ import annotations

import subprocess
import sys
import tempfile
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent / "check-doc-references.py"
MARKER = "<!-- doc-reference: historical -->"

failures: list[str] = []


def write(root: Path, relative: str, text: str) -> None:
    destination = root / relative
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(text, encoding="utf-8")


def run(root: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run([sys.executable, str(SCRIPT), "--root", str(root)],
                          capture_output=True, text=True, timeout=30)


def case(label: str, tree: dict[str, str], expected_status: int,
         expected: str | tuple[str, ...]) -> None:
    with tempfile.TemporaryDirectory() as work:
        root = Path(work)
        for relative, text in tree.items():
            write(root, relative, text)
        result = run(root)
    combined = result.stdout + result.stderr
    if result.returncode != expected_status:
        failures.append(f"{label}: exit {result.returncode}, expected {expected_status}\n{combined}")
        return
    wanted = (expected,) if isinstance(expected, str) else expected
    for fragment in wanted:
        if fragment not in combined:
            failures.append(f"{label}: {fragment!r} missing from output\n{combined}")
            return
    print(f"PASS {label}")


def case_existing_document() -> None:
    """The ordinary shape: a docs/ citation that resolves."""
    case("a citation of an existing document passes",
         {"docs/target.md": "# target\n", "docs/citing.md": "See `docs/target.md`.\n"},
         0, ("1 citation(s)", "OK: every cited path resolves"))


def case_missing_document() -> None:
    """A missing path must fail, name the citing file and line, and say which path."""
    case("a citation of a missing document fails and names source:line and path",
         {"docs/citing.md": "line one\nSee `docs/gone.md`.\n"},
         1, ("FAIL: docs/citing.md:2 cites docs/gone.md, which does not exist",))


def case_tools_full_path() -> None:
    """A tools/ path cited in full is a real file, so it passes."""
    case("a full tools/ path resolves",
         {"docs/citing.md": "See `tools/basebin-persist/README.md`.\n",
          "tools/basebin-persist/README.md": "# persist\n"},
         0, "OK: every cited path resolves")


def case_tools_truncated_path() -> None:
    """The same file cited without its directory must not resolve silently."""
    case("a truncated tools/ path fails",
         {"docs/citing.md": "See `tools/README.md`.\n",
          "tools/basebin-persist/README.md": "# persist\n"},
         1, "FAIL: docs/citing.md:1 cites tools/README.md, which does not exist")


def case_marker_on_line() -> None:
    """The historical marker on the citation's own line exempts it and prints a NOTE."""
    case("a missing path with the marker on its line passes with a NOTE",
         {"docs/citing.md": f"See `docs/historical.md`. {MARKER}\n"},
         0, ("NOTE: docs/citing.md:1 cites docs/historical.md [deliberately absent]",
             "1 marked historical"))


def case_marker_on_other_line() -> None:
    """The marker is not a file-wide switch: on another line it does not exempt this one."""
    case("the marker on a different line does not exempt the citation",
         {"docs/citing.md": f"{MARKER}\nSee `docs/historical.md`.\n"},
         1, "FAIL: docs/citing.md:2 cites docs/historical.md, which does not exist")


def case_marker_on_existing_path() -> None:
    """A marker whose path actually exists is stale, and is reported so it gets removed."""
    case("the marker on a path that exists is reported as stale",
         {"docs/citing.md": f"See `docs/target.md`. {MARKER}\n", "docs/target.md": "# target\n"},
         0, "NOTE: docs/citing.md:1 cites docs/target.md [resolves]")


def case_range_and_glob() -> None:
    """`:888-898` is stripped from the path, so an existing file with a range still resolves;
    `scripts/*.sh` names no single file, so it is not a citation at all."""
    case("a line range is stripped and a glob is not a citation",
         {"docs/present.md": "# present\n",
          "docs/citing.md": "See `docs/present.md:888-898` and `scripts/*.sh`.\n"},
         0, ("1 citation(s)", "OK: every cited path resolves"))


def case_glob_after_literal_prefix() -> None:
    """A glob whose first segment is literal still names no file.

    `scripts/test-*.py` starts a match at `scripts/test-` and `scripts/foo[0-9].py` at
    `scripts/foo`; read literally each becomes a truncated path that does not exist, so the
    checker must drop the match rather than report the prefix as missing.
    """
    case("a glob with a letter prefix is not a citation",
         {"docs/present.md": "# present\n",
          "docs/citing.md": "Runs every `scripts/test-*.py` suite, see `docs/present.md`.\n"},
         0, ("1 citation(s)", "OK: every cited path resolves (1 of 1"))
    case("a glob with a character class is not a citation",
         {"docs/present.md": "# present\n",
          "docs/citing.md": "Runs `scripts/foo[0-9].py` and `scripts/a?.py`, see `docs/present.md`.\n"},
         0, ("1 citation(s)", "OK: every cited path resolves (1 of 1"))


def case_missing_path_next_to_glob() -> None:
    """Skipping a glob must not swallow the real citation beside it."""
    case("a missing path beside a glob still fails",
         {"docs/citing.md": "Runs `scripts/test-*.py`, then `docs/gone.md`.\n"},
         1, "FAIL: docs/citing.md:1 cites docs/gone.md, which does not exist")
    case("a real script beside a glob still resolves",
         {"scripts/real.py": "",
          "docs/citing.md": "Runs `scripts/test-*.py` and `scripts/real.py`.\n"},
         0, ("1 citation(s)", "OK: every cited path resolves (1 of 1"))


def case_markup_around_citation() -> None:
    """Markdown emphasis and footnote markers wrap a path, and that path is still checked.

    None of these shapes carries a file extension in every case: `**scripts/gone-noext**` and
    `_tools/gone-noext_` are extensionless, so a rule that decides "glob" from the match's own
    text drops them. They are emphasis, and the path inside is a citation. Every tree also cites
    a real file so the run cannot pass by claiming no citation was found.
    """
    anchor = {"docs/anchor.md": "# anchor\n"}
    for label, line, cited in (
            ("bold docs", "See **docs/gone.md** here.\n", "docs/gone.md"),
            ("italic docs", "See *docs/gone.md* here.\n", "docs/gone.md"),
            ("underscore docs", "See _docs/gone.md_ here.\n", "docs/gone.md"),
            ("footnote docs", "See docs/gone.md[^1].\n", "docs/gone.md"),
            ("question docs", "See docs/gone.md? here.\n", "docs/gone.md"),
            ("bold script", "See **scripts/gone-noext** here.\n", "scripts/gone-noext"),
            ("italic script", "See *scripts/gone-noext* here.\n", "scripts/gone-noext"),
            ("underscore script", "See _scripts/gone-noext_ here.\n", "scripts/gone-noext"),
            ("footnote script", "See scripts/gone-noext[^1].\n", "scripts/gone-noext"),
            ("bold tool", "See **tools/gone-noext** here.\n", "tools/gone-noext"),
            ("underscore tool", "See _tools/gone-noext_ here.\n", "tools/gone-noext")):
        case(f"a missing path wrapped in {label} markup still fails",
             {**anchor, "docs/citing.md": "See `docs/anchor.md`.\n" + line},
             1, f"FAIL: docs/citing.md:2 cites {cited}, which does not exist")
    case("emphasis around a real script does not append the closing underscore",
         {"docs/anchor.md": "# anchor\n", "scripts/real.sh": "",
          "docs/citing.md": "See `docs/anchor.md` and _scripts/real.sh_.\n"},
         0, ("2 citation(s)", "OK: every cited path resolves (2 of 2"))


def case_underscore_inside_an_identifier() -> None:
    """An `_` at the end of an identifier is not an emphasis opener.

    `foo_scripts/test-* today.` ends in a wildcard, and the character before the match is `_`,
    which the emphasis rule read as an opener and kept the match as the citation `scripts/test-`.
    Markdown only opens `_` emphasis at a word boundary, so a word character before the underscore
    means the underscore belongs to the identifier and the match is a wildcard.

    Each tree carries a real path in underscore emphasis, so the two readings of the same
    character are pinned together in one run: `_docs/anchor.md_` and `_scripts/real.sh_` must
    resolve as written, and the wildcard line must add nothing. Read wrongly, either half turns
    the run red — the emphasised path as `anchor.md_`, the wildcard as `scripts/test-`.
    """
    for label, wildcard in (
            ("star", "Runs foo_scripts/test-* today."),
            ("question mark", "Runs foo_scripts/v1? today.")):
        case(f"an underscore inside an identifier before a {label} is not emphasis",
             {"docs/anchor.md": "# anchor\n", "scripts/real.sh": "",
              "docs/citing.md": f"See _docs/anchor.md_ and _scripts/real.sh_. {wildcard}\n"},
             0, ("2 citation(s)", "OK: every cited path resolves (2 of 2"))
    case("underscore emphasis around a missing path still fails at that path",
         {"docs/anchor.md": "# anchor\n",
          "docs/citing.md": "See `docs/anchor.md`. See _scripts/gone-noext_ here.\n"},
         1, "FAIL: docs/citing.md:1 cites scripts/gone-noext, which does not exist")


def case_glob_ends_the_token() -> None:
    """A wildcard with nothing after it ends the token and still names no file.

    The round before this one read the metacharacter by what follows it, so a wildcard that ends
    the token — the last character before a backtick, a space or the period closing the sentence —
    had no path character after it and the match was checked as a truncated path: `scripts/test-`
    and `scripts/v1` are directories this repository does not hold. Both are globs, and the
    sentence period is the case that made the truncated read visible.

    The reverse direction is in the same function on purpose: the closing `*` of emphasis sits
    exactly where a wildcard would, and it must not be swallowed by this rule. A `?` cannot open
    or close emphasis, but a match that already ends in a file extension is a citation whatever
    follows (`docs/gone.md?`), so that shape is pinned here too.
    """
    for label, line in (
            ("trailing star before the period", "Runs `scripts/test-*`."),
            ("trailing question mark before the period", "Runs `scripts/v1?`."),
            ("trailing star before a space", "Runs scripts/test-* today."),
            ("trailing question mark before a space", "See scripts/v1? today.")):
        case(f"a glob whose wildcard ends the token ({label}) is not a citation",
             {"docs/anchor.md": "# anchor\n",
              "docs/citing.md": f"See `docs/anchor.md`. {line}\n"},
             0, ("1 citation(s)", "OK: every cited path resolves (1 of 1"))
    case("a question mark after a file extension is a citation, not a glob",
         {"docs/anchor.md": "# anchor\n",
          "docs/citing.md": "See `docs/anchor.md`. See docs/gone.md? here.\n"},
         1, "FAIL: docs/citing.md:1 cites docs/gone.md, which does not exist")


def case_glob_shapes_are_not_citations() -> None:
    """The other direction: a token with a wildcard in it names no file and must stay silent.

    The last two wrap the glob in emphasis. A rule that reads only the character after the match
    cannot tell them from a trailing wildcard: both end in `*`. What separates them is the `*` or
    `_` that opens the emphasis right before the match. `case_glob_ends_the_token` pins the same
    `*` when it is genuinely the last character of a token.
    """
    for label, line in (
            ("star in the name", "Runs `scripts/test-*.py`."),
            ("character class", "Runs `scripts/foo[0-9].py`."),
            ("trailing star", "Runs `scripts/*.sh`."),
            ("double star", "Touches everything in `scripts/**`."),
            ("question mark inside the token", "Runs `scripts/v1?.sh`."),
            ("star named inside bold", "Runs **scripts/*.sh** today."),
            ("character class inside underscore", "Runs _scripts/foo[0-9].py_ today.")):
        case(f"a glob with a {label} is not a citation",
             {"docs/anchor.md": "# anchor\n",
              "docs/citing.md": f"See `docs/anchor.md`. {line}\n"},
             0, ("1 citation(s)", "OK: every cited path resolves (1 of 1"))


def case_widened_prefixes() -> None:
    """patches/, packaging/ and pages/ are read like scripts/ and tools/, in both directions.

    Each prefix is pinned twice: a citation of a file that is there must resolve, and a citation of
    one that is not must fail by name. Before the prefix was added to the extractor, both shapes
    were silent — the citation matched nothing, so a missing patch, packaging script or site file
    was never looked at. The `present` case is what proves the silence is gone rather than merely
    replaced by a failure: it counts the citation, which only a match does.
    """
    for prefix, present, absent in (
            ("patches", "patches/ios16-demo.patch", "patches/ios16-gone.patch"),
            ("packaging", "packaging/demo.sh", "packaging/gone.sh"),
            ("pages", "pages/demo.json", "pages/gone.json")):
        case(f"a citation of a missing {prefix}/ path fails",
             {"docs/anchor.md": "# anchor\n",
              "docs/citing.md": f"See `docs/anchor.md` and `{absent}`.\n"},
             1, f"FAIL: docs/citing.md:1 cites {absent}, which does not exist")
        case(f"a citation of a present {prefix}/ path resolves",
             {"docs/anchor.md": "# anchor\n", present: "",
              "docs/citing.md": f"See `docs/anchor.md` and `{present}`.\n"},
             0, ("2 citation(s)", "OK: every cited path resolves (2 of 2"))
    case("one citation under each widened prefix counts three times",
         {"docs/anchor.md": "# anchor\n",
          "patches/a.patch": "", "packaging/b.sh": "", "pages/c.json": "",
          "docs/citing.md": "See `docs/anchor.md`, `patches/a.patch`, `packaging/b.sh` "
                            "and `pages/c.json`.\n"},
         0, ("4 citation(s)", "OK: every cited path resolves (4 of 4"))


def case_widened_prefixes_keep_the_glob_rule() -> None:
    """Widening the prefixes must not turn a pattern under one of them into a missing file.

    `packaging/*.sh` starts its path where the wildcard sits, so no match begins at all;
    `patches/ios16-*.patch` does start one, at `patches/ios16-`, and the trailing guard and
    `continues_pattern` are what drop it. Read without either, that match is the truncated path
    `patches/ios16-`, which this repository does not hold, and the run goes red.
    """
    for label, line in (
            ("a star where the basename starts", "Runs `packaging/*.sh`."),
            ("a star after a literal prefix", "Applies `patches/ios16-*.patch`."),
            ("a character class", "Reads `pages/[a-z]*.json`.")):
        case(f"a glob under a widened prefix ({label}) is not a citation",
             {"docs/anchor.md": "# anchor\n",
              "docs/citing.md": f"See `docs/anchor.md`. {line}\n"},
             0, ("1 citation(s)", "OK: every cited path resolves (1 of 1"))
    case("a missing path under a widened prefix beside a glob still fails",
         {"docs/anchor.md": "# anchor\n",
          "docs/citing.md": "Runs `patches/ios16-*.patch`, then `patches/gone.patch`.\n"},
         1, "FAIL: docs/citing.md:1 cites patches/gone.patch, which does not exist")


def case_widened_prefixes_keep_the_markup_rule() -> None:
    """The `_`-emphasis rule is shared by every prefix, so it is pinned on a widened one.

    `_patches/gone.patch_` must be read as the path inside the emphasis rather than as
    `gone.patch_`, which is the same reading `case_markup_around_citation` pins for scripts/ and
    tools/. The marker is pinned here too: a removed patch cited in a document is exactly the
    shape it exists for, and it must exempt that line and no other.
    """
    case("a missing path wrapped in underscore emphasis under a widened prefix still fails",
         {"docs/anchor.md": "# anchor\n",
          "docs/citing.md": "See `docs/anchor.md`. See _patches/gone.patch_ here.\n"},
         1, "FAIL: docs/citing.md:1 cites patches/gone.patch, which does not exist")
    case("a removed patch marked historical passes with a NOTE",
         {"docs/anchor.md": "# anchor\n",
          "docs/citing.md": f"See `docs/anchor.md`.\nSee `patches/removed.patch`. {MARKER}\n"},
         0, ("NOTE: docs/citing.md:2 cites patches/removed.patch [deliberately absent]",
             "2 citation(s)", "1 marked historical"))


def case_extensionless_eof() -> None:
    """A citation at end of file with no trailing newline has an empty tail.

    "" is a substring of every string, so the tail test passes, and the next step in
    `continues_pattern` indexes a character past the end. Measured with `tail and` deleted from
    `citations_in`: the checker raises `IndexError: string index out of range` for each EOF case
    and the suite drops to rc=1. This extensionless shape is the one that made the guard visible
    after the rule changed; the `.md` shapes in `case_citation_ends_file_without_newline` depend
    on it the same way.
    """
    case("an extensionless missing path at end of file with no newline still fails",
         {"docs/anchor.md": "# anchor\n",
          "docs/citing.md": "See `docs/anchor.md`.\n" + "See scripts/gone"},
         1, "FAIL: docs/citing.md:2 cites scripts/gone, which does not exist")
    case("an extensionless real path at end of file with no newline still resolves",
         {"docs/present.md": "# present\n", "scripts/real.sh": "",
          "docs/citing.md": "See docs/present.md and scripts/real.sh"},
         0, ("2 citation(s)", "OK: every cited path resolves (2 of 2"))


def case_citation_ends_file_without_newline() -> None:
    """A citation that ends the file with no trailing newline is still checked.

    Both shapes here end in `.md`; they pin that the document-ending slice is read at all. The
    guard they need is the same one `case_extensionless_eof` describes.
    """
    case("a missing citation that ends the file with no newline still fails",
         {"docs/citing.md": "See docs/gone.md"},
         1, "FAIL: docs/citing.md:1 cites docs/gone.md, which does not exist")
    case("a real citation that ends the file with no newline still resolves",
         {"docs/present.md": "# present\n",
          "docs/citing.md": "See docs/present.md"},
         0, ("1 citation(s)", "OK: every cited path resolves (1 of 1"))


def case_range_on_missing() -> None:
    """Stripping the range must not turn a missing file into a passing citation."""
    case("a line range does not hide a missing document",
         {"docs/citing.md": "See `docs/gone.md:888-898`.\n"},
         1, "FAIL: docs/citing.md:1 cites docs/gone.md, which does not exist")


def case_parent_relative() -> None:
    """`../../docs/x.md` written from docs/ resolves to the same file as docs/x.md."""
    case("a ../../docs/ form resolves against the repository root",
         {"docs/target.md": "# target\n",
          "docs/citing.md": "See `../../docs/target.md`.\n"},
         0, "OK: every cited path resolves")


def load_checker():
    """Import the checker by path so a case can exercise resolves() on its own."""
    import importlib.util
    spec = importlib.util.spec_from_file_location("check_doc_references", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    sys.modules["check_doc_references"] = module
    spec.loader.exec_module(module)
    return module


def case_subdirectory_viewpoint() -> None:
    """A document in a subdirectory that names its neighbour as it sees it.

    The scan reads docs/*.md and the root README.md, so this case calls resolves() directly with
    a citation whose source sits under tools/idevice-webkit/ and whose path is written from there.
    """
    checker = load_checker()
    with tempfile.TemporaryDirectory() as work:
        root = Path(work)
        write(root, "tools/idevice-webkit/docs/rewrite-payload.md", "# payload\n")
        present = checker.Citation("docs/rewrite-payload.md", "tools/idevice-webkit/README.md", 1, False)
        absent = checker.Citation("docs/absent.md", "tools/idevice-webkit/README.md", 1, False)
        if not checker.resolves(root, present):
            failures.append("a subdirectory-relative path does not resolve from its own directory")
            return
        if checker.resolves(root, absent):
            failures.append("a missing subdirectory-relative path resolved")
            return
        # The same string from docs/ is root-relative, and docs/rewrite-payload.md does not exist.
        from_docs = checker.Citation("docs/rewrite-payload.md", "docs/other.md", 1, False)
        if checker.resolves(root, from_docs):
            failures.append("a docs/-relative citation resolved through tools/")
            return
    print("PASS a subdirectory-relative path resolves from its own directory and only there")


def case_full_tools_path_in_docs() -> None:
    """The form docs/ actually uses: the full path of the rewrite-payload document."""
    case("a full tools/idevice-webkit/docs/ path resolves",
         {"docs/citing.md": "See `tools/idevice-webkit/docs/rewrite-payload.md`.\n",
          "tools/idevice-webkit/docs/rewrite-payload.md": "# payload\n"},
         0, "OK: every cited path resolves")


def case_marked_and_resolving_not_double_counted() -> None:
    """A marked citation whose path exists resolves, and counts once in the totals.

    The marker reports a stale marker rather than a separate citation, so the summary denominator
    must be the citation count, not the sum of the resolved and marked lists.
    """
    case("a marked and resolving citation counts once in the totals",
         {"docs/target.md": "# target\n",
          "docs/citing.md": f"See `docs/target.md`. {MARKER}\nSee `docs/target.md`.\n"},
         0, ("2 citation(s)", "OK: every cited path resolves (2 of 2, 1 marked historical)"))
    case("a marked resolving citation plus a marked absent one stays one-to-one",
         {"docs/target.md": "# target\n",
          "docs/citing.md": f"See `docs/target.md`. {MARKER}\nSee `docs/gone.md`. {MARKER}\n"},
         0, ("2 citation(s)", "OK: every cited path resolves (1 of 2, 2 marked historical)"))


def case_no_citations() -> None:
    """A tree the extractor reads nothing from must fail loudly, not pass by default."""
    case("a tree with no citations fails",
         {"docs/empty.md": "No paths here.\n"},
         1, "FAIL: no citation was found")


def case_not_a_directory() -> None:
    """A wrong --root must be an error, not a clean pass."""
    with tempfile.TemporaryDirectory() as work:
        missing = Path(work) / "does-not-exist"
        result = run(missing)
    combined = result.stdout + result.stderr
    if result.returncode != 1 or "is not a directory" not in combined:
        failures.append(f"a non-directory --root fails: exit {result.returncode}\n{combined}")
        return
    print("PASS a non-directory --root fails")


def main() -> int:
    case_existing_document()
    case_missing_document()
    case_tools_full_path()
    case_tools_truncated_path()
    case_marker_on_line()
    case_marker_on_other_line()
    case_marker_on_existing_path()
    case_marked_and_resolving_not_double_counted()
    case_range_and_glob()
    case_glob_after_literal_prefix()
    case_missing_path_next_to_glob()
    case_markup_around_citation()
    case_widened_prefixes()
    case_widened_prefixes_keep_the_glob_rule()
    case_widened_prefixes_keep_the_markup_rule()
    case_underscore_inside_an_identifier()
    case_glob_ends_the_token()
    case_glob_shapes_are_not_citations()
    case_extensionless_eof()
    case_citation_ends_file_without_newline()
    case_range_on_missing()
    case_parent_relative()
    case_full_tools_path_in_docs()
    case_subdirectory_viewpoint()
    case_no_citations()
    case_not_a_directory()

    if failures:
        print(f"\n{len(failures)} failure(s):", file=sys.stderr)
        for failure in failures:
            print(f"- {failure}", file=sys.stderr)
        return 1
    print("\nall cases pass")
    return 0


if __name__ == "__main__":
    sys.exit(main())
