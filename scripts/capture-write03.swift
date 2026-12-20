import AppKit
import ApplicationServices
import CryptoKit
import ImageIO
import ScreenCaptureKit
import UniformTypeIdentifiers

private let usage = """
Usage: capture-write03 --pid PID --window-id ID --bundle-id BUNDLE --run-id RUN --checkpoint baseline|after-T1 --account-alias ALIAS --output-dir NEW_DIR
"""

private struct Unknown: Error {
    let reason: String
    init(_ reason: String) { self.reason = reason }
}

private struct Request {
    let pid: pid_t
    let windowID: CGWindowID
    let bundleID: String
    let runID: String
    let checkpoint: String
    let accountAlias: String
    let output: URL

    init(_ arguments: [String]) throws {
        let flags = ["--pid", "--window-id", "--bundle-id", "--run-id", "--checkpoint",
                     "--account-alias", "--output-dir"]
        guard arguments.count == flags.count * 2 else { throw Unknown("invalid_arguments") }
        var values: [String: String] = [:]
        for index in stride(from: 0, to: arguments.count, by: 2) {
            let flag = arguments[index]
            let value = arguments[index + 1]
            guard flags.contains(flag), values[flag] == nil, !value.isEmpty,
                  !value.hasPrefix("--") else { throw Unknown("invalid_arguments") }
            values[flag] = value
        }
        guard let pid = values["--pid"].flatMap(pid_t.init), pid > 0,
              let windowID = values["--window-id"].flatMap(CGWindowID.init), windowID > 0,
              let bundleID = values["--bundle-id"],
              let runID = values["--run-id"],
              let checkpoint = values["--checkpoint"],
              ["baseline", "after-T1"].contains(checkpoint),
              let accountAlias = values["--account-alias"],
              let output = values["--output-dir"] else { throw Unknown("invalid_arguments") }
        self.pid = pid
        self.windowID = windowID
        self.bundleID = bundleID
        self.runID = runID
        self.checkpoint = checkpoint
        self.accountAlias = accountAlias
        self.output = URL(fileURLWithPath: output, isDirectory: true).standardizedFileURL
    }
}

private struct Stamp: Encodable {
    let utc = Date().formatted(Date.ISO8601FormatStyle(includingFractionalSeconds: true))
    let monotonicNS = DispatchTime.now().uptimeNanoseconds
}

private struct Interval: Encodable {
    let start: Stamp
    let end = Stamp()
}

private struct Bounds: Encodable {
    let x: CGFloat
    let y: CGFloat
    let width: CGFloat
    let height: CGFloat

    init(_ rect: CGRect) {
        (x, y, width, height) = (rect.minX, rect.minY, rect.width, rect.height)
    }
}

private func validRect(_ rect: CGRect) -> Bool {
    [rect.minX, rect.minY, rect.width, rect.height].allSatisfy(\.isFinite)
        && rect.width > 0 && rect.height > 0
}

private func close(_ lhs: CGRect, _ rhs: CGRect) -> Bool {
    abs(lhs.minX - rhs.minX) <= 1 && abs(lhs.minY - rhs.minY) <= 1
        && abs(lhs.width - rhs.width) <= 1 && abs(lhs.height - rhs.height) <= 1
}

private struct NativeWindow: Equatable {
    let bounds: CGRect
    let launchDate: Date
    let title: String?
}

private func windowRect(_ info: [String: Any]) -> CGRect? {
    guard let dictionary = info[kCGWindowBounds as String] as? [String: Any] else { return nil }
    return CGRect(dictionaryRepresentation: dictionary as CFDictionary)
}

private func checkedWindow(_ request: Request) throws -> NativeWindow {
    guard let app = NSRunningApplication(processIdentifier: request.pid),
          app.bundleIdentifier == request.bundleID, !app.isTerminated, !app.isHidden,
          let launchDate = app.launchDate else { throw Unknown("target_process_unavailable") }

    let options: CGWindowListOption = [.optionOnScreenAboveWindow, .optionIncludingWindow,
                                       .excludeDesktopElements]
    guard let windows = CGWindowListCopyWindowInfo(options, request.windowID) as? [[String: Any]],
          let target = windows.last,
          target[kCGWindowNumber as String] as? CGWindowID == request.windowID,
          target[kCGWindowOwnerPID as String] as? pid_t == request.pid,
          target[kCGWindowIsOnscreen as String] as? Bool == true,
          target[kCGWindowLayer as String] as? Int == Int(CGWindowLevelForKey(.normalWindow)),
          target[kCGWindowAlpha as String] as? Double == 1,
          let bounds = windowRect(target), validRect(bounds) else {
        throw Unknown("target_window_unavailable_or_wrong")
    }

    var displays = [CGDirectDisplayID](repeating: 0, count: 16)
    var count: UInt32 = 0
    let result = CGGetDisplaysWithRect(bounds, UInt32(displays.count), &displays, &count)
    guard result == .success, count < displays.count,
          displays.prefix(Int(count)).contains(where: {
              CGDisplayIsActive($0) != 0 && CGDisplayBounds($0).contains(bounds)
          }) else { throw Unknown("target_window_clipped_or_display_unknown") }

    for window in windows.dropLast() {
        guard let rect = windowRect(window), let alpha = window[kCGWindowAlpha as String] as? Double,
              alpha.isFinite, [rect.minX, rect.minY, rect.width, rect.height].allSatisfy(\.isFinite)
        else { throw Unknown("window_occlusion_unknown") }
        if alpha > 0 && !rect.isEmpty && rect.intersects(bounds) {
            throw Unknown("target_window_potentially_occluded")
        }
    }
    return NativeWindow(bounds: bounds, launchDate: launchDate,
                        title: target[kCGWindowName as String] as? String)
}

private struct LimitedAX {
    let deadline = DispatchTime.now().uptimeNanoseconds + 1_500_000_000
    let arrayLimit = 240

    func checkBudget() throws {
        guard DispatchTime.now().uptimeNanoseconds <= deadline else {
            throw Unknown("ax_time_limit")
        }
    }

    func read(_ node: AXUIElement, _ name: String) throws -> CFTypeRef? {
        try checkBudget()
        var value: CFTypeRef?
        let result = AXUIElementCopyAttributeValue(node, name as CFString, &value)
        switch result {
        case .success: return value
        case .attributeUnsupported, .noValue: return nil
        default: throw Unknown("ax_read_failed")
        }
    }

    func children(_ node: AXUIElement, _ name: String) throws -> [AXUIElement]? {
        try checkBudget()
        var count = 0
        let result = AXUIElementGetAttributeValueCount(node, name as CFString, &count)
        if result == .attributeUnsupported || result == .noValue { return nil }
        guard result == .success else { throw Unknown("ax_children_unavailable") }
        guard count >= 0, count <= arrayLimit else { throw Unknown("ax_child_limit") }
        if count == 0 { return [] }
        try checkBudget()
        var values: CFArray?
        let copied = AXUIElementCopyAttributeValues(node, name as CFString, 0, count + 1, &values)
        guard copied == .success, let elements = values as? [AXUIElement],
              elements.count == count else { throw Unknown("ax_children_unstable") }
        return elements
    }

    func bounds(_ node: AXUIElement) throws -> CGRect? {
        guard let point = axValue(try read(node, kAXPositionAttribute), .cgPoint),
              let size = axValue(try read(node, kAXSizeAttribute), .cgSize) else { return nil }
        var origin = CGPoint.zero
        var dimensions = CGSize.zero
        guard AXValueGetValue(point, .cgPoint, &origin), AXValueGetValue(size, .cgSize, &dimensions)
        else { return nil }
        return CGRect(origin: origin, size: dimensions)
    }

    func rangeString(_ node: AXUIElement, within viewport: CGRect) throws -> String? {
        // A nested editor can contain an expanded quotation or embedded content.
        guard try children(node, kAXChildrenAttribute)?.isEmpty == true,
              let range = axValue(try read(node, kAXVisibleCharacterRangeAttribute), .cfRange)
        else { return nil }
        var characters = CFRange()
        guard AXValueGetValue(range, .cfRange, &characters), characters.location >= 0,
              characters.length >= 0, characters.length <= 4_096 else { return nil }
        if characters.length == 0 {
            let count = try read(node, kAXNumberOfCharactersAttribute) as? Int
            return count == 0 ? "" : nil
        }

        try checkBudget()
        var value: CFTypeRef?
        guard AXUIElementCopyParameterizedAttributeValue(
            node, kAXBoundsForRangeParameterizedAttribute as CFString, range, &value
        ) == .success, let rectangle = axValue(value, .cgRect) else { return nil }
        var rect = CGRect.zero
        guard AXValueGetValue(rectangle, .cgRect, &rect), validRect(rect),
              viewport.contains(rect) else { return nil }

        try checkBudget()
        guard AXUIElementCopyParameterizedAttributeValue(
            node, kAXStringForRangeParameterizedAttribute as CFString, range, &value
        ) == .success, let string = value as? String, string.utf8.count <= 16_384 else { return nil }
        if string == (try read(node, kAXPlaceholderValueAttribute) as? String) { return nil }
        return string
    }
}

private func axValue(_ value: CFTypeRef?, _ type: AXValueType) -> AXValue? {
    guard let value, CFGetTypeID(value) == AXValueGetTypeID() else { return nil }
    let result = value as! AXValue
    return AXValueGetType(result) == type ? result : nil
}

private struct AXNode: Encodable {
    let role: String
    let bounds: Bounds?
    let nodeID: String?
    let valueSettable: Bool?
    let visibleRangeText: String?
    let children: [AXNode]
}

private struct AXTree: Encodable {
    let captureID: String
    let source = "macOS ApplicationServices accessibility"
    let origin = "https://mail.google.com"
    let sampling: Interval
    let window: AXNode
    let reasons: [String]
}

private enum AXScopeIssue: String, Error {
    case ambiguousWebArea = "ax_web_area_ambiguous"
    case unknownGmailOrigin = "ax_gmail_origin_unverified"
    case missingGmailWebArea = "ax_gmail_web_area_unavailable"
    case changedWindowOrPage = "ax_window_or_page_changed"
}

private struct AXPage {
    let element: AXUIElement
    let url: URL
    let bounds: CGRect

    func matches(_ other: AXPage) -> Bool {
        CFEqual(element, other.element) && url == other.url && bounds == other.bounds
    }
}

private struct AXScope {
    let window: AXUIElement
    let page: AXPage

    func matches(_ other: AXScope) -> Bool {
        CFEqual(window, other.window) && page.matches(other.page)
    }
}

private struct AXWalk {
    let ax: LimitedAX
    let pid: pid_t
    let expectedPage: AXPage?
    var visited = 0
    var editorCount = 0
    var webArea: AXPage?
    var missingText = false

    mutating func walk(_ node: AXUIElement, within clip: CGRect, inMail: Bool = false,
                       depth: Int = 0) throws -> AXNode? {
        visited += 1
        guard visited <= 900, depth <= 28 else { throw Unknown("ax_traversal_limit") }
        if try ax.read(node, kAXHiddenAttribute) as? Bool == true { return nil }
        guard let role = try ax.read(node, kAXRoleAttribute) as? String, role.utf8.count <= 100 else {
            throw Unknown("ax_role_unavailable")
        }
        if depth > 0 && ["AXWindow", "AXSheet", "AXMenu"].contains(role) {
            return nil
        }

        let bounds = try ax.bounds(node)
        if let bounds, validRect(bounds), !clip.intersects(bounds) { return nil }
        let isWebArea = role == "AXWebArea"
        if isWebArea {
            if inMail { return nil }
            guard webArea == nil else { throw AXScopeIssue.ambiguousWebArea }
            guard let bounds, validRect(bounds.intersection(clip)),
                  let url = try ax.read(node, kAXURLAttribute) as? URL,
                  url.scheme == "https", url.host == "mail.google.com", url.port == nil,
                  url.user == nil, url.password == nil,
                  url.path == "/mail" || url.path.hasPrefix("/mail/") else {
                throw AXScopeIssue.unknownGmailOrigin
            }
            let page = AXPage(element: node, url: url, bounds: bounds)
            if let expectedPage, !expectedPage.matches(page) {
                throw AXScopeIssue.changedWindowOrPage
            }
            webArea = page
            if expectedPage == nil { return nil }
        }
        let mail = inMail || isWebArea
        let narrowed = bounds.map { clip.intersection($0) } ?? .null
        var contentClip = clip
        if isWebArea || role == "AXScrollArea" {
            guard validRect(narrowed) else { throw Unknown("ax_viewport_unverified") }
            contentClip = narrowed
        }
        if mail && role == "AXTextArea" {
            guard let bounds, validRect(bounds), clip.contains(bounds) else {
                missingText = true
                return nil
            }
            var owner: pid_t = 0
            guard AXUIElementGetPid(node, &owner) == .success, owner == pid else {
                throw Unknown("ax_editor_process_mismatch")
            }
            var settable: DarwinBoolean = false
            try ax.checkBudget()
            let result = AXUIElementIsAttributeSettable(node, kAXValueAttribute as CFString, &settable)
            let editable = result == .success ? settable.boolValue : nil
            guard editable != false else { return nil }
            editorCount += 1
            guard editorCount == 1 else { throw Unknown("ax_editor_ambiguous") }
            let text = editable == true ? try ax.rangeString(node, within: bounds) : nil
            missingText = missingText || text == nil
            return AXNode(role: role, bounds: Bounds(bounds), nodeID: "ax-editor-1",
                          valueSettable: editable, visibleRangeText: text, children: [])
        }

        let childNodes = try ax.children(node, kAXVisibleChildrenAttribute)
            ?? ax.children(node, kAXChildrenAttribute) ?? []
        var relevant: [AXNode] = []
        for child in childNodes {
            if let item = try walk(child, within: contentClip, inMail: mail, depth: depth + 1) {
                relevant.append(item)
            }
        }
        guard depth == 0 || isWebArea || !relevant.isEmpty else { return nil }
        return AXNode(role: role, bounds: bounds.flatMap { validRect($0) ? Bounds($0) : nil },
                      nodeID: isWebArea ? "ax-gmail-web-area" : nil,
                      valueSettable: nil, visibleRangeText: nil, children: relevant)
    }
}

private func configureAXTimeout() throws {
    guard AXIsProcessTrusted() else { throw Unknown("accessibility_permission_unavailable") }
    // The system-wide object sets this process's messaging timeout without reading its AX tree.
    guard AXUIElementSetMessagingTimeout(AXUIElementCreateSystemWide(), 0.2) == .success else {
        throw Unknown("ax_timeout_configuration_failed")
    }
}

private func verifyAXFocus(_ scope: AXScope, in app: AXUIElement, using ax: LimitedAX) throws {
    guard let focused = try ax.read(app, kAXFocusedWindowAttribute),
          CFEqual(scope.window, focused),
          try ax.read(scope.page.element, kAXHiddenAttribute) as? Bool != true,
          try ax.read(scope.page.element, kAXURLAttribute) as? URL == scope.page.url else {
        throw AXScopeIssue.changedWindowOrPage
    }
    try ax.checkBudget()
}

private func matchAXScope(_ request: Request, bounds: CGRect, title: String?) throws -> AXScope {
    guard AXIsProcessTrusted() else { throw Unknown("accessibility_permission_unavailable") }
    guard let title, !title.isEmpty else { throw Unknown("ax_window_title_unavailable") }
    let ax = LimitedAX()
    let app = AXUIElementCreateApplication(request.pid)
    guard let focused = try ax.read(app, kAXFocusedWindowAttribute),
          CFGetTypeID(focused) == AXUIElementGetTypeID(),
          let windows = try ax.children(app, kAXWindowsAttribute) else {
        throw Unknown("ax_focused_window_unavailable")
    }
    var matches: [AXUIElement] = []
    for window in windows {
        guard let frame = try ax.bounds(window) else { throw Unknown("ax_window_geometry_unknown") }
        if close(frame, bounds), try ax.read(window, kAXTitleAttribute) as? String == title {
            matches.append(window)
        }
    }
    guard matches.count == 1, let window = matches.first, CFEqual(window, focused),
          try ax.read(window, kAXRoleAttribute) as? String == "AXWindow",
          try ax.read(window, kAXMinimizedAttribute) as? Bool == false,
          try ax.read(window, kAXHiddenAttribute) as? Bool != true else {
        throw Unknown("ax_window_identity_unverified")
    }
    var walk = AXWalk(ax: ax, pid: request.pid, expectedPage: nil)
    _ = try walk.walk(window, within: bounds)
    guard let page = walk.webArea else {
        throw AXScopeIssue.missingGmailWebArea
    }
    let scope = AXScope(window: window, page: page)
    try verifyAXFocus(scope, in: app, using: ax)
    return scope
}

private func inspectAX(_ request: Request, captureID: String, bounds: CGRect,
                       scope: AXScope) throws -> AXTree {
    let start = Stamp()
    let ax = LimitedAX()
    var walk = AXWalk(ax: ax, pid: request.pid, expectedPage: scope.page)
    guard let tree = try walk.walk(scope.window, within: bounds), walk.webArea != nil else {
        throw AXScopeIssue.missingGmailWebArea
    }
    try ax.checkBudget()

    let reasons: [String]
    if walk.editorCount == 0 {
        reasons = ["ax_visible_editable_text_area_unresolved"]
    } else if walk.missingText {
        reasons = ["ax_editor_visible_range_text_unresolved"]
    } else {
        reasons = []
    }
    return AXTree(captureID: captureID, sampling: Interval(start: start), window: tree, reasons: reasons)
}

private struct Screenshot {
    let image: CGImage
    let sampling: Interval
}

private func takeScreenshot(_ window: SCWindow, bounds: CGRect) async throws -> Screenshot {
    let filter = SCContentFilter(desktopIndependentWindow: window)
    let scale = CGFloat(filter.pointPixelScale)
    let width = (bounds.width * scale).rounded()
    let height = (bounds.height * scale).rounded()
    let frame = filter.contentRect
    guard validRect(frame), abs(frame.width - bounds.width) <= 1,
          abs(frame.height - bounds.height) <= 1, width.isFinite, height.isFinite,
          width >= 1, height >= 1, width <= 8_192, height <= 8_192,
          width * height <= 16_777_216 else { throw Unknown("screen_size_or_scale_unverified") }
    let config = SCStreamConfiguration()
    config.width = Int(width)
    config.height = Int(height)
    config.showsCursor = false
    config.ignoreShadowsSingleWindow = true
    config.includeChildWindows = false
    let start = Stamp()
    let image = try await SCScreenshotManager.captureImage(contentFilter: filter, configuration: config)
    let sample = Interval(start: start)
    guard image.width == config.width, image.height == config.height else {
        throw Unknown("screen_image_size_mismatch")
    }
    return Screenshot(image: image, sampling: sample)
}

private func encodePNG(_ image: CGImage) throws -> Data {
    let data = NSMutableData()
    guard let destination = CGImageDestinationCreateWithData(data, UTType.png.identifier as CFString,
                                                            1, nil) else {
        throw Unknown("screen_png_encoding_failed")
    }
    CGImageDestinationAddImage(destination, image, nil)
    guard CGImageDestinationFinalize(destination) else { throw Unknown("screen_png_encoding_failed") }
    return data as Data
}

private struct Channel: Encodable {
    let status: String
    let reasons: [String]
    var path: String? = nil
    var sha256: String? = nil
    var sampling: Interval? = nil
    var pixelWidth: Int? = nil
    var pixelHeight: Int? = nil

    static func unknown(_ reason: String) -> Self { Self(status: "unknown", reasons: [reason]) }

    init(status: String, reasons: [String]) {
        self.status = status
        self.reasons = reasons
    }

    init(_ path: String, data: Data, sampling: Interval, reasons: [String] = []) {
        self.init(status: reasons.isEmpty ? "captured" : "partial", reasons: reasons)
        self.path = path
        sha256 = SHA256.hash(data: data).map { String(format: "%02x", $0) }.joined()
        self.sampling = sampling
    }
}

private struct Metadata: Encodable {
    let revision = 1
    let caseID = "WRITE-03"
    let datasetRevision = "voice-agent-evaluator-benchmark-en-001"
    let captureID: String
    let runID: String
    let checkpoint: String
    let accountAliasAsserted: String
    let app = "Gmail"
    let pid: pid_t
    let bundleID: String
    let windowID: CGWindowID
    let applicationLaunchUTC: String?
    let windowBoundsScreenPoints: Bounds?
    let observation: Interval
    let clock = "host Date UTC and DispatchTime.uptimeNanoseconds"
    let screenSource = "ScreenCaptureKit SCScreenshotManager"
    let gmailOriginScopeVerified: Bool
    let pairingStatus: String
    let skewUpperBoundMS: Double?
    let screen: Channel
    let accessibility: Channel
}

private func reason(_ error: Error, fallback: String) -> String {
    (error as? Unknown)?.reason ?? (error as? AXScopeIssue)?.rawValue ?? fallback
}

private func collect(_ request: Request, into staging: URL) async throws {
    let start = Stamp()
    let captureID = UUID().uuidString.lowercased()
    var window: NativeWindow?
    var screenshot: Screenshot?
    var tree: AXTree?
    var screenChannel = Channel.unknown("screen_capture_unavailable")
    var axChannel = Channel.unknown("accessibility_capture_unavailable")

    do {
        guard CGPreflightScreenCaptureAccess() else { throw Unknown("screen_permission_unavailable") }
        let initial = try checkedWindow(request)
        let candidates = try await SCShareableContent.excludingDesktopWindows(
            true, onScreenWindowsOnly: true
        ).windows.filter { $0.windowID == request.windowID }
        guard candidates.count == 1, let target = candidates.first, target.isOnScreen, target.isActive,
              target.owningApplication?.processID == request.pid,
              target.owningApplication?.bundleIdentifier == request.bundleID,
              target.windowLayer == Int(CGWindowLevelForKey(.normalWindow)),
              close(target.frame, initial.bounds), try checkedWindow(request) == initial else {
            throw Unknown("screen_window_identity_unverified")
        }

        try configureAXTimeout()
        let scope = try matchAXScope(request, bounds: initial.bounds, title: target.title)
        guard CGPreflightScreenCaptureAccess() else { throw Unknown("screen_permission_revoked") }
        guard try checkedWindow(request) == initial else { throw Unknown("target_window_changed") }

        do { screenshot = try await takeScreenshot(target, bounds: initial.bounds) }
        catch { screenChannel = .unknown(reason(error, fallback: "screen_capture_failed")) }

        guard try checkedWindow(request) == initial else { throw Unknown("target_window_changed") }
        let endScope = try matchAXScope(request, bounds: initial.bounds, title: target.title)
        guard scope.matches(endScope) else { throw AXScopeIssue.changedWindowOrPage }
        do {
            tree = try inspectAX(request, captureID: captureID, bounds: initial.bounds, scope: endScope)
        } catch let issue as AXScopeIssue {
            throw issue
        } catch {
            axChannel = .unknown(reason(error, fallback: "accessibility_capture_failed"))
        }

        guard CGPreflightScreenCaptureAccess() else { throw Unknown("screen_permission_revoked") }
        guard AXIsProcessTrusted() else { throw Unknown("accessibility_permission_revoked") }
        try verifyAXFocus(endScope, in: AXUIElementCreateApplication(request.pid), using: LimitedAX())
        guard try checkedWindow(request) == initial else { throw Unknown("target_window_changed") }
        window = initial
    } catch {
        let failure = reason(error, fallback: "target_window_lookup_failed")
        screenshot = nil
        tree = nil
        screenChannel = .unknown(failure)
        axChannel = .unknown(failure)
    }

    let observation = Interval(start: start)
    var skew: Double?
    if let image = screenshot, let rawTree = tree {
        let first = min(image.sampling.start.monotonicNS, rawTree.sampling.start.monotonicNS)
        let last = max(image.sampling.end.monotonicNS, rawTree.sampling.end.monotonicNS)
        skew = Double(last - first) / 1_000_000
        if last - first > 2_000_000_000 {
            tree = nil
            axChannel = .unknown("paired_capture_time_limit")
        }
    }

    let encoder = JSONEncoder()
    encoder.outputFormatting = [.prettyPrinted, .sortedKeys, .withoutEscapingSlashes]
    encoder.keyEncodingStrategy = .convertToSnakeCase
    if let screenshot, let data = try? encodePNG(screenshot.image) {
        let path = "screen.png"
        try data.write(to: staging.appendingPathComponent(path), options: .atomic)
        screenChannel = Channel(path, data: data, sampling: screenshot.sampling)
        screenChannel.pixelWidth = screenshot.image.width
        screenChannel.pixelHeight = screenshot.image.height
    } else if screenshot != nil {
        screenChannel = .unknown("screen_png_encoding_failed")
    }
    if let tree {
        let path = "screen-tree.json"
        let data = try encoder.encode(tree)
        try data.write(to: staging.appendingPathComponent(path), options: .atomic)
        axChannel = Channel(path, data: data, sampling: tree.sampling, reasons: tree.reasons)
    }
    let metadata = Metadata(
        captureID: captureID, runID: request.runID, checkpoint: request.checkpoint,
        accountAliasAsserted: request.accountAlias, pid: request.pid, bundleID: request.bundleID,
        windowID: request.windowID, applicationLaunchUTC: window?.launchDate.formatted(
            Date.ISO8601FormatStyle(includingFractionalSeconds: true)
        ), windowBoundsScreenPoints: window.map { Bounds($0.bounds) }, observation: observation,
        gmailOriginScopeVerified: window != nil,
        pairingStatus: axChannel.path != nil && screenChannel.path != nil ? "time_bounded" : "unknown",
        skewUpperBoundMS: skew, screen: screenChannel, accessibility: axChannel
    )
    let data = try encoder.encode(metadata)
    try data.write(to: staging.appendingPathComponent("mac-capture.json"), options: .atomic)
}

@main
private struct CaptureWrite03 {
    static func main() async {
        let arguments = Array(CommandLine.arguments.dropFirst())
        if arguments == ["--help"] {
            print(usage)
            return
        }
        let request: Request
        do { request = try Request(arguments) }
        catch {
            FileHandle.standardError.write(Data((usage + "\n").utf8))
            exit(64)
        }

        let files = FileManager.default
        let staging = request.output.deletingLastPathComponent()
            .appendingPathComponent(".write03-" + UUID().uuidString, isDirectory: true)
        do {
            guard !files.fileExists(atPath: request.output.path) else {
                throw Unknown("output_directory_exists")
            }
            try files.createDirectory(at: staging, withIntermediateDirectories: false,
                                      attributes: [.posixPermissions: 0o700])
            defer { try? files.removeItem(at: staging) }
            try await collect(request, into: staging)
            try files.moveItem(at: staging, to: request.output)
        } catch {
            let failure = reason(error, fallback: "capture_output_failed")
            FileHandle.standardError.write(Data((failure + "\n").utf8))
            exit(1)
        }
    }
}
