#!/usr/bin/env python3
"""Regression tests for scripts/check-ios16-swift-feature-exclusions.py.

The fixtures are the three Swift files of the 626 tree, embedded below, so the cases run without
Xcode, a WebKit checkout or network access. Each one is the file byte for byte apart from Python
string escaping, and a case pins its sha256 against a copy taken from the tree, so a fixture that
drifts stops proving the case it was copied for.

Both directions the mission names are covered, on both inputs:

  the workflow's build-webkit invocation must pass ENABLE_SWIFTUI=0 and
  ENABLE_BACK_FORWARD_LIST_SWIFT=0 with $(inherited), and each of the three files must still carry
  its guard, so removing a flag or a guard fails;
  a flag that is present but no longer needed fails too: a file whose guard names another macro, a
  file whose code has moved outside its guard, and a header that defines the macro unconditionally
  are each reported, rather than passing because the flag is still there.

A tree that holds none of the three files (the 16.x tags) needs neither flag, so it skips.

Usage: python3 scripts/test-check-ios16-swift-feature-exclusions.py
"""
from __future__ import annotations

import hashlib
import sys
import tempfile
from pathlib import Path

# The shared runner sits beside this suite, which `runpy.run_path` does not put on sys.path.
sys.path.insert(0, str(Path(__file__).resolve().parent))

from process_runner import BuildRun  # noqa: E402

SCRIPTS = Path(__file__).resolve().parent
SCRIPT = SCRIPTS / "check-ios16-swift-feature-exclusions.py"

# The three files at commit 2c78fb2b073dfc40602c0080f4707063b543b8d0, as the run 49226264239 build
# read them. The digest is over the text between the triple quotes, which is the file with every
# backslash doubled for the literal; the comments in these files carry none, so the digest equals the
# file's own.
SHA256 = {
    "APIArray.swift": "805aeee51561c09c87334202b0e0d7bb61208e395bc3401ec20990ef57940a00",
    "MessageCheck.swift": "b0cf913f65f35ad938436098a863ac68e4b690d501cce0e43419a30f08e013d4",
    "WebPage.swift": "e7a927e5677a2f127d2bd1e097f0aca1524d2239b21770f772434d7c2dd65bb0",
}

APIARRAY = r'''// Copyright (C) 2025-2026 Apple Inc. All rights reserved.
//
// Redistribution and use in source and binary forms, with or without
// modification, are permitted provided that the following conditions
// are met:
// 1. Redistributions of source code must retain the above copyright
//    notice, this list of conditions and the following disclaimer.
// 2. Redistributions in binary form must reproduce the above copyright
//    notice, this list of conditions and the following disclaimer in the
//    documentation and/or other materials provided with the distribution.
//
// THIS SOFTWARE IS PROVIDED BY APPLE INC. AND ITS CONTRIBUTORS ``AS IS''
// AND ANY EXPRESS OR IMPLIED WARRANTIES, INCLUDING, BUT NOT LIMITED TO,
// THE IMPLIED WARRANTIES OF MERCHANTABILITY AND FITNESS FOR A PARTICULAR
// PURPOSE ARE DISCLAIMED. IN NO EVENT SHALL APPLE INC. OR ITS CONTRIBUTORS
// BE LIABLE FOR ANY DIRECT, INDIRECT, INCIDENTAL, SPECIAL, EXEMPLARY, OR
// CONSEQUENTIAL DAMAGES (INCLUDING, BUT NOT LIMITED TO, PROCUREMENT OF
// SUBSTITUTE GOODS OR SERVICES; LOSS OF USE, DATA, OR PROFITS; OR BUSINESS
// INTERRUPTION) HOWEVER CAUSED AND ON ANY THEORY OF LIABILITY, WHETHER IN
// CONTRACT, STRICT LIABILITY, OR TORT (INCLUDING NEGLIGENCE OR OTHERWISE)
// ARISING IN ANY WAY OUT OF THE USE OF THIS SOFTWARE, EVEN IF ADVISED OF
// THE POSSIBILITY OF SUCH DAMAGE.

#if ENABLE_BACK_FORWARD_LIST_SWIFT

import WebKit_Internal

extension API.Array {
    /// Create an API.Array from a Swift array.
    // Can't be a designated initializer because we can't see private fields.
    static func create(list: [API.Object]) -> API.RefAPIArray {
        var vec = API.VectorRefPtrAPIObject()
        vec.reserveCapacity(list.count)
        for item in list {
            vec.append(consuming: API.RefPtrAPIObject(item))
        }
        return API.Array.create(consuming: vec)
    }
}

#endif // ENABLE_BACK_FORWARD_LIST_SWIFT
'''

MESSAGECHECK = r'''// Copyright (C) 2026 Apple Inc. All rights reserved.
//
// Redistribution and use in source and binary forms, with or without
// modification, are permitted provided that the following conditions
// are met:
// 1. Redistributions of source code must retain the above copyright
//    notice, this list of conditions and the following disclaimer.
// 2. Redistributions in binary form must reproduce the above copyright
//    notice, this list of conditions and the following disclaimer in the
//    documentation and/or other materials provided with the distribution.
//
// THIS SOFTWARE IS PROVIDED BY APPLE INC. AND ITS CONTRIBUTORS ``AS IS''
// AND ANY EXPRESS OR IMPLIED WARRANTIES, INCLUDING, BUT NOT LIMITED TO,
// THE IMPLIED WARRANTIES OF MERCHANTABILITY AND FITNESS FOR A PARTICULAR
// PURPOSE ARE DISCLAIMED. IN NO EVENT SHALL APPLE INC. OR ITS CONTRIBUTORS
// BE LIABLE FOR ANY DIRECT, INDIRECT, INCIDENTAL, SPECIAL, EXEMPLARY, OR
// CONSEQUENTIAL DAMAGES (INCLUDING, BUT NOT LIMITED TO, PROCUREMENT OF
// SUBSTITUTE GOODS OR SERVICES; LOSS OF USE, DATA, OR PROFITS; OR BUSINESS
// INTERRUPTION) HOWEVER CAUSED AND ON ANY THEORY OF LIABILITY, WHETHER IN
// CONTRACT, STRICT LIABILITY, OR TORT (INCLUDING NEGLIGENCE OR OTHERWISE)
// ARISING IN ANY WAY OUT OF THE USE OF THIS SOFTWARE, EVEN IF ADVISED OF
// THE POSSIBILITY OF SUCH DAMAGE.

#if compiler(>=6.2.3)

#if ENABLE_BACK_FORWARD_LIST_SWIFT || (ENABLE_IPC_TESTING_API && ENABLE_IPC_TESTING_SWIFT)

import WebKit_Internal
import wtf

/// The Swift spelling of the C++ MESSAGE_CHECK_* family (Connection.h).
///
/// A failed message check means the message being dispatched is malformed or malicious, so
/// dispatch of that message must be abandoned. In C++ that is a hidden `return` inside a macro;
/// in Swift it is a thrown error, which makes the early exit visible at the call site as `try`
/// and makes propagating it the compiler's job rather than the author's.
///
/// A receiver can name this to declare `throws(InvalidMessage)`, and catch it, but cannot construct
/// one: the stored properties are fileprivate, so the memberwise initializer is too and only
/// `messageCheck(_:)` can originate the failure. A receiver must never swallow it with `try?` or
/// `try!`.
struct InvalidMessage: Error {
    fileprivate let reason: StaticString
    fileprivate let function: StaticString
    fileprivate let file: StaticString
    fileprivate let line: UInt
}

/// Equivalent of MESSAGE_CHECK_BASE / MESSAGE_CHECK_WITH_MESSAGE_BASE.
///
/// Logs and crashes here rather than where the error is caught, so that the failing check is still
/// on the stack as it is for the C++ macros. Marking the in-flight message invalid needs the
/// connection, so that is left to `dispatchMessage(on:onInvalidMessage:body:)`.
///
@inline(__always)
func messageCheck(
    _ reason: StaticString = "",
    function: StaticString = #function,
    file: StaticString = #fileID,
    line: UInt = #line,
    body: () -> Bool
) throws(InvalidMessage) {
    guard body() else {
        logFailedMessageCheck(reason, function: function, file: file, line: line)
        throw InvalidMessage(reason: reason, function: function, file: file, line: line)
    }
}

// onInvalidMessage is defaulted rather than optional so that it stays non-escaping.
func dispatchMessage(
    on connection: IPC.Connection,
    onInvalidMessage: () -> Void = {},
    body: () throws(InvalidMessage) -> Void
) {
    do {
        try body()
    } catch {
        markMessageInvalid(error, on: connection)
        onInvalidMessage()
    }
}

func markMessageInvalid(_ error: InvalidMessage, on connection: IPC.Connection) {
    connection.markCurrentlyDispatchedMessageAsInvalid(WTF.String(error.reason.description))
}

private func logFailedMessageCheck(
    _ reason: StaticString,
    function: StaticString,
    file: StaticString,
    line: UInt
) {
    IPC.Connection.logFailedMessageCheck(
        WTF.String(reason.description),
        WTF.String(function.description),
        WTF.String(file.description),
        UInt32(truncatingIfNeeded: line)
    )
}

#endif // ENABLE_BACK_FORWARD_LIST_SWIFT || (ENABLE_IPC_TESTING_API && ENABLE_IPC_TESTING_SWIFT)

#endif // compiler(>=6.2.3)
'''

WEBPAGE = r'''// Copyright (C) 2024 Apple Inc. All rights reserved.
//
// Redistribution and use in source and binary forms, with or without
// modification, are permitted provided that the following conditions
// are met:
// 1. Redistributions of source code must retain the above copyright
//    notice, this list of conditions and the following disclaimer.
// 2. Redistributions in binary form must reproduce the above copyright
//    notice, this list of conditions and the following disclaimer in the
//    documentation and/or other materials provided with the distribution.
//
// THIS SOFTWARE IS PROVIDED BY APPLE INC. AND ITS CONTRIBUTORS ``AS IS''
// AND ANY EXPRESS OR IMPLIED WARRANTIES, INCLUDING, BUT NOT LIMITED TO,
// THE IMPLIED WARRANTIES OF MERCHANTABILITY AND FITNESS FOR A PARTICULAR
// PURPOSE ARE DISCLAIMED. IN NO EVENT SHALL APPLE INC. OR ITS CONTRIBUTORS
// BE LIABLE FOR ANY DIRECT, INDIRECT, INCIDENTAL, SPECIAL, EXEMPLARY, OR
// CONSEQUENTIAL DAMAGES (INCLUDING, BUT NOT LIMITED TO, PROCUREMENT OF
// SUBSTITUTE GOODS OR SERVICES; LOSS OF USE, DATA, OR PROFITS; OR BUSINESS
// INTERRUPTION) HOWEVER CAUSED AND ON ANY THEORY OF LIABILITY, WHETHER IN
// CONTRACT, STRICT LIABILITY, OR TORT (INCLUDING NEGLIGENCE OR OTHERWISE)
// ARISING IN ANY WAY OUT OF THE USE OF THIS SOFTWARE, EVEN IF ADVISED OF
// THE POSSIBILITY OF SUCH DAMAGE.

#if ENABLE_SWIFTUI

public import Foundation
public import Observation
import WebKit_Private
import WebKit_Internal

/// An object that controls and manages the behavior of interactive web content.
///
/// A ``WebPage`` is an ``Observable`` type, which you use to access various properties of web content
/// and track changes to them. Use ``WebPage`` to interact with web content, like evaluating JavaScript
/// or converting the page to PDF data. The following example shows you how you can combine these
/// capabilities to get specific metadata from an ephemeral page with a custom user agent:
///
/// ```swift
/// func fetchMetadata(for url: URL) async throws -> (title: String, description: String) {
///     let botAgent = """
///     Mozilla/5.0 (Macintosh; Intel Mac OS X 10_11_1) AppleWebKit/601.2.4 (KHTML, like Gecko) Version/9.0.1 Safari/601.2.4 facebookexternalhit/1.1 Facebot Twitterbot/1.0
///     """
///
///     var configuration = WebPage.Configuration()
///     configuration.loadsSubresources = false
///     configuration.defaultNavigationPreferences.allowsContentJavaScript = false
///     configuration.websiteDataStore = .nonPersistent()
///
///     // Set up the configured page.
///
///     let page = WebPage(configuration: configuration)
///     page.customUserAgent = botAgent
///
///     // Load the request and wait for navigation to complete.
///
///     let request = URLRequest(url: url)
///     for try await event in page.load(request) {
///         // Optionally do something with `event`.
///     }
///
///     // At this point, the navigation is complete.
///     // Now, use JavaScript to query the appropriate properties of the page.
///
///     let fetchOpenGraphProperty = """
///     const propertyValues = document.querySelectorAll(`meta[property="${property}"]`);
///     return propertyValues[0];
///     """
///
///     let javaScriptResult = try await page.callJavaScript(fetchOpenGraphProperty, arguments: arguments)
///     guard let description = javaScriptResult as? String else {
///         // Handle failure, like throwing an error.
///     }
///
///     guard let title = page.title else {
///         // Handle failure, like throwing an error.
///     }
///
///     return (title, description)
/// }
/// ```
///
/// Use ``WebPage`` to programmatically navigate to various types of resources like URL requests,
/// HTML strings, and data. Optionally, you can observe these navigations through the async sequence
/// returned by their associated loading functions, and you can customize them by using a type that
/// conforms to the ``WebPage/NavigationDeciding`` protocol. You can also use the ``WebPage/backForwardList``
/// property to observe changes to people’s navigation history, and to programmatically navigate to a
/// specific back-forward list item.
///
/// ``WebPage`` also conforms to the ``Transferable`` protocol. You can use this conformance to export the
/// page to various different types of content, like PDF, web archive data, and other types. For customization
/// of PDF or image export, use ``WebPage/exported(as:)``.
@MainActor
@Observable
@available(anyAppleOSAndDownlevels 26.0, *)
@_spi_available(watchOSAndOpenSourceTBA, *)
@_spi_available(tvOSAndOpenSourceTBA, *)
#if compiler(>=6.2.3)
@_expose(!Cxx)
#endif
final public class WebPage {
    /// A CSS media type as defined by the [CSS specification](https://www.w3.org/TR/mediaqueries-4/#media-types), or an arbitrary media type value.
    ///
    /// Media types are one of several media queries that influence the `@media` CSS at-rule; this rule is used
    /// by webpages to apply parts of a style sheet depending on the media properties specified.
    ///
    /// You can customize the media type of a ``WebPage`` by using the ``WebPage/mediaType`` property.
    @available(anyAppleOSAndDownlevels 26.0, *)
    @_spi_available(watchOSAndOpenSourceTBA, *)
    @_spi_available(tvOSAndOpenSourceTBA, *)
    public struct CSSMediaType: Hashable, RawRepresentable, Sendable {
        /// Corresponds to the "all" media type.
        public static let all = CSSMediaType(rawValue: "all")

        /// Corresponds to the "screen" media type.
        public static let screen = CSSMediaType(rawValue: "screen")

        /// Corresponds to the "print" media type.
        public static let print = CSSMediaType(rawValue: "print")

        /// Create a media type with an arbitrary value.
        ///
        /// Use the static type properties for the defined canonical CSS media type options.
        ///
        /// - Parameter rawValue: The raw value of the media type.
        public init(rawValue: Swift.String) {
            self.rawValue = rawValue
        }

        /// The raw value of the media type.
        public let rawValue: Swift.String
    }

    /// The set of possible fullscreen states a webpage may be in.
    @available(anyAppleOSAndDownlevels 26.0, *)
    @_spi_available(watchOSAndOpenSourceTBA, *)
    @_spi_available(tvOSAndOpenSourceTBA, *)
    public enum FullscreenState: Hashable, Sendable {
        /// The page is entering fullscreen.
        case enteringFullscreen

        /// The page is exiting fullscreen.
        case exitingFullscreen

        /// The page is currently in fullscreen.
        case inFullscreen

        /// The page is not currently in fullscreen.
        case notInFullscreen
    }

    // This is based on the XGA standard resolution size.
    private static let defaultFrame = CGRect(x: 0, y: 0, width: 1024, height: 768)

    // MARK: Initializers

    private init(
        internalHelperWithConfiguration configuration: Configuration,
        navigationDecider: (any NavigationDeciding)?,
        dialogPresenter: (any DialogPresenting)?,
    ) {
        self.configuration = configuration

        backingUIDelegate = WKUIDelegateAdapter(
            dialogPresenter: dialogPresenter
        )
        backingNavigationDelegate = WKNavigationDelegateAdapter(
            navigationDecider: navigationDecider
        )

        backingUIDelegate.owner = self
        backingNavigationDelegate.owner = self
    }

    /// Create a new WebPage.
    ///
    /// - Parameters:
    ///   - configuration: A ``WebPage/Configuration`` value to use when initializing the page.
    ///   - navigationDecider: A navigation decider used to customize navigations that happen within the page.
    ///   - dialogPresenter: A dialog presenter which controls how JavaScript dialogs are handled.
    public convenience init(
        configuration: Configuration = Configuration(),
        navigationDecider: some NavigationDeciding,
        dialogPresenter: some DialogPresenting
    ) {
        self.init(internalHelperWithConfiguration: configuration, navigationDecider: navigationDecider, dialogPresenter: dialogPresenter)
    }

    /// Create a new WebPage.
    ///
    /// - Parameters:
    ///   - configuration: A ``WebPage/Configuration`` value to use when initializing the page.
    ///   - dialogPresenter: A dialog presenter which controls how JavaScript dialogs are handled.
    public convenience init(
        configuration: Configuration = Configuration(),
        dialogPresenter: some DialogPresenting
    ) {
        self.init(internalHelperWithConfiguration: configuration, navigationDecider: nil, dialogPresenter: dialogPresenter)
    }

    /// Create a new WebPage.
    ///
    /// - Parameters:
    ///   - configuration: A ``WebPage/Configuration`` value to use when initializing the page.
    ///   - navigationDecider: A navigation decider used to customize navigations that happen within the page.
    public convenience init(
        configuration: Configuration = Configuration(),
        navigationDecider: some NavigationDeciding
    ) {
        self.init(internalHelperWithConfiguration: configuration, navigationDecider: navigationDecider, dialogPresenter: nil)
    }

    /// Create a new WebPage.
    ///
    /// - Parameter configuration: A ``WebPage/Configuration`` value to use when initializing the page.
    public convenience init(
        configuration: Configuration = Configuration(),
    ) {
        self.init(internalHelperWithConfiguration: configuration, navigationDecider: nil, dialogPresenter: nil)
    }

    // MARK: Properties

    let configuration: Configuration

    /// The webpage's back-forward list.
    public var backForwardList: BackForwardList {
        access(keyPath: \.backForwardList)
        return BackForwardList(backingWebView.backForwardList)
    }

    /// A sequence of all the navigation events that occur throughout the webpage, including both user navigation
    /// and programmatic navigation.
    ///
    /// A specific navigation is comprised of a sequential set of ``NavigationEvent``s; a new navigation begins when an
    /// event is ``NavigationEvent/startedProvisionalNavigation``.
    ///
    /// This property produces a new sequence each time it is called, and starts tracking events as soon as it is created.
    /// The sequence is indefinite, but may be terminated under several circumstances:
    ///
    /// * The owning ``WebPage``'s lifetime ends.
    /// * An error occurs during navigation, at which point the sequence will throw the error and terminate.
    /// * The ``Task`` enclosing iteration of the sequence is cancelled.
    ///
    /// To track a specific programmatic navigation, use the return value of one of the loading APIs.
    public var navigations: some AsyncSequence<NavigationEvent, any Error> {
        createIndefiniteNavigationSequence()
    }

    /// The URL for the current webpage.
    ///
    /// This property contains the URL for the webpage currently being presented. Use this URL in places
    /// where you reflect the webpage address in your app’s user interface. If the webpage has not loaded
    /// any content yet, this value will be `nil`.
    public var url: Foundation.URL? {
        backingProperty(\.url, backedBy: \.url)
    }

    /// The page title.
    public var title: Swift.String {
        backingProperty(\.title, backedBy: \.title) { backingValue in
            // The title property is annotated as optional in WKWebView, but is never actually `nil`.
            // swift-format-ignore: NeverForceUnwrap
            backingValue!
        }
    }

    /// An estimate of completion percentage of the current navigation.
    ///
    /// The value ranges from `0.0` to `1.0` based on the total number of bytes received, including the main
    /// document and all of its potential subresources. After navigation loading completes, the `estimatedProgress`
    /// value remains at `1.0` until a new navigation starts, at which point the `estimatedProgress` value resets
    /// to `0.0`.
    public var estimatedProgress: Double {
        backingProperty(\.estimatedProgress, backedBy: \.estimatedProgress)
    }

    /// Indicates whether the webpage is currently loading content.
    ///
    /// - Returns: `true` if the page is still loading content, otherwise, `false`.
    public var isLoading: Bool {
        backingProperty(\.isLoading, backedBy: \.isLoading)
    }

    /// The trust management object you use to evaluate trust for the current webpage.
    ///
    /// Use the object in this property to validate the webpage’s certificate and associated credentials.
    /// See <doc://com.apple.documentation/documentation/security/evaluating-a-trust-and-parsing-the-result>
    /// for more details on how to use the trust.
    public var serverTrust: SecTrust? {
        backingProperty(\.serverTrust, backedBy: \.serverTrust)
    }

    /// The trust management object for the 2-QWAC of the currently committed navigation.
    ///
    /// A 2-QWAC binds a qualified website authentication certificate to the TLS certificate the webpage was
    /// served with. Since a separate fetch is needed to get the 2-QWAC data, this value becomes available
    /// after ``serverTrust``, and only if the server has a valid 2-QWAC.
    public var qualifiedServerTrust: SecTrust? {
        backingProperty(\.qualifiedServerTrust, backedBy: \.qualifiedServerTrust)
    }

    /// Indicates whether the webpage loaded all resources on the page through securely encrypted connections.
    public var hasOnlySecureContent: Bool {
        backingProperty(\.hasOnlySecureContent, backedBy: \.hasOnlySecureContent)
    }

    /// Indicates whether Writing Tools is active for the page.
    public var isWritingToolsActive: Bool {
        backingProperty(\.isWritingToolsActive, backedBy: \.isWritingToolsActive)
    }

    /// Indicates whether Screen Time blocking has occurred.
    @available(visionOS, unavailable)
    public var isBlockedByScreenTime: Bool {
        backingProperty(\.isBlockedByScreenTime, backedBy: \.isBlockedByScreenTime)
    }

    /// The fullscreen state the page is currently in.
    public var fullscreenState: WebPage.FullscreenState {
        backingProperty(\.fullscreenState, backedBy: \.fullscreenState) { backingValue in
            WebPage.FullscreenState(backingValue)
        }
    }

    /// Indicates whether the webpage is using the camera to capture images or video.
    public var cameraCaptureState: WKMediaCaptureState {
        backingProperty(\.cameraCaptureState, backedBy: \.cameraCaptureState)
    }

    /// Indicates whether the webpage is using the microphone to capture audio.
    public var microphoneCaptureState: WKMediaCaptureState {
        backingProperty(\.microphoneCaptureState, backedBy: \.microphoneCaptureState)
    }

    /// The media type for the contents of the webpage.
    ///
    /// When the value of this property is `nil`, the webpage derives the current media type from the CSS
    /// media property of its content. If you assign a value other than `nil` to this property, the webpage
    /// uses the value you provide instead.
    ///
    /// For example, you can use this property to configure a page for viewing as a print preview by setting
    /// it to ``WebPage/CSSMediaType/print``.
    ///
    /// The default value of this property is `nil`.
    public var mediaType: WebPage.CSSMediaType? {
        get { backingWebView.mediaType.map(CSSMediaType.init(rawValue:)) }
        set { backingWebView.mediaType = newValue?.rawValue }
    }

    /// The custom user agent string.
    ///
    /// Use this property to specify a custom user agent string for the webpage.
    ///
    /// The default value of this property is `nil`.
    public var customUserAgent: Swift.String? {
        get { backingWebView.customUserAgent }
        set { backingWebView.customUserAgent = newValue }
    }

    /// Indicates whether you can inspect the page with Safari Web Inspector.
    ///
    /// Set to `true` at any point in the page's lifetime to allow Safari Web Inspector access to inspect the view’s content.
    /// Then, select your view in Safari’s Develop menu for either your computer or an attached device to inspect it.
    ///
    /// If you set this value to false during inspection, the system immediately closes Safari Web Inspector and does not
    /// provide any further information about the web content.
    ///
    /// The default value of this property is `false`.
    public var isInspectable: Bool {
        get { backingWebView.isInspectable }
        set { backingWebView.isInspectable = newValue }
    }

    let backingUIDelegate: WKUIDelegateAdapter
    private let backingNavigationDelegate: WKNavigationDelegateAdapter

    @ObservationIgnored
    var observations = KeyValueObservations()

    // SPI for the cross-import overlay.
    // swift-format-ignore: AllPublicDeclarationsHaveDocumentation
    @ObservationIgnored
    @_spi(CrossImportOverlay)
    public var isBoundToWebView = false {
        didSet {
            backingWebView.frame = isBoundToWebView ? .zero : Self.defaultFrame
        }
    }

    // SPI for the cross-import overlay.
    // swift-format-ignore: AllPublicDeclarationsHaveDocumentation
    @ObservationIgnored
    @_spi(CrossImportOverlay)
    public lazy var backingWebView: WebPageWebView = {
        let webView = WebPageWebView(frame: Self.defaultFrame, configuration: WKWebViewConfiguration(configuration))
        webView.navigationDelegate = backingNavigationDelegate
        webView._historyDelegate = backingNavigationDelegate
        webView.uiDelegate = backingUIDelegate
        #if WTF_PLATFORM_MAC
        webView._usePlatformFindUI = false
        #endif
        return webView
    }()

    // SPI for the cross-import overlay.
    // swift-format-ignore: AllPublicDeclarationsHaveDocumentation
    @ObservationIgnored
    @_spi(CrossImportOverlay)
    public var attachmentLifecycleListeners = AttachmentLifecycleListeners()

    // MARK: Loading functions

    @ObservationIgnored
    private var scopedNavigations: [ObjectIdentifier: AsyncThrowingStream<NavigationEvent, any Error>.Continuation] = [:]

    @ObservationIgnored
    private var scopedStreams: [ObjectIdentifier: AsyncThrowingStream<NavigationEvent, any Error>] = [:]

    @ObservationIgnored
    private var indefiniteNavigations: [UUID: AsyncThrowingStream<NavigationEvent, any Error>.Continuation] = [:]

    @ObservationIgnored
    var editorStateSnapshotsContinuations: [UUID: AsyncStream<EditorStateSnapshot>.Continuation] = [:]

    /// Loads the web content that the specified URL references and navigates to that content.
    ///
    /// Use this method to load a page from a local or network-based URL. For example, you might use this method
    /// to navigate to a network-based webpage.
    ///
    /// - Parameter url: The URL to load. If this is `nil`, an error will be immediately thrown from the returned sequence.
    /// - Returns: An async sequence you use to track the loading progress of the navigation. If the `Task` enclosing the sequence is cancelled, the page will stop loading all resources.
    @discardableResult
    public func load(_ url: Foundation.URL?) -> some AsyncSequence<NavigationEvent, any Error> {
        guard let url else {
            return AsyncThrowingStream { continuation in
                continuation.finish(throwing: NavigationError.invalidURL)
            }
        }

        return toNavigationSequence { $0.load(url) }
    }

    /// Loads the web content that the specified URL request object references and navigates to that content.
    ///
    /// Use this method to load a page from a local or network-based URL. For example, you might use this method
    /// to navigate to a network-based webpage.
    ///
    /// Provide the source of this load request for app activity data by setting the attribution parameter on your request.
    ///
    /// - Parameter request: A URL request that specifies the resource to display.
    /// - Returns: An async sequence you use to track the loading progress of the navigation. If the `Task` enclosing the sequence is cancelled, the page will stop loading all resources.
    @discardableResult
    public func load(_ request: URLRequest) -> some AsyncSequence<NavigationEvent, any Error> {
        toNavigationSequence { $0.load(request) }
    }

    /// Loads the content of the specified data object and navigates to it.
    ///
    /// Use this method to navigate to a webpage that you loaded yourself and saved in a data object. For example,
    /// if you previously wrote HTML content to a data object, use this method to navigate to that content.
    ///
    /// - Parameters:
    ///   - data: The data to use as the contents of the webpage.
    ///   - mimeType: The MIME type of the information in the data parameter. This parameter must not contain an empty string.
    ///   - characterEncoding: The data's character encoding.
    ///   - baseURL: A URL that you use to resolve relative URLs within the document.
    /// - Returns: An async sequence you use to track the loading progress of the navigation. If the `Task` enclosing the sequence is cancelled, the page will stop loading all resources.
    @discardableResult
    public func load(
        _ data: Data,
        mimeType: Swift.String,
        characterEncoding: Swift.String.Encoding,
        baseURL: Foundation.URL
    ) -> some AsyncSequence<NavigationEvent, any Error> {
        let cfEncoding = CFStringConvertNSStringEncodingToEncoding(characterEncoding.rawValue)
        guard cfEncoding != kCFStringEncodingInvalidId else {
            preconditionFailure("\(characterEncoding) is not a valid character encoding")
        }

        guard let convertedEncoding = CFStringConvertEncodingToIANACharSetName(cfEncoding) as? String else {
            preconditionFailure("\(characterEncoding) is not a valid character encoding")
        }

        return toNavigationSequence {
            $0.load(data, mimeType: mimeType, characterEncodingName: convertedEncoding, baseURL: baseURL)
        }
    }

    /// Loads the contents of the specified HTML string and navigates to it.
    ///
    /// Use this method to navigate to a webpage that you loaded or created yourself. For example, you might use
    /// this method to load HTML content that your app generates programmatically.
    ///
    /// This method sets the source of this load request for app activity data to NSURLRequest.Attribution.developer.
    ///
    /// - Parameters:
    ///   - html: The string to use as the contents of the webpage.
    ///   - baseURL: The base URL to use when the system resolves relative URLs within the HTML string. By default, this is `about:blank`.
    /// - Returns: An async sequence you use to track the loading progress of the navigation. If the `Task` enclosing the sequence is cancelled, the page will stop loading all resources.
    // swift-format-ignore: NeverForceUnwrap
    // swift-format-ignore: AllPublicDeclarationsHaveDocumentation
    @discardableResult
    public func load(
        html: Swift.String,
        baseURL: Foundation.URL = Foundation.URL(string: "about:blank")!
    ) -> some AsyncSequence<NavigationEvent, any Error> {
        toNavigationSequence {
            $0.loadHTMLString(html, baseURL: baseURL)
        }
    }

    /// Loads the web content from the data you provide as if the data were the response to the request.
    ///
    /// - Parameters:
    ///   - request: A URL request that specifies the base URL and other loading details the system uses to interpret the data you provide.
    ///   - response: A response the system uses to interpret the data you provide.
    ///   - responseData: The data to use as the contents of the webpage.
    /// - Returns: An async sequence you use to track the loading progress of the navigation. If the `Task` enclosing the sequence is cancelled, the page will stop loading all resources.
    @discardableResult
    public func load(
        simulatedRequest request: URLRequest,
        response: URLResponse,
        responseData: Data
    ) -> some AsyncSequence<NavigationEvent, any Error> {
        toNavigationSequence {
            // `WKWebView` annotates this method as returning non-nil, but it may return nil.
            $0.loadSimulatedRequest(request, response: response, responseData: responseData) as WKNavigation?
        }
    }

    /// Loads the web content from the HTML you provide as if the HTML were the response to the request.
    ///
    /// - Parameters:
    ///   - request: A URL request that specifies the base URL and other loading details the system uses to interpret the HTML you provide.
    ///   - htmlString: The HTML code you provide in a string to use as the contents of the webpage.
    /// - Returns: An async sequence you use to track the loading progress of the navigation. If the `Task` enclosing the sequence is cancelled, the page will stop loading all resources.
    @discardableResult
    public func load(
        simulatedRequest request: URLRequest,
        responseHTML htmlString: Swift.String
    ) -> some AsyncSequence<NavigationEvent, any Error> {
        toNavigationSequence {
            // `WKWebView` annotates this method as returning non-nil, but it may return nil.
            $0.loadSimulatedRequest(request, responseHTML: htmlString) as WKNavigation?
        }
    }

    /// Navigates to an item from the back-forward list and sets it as the current item.
    ///
    /// - Parameter item: The item to navigate to. The item must be in the webpage's back-forward list.
    /// - Returns: An async sequence you use to track the loading progress of the navigation. If the `Task` enclosing the sequence is cancelled, the page will stop loading all resources.
    @discardableResult
    public func load(_ item: BackForwardList.Item) -> some AsyncSequence<NavigationEvent, any Error> {
        toNavigationSequence {
            $0.go(to: item.wrapped)
        }
    }

    /// Reloads the current webpage.
    ///
    /// - Parameter fromOrigin: If `true`, end-to-end revalidation of the content using cache-validating conditionals
    /// is performed, if possible.
    /// - Returns: An async sequence you use to track the loading progress of the navigation. If the `Task` enclosing the sequence is cancelled, the page will stop loading all resources.
    @discardableResult
    public func reload(fromOrigin: Bool = false) -> some AsyncSequence<NavigationEvent, any Error> {
        toNavigationSequence {
            fromOrigin ? $0.reloadFromOrigin() : $0.reload()
        }
    }

    /// Stops loading all resources on the current page.
    public func stopLoading() {
        backingWebView.stopLoading()
    }

    // MARK: Utility functions

    /// Executes the specified string as an async JavaScript function.
    ///
    /// Don’t format the string in the functionBody parameter as a function-like callable object, as you would in pure
    /// JavaScript. Instead, put only the body of the function in the string. For example, the following string shows a valid function body that takes x, y, and z arguments and returns a result.
    ///
    /// ```javascript
    /// return x ? y : z;
    /// ```
    ///
    /// If your JavaScript code returns an object with a callable then property, WebKit calls that property on
    /// the resulting object and waits for its resolution. If resolution succeeds, WebKit returns the resulting
    /// object. If resolution fails, WebKit throws a `WKErrorJavaScriptAsyncFunctionResultRejected` error. If the
    /// garbage collector reclaims the object before resolution finishes, WebKit throws a `WKErrorJavaScriptAsyncFunctionResultUnreachable` error.
    ///
    /// Because this method calls your JavaScript code asynchronously, you can call `await` on objects with a
    /// `then` property inside your function body. The following code example illustrates this technique.
    ///
    /// ```javascript
    /// var p = new Promise(function (f) {
    ///   window.setTimeout("f(42)", 1000);
    /// });
    /// await p;
    /// return p;
    /// ```
    ///
    /// - Parameters:
    ///   - functionBody: The JavaScript string to use as the function body. This method treats the string as an anonymous
    ///   JavaScript function body and calls it with the named arguments in the `arguments` parameter.
    ///
    ///   - arguments: A dictionary of the arguments to pass to the function call. Each key in the dictionary corresponds
    ///   to the name of an argument in the `functionBody` string, and the value of that key is the value to use during
    ///   the evaluation of the code. Supported value types are `Numeric`, `String`, `Date`, and arrays, dictionaries,
    ///   and optional values of those types.
    ///
    ///   - frame: The frame in which to evaluate the JavaScript code. Specify `nil` to target the main frame. If this
    ///   frame is no longer valid when script evaluation begins, this function throws an error with the
    ///   `WKError.Code.javaScriptInvalidFrameTarget` code.
    ///
    ///   - contentWorld: The namespace in which to evaluate the JavaScript code. This parameter doesn't apply to changes
    ///   you make in the underlying web content, such as the document's DOM structure. Those changes remain visible to
    ///   all scripts, regardless of which content world you specify. For more information about content worlds, see `WKContentWorld`.
    ///
    /// - Returns: The result of the script evaluation. If your function body doesn't return an explicit value, `nil` is returned. If your function body explicitly returns `null`, then `NSNull` is returned.
    /// - Throws: An error if a problem occurred while evaluating the JavaScript.
    @discardableResult
    public func callJavaScript(
        _ functionBody: Swift.String,
        arguments: [Swift.String: Any] = [:],
        in frame: FrameInfo? = nil,
        contentWorld: WKContentWorld? = nil
    ) async throws -> sending Any? {
        let result = try await backingWebView.callAsyncJavaScript(
            functionBody,
            arguments: arguments,
            in: frame?.wrapped,
            contentWorld: contentWorld ?? .page
        )

        guard let result else {
            return nil
        }

        // Safe force-unwrap because all plist types are Sendable.
        // swift-format-ignore: NeverForceUnwrap
        return result as! any Sendable
    }

    // MARK: Media functions

    /// Pauses playback of all media in the web view.
    public func pauseAllMediaPlayback() async {
        await backingWebView.pauseAllMediaPlayback()
    }

    /// Determine the playback status of media in the page.
    /// - Returns: The current state of media playback within the page.
    public func mediaPlaybackState() async -> WKMediaPlaybackState {
        await backingWebView.requestMediaPlaybackState()
    }

    /// Changes whether the webpage is suspending playback of all media in the page.
    /// - Parameter suspended: Indicates whether the webpage should suspend media playback.
    public func setAllMediaPlaybackSuspended(_ suspended: Bool) async {
        await backingWebView.setAllMediaPlaybackSuspended(suspended)
    }

    /// Closes all media the webpage is presenting, including picture-in-picture video and fullscreen video.
    public func closeAllMediaPresentations() async {
        await backingWebView.closeAllMediaPresentations()
    }

    /// Changes whether the webpage is using the camera to capture images or video.
    /// - Parameter state: The new capture state the page should use.
    public func setCameraCaptureState(_ state: WKMediaCaptureState) async {
        await backingWebView.setCameraCaptureState(state)
    }

    /// Changes whether the webpage is using the microphone to capture audio.
    /// - Parameter state: The new capture state the page should use.
    public func setMicrophoneCaptureState(_ state: WKMediaCaptureState) async {
        await backingWebView.setMicrophoneCaptureState(state)
    }
}

// MARK: Helper functions

extension WebPage {
    struct KeyValueObservations: ~Copyable {
        var contents: [PartialKeyPath<WebPage>: NSKeyValueObservation] = [:]

        deinit {
            for (_, observation) in contents {
                observation.invalidate()
            }
        }
    }

    func didChangeBackForwardList() {
        // `backForwardList` reads through to the backing web view, so there is no stored value to update
        // here; the mutation exists solely to notify observers that the list has changed.
        withMutation(keyPath: \.backForwardList) {}
    }

    func addEditorStateUpdate(_ newEditorState: [AnyHashable: Any]) {
        let snapshot = EditorStateSnapshot(newEditorState)

        for continuation in editorStateSnapshotsContinuations.values {
            continuation.yield(snapshot)
        }
    }

    func addNavigationEvent(_ event: Result<NavigationEvent, any Error>, for cocoaNavigation: WKNavigation?) {
        if let cocoaNavigation {
            scopedNavigations[ObjectIdentifier(cocoaNavigation)]?.yield(with: event)

            if case .success(.finished) = event {
                scopedNavigations[ObjectIdentifier(cocoaNavigation)]?.finish()
            }
        } else {
            for continuation in scopedNavigations.values {
                continuation.yield(with: event)
            }
        }

        for continuation in indefiniteNavigations.values {
            continuation.yield(with: event)
        }
    }

    private func createIndefiniteNavigationSequence() -> some AsyncSequence<NavigationEvent, any Error> {
        let id = UUID()

        let (stream, continuation) = AsyncThrowingStream.makeStream(of: NavigationEvent.self, throwing: (any Error).self)
        continuation.onTermination = { [weak self] termination in
            guard let self else {
                return
            }
            Task { @MainActor in
                // `stopLoading` is intentionally not called here because the semantics of doing
                // so would not be well-defined in the case of multiple navigation sequences.
                indefiniteNavigations[id] = nil
            }
        }

        indefiniteNavigations[id] = continuation
        return stream
    }

    private func toNavigationSequence(_ load: (WKWebView) -> WKNavigation?) -> AsyncThrowingStream<NavigationEvent, any Error> {
        guard let id = load(backingWebView) else {
            return AsyncThrowingStream { continuation in
                continuation.finish(throwing: NavigationError.pageClosed)
            }
        }

        let (stream, continuation) = AsyncThrowingStream.makeStream(of: NavigationEvent.self, throwing: (any Error).self)
        continuation.onTermination = { [weak self] termination in
            guard let self else {
                return
            }
            Task { @MainActor in
                if case .cancelled = termination {
                    stopLoading()
                }
                scopedNavigations[ObjectIdentifier(id)] = nil
                scopedStreams[ObjectIdentifier(id)] = nil
            }
        }

        scopedNavigations[ObjectIdentifier(id)] = continuation
        scopedStreams[ObjectIdentifier(id)] = stream
        return stream
    }

    func createObservation<Value, BackingValue>(
        for keyPath: KeyPath<WebPage, Value>,
        backedBy backingKeyPath: KeyPath<WebPageWebView, BackingValue>
    ) -> NSKeyValueObservation {
        // The key path used within `createObservation` must be Sendable.
        // This is safe as long as it is not used for object subscripting and isn't created with captured subscript key paths.
        let boxed = UncheckedSendableKeyPathBox(keyPath: keyPath)

        return backingWebView.observe(backingKeyPath, options: [.prior, .old, .new]) { [_$observationRegistrar, unowned self] _, change in
            if change.isPrior {
                _$observationRegistrar.willSet(self, keyPath: boxed.keyPath)
            } else {
                _$observationRegistrar.didSet(self, keyPath: boxed.keyPath)
            }
        }
    }
}

extension WebPage.FullscreenState {
    init(_ wrapped: WKWebView.FullscreenState) {
        self =
            switch wrapped {
            case .enteringFullscreen: .enteringFullscreen
            case .exitingFullscreen: .exitingFullscreen
            case .inFullscreen: .inFullscreen
            case .notInFullscreen: .notInFullscreen
            @unknown default:
                fatalError()
            }
    }
}

@available(anyAppleOSAndDownlevels 26.0, *)
@_spi_available(watchOSAndOpenSourceTBA, *)
@_spi_available(tvOSAndOpenSourceTBA, *)
extension WebPage: nonisolated Observation.Observable {
}

#endif
'''

GUARD_APIARRAY = "#if ENABLE_BACK_FORWARD_LIST_SWIFT"
GUARD_MESSAGECHECK = "#if ENABLE_BACK_FORWARD_LIST_SWIFT || (ENABLE_IPC_TESTING_API && ENABLE_IPC_TESTING_SWIFT)"
GUARD_WEBPAGE = "#if ENABLE_SWIFTUI"

# The patch that carries the second class of failure, read from the repository rather than embedded:
# it is part of this deliverable, so the cases have to run against the text that ships. A case
# mutates this one to drop a name, remove the note or move the annotation.
PATCH_NAME = "ios16-swift-availability-at-16.1.patch"
PATCH_PATH = SCRIPTS.parent / "patches" / PATCH_NAME
PATCH_TEXT = PATCH_PATH.read_text(encoding="utf-8") if PATCH_PATH.is_file() else None
# The scoped variable a case edits, spelled the way the patch writes it: the bare name for the
# aggregate-line case, and the qualified assignment for the cases that read its value.
SCOPED_NAME = "WK_EXCLUDED_SWIFT_IN_FILE_NAMES_IPHONE_ONLY"
SCOPED_VALUE = f"{SCOPED_NAME}[sdk=iphone*]"
EXCLUDED_FILES = ("Shared/Model/WKStageModeOrbitSimulator.swift",
                  "UIProcess/API/Cocoa/WKWebsiteDataStore+SwiftOverlay.swift")
ANNOTATION = "@available(iOS 16.4, *)"
ANNOTATED_EXTENSION = "extension WebKit.WebPageProxy"

# WebPage.swift with an `#else` arm under the outer guard: the arm compiles once ENABLE_SWIFTUI is 0,
# so it is the code the exclusion has to drop, not code the exclusion covers. The line number is
# derived from the mutated text so a fixture edit cannot silently retarget the case.
WEBPAGE_WITH_ELSE_ARM = WEBPAGE.replace(
    "}\n\n#endif\n",
    "}\n\n#else\n\nextension WebPage: nonisolated Observation.Observable {\n}\n\n#endif\n", 1)
ELSE_ARM_LINE = [index for index, line in enumerate(WEBPAGE_WITH_ELSE_ARM.splitlines(), 1)
                 if line.strip() == "#else"][-1] + 2

TRACKED = {
    "Source/WebKit/Shared/API/APIArray.swift": APIARRAY,
    "Source/WebKit/Platform/IPC/MessageCheck.swift": MESSAGECHECK,
    "Source/WebKit/UIProcess/API/Swift/WebPage.swift": WEBPAGE,
}

# The two headers, reduced to the blocks that define the two macros. Each keeps the
# `#if !defined(...)` spelling of the tree, because that is what lets the command line win.
PLATFORM_ENABLE = """\
#if !defined(ENABLE_IPC_TESTING_API)
/* Enable IPC testing on all ASAN builds and debug builds. Enable it in GLib ports when assertions are enabled. */
#if ((ASAN_ENABLED || !defined(NDEBUG)) && PLATFORM(COCOA)) || (ASSERT_ENABLED && (PLATFORM(GTK) || PLATFORM(WPE)))
#define ENABLE_IPC_TESTING_API 1
#endif
#endif

#if !defined(ENABLE_IPC_TESTING_SWIFT) \\
    && (PLATFORM(MAC) && __MAC_OS_X_VERSION_MAX_ALLOWED >= 260500)
#define ENABLE_IPC_TESTING_SWIFT 1
#endif

#if !defined(ENABLE_BACK_FORWARD_LIST_SWIFT) \\
    && ((PLATFORM(MAC) && __MAC_OS_X_VERSION_MAX_ALLOWED >= 260500) \\
    || ((PLATFORM(IOS) || PLATFORM(MACCATALYST)) && __IPHONE_OS_VERSION_MAX_ALLOWED >= 270000) \\
    || (PLATFORM(VISION) && __VISION_OS_VERSION_MAX_ALLOWED >= 270000) \\
    || (PLATFORM(WATCHOS) && __WATCH_OS_VERSION_MAX_ALLOWED >= 270000) \\
    || (PLATFORM(APPLETV) && __TV_OS_VERSION_MAX_ALLOWED >= 270000))
#define ENABLE_BACK_FORWARD_LIST_SWIFT 1
#endif
"""

PLATFORM_ENABLE_COCOA = """\
#if !defined(ENABLE_SWIFTUI) \\
    && ((PLATFORM(MAC) && __MAC_OS_X_VERSION_MIN_REQUIRED >= 260000) \\
    || PLATFORM(IOS_FAMILY))
#define ENABLE_SWIFTUI 1
#endif
"""

# The Build step's argument list, cut to the lines this check reads. `$(inherited)` and the two
# zeroes are the construct the workflow has to carry.
SETTING = "GCC_PREPROCESSOR_DEFINITIONS='$(inherited) ENABLE_SWIFTUI=0 ENABLE_BACK_FORWARD_LIST_SWIFT=0'"

WORKFLOW = """\
      - name: Build
        run: |
          set -uo pipefail
          Tools/Scripts/build-webkit --ios-device --release --use-ccache \\
            WK_USE_CCACHE=YES \\
            ONLY_ACTIVE_ARCH=NO \\
            GCC_TREAT_WARNINGS_AS_ERRORS=NO \\
            ENABLE_WEBGPU_SWIFT= \\
            {setting} \\
            OTHER_CFLAGS='$(inherited) -Wno-error' \\
            WK_ROOTLESS_FRAMEWORKS=YES > build.log 2>&1 || status=$?
"""

failures: list[str] = []


def run(files: dict[str, str], workflow: str | None,
        headers: tuple[str, ...] = (PLATFORM_ENABLE_COCOA, PLATFORM_ENABLE),
        patch: str | None = PATCH_TEXT) -> BuildRun:
    """Run the checker over a tree written from `files`, and a workflow written from `workflow`.

    The repository holding patches/ is written the same way, so a case can drop or edit the patch
    without touching the checkout this suite runs in.
    """
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory) / "WebKit"
        for name, text in files.items():
            path = root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")
        (root / "Source").mkdir(parents=True, exist_ok=True)
        repository = Path(directory) / "repository"
        (repository / "patches").mkdir(parents=True, exist_ok=True)
        if patch is not None:
            (repository / "patches" / PATCH_NAME).write_text(patch, encoding="utf-8")
        arguments = [sys.executable, str(SCRIPT), "--source-root", str(root / "Source"),
                     "--repository", str(repository)]
        workflow_path = Path(directory) / "build-webkit.yml"
        workflow_path.write_text(workflow if workflow is not None else WORKFLOW.format(setting=SETTING),
                                 encoding="utf-8")
        arguments += ["--workflow", str(workflow_path)]
        header_paths = []
        for index, text in enumerate(headers):
            header = Path(directory) / f"PlatformEnable{index}.h"
            header.write_text(text, encoding="utf-8")
            header_paths += ["--platform-enable", str(header)]
        return BuildRun.run(arguments + header_paths)


def case(label: str, expected_status: int, expected: str | tuple[str, ...], **options) -> None:
    result = run(**options)
    combined = result.stdout + result.stderr
    if result.returncode != expected_status:
        failures.append(f"{label}: exit {result.returncode}, expected {expected_status}\n{combined}")
        return
    for fragment in (expected,) if isinstance(expected, str) else expected:
        if fragment not in combined:
            failures.append(f"{label}: {fragment!r} missing from output\n{combined}")
            return
    print(f"PASS {label}")


def case_fixtures_are_the_tree_files() -> None:
    """Each embedded fixture must still be the file the 626 build read."""
    for name, text in TRACKED.items():
        digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
        if digest != SHA256[name.rsplit("/", 1)[1]]:
            failures.append(
                f"{name} fixture is not the 626 file: sha256 {digest}, expected "
                f"{SHA256[name.rsplit('/', 1)[1]]} (a fixture that drifts stops proving its case)"
            )
            return
    print("PASS the three fixtures are the 626 files byte for byte")


def main() -> int:
    case_fixtures_are_the_tree_files()

    # The reference state: every flag present, every guard in place, and the patch wired.
    case("the 626 tree with both flags passes", 0,
         ("Result: PASS", "is guarded by #if ENABLE_SWIFTUI at line 24",
          "is guarded by #if ENABLE_BACK_FORWARD_LIST_SWIFT || "
          "(ENABLE_IPC_TESTING_API && ENABLE_IPC_TESTING_SWIFT) at line 26",
          f"patches/{PATCH_NAME} excludes 2 file(s) and annotates both WebPageProxy declarations "
          "of UIProcess/WebPageProxy.swift"),
         files=TRACKED, workflow=None)

    # The second class: the patch is the only thing that keeps the three files out of the 16.1 build,
    # because no macro governs them. Each arm of it is pinned on its own.
    case("a missing patch fails and names the two files it excludes", 1,
         (f"patches/{PATCH_NAME} is absent, so nothing excludes WKStageModeOrbitSimulator.swift or "
          "WKWebsiteDataStore+SwiftOverlay.swift",),
         files=TRACKED, workflow=None, patch=None)
    for dropped in ("Shared/Model/WKStageModeOrbitSimulator.swift",
                    "UIProcess/API/Cocoa/WKWebsiteDataStore+SwiftOverlay.swift"):
        case(f"a patch that drops {dropped.rsplit('/', 1)[1]} from the exclusion fails", 1,
             (f"leaves {dropped} out of the {SCOPED_VALUE} value",),
             files=TRACKED, workflow=None,
             patch=PATCH_TEXT.replace(" " + dropped, ""))
    case("a patch that puts a name after the assignment's semicolon fails", 1,
         ("leaves UIProcess/API/Cocoa/WKWebsiteDataStore+SwiftOverlay.swift out of the "
          f"{SCOPED_VALUE} value",),
         files=TRACKED, workflow=None,
         patch=PATCH_TEXT.replace(
             "UIProcess/API/Cocoa/WKWebsiteDataStore+SwiftOverlay.swift; //",
             "; UIProcess/API/Cocoa/WKWebsiteDataStore+SwiftOverlay.swift //"))
    # The two states the scoping exists to prevent, pinned on their own: the names on the line every
    # platform reads, and the names on a qualified line that the aggregate no longer names.
    unqualified_line = next(line for line in PATCH_TEXT.splitlines()
                            if line.startswith(" WK_EXCLUDED_SWIFT_IN_FILE_NAMES_ = "))
    appended = (unqualified_line[1:].rstrip()[:-1] + " " + " ".join(EXCLUDED_FILES) + ";")
    case("a patch that appends both names to the unqualified list fails", 1,
         ("also puts Shared/Model/WKStageModeOrbitSimulator.swift on the unqualified "
          "WK_EXCLUDED_SWIFT_IN_FILE_NAMES_ line",),
         files=TRACKED, workflow=None,
         patch=PATCH_TEXT.replace(
             unqualified_line + "\n", "-" + unqualified_line[1:] + "\n+" + appended + "\n", 1))
    case("a patch whose scoped line the aggregate does not reference fails", 1,
         (f"rewrites WK_EXCLUDED_SWIFT_IN_FILE_NAMES without naming $({SCOPED_NAME})",),
         files=TRACKED, workflow=None,
         patch=PATCH_TEXT.replace(f" $({SCOPED_NAME})", "", 1))
    case("a patch that drops the sdk=iphone* qualifier fails", 1,
         (f"carries no `{SCOPED_NAME}[sdk=iphone*] = ` line",),
         files=TRACKED, workflow=None,
         patch=PATCH_TEXT.replace(f"{SCOPED_NAME}[sdk=iphone*] = ", f"{SCOPED_NAME} = ", 1))
    case("a patch without the reason ENABLE_SWIFTUI=0 cannot reach the simulator file fails", 1,
         ("carries no comment saying WKStageModeOrbitSimulator.swift guards on canImport(SwiftUI)",),
         files=TRACKED, workflow=None,
         patch=PATCH_TEXT.replace("canImport(SwiftUI)", "the SwiftUI module"))
    case("a patch that annotates only one declaration fails", 1,
         (f"puts {ANNOTATION!r} in front of 1 declaration(s) whose type path starts "
          "WebKit.WebPageProxy",),
         files=TRACKED, workflow=None,
         patch=PATCH_TEXT.replace("+" + ANNOTATION + "\n", "", 1))

    # Direction one: the exclusion is missing while a file needs it.
    case("a workflow that omits the setting fails", 1,
         ("passes no GCC_PREPROCESSOR_DEFINITIONS",),
         files=TRACKED,
         workflow=WORKFLOW.format(setting="# no preprocessor definitions are passed"))
    case("a setting without ENABLE_SWIFTUI=0 fails and names it", 1,
         ("does not pass ENABLE_SWIFTUI=0",),
         files=TRACKED,
         workflow=WORKFLOW.format(setting=SETTING.replace(" ENABLE_SWIFTUI=0", "")))
    case("a setting without ENABLE_BACK_FORWARD_LIST_SWIFT=0 fails and names it", 1,
         ("does not pass ENABLE_BACK_FORWARD_LIST_SWIFT=0",),
         files=TRACKED,
         workflow=WORKFLOW.format(setting=SETTING.replace(" ENABLE_BACK_FORWARD_LIST_SWIFT=0", "")))
    case("a setting that drops $(inherited) fails", 1,
         ("which drops $(inherited)",),
         files=TRACKED,
         workflow=WORKFLOW.format(
             setting="GCC_PREPROCESSOR_DEFINITIONS='ENABLE_SWIFTUI=0 ENABLE_BACK_FORWARD_LIST_SWIFT=0'"))
    case("a setting whose zero is spelled without the 0 fails", 1,
         ("does not pass ENABLE_SWIFTUI=0",),
         files=TRACKED,
         workflow=WORKFLOW.format(setting=SETTING.replace("ENABLE_SWIFTUI=0", "ENABLE_SWIFTUI")))
    case("a file whose guard was removed fails", 1,
         ("Source/WebKit/UIProcess/API/Swift/WebPage.swift carries no #if naming ENABLE_SWIFTUI",),
         files={**TRACKED,
                "Source/WebKit/UIProcess/API/Swift/WebPage.swift":
                    WEBPAGE.replace(GUARD_WEBPAGE, "#if 1", 1)},
         workflow=None)
    case("a file whose guard names another macro fails", 1,
         ("MessageCheck.swift carries no #if naming ENABLE_BACK_FORWARD_LIST_SWIFT",),
         files={**TRACKED,
                "Source/WebKit/Platform/IPC/MessageCheck.swift":
                    MESSAGECHECK.replace(
                        GUARD_MESSAGECHECK,
                        "#if ENABLE_IPC_TESTING_API && ENABLE_IPC_TESTING_SWIFT", 1)},
         workflow=None)
    case("code moved above its guard fails", 1,
         ("WebPage.swift: line 24 is not in the #if ENABLE_SWIFTUI arm",),
         files={**TRACKED,
                "Source/WebKit/UIProcess/API/Swift/WebPage.swift":
                    WEBPAGE.replace(GUARD_WEBPAGE + "\n",
                                    "public import Observation\n" + GUARD_WEBPAGE + "\n", 1)},
         workflow=None)

    # A guard can name the macro and still be the arm that compiles once it is 0. Presence alone
    # would bless exactly the state the setting exists to prevent, so polarity is pinned here.
    case("a file whose guard is inverted fails", 1,
         ("APIArray.swift:24 opens the ENABLE_BACK_FORWARD_LIST_SWIFT guard as "
          "`#if !ENABLE_BACK_FORWARD_LIST_SWIFT`",),
         files={**TRACKED,
                "Source/WebKit/Shared/API/APIArray.swift":
                    APIARRAY.replace(GUARD_APIARRAY, "#if !ENABLE_BACK_FORWARD_LIST_SWIFT", 1)},
         workflow=None)
    case("a file whose guard is #ifndef fails", 1,
         ("WebPage.swift:24 opens the ENABLE_SWIFTUI guard as `#ifndef ENABLE_SWIFTUI`",),
         files={**TRACKED,
                "Source/WebKit/UIProcess/API/Swift/WebPage.swift":
                    WEBPAGE.replace(GUARD_WEBPAGE, "#ifndef ENABLE_SWIFTUI", 1)},
         workflow=None)
    case("code in an #else arm of the guard fails", 1,
         (f"WebPage.swift: line {ELSE_ARM_LINE} is not in the #if ENABLE_SWIFTUI arm",),
         files={**TRACKED,
                "Source/WebKit/UIProcess/API/Swift/WebPage.swift": WEBPAGE_WITH_ELSE_ARM},
         workflow=None)

    # Direction two: the exclusion is present but nothing in the tree needs it any more.
    case("a header that defines the macro unconditionally fails", 1,
         ("defines ENABLE_SWIFTUI outside every #if !defined(ENABLE_SWIFTUI)",),
         files=TRACKED, workflow=None,
         headers=("#define ENABLE_SWIFTUI 1\n", PLATFORM_ENABLE))
    case("a tree with none of the three files skips both flags", 0,
         ("SKIP:", "Result: PASS (skipped)"),
         files={}, workflow=None)
    # The skip covers the two macros only: a tree that holds none of the three files still needs the
    # patch, because the run fetches the tree after this step runs.
    case("a skipped tree with a missing patch still fails", 1,
         (f"patches/{PATCH_NAME} is absent",),
         files={}, workflow=None, patch=None)

    case_fixture_arg_errors()
    case_workflow_without_the_invocation()

    if failures:
        print(f"\n{len(failures)} failure(s):", file=sys.stderr)
        for failure in failures:
            print(f"- {failure}", file=sys.stderr)
        return 1
    print("\nall cases pass")
    return 0


def case_fixture_arg_errors() -> None:
    """A wrong path must not read as a pass, because the workflow always passes real ones."""
    for arguments, expected in (
        (["--workflow", "absent.yml", "--source-root", str(SCRIPTS)], "absent.yml does not exist"),
        (["--workflow", str(SCRIPT), "--source-root", "absent"], "absent does not exist"),
    ):
        result = BuildRun.run([sys.executable, str(SCRIPT), *arguments])
        combined = result.stdout + result.stderr
        if result.returncode != 1 or "FAIL:" not in combined or expected not in combined:
            failures.append(f"a missing input must fail naming it, exit {result.returncode}\n{combined}")
            return
    print("PASS a missing workflow or source root fails instead of skipping")


def case_workflow_without_the_invocation() -> None:
    """A workflow that no longer builds with --ios-device must be reported, not read as satisfied."""
    result = run(TRACKED, workflow="      - name: Build\n        run: |\n          echo nothing\n")
    combined = result.stdout + result.stderr
    if result.returncode != 1 or "calls no Tools/Scripts/build-webkit --ios-device" not in combined:
        failures.append(f"a workflow without the invocation must fail, exit {result.returncode}\n{combined}")
        return
    print("PASS a workflow without the --ios-device invocation fails")


if __name__ == "__main__":
    sys.exit(main())
