#!/usr/bin/env python3
"""Regression tests for scripts/check-asc-selector-guards.py.

The fixtures are carved from the upstream function shapes in the 18.3 file, so every case runs
without Xcode, a WebKit tree or a device. The unpatched fixture is the three sends with their real
neighbours; the patched fixture is built by splicing the patch's own hunks into it, so a patch that
drifts from the file it edits fails here instead of splicing itself in at a guessed anchor.

The cases pin the ways the crash can come back and the ways the check could pass by accident:

  the unpatched file must fail, because that is the build whose UI process aborted;
  the patched file must pass;
  a guard that names the wrong selector must fail;
  a guard anchored on the other presenter class must not satisfy this site, because both presenter
  sites send the same selector;
  a fallback selector that 16.1 does not implement must fail, because it aborts like the send;
  a guard placed after the send must fail;
  a missing WebCore::buildClientDataJsonHash call must fail, because that fallback would hash nothing;
  a fallback that dereferences the Ref ( *clientDataJson ) must fail, because WTF::Ref has no
  operator* and nothing local compiles the file, so that class of error would otherwise reach CI;
  a tree that already sends the identifier: form needs no patch, because the send pattern must not
  match any initWithName:;
  the --needs-guard answers, including a file with none of the three functions (a 16.x tag).

Usage: python3 scripts/test-asc-guards.py
"""
from __future__ import annotations

import re
import subprocess
import sys
import tempfile
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parent
CHECK = SCRIPTS / "check-asc-selector-guards.py"
PATCH = SCRIPTS.parent / "patches" / "ios16-asc-publickeycredential-selector-guards.patch"
PRESENTER_PATCH = SCRIPTS.parent / "patches" / "ios16-asc-presenter-login-choice-guards.patch"

# The 18.3 shapes of the two presenter branches and the AppleID placeholder, trimmed to the sends and
# the statements around them. The functions start in column 0 and end at a column-0 brace, which is
# the scoping the checker uses.
PRESENTER_UNPATCHED = """\
void AuthenticatorPresenterCoordinator::selectAssertionResponse(Vector<Ref<AuthenticatorAssertionResponse>>&& responses, WebAuthenticationSource source, CompletionHandler<void(AuthenticatorAssertionResponse*)>&& completionHandler)
{
    if (source == WebAuthenticationSource::External) {
        auto loginChoices = adoptNS([[NSMutableArray alloc] init]);
        for (auto& response : responses) {
            if (!response->name())
                continue;
            RetainPtr<NSData> userHandle;
            if (response->userHandle())
                userHandle = toNSData(response->userHandle()->span());
            auto loginChoice = adoptNS([allocASCSecurityKeyPublicKeyCredentialLoginChoiceInstance() initWithName:response->name() displayName:response->displayName() userHandle:userHandle.get()]);
            [loginChoices addObject:loginChoice.get()];
        }
        [m_presenter updateInterfaceWithLoginChoices:loginChoices.get()];
        return;
    }
    if (source == WebAuthenticationSource::Local) {
        for (auto& response : responses) {
            RetainPtr<NSData> userHandle;
            if (response->userHandle())
                userHandle = toNSData(response->userHandle()->span());
            auto loginChoice = adoptNS([allocASCPlatformPublicKeyCredentialLoginChoiceInstance() initWithName:response->name() displayName:response->displayName() userHandle:userHandle.get()]);
            [m_context addLoginChoice:loginChoice.get()];
        }
        m_delayedPresentation();
        return;
    }
}

void AuthenticatorPresenterCoordinator::dimissPresenter(WebAuthenticationResult result)
{
    if (result == WebAuthenticationResult::Succeeded && m_credentialRequestHandler) {
        m_credentialRequestHandler(adoptNS([WebKit::allocASCAppleIDCredentialInstance() initWithUser:@"" identityToken:adoptNS([[NSData alloc] init]).get() state:nil]).get(), nil);
    }
    [m_presenter dismissWithError:nil];
}
"""

PRESENTER_PATCHED = """\
void AuthenticatorPresenterCoordinator::selectAssertionResponse(Vector<Ref<AuthenticatorAssertionResponse>>&& responses, WebAuthenticationSource source, CompletionHandler<void(AuthenticatorAssertionResponse*)>&& completionHandler)
{
    RetainPtr<NSUUID> operationUUID = adoptNS([[NSUUID alloc] init]);
    auto identifierForResponse = [] (const Ref<AuthenticatorAssertionResponse>& response) -> RetainPtr<id> {
        return nullptr;
    };

    if (source == WebAuthenticationSource::External) {
        auto loginChoices = adoptNS([[NSMutableArray alloc] init]);
        for (auto& response : responses) {
            if (!response->name())
                continue;
            RetainPtr<NSData> userHandle;
            if (response->userHandle())
                userHandle = toNSData(response->userHandle()->span());
            RetainPtr<ASCSecurityKeyPublicKeyCredentialLoginChoice> loginChoice;
            if ([getASCSecurityKeyPublicKeyCredentialLoginChoiceClass() instancesRespondToSelector:@selector(initWithName:displayName:userHandle:)])
                loginChoice = adoptNS([allocASCSecurityKeyPublicKeyCredentialLoginChoiceInstance() initWithName:response->name() displayName:response->displayName() userHandle:userHandle.get()]);
            else if ([getASCSecurityKeyPublicKeyCredentialLoginChoiceClass() instancesRespondToSelector:@selector(initWithName:displayName:identifier:publicKeyCredentialOperationUUID:)]) {
                auto identifier = identifierForResponse(response);
                if (!identifier)
                    continue;
                loginChoice = adoptNS([allocASCSecurityKeyPublicKeyCredentialLoginChoiceInstance() initWithName:response->name() displayName:response->displayName() identifier:(WBSPublicKeyCredentialIdentifier *)identifier.get() publicKeyCredentialOperationUUID:operationUUID.get()]);
            } else
                continue;
            [loginChoices addObject:loginChoice.get()];
        }
        [m_presenter updateInterfaceWithLoginChoices:loginChoices.get()];
        return;
    }
    if (source == WebAuthenticationSource::Local) {
        for (auto& response : responses) {
            RetainPtr<NSData> userHandle;
            if (response->userHandle())
                userHandle = toNSData(response->userHandle()->span());
            RetainPtr<ASCPlatformPublicKeyCredentialLoginChoice> loginChoice;
            if ([getASCPlatformPublicKeyCredentialLoginChoiceClass() instancesRespondToSelector:@selector(initWithName:displayName:userHandle:)])
                loginChoice = adoptNS([allocASCPlatformPublicKeyCredentialLoginChoiceInstance() initWithName:response->name() displayName:response->displayName() userHandle:userHandle.get()]);
            else if ([getASCPlatformPublicKeyCredentialLoginChoiceClass() instancesRespondToSelector:@selector(initWithName:displayName:identifier:relyingPartyIdentifier:publicKeyCredentialOperationUUID:)]) {
                auto identifier = identifierForResponse(response);
                if (!identifier)
                    continue;
                loginChoice = adoptNS([allocASCPlatformPublicKeyCredentialLoginChoiceInstance() initWithName:response->name() displayName:response->displayName() identifier:(WBSPublicKeyCredentialIdentifier *)identifier.get() relyingPartyIdentifier:nullptr publicKeyCredentialOperationUUID:operationUUID.get()]);
            } else
                continue;
            [m_context addLoginChoice:loginChoice.get()];
        }
        m_delayedPresentation();
        return;
    }
}

void AuthenticatorPresenterCoordinator::dimissPresenter(WebAuthenticationResult result)
{
    if (result == WebAuthenticationResult::Succeeded && m_credentialRequestHandler) {
        m_credentialRequestHandler(adoptNS([WebKit::allocASCAppleIDCredentialInstance() initWithUser:@"" identityToken:adoptNS([[NSData alloc] init]).get() state:nil]).get(), nil);
    }
    [m_presenter dismissWithError:nil];
}
"""


PRESENTER_UNPATCHED_BRACKETED = """\
void AuthenticatorPresenterCoordinator::selectAssertionResponse(Vector<Ref<AuthenticatorAssertionResponse>>&& responses, WebAuthenticationSource source, CompletionHandler<void(AuthenticatorAssertionResponse*)>&& completionHandler)
{
    if (source == WebAuthenticationSource::External) {
        auto loginChoices = adoptNS([[NSMutableArray alloc] init]);
        for (auto& response : responses) {
            if (!response->name())
                continue;
            RetainPtr<NSData> userHandle;
            if (response->userHandle())
                userHandle = toNSData(response->userHandle()->span());
            auto loginChoice = adoptNS([allocASCSecurityKeyPublicKeyCredentialLoginChoiceInstance() initWithName:response->name() displayName:[response->displayName() copy] userHandle:userHandle.get()]);
            [loginChoices addObject:loginChoice.get()];
        }
        [m_presenter updateInterfaceWithLoginChoices:loginChoices.get()];
        return;
    }
    if (source == WebAuthenticationSource::Local) {
        for (auto& response : responses) {
            RetainPtr<NSData> userHandle;
            if (response->userHandle())
                userHandle = toNSData(response->userHandle()->span());
            auto loginChoice = adoptNS([allocASCPlatformPublicKeyCredentialLoginChoiceInstance() initWithName:response->name() displayName:[response->displayName() copy] userHandle:userHandle.get()]);
            [m_context addLoginChoice:loginChoice.get()];
        }
        m_delayedPresentation();
        return;
    }
}
"""


PRESENTER_IDENTIFIER_THEN_STASH = """\
void AuthenticatorPresenterCoordinator::selectAssertionResponse(Vector<Ref<AuthenticatorAssertionResponse>>&& responses, WebAuthenticationSource source, CompletionHandler<void(AuthenticatorAssertionResponse*)>&& completionHandler)
{
    if (source == WebAuthenticationSource::External) {
        for (auto& response : responses) {
            RetainPtr<NSData> userHandle;
            if (response->userHandle())
                userHandle = toNSData(response->userHandle()->span());
            auto loginChoice = adoptNS([allocASCSecurityKeyPublicKeyCredentialLoginChoiceInstance() initWithName:response->name() displayName:response->displayName() identifier:(WBSPublicKeyCredentialIdentifier *)identifier.get() publicKeyCredentialOperationUUID:operationUUID.get()]), stash = [m_presenter userHandle:userHandle.get()];
        }
        return;
    }
}
"""


PRESENTER_BLOCK_LITERAL_ARGUMENT = """\
void AuthenticatorPresenterCoordinator::selectAssertionResponse(Vector<Ref<AuthenticatorAssertionResponse>>&& responses, WebAuthenticationSource source, CompletionHandler<void(AuthenticatorAssertionResponse*)>&& completionHandler)
{
    if (source == WebAuthenticationSource::External) {
        for (auto& response : responses) {
            RetainPtr<NSData> userHandle;
            if (response->userHandle())
                userHandle = toNSData(response->userHandle()->span());
            auto loginChoice = adoptNS([allocASCSecurityKeyPublicKeyCredentialLoginChoiceInstance() initWithName:response->name() displayName:^{ auto name = response->displayName(); return name; }() userHandle:userHandle.get()]);
        }
        return;
    }
}
"""


PRESENTER_IDENTIFIER_ONLY = """\
void AuthenticatorPresenterCoordinator::selectAssertionResponse(Vector<Ref<AuthenticatorAssertionResponse>>&& responses, WebAuthenticationSource source, CompletionHandler<void(AuthenticatorAssertionResponse*)>&& completionHandler)
{
    RetainPtr<NSUUID> operationUUID = adoptNS([[NSUUID alloc] init]);
    if (source == WebAuthenticationSource::External) {
        for (auto& response : responses) {
            auto loginChoice = adoptNS([allocASCSecurityKeyPublicKeyCredentialLoginChoiceInstance() initWithName:response->name() displayName:response->displayName() identifier:(WBSPublicKeyCredentialIdentifier *)identifier.get() publicKeyCredentialOperationUUID:operationUUID.get()]);
        }
        return;
    }
}
"""


MODERN_ASSERTION = (
    "initWithKind:relyingPartyIdentifier:clientDataJSON:userVerificationPreference:allowedCredentials:origin:"
)
FALLBACK_ASSERTION = (
    "initWithKind:relyingPartyIdentifier:clientDataHash:userVerificationPreference:allowedCredentials:"
)

# The 18.3 function shapes: the three sends with the statements around them that matter. Each
# function starts in column 0 and ends at a column-0 brace, which is the scoping the checker uses.
UNPATCHED = """\
static RetainPtr<ASCCredentialRequestContext> configureRegistrationRequestContext(const PublicKeyCredentialCreationOptions& options)
{
    auto credentialCreationOptions = adoptNS([allocASCPublicKeyCredentialCreationOptionsInstance() init]);

    auto clientDataJson = WebCore::buildClientDataJson(ClientDataType::Create, options.challenge, callerOrigin.securityOrigin(), WebAuthn::Scope::SameOrigin);
    RetainPtr nsClientDataJSON = toNSData(clientDataJson->span());
    [credentialCreationOptions setClientDataJSON:nsClientDataJSON.get()];

    [credentialCreationOptions setRelyingPartyIdentifier:*options.rp.id];
    return requestContext;
}

static inline RetainPtr<ASCPublicKeyCredentialAssertionOptions> configureAssertionOptions(const PublicKeyCredentialRequestOptions& options, ASCPublicKeyCredentialKind kind)
{
    auto clientDataJson = WebCore::buildClientDataJson(ClientDataType::Get, options.challenge, callerOrigin.securityOrigin(), scope, topOrigin);
    RetainPtr nsClientDataJSON = toNSData(clientDataJson->span());
    auto assertionOptions = adoptNS([allocASCPublicKeyCredentialAssertionOptionsInstance() initWithKind:kind relyingPartyIdentifier:options.rpId clientDataJSON:nsClientDataJSON.get() userVerificationPreference:userVerification.get() allowedCredentials:allowedCredentials.get() origin:callerOrigin.toString()]);
    if (options.extensions) {
        if ([assertionOptions respondsToSelector:@selector(setExtensionsCBOR:)])
            [assertionOptions setExtensionsCBOR:toNSData(options.extensions->toCBOR()).get()];
    }
    return assertionOptions;
}

void WebAuthenticatorCoordinatorProxy::performRequestLegacy(RetainPtr<ASCCredentialRequestContext> requestContext, RequestCompletionHandler&& handler)
{
    if (requestContext.get().requestTypes == ASCCredentialRequestTypeNone) {
        handler({ }, (AuthenticatorAttachment)0, ExceptionData { ExceptionCode::NotAllowedError, "This request has been cancelled by the user."_s });
        return;
    }
#if PLATFORM(IOS) || PLATFORM(VISION)
    requestContext.get().windowSceneIdentifier = m_webPageProxy.pageClient().sceneID();
#elif PLATFORM(MAC)
    RetainPtr<NSWindow> window = m_webPageProxy.platformWindow();
#endif
}
"""

PATCHED = """\
static RetainPtr<ASCCredentialRequestContext> configureRegistrationRequestContext(const PublicKeyCredentialCreationOptions& options)
{
    auto credentialCreationOptions = adoptNS([allocASCPublicKeyCredentialCreationOptionsInstance() init]);

    auto clientDataJson = WebCore::buildClientDataJson(ClientDataType::Create, options.challenge, callerOrigin.securityOrigin(), WebAuthn::Scope::SameOrigin);
    RetainPtr nsClientDataJSON = toNSData(clientDataJson->span());
    if ([credentialCreationOptions respondsToSelector:@selector(setClientDataJSON:)])
        [credentialCreationOptions setClientDataJSON:nsClientDataJSON.get()];
    else
        [credentialCreationOptions setClientDataHash:toNSData(WebCore::buildClientDataJsonHash(clientDataJson.get()).span()).get()];

    [credentialCreationOptions setRelyingPartyIdentifier:*options.rp.id];
    return requestContext;
}

static inline RetainPtr<ASCPublicKeyCredentialAssertionOptions> configureAssertionOptions(const PublicKeyCredentialRequestOptions& options, ASCPublicKeyCredentialKind kind)
{
    auto clientDataJson = WebCore::buildClientDataJson(ClientDataType::Get, options.challenge, callerOrigin.securityOrigin(), scope, topOrigin);
    RetainPtr nsClientDataJSON = toNSData(clientDataJson->span());
    RetainPtr<ASCPublicKeyCredentialAssertionOptions> assertionOptions;
    if ([getASCPublicKeyCredentialAssertionOptionsClass() instancesRespondToSelector:@selector(initWithKind:relyingPartyIdentifier:clientDataJSON:userVerificationPreference:allowedCredentials:origin:)])
        assertionOptions = adoptNS([allocASCPublicKeyCredentialAssertionOptionsInstance() initWithKind:kind relyingPartyIdentifier:options.rpId clientDataJSON:nsClientDataJSON.get() userVerificationPreference:userVerification.get() allowedCredentials:allowedCredentials.get() origin:callerOrigin.toString()]);
    else if ([getASCPublicKeyCredentialAssertionOptionsClass() instancesRespondToSelector:@selector(initWithKind:relyingPartyIdentifier:clientDataHash:userVerificationPreference:allowedCredentials:)])
        assertionOptions = adoptNS([allocASCPublicKeyCredentialAssertionOptionsInstance() initWithKind:kind relyingPartyIdentifier:options.rpId clientDataHash:toNSData(WebCore::buildClientDataJsonHash(clientDataJson.get()).span()).get() userVerificationPreference:userVerification.get() allowedCredentials:allowedCredentials.get()]);
    else
        return nil;
    if (options.extensions) {
        if ([assertionOptions respondsToSelector:@selector(setExtensionsCBOR:)])
            [assertionOptions setExtensionsCBOR:toNSData(options.extensions->toCBOR()).get()];
    }
    return assertionOptions;
}

void WebAuthenticatorCoordinatorProxy::performRequestLegacy(RetainPtr<ASCCredentialRequestContext> requestContext, RequestCompletionHandler&& handler)
{
    if (requestContext.get().requestTypes == ASCCredentialRequestTypeNone) {
        handler({ }, (AuthenticatorAttachment)0, ExceptionData { ExceptionCode::NotAllowedError, "This request has been cancelled by the user."_s });
        return;
    }
#if PLATFORM(IOS) || PLATFORM(VISION)
    if ([requestContext respondsToSelector:@selector(setWindowSceneIdentifier:)])
        requestContext.get().windowSceneIdentifier = m_webPageProxy.pageClient().sceneID();
#elif PLATFORM(MAC)
    RetainPtr<NSWindow> window = m_webPageProxy.platformWindow();
#endif
}
"""

GUARDED_CREATION = """\
    if ([credentialCreationOptions respondsToSelector:@selector(setClientDataJSON:)])
        [credentialCreationOptions setClientDataJSON:nsClientDataJSON.get()];
    else
        [credentialCreationOptions setClientDataHash:toNSData(WebCore::buildClientDataJsonHash(clientDataJson.get()).span()).get()];
"""

GUARDED_ASSERTION = """\
    RetainPtr<ASCPublicKeyCredentialAssertionOptions> assertionOptions;
    if ([getASCPublicKeyCredentialAssertionOptionsClass() instancesRespondToSelector:@selector(initWithKind:relyingPartyIdentifier:clientDataJSON:userVerificationPreference:allowedCredentials:origin:)])
        assertionOptions = adoptNS([allocASCPublicKeyCredentialAssertionOptionsInstance() initWithKind:kind relyingPartyIdentifier:options.rpId clientDataJSON:nsClientDataJSON.get() userVerificationPreference:userVerification.get() allowedCredentials:allowedCredentials.get() origin:callerOrigin.toString()]);
    else if ([getASCPublicKeyCredentialAssertionOptionsClass() instancesRespondToSelector:@selector(initWithKind:relyingPartyIdentifier:clientDataHash:userVerificationPreference:allowedCredentials:)])
        assertionOptions = adoptNS([allocASCPublicKeyCredentialAssertionOptionsInstance() initWithKind:kind relyingPartyIdentifier:options.rpId clientDataHash:toNSData(WebCore::buildClientDataJsonHash(clientDataJson.get()).span()).get() userVerificationPreference:userVerification.get() allowedCredentials:allowedCredentials.get()]);
    else
        return nil;
"""

GUARDED_SCENE = """\
    if ([requestContext respondsToSelector:@selector(setWindowSceneIdentifier:)])
        requestContext.get().windowSceneIdentifier = m_webPageProxy.pageClient().sceneID();
"""


def patched_fixture():
    """Return the patched fixture, after requiring the patch to carry the same guarded spellings.

    The fixture is written out rather than spliced together at guessed anchors, so it is stable. What
    ties it to the patch is this check: every guarded spelling the fixture uses has to be a line the
    patch adds. A patch that stops adding one of them fails here instead of passing a fixture that no
    longer resembles it.
    """
    added = [
        line[1:]
        for line in PATCH.read_text(encoding="utf8").splitlines()
        if line.startswith("+") and not line.startswith("+++")
    ]
    added_text = "\n".join(added)
    for required in (
        "respondsToSelector:@selector(setClientDataJSON:)",
        "setClientDataHash:toNSData(WebCore::buildClientDataJsonHash(",
        "instancesRespondToSelector:@selector(initWithKind:relyingPartyIdentifier:clientDataHash:userVerificationPreference:allowedCredentials:)",
        "clientDataHash:toNSData(WebCore::buildClientDataJsonHash(",
        "respondsToSelector:@selector(setWindowSceneIdentifier:)",
    ):
        if required not in added_text:
            raise AssertionError("patch no longer adds %r, so the guard it was meant to add is gone" % required)

    # The patch targets the 626 tree, where configureAssertionOptions already branches on the
    # clientDataJSON: selector. The patch does not add that test; it adds the clientDataHash: branch
    # under it and turns the six-argument JSON fallback into `return nil`. Requiring the patch to add
    # the origin: test would demand a second copy of a line 626 already carries, and a hunk that
    # rewrote the existing branch could not apply at an offset.
    if "instancesRespondToSelector:@selector(initWithKind:relyingPartyIdentifier:clientDataJSON:userVerificationPreference:allowedCredentials:origin:)" in added_text:
        raise AssertionError("patch adds a second clientDataJSON: capability test, but 626 already carries one")

    # Both fallbacks hash through WebCore's own helper, which leaves no local helper to keep in step.
    if "clientDataJSONHash" in added_text:
        raise AssertionError("patch adds a local clientDataJSONHash helper instead of using WebCore::buildClientDataJsonHash")

    # The existing `RetainPtr<ASCPublicKeyCredentialAssertionOptions> assertionOptions;` line stays in
    # the tree untouched, so the patch only adds to the branch under it. A bare `RetainPtr name;` has
    # no template argument to deduce and would not compile; the patch must not introduce one.
    if re.search(r"^\+.*\bRetainPtr assertionOptions;", PATCH.read_text(encoding="utf8"), re.M):
        raise AssertionError("patch declares assertionOptions without a type, which does not compile")
    return PATCHED


def run(source, *extra):
    with tempfile.NamedTemporaryFile("w", suffix=".mm", delete=False) as handle:
        handle.write(source)
        path = handle.name
    try:
        result = subprocess.run(
            [sys.executable, str(CHECK), "--source", path, *extra],
            capture_output=True,
            text=True,
        )
    finally:
        Path(path).unlink()
    return result.returncode, result.stdout + result.stderr


CASES = []


def case(name, source, expected, *extra, must_mention=None):
    CASES.append((name, source, expected, extra, must_mention))


def main():
    patched = patched_fixture()

    case("unpatched fails", UNPATCHED, 1, must_mention="setClientDataJSON:")
    case("patched passes", patched, 0)

    # A guard that names one send cannot stand in for another.
    wrong_selector = patched.replace(
        "respondsToSelector:@selector(setClientDataJSON:)",
        "respondsToSelector:@selector(setClientDataHash:)",
        1,
    )
    case("guard naming the fallback selector fails", wrong_selector, 1, must_mention="setClientDataJSON:")

    # A fallback 16.1 does not implement aborts exactly like the send it replaced.
    wrong_fallback = patched.replace(
        "[credentialCreationOptions setClientDataHash:toNSData",
        "[credentialCreationOptions setClientDataHashV2:toNSData",
        1,
    )
    case("fallback not on 16.1 fails", wrong_fallback, 1, must_mention="setClientDataHash:")

    # A guard after the send cannot un-send it.
    after = patched.replace(
        GUARDED_SCENE,
        "    requestContext.get().windowSceneIdentifier = m_webPageProxy.pageClient().sceneID();\n"
        "    if ([requestContext respondsToSelector:@selector(setWindowSceneIdentifier:)])\n"
        "        requestContext.get().windowSceneIdentifier = m_webPageProxy.pageClient().sceneID();\n",
        1,
    )
    case("guard after the send fails", after, 1, must_mention="setWindowSceneIdentifier:")

    # With one hash call removed, a fallback passes no hash and the guard is decorative.
    hash_call = "toNSData(WebCore::buildClientDataJsonHash(clientDataJson.get()).span())"
    case(
        "missing hash call fails",
        patched.replace(hash_call, "nsClientDataJSON", 1),
        1,
        must_mention="buildClientDataJsonHash",
    )

    # The reverse case for the Ref spelling: WTF::Ref has no operator*, so a dereference is a compile
    # error that only CI would catch. Both fallback shapes must be rejected.
    deref = patched.replace("buildClientDataJsonHash(clientDataJson.get())", "buildClientDataJsonHash(*clientDataJson)")
    case("dereferenced Ref fails", deref, 1, must_mention="clientDataJson.get()")

    # A fallback that hands the helper something other than clientDataJson.get() is rejected too:
    # that is the same line, wrong buffer, and it compiles.
    other_buffer = patched.replace(
        "buildClientDataJsonHash(clientDataJson.get())",
        "buildClientDataJsonHash(nsClientDataJSON->span())",
        1,
    )
    case("hash of another buffer fails", other_buffer, 1, must_mention="clientDataJson.get()")

    # A 16.x tag has none of these functions, so the patch must be skipped there.
    case("absent functions need no patch", "void someOtherFunction()\n{\n}\n", 3, "--needs-guard")
    case("unpatched needs the patch", UNPATCHED, 0, "--needs-guard")
    case("patched needs no patch", patched, 3, "--needs-guard")

    # Renaming a function while leaving its unguarded send keeps the send and moves the anchor. A
    # skip gate that read only the known functions would call this file clean, so it must answer 0.
    renamed = UNPATCHED.replace(
        "static inline RetainPtr<ASCPublicKeyCredentialAssertionOptions> configureAssertionOptions(",
        "static inline RetainPtr<ASCPublicKeyCredentialAssertionOptions> configureAssertionOptionsRenamed(",
        1,
    )
    case(
        "renamed function still needs the patch",
        renamed,
        0,
        "--needs-guard",
        must_mention="anchors moved",
    )

    # The presenter file. Its own patch has to carry the spellings the fixture uses, the same way the
    # coordinator fixture is tied to its patch.
    presenter_added = [
        line[1:]
        for line in PRESENTER_PATCH.read_text(encoding="utf8").splitlines()
        if line.startswith("+") and not line.startswith("+++")
    ]
    presenter_added_text = "\n".join(presenter_added)
    for required in (
        "instancesRespondToSelector:@selector(initWithName:displayName:userHandle:)",
        "instancesRespondToSelector:@selector(initWithName:displayName:identifier:publicKeyCredentialOperationUUID:)",
        "instancesRespondToSelector:@selector(initWithName:displayName:identifier:relyingPartyIdentifier:publicKeyCredentialOperationUUID:)",
        "identifier:(WBSPublicKeyCredentialIdentifier *)identifier.get() publicKeyCredentialOperationUUID:",
        "identifier:(WBSPublicKeyCredentialIdentifier *)identifier.get() relyingPartyIdentifier:nullptr publicKeyCredentialOperationUUID:",
        "NSClassFromString(@\"WBSPublicKeyCredentialIdentifier\")",
        "adoptNS([[NSUUID alloc] init])",
    ):
        if required not in presenter_added_text:
            raise AssertionError("presenter patch no longer adds %r" % required)

    case("presenter unpatched fails", PRESENTER_UNPATCHED, 1, must_mention="initWithName:displayName:userHandle:")
    case("presenter patched passes", PRESENTER_PATCHED, 0)

    # Positive/negative pairs, one per new site.
    security_key_wrong_guard = PRESENTER_PATCHED.replace(
        "[getASCSecurityKeyPublicKeyCredentialLoginChoiceClass() instancesRespondToSelector:@selector(initWithName:displayName:userHandle:)]",
        "[getASCSecurityKeyPublicKeyCredentialLoginChoiceClass() instancesRespondToSelector:@selector(initAssertionPlaceholderChoice)]",
        1,
    )
    case(
        "presenter security-key guard names the wrong selector",
        security_key_wrong_guard,
        1,
        must_mention="initWithName:displayName:userHandle:",
    )

    platform_wrong_fallback = PRESENTER_PATCHED.replace(
        "identifier:(WBSPublicKeyCredentialIdentifier *)identifier.get() relyingPartyIdentifier:nullptr publicKeyCredentialOperationUUID:",
        "identifier:(id)identifier.get() relyingPartyIdentifier:nullptr publicKeyCredentialOperationUUID:",
        1,
    )
    case(
        "presenter platform fallback is not the checked-in spelling",
        platform_wrong_fallback,
        1,
        must_mention="initWithName:displayName:identifier:relyingPartyIdentifier:publicKeyCredentialOperationUUID:",
    )

    appleid_two_argument = PRESENTER_PATCHED.replace(
        "initWithUser:@\"\" identityToken:adoptNS([[NSData alloc] init]).get() state:nil",
        "initWithUser:@\"\" identityToken:adoptNS([[NSData alloc] init]).get()",
        1,
    )
    case(
        "presenter AppleID send without state: fails",
        appleid_two_argument,
        1,
        must_mention="ASCAppleIDCredential",
    )

    case("presenter unpatched needs the patch", PRESENTER_UNPATCHED, 0, "--needs-guard")
    case("presenter patched needs no patch", PRESENTER_PATCHED, 3, "--needs-guard")

    # The two presenter sites send the same selector, so a guard found by selector name alone would
    # let the security-key guard stand in for the platform one. Removing either site's own guard must
    # fail, and the failure must name the site's class-anchored guard.
    platform_guard_replaced = PRESENTER_PATCHED.replace(
        "[getASCPlatformPublicKeyCredentialLoginChoiceClass() instancesRespondToSelector:@selector(initWithName:displayName:userHandle:)]",
        "(YES)",
        1,
    )
    case(
        "presenter platform guard replaced by YES fails",
        platform_guard_replaced,
        1,
        must_mention="initWithName:displayName:userHandle:",
    )
    security_key_guard_replaced = PRESENTER_PATCHED.replace(
        "[getASCSecurityKeyPublicKeyCredentialLoginChoiceClass() instancesRespondToSelector:@selector(initWithName:displayName:userHandle:)]",
        "(YES)",
        1,
    )
    case(
        "presenter security-key guard replaced by YES fails",
        security_key_guard_replaced,
        1,
        must_mention="initWithName:displayName:userHandle:",
    )
    case(
        "presenter platform guard replaced by YES needs the patch",
        platform_guard_replaced,
        0,
        "--needs-guard",
    )

    # The class getter spelling differs by tree: 18.3.1 declares getXClass(), and the 626 tree declares
    # getXClassSingleton() (Source/WTF/wtf/cocoa/SoftLinking.h). The 626-targeted patch spells the
    # Singleton form, so the checker has to accept both; these two cases pin that both spellings count
    # as a guard, rather than pinning whichever one the fixture happens to use.
    for suffix, name in (("Singleton", "getXClassSingleton()"), ("", "getXClass()")):
        for getter, selector in (
            ("getASCSecurityKeyPublicKeyCredentialLoginChoiceClass", "security-key"),
            ("getASCPlatformPublicKeyCredentialLoginChoiceClass", "platform"),
        ):
            guarded = PRESENTER_PATCHED.replace(
                "[%s() instancesRespondToSelector:@selector(initWithName:displayName:userHandle:)]" % getter,
                "[%s%s() instancesRespondToSelector:@selector(initWithName:displayName:userHandle:)]" % (getter, suffix),
                1,
            )
            case(
                "presenter %s guard spelled %s passes" % (selector, name),
                guarded,
                0,
            )

    # A tree that already sends the identifier: form needs no patch: the old send pattern matched any
    # initWithName: and would have demanded the patch here, hard-failing a precheck loop.
    case(
        "presenter identifier only needs no patch",
        PRESENTER_IDENTIFIER_ONLY,
        3,
        "--needs-guard",
    )

    # The send pattern must survive a nested message send inside an argument. A pattern that stopped at
    # the first `]` would read this unpatched tree as already guarded and wave it through the precheck.
    case(
        "presenter unpatched bracketed send fails",
        PRESENTER_UNPATCHED_BRACKETED,
        1,
        must_mention="initWithName:displayName:userHandle:",
    )
    case(
        "presenter unpatched bracketed send needs the patch",
        PRESENTER_UNPATCHED_BRACKETED,
        0,
        "--needs-guard",
    )

    # The send pattern stops at the first `;`, so a statement that sends the identifier: form and
    # then an unrelated `userHandle:` message before the semicolon reads as an unguarded send. That
    # answer demands the patch where none fits, which is the safe direction; the case pins it so a
    # later edit that makes the pattern stop earlier cannot turn the same shape into a silent pass.
    case(
        "presenter same-statement userHandle still needs the patch",
        PRESENTER_IDENTIFIER_THEN_STASH,
        0,
        "--needs-guard",
    )

    # The other side of the semicolon boundary: a block literal inside an argument hides the send, so
    # --needs-guard answers 3 and the patch's hunks then fail to apply and the loop skips it after
    # echoing why. That shape is not covered, and this case pins the current answer so a pattern
    # change that starts matching it has to be written down instead of quietly gaining coverage.
    case(
        "presenter block-literal argument is not matched, so no patch is demanded",
        PRESENTER_BLOCK_LITERAL_ARGUMENT,
        3,
        "--needs-guard",
    )

    failures = 0
    for name, source, expected, extra, mention in CASES:

        code, output = run(source, *extra)
        problems = []
        if code != expected:
            problems.append("exit %d, expected %d" % (code, expected))
        if mention and mention not in output:
            problems.append("output does not mention %r" % mention)
        if problems:
            failures += 1
            print("FAIL %s: %s" % (name, "; ".join(problems)))
            print("  output: %s" % output.strip().replace("\n", "\n          "))
        else:
            print("ok   %s" % name)

    # A missing file must be distinguishable from a skip.
    missing = subprocess.run(
        [sys.executable, str(CHECK), "--source", "/nonexistent/WebAuthenticatorCoordinatorProxy.mm"],
        capture_output=True,
        text=True,
    )
    if missing.returncode != 1:
        failures += 1
        print("FAIL missing source: exit %d, expected 1" % missing.returncode)
    else:
        print("ok   missing source exits 1")

    print("%d case(s) failed" % failures if failures else "all cases passed")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
