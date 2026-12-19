#!/usr/bin/env python3
"""Require every construct a registration section cites to exist in the workflow.

The seventeen documents that register their checker in .github/workflows/build-webkit.yml name the flag
initialisation, the precheck call, the echo line, the case arm, the post-apply recheck and the
standalone gate step. They name them by text: a flag assignment, a script invocation, a message, a
patch name or a step title. No section quotes a workflow line number or a step position.

The manifest is the whole gate, so a document the manifest omits is read by nothing. Every markdown
document under docs/ is therefore scanned for a heading in the registration family
(``REGISTRATION_FAMILY``), and a heading there must name a (document, section) pair the manifest
already refers to. The family is measured from the seventeen sections that exist and names only the words
that make a section a registration section, so 「没有执行的部分」 beside one is not one.

A line number cannot hold. Every gate added to the workflow shifts the lines below it, so a number
measured on one tip is stale on the next, and a merge that adds a step moves every anchor below the
edit. A step position moves the same way. The text of a construct does not move with the edit, so the
manifest is keyed on it and the checker resolves each entry against the file at run time.

For each manifest entry it checks three things:

  * the construct appears in exactly one workflow line, counted on the code before any trailing
    ``#``, so a construct deleted by an edit or duplicated by a careless merge fails here instead of
    after a 90-minute build, and a gate disabled by a comment no longer resolves;
  * the section still carries the text that cites the construct, so a document edited to describe
    something else cannot pass against a stale manifest;
  * the section carries no workflow line number, no step position and no absolute step or run-block
    total, because each of those is wrong after the next merge. The first two scans read the
    registration section only, not the rest of the document.

A step or run-block total is refused outside the registration sections too, in every markdown document
under docs/ and in the README. The workflow grows whenever a gate lands, so a total measured on one tip
is stale on the next wherever it is written, and a total that sits outside the registration sections is
the one no reader can check: two documents went on saying "60 steps, 54 with a run block" through two
merges that each added a step. The two scans split the document by line, so one total has one owner: a
line inside a registered section belongs to the section scan, which refuses any total, and every other
line belongs to the document-wide scan. Only that second scan exempts a dated reading — a clause that
names a past run id or a past commit or tip, because such a sentence reports what one measurement saw:
the ccache document's 「run 47853899900 是第一个走到 Build 步骤的 626 运行 … 此前的 26 个步骤全部
通过」 stays true as the workflow grows. It is read on the clause that carries the number (split at
``。！？；``), so a fresh total written beside a dated one is still refused. An ordinal (「第 28 个
步骤」) names a position rather than a total, and stays with the position scan.

Every citation in docs/*.md of the form ``.github/workflows/<name>.yml:<N>`` or of the bare
``<name>.yml:<N>`` that names one of those files is then checked against that workflow, every
``README.md:<N>`` citation against this checkout's README, and every ``docs/<file>.md:<N>`` citation
against that document under docs/. Only those forms are resolved: a bare ``:NNN`` with no file name,
and a citation outside docs/, are out of scope by design, because the first needs an antecedent the
checker does not track and the second is another directory's own gate.

A citation of a file inside this checkout is also checked when it names a patch under ``patches/``
or ``dopamine-basebin/``, or a file under ``scripts/``, ``tools/`` or ``packaging/``. Those are the
citations that drift silently: two edits to a patch moved every hunk below them and left forty
citations in docs/ pointing at comment blocks, one script rewrite left eight citations pinned to a
515-line snapshot of a file that is now 1828 lines, and four tool citations in docs/ went unread
until the tool directory joined this scan. Each is resolved against the file it names — the file
must exist, the number or range must be inside it, and at least one line of the cited range must be
non-blank — and a citation of a file the checkout does not hold fails naming that file.

The cited landing line is not required to hold code, and the range is not required to be free of
blank lines. A document that describes a patch's own explanatory comment cites that comment on
purpose: ``ios16-whole-18.3-deployment-path.md`` cites ``0001-systemhook-set-search-paths.patch:86-89
为注释``, so a rule that demanded code would reject a correct citation, and a range cited across a
blank line inside a hunk would fail for no reason. Requiring one non-blank line is the strongest
rule that neither rejects those citations nor passes one that lands on the blank line an edit left
behind.

Nothing outside this checkout is resolved, and a path there is skipped rather than failed. A
``../``-prefixed path names the outer repository — ``../../webkit-install-runbook.md:880-896`` is
declared there as a citation of a 1395-line file at commit ``7131280``, and the docs annotate each
such number with that commit — and a bare ``AGENTS.md``, ``build-state.md`` or
``webkit-install-runbook.md`` names that same outer tree. A gate that failed on a path it cannot
read would be wrong on every run and impossible to fix from inside this repository. A ``..``
segment inside a matched citation is a different shape and is refused: ``tools/../../outer.md:113``
starts with a directory this checkout holds, so the author meant to cite its file and wrote a path
that leaves the tree, and skipping it would lose that finding.

  * the cited range lies inside the file and is not blank;
  * the clause that carries the citation (split at ``。！？；``) also carries a backticked code span,
    and at least one of those spans appears on the first line of the cited range.

The first rule applies to every citable file. The second applies to a citation of the workflow the
manifest describes and to one of the README. Both name a single construct, and the manifest pins the
workflow construct by construct, so the first line of the range is the only line that can hold it. A
document that cites another workflow by line names a step or a line inside one step's run block, and
which one decides where the range has to open: a range that holds a ``^      - `` step boundary must
open on one, because that is the line the step a sentence names starts on, and a range with no step
boundary anywhere is a run-block citation whose opening has only to carry code. Either way the quoted
span is looked for anywhere in the range, read on the code portion of each line, since code inside a
``run:`` block sits many lines below the step that carries it. Blank lines inside such a range are
ordinary — a shell step separates its blocks with them — and a blank or comment-only opening line
always fails, since a citation that lands there names no construct. A citation of a workflow file the
checkout does not hold fails naming that file.

A citation of a workflow line or a README line names a construct, so a clause that carries no span
fails: nothing ties the number to anything the checker can resolve. A docs cross-reference is
different. The citing prose usually points at a passage of the other document rather than quoting it,
so its clause often carries no span at all; the bounds and blank-line checks are then the whole
contract, and the span rule applies only once the clause does quote something. A span that is a path
with one or more line suffixes (``docs/other.md:154/:192/:193``) names locations rather than a
construct, so it is skipped like any other path-like span and leaves the clause span-free.

The second rule is matched against the code portion of the cited workflow line, so a citation that
lands on a comment-only line cannot pass even when the comment repeats the quoted text: the construct
a sentence names is code, and a comment above or beside it is not where it lives. A README line is
read whole, because markdown has no trailing-comment rule to split off. It is read on the range's
first line rather than across the range, because a range's identity sits on its opening line: a
patch-table row names its patch there and an index entry opens on the line that links the document.
A one-line shift otherwise moves the neighbour into the range and the quoted text still resolves.
When that first line is a patch-table row whose first cell is a bare backticked patch name, the row
is identified by that cell alone, since the prose in the next cell names the patches the row fences.
The span match tolerates surrounding quotes, CJK brackets and runs of spaces, so an edit to the prose
around a construct does not trip it. A workflow or README citation whose clause carries no code span
at all also fails, because then the citation is not tied to anything the checker can resolve; a docs
cross-reference is accepted on bounds and blank lines alone in that case. Path-like spans
(``foo.mm:12``, ``docs/other.md:154/:192/:193``) and short spans with no letter or digit are skipped:
they name another file or carry no construct. A citation written directly after a Han character is
still a citation, so a stale number there is reported.

A citation written inside a patch body is resolved too. A patch is not a document under docs/, so
nothing else reads its citations: a sentence there names a workflow line the way a document's prose
does, and the numbers drift the same way. The scan reads ``patches/*.patch``, strips the leading
``+``, ``-`` or space a diff line carries, and resolves each ``<workflow>.yml:<N>`` or
``README.md:<N>`` hit against the file it names — ``.github/workflows/<name>.yml`` for a bare file
name. The cited range must be in bounds and non-blank, and one of the backticked spans of the
patch's own comment block must appear on the cited range's first line. The span is looked up over
the comment block rather than over one line because a patch comment is wrapped at the same width a
document is: ``(build-webkit.yml:77,`` ends its line and ``WK_BUILD_DEPLOYMENT_TARGET`` opens the
next. The scan is a function of its own and does not go through ``SECTIONS``/``REGISTRATIONS``: a
patch has no registration section, so the manifest has nothing to say about it.

The workflow size is measured from the parsed YAML and only reported; nothing is asserted against it.

Usage:
  scripts/check-workflow-anchors.py
  scripts/check-workflow-anchors.py --workflow .github/workflows/build-webkit.yml

  # exit 0: every cited construct resolves, every citation lands on the line it quotes, every section
  #         is free of moving numbers, and every registration section in docs/ is registered
  # exit 1: a construct is gone or ambiguous, a section stopped citing it, a section quotes a line
  #         number or a step position, any document quotes an undated step or run-block total, a
  #         registration section carries no Registration, or a citation of a workflow file, the README
  #         or another document under docs/ points at a line that no longer holds the quoted construct,
  #         or a citation written inside a patch body does the same
"""
from __future__ import annotations

import argparse
import re
import sys
from dataclasses import dataclass
from pathlib import Path

import yaml

# The files a document cites by line. A citation of any of them is resolved against the file at run
# time, so a number that an edit shifted fails at the citing sentence rather than going unnoticed.
WORKFLOW_PATH = ".github/workflows/build-webkit.yml"
README_PATH = "README.md"
# A document may cite any workflow by its path from the repository root, so the prefix is what tells a
# workflow citation apart from a docs one; the basename is the key under that prefix.
WORKFLOW_PREFIX = ".github/workflows/"
WORKFLOW_SUFFIX = ".yml"
# A cross-reference between two documents carries the path from the repository root, so the same
# spelling appears in the prose. Only the basename is used to find the file, under docs/.
DOC_PREFIX = "docs/"
DOC_SUFFIX = ".md"
# A patch body is a diff, so every line of it is prefixed with the column that says what the patch
# does to that line. The prefix is stripped before a citation is read, so a citation written on an
# added line and one written on a removed line resolve the same way.
PATCH_PREFIX = "patches/"
PATCH_SUFFIX = ".patch"
DIFF_PREFIXES = frozenset("+- ")

COREGRAPHICS = "docs/ios16-coregraphics-deployment-gates.md"
LIQUID_GLASS = "docs/ios16-liquid-glass-deployment-gate.md"
SPI_AUDIT_SPLIT = "docs/ios16-spi-audit-legacy-allowlist-split.md"
SECURE_CODING = "docs/ios16-secure-coding-deployment-gates.md"
ADVANCED_PRIVACY = "docs/ios16-advanced-privacy-protections-deployment-gate.md"
VECTOR_DATA = "docs/ios16-vector-data-private-data.md"
UITOUCH_ROLLANGLE = "docs/ios16-uitouch-rollangle-gate.md"
UI_GLASS_EFFECT = "docs/ios16-ui-glass-effect-gate.md"
PDF_PAGE_NUMBER_INDICATOR = "docs/ios16-pdf-page-number-indicator-flush-updates-gate.md"
CONTENT_SWIPE = "docs/ios16-content-swipe-gesture-recognizer-gate.md"
CM_TAGGED = "docs/ios16-cm-tagged-buffer-group-gates.md"
IPC_TRANSLATION = "docs/ios16-ipc-message-number-translation.md"
PASSKIT_DEFERRED = "docs/ios16-passkit-deferred-payment-gate.md"
CGALPHAGATE = "docs/ios16-cgalphagate-deployment-gates.md"
IMAGEIO_HDR = "docs/ios16-imageio-hdr-surface-gate.md"
NSURL_ENCODING = "docs/ios16-nsurl-encoding-invalid-characters-gate.md"
MATERIAL_HOSTING = "docs/ios16-material-hosting-deployment-gate.md"
UITEXTITEM = "docs/ios16-uitextitem-warning-view-deployment-gate.md"
WRITING_TOOLS = "docs/ios16-writing-tools-deployment-gate.md"

# The heading each section carries. A renamed or renumbered section fails here, because the manifest
# is filed under that title.
SECTIONS: tuple[tuple[str, str], ...] = (
    (COREGRAPHICS, "11. 工作流里的注册"),
    (LIQUID_GLASS, "8. 工作流里的注册"),
    (SPI_AUDIT_SPLIT, "9. 工作流里的注册"),
    (SECURE_CODING, "8. 工作流的注册位置与跳过条件"),
    (ADVANCED_PRIVACY, "8. 工作流的注册位置与跳过条件"),
    (VECTOR_DATA, "7. 工作流的两个判定条件与各树的答案"),
    (UITOUCH_ROLLANGLE, "6. 工作流在四个点注册"),
    (UI_GLASS_EFFECT, "9. 工作流中的四个注册点"),
    (PDF_PAGE_NUMBER_INDICATOR, "8. 工作流的注册位置"),
    (CONTENT_SWIPE, "8. 工作流接入点"),
    (CM_TAGGED, "8. 工作流的注册方式"),
    (IPC_TRANSLATION, "4.2.1 工作流对补丁落盘结果的三条断言"),
    (PASSKIT_DEFERRED, "8. 工作流的注册位置"),
    (CGALPHAGATE, "8. 工作流里的注册"),
    (IMAGEIO_HDR, "9. 工作流里的注册"),
    (NSURL_ENCODING, "7. 工作流的注册位置"),
    (MATERIAL_HOSTING, "7. 工作流里的注册"),
    (UITEXTITEM, "7. 工作流里的注册"),
    (WRITING_TOOLS, "7. 工作流里的注册"),
)


@dataclass(frozen=True)
class Registration:
    doc: str
    section: str
    # The text the section must carry. It is the construct's name, never a line number or a step
    # position, so it survives any edit that leaves the construct in place.
    cite: str
    # The regular expression that must match exactly one line of the workflow.
    pattern: str


REGISTRATIONS: tuple[Registration, ...] = (
    # CoreGraphics: two flags, two prechecks, two echoes, two case arms, three rechecks, two steps.
    Registration(COREGRAPHICS, "11. 工作流里的注册", "ref_needs_coregraphics_gate=0", r"^\s*ref_needs_coregraphics_gate=0$"),
    Registration(
        COREGRAPHICS,
        "11. 工作流里的注册",
        "ref_needs_coregraphics_spi_allowlist=0",
        r"^\s*ref_needs_coregraphics_spi_allowlist=0$",
    ),
    Registration(
        COREGRAPHICS,
        "11. 工作流里的注册",
        "check-coregraphics-deployment-gates.py --needs-gate",
        r"check-coregraphics-deployment-gates\.py --needs-gate",
    ),
    Registration(
        COREGRAPHICS,
        "11. 工作流里的注册",
        "check-coregraphics-deployment-gates.py --needs-allowlist",
        r"check-coregraphics-deployment-gates\.py --needs-allowlist",
    ),
    Registration(
        COREGRAPHICS,
        "11. 工作流里的注册",
        "the CoreGraphics colour-matrix and PDF area-of-interest gate patches are required",
        r"the CoreGraphics colour-matrix and PDF area-of-interest gate patches are required",
    ),
    Registration(
        COREGRAPHICS,
        "11. 工作流里的注册",
        "the CoreGraphics SPI allowlist patch is required",
        r"the CoreGraphics SPI allowlist patch is required",
    ),
    Registration(
        COREGRAPHICS,
        "11. 工作流里的注册",
        "ios16-cgstyle-colormatrix-blur-gate.patch|ios16-coregraphics-pdf-area-of-interest-gate.patch)",
        r"^\s*ios16-cgstyle-colormatrix-blur-gate\.patch\|ios16-coregraphics-pdf-area-of-interest-gate\.patch\)$",
    ),
    Registration(
        COREGRAPHICS,
        "11. 工作流里的注册",
        "ios16-spi-audit-legacy-coregraphics-symbols.patch)",
        r"^\s*ios16-spi-audit-legacy-coregraphics-symbols\.patch\)$",
    ),
    Registration(
        COREGRAPHICS,
        "11. 工作流里的注册",
        'basename "$p")" = ios16-cgstyle-colormatrix-blur-gate.patch',
        r'basename "\$p"\)" = ios16-cgstyle-colormatrix-blur-gate\.patch',
    ),
    Registration(
        COREGRAPHICS,
        "11. 工作流里的注册",
        'basename "$p")" = ios16-coregraphics-pdf-area-of-interest-gate.patch',
        r'basename "\$p"\)" = ios16-coregraphics-pdf-area-of-interest-gate\.patch',
    ),
    Registration(
        COREGRAPHICS,
        "11. 工作流里的注册",
        'basename "$p")" = ios16-spi-audit-legacy-coregraphics-symbols.patch',
        r'basename "\$p"\)" = ios16-spi-audit-legacy-coregraphics-symbols\.patch',
    ),
    # Liquid Glass: flag, precheck, echo, case arm, recheck, step.
    Registration(LIQUID_GLASS, "8. 工作流里的注册", "ref_needs_liquid_glass_gate=0", r"^\s*ref_needs_liquid_glass_gate=0$"),
    Registration(
        LIQUID_GLASS,
        "8. 工作流里的注册",
        "check-liquid-glass-gate.py --needs-gate",
        r"check-liquid-glass-gate\.py --needs-gate",
    ),
    Registration(
        LIQUID_GLASS,
        "8. 工作流里的注册",
        "the Liquid Glass deployment-target gate is required",
        r"the Liquid Glass deployment-target gate is required",
    ),
    Registration(
        LIQUID_GLASS,
        "8. 工作流里的注册",
        "ios16-liquid-glass-deployment-gate.patch)",
        r"^\s*ios16-liquid-glass-deployment-gate\.patch\)$",
    ),
    Registration(
        LIQUID_GLASS,
        "8. 工作流里的注册",
        'basename "$p")" = ios16-liquid-glass-deployment-gate.patch',
        r'basename "\$p"\)" = ios16-liquid-glass-deployment-gate\.patch',
    ),
    # SPI audit split: flag, precheck, echo, case arm, recheck, four steps.
    Registration(
        SPI_AUDIT_SPLIT,
        "9. 工作流里的注册",
        "ref_needs_spi_audit_legacy_split=0",
        r"^\s*ref_needs_spi_audit_legacy_split=0$",
    ),
    Registration(
        SPI_AUDIT_SPLIT,
        "9. 工作流里的注册",
        "check-allowedspi-legacy-split.py --needs-patch",
        r"check-allowedspi-legacy-split\.py --needs-patch",
    ),
    Registration(
        SPI_AUDIT_SPLIT,
        "9. 工作流里的注册",
        "the WebCore SPI audit allowlist split is required",
        r"the WebCore SPI audit allowlist split is required",
    ),
    Registration(
        SPI_AUDIT_SPLIT,
        "9. 工作流里的注册",
        "ios16-spi-audit-legacy-allowlist-split.patch)",
        r"^\s*ios16-spi-audit-legacy-allowlist-split\.patch\)$",
    ),
    Registration(
        SPI_AUDIT_SPLIT,
        "9. 工作流里的注册",
        'basename "$p")" = ios16-spi-audit-legacy-allowlist-split.patch',
        r'basename "\$p"\)" = ios16-spi-audit-legacy-allowlist-split\.patch',
    ),
    # Secure coding: flag, precheck, echo, two case arms, two rechecks, one step.
    Registration(
        SECURE_CODING,
        "8. 工作流的注册位置与跳过条件",
        "ref_needs_secure_coding_gates=0",
        r"^\s*ref_needs_secure_coding_gates=0$",
    ),
    Registration(
        SECURE_CODING,
        "8. 工作流的注册位置与跳过条件",
        "check-secure-coding-deployment-gates.py --needs-gate",
        r"check-secure-coding-deployment-gates\.py --needs-gate",
    ),
    Registration(
        SECURE_CODING,
        "8. 工作流的注册位置与跳过条件",
        "the secure coding deployment gate patches are required",
        r"the secure coding deployment gate patches are required",
    ),
    Registration(
        SECURE_CODING,
        "8. 工作流的注册位置与跳过条件",
        "ios16-secure-coding-nsurlrequest-gate.patch)",
        r"^\s*ios16-secure-coding-nsurlrequest-gate\.patch\)$",
    ),
    Registration(
        SECURE_CODING,
        "8. 工作流的注册位置与跳过条件",
        "ios16-secure-coding-protectionspace-gate.patch)",
        r"^\s*ios16-secure-coding-protectionspace-gate\.patch\)$",
    ),
    Registration(
        SECURE_CODING,
        "8. 工作流的注册位置与跳过条件",
        'basename "$p")" = ios16-secure-coding-nsurlrequest-gate.patch',
        r'basename "\$p"\)" = ios16-secure-coding-nsurlrequest-gate\.patch',
    ),
    Registration(
        SECURE_CODING,
        "8. 工作流的注册位置与跳过条件",
        'basename "$p")" = ios16-secure-coding-protectionspace-gate.patch',
        r'basename "\$p"\)" = ios16-secure-coding-protectionspace-gate\.patch',
    ),
    # Advanced privacy: four prechecks, four rechecks, four steps. It shares the allowlist split's
    # precheck and recheck lines with the split document, which cites the same constructs.
    Registration(
        ADVANCED_PRIVACY,
        "8. 工作流的注册位置与跳过条件",
        "check-advanced-privacy-protections-gate.py --needs-gate",
        r"check-advanced-privacy-protections-gate\.py --needs-gate",
    ),
    Registration(
        ADVANCED_PRIVACY,
        "8. 工作流的注册位置与跳过条件",
        "check-ui-window-scene-geometry-coordinate-space.py --needs-gate",
        r"check-ui-window-scene-geometry-coordinate-space\.py --needs-gate",
    ),
    Registration(
        ADVANCED_PRIVACY,
        "8. 工作流的注册位置与跳过条件",
        "check-uikit-scrollbar-color-guard.py --needs-guard",
        r"check-uikit-scrollbar-color-guard\.py --needs-guard",
    ),
    Registration(
        ADVANCED_PRIVACY,
        "8. 工作流的注册位置与跳过条件",
        "check-allowedspi-legacy-split.py --needs-patch",
        r"check-allowedspi-legacy-split\.py --needs-patch",
    ),
    Registration(
        ADVANCED_PRIVACY,
        "8. 工作流的注册位置与跳过条件",
        'basename "$p")" = ios16-advanced-privacy-protections-deployment-gate.patch',
        r'basename "\$p"\)" = ios16-advanced-privacy-protections-deployment-gate\.patch',
    ),
    Registration(
        ADVANCED_PRIVACY,
        "8. 工作流的注册位置与跳过条件",
        'basename "$p")" = ios16-ui-window-scene-geometry-coordinate-space-gate.patch',
        r'basename "\$p"\)" = ios16-ui-window-scene-geometry-coordinate-space-gate\.patch',
    ),
    Registration(
        ADVANCED_PRIVACY,
        "8. 工作流的注册位置与跳过条件",
        'basename "$p")" = ios16-uiscrollview-scroll-indicator-color-guard.patch',
        r'basename "\$p"\)" = ios16-uiscrollview-scroll-indicator-color-guard\.patch',
    ),
    Registration(
        ADVANCED_PRIVACY,
        "8. 工作流的注册位置与跳过条件",
        'basename "$p")" = ios16-spi-audit-legacy-allowlist-split.patch',
        r'basename "\$p"\)" = ios16-spi-audit-legacy-allowlist-split\.patch',
    ),
    # Vector data: the apply command, the two-condition test, the case arm and its skip message.
    # Vector data section 6 is a source-tree section: its line numbers name WebKit files, so it is
    # checked for the construct it cites but not scanned for stray workflow numbers, which is why it
    # is absent from SECTIONS.
    Registration(
        VECTOR_DATA,
        "6. 补丁的 hunk 上下文跨过了两棵树的分歧点",
        'git -C WebKit apply --unidiff-zero -v "$PWD/$p"',
        r"git -C WebKit apply --unidiff-zero -v \"\$PWD/\$p\"",
    ),
    Registration(
        VECTOR_DATA,
        "7. 工作流的两个判定条件与各树的答案",
        "if grep -qF 'magicCookie.data()'",
        r"if grep -qF 'magicCookie\.data\(\)'",
    ),
    Registration(
        VECTOR_DATA,
        "7. 工作流的两个判定条件与各树的答案",
        "ref_needs_vector_data_gates=1",
        r"ref_needs_vector_data_gates=1",
    ),
    Registration(
        VECTOR_DATA,
        "7. 工作流的两个判定条件与各树的答案",
        "ios16-vector-data-private-callers.patch)",
        r"^\s*ios16-vector-data-private-callers\.patch\)$",
    ),
    Registration(
        VECTOR_DATA,
        "7. 工作流的两个判定条件与各树的答案",
        "does not write a Vector through the private data()",
        r"does not write a Vector through the private data\(\)",
    ),
    # UITouch rollAngle: flag, case arm, step.
    Registration(
        UITOUCH_ROLLANGLE,
        "6. 工作流在四个点注册",
        "ref_needs_uitouch_rollangle_gate=0",
        r"^\s*ref_needs_uitouch_rollangle_gate=0$",
    ),
    Registration(
        UITOUCH_ROLLANGLE,
        "6. 工作流在四个点注册",
        "ios16-uitouch-rollangle-deployment-gate.patch",
        r"^\s*ios16-uitouch-rollangle-deployment-gate\.patch\)$",
    ),
    # UI glass effect: flag, echo, case arm, step.
    Registration(
        UI_GLASS_EFFECT,
        "9. 工作流中的四个注册点",
        "ref_needs_ui_glass_effect_gate=0",
        r"^\s*ref_needs_ui_glass_effect_gate=0$",
    ),
    Registration(
        UI_GLASS_EFFECT,
        "9. 工作流中的四个注册点",
        "the UI glass effect gate patch is required",
        r"the UI glass effect gate patch is required",
    ),
    Registration(
        UI_GLASS_EFFECT,
        "9. 工作流中的四个注册点",
        "ios16-ui-glass-effect-deployment-gate.patch)",
        r"^\s*ios16-ui-glass-effect-deployment-gate\.patch\)$",
    ),
    # PDF page number indicator: flag, precheck, echo, case arm, post-apply recheck, step.
    Registration(
        PDF_PAGE_NUMBER_INDICATOR,
        "8. 工作流的注册位置",
        "ref_needs_pdf_page_number_indicator_gate=0",
        r"^\s*ref_needs_pdf_page_number_indicator_gate=0$",
    ),
    Registration(
        PDF_PAGE_NUMBER_INDICATOR,
        "8. 工作流的注册位置",
        "check-pdf-page-number-indicator-gate.py --needs-gate",
        r"check-pdf-page-number-indicator-gate\.py --needs-gate",
    ),
    Registration(
        PDF_PAGE_NUMBER_INDICATOR,
        "8. 工作流的注册位置",
        "the PDF page number indicator flush-updates gate patch is required",
        r"the PDF page number indicator flush-updates gate patch is required",
    ),
    Registration(
        PDF_PAGE_NUMBER_INDICATOR,
        "8. 工作流的注册位置",
        "ios16-pdf-page-number-indicator-flush-updates-gate.patch)",
        r"^\s*ios16-pdf-page-number-indicator-flush-updates-gate\.patch\)$",
    ),
    Registration(
        PDF_PAGE_NUMBER_INDICATOR,
        "8. 工作流的注册位置",
        'basename "$p")" = ios16-pdf-page-number-indicator-flush-updates-gate.patch',
        r'basename "\$p"\)" = ios16-pdf-page-number-indicator-flush-updates-gate\.patch',
    ),
    # Content swipe: flag, case arm, step.
    Registration(
        CONTENT_SWIPE,
        "8. 工作流接入点",
        "ref_needs_content_swipe_gesture_recognizer_gate",
        r"^\s*ref_needs_content_swipe_gesture_recognizer_gate=0$",
    ),
    Registration(
        CONTENT_SWIPE,
        "8. 工作流接入点",
        "ios16-content-swipe-gesture-recognizer-deployment-gate.patch",
        r"^\s*ios16-content-swipe-gesture-recognizer-deployment-gate\.patch\)$",
    ),
    # CM tagged buffer group: the flag, and the two greps of its predicate. The first grep must find
    # the symbol, the second must not find the switch; both are pinned with their operator so the
    # comment above the predicate, which names the same strings, is not counted.
    Registration(
        CM_TAGGED,
        "8. 工作流的注册方式",
        "ref_needs_cmtag_decode_gates",
        r"^\s*ref_needs_cmtag_decode_gates=1$",
    ),
    Registration(
        CM_TAGGED,
        "8. 工作流的注册方式",
        "CMTaggedBufferGroupFormatDescriptionCreateForTaggedBufferGroup",
        r"^\s*(?:if )?grep -qF 'CMTaggedBufferGroupFormatDescriptionCreateForTaggedBufferGroup'",
    ),
    Registration(
        CM_TAGGED,
        "8. 工作流的注册方式",
        "CM_TAGGED_BUFFER_GROUP",
        r"^\s*! grep -qF 'CM_TAGGED_BUFFER_GROUP'",
    ),
    # IPC translation: the three assertions on what the patch wrote.
    Registration(
        IPC_TRANSLATION,
        "4.2.1 工作流对补丁落盘结果的三条断言",
        "PATCH NEW FILE MISSING:",
        r"PATCH NEW FILE MISSING:",
    ),
    Registration(
        IPC_TRANSLATION,
        "4.2.1 工作流对补丁落盘结果的三条断言",
        "PATCH INCLUDE UNRESOLVED:",
        r"PATCH INCLUDE UNRESOLVED:",
    ),
    Registration(
        IPC_TRANSLATION,
        "4.2.1 工作流对补丁落盘结果的三条断言",
        "translateOutgoingMessageName",
        r"git -C WebKit grep -q translateOutgoingMessageName",
    ),
    # PassKit deferred payments: flag, precheck, echo, case arm, post-apply proof, step.
    Registration(
        PASSKIT_DEFERRED,
        "8. 工作流的注册位置",
        "ref_needs_passkit_deferred_payments_gate=0",
        r"^\s*ref_needs_passkit_deferred_payments_gate=0$",
    ),
    Registration(
        PASSKIT_DEFERRED,
        "8. 工作流的注册位置",
        "check-passkit-deferred-payments-gate.py --needs-gate",
        r"check-passkit-deferred-payments-gate\.py --needs-gate",
    ),
    Registration(
        PASSKIT_DEFERRED,
        "8. 工作流的注册位置",
        "ref_needs_passkit_deferred_payments_gate",
        r"the PassKit deferred payments deployment-target gate is required",
    ),
    Registration(
        PASSKIT_DEFERRED,
        "8. 工作流的注册位置",
        "ios16-passkit-deferred-payment-gate.patch)",
        r"^\s*ios16-passkit-deferred-payment-gate\.patch\)$",
    ),
    Registration(
        PASSKIT_DEFERRED,
        "8. 工作流的注册位置",
        'basename "$p")" = ios16-passkit-deferred-payment-gate.patch',
        r'basename "\$p"\)" = ios16-passkit-deferred-payment-gate\.patch',
    ),
    # CG/CT/IOSurface alpha gates: flag, the status variable that identifies the plan-check block,
    # the precheck call, the echo, the skip branch, the post-apply init and its recheck condition.
    # The three patches share one flag, so the section names the flag where a per-patch document
    # would name its own.
    Registration(CGALPHAGATE, "8. 工作流里的注册", "ref_needs_cgalphagate_gates=0", r"^\s*ref_needs_cgalphagate_gates=0$"),
    Registration(CGALPHAGATE, "8. 工作流里的注册", "cgalphagate_status=0", r"^\s*cgalphagate_status=0$"),
    Registration(
        CGALPHAGATE,
        "8. 工作流里的注册",
        "以 `--needs-gate` 跑检查脚本",
        r"check-cgalphagate-deployment-gates\.py --needs-gate",
    ),
    Registration(
        CGALPHAGATE,
        "8. 工作流里的注册",
        "the CoreGraphics, CoreText and IOSurface alpha gates are required in ${WEBKIT_REF}:",
        r"the CoreGraphics, CoreText and IOSurface alpha gates are required in \$\{WEBKIT_REF\}:",
    ),
    Registration(
        CGALPHAGATE,
        "8. 工作流里的注册",
        'if [ "$ref_needs_cgalphagate_gates" != 1 ]',
        r'^\s*if \[ "\$ref_needs_cgalphagate_gates" != 1 \]; then$',
    ),
    Registration(CGALPHAGATE, "8. 工作流里的注册", "cgalphagate_applied=0", r"^\s*cgalphagate_applied=0$"),
    Registration(
        CGALPHAGATE,
        "8. 工作流里的注册",
        'if [ "$cgalphagate_applied" = 1 ]',
        r'^\s*if \[ "\$cgalphagate_applied" = 1 \]; then$',
    ),
    # ImageIO HDR surface: flag, precheck, echo, case arm, post-apply recheck.
    Registration(IMAGEIO_HDR, "9. 工作流里的注册", "ref_needs_imageio_hdr_gate=0", r"^\s*ref_needs_imageio_hdr_gate=0$"),
    Registration(
        IMAGEIO_HDR,
        "9. 工作流里的注册",
        "check-imageio-hdr-surface-gate.py --needs-gate",
        r"check-imageio-hdr-surface-gate\.py --needs-gate",
    ),
    Registration(
        IMAGEIO_HDR,
        "9. 工作流里的注册",
        "the ImageIO HDR surface gate patch is required in ${WEBKIT_REF}:",
        r"the ImageIO HDR surface gate patch is required in \$\{WEBKIT_REF\}:",
    ),
    Registration(
        IMAGEIO_HDR,
        "9. 工作流里的注册",
        "ios16-imageio-hdr-surface-gate.patch)",
        r"^\s*ios16-imageio-hdr-surface-gate\.patch\)$",
    ),
    Registration(
        IMAGEIO_HDR,
        "9. 工作流里的注册",
        'basename "$p")" = ios16-imageio-hdr-surface-gate.patch',
        r'basename "\$p"\)" = ios16-imageio-hdr-surface-gate\.patch',
    ),
    # NSURL encoding invalid characters: flag, precheck, echo, case arm, skip branch, recheck. The
    # case arm and the skip branch are two lines of one row, so both are registered.
    Registration(
        NSURL_ENCODING,
        "7. 工作流的注册位置",
        "ref_needs_nsurl_encoding_gate=0",
        r"^\s*ref_needs_nsurl_encoding_gate=0$",
    ),
    Registration(
        NSURL_ENCODING,
        "7. 工作流的注册位置",
        "python3 scripts/check-nsurl-encoding-invalid-characters-gate.py --needs-gate",
        r"python3 scripts/check-nsurl-encoding-invalid-characters-gate\.py --needs-gate",
    ),
    Registration(
        NSURL_ENCODING,
        "7. 工作流的注册位置",
        "the NSURL encoding initializer gate patch is required in ${WEBKIT_REF}:",
        r"the NSURL encoding initializer gate patch is required in \$\{WEBKIT_REF\}:",
    ),
    Registration(
        NSURL_ENCODING,
        "7. 工作流的注册位置",
        "ios16-nsurl-encoding-invalid-characters-gate.patch)",
        r"^\s*ios16-nsurl-encoding-invalid-characters-gate\.patch\)$",
    ),
    Registration(
        NSURL_ENCODING,
        "7. 工作流的注册位置",
        'if [ "$ref_needs_nsurl_encoding_gate" = 1 ]',
        r'^\s*if \[ "\$ref_needs_nsurl_encoding_gate" = 1 \]; then$',
    ),
    Registration(
        NSURL_ENCODING,
        "7. 工作流的注册位置",
        'basename "$p")" = ios16-nsurl-encoding-invalid-characters-gate.patch',
        r'basename "\$p"\)" = ios16-nsurl-encoding-invalid-characters-gate\.patch',
    ),
    # Material hosting: flag, precheck, its error branch, echo, case arm, skip reason, recheck and
    # its call. Eight constructs plus the step; the case arm and the skip reason are two lines of one
    # row, so both are registered. Every cite sits in the section's table, which is why each one is a
    # construct name rather than prose about the construct.
    Registration(
        MATERIAL_HOSTING,
        "7. 工作流里的注册",
        "ref_needs_material_hosting_gate=0",
        r"^\s*ref_needs_material_hosting_gate=0$",
    ),
    Registration(
        MATERIAL_HOSTING,
        "7. 工作流里的注册",
        "python3 scripts/check-material-hosting-gate.py --needs-gate",
        r"python3 scripts/check-material-hosting-gate\.py --needs-gate",
    ),
    Registration(
        MATERIAL_HOSTING,
        "7. 工作流里的注册",
        "::error::check-material-hosting-gate.py cannot read",
        r"::error::check-material-hosting-gate\.py cannot read",
    ),
    Registration(
        MATERIAL_HOSTING,
        "7. 工作流里的注册",
        "the material hosting gate patch is required in ${WEBKIT_REF}:",
        r"the material hosting gate patch is required in \$\{WEBKIT_REF\}:",
    ),
    Registration(
        MATERIAL_HOSTING,
        "7. 工作流里的注册",
        "ios16-material-hosting-deployment-gate.patch)",
        r"^\s*ios16-material-hosting-deployment-gate\.patch\)$",
    ),
    Registration(
        MATERIAL_HOSTING,
        "7. 工作流里的注册",
        "has no unguarded HAVE_MATERIAL_HOSTING block to gate",
        r"has no unguarded HAVE_MATERIAL_HOSTING block to gate",
    ),
    Registration(
        MATERIAL_HOSTING,
        "7. 工作流里的注册",
        'basename "$p")" = ios16-material-hosting-deployment-gate.patch',
        r'basename "\$p"\)" = ios16-material-hosting-deployment-gate\.patch',
    ),
    Registration(
        MATERIAL_HOSTING,
        "7. 工作流里的注册",
        "if ! python3 scripts/check-material-hosting-gate.py",
        r"^\s*if ! python3 scripts/check-material-hosting-gate\.py",
    ),
    # UITextItem warning view: the same seven constructs plus the step. The skip reason is its own
    # row here because the case arm and the reason are two lines and each is a place a reader looks.
    # PATCH APPLIED BUT HAS NO EFFECT is left out: that string appears once per gate, so a pattern for
    # it would match many lines and cannot be pinned to this doc.
    Registration(
        UITEXTITEM,
        "7. 工作流里的注册",
        "ref_needs_uitextitem_warning_view_gate=0",
        r"^\s*ref_needs_uitextitem_warning_view_gate=0$",
    ),
    Registration(
        UITEXTITEM,
        "7. 工作流里的注册",
        "python3 scripts/check-uitextitem-warning-view-gate.py --needs-gate",
        r"python3 scripts/check-uitextitem-warning-view-gate\.py --needs-gate",
    ),
    Registration(
        UITEXTITEM,
        "7. 工作流里的注册",
        "::error::check-uitextitem-warning-view-gate.py cannot read or preprocess",
        r"::error::check-uitextitem-warning-view-gate\.py cannot read or preprocess",
    ),
    Registration(
        UITEXTITEM,
        "7. 工作流里的注册",
        "the UITextItem warning view gate patch is required in ${WEBKIT_REF}:",
        r"the UITextItem warning view gate patch is required in \$\{WEBKIT_REF\}:",
    ),
    Registration(
        UITEXTITEM,
        "7. 工作流里的注册",
        "ios16-uitextitem-warning-view-deployment-gate.patch)",
        r"^\s*ios16-uitextitem-warning-view-deployment-gate\.patch\)$",
    ),
    Registration(
        UITEXTITEM,
        "7. 工作流里的注册",
        "has no unguarded UITextItem delegate method to gate",
        r"has no unguarded UITextItem delegate method to gate",
    ),
    Registration(
        UITEXTITEM,
        "7. 工作流里的注册",
        'basename "$p")" = ios16-uitextitem-warning-view-deployment-gate.patch',
        r'basename "\$p"\)" = ios16-uitextitem-warning-view-deployment-gate\.patch',
    ),
    Registration(
        UITEXTITEM,
        "7. 工作流里的注册",
        "if ! python3 scripts/check-uitextitem-warning-view-gate.py",
        r'^\s*if ! python3 scripts/check-uitextitem-warning-view-gate\.py \\$',
    ),
    # Writing Tools / text cursor / conversation context: two patches, two flags, two prechecks, two
    # echoes, two case arms, two rechecks and one step. The step is registered once because one run
    # over the six files answers both halves.
    Registration(
        WRITING_TOOLS,
        "7. 工作流里的注册",
        "ref_needs_text_cursor_and_conversation_context_gate=0",
        r"^\s*ref_needs_text_cursor_and_conversation_context_gate=0$",
    ),
    Registration(
        WRITING_TOOLS,
        "7. 工作流里的注册",
        "ref_needs_writing_tools_gate=0",
        r"^\s*ref_needs_writing_tools_gate=0$",
    ),
    Registration(
        WRITING_TOOLS,
        "7. 工作流里的注册",
        "check-writing-tools-gate.py --needs-gate --scope platform-have",
        r"check-writing-tools-gate\.py --needs-gate --scope platform-have",
    ),
    Registration(
        WRITING_TOOLS,
        "7. 工作流里的注册",
        "check-writing-tools-gate.py --needs-gate --scope writing-tools",
        r"check-writing-tools-gate\.py --needs-gate --scope writing-tools",
    ),
    Registration(
        WRITING_TOOLS,
        "7. 工作流里的注册",
        "::error::check-writing-tools-gate.py cannot read PlatformHave.h",
        r"::error::check-writing-tools-gate\.py cannot read PlatformHave\.h",
    ),
    Registration(
        WRITING_TOOLS,
        "7. 工作流里的注册",
        "::error::check-writing-tools-gate.py cannot read PlatformEnableCocoa.h",
        r"::error::check-writing-tools-gate\.py cannot read PlatformEnableCocoa\.h",
    ),
    Registration(
        WRITING_TOOLS,
        "7. 工作流里的注册",
        "the text cursor and conversation context gate patch is required in ${WEBKIT_REF}:",
        r"the text cursor and conversation context gate patch is required in \$\{WEBKIT_REF\}:",
    ),
    Registration(
        WRITING_TOOLS,
        "7. 工作流里的注册",
        "the Writing Tools gate patch is required in ${WEBKIT_REF}:",
        r"the Writing Tools gate patch is required in \$\{WEBKIT_REF\}:",
    ),
    Registration(
        WRITING_TOOLS,
        "7. 工作流里的注册",
        "ios16-text-cursor-and-conversation-context-gate.patch)",
        r"^\s*ios16-text-cursor-and-conversation-context-gate\.patch\)$",
    ),
    Registration(
        WRITING_TOOLS,
        "7. 工作流里的注册",
        "ios16-writing-tools-deployment-gate.patch)",
        r"^\s*ios16-writing-tools-deployment-gate\.patch\)$",
    ),
    Registration(
        WRITING_TOOLS,
        "7. 工作流里的注册",
        "already keys the text cursor and conversation context macros on a deployment target",
        r"already keys the text cursor and conversation context macros on a deployment target",
    ),
    Registration(
        WRITING_TOOLS,
        "7. 工作流里的注册",
        "already keys ENABLE_WRITING_TOOLS on a deployment target",
        r"already keys ENABLE_WRITING_TOOLS on a deployment target",
    ),
    Registration(
        WRITING_TOOLS,
        "7. 工作流里的注册",
        'basename "$p")" = ios16-text-cursor-and-conversation-context-gate.patch',
        r'basename "\$p"\)" = ios16-text-cursor-and-conversation-context-gate\.patch',
    ),
    Registration(
        WRITING_TOOLS,
        "7. 工作流里的注册",
        'basename "$p")" = ios16-writing-tools-deployment-gate.patch',
        r'basename "\$p"\)" = ios16-writing-tools-deployment-gate\.patch',
    ),
    Registration(
        WRITING_TOOLS,
        "7. 工作流里的注册",
        "check-writing-tools-gate.py --scope platform-have",
        r"check-writing-tools-gate\.py --scope platform-have \\?$",
    ),
    Registration(
        WRITING_TOOLS,
        "7. 工作流里的注册",
        "check-writing-tools-gate.py --scope writing-tools",
        r"check-writing-tools-gate\.py --scope writing-tools",
    ),
    # The SPI allowlist half: the patch's fifth file is the Writing Tools entry in AllowedSPI.toml,
    # and both call sites pass the flag only when that file exists, so each names its own array.
    Registration(
        WRITING_TOOLS,
        "7. 工作流里的注册",
        "writing_tools_allowed_spi=()",
        r"^\s*writing_tools_allowed_spi=\(\)$",
    ),
    Registration(
        WRITING_TOOLS,
        "7. 工作流里的注册",
        "allowed_spi_args=(--allowed-spi WebKit/Source/WebCore/Configurations/AllowedSPI.toml)",
        r"^\s*allowed_spi_args=\(--allowed-spi WebKit/Source/WebCore/Configurations/AllowedSPI\.toml\)$",
    ),
)


@dataclass(frozen=True)
class StepRegistration:
    doc: str
    section: str
    # The title the workflow gives the step. The section cites it and nothing else: the position is
    # measured on every run and printed, never stored.
    title: str


STEP_REGISTRATIONS: tuple[StepRegistration, ...] = (
    StepRegistration(COREGRAPHICS, "11. 工作流里的注册", "Check the CoreGraphics macros are off at an iOS 16 deployment target"),
    StepRegistration(COREGRAPHICS, "11. 工作流里的注册", "Check the CoreGraphics SPI names are gated in the legacy allowlists"),
    StepRegistration(LIQUID_GLASS, "8. 工作流里的注册", "Check the Liquid Glass scroll-pocket API is behind a 26.0 deployment target"),
    StepRegistration(SPI_AUDIT_SPLIT, "9. 工作流里的注册", "Check the WebCore SPI allowlist gates the six legacy names behind iOS 17.0"),
    StepRegistration(SPI_AUDIT_SPLIT, "9. 工作流里的注册", "Check the advanced privacy protections macro is off at an iOS 16 deployment target"),
    StepRegistration(SPI_AUDIT_SPLIT, "9. 工作流里的注册", "Check the window scene geometry reads are unreachable from the 16.1 build"),
    StepRegistration(SPI_AUDIT_SPLIT, "9. 工作流里的注册", "Check the scroll indicator color sends are behind a capability test"),
    StepRegistration(SECURE_CODING, "8. 工作流的注册位置与跳过条件", "Check both secure coding macros follow their deployment-target clauses"),
    StepRegistration(ADVANCED_PRIVACY, "8. 工作流的注册位置与跳过条件", "Check the advanced privacy protections macro is off at an iOS 16 deployment target"),
    StepRegistration(ADVANCED_PRIVACY, "8. 工作流的注册位置与跳过条件", "Check the window scene geometry reads are unreachable from the 16.1 build"),
    StepRegistration(ADVANCED_PRIVACY, "8. 工作流的注册位置与跳过条件", "Check the scroll indicator color sends are behind a capability test"),
    StepRegistration(ADVANCED_PRIVACY, "8. 工作流的注册位置与跳过条件", "Check the WebCore SPI allowlist gates the six legacy names behind iOS 17.0"),
    StepRegistration(UITOUCH_ROLLANGLE, "6. 工作流在四个点注册", "Check HAVE(UITOUCH_ROLLANGLE) is off below iOS 17.5"),
    StepRegistration(UI_GLASS_EFFECT, "9. 工作流中的四个注册点", "Check the UI glass effect macro is off below an iOS 26 deployment target"),
    StepRegistration(PDF_PAGE_NUMBER_INDICATOR, "8. 工作流的注册位置", "Check the PDF page number indicator flush option is behind an iOS 26 deployment target"),
    StepRegistration(CONTENT_SWIPE, "8. 工作流接入点", "Check HAVE_CONTENT_SWIPE_GESTURE_RECOGNIZER is off below iOS 26.0"),
    StepRegistration(
        PASSKIT_DEFERRED,
        "8. 工作流的注册位置",
        "Check HAVE(PASSKIT_DEFERRED_PAYMENTS) is off below iOS 16.4",
    ),
    StepRegistration(
        CGALPHAGATE,
        "8. 工作流里的注册",
        "Check the CoreGraphics, CoreText and IOSurface switches are behind their deployment targets",
    ),
    StepRegistration(
        IMAGEIO_HDR,
        "9. 工作流里的注册",
        "Check the ImageIO HDR surface is compiled out below its deployment target",
    ),
    StepRegistration(
        NSURL_ENCODING,
        "7. 工作流的注册位置",
        "Check the NSURL encoding initializer is unreachable from the 16.1 build",
    ),
    StepRegistration(
        MATERIAL_HOSTING,
        "7. 工作流里的注册",
        "Check HAVE_MATERIAL_HOSTING is off below iOS 26.0",
    ),
    StepRegistration(
        UITEXTITEM,
        "7. 工作流里的注册",
        "Check the two UITextItem delegate methods are compiled out below iOS 17.0",
    ),
    StepRegistration(
        WRITING_TOOLS,
        "7. 工作流里的注册",
        "Check the Writing Tools, text cursor and conversation context names are out of a 16.1 build",
    ),
)

# Tokens in these sections that cite a line in another file, not the workflow. They stay out of the
# line-token scan; every other line token is a workflow anchor that would move with the next edit.
FOREIGN_ANCHORS: dict[tuple[str, str], frozenset[str]] = {
    (VECTOR_DATA, "7. 工作流的两个判定条件与各树的答案"): frozenset({":397", ":85", ":356"}),
}

COUNT_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\d+\s*个步骤"),
    re.compile(r"\d+\s*个\s*`run:`\s*块"),
    re.compile(r"\d+\s*个带\s*`run:`\s*块"),
)

# An ordinal names a position, not a total. It is stripped before the count scan so a step position
# is reported once, by ``check_positions``, and not twice.
STEP_ORDINAL = re.compile(r"第\s*\d+\s*个步骤")

# A sentence that names a run, a commit or a tip reports what that one measurement saw, so the total it
# quotes stays true as the workflow or the tree grows. A run is a long digit string. A commit or a tip
# has to be introduced as one — ``commit``, ``HEAD``, ``tip``, or the preposition 在 that dates a
# reading — because the bare hex shape is also how a word like ``effaced`` or an address like
# ``0x2c78fb2b07`` looks, and an unrelated token in the same clause must not date the total beside it.
# The hex run needs a letter among its digits too: without it a bare 1000000 or a date 20261214 reads
# as a commit. A backticked token is introduced on its own, because a code span that holds only a hex
# run is a name the document marks as a value rather than a word in the prose.
PAST_MEASUREMENT = re.compile(
    r"(?<![\w-])run\s+\d{6,}"
    r"|(?:\bcommit\b|\bHEAD\b|\btip\b|在)\s*[`（(]?\s*(?=[0-9a-f]*[a-f])[0-9a-f]{7,}(?![0-9a-fA-F])"
    r"|`(?=[0-9a-f]*[a-f])[0-9a-f]{7,}`",
    re.ASCII,
)

# A step position moves whenever a step is added above it, exactly like a line number.
POSITION_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"第\s*\d+\s*个步骤"),
    re.compile(r"下标\s*\d+"),
)

LINE_TOKEN = re.compile(r":\d+(?:-\d+)?(?![\d])")

# A citation names a citable file and carries a line or a range. A bare ``:NNN`` needs an antecedent,
# so only this form is resolved against the file. A workflow is cited either by its path from the
# repository root or by its bare file name, whichever workflow it is; a docs cross-reference is
# written as ``docs/<file>.md:<N>`` and its basename is what locates the target under docs/.
# ``re.ASCII`` keeps the lookbehind from treating a Han character as a word character: a citation
# written directly after one is still a citation, and only an ASCII path character or letter continues
# the filename in front of it. The lookbehind also rejects ``docs/a.md:12`` written after another path,
# so a citation embedded in a longer path is not read as a cross-reference to docs/, and it stops the
# bare alternative from matching the ``basebin-build.yml`` inside ``.github/workflows/basebin-build.yml``.
CITATION = re.compile(
    r"(?<![\w./-])((?:\.github/workflows/)?[A-Za-z0-9._-]+\.yml|README\.md|docs/[A-Za-z0-9._-]+\.md)"
    r":(\d+)(?:-(\d+))?",
    re.ASCII,
)

# A patch, a script or a tool inside this checkout, cited by its path from the repository root. The
# lookbehind is what keeps a ``../``-prefixed citation out: the outer repository's files are not read
# here, and the slash in front of the path is a path character, so
# ``../../webkit-install-runbook.md:113``, ``../patches/x.patch:9`` and ``../tools/x.c:9`` never
# match this expression at all. The last three directories nest, because a tool is cited where it
# lives (``tools/idevice-webkit/src/claim_images.c:7-52``); a patch never does, so its alternative
# stays one segment.
SOURCE_CITATION = re.compile(
    r"(?<![\w./-])((?:patches|dopamine-basebin)/[A-Za-z0-9._-]+\.patch"
    r"|(?:scripts|tools|packaging)/[A-Za-z0-9._-]+(?:/[A-Za-z0-9._-]+)*\.[A-Za-z0-9]+)"
    r":(\d+)(?:-(\d+))?",
    re.ASCII,
)

# A patch-table row carries the patch name in its first cell, in backticks and with no spaces. When a
# citation lands on such a row, that cell is the row's identity: the prose beside it names whatever
# the patch touches, which includes the patches above and below it.
PATCH_CELL = re.compile(r"`ios16-[a-z0-9-]+`")

# A code span is one backticked phrase; the sentence around a citation is split at Chinese clause
# endings, so a citation is checked against the clause that carries it and not the whole paragraph.
SPAN = re.compile(r"`([^`\n]+)`")
SENTENCE_END = re.compile(r"[。！？；]")
# A patch comment is usually plain ASCII prose, so its sentences end at the ASCII marks too. The
# lookahead keeps a version (``18.3``) and a path (``Platform/IPC/Encoder.cpp``) from cutting the
# clause that names a construct, which a bare ``.`` would.
ASCII_SENTENCE_END = re.compile(r"(?<![0-9])[.!?;](?=\s|$)")

# A macro the workflow sets, written bare in a patch comment rather than in backticks. Two or more
# upper-case words joined by underscores is the shape of every one of them, and it does not match an
# ordinary word, a path or a version.
BARE_NAME = re.compile(r"(?<![A-Za-z0-9_])([A-Z][A-Z0-9]*(?:_[A-Z0-9]+)+)(?![A-Za-z0-9_])")

# A span that names a line in another file is not a construct. The suffix may repeat, because a
# sentence can name several lines of one file in a single span: ``docs/other.md:154/:192/:193``.
PATH_LINE = re.compile(r"^[\w./-]*:\d+(?:-\d+)?(?:/:\d+(?:-\d+)?)*$")

# Quotes and CJK brackets a document may wrap around a span. They are stripped before matching, so
# punctuation added around a construct does not change the answer.
SPAN_WRAPPERS = "\"'“”‘’「」『』"

# The title the line scanner gives a step that opens with neither ``name`` nor ``uses``. It cannot
# collide with a registered title, because ``check_step`` compares titles exactly.
UNNAMED_STEP = "(unnamed step)"

# The line that opens a step. The scanner and the citation rule read the same expression, so a rule
# that says "a range holding a step must open on one" cannot drift from the steps the scanner sees.
STEP_BOUNDARY = re.compile(r"^      - ")


def read_documents(repo_root: Path) -> dict[str, list[str]]:
    texts: dict[str, list[str]] = {}
    for doc, _ in SECTIONS:
        path = repo_root / doc
        if not path.is_file():
            raise SystemExit(f"Error: {path} not found")
        texts[doc] = path.read_text(encoding="utf-8").splitlines()
    return texts


def read_citation_documents(repo_root: Path) -> dict[str, list[str]]:
    """Every markdown document under docs/, keyed by its repo-relative path.

    The citation scan covers the whole directory rather than the seventeen registered documents, because
    a stale number in any of them is equally wrong and none of them is under the section scans.
    """
    documents: dict[str, list[str]] = {}
    for path in sorted((repo_root / "docs").glob("*.md")):
        documents[str(path.relative_to(repo_root))] = path.read_text(encoding="utf-8").splitlines()
    return documents


def section_bounds(lines: list[str], heading: str) -> tuple[int, int] | None:
    start = None
    level = 0
    for index, line in enumerate(lines):
        match = re.match(r"^(#{2,4})\s+(.*)$", line)
        if not match:
            continue
        if start is None:
            if match.group(2).strip() == heading:
                start = index
                level = len(match.group(1))
            continue
        if len(match.group(1)) <= level:
            return start, index
    if start is None:
        return None
    return start, len(lines)


def section_text(lines: list[str], heading: str) -> str | None:
    bounds = section_bounds(lines, heading)
    if bounds is None:
        return None
    return "\n".join(lines[bounds[0] : bounds[1]])


def section_lines(lines: list[str], heading: str) -> list[tuple[int, str]] | None:
    """The section's lines with their one-based document numbers, so a finding can point at one."""
    bounds = section_bounds(lines, heading)
    if bounds is None:
        return None
    start, end = bounds
    return [(index + 1, lines[index]) for index in range(start, end)]


def flatten(text: str) -> str:
    """Collapse the line breaks a wrapped paragraph introduces, so a citation can be searched."""
    return re.sub(r"\s+", " ", text)


def code_of(line: str) -> str:
    """The part of a shell line before its trailing comment, or "" for a comment-only line.

    A `#` inside a quoted argument would truncate the code portion too, but no registered construct
    takes an argument containing one, so the split is exact for every pattern in the manifest.
    """
    if line.lstrip().startswith("#"):
        return ""
    return line.split("#", 1)[0]


def workflow_steps(lines: list[str]) -> list[tuple[int, str]]:
    """The steps the line scanner sees, keyed by their title.

    A step may open without a ``name`` or ``uses`` key — ``- run: echo ...`` is a legal step — so the
    scanner takes every list item at the step indentation. ``main`` compares its length against the
    parsed YAML, and an unnamed step must not shorten the list.
    """
    steps: list[tuple[int, str]] = []
    for number, line in enumerate(lines, 1):
        boundary = STEP_BOUNDARY.match(line)
        if not boundary:
            continue
        title = re.match(r"^(?:name|uses):\s*(.*)$", line[boundary.end():])
        steps.append((number, title.group(1).strip() if title else UNNAMED_STEP))
    return steps


def step_block_problem(cited: list[str]) -> str | None:
    """Why a non-manifest workflow citation does not open where its own scope says it should.

    A range that holds a step boundary is a citation of steps, and it has to open on one: the step a
    sentence names sits on the line its ``- name:`` opens, so a range that opens on ``run: |`` while a
    step boundary sits further down is what a deleted line above the step leaves behind. A range with
    no step boundary anywhere cites code inside one run block, which opens wherever that code lives, so
    its opening line only has to carry code. A comment-only opening always fails: a citation that lands
    on the prose above the code names nothing.
    """
    opening = cited[0]
    if any(STEP_BOUNDARY.match(line) for line in cited) and not STEP_BOUNDARY.match(opening):
        return (
            "the range holds a step boundary below its opening line, so a deleted line above it "
            "moved the step up"
        )
    if not code_of(opening).strip():
        return "the range opens on a blank or comment-only line, so the citation names no construct"
    return None


def workflow_size(workflow_path: Path) -> tuple[int, int]:
    """Count the step elements and those carrying a ``run`` key, from the parsed YAML.

    Reported, never asserted: the workflow grows with every gate, so a fixed expected value would
    fail on an edit that has nothing to do with the registration sections.
    """
    try:
        document = yaml.safe_load(workflow_path.read_text(encoding="utf-8"))
    except yaml.YAMLError as error:
        raise SystemExit(f"Error: {workflow_path} is not valid YAML: {error}") from error
    jobs = document.get("jobs") if isinstance(document, dict) else None
    if not isinstance(jobs, dict):
        raise SystemExit(f"Error: {workflow_path} has no jobs mapping")
    elements = 0
    with_run = 0
    for job in jobs.values():
        steps = job.get("steps") if isinstance(job, dict) else None
        if not isinstance(steps, list):
            continue
        elements += len(steps)
        with_run += sum(1 for step in steps if isinstance(step, dict) and "run" in step)
    return elements, with_run


def registered_sections() -> list[tuple[str, str]]:
    """Every (document, section) the manifest refers to, once, in manifest order.

    ``SECTIONS`` names the seventeen registration sections; an entry may cite a section outside that
    list, so a missing section is looked up from both or that one would go unreported.
    """
    pairs = list(SECTIONS)
    for entry in (*REGISTRATIONS, *STEP_REGISTRATIONS):
        pair = (entry.doc, entry.section)
        if pair not in pairs:
            pairs.append(pair)
    return pairs


# The title shapes a registration section takes. A document that opens one of these and files no
# Registration under it is unread: nothing in the manifest names its constructs, so the workflow can
# lose any of them and the gate stays green. The list is measured from the seventeen sections that
# exist, and deliberately narrow: it names the words that make a section a registration section, so a
# neighbouring heading such as 「没有执行的部分」 is not one.
REGISTRATION_FAMILY: tuple[re.Pattern[str], ...] = (
    re.compile(r"工作流里的注册"),
    re.compile(r"工作流的注册位置"),
    re.compile(r"工作流接入点"),
    re.compile(r"工作流在\s*[0-9一二三四五六七八九十百]+\s*个点注册"),
    re.compile(r"工作流中的\s*[0-9一二三四五六七八九十百]+\s*个注册点"),
    re.compile(r"工作流的注册方式"),
    re.compile(r"工作流的两个判定条件"),
)

# A section title carries its number in front — ``8. ``, ``4.2.1 ``. The number is stripped before the
# family is matched, so a section keeps belonging to it when a document renumbers its headings.
SECTION_NUMBER = re.compile(r"^\d+(?:\.\d+)*\.\s*")


def family_title(heading: str) -> str:
    """The heading without its section number, which is what the family is matched against."""
    return SECTION_NUMBER.sub("", heading)


def in_registration_family(heading: str) -> bool:
    """Whether ``heading`` names a registration section."""
    title = family_title(heading)
    return any(pattern.search(title) for pattern in REGISTRATION_FAMILY)


def check_registration_family(documents: dict[str, list[str]]) -> list[str]:
    """Reject a registration section that no Registration is filed under.

    The manifest is the whole gate, so a document outside ``SECTIONS`` is never read: three sections
    that named their constructs by text went unread for that reason, and the last of them quoted eight
    workflow line numbers that no scan refused. Every markdown document under docs/ is therefore
    scanned for a heading in the family, and each one must name a (document, section) pair the
    manifest already refers to. The scan is about registration sections only; the absolute-count scan
    that covers the rest of every document is a separate rule.
    """
    pairs = set(registered_sections())
    failures: list[str] = []
    for doc, lines in documents.items():
        for number, line in enumerate(lines, 1):
            match = re.match(r"^(#{2,4})\s+(.*)$", line)
            if not match:
                continue
            heading = match.group(2).strip()
            if not in_registration_family(heading) or (doc, heading) in pairs:
                continue
            failures.append(
                f"{doc}:{number}: section 「{heading}」 registers a gate in the workflow, but no "
                f"Registration is filed under it, so the constructs it names are unchecked; add it "
                f"to SECTIONS and register each construct it cites"
            )
    return failures


def check_registration(entry: Registration, workflow: list[str], texts: dict[str, list[str]]) -> list[str]:
    text = section_text(texts[entry.doc], entry.section)
    if text is None:
        # main reports a missing section once per (document, section); repeating it per entry would
        # bury that finding under one identical line for every entry filed under the section.
        return []

    failures: list[str] = []
    if entry.cite not in flatten(text):
        failures.append(
            f"{entry.doc} §{entry.section}: the section no longer cites 「{entry.cite}」"
        )

    # A commented-out construct is not a registration, whether the whole line is a comment or the
    # text sits after a command's `#`. The workflow carries comments that quote the same text as the
    # gate they explain, so scanning them would report an ambiguity that is not there, and a gate
    # disabled by a leading `#` or hidden behind a trailing one would still resolve.
    hits = [
        number
        for number, line in enumerate(workflow, 1)
        if re.search(entry.pattern, code_of(line))
    ]
    if not hits:
        failures.append(
            f"{entry.doc} §{entry.section}: 「{entry.cite}」 matches no line of the workflow, so the "
            f"construct is gone (/{entry.pattern}/)"
        )
    elif len(hits) > 1:
        failures.append(
            f"{entry.doc} §{entry.section}: 「{entry.cite}」 matches {len(hits)} workflow lines "
            f"({', '.join(str(number) for number in hits)}), so the construct cannot be identified by "
            f"text alone (/{entry.pattern}/)"
        )
    else:
        print(f"ok   {entry.doc} §{entry.section} {entry.cite} -> workflow:{hits[0]}")
    return failures


def check_step(entry: StepRegistration, steps: list[tuple[int, str]], texts: dict[str, list[str]]) -> list[str]:
    text = section_text(texts[entry.doc], entry.section)
    if text is None:
        # Reported once by main, like check_registration.
        return []

    failures: list[str] = []
    if entry.title not in flatten(text):
        failures.append(f"{entry.doc} §{entry.section}: the section no longer cites the step 「{entry.title}」")

    matches = [(number, position) for position, (number, title) in enumerate(steps, 1) if title == entry.title]
    if not matches:
        failures.append(f"workflow has no step named 「{entry.title}」")
    elif len(matches) > 1:
        failures.append(
            f"workflow has {len(matches)} steps named 「{entry.title}」, so the step cannot be identified "
            f"by title alone"
        )
    else:
        number, position = matches[0]
        print(f"ok   {entry.doc} §{entry.section} step {entry.title} -> workflow:{number}, step {position}")
    return failures


def count_findings(doc: str, number: int, line: str, where: str, exempt_past: bool) -> list[str]:
    """The absolute step or run-block totals a line states.

    An ordinal is stripped first: 「第 28 个步骤」 names a position, and ``check_positions`` reports it.

    ``exempt_past`` is the one difference between the two scans that read a line. The document-wide
    scan sets it, because a clause naming a run id or a commit/tip is a reading of one past
    measurement, so its total is what that run saw and not a claim about the tip; the clause is what
    is read, since a fresh total written beside a dated one shares the line with it. A registration
    section leaves it unset: a section must not quote a total at all, so even a dated reading there is
    refused, which is the rule the section scan has always applied.
    """
    failures: list[str] = []
    line = STEP_ORDINAL.sub("", line)
    for pattern in COUNT_PATTERNS:
        for match in pattern.finditer(line):
            if exempt_past:
                start, end = sentence_bounds(line, match.start())
                if PAST_MEASUREMENT.search(line[start:end]) is not None:
                    continue
                remedy = (
                    "the sentence must not quote a total that the next addition invalidates, and a "
                    "total that reports one past run names that run"
                )
            else:
                remedy = "a registration section must not quote a total at all"
            failures.append(
                f"{doc}:{number}: {where} states an absolute count 「{match.group(0)}」; the workflow "
                f"grows with every gate, so {remedy}"
            )
    return failures


def section_line_numbers(texts: dict[str, list[str]]) -> dict[str, frozenset[int]]:
    """The one-based line numbers the section scans own, per document.

    ``check_counts`` and ``check_positions`` each own the lines of a registered section, so the
    document-wide scan skips them: a line has exactly one owner, and a single total is not reported
    twice with two different remedies.
    """
    owned: dict[str, set[int]] = {}
    for doc, heading in SECTIONS:
        bounds = section_bounds(texts[doc], heading)
        if bounds is None:
            # A missing section was reported once by main.
            continue
        start, end = bounds
        owned.setdefault(doc, set()).update(range(start + 1, end + 1))
    return {doc: frozenset(numbers) for doc, numbers in owned.items()}


def check_counts(texts: dict[str, list[str]]) -> list[str]:
    """Reject an absolute step or run-block total in these sections.

    The workflow grows whenever a gate lands, so a section that says "now 52 steps" is wrong after the
    next merge. The checker measures the real size at run time for its report; the sections carry no
    number, so nothing has to be edited when the workflow grows.

    The scan is limited to the registration section, as ``check_line_tokens`` is, and it is strict: a
    total is refused even when the clause around it names a past run. ``check_document_counts`` covers
    every line outside these sections and is the only scan that exempts a dated reading.
    """
    failures: list[str] = []
    for doc, heading in SECTIONS:
        lines = section_lines(texts[doc], heading)
        if lines is None:
            # A missing section was reported once by main; the number scans skip it rather than
            # repeat that finding.
            continue
        for number, line in lines:
            failures.extend(count_findings(doc, number, line, f"§{heading}", exempt_past=False))
    return failures


def check_document_counts(documents: dict[str, list[str]], texts: dict[str, list[str]]) -> list[str]:
    """Reject an absolute step or run-block total outside every registration section.

    A total written outside the registration sections is the one nobody re-reads: two documents went
    on saying "60 steps, 54 with a run block" through two merges that each added a step, and the
    section scans never saw either sentence. The exemption is a clause that names a run id or a commit
    or tip, because such a sentence reports what one measurement saw and stays true as the workflow
    grows.

    The lines a registered section owns are skipped here, because ``check_counts`` reports them under
    that section's stricter rule. Without the split one total under a section yields two findings.
    """
    failures: list[str] = []
    owned = section_line_numbers(texts)
    for doc, lines in documents.items():
        skip = owned.get(doc, frozenset())
        for number, line in enumerate(lines, 1):
            if number in skip:
                continue
            failures.extend(count_findings(doc, number, line, "the document", exempt_past=True))
    return failures


def check_positions(texts: dict[str, list[str]]) -> list[str]:
    """Reject a step position, which moves whenever a step is added above it.

    Limited to the registration section, like ``check_counts``.
    """
    failures: list[str] = []
    for doc, heading in SECTIONS:
        lines = section_lines(texts[doc], heading)
        if lines is None:
            continue
        for number, line in lines:
            for pattern in POSITION_PATTERNS:
                for match in pattern.finditer(line):
                    failures.append(
                        f"{doc}:{number}: §{heading} states a step position 「{match.group(0)}」; adding a "
                        f"step above it moves the number, so a section cites the step title instead"
                    )
    return failures


def check_line_tokens(texts: dict[str, list[str]]) -> list[str]:
    """Reject a workflow line token in these sections, unless it names another file."""
    failures: list[str] = []
    for doc, heading in SECTIONS:
        text = section_text(texts[doc], heading)
        if text is None:
            continue
        ignored = FOREIGN_ANCHORS.get((doc, heading), frozenset())
        for token in LINE_TOKEN.findall(text):
            if token in ignored:
                continue
            failures.append(
                f"{doc} §{heading}: quotes {token}; a workflow line number is wrong after the next edit, "
                f"so the section names the construct instead"
            )
    return failures


def sentence_bounds(line: str, offset: int) -> tuple[int, int]:
    """The clause of ``line`` that covers ``offset``, split at Chinese clause endings."""
    start = 0
    for match in SENTENCE_END.finditer(line):
        if offset < match.end():
            return start, match.end()
        start = match.end()
    return start, len(line)


def code_spans(sentence: str) -> list[str]:
    """The backticked spans of a sentence that can be looked up in a workflow line.

    A span with no letter or digit carries no construct (``*``, a lone brace), and a span that is a
    path with a line suffix names another file, so both are dropped. Quotes and brackets wrapping a
    span are stripped and runs of spaces are collapsed, so the match does not depend on punctuation.
    """
    spans: list[str] = []
    for match in SPAN.finditer(sentence):
        span = match.group(1).strip(" " + SPAN_WRAPPERS)
        if re.search(r"[A-Za-z0-9]", span) is None or PATH_LINE.match(span):
            continue
        spans.append(re.sub(r"\s+", " ", span))
    return spans


def paragraphs(lines: list[str]) -> list[list[tuple[int, str]]]:
    """Each blank-line-delimited block of a document, as (line number, stripped line) pairs.

    Documents are hand-wrapped at about 100 columns, so the clause that carries a citation routinely
    continues onto the next line. A scan that reads one line at a time would miss the span the clause
    quotes, or reach into a neighbouring sentence; a blank line separates paragraphs, so joining the
    lines of one never crosses that boundary.
    """
    blocks: list[list[tuple[int, str]]] = []
    current: list[tuple[int, str]] = []
    for number, line in enumerate(lines, 1):
        if line.strip():
            current.append((number, line.strip()))
        elif current:
            blocks.append(current)
            current = []
    if current:
        blocks.append(current)
    return blocks


def paragraph_body(entries: list[tuple[int, str]]) -> tuple[str, list[tuple[int, int]]]:
    """A paragraph as one string, with the offset each source line starts at."""
    text = ""
    offsets: list[tuple[int, int]] = []
    for number, stripped in entries:
        offsets.append((len(text), number))
        text += stripped + " "
    return text, offsets


def line_of_offset(offsets: list[tuple[int, int]], offset: int) -> int:
    """The one-based document line that holds ``offset`` of a joined paragraph."""
    number = offsets[0][1]
    for start, line_number in offsets:
        if start > offset:
            break
        number = line_number
    return number


def token_bounds(line: str, citation: re.Match[str]) -> tuple[int, int]:
    """The citation token, including the backticks a document wraps around it.

    The backticks belong to the token: without them, the closing backtick of one citation pairs with
    the opening backtick of the next and the text between reads as a code span it never was.
    """
    start, end = citation.start(), citation.end()
    if start > 0 and end < len(line) and line[start - 1] == "`" and line[end] == "`":
        return start - 1, end + 1
    return start, end


def citation_segment(line: str, citation: re.Match[str], citations: list[re.Match[str]]) -> str:
    """The prose that belongs to one citation: its clause, cut at the neighbouring citations.

    A clause may carry several citations. The sentence that says which README row holds a patch, and
    which range holds the document's index entry, cites two lines in one clause; pooling their spans
    would let one citation's quoted construct satisfy the other's, and the finding would name a span
    from a range it never checked. Each citation is therefore read with the text between it and its
    neighbours, inside the clause the rule splits at ``。！？；``.
    """
    start, end = sentence_bounds(line, citation.start())
    position = citations.index(citation)
    if position > 0:
        start = max(start, token_bounds(line, citations[position - 1])[1])
    if position + 1 < len(citations):
        end = min(end, token_bounds(line, citations[position + 1])[0])
    return line[start:end]


def cited_anchor(name: str, cited: list[str], spans: list[str]) -> bool:
    """Whether the cited range's first line holds what the citing clause quotes.

    The lookup reads the first line of the range only. A range's identity sits on its opening line:
    a patch-table row names its patch there, and an index bullet opens on the line that links the
    document. Reading the whole range would let a one-line shift pass, because the construct the
    sentence quotes then sits on the neighbouring line that moved into the range.

    When that first line is a patch-table row whose first cell is a bare backticked patch name, the
    row is identified by that name alone. The prose in the second cell names the patches the row
    interacts with, so a sentence that quotes a neighbouring row's name would otherwise resolve
    against the wrong row.

    A workflow line is read on its code portion, so a comment above or beside the construct does not
    satisfy the lookup. A document line is read whole, because markdown has no trailing-comment rule.
    """
    head = code_of(cited[0]) if name.startswith(WORKFLOW_PREFIX) else cited[0]
    head = re.sub(r"\s+", " ", head)
    if head.lstrip().startswith("|"):
        cells = head.lstrip().split("|")
        if len(cells) > 2 and PATCH_CELL.fullmatch(cells[1].strip()):
            return bool(spans) and spans[0] == cells[1].strip().strip("`")
    return any(span in head for span in spans)


def cited_in_step(cited: list[str], spans: list[str]) -> bool:
    """Whether any code line of a cited step block holds what the citing clause quotes.

    A document that cites a workflow it does not otherwise describe names a step rather than one line
    of it: the hook is built, merged and asserted inside a single ``run:`` block, and the sentence
    points at the block by the construct it carries wherever that construct sits inside it. Each line
    is read on its code portion, so a comment inside the block cannot satisfy the lookup.
    """
    return any(
        any(span in re.sub(r"\s+", " ", code_of(line)) for span in spans)
        for line in cited
    )


def workflow_key(name: str, targets: dict[str, list[str]]) -> str | None:
    """The workflow a citation names, or None when ``name`` does not name one.

    A workflow is written either as a path from the repository root or as its bare file name. The bare
    form is ambiguous on the page — ``UnifiedWebPreferences.yaml`` is a source-tree config file as
    easily as a workflow — so it names a workflow only when the checkout the scan reads holds one under
    .github/workflows/. The path form carries no such ambiguity: a citation of
    ``.github/workflows/<name>.yml`` names that workflow whether or not it exists, which is why a
    missing one is reported rather than skipped over.
    """
    if name.startswith(WORKFLOW_PREFIX):
        return name
    key = WORKFLOW_PREFIX + name
    return key if key in targets else None


def check_citations(documents: dict[str, list[str]], targets: dict[str, list[str]]) -> list[str]:
    """Reject a citation that lands past the end, on a blank line, or off the text it quotes.

    The rest of a document may describe an earlier tip, so a number there is not rejected outright.
    Instead the cited range must hold the text the citing prose names: a range that no longer covers
    its construct fails here, which is what a stale number does after an edit moves the lines below it.
    The text is looked up on the range's first line, since that is where the construct a sentence
    names — a row's patch or an entry's link — actually sits.

    That first-line lookup applies to a citation of the workflow the manifest describes and to one of
    the README, because such a citation names one construct. A citation of any other workflow file
    names either a step or a line inside a step's run block, and which one decides where the range has
    to open, so the rule is stated on the step boundary ``workflow_steps`` already knows:

      * a range that contains a ``^      - `` line is a step citation, and it must open on one. This is
        what fails when an edit deletes the line above the step: the range then opens on ``run: |`` and
        its own steps slide one line up, so the title the sentence points at is no longer the line the
        range opens on, while the step boundary is still inside it;
      * a range with no step boundary anywhere is a run-block citation and opens wherever the code it
        quotes lives, so any non-blank, non-comment opening line is accepted.

    In both cases the quoted span is looked for across the range on the code portion of each line,
    rather than on the opening line alone: code inside a ``run:`` block sits many lines below the step
    that carries it. Blank lines inside such a range are ordinary — a shell step separates its blocks
    with them, and ``:216-241`` of basebin-build.yml has two — and a comment-only opening line always
    fails, since a citation that lands on prose above the code names nothing.

    A docs cross-reference is read the first-line way once its clause carries a span; a clause that
    quotes nothing is accepted on the bounds and blank-line checks alone, since cross-referencing prose
    points at a passage rather than quoting it.

    ``targets`` maps each citable file to its lines. Each citation is read with the prose between it
    and its neighbours, so two citations in one clause cannot satisfy each other's lookup; a sentence
    that names a construct ahead of two citations is split at ``。！？；`` instead.
    """
    failures: list[str] = []
    for doc, lines in documents.items():
        for entries in paragraphs(lines):
            text, offsets = paragraph_body(entries)
            citations = list(CITATION.finditer(text))
            for match in citations:
                name = match.group(1)
                key = workflow_key(name, targets)
                if key is None:
                    if name.endswith(".yml"):
                        # A yaml file this checkout does not hold as a workflow is a citation of some
                        # other tree's file, which no gate here can resolve.
                        continue
                    key = name
                target = targets.get(key)
                first = int(match.group(2))
                last = int(match.group(3) or first)
                where = f"{doc}:{line_of_offset(offsets, match.start())} cites {match.group(0)}"
                if target is None:
                    if key.startswith(WORKFLOW_PREFIX):
                        failures.append(
                            f"{where}; this checkout holds no {key}, so the citation names no workflow"
                        )
                    else:
                        failures.append(
                            f"{where}; there is no {key} under docs/, so the citation names no file"
                        )
                    continue
                if first < 1 or last > len(target):
                    failures.append(
                        f"{where}; {key} has {len(target)} lines, so the range is out of bounds"
                    )
                    continue
                cited = target[first - 1 : last]
                other_workflow = key.startswith(WORKFLOW_PREFIX) and key != WORKFLOW_PATH
                if other_workflow:
                    problem = step_block_problem(cited)
                    if problem is not None:
                        failures.append(f"{where}; {problem}")
                        continue
                elif any(not cited_line.strip() for cited_line in cited):
                    failures.append(f"{where}; at least one line in the range is blank")
                    continue
                spans = code_spans(citation_segment(text, match, citations))
                if not spans and key.startswith(DOC_PREFIX):
                    continue
                quoted = ", ".join(f"「{span}」" for span in spans) or "no code span"
                if other_workflow:
                    if not cited_in_step(cited, spans):
                        failures.append(
                            f"{where}; no line of the cited range holds the code the sentence quotes "
                            f"({quoted})"
                        )
                elif not cited_anchor(key, cited, spans):
                    failures.append(
                        f"{where}; the first line of the cited range does not hold the code the "
                        f"sentence quotes ({quoted})"
                    )
    return failures


def read_targets(repo_root: Path, workflow_path: Path) -> dict[str, list[str]]:
    """The files a document may cite by line, keyed by the citation's own spelling.

    The workflow the sections describe and the README are keyed by the literal path the prose writes.
    Every other workflow under .github/workflows/ is keyed by its own path and read once, cited or
    not: a document that cites two lines of one workflow must not reopen it, and a renamed file
    surfaces as a citation of a missing file rather than as a load.

    A docs cross-reference is keyed by the same spelling the prose uses and resolved by its basename
    under docs/, which is the directory ``read_citation_documents`` reads: a spelling that resolves to
    no file there cannot be a citation of anything this checkout holds, and the miss is reported
    rather than skipped.

    A missing README is an error rather than a skip: the document that cites it would otherwise pass
    because the citation resolved to nothing.
    """
    readme_path = repo_root / README_PATH
    if not readme_path.is_file():
        raise SystemExit(f"Error: {readme_path} not found")
    targets = {
        WORKFLOW_PATH: workflow_path.read_text(encoding="utf-8").splitlines(),
        README_PATH: readme_path.read_text(encoding="utf-8").splitlines(),
    }
    for path in sorted((repo_root / WORKFLOW_PREFIX).glob(f"*{WORKFLOW_SUFFIX}")):
        key = WORKFLOW_PREFIX + path.name
        if key not in targets:
            targets[key] = path.read_text(encoding="utf-8").splitlines()
    for path in sorted((repo_root / DOC_PREFIX).glob(f"*{DOC_SUFFIX}")):
        targets[DOC_PREFIX + path.name] = path.read_text(encoding="utf-8").splitlines()
    return targets


def read_source_citation_documents(repo_root: Path) -> dict[str, list[str]]:
    """Every markdown document under docs/ and the README, keyed by its repo-relative path.

    The README is read too: it registers the checker suites and cites the scripts they guard, so a
    stale script number there is the same drift a docs citation carries.
    """
    documents = read_citation_documents(repo_root)
    readme = repo_root / README_PATH
    if readme.is_file():
        documents[README_PATH] = readme.read_text(encoding="utf-8").splitlines()
    return documents


def read_patch_documents(repo_root: Path) -> dict[str, list[str]]:
    """Every patch under patches/, keyed by its repo-relative path.

    The whole directory is read rather than the patches a workflow step happens to name, because a
    citation is wrong in any of them and none of them is a document the section scans read.
    """
    documents: dict[str, list[str]] = {}
    for path in sorted((repo_root / PATCH_PREFIX).glob(f"*{PATCH_SUFFIX}")):
        documents[str(path.relative_to(repo_root))] = path.read_text(encoding="utf-8").splitlines()
    return documents


def diff_body(line: str) -> str:
    """A diff line without the column that says what the patch does to it.

    An added line opens with ``+``, a removed line with ``-`` and a context line with a space. A
    header line opens with none of them — ``@@``, ``diff --git``, ``index`` — so it is returned
    unchanged. A citation on a removed line is read exactly as one on an added line, because what a
    patch's comment says is the same from either side of the edit.
    """
    return line[1:] if line[:1] in DIFF_PREFIXES else line


def comment_paragraphs(lines: list[str]) -> list[str]:
    """The comment paragraphs of a patch, each as one flattened string.

    A patch comment is wrapped at the width of the file it edits, so the construct a citation names
    routinely sits on the line after the one that carries the number: ``(build-webkit.yml:77,`` ends
    a line and ``WK_BUILD_DEPLOYMENT_TARGET`` opens the next. Each paragraph is therefore joined
    before it is read, and a blank comment line (``//`` alone) separates paragraphs exactly the way
    a blank line separates them in a document.

    A line joins a paragraph when its body, after the diff column, opens a comment (``//``, ``/*``,
    ``*/`` or ``*``). A code line ends the paragraph, so a citation in the comments above a
    statement cannot reach into a construct the statement names. A ``#`` line is not read: a
    citation inside a C or C++ comment is the case that exists, and a ``#`` line in a YAML or shell
    hunk is a directive or a comment the scanner cannot tell apart without parsing the language.
    """
    paragraphs: list[str] = []
    current: list[str] = []
    for line in lines:
        body = diff_body(line).lstrip()
        if not body.startswith(("//", "/*", "*/", "*")):
            if current:
                paragraphs.append(" ".join(current))
                current = []
            continue
        text = re.sub(r"^(?://+|/\*+|\*+/|\*+)\s*", "", body).strip()
        if not text:
            if current:
                paragraphs.append(" ".join(current))
                current = []
            continue
        current.append(text)
    if current:
        paragraphs.append(" ".join(current))
    return paragraphs


def patch_clause(paragraph: str, citation: re.Match[str], citations: list[re.Match[str]]) -> str:
    """The prose one citation is read with: its clause, cut at the neighbouring citations.

    The split is the document scan's at ``。！？；`` and, because a patch comment is plain ASCII
    prose besides, at ``.``, ``!``, ``?`` or ``;`` that ends a word. The ASCII mark is not taken
    directly after a digit, so a version (``16.1``) or a path segment does not cut the sentence.

    A paragraph may carry several citations. Each is read with the text between it and its
    neighbours, the rule ``citation_segment`` states for a document, so one citation's quoted
    construct cannot satisfy another's.
    """
    start, end = 0, len(paragraph)
    marks = sorted([match.end() for match in SENTENCE_END.finditer(paragraph)]
                   + [match.end() for match in ASCII_SENTENCE_END.finditer(paragraph)])
    clause_start = 0
    for mark in marks:
        if clause_start <= citation.start() < mark:
            start, end = clause_start, mark
            break
        clause_start = mark
    else:
        start = clause_start
    position = citations.index(citation)
    if position > 0:
        start = max(start, token_bounds(paragraph, citations[position - 1])[1])
    if position + 1 < len(citations):
        end = min(end, token_bounds(paragraph, citations[position + 1])[0])
    return paragraph[start:end]


def patch_spans(clause: str) -> list[str]:
    """The constructs a patch clause names: its backticked spans, and the macro-style names it writes bare.

    A document quotes a construct in backticks because markdown would otherwise reflow it. A patch
    comment is written in C or C++ and names the same construct bare, so a clause such as
    ``IPHONEOS_DEPLOYMENT_TARGET 16.1 either way (build-webkit.yml:77, WK_BUILD_DEPLOYMENT_TARGET)``
    names two names and quotes neither. Both are read: ``code_spans`` supplies the backticked ones
    with its own filters, and the bare ones are runs of two or more upper-case words joined by
    underscores, which is the shape of every macro the workflow sets. A citation whose clause names
    neither still passes on a non-blank opening line, as a docs cross-reference does, because such
    a sentence points at a line rather than quoting one.
    """
    return code_spans(clause) + BARE_NAME.findall(clause)


def check_patch_citations(documents: dict[str, list[str]], targets: dict[str, list[str]]) -> list[str]:
    """Reject a workflow or README citation written inside a patch body that no longer resolves.

    A patch carries prose in its comments and cites the workflow the way a document does, but it is
    not a document under docs/, so nothing else reads those citations. The three that existed when
    this scan was written named lines 29, 70 and 511-512 of the workflow, and the variable and the
    gate they described had moved to 77 and 706-707. Each citation is therefore resolved at run time
    against the file it names: it must name a file this checkout holds, the range must be in bounds
    and non-blank, and a construct of the citing clause must appear on the range's first line.

    The first line rather than the whole range is the document scan's rule: a range's identity sits
    on its opening line, and reading the whole range would let a one-line shift pass. It is read on
    the code portion of the line, so a citation that slides onto the comment above the construct
    fails rather than resolving against prose — which is what catches the 511-512 citation, since
    those two lines became a comment and then moved. A workflow name is resolved the way the
    document scan resolves one: a path from the repository root names that workflow whether or not
    it exists, and a bare file name names one only when the checkout holds it under
    .github/workflows/, so a citation of a workflow this checkout does not hold is reported.
    """
    failures: list[str] = []
    for patch, lines in documents.items():
        for paragraph in comment_paragraphs(lines):
            citations = list(CITATION.finditer(paragraph))
            for match in citations:
                name = match.group(1)
                key = workflow_key(name, targets)
                if key is None:
                    if name.endswith(WORKFLOW_SUFFIX):
                        continue
                    key = name
                target = targets.get(key)
                first = int(match.group(2))
                last = int(match.group(3) or first)
                where = f"{patch} cites {match.group(0)}"
                if target is None:
                    if key.startswith(WORKFLOW_PREFIX):
                        failures.append(
                            f"{where}; this checkout holds no {key}, so the citation names no workflow"
                        )
                    else:
                        failures.append(
                            f"{where}; there is no {key} under docs/, so the citation names no file"
                        )
                    continue
                if first < 1 or last > len(target):
                    failures.append(
                        f"{where}; {key} has {len(target)} lines, so the range is out of bounds"
                    )
                    continue
                cited = target[first - 1 : last]
                if any(not cited_line.strip() for cited_line in cited):
                    failures.append(f"{where}; at least one line in the range is blank")
                    continue
                spans = patch_spans(patch_clause(paragraph, match, citations))
                if not spans:
                    # A patch sentence that names a line without quoting a construct is read like a
                    # run-block citation: the opening line has to carry code, so a citation that
                    # lands on the prose above the construct still fails. The clause that cites
                    # ``:706-707`` is this shape, and so are most patch cross-references.
                    if not code_of(cited[0]).strip():
                        failures.append(
                            f"{where}; the range opens on a blank or comment-only line, so the "
                            f"citation names no construct"
                        )
                    continue
                quoted = ", ".join(f"「{span}」" for span in spans)
                if not cited_anchor(key, cited, spans):
                    failures.append(
                        f"{where}; the first line of the cited range does not hold the code the "
                        f"patch quotes ({quoted})"
                    )
    return failures


def check_source_citations(
    documents: dict[str, list[str]], repo_root: Path
) -> list[str]:
    """Reject a patch, script or tool citation that is out of bounds or lands on blank lines.

    A patch, a script and a tool are each cited for what one of their lines says, and each drifts
    without any signal: two edits to a patch moved every hunk below them, a script rewrite left eight
    citations in docs/ pointing into a section it no longer has, and a tool citation in docs/ named
    line 6 of ``tools/idevice-webkit/src/claim_images.c`` for a comment that opens on line 7. Each
    citation is therefore resolved against the file at run time. The contract is the bounds, the
    file's existence and one non-blank line in the range — nothing about the content, because a
    document may describe a patch's or a script's own comment as deliberately as it describes code,
    and no span in the citing clause is required, because such prose usually names the construct in
    words rather than quoting it.

    A path that names the outer repository is not read here: ``../``-prefixed spellings and the bare
    ``AGENTS.md``, ``build-state.md`` and ``webkit-install-runbook.md`` are skipped rather than
    failed, and ``SOURCE_CITATION`` never matches them, since the slash in front of a ``../`` path is
    a path character the lookbehind rejects. A ``..`` segment inside the matched key — the nested
    allowance would otherwise admit ``tools/../../outside:113`` — is refused with a finding rather
    than skipped: the escape is inside a citation whose first segment names this checkout, so it is
    a path the author meant to resolve here and got wrong, and a silent skip would drop the one
    signal that says so.
    """
    failures: list[str] = []
    for doc, lines in documents.items():
        for entries in paragraphs(lines):
            text, offsets = paragraph_body(entries)
            for match in SOURCE_CITATION.finditer(text):
                key = match.group(1)
                first = int(match.group(2))
                last = int(match.group(3) or first)
                where = f"{doc}:{line_of_offset(offsets, match.start())} cites {match.group(0)}"
                if ".." in Path(key).parts:
                    failures.append(
                        f"{where}; the path carries a .. segment, so it names a file outside this "
                        f"checkout rather than one of its {key.split('/')[0]}/ files"
                    )
                    continue
                path = repo_root / key
                if not path.is_file():
                    failures.append(f"{where}; this checkout holds no {key}, so the citation names no file")
                    continue
                target = path.read_text(encoding="utf-8").splitlines()
                if first < 1 or last > len(target):
                    failures.append(f"{where}; {key} has {len(target)} lines, so the range is out of bounds")
                    continue
                if not any(line.strip() for line in target[first - 1 : last]):
                    failures.append(f"{where}; every line in the range is blank")
    return failures


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Check that the workflow constructs the registration documents cite still exist."
    )
    parser.add_argument(
        "--workflow",
        type=Path,
        default=Path(WORKFLOW_PATH),
        help="the workflow file the sections describe",
    )
    parser.add_argument(
        "--repo-root",
        type=Path,
        default=Path(__file__).resolve().parent.parent,
        help="the checkout the documents are read from",
    )
    args = parser.parse_args()

    workflow_path = args.workflow if args.workflow.is_file() else args.repo_root / args.workflow
    if not workflow_path.is_file():
        raise SystemExit(f"Error: {workflow_path} not found")
    workflow = workflow_path.read_text(encoding="utf-8").splitlines()
    texts = read_documents(args.repo_root)

    step_elements, run_steps = workflow_size(workflow_path)
    print(f"== {workflow_path} ({len(workflow)} lines, {step_elements} step elements, {run_steps} with a run key)")
    steps = workflow_steps(workflow)
    failures: list[str] = []
    if len(steps) != step_elements:
        failures.append(
            f"the YAML holds {step_elements} step elements, the line scanner found {len(steps)}; the "
            f"step titles are resolved over the line scanner"
        )

    for doc, heading in registered_sections():
        if section_bounds(texts[doc], heading) is None:
            failures.append(f"{doc}: section 「{heading}」 not found")

    for entry in REGISTRATIONS:
        failures.extend(check_registration(entry, workflow, texts))
    for entry in STEP_REGISTRATIONS:
        failures.extend(check_step(entry, steps, texts))

    targets = read_targets(args.repo_root, workflow_path)
    documents = read_source_citation_documents(args.repo_root)
    for label, found in (
        ("family", check_registration_family(read_citation_documents(args.repo_root))),
        ("in doc", check_line_tokens(texts)),
        ("count", check_counts(texts)),
        ("total", check_document_counts(documents, texts)),
        ("position", check_positions(texts)),
        ("citation", check_citations(read_citation_documents(args.repo_root), targets)),
        ("source", check_source_citations(documents, args.repo_root)),
        ("patches", check_patch_citations(read_patch_documents(args.repo_root), targets)),
    ):
        failures.extend(found)
        if not found:
            print(
                {
                    "family": "ok   every registration section under docs/ is registered in the manifest",
                    "in doc": "ok   no registration section quotes a workflow line number",
                    "count": "ok   no registration section quotes an absolute step or run-block total",
                    "total": "ok   no document under docs/ or the README quotes an undated step or run-block total",
                    "position": "ok   no registration section quotes a step position",
                    "citation": "ok   every workflow, README and docs citation in docs/ lands on the line it quotes",
                    "source": "ok   every patch, script, tool and packaging citation in docs/ and README.md is in bounds and non-blank",
                    "patches": "ok   every workflow and README citation inside patches/ lands on the line it quotes",
                }[label]
            )

    if failures:
        print(f"\nResult: FAIL ({len(failures)} finding(s))", file=sys.stderr)
        for failure in failures:
            print(f"  {failure}", file=sys.stderr)
        return 1
    print("\nResult: PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
