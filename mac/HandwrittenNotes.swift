// The Mac app: a window around the Streamlit app.
//
// It starts the bundled Python server on a free port that only this computer can reach, shows it in a web view,
// and stops it again when you quit. All the real work stays in the Python code (app.py and friends).

import AppKit
import WebKit

let appName = "Handwritten Notes"

final class AppDelegate: NSObject, NSApplicationDelegate, NSWindowDelegate, WKNavigationDelegate, WKUIDelegate,
                         WKDownloadDelegate, WKScriptMessageHandler {
    private var window: NSWindow!
    private var webView: WKWebView!
    private let spinner = NSProgressIndicator()
    private let message = NSTextField(labelWithString: "Getting your handwriting ready...")
    private var server: Process?
    private var port = 0
    private var quitting = false
    private var unsavedText = false                 // text on screen that has not been downloaded as a PDF
    private var downloadTargets: [ObjectIdentifier: URL] = [:]

    private let dataFolder = FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask)[0]
        .appendingPathComponent(appName, isDirectory: true)
    private let logFile = FileManager.default.urls(for: .libraryDirectory, in: .userDomainMask)[0]
        .appendingPathComponent("Logs/\(appName).log")

    // MARK: Starting and stopping

    func applicationDidFinishLaunching(_ notification: Notification) {
        NSApp.appearance = NSAppearance(named: .aqua)       // one look for the app, also on a Mac in dark mode
        buildMenu()
        buildWindow()
        startServer()
        NSApp.activate(ignoringOtherApps: true)
    }

    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool { true }

    func applicationShouldHandleReopen(_ sender: NSApplication, hasVisibleWindows: Bool) -> Bool {
        window.makeKeyAndOrderFront(nil)
        return true
    }

    func windowShouldClose(_ sender: NSWindow) -> Bool {
        NSApp.terminate(nil)                        // closing the only window quits, after the same question
        return false
    }

    func applicationShouldTerminate(_ sender: NSApplication) -> NSApplication.TerminateReply {
        if unsavedText {
            let alert = NSAlert()
            alert.messageText = "Quit \(appName)?"
            alert.informativeText = "Text and pages you have not downloaded will be lost."
            alert.addButton(withTitle: "Quit")
            alert.addButton(withTitle: "Cancel")
            if alert.runModal() != .alertFirstButtonReturn { return .terminateCancel }
        }
        return .terminateNow
    }

    func applicationWillTerminate(_ notification: Notification) {
        quitting = true
        server?.terminate()
    }

    /// A port nothing else is using right now.
    private func freePort() -> Int {
        let handle = socket(AF_INET, SOCK_STREAM, 0)
        defer { close(handle) }
        var address = sockaddr_in()
        address.sin_family = sa_family_t(AF_INET)
        address.sin_addr.s_addr = inet_addr("127.0.0.1")
        var length = socklen_t(MemoryLayout<sockaddr_in>.size)
        withUnsafeMutablePointer(to: &address) { pointer in
            pointer.withMemoryRebound(to: sockaddr.self, capacity: 1) {
                _ = Darwin.bind(handle, $0, length)
                _ = getsockname(handle, $0, &length)
            }
        }
        return Int(UInt16(bigEndian: address.sin_port))
    }

    private func startServer() {
        showProgress()
        let resources = Bundle.main.resourceURL!
        let python = resources.appendingPathComponent("python")
        port = freePort()

        var environment = ProcessInfo.processInfo.environment.filter { !$0.key.hasPrefix("PYTHON") && !$0.key.hasPrefix("STREAMLIT") }
        environment["PYTHONHOME"] = python.path
        environment["PYTHONNOUSERSITE"] = "1"
        environment["PYTHONDONTWRITEBYTECODE"] = "1"    // never write inside the app
        environment["PYTHONUTF8"] = "1"
        environment["HANDWRITING_DATA_DIR"] = dataFolder.path

        let process = Process()
        process.executableURL = python.appendingPathComponent("bin/python3")
        process.arguments = [resources.appendingPathComponent("app/server.py").path, String(port)]
        process.currentDirectoryURL = resources.appendingPathComponent("app")
        process.environment = environment
        process.terminationHandler = { [weak self] ended in
            DispatchQueue.main.async { self?.serverStopped(ended) }
        }
        do {
            try FileManager.default.createDirectory(at: dataFolder, withIntermediateDirectories: true)
            try FileManager.default.createDirectory(at: logFile.deletingLastPathComponent(), withIntermediateDirectories: true)
            FileManager.default.createFile(atPath: logFile.path, contents: nil)
            let log = try FileHandle(forWritingTo: logFile)
            process.standardOutput = log
            process.standardError = log
            try process.run()
        } catch {
            return showFailure(error.localizedDescription)
        }
        server = process
        waitForServer(process, until: Date().addingTimeInterval(60))
    }

    private func waitForServer(_ process: Process, until deadline: Date) {
        guard process === server, process.isRunning else { return }
        var request = URLRequest(url: URL(string: "http://localhost:\(port)/_stcore/health")!)
        request.timeoutInterval = 2
        URLSession.shared.dataTask(with: request) { [weak self] _, response, _ in
            DispatchQueue.main.async {
                guard let self, process === self.server else { return }
                if (response as? HTTPURLResponse)?.statusCode == 200 {
                    self.webView.load(URLRequest(url: URL(string: "http://localhost:\(self.port)/")!))
                } else if Date() > deadline {
                    process.terminate()
                } else {
                    DispatchQueue.main.asyncAfter(deadline: .now() + 0.1) { self.waitForServer(process, until: deadline) }
                }
            }
        }.resume()
    }

    private func serverStopped(_ process: Process) {
        guard !quitting, process === server else { return }
        server = nil
        showFailure("The part of the app that does the work stopped unexpectedly.")
    }

    private func showFailure(_ reason: String) {
        let alert = NSAlert()
        alert.alertStyle = .warning
        alert.messageText = "\(appName) could not keep running"
        alert.informativeText = reason + "\n\nYour handwriting profiles are safe."
        alert.addButton(withTitle: "Try Again")
        alert.addButton(withTitle: "Show Log")
        alert.addButton(withTitle: "Quit")
        unsavedText = false
        switch alert.runModal() {
        case .alertFirstButtonReturn: startServer()
        case .alertSecondButtonReturn: NSWorkspace.shared.activateFileViewerSelecting([logFile]); NSApp.terminate(nil)
        default: NSApp.terminate(nil)
        }
    }

    // MARK: Window

    private func buildWindow() {
        let configuration = WKWebViewConfiguration()
        configuration.websiteDataStore = .nonPersistent()
        // Tells the app whether there is text on screen, so quitting can ask first.
        configuration.userContentController.addUserScript(WKUserScript(source: """
            let last = '';
            setInterval(() => {
              const box = document.querySelector('textarea');
              const text = box ? box.value : document.querySelector('.st-key-start') ? '' : last;   // the other screen keeps it
              if (text === last) return;
              last = text;
              window.webkit.messageHandlers.text.postMessage(last.trim() !== '');
            }, 700);
            """, injectionTime: .atDocumentEnd, forMainFrameOnly: true))
        configuration.userContentController.add(self, name: "text")

        webView = WKWebView(frame: .zero, configuration: configuration)
        webView.navigationDelegate = self
        webView.uiDelegate = self
        webView.isHidden = true
        webView.translatesAutoresizingMaskIntoConstraints = false

        spinner.style = .spinning
        message.textColor = .secondaryLabelColor
        // Stealth, from the app's own files. Never ask macOS for the icon here (applicationIconImage): on a new Mac with
        // an Intel chip the answer took more than 90 seconds, and the app stood still until it came.
        let mascot = NSImageView(image: NSImage(contentsOf: Bundle.main.resourceURL!.appendingPathComponent("app/icon.png")) ?? NSImage())
        mascot.setAccessibilityElement(false)
        NSLayoutConstraint.activate([mascot.widthAnchor.constraint(equalToConstant: 112), mascot.heightAnchor.constraint(equalToConstant: 112)])
        let waiting = NSStackView(views: [mascot, spinner, message])
        waiting.orientation = .vertical
        waiting.spacing = 14
        waiting.translatesAutoresizingMaskIntoConstraints = false

        let content = NSView()
        content.addSubview(waiting)
        content.addSubview(webView)
        NSLayoutConstraint.activate([
            waiting.centerXAnchor.constraint(equalTo: content.centerXAnchor),
            waiting.centerYAnchor.constraint(equalTo: content.centerYAnchor),
            webView.topAnchor.constraint(equalTo: content.topAnchor),
            webView.bottomAnchor.constraint(equalTo: content.bottomAnchor),
            webView.leadingAnchor.constraint(equalTo: content.leadingAnchor),
            webView.trailingAnchor.constraint(equalTo: content.trailingAnchor),
        ])

        window = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 1280, height: 860),
                          styleMask: [.titled, .closable, .miniaturizable, .resizable], backing: .buffered, defer: false)
        window.title = appName
        window.titlebarAppearsTransparent = true    // the title bar has the colour of the app's own bar (--canvas in style.css)
        window.backgroundColor = NSColor(srgbRed: 0xEF / 255, green: 0xE3 / 255, blue: 0xCF / 255, alpha: 1)
        window.contentView = content
        window.contentMinSize = NSSize(width: 480, height: 480)
        window.delegate = self
        window.isReleasedWhenClosed = false
        window.center()
        window.setFrameAutosaveName("Main")
        window.makeKeyAndOrderFront(nil)
    }

    private func showProgress() {
        webView.isHidden = true
        spinner.startAnimation(nil)
    }

    func webView(_ webView: WKWebView, didFinish navigation: WKNavigation!) {
        spinner.stopAnimation(nil)
        webView.isHidden = false
        window.makeFirstResponder(webView)
    }

    func webViewWebContentProcessDidTerminate(_ webView: WKWebView) { webView.reload() }

    func userContentController(_ controller: WKUserContentController, didReceive message: WKScriptMessage) {
        unsavedText = (message.body as? Bool) ?? false
    }

    // MARK: Links, uploads and downloads

    func webView(_ webView: WKWebView, decidePolicyFor action: WKNavigationAction,
                 decisionHandler: @escaping (WKNavigationActionPolicy) -> Void) {
        guard let url = action.request.url else { return decisionHandler(.cancel) }
        if action.shouldPerformDownload { return decisionHandler(.download) }
        if (url.host == "localhost" && url.port == port) || ["about", "blob", "data"].contains(url.scheme ?? "") {
            return decisionHandler(.allow)
        }
        if ["http", "https", "mailto"].contains(url.scheme ?? "") { NSWorkspace.shared.open(url) }   // the web belongs in a browser
        decisionHandler(.cancel)
    }

    func webView(_ webView: WKWebView, decidePolicyFor response: WKNavigationResponse,
                 decisionHandler: @escaping (WKNavigationResponsePolicy) -> Void) {
        let header = (response.response as? HTTPURLResponse)?.value(forHTTPHeaderField: "Content-Disposition") ?? ""
        decisionHandler(header.hasPrefix("attachment") || !response.canShowMIMEType ? .download : .allow)
    }

    func webView(_ webView: WKWebView, createWebViewWith configuration: WKWebViewConfiguration,
                 for action: WKNavigationAction, windowFeatures: WKWindowFeatures) -> WKWebView? {
        if let url = action.request.url, ["http", "https"].contains(url.scheme ?? ""), url.host != "localhost" { NSWorkspace.shared.open(url) }
        return nil
    }

    func webView(_ webView: WKWebView, runOpenPanelWith parameters: WKOpenPanelParameters, initiatedByFrame frame: WKFrameInfo,
                 completionHandler: @escaping ([URL]?) -> Void) {
        let panel = NSOpenPanel()
        panel.allowsMultipleSelection = parameters.allowsMultipleSelection
        panel.canChooseDirectories = false
        panel.beginSheetModal(for: window) { completionHandler($0 == .OK ? panel.urls : nil) }
    }

    func webView(_ webView: WKWebView, navigationAction: WKNavigationAction, didBecome download: WKDownload) { download.delegate = self }
    func webView(_ webView: WKWebView, navigationResponse: WKNavigationResponse, didBecome download: WKDownload) { download.delegate = self }

    func download(_ download: WKDownload, decideDestinationUsing response: URLResponse, suggestedFilename: String,
                  completionHandler: @escaping (URL?) -> Void) {
        let panel = NSSavePanel()
        panel.nameFieldStringValue = suggestedFilename
        panel.directoryURL = FileManager.default.urls(for: .downloadsDirectory, in: .userDomainMask).first
        panel.beginSheetModal(for: window) { [weak self] answer in
            guard answer == .OK, let chosen = panel.url else { return completionHandler(nil) }
            // Download next to the chosen name first: an existing file is only replaced once the new one is complete.
            let partial = chosen.deletingLastPathComponent().appendingPathComponent(".\(UUID().uuidString).download")
            self?.downloadTargets[ObjectIdentifier(download)] = chosen
            self?.partials[ObjectIdentifier(download)] = partial
            completionHandler(partial)
        }
    }

    private var partials: [ObjectIdentifier: URL] = [:]

    func downloadDidFinish(_ download: WKDownload) {
        let key = ObjectIdentifier(download)
        guard let chosen = downloadTargets.removeValue(forKey: key), let partial = partials.removeValue(forKey: key) else { return }
        do {
            if FileManager.default.fileExists(atPath: chosen.path) {
                _ = try FileManager.default.replaceItemAt(chosen, withItemAt: partial)
            } else {
                try FileManager.default.moveItem(at: partial, to: chosen)
            }
            if chosen.pathExtension.lowercased() == "pdf", chosen.lastPathComponent != "handwriting_template.pdf" { unsavedText = false }
            DistributedNotificationCenter.default().post(name: Notification.Name("com.apple.DownloadFileFinished"), object: chosen.path)
        } catch {
            try? FileManager.default.removeItem(at: partial)
            saveFailed(error)
        }
    }

    func download(_ download: WKDownload, didFailWithError error: Error, resumeData: Data?) {
        let key = ObjectIdentifier(download)
        let wasSaving = downloadTargets.removeValue(forKey: key) != nil
        if let partial = partials.removeValue(forKey: key) { try? FileManager.default.removeItem(at: partial) }
        if wasSaving { saveFailed(error) }          // pressing Cancel in the save panel also lands here; that is no error
    }

    private func saveFailed(_ error: Error) {
        let alert = NSAlert()
        alert.messageText = "The file could not be saved"
        alert.informativeText = error.localizedDescription
        alert.beginSheetModal(for: window)
    }

    // MARK: Menu

    /// Presses a button of the app itself, so the menu does exactly what a click does. Beeps if it is not there now.
    private func press(_ key: String) {
        let script = "(() => { const b = document.querySelector('.st-key-\(key) button'); if (!b || b.disabled) return false; b.click(); return true; })()"
        webView.evaluateJavaScript(script) { done, _ in if done as? Bool != true { NSSound.beep() } }
    }
    @objc private func savePDF() { press("download") }
    @objc private func newNotes() { press("new_notes") }
    @objc private func openDataFolder() { NSWorkspace.shared.open(dataFolder) }
    @objc private func zoomIn() { webView.pageZoom = min(webView.pageZoom + 0.1, 2) }
    @objc private func zoomOut() { webView.pageZoom = max(webView.pageZoom - 0.1, 0.6) }
    @objc private func actualSize() { webView.pageZoom = 1 }

    private func buildMenu() {
        let main = NSMenu()
        func add(_ title: String, _ items: [NSMenuItem]) -> NSMenu {
            let menu = NSMenu(title: title)
            items.forEach(menu.addItem)
            let holder = NSMenuItem()
            holder.submenu = menu
            main.addItem(holder)
            return menu
        }
        func item(_ title: String, _ action: Selector, _ key: String = "", _ extra: NSEvent.ModifierFlags = [], own: Bool = false) -> NSMenuItem {
            let entry = NSMenuItem(title: title, action: action, keyEquivalent: key)
            entry.keyEquivalentModifierMask = extra.union(.command)
            if own { entry.target = self }
            return entry
        }
        _ = add(appName, [
            item("About \(appName)", #selector(NSApplication.orderFrontStandardAboutPanel(_:))), .separator(),
            item("Hide \(appName)", #selector(NSApplication.hide(_:)), "h"),
            item("Hide Others", #selector(NSApplication.hideOtherApplications(_:)), "h", .option), .separator(),
            item("Quit \(appName)", #selector(NSApplication.terminate(_:)), "q")])
        _ = add("File", [
            item("New Notes", #selector(newNotes), "n", own: true),
            item("Save PDF...", #selector(savePDF), "s", own: true), .separator(),
            item("Show My Handwriting Files", #selector(openDataFolder), own: true), .separator(),
            item("Close", #selector(NSWindow.performClose(_:)), "w")])
        _ = add("Edit", [
            item("Undo", Selector(("undo:")), "z"), item("Redo", Selector(("redo:")), "z", .shift), .separator(),
            item("Cut", #selector(NSText.cut(_:)), "x"), item("Copy", #selector(NSText.copy(_:)), "c"),
            item("Paste", #selector(NSText.paste(_:)), "v"), item("Select All", #selector(NSText.selectAll(_:)), "a")])
        _ = add("View", [
            item("Actual Size", #selector(actualSize), "0", own: true), item("Zoom In", #selector(zoomIn), "=", own: true),
            item("Zoom Out", #selector(zoomOut), "-", own: true), .separator(),
            item("Enter Full Screen", #selector(NSWindow.toggleFullScreen(_:)), "f", .control)])
        NSApp.windowsMenu = add("Window", [
            item("Minimize", #selector(NSWindow.performMiniaturize(_:)), "m"), item("Zoom", #selector(NSWindow.performZoom(_:)))])
        NSApp.mainMenu = main
    }
}

let app = NSApplication.shared
let delegate = AppDelegate()
app.delegate = delegate
app.setActivationPolicy(.regular)
app.run()
