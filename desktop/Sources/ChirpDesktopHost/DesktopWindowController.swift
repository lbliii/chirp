import AppKit
import WebKit

/// A message from the currently committed main-frame document.
@MainActor
public struct DesktopNativeMessage {
    public let body: Any
    public let webView: WKWebView
    public let window: NSWindow
    public let sourceURL: URL
    fileprivate let current: () -> Bool

    /// Recheck after asynchronous work before applying its result to the document.
    public func isCurrent() -> Bool {
        current()
    }
}

/// Hosts one loopback web app in a window. The caller manages the application
/// lifecycle and retains this controller while the window is in use.
@MainActor
public final class DesktopWindowController: NSObject {
    private let launchURL: URL
    private let origin: LoopbackOrigin
    private let visible: Bool
    private let window: NSWindow
    private let webView: WKWebView
    private let onLoad: ((WKWebView) -> Void)?
    private let onError: ((Error) -> Void)?
    private let beforeClose: ((WKWebView, @escaping () -> Void) -> Void)?
    private let onWindowClosed: (() -> Void)?
    private let authorizeMicrophone: (@MainActor () async -> Bool)?
    private var hasOpened = false
    private var navigationGeneration: UInt64 = 0
    private var hasCommittedDocument = false
    private var shutdownStarted = false
    private var shutdownFinished = false
    private var shutdownTimeout: DispatchWorkItem?
    private var terminationCompletions: [() -> Void] = []
    private var closeRequested = false
    private var windowClosed = false
    private var messageRegistrations: [(name: String, world: WKContentWorld)] = []

    public var nativeWindow: NSWindow { window }
    public var browserView: WKWebView { webView }

    /// Accepts HTTP or HTTPS on the literal loopback addresses 127.0.0.1 and ::1.
    /// Set visible to false to load with the window kept offscreen.
    /// Supply authorizeMicrophone to decide trusted microphone requests in the host.
    public init(
        launchURL: URL,
        title: String,
        visible: Bool = true,
        onLoad: ((WKWebView) -> Void)? = nil,
        onError: ((Error) -> Void)? = nil,
        beforeClose: ((WKWebView, @escaping () -> Void) -> Void)? = nil,
        onWindowClosed: (() -> Void)? = nil,
        authorizeMicrophone: (@MainActor () async -> Bool)? = nil
    ) throws {
        guard let origin = LoopbackOrigin(launchURL) else {
            throw HostError.invalidLaunchURL
        }

        self.launchURL = launchURL
        self.origin = origin
        self.visible = visible
        self.onLoad = onLoad
        self.onError = onError
        self.beforeClose = beforeClose
        self.onWindowClosed = onWindowClosed
        self.authorizeMicrophone = authorizeMicrophone

        let configuration = WKWebViewConfiguration()
        configuration.websiteDataStore = .nonPersistent()
        configuration.defaultWebpagePreferences.allowsContentJavaScript = true
        webView = WKWebView(frame: .zero, configuration: configuration)

        window = NSWindow(
            contentRect: NSRect(x: 0, y: 0, width: 1_160, height: 780),
            styleMask: [.titled, .closable, .miniaturizable, .resizable],
            backing: .buffered,
            defer: !visible
        )
        super.init()

        window.title = title
        window.isReleasedWhenClosed = false
        window.contentView = webView
        window.delegate = self
        if visible {
            window.center()
        }
        webView.navigationDelegate = self
        webView.uiDelegate = self
        installExternalLinkHandler()
    }

    /// Loads the launch URL once and shows the window when configured to do so.
    public func open() {
        guard !shutdownStarted else { return }
        if visible {
            window.makeKeyAndOrderFront(nil)
        }
        if !hasOpened {
            hasOpened = true
            webView.load(URLRequest(url: launchURL))
        }
    }

    public func addUserScript(_ script: WKUserScript) {
        guard !shutdownStarted else { return }
        webView.configuration.userContentController.addUserScript(script)
    }

    public func addMessageHandler(
        name: String,
        contentWorld: WKContentWorld = .page,
        handler: @escaping (DesktopNativeMessage) -> Void
    ) {
        guard !shutdownStarted else { return }
        let controller = webView.configuration.userContentController
        if !messageRegistrations.contains(where: { $0.name == name && $0.world == contentWorld }) {
            messageRegistrations.append((name, contentWorld))
        } else {
            controller.removeScriptMessageHandler(forName: name, contentWorld: contentWorld)
        }
        let forwarder = NativeMessageForwarder { [weak self] message in
            guard let self, message.webView === webView,
                  let sourceURL = trustedDocumentURL(from: message.frameInfo) else { return }
            let generation = navigationGeneration
            handler(DesktopNativeMessage(body: message.body, webView: webView, window: window, sourceURL: sourceURL) {
                [weak self] in
                guard let self else { return false }
                return !shutdownStarted && hasCommittedDocument && navigationGeneration == generation
                    && normalizedDocumentURL(webView.url) == sourceURL
            })
        }
        controller.add(forwarder, contentWorld: contentWorld, name: name)
    }

    /// Follows the same close path as the titlebar close button.
    public func requestWindowClose() {
        window.performClose(nil)
    }

    /// Waits for the same bounded flush used to close the window.
    public func prepareForTermination(completion: @escaping () -> Void) {
        if shutdownFinished {
            DispatchQueue.main.async { completion() }
            return
        }
        terminationCompletions.append(completion)
        beginShutdown()
    }

    private func beginShutdown() {
        guard !shutdownStarted else { return }
        shutdownStarted = true
        invalidateDocument()

        let controller = webView.configuration.userContentController
        for (name, world) in messageRegistrations {
            controller.removeScriptMessageHandler(forName: name, contentWorld: world)
        }
        messageRegistrations.removeAll()

        guard let beforeClose else {
            // Return to AppKit before delivering the lifecycle callback.
            DispatchQueue.main.async { [weak self] in self?.finishShutdown() }
            return
        }
        let timeout = DispatchWorkItem { [weak self] in self?.finishShutdown() }
        shutdownTimeout = timeout
        DispatchQueue.main.asyncAfter(deadline: .now() + 1.5, execute: timeout)
        beforeClose(webView) { [weak self] in
            DispatchQueue.main.async { [weak self] in self?.finishShutdown() }
        }
    }

    private func finishShutdown() {
        guard !shutdownFinished else { return }
        shutdownFinished = true
        shutdownTimeout?.cancel()
        shutdownTimeout = nil

        let completions = terminationCompletions
        terminationCompletions.removeAll()
        if closeRequested && !windowClosed {
            window.close()
        }
        for completion in completions {
            completion()
        }
    }

    private func invalidateDocument() {
        navigationGeneration &+= 1
        hasCommittedDocument = false
    }

    private func normalizedDocumentURL(_ url: URL?) -> URL? {
        guard let url, origin.contains(url),
              var components = URLComponents(url: url, resolvingAgainstBaseURL: true) else { return nil }
        components.scheme = origin.scheme
        if components.port == (origin.scheme == "https" ? 443 : 80) {
            components.port = nil
        }
        if components.percentEncodedPath.isEmpty {
            components.percentEncodedPath = "/"
        }
        components.fragment = nil
        return components.url
    }

    private func matchesSecurityOrigin(_ source: WKSecurityOrigin) -> Bool {
        let scheme = source.protocol.lowercased()
        let host = source.host == "::1" ? "[::1]" : source.host
        let port = source.port == 0 ? (scheme == "https" ? 443 : 80) : source.port
        return scheme == origin.scheme && host == origin.host && port == origin.port
    }

    private func trustedDocumentURL(from frame: WKFrameInfo) -> URL? {
        guard !shutdownStarted, hasCommittedDocument, frame.isMainFrame, frame.webView === webView,
              matchesSecurityOrigin(frame.securityOrigin),
              let sourceURL = normalizedDocumentURL(frame.request.url),
              normalizedDocumentURL(webView.url) == sourceURL else { return nil }
        return sourceURL
    }

    private func installExternalLinkHandler() {
        let contentWorld = WKContentWorld.world(name: "ChirpDesktopExternalLinks")
        addMessageHandler(name: "openExternalLink", contentWorld: contentWorld) { [weak self] message in
            guard let self, let href = message.body as? String, let url = URL(string: href),
                  !origin.contains(url),
                  let components = URLComponents(url: url, resolvingAgainstBaseURL: true),
                  let scheme = components.scheme?.lowercased(), scheme == "http" || scheme == "https",
                  let host = components.host, !host.isEmpty,
                  components.user == nil, components.password == nil else { return }
            NSWorkspace.shared.open(url)
        }
        addUserScript(WKUserScript(source: Self.externalLinkScript, injectionTime: .atDocumentStart,
                                   forMainFrameOnly: true, in: contentWorld))
    }

    private static let externalLinkScript = """
        window.addEventListener('click', (event) => {
            if (!event.isTrusted || event.defaultPrevented || event.button !== 0) return;
            const link = event.composedPath().find((node) =>
                node instanceof HTMLAnchorElement || node instanceof HTMLAreaElement);
            if (!link?.hasAttribute('href') || link.hasAttribute('download')) return;
            const target = (link.target || document.querySelector('base[target]')?.target || '').toLowerCase();
            if (target && !['_self', '_parent', '_top', '_blank'].includes(target)) return;
            let url;
            try { url = new URL(link.href); } catch { return; }
            if (!['http:', 'https:'].includes(url.protocol) || url.origin === window.location.origin ||
                    url.username || url.password) return;
            event.preventDefault();
            window.webkit.messageHandlers.openExternalLink.postMessage(url.href);
        });
        """

    private func allowsSubframe(_ url: URL?) -> Bool {
        if url?.absoluteString == "about:blank" || url?.absoluteString == "about:srcdoc" {
            return true
        }
        let scheme = url?.scheme?.lowercased()
        return scheme == "http" || scheme == "https"
    }

    private func reportNavigationError(_ error: Error) {
        let navigationError = error as NSError
        if navigationError.domain != NSURLErrorDomain || navigationError.code != NSURLErrorCancelled {
            onError?(error)
        }
    }
}

extension DesktopWindowController: NSWindowDelegate {
    public func windowShouldClose(_ sender: NSWindow) -> Bool {
        guard sender === window else { return false }
        if shutdownFinished { return true }
        closeRequested = true
        beginShutdown()
        return false
    }

    public func windowWillClose(_ notification: Notification) {
        guard let closingWindow = notification.object as? NSWindow, closingWindow === window,
              !windowClosed else { return }
        windowClosed = true
        beginShutdown()
        onWindowClosed?()
    }
}

extension DesktopWindowController: WKUIDelegate {
    public func webView(
        _ webView: WKWebView,
        requestMediaCapturePermissionFor origin: WKSecurityOrigin,
        initiatedByFrame frame: WKFrameInfo,
        type: WKMediaCaptureType,
        decisionHandler: @escaping @MainActor @Sendable (WKPermissionDecision) -> Void
    ) {
        guard webView === self.webView, type == .microphone,
              matchesSecurityOrigin(origin), let sourceURL = trustedDocumentURL(from: frame) else {
            decisionHandler(.deny)
            return
        }
        guard let authorizeMicrophone else {
            decisionHandler(.prompt)
            return
        }

        let generation = navigationGeneration
        let isCurrent = { [weak self] in
            guard let self else { return false }
            return navigationGeneration == generation && matchesSecurityOrigin(origin)
                && trustedDocumentURL(from: frame) == sourceURL
        }
        Task { @MainActor in
            guard isCurrent(), await authorizeMicrophone(), isCurrent() else {
                decisionHandler(.deny)
                return
            }
            decisionHandler(.grant)
        }
    }
}

extension DesktopWindowController: WKNavigationDelegate {
    public func webView(
        _ webView: WKWebView,
        decidePolicyFor navigationAction: WKNavigationAction,
        decisionHandler: @escaping @MainActor @Sendable (WKNavigationActionPolicy) -> Void
    ) {
        guard
            webView === self.webView,
            !shutdownStarted,
            let url = navigationAction.request.url,
            !navigationAction.shouldPerformDownload
        else {
            decisionHandler(.cancel)
            return
        }

        if let frame = navigationAction.targetFrame {
            if !frame.isMainFrame {
                decisionHandler(allowsSubframe(url) ? .allow : .cancel)
                return
            }
            if origin.contains(url) {
                decisionHandler(.allow)
                return
            }
        }

        decisionHandler(.cancel)
    }

    public func webView(
        _ webView: WKWebView,
        decidePolicyFor navigationResponse: WKNavigationResponse,
        decisionHandler: @escaping @MainActor @Sendable (WKNavigationResponsePolicy) -> Void
    ) {
        guard webView === self.webView, !shutdownStarted else {
            decisionHandler(.cancel)
            return
        }
        if navigationResponse.isForMainFrame {
            guard origin.contains(navigationResponse.response.url),
                  navigationResponse.canShowMIMEType else {
                decisionHandler(.cancel)
                onError?(HostError.unsupportedMainDocument)
                return
            }
        } else if !allowsSubframe(navigationResponse.response.url) {
            decisionHandler(.cancel)
            return
        }
        decisionHandler(.allow)
    }

    public func webView(_ webView: WKWebView, didStartProvisionalNavigation navigation: WKNavigation!) {
        guard webView === self.webView else { return }
        invalidateDocument()
    }

    public func webView(_ webView: WKWebView, didCommit navigation: WKNavigation!) {
        guard webView === self.webView, !shutdownStarted else { return }
        hasCommittedDocument = origin.contains(webView.url)
    }

    public func webView(_ webView: WKWebView, didFinish navigation: WKNavigation!) {
        guard webView === self.webView, !shutdownStarted else { return }
        guard origin.contains(webView.url) else {
            onError?(HostError.unsupportedMainDocument)
            return
        }
        onLoad?(webView)
    }

    public func webView(
        _ webView: WKWebView,
        didFail navigation: WKNavigation!,
        withError error: Error
    ) {
        reportNavigationError(error)
    }

    public func webView(
        _ webView: WKWebView,
        didFailProvisionalNavigation navigation: WKNavigation!,
        withError error: Error
    ) {
        reportNavigationError(error)
    }

    public func webViewWebContentProcessDidTerminate(_ webView: WKWebView) {
        guard webView === self.webView else { return }
        invalidateDocument()
        onError?(HostError.webContentProcessTerminated)
    }
}

@MainActor
private final class NativeMessageForwarder: NSObject, WKScriptMessageHandler {
    private let receive: (WKScriptMessage) -> Void

    init(receive: @escaping (WKScriptMessage) -> Void) {
        self.receive = receive
    }

    func userContentController(_ userContentController: WKUserContentController, didReceive message: WKScriptMessage) {
        receive(message)
    }
}

private enum HostError: LocalizedError {
    case invalidLaunchURL
    case unsupportedMainDocument
    case webContentProcessTerminated

    var errorDescription: String? {
        switch self {
        case .invalidLaunchURL:
            return "The desktop launch URL must use HTTP or HTTPS on 127.0.0.1 or [::1], without credentials."
        case .unsupportedMainDocument:
            return "WebKit could not display a document from the configured loopback origin."
        case .webContentProcessTerminated:
            return "The WebKit content process terminated."
        }
    }
}
