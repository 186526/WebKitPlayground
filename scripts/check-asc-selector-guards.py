#!/usr/bin/env python3
"""Require the AuthenticationServicesCore sends this tree makes at a 16.1 deployment target to be guarded.

Two files are checked, selected by the function names they define:

  WebAuthenticatorCoordinatorProxy.mm   three sends (see below)
  AuthenticatorPresenterCoordinator.mm  two login-choice sends, plus a pin on one send that needs no guard

The three sends in WebAuthenticatorCoordinatorProxy.mm each name a selector a 16.1
AuthenticationServicesCore does not implement:

  configureRegistrationRequestContext  -[ASCPublicKeyCredentialCreationOptions setClientDataJSON:]
  configureAssertionOptions            -[ASCPublicKeyCredentialAssertionOptions
                                         initWithKind:relyingPartyIdentifier:clientDataJSON:
                                         userVerificationPreference:allowedCredentials:origin:]
  performRequestLegacy                 -[ASCCredentialRequestContext setWindowSceneIdentifier:]

On a 16.1 device each of these raises doesNotRecognizeSelector: inside the UI process and aborts it.
patches/ios16-asc-publickeycredential-selector-guards.patch puts a runtime capability test in front of
each, and a fallback that a 16.1 class does answer: -setClientDataHash: for the creation options, and
-initWithKind:relyingPartyIdentifier:clientDataHash:userVerificationPreference:allowedCredentials: for
the assertion options, both fed WebCore::buildClientDataJsonHash of the clientDataJSON ArrayBuffer. If
neither assertion initializer exists the function returns nil, and its caller turns nil into a
NotAllowedError reply, so a request is failed rather than dropped.

The two sends in AuthenticatorPresenterCoordinator.mm's selectAssertionResponse name
-initWithName:displayName:userHandle: on ASCSecurityKeyPublicKeyCredentialLoginChoice and
ASCPlatformPublicKeyCredentialLoginChoice. A 16.1 class implements that selector neither; it implements
-initWithName:displayName:identifier:publicKeyCredentialOperationUUID: (security key) and
-initWithName:displayName:identifier:relyingPartyIdentifier:publicKeyCredentialOperationUUID: (platform).
patches/ios16-asc-presenter-login-choice-guards.patch guards each with a capability test on its own
class and builds the identifier: arguments from response->rawId() plus one NSUUID per call, skipping the
entry when the credential id is empty. The capability test names the class through the soft-link getter,
and its spelling differs by tree: 18.3.1 declares getXClass() and the 626 tree declares
getXClassSingleton() (Source/WTF/wtf/cocoa/SoftLinking.h), which is why the guard patterns accept either.
The third presenter send, dimissPresenter's
-[ASCAppleIDCredential initWithUser:identityToken:state:], needs no guard because 16.1 implements that
selector and the tree already passes state:; the check pins that arity instead, because M240 reported
that site as a defect and a future edit could drop state:.

These three are not the only sends with this shape. A fourth sits at
performRequestLegacy's silent branch: configureRegistrationRequestContext sets
requestContext.requestStyle = ASCredentialRequestStyleSilent under mediation == Conditional, and
performRequestLegacy sends -performSilentAuthorizationRequestsForContext:withCompletionHandler: when it
reads that value back. A 16.1 ASCAgentProxy does not answer that selector either (it answers the
non-silent -performAuthorizationRequestsForContext:withCompletionHandler:), so it is the same abort.
This patch does not guard it because two gates keep it unreachable on 16.1:
isConditionalMediationAvailable is false there (the getCanCurrentProcessAccessPasskeys selector it needs
is absent, so the handler gets false), and conditional registration additionally requires a host
delegate method that is WK_API_AVAILABLE(ios(18.0)) and defaults to NO. The check below covers the
three sites the patch guards; the silent branch is named here so the docstring does not claim these are
the only such sends.

That fallback is not a guess. The table in SIXTEEN_ONE_METHODS is what the device's own runtime
reports for the three classes on iPadOS 16.1, dumped by scripts/probe-asc-selector-tables.py; every
selector the patch guards must be absent there, and every selector it falls back to must be present.
Reading the fallbacks out of the table rather than trusting the patch comment is what keeps a wrong
downgrade from shipping: a fallback the 16.1 class does not implement would abort exactly like the
send it replaced.

Usage:
  scripts/check-asc-selector-guards.py --source WebKit/Source/WebKit/UIProcess/WebAuthentication/Cocoa/WebAuthenticatorCoordinatorProxy.mm

  # Decide whether an unpatched ref needs the patch, for a precheck loop:
  scripts/check-asc-selector-guards.py --needs-guard --source <file>
  # exit 0: an unguarded send exists, so the patch is required
  # exit 3: no such function, no such send, or every send already guarded, so a skip is correct
  # exit 1: the file is missing or cannot be parsed, so neither answer is known
  # A send left outside its expected function (the functions were renamed under it) answers 0, not
  # 3: the send is still there and the patch's anchors moved, so a skip would ship it unguarded.

Regression tests need no checkout:
  python3 scripts/test-asc-guards.py
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

# --needs-guard's answer for a file that needs no patch. Distinct from 1 so a parse failure cannot be
# mistaken for a legitimate skip.
NOT_NEEDED = 3

# What the device's runtime reported for the three classes on iPadOS 16.1, one method per line as
# <class> <selector>. Only methods each class implements itself are listed; the probe walks the
# superclass chain and drops inherited entries. Re-dump with scripts/probe-asc-selector-tables.py
# after an OS update.
SIXTEEN_ONE_METHODS = """\
ASCPublicKeyCredentialAssertionOptions initWithKind:relyingPartyIdentifier:challenge:userVerificationPreference:allowedCredentials:
ASCPublicKeyCredentialAssertionOptions initWithKind:relyingPartyIdentifier:clientDataHash:userVerificationPreference:allowedCredentials:
ASCPublicKeyCredentialAssertionOptions setClientDataHash:
ASCPublicKeyCredentialAssertionOptions clientDataHash
ASCPublicKeyCredentialAssertionOptions challenge
ASCPublicKeyCredentialAssertionOptions setExtensions:
ASCPublicKeyCredentialAssertionOptions setExtensionsCBOR:
ASCPublicKeyCredentialAssertionOptions setDestinationSiteForCrossSiteAssertion:
ASCPublicKeyCredentialAssertionOptions setTimeout:
ASCPublicKeyCredentialCreationOptions setClientDataHash:
ASCPublicKeyCredentialCreationOptions setChallenge:
ASCPublicKeyCredentialCreationOptions setRelyingPartyIdentifier:
ASCPublicKeyCredentialCreationOptions setUserName:
ASCPublicKeyCredentialCreationOptions setUserIdentifier:
ASCPublicKeyCredentialCreationOptions setUserDisplayName:
ASCPublicKeyCredentialCreationOptions setUserVerificationPreference:
ASCPublicKeyCredentialCreationOptions setSupportedAlgorithmIdentifiers:
ASCPublicKeyCredentialCreationOptions setExcludedCredentials:
ASCPublicKeyCredentialCreationOptions setAttestationPreference:
ASCPublicKeyCredentialCreationOptions setExtensions:
ASCPublicKeyCredentialCreationOptions setExtensionsCBOR:
ASCPublicKeyCredentialCreationOptions setResidentKeyPreference:
ASCPublicKeyCredentialCreationOptions setShouldRequireResidentKey:
ASCPublicKeyCredentialCreationOptions setTimeout:
ASCCredentialRequestContext initWithRequestTypes:
ASCCredentialRequestContext setRelyingPartyIdentifier:
ASCCredentialRequestContext setRequestStyle:
ASCCredentialRequestContext setGlobalFrameID:
ASCCredentialRequestContext setPlatformKeyCredentialCreationOptions:
ASCCredentialRequestContext setSecurityKeyCredentialCreationOptions:
ASCCredentialRequestContext setPlatformKeyCredentialAssertionOptions:
ASCCredentialRequestContext setSecurityKeyCredentialAssertionOptions:
ASCSecurityKeyPublicKeyCredentialLoginChoice initWithName:displayName:identifier:publicKeyCredentialOperationUUID:
ASCPlatformPublicKeyCredentialLoginChoice initWithName:displayName:identifier:relyingPartyIdentifier:publicKeyCredentialOperationUUID:
ASCAppleIDCredential initWithUser:identityToken:state:
"""

# The three presenter sends. AuthenticatorPresenterCoordinator.mm's selectAssertionResponse builds a
# login choice per credential in two branches, and dimissPresenter builds one AppleID placeholder.
# A 16.1 class implements neither -initWithName:displayName:userHandle: initializer; it implements the
# identifier: forms listed in SIXTEEN_ONE_METHODS, so the patch puts a capability test in front of
# each send and builds the identifier: arguments when the userHandle: form is absent.
#
# The send patterns stop at the first semicolon, because a send carries none: that is what lets them
# span a nested message send in an argument (displayName:[response->displayName() copy]). Two shapes
# fall outside them, and both are known limits rather than silent passes the pipeline catches.
#
# An argument holding a block literal with a `;` in it does not match the send pattern at all. In CI
# that is an uncovered shape: --needs-guard answers 3 (a site with no matching send is skipped, not
# counted as unguarded), the patch's hunks cannot apply to the altered line, and the apply loop takes
# the skip branch, so the precheck flag stays 0 and the built-tree gate also answers 3. check() does
# report `no longer sends ...` and exits 1 for this shape, but it only runs after the patch has been
# applied; here the patch was skipped, so it never runs. None of the three refs this pipeline builds
# (18.3, 18.2, 17.5) writes a block literal in these arguments.
#
# An unrelated `userHandle:` message earlier in the same statement makes --needs-guard answer 0, so
# the patch is demanded where none is needed, which is the safe direction. The test file pins that
# side; the block-literal side is pinned at its current answer of 3, so a pattern change that starts
# matching it has to update the comment instead of silently gaining coverage nobody wrote down.
# The AppleID call at dimissPresenter is listed so the check pins it: a 16.1 ASCAppleIDCredential
# implements -initWithUser:identityToken:state:, which is exactly the selector the 18.3 tree already
# sends (state:nil), so that site needs no guard. If the tree ever drops to the two-argument form the
# check fails, which is the defect M240 mistakenly reported.
PRESENTER_SITES = (
    {
        "function": "selectAssertionResponse",
        "send": re.compile(r"allocASCSecurityKeyPublicKeyCredentialLoginChoiceInstance\s*\(\s*\)\s*initWithName\s*:[^;]*?userHandle\s*:"),
        "guard": re.compile(
            r"getASCSecurityKeyPublicKeyCredentialLoginChoiceClass(?:Singleton)?\s*\(\s*\)\s*"
            r"instancesRespondToSelector\s*:\s*@selector\s*\(\s*initWithName:displayName:userHandle:\s*\)"
        ),
        "selector": "initWithName:displayName:userHandle:",
        "class": "ASCSecurityKeyPublicKeyCredentialLoginChoice",
        "fallback": re.compile(r"identifier\s*:\s*\(\s*WBSPublicKeyCredentialIdentifier\s*\*\s*\)\s*identifier\.get\s*\(\s*\)\s*publicKeyCredentialOperationUUID\s*:"),
        "fallback_selector": "initWithName:displayName:identifier:publicKeyCredentialOperationUUID:",
    },
    {
        "function": "selectAssertionResponse",
        "send": re.compile(r"allocASCPlatformPublicKeyCredentialLoginChoiceInstance\s*\(\s*\)\s*initWithName\s*:[^;]*?userHandle\s*:"),
        "guard": re.compile(
            r"getASCPlatformPublicKeyCredentialLoginChoiceClass(?:Singleton)?\s*\(\s*\)\s*"
            r"instancesRespondToSelector\s*:\s*@selector\s*\(\s*initWithName:displayName:userHandle:\s*\)"
        ),
        "selector": "initWithName:displayName:userHandle:",
        "class": "ASCPlatformPublicKeyCredentialLoginChoice",
        "fallback": re.compile(r"identifier\s*:\s*\(\s*WBSPublicKeyCredentialIdentifier\s*\*\s*\)\s*identifier\.get\s*\(\s*\)\s*relyingPartyIdentifier\s*:\s*nullptr\s*publicKeyCredentialOperationUUID\s*:"),
        "fallback_selector": "initWithName:displayName:identifier:relyingPartyIdentifier:publicKeyCredentialOperationUUID:",
    },
)

# dimissPresenter's AppleID placeholder: no guard, a pin on the selector's arity instead.
APPLEID_SITE = {
    "function": "dimissPresenter",
    "send": re.compile(r"allocASCAppleIDCredentialInstance\s*\(\s*\)\s*initWithUser\s*:"),
    "selector": "initWithUser:identityToken:state:",
    "class": "ASCAppleIDCredential",
}


# A send is located by the labels the source writes, not by the full selector string: the message
# syntax interleaves arguments, so `initWithKind:kind relyingPartyIdentifier:rp clientDataJSON:...`
# never contains `initWithKind:relyingPartyIdentifier:clientDataJSON:` literally.
SITES = (
    {
        "function": "configureRegistrationRequestContext",
        "send": re.compile(r"\[\s*credentialCreationOptions\s+setClientDataJSON\s*:"),
        "selector": "setClientDataJSON:",
        "class": "ASCPublicKeyCredentialCreationOptions",
        "fallback": re.compile(r"\[\s*credentialCreationOptions\s+setClientDataHash\s*:"),
        "fallback_selector": "setClientDataHash:",
    },
    {
        "function": "configureAssertionOptions",
        "send": re.compile(r"allocASCPublicKeyCredentialAssertionOptionsInstance\s*\(\s*\)\s*initWithKind\s*:"),
        "selector": "initWithKind:relyingPartyIdentifier:clientDataJSON:userVerificationPreference:allowedCredentials:origin:",
        "class": "ASCPublicKeyCredentialAssertionOptions",
        "fallback": re.compile(r"clientDataHash\s*:\s*toNSData\s*\(\s*WebCore::buildClientDataJsonHash\s*\("),
        "fallback_selector": "initWithKind:relyingPartyIdentifier:clientDataHash:userVerificationPreference:allowedCredentials:",
    },
    {
        "function": "performRequestLegacy",
        "send": re.compile(r"\bwindowSceneIdentifier\s*="),
        "selector": "setWindowSceneIdentifier:",
        "class": "ASCCredentialRequestContext",
        "fallback": None,
        "fallback_selector": None,
    },
)

# A runtime capability test naming one selector. Both spellings appear in the tree; the class form is
# what an initializer needs, because there is no instance to ask before it exists.
GUARD = re.compile(
    r"(?:\brespondsToSelector|\binstancesRespondToSelector)\s*:\s*"
    r"(?:@selector\s*\(\s*(?P<plain>[\w:]+)\s*\)|NSSelectorFromString\s*\(\s*@\"(?P<str>[\w:]+)\"\s*\))"
)

# WebCore::buildClientDataJson returns Ref<ArrayBuffer> (WebAuthenticationUtils.h:60), and WTF::Ref
# has no operator*: only RefPtr does (RefPtr.h:68), while Ref<T>::get() at Ref.h:135 returns T&. So a
# fallback that writes `*clientDataJson` does not compile, and the only compiler in this pipeline is
# CI. Pin the spelling here, where it is text, so the apply loop cannot ship it again.
REF_DEREF = re.compile(r"\*\s*clientDataJson\b")
REF_GET = re.compile(r"clientDataJson\s*\.\s*get\s*\(\s*\)")
HASH_CALL = re.compile(r"WebCore::buildClientDataJsonHash\s*\(\s*")

# Comments, string literals and character literals, blanked out of the copy the checks read. Their
# braces and parens are not code, and the abort messages this file raises carry both.
NOISE = re.compile(
    r"""
      //[^\n]*
    | /\*.*?\*/
    | @?"(?:[^"\\\n]|\\.)*"
    | '(?:[^'\\\n]|\\.)*'
    """,
    re.VERBOSE | re.S,
)


def mask(text):
    """Return `text` with comments and literals blanked, keeping every offset and newline."""
    return NOISE.sub(lambda m: re.sub(r"[^\n]", " ", m.group(0)), text)


def method_table(text):
    present = set()
    for line in text.strip().splitlines():
        line = line.strip()
        if not line:
            continue
        cls, selector = line.split(None, 1)
        present.add((cls, selector.strip()))
    return present


def function_body(text, name):
    """Return (body, first_line) for the definition of `name`, or (None, None).

    Scoping is by indentation rather than by counting braces. This file has three-branch `#if ELSE
    ELIF` blocks around the iOS and macOS arms of performRequestLegacy, so braces open in one
    preprocessor branch and close in another and a counter walks off the end of the function. Every
    definition and every top-level `}` in this file sits in column 0 instead, and every nested brace
    is indented, so the first column-0 `}` after the signature ends the definition.
    """
    lines = text.split("\n")
    start = -1
    for index, line in enumerate(lines):
        if line.startswith("#"):
            continue
        if re.search(r"\b%s\s*\(" % re.escape(name), line) and line.rstrip().endswith(")"):
            start = index
            break
    if start < 0:
        return None, None
    for index in range(start + 1, len(lines)):
        if lines[index] == "}":
            return "\n".join(lines[start : index + 1]), start + 1
    return None, None


def guard_positions(body, selector):
    return [m.start() for m in GUARD.finditer(body) if (m.group("plain") or m.group("str")) == selector]


def site_guard_positions(body, site):
    """Guard offsets for one site: the site's own anchor when it has one, otherwise by selector.

    Both presenter sites send the same selector, so selecting guards by selector name alone would let
    the security-key guard satisfy the platform site. A site that names its guard pins the receiving
    class; the other sites have distinct selectors and use the name.
    """
    pattern = site.get("guard")
    if pattern is None:
        return guard_positions(body, site["selector"])
    return [m.start() for m in pattern.finditer(body)]


def check(text):
    """Return a list of failure strings; empty means the file satisfies every guard."""
    skeleton = mask(text)
    failures = []
    table = method_table(SIXTEEN_ONE_METHODS)
    is_presenter = "AuthenticatorPresenterCoordinator::" in skeleton
    sites = PRESENTER_SITES if is_presenter else SITES

    # Both fallbacks feed the hash of the clientDataJSON ArrayBuffer, through WebCore's own
    # buildClientDataJsonHash. Require both calls: a fallback that passes nothing to setClientDataHash:
    # or to the clientDataHash: initializer would leave 16.1 with an empty clientDataHash.
    hash_calls = len(HASH_CALL.findall(skeleton))
    if not is_presenter and hash_calls < 2:
        failures.append(
            "only %d WebCore::buildClientDataJsonHash call(s): both clientDataHash fallbacks need the JSON hash" % hash_calls
        )

    # Ref<ArrayBuffer> has no operator*, so `*clientDataJson` is a compile error rather than a
    # runtime one, and no local test compiles a translation unit. Report the line so the apply loop
    # fails here instead of in CI.
    for deref in REF_DEREF.finditer(skeleton):
        line = skeleton.count("\n", 0, deref.start()) + 1
        failures.append(
            "line %d passes *clientDataJson to the hash helper; Ref<ArrayBuffer> has no operator*, write clientDataJson.get()"
            % line
        )

    # The positive half of the same rule: every hash call must be handed clientDataJson.get(), the
    # ArrayBuffer reference the Ref holds, so a fallback cannot hash some other buffer by accident.
    # A dereference argument is already reported above, so skip it here rather than say it twice.
    for call in HASH_CALL.finditer(skeleton):
        if REF_GET.match(skeleton, call.end()) or REF_DEREF.match(skeleton, call.end()):
            continue
        line = skeleton.count("\n", 0, call.start()) + 1
        failures.append(
            "line %d calls WebCore::buildClientDataJsonHash without clientDataJson.get() as its argument"
            % line
        )

    for site in sites:
        body, line = function_body(skeleton, site["function"])
        if body is None:
            failures.append("%s: no definition found" % site["function"])
            continue

        sends = [m.start() for m in site["send"].finditer(body)]
        if not sends:
            failures.append(
                "%s:%d no longer sends %s, so this check no longer covers the defect"
                % (site["function"], line, site["selector"])
            )
            continue

        if (site["class"], site["selector"]) in table:
            failures.append(
                "%s: %s is present on 16.1, so the guard would reject a working send"
                % (site["class"], site["selector"])
            )

        # The guard has to come before every send: a test after the send cannot un-send it.
        guards = site_guard_positions(body, site)
        if not guards or min(guards) > min(sends):
            failures.append(
                "%s:%d sends %s with no respondsToSelector: test naming it before the send"
                % (site["function"], line, site["selector"])
            )

        if site["fallback_selector"] is None:
            continue

        if (site["class"], site["fallback_selector"]) not in table:
            failures.append(
                "%s: fallback %s is not implemented on 16.1, so it aborts like the send it replaces"
                % (site["class"], site["fallback_selector"])
            )
        if not site["fallback"].search(body):
            failures.append(
                "%s:%d does not fall back to %s, so a 16.1 device gets no request at all"
                % (site["function"], line, site["fallback_selector"])
            )

    if is_presenter:
        failures.extend(check_appleid(skeleton, table))

    return failures


def check_appleid(skeleton, table):
    """Pin the AppleID placeholder's arity: the 16.1 initializer takes state:, so the send must too.

    This site is the one M240 reported as a defect and the 18.3 tree does not commit: it already
    passes state:nil. What a future edit could reintroduce is the two-argument form, which a 16.1
    ASCAppleIDCredential does not answer. There is no fallback to guard, so the check asserts the
    selector that a 16.1 class does implement is the one the tree sends.
    """
    failures = []
    body, line = function_body(skeleton, APPLEID_SITE["function"])
    if body is None:
        return ["%s: no definition found" % APPLEID_SITE["function"]]
    if (APPLEID_SITE["class"], APPLEID_SITE["selector"]) not in table:
        failures.append(
            "%s: %s is not implemented on 16.1, so the table no longer backs the assumption"
            % (APPLEID_SITE["class"], APPLEID_SITE["selector"])
        )
    for send in APPLEID_SITE["send"].finditer(body):
        end = body.find(";", send.start())
        message = body[send.start() : end if end > 0 else len(body)]
        if "state" not in message:
            failures.append(
                "%s:%d sends -initWithUser:identityToken: without state:, which a 16.1 ASCAppleIDCredential does not answer"
                % (APPLEID_SITE["function"], line)
            )
    return failures


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--source", required=True, type=Path, help="WebAuthenticatorCoordinatorProxy.mm or AuthenticatorPresenterCoordinator.mm")
    parser.add_argument(
        "--needs-guard",
        action="store_true",
        help="exit 0 when an unguarded send exists, 3 when none does, 1 when the file cannot be read",
    )
    args = parser.parse_args(argv)

    try:
        text = args.source.read_text(encoding="utf8", errors="replace")
    except OSError as error:
        print("cannot read %s: %s" % (args.source, error), file=sys.stderr)
        return 1

    skeleton = mask(text)

    if args.needs_guard:
        sites = PRESENTER_SITES if "AuthenticatorPresenterCoordinator::" in skeleton else SITES
        unguarded = []
        orphans = []
        found_any = False
        for site in sites:
            body, _ = function_body(skeleton, site["function"])
            if body is None:
                # A send whose function was renamed keeps the send but leaves no body to scan, so
                # reading only known functions would call that file "nothing to guard". That is the
                # one rename shape a skip gate must not accept: the send is still there and still
                # aborts on 16.1. Report it as needing the patch so the caller's apply loop has to
                # notice the patch no longer applies where the send now lives.
                if site["send"].search(skeleton):
                    orphans.append(site["selector"])
                continue
            found_any = True
            sends = [m.start() for m in site["send"].finditer(body)]
            if not sends:
                continue
            guards = site_guard_positions(body, site)
            if not guards or min(guards) > min(sends):
                unguarded.append(site["selector"])
        if orphans:
            print("sends outside the expected functions, so the patch's anchors moved: %s"
                  % ", ".join(orphans))
            return 0
        if not found_any:
            print("no guarded function present, so the patch has nothing to fix")
            return NOT_NEEDED
        if unguarded:
            print("unguarded sends: %s" % ", ".join(unguarded))
            return 0
        print("every send is guarded")
        return NOT_NEEDED

    failures = check(text)
    if failures:
        for failure in failures:
            print("::error::%s" % failure)
        return 1
    print("%s: every send in this file is guarded and every fallback is implemented on 16.1" % args.source)
    return 0


if __name__ == "__main__":
    sys.exit(main())
