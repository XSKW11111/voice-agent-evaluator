import CryptoKit
import AppKit
import ApplicationServices
import AVFoundation
import CoreAudio
import ImageIO
import ScreenCaptureKit
import UniformTypeIdentifiers

private struct Blocked: LocalizedError {
    let errorDescription: String?
    init(_ message: String) { errorDescription = message }
}

private let dateFormat = Date.ISO8601FormatStyle(includingFractionalSeconds: true)
private let appBundle = "com.openai.chat"
private let chromeBundle = "com.google.Chrome"

private func stamp() -> [String: Any] {
    ["utc": Date().formatted(dateFormat), "monotonic_ns": DispatchTime.now().uptimeNanoseconds]
}

private func writeJSON(_ value: [String: Any], to url: URL) throws {
    try JSONSerialization.data(withJSONObject: value, options: [.prettyPrinted, .sortedKeys])
        .write(to: url, options: .atomic)
}

private func audioProperty(_ selector: AudioObjectPropertySelector,
                           _ scope: AudioObjectPropertyScope = kAudioObjectPropertyScopeGlobal) -> AudioObjectPropertyAddress {
    AudioObjectPropertyAddress(mSelector: selector, mScope: scope, mElement: kAudioObjectPropertyElementMain)
}

private let audioSystem = AudioObjectID(kAudioObjectSystemObject)

private func inputDevice() throws -> AudioDeviceID {
    var device = AudioDeviceID(0)
    var bytes = UInt32(MemoryLayout.size(ofValue: device))
    var property = audioProperty(kAudioHardwarePropertyDefaultInputDevice)
    guard AudioObjectGetPropertyData(audioSystem, &property, 0, nil, &bytes, &device) == noErr,
          device != 0 else { throw Blocked("Could not read the Mac's default audio input.") }
    return device
}

private func setInput(_ device: AudioDeviceID) throws {
    var device = device
    var property = audioProperty(kAudioHardwarePropertyDefaultInputDevice)
    guard AudioObjectSetPropertyData(audioSystem, &property, 0, nil,
                                     UInt32(MemoryLayout.size(ofValue: device)), &device) == noErr,
          try inputDevice() == device else { throw Blocked("Could not select the requested Mac audio input.") }
}

private func loopbackDevice() -> AudioDeviceID? {
    var property = audioProperty(kAudioHardwarePropertyDevices)
    var bytes: UInt32 = 0
    guard AudioObjectGetPropertyDataSize(audioSystem, &property, 0, nil, &bytes) == noErr else { return nil }
    var devices = Array(repeating: AudioDeviceID(0), count: Int(bytes) / MemoryLayout<AudioDeviceID>.size)
    guard !devices.isEmpty, devices.withUnsafeMutableBufferPointer({
        AudioObjectGetPropertyData(audioSystem, &property, 0, nil, &bytes, $0.baseAddress!)
    }) == noErr else { return nil }
    let candidates = devices.filter { device in
        var name: Unmanaged<CFString>?
        var size = UInt32(MemoryLayout.size(ofValue: name))
        var label = audioProperty(kAudioObjectPropertyName)
        guard AudioObjectGetPropertyData(device, &label, 0, nil, &size, &name) == noErr,
              let label = name?.takeRetainedValue() as String?,
              label.trimmingCharacters(in: .whitespacesAndNewlines).lowercased() == "blackhole 2ch" else { return false }
        return [kAudioDevicePropertyScopeInput, kAudioDevicePropertyScopeOutput].allSatisfy { scope in
            var stream = audioProperty(kAudioDevicePropertyStreams, scope)
            var streamBytes: UInt32 = 0
            return AudioObjectGetPropertyDataSize(device, &stream, 0, nil, &streamBytes) == noErr && streamBytes > 0
        }
    }
    return candidates.count == 1 ? candidates.first : nil
}

// A role read verifies cross-process AX access without reading window contents.
private func roleProbe(_ element: AXUIElement) -> (Bool, Int32) {
    var value: CFTypeRef?
    let error = AXUIElementCopyAttributeValue(element, kAXRoleAttribute as CFString, &value)
    return (error == .success && value as? String == kAXApplicationRole, error.rawValue)
}

@MainActor
private func permissions(request: Bool) async -> [String: Any] {
    let options = [kAXTrustedCheckOptionPrompt.takeUnretainedValue() as String: request] as CFDictionary
    let trusted = AXIsProcessTrustedWithOptions(options)
    let target = [appBundle, "com.openai.codex", chromeBundle].lazy.compactMap {
        NSRunningApplication.runningApplications(withBundleIdentifier: $0).first
    }.first
    var diagnostics: [String: Any] = ["trusted": trusted, "probe": "no_running_target"]
    var accessibility = trusted
    if let target = target {
        let element = AXUIElementCreateApplication(target.processIdentifier)
        AXUIElementSetMessagingTimeout(element, 1)
        let (readable, code) = roleProbe(element)
        diagnostics["probe"] = readable ? "application_role_verified" : "application_role_unavailable"
        diagnostics["target"] = target.bundleIdentifier
        diagnostics["ax_error"] = code
        accessibility = readable || (trusted && code != AXError.apiDisabled.rawValue)
    }
    if request { _ = CGRequestListenEventAccess() }
    let screen = request ? CGRequestScreenCaptureAccess() : CGPreflightScreenCaptureAccess()
    if request && AVCaptureDevice.authorizationStatus(for: .audio) == .notDetermined {
        _ = await AVCaptureDevice.requestAccess(for: .audio)
    }
    return ["posting": CGPreflightPostEventAccess(), "monitoring": CGPreflightListenEventAccess(),
            "accessibility": accessibility, "accessibility_diagnostics": diagnostics, "screen_recording": screen,
            "microphone": AVCaptureDevice.authorizationStatus(for: .audio) == .authorized,
            "loopback_device_id": loopbackDevice().map { $0 as Any } ?? NSNull()]
}

private func useAudioDevice(_ device: AudioDeviceID, on node: AVAudioIONode) throws {
    var selected = device
    guard let unit = node.audioUnit,
          AudioUnitSetProperty(unit, kAudioOutputUnitProperty_CurrentDevice, kAudioUnitScope_Global,
                               0, &selected, UInt32(MemoryLayout.size(ofValue: selected))) == noErr else {
        throw Blocked("The audio engine did not accept the BlackHole device.")
    }
}

private final class MicrophoneRecording {
    private var file: AVAudioFile?
    private(set) var start: [String: Any]?
    private(set) var error: Error?
    private let lock = NSLock()

    init(_ file: AVAudioFile) { self.file = file }

    func append(_ buffer: AVAudioPCMBuffer, at time: AVAudioTime) {
        lock.lock()
        defer { lock.unlock() }
        if start == nil {
            let clock = stamp()
            start = clock
            if time.isHostTimeValid {
                let sampleSeconds = AVAudioTime.seconds(forHostTime: time.hostTime)
                let callbackSeconds = Double(DispatchTime.now().uptimeNanoseconds) / 1_000_000_000
                start?["first_buffer_sample_utc"] = Date().addingTimeInterval(sampleSeconds - callbackSeconds)
                    .formatted(dateFormat)
            }
        }
        if error == nil {
            do { try file?.write(from: buffer) }
            catch { self.error = error }
        }
    }

    func finish() throws -> [String: Any] {
        lock.lock()
        defer { lock.unlock() }
        file = nil
        if let error { throw error }
        guard let start else { throw Blocked("No samples were recorded from BlackHole.") }
        return start
    }
}

private func receivedPlayback(_ completion: DispatchSemaphore, within seconds: TimeInterval) -> Bool {
    completion.wait(timeout: .now() + seconds) == .success
}

private func routeAudio(source: URL, monitor: URL) async throws -> [String: Any] {
    guard AVCaptureDevice.authorizationStatus(for: .audio) == .authorized else {
        throw Blocked("The helper needs Microphone permission.")
    }
    guard let device = loopbackDevice(), try inputDevice() == device else {
        throw Blocked("BlackHole 2ch is not the selected Mac input.")
    }
    let inputEngine = AVAudioEngine()
    let receiver = inputEngine.inputNode
    try useAudioDevice(device, on: receiver)
    let inputFormat = receiver.outputFormat(forBus: 0)
    guard inputFormat.sampleRate > 0, inputFormat.channelCount > 0 else {
        throw Blocked("BlackHole returned no recording format.")
    }
    let settings: [String: Any] = [AVFormatIDKey: kAudioFormatLinearPCM, AVSampleRateKey: inputFormat.sampleRate,
                                  AVNumberOfChannelsKey: inputFormat.channelCount, AVLinearPCMBitDepthKey: 16]
    let recording = MicrophoneRecording(try AVAudioFile(forWriting: monitor, settings: settings,
                                                        commonFormat: inputFormat.commonFormat,
                                                        interleaved: inputFormat.isInterleaved))
    receiver.installTap(onBus: 0, bufferSize: 1024, format: inputFormat) { buffer, time in
        recording.append(buffer, at: time)
    }
    defer { receiver.removeTap(onBus: 0); inputEngine.stop() }
    try inputEngine.start()

    let outputEngine = AVAudioEngine()
    try useAudioDevice(device, on: outputEngine.outputNode)
    let file = try AVAudioFile(forReading: source)
    let duration = Double(file.length) / file.processingFormat.sampleRate
    guard duration.isFinite, duration > 0, duration <= 30 else { throw Blocked("Unexpected case WAV duration.") }
    let player = AVAudioPlayerNode()
    outputEngine.attach(player)
    outputEngine.connect(player, to: outputEngine.mainMixerNode, format: file.processingFormat)
    defer { player.stop(); outputEngine.stop() }
    try outputEngine.start()
    try await Task.sleep(nanoseconds: 150_000_000)
    let played = DispatchSemaphore(value: 0)
    player.scheduleFile(file, at: nil, completionCallbackType: .dataPlayedBack) { _ in played.signal() }
    let delivery = stamp()
    player.play()
    guard receivedPlayback(played, within: duration + 3) else {
        throw Blocked("Playback to BlackHole did not complete.")
    }
    let ended = stamp()
    try await Task.sleep(nanoseconds: 180_000_000)
    inputEngine.stop()
    return ["device_id": device, "recording_started": try recording.finish(),
            "playback_requested": delivery, "playback_finished": ended,
            "input_sample_rate": inputFormat.sampleRate, "input_channels": inputFormat.channelCount]
}

private func ax(_ element: AXUIElement, _ key: String) -> CFTypeRef? {
    var result: CFTypeRef?
    return AXUIElementCopyAttributeValue(element, key as CFString, &result) == .success ? result : nil
}

private func axElement(_ element: AXUIElement, _ key: String) -> AXUIElement? {
    guard let object = ax(element, key), CFGetTypeID(object) == AXUIElementGetTypeID() else { return nil }
    return (object as! AXUIElement)
}

private func label(_ node: AXUIElement, _ key: String) -> String? { ax(node, key) as? String }

private struct Node {
    let element: AXUIElement
    let roles: [String]
    let role: String
    let names: [String]
}

private func walk(_ root: AXUIElement, skipWeb: Bool = false, limit: Int = 600) -> [Node] {
    var pending: [(AXUIElement, [String])] = [(root, [])]
    var visited = [Node]()
    let stop = DispatchTime.now().uptimeNanoseconds + 1_500_000_000
    while let (element, parents) = pending.popLast(), visited.count < limit,
          DispatchTime.now().uptimeNanoseconds < stop {
        let role = label(element, kAXRoleAttribute) ?? ""
        if skipWeb && role == "AXWebArea" { continue }
        let names = [kAXTitleAttribute, kAXDescriptionAttribute, kAXHelpAttribute,
                     kAXIdentifierAttribute, kAXPlaceholderValueAttribute].compactMap { label(element, $0) }
        visited.append(Node(element: element, roles: parents, role: role, names: names))
        if parents.count < (skipWeb ? 22 : 42), let children = ax(element, kAXChildrenAttribute) as? [AXUIElement] {
            pending.append(contentsOf: children.prefix(240).reversed().map { ($0, parents + [role]) })
        }
    }
    return visited
}

private func bounds(_ element: AXUIElement) -> CGRect? {
    guard let position = ax(element, kAXPositionAttribute), CFGetTypeID(position) == AXValueGetTypeID(),
          let size = ax(element, kAXSizeAttribute), CFGetTypeID(size) == AXValueGetTypeID() else { return nil }
    var point = CGPoint.zero
    var extent = CGSize.zero
    guard AXValueGetValue(position as! AXValue, .cgPoint, &point),
          AXValueGetValue(size as! AXValue, .cgSize, &extent), extent.width > 0, extent.height > 0 else { return nil }
    return CGRect(origin: point, size: extent)
}

private func rectangle(_ rect: CGRect) -> [String: CGFloat] {
    ["x": rect.minX, "y": rect.minY, "width": rect.width, "height": rect.height]
}

private func app(_ pid: pid_t, _ accepted: Set<String>) throws -> AXUIElement {
    guard let running = NSRunningApplication(processIdentifier: pid),
          let bundle = running.bundleIdentifier, accepted.contains(bundle), !running.isTerminated else {
        throw Blocked("The designated test application is unavailable.")
    }
    let element = AXUIElementCreateApplication(pid)
    AXUIElementSetMessagingTimeout(element, 1)
    let (readable, code) = roleProbe(element)
    guard readable else { throw Blocked("Cannot verify the designated app’s AX role (AXError \(code)).") }
    AXUIElementSetMessagingTimeout(element, 0.20)
    return element
}

// Opaque references bind a press to the observed pid, window and unchanged AX attributes.
private func fingerprint(_ record: [String: Any]) throws -> String {
    let bytes = try JSONSerialization.data(withJSONObject: record, options: [.sortedKeys])
    return Data(SHA256.hash(data: bytes)).base64EncodedString()
}

private func codex(_ pid: pid_t, press: [String]) throws -> [String: Any] {
    let application = try app(pid, [appBundle, "com.openai.codex"])
    guard let window = axElement(application, kAXFocusedWindowAttribute),
          let frame = bounds(window) else { throw Blocked("No focused Codex window was observed.") }
    let title = label(window, kAXTitleAttribute) ?? ""
    let windowRef = try fingerprint(["pid": pid, "title": title, "bounds": rectangle(frame),
                                     "identifier": label(window, kAXIdentifierAttribute) ?? ""])
    let nodes = walk(window, limit: 1800)
    func record(_ i: Int) throws -> [String: Any] {
        let node = nodes[i]
        var row: [String: Any] = ["role": node.role, "ancestry": node.roles, "labels": node.names,
                                  "index": i, "window": windowRef]
        if let rect = bounds(node.element) { row["bounds"] = rectangle(rect) }
        if [kAXTextAreaRole, kAXTextFieldRole, kAXStaticTextRole, kAXButtonRole,
            kAXPopUpButtonRole, kAXMenuButtonRole, kAXGroupRole].contains(node.role),
            label(node.element, kAXSubroleAttribute) != kAXSecureTextFieldSubrole {
            row["value"] = label(node.element, kAXValueAttribute)
        }
        row["ref"] = String(i) + "." + (try fingerprint(row))
        return row
    }
    if press.isEmpty {
        return ["version": 1, "window": windowRef, "bounds": rectangle(frame), "title": title,
                "nodes": try nodes.indices.map(record), "at": stamp()]
    }
    guard press.count == 4, press[0] == windowRef else { throw Blocked("Codex window changed.") }
    func resolve(_ ref: String) throws -> AXUIElement {
        guard let prefix = ref.split(separator: ".").first, let i = Int(prefix), nodes.indices.contains(i),
              try record(i)["ref"] as? String == ref else { throw Blocked("Codex control changed before press.") }
        return nodes[i].element
    }
    if press[1] != "-" { _ = try resolve(press[1]) }
    let button = try resolve(press[3])
    let editor = try resolve(press[2])
    guard let current = axElement(application, kAXFocusedWindowAttribute), CFEqual(window, current),
          [kAXTextAreaRole, kAXTextFieldRole].contains(label(editor, kAXRoleAttribute) ?? ""),
          label(button, kAXRoleAttribute) == kAXButtonRole,
          AXUIElementPerformAction(button, kAXPressAction as CFString) == .success else {
        throw Blocked("The verified Codex button could not be activated.")
    }
    return ["at": stamp()]
}

private struct ChromeWindow {
    let id: CGWindowID
    let frame: CGRect
    let above: [[String: Any]]
}

private func chromeWindow(_ pid: pid_t) throws -> ChromeWindow {
    guard let windows = CGWindowListCopyWindowInfo([.optionOnScreenOnly, .excludeDesktopElements],
                                                  kCGNullWindowID) as? [[String: Any]] else {
        throw Blocked("The Mac window inventory is unavailable.")
    }
    let matched = windows.indices.filter { i in
        windows[i][kCGWindowOwnerPID as String] as? pid_t == pid
            && windows[i][kCGWindowLayer as String] as? Int == 0
    }
    guard matched.count == 1, let index = matched.first,
          let id = windows[index][kCGWindowNumber as String] as? CGWindowID,
          let raw = windows[index][kCGWindowBounds as String] as? NSDictionary,
          let frame = CGRect(dictionaryRepresentation: raw) else {
        throw Blocked("Could not bind one on-screen window to the isolated Chrome process.")
    }
    return ChromeWindow(id: id, frame: frame, above: Array(windows.prefix(index)))
}

private func chrome(_ pid: pid_t, expectedWindow: CGWindowID?, imageURL: URL?) async throws -> [String: Any] {
    let started = stamp()
    let application = try app(pid, [chromeBundle])
    let target = try chromeWindow(pid)
    if let expectedWindow, target.id != expectedWindow { throw Blocked("The prepared Chrome window changed.") }
    guard let window = axElement(application, kAXFocusedWindowAttribute) ?? axElement(application, kAXMainWindowAttribute),
          let frame = bounds(window), abs(frame.minX - target.frame.minX) <= 2,
          abs(frame.minY - target.frame.minY) <= 2, abs(frame.width - target.frame.width) <= 2,
          abs(frame.height - target.frame.height) <= 2 else {
        throw Blocked("The native Chrome window could not be matched to its screenshot target.")
    }
    let nodes = walk(window, skipWeb: true)
    func fields() -> [[String: Any]] {
        let focused = axElement(application, kAXFocusedUIElementAttribute)
        return nodes.enumerated().compactMap { i, node in
            guard node.role == kAXTextFieldRole, let rect = bounds(node.element),
                  label(node.element, kAXSubroleAttribute) != kAXSecureTextFieldSubrole,
                  let value = label(node.element, kAXValueAttribute) else { return nil }
            let active: Any = focused.map { CFEqual($0, node.element) as Any } ?? NSNull()
            return ["index": i, "role": node.role, "ancestry": node.roles, "labels": node.names,
                    "value": value, "focused": active, "bounds": rectangle(rect)]
        }
    }
    var observed = fields()
    var outcome: [String: Any] = ["pid": pid, "window_id": target.id, "window_bounds": rectangle(target.frame),
        "fields": observed, "started_at": started, "accessibility_at": stamp()]
    guard let imageURL else { return outcome }
    outcome["native_accessibility_tree"] = nodes.map { node in
        ["role": node.role, "ancestry": node.roles, "labels": node.names] as [String: Any]
    }
    guard CGPreflightScreenCaptureAccess() else {
        outcome["image_unavailable"] = "screen_recording_permission"; return outcome
    }
    do {
        let windows = try await SCShareableContent.excludingDesktopWindows(true, onScreenWindowsOnly: true).windows
        guard let window = windows.first(where: { $0.windowID == target.id && $0.owningApplication?.processID == pid }) else {
            throw Blocked("Chrome window was not available to ScreenCaptureKit.")
        }
        let filter = SCContentFilter(desktopIndependentWindow: window)
        let options = SCStreamConfiguration()
        let scale = filter.pointPixelScale
        options.width = Int(window.frame.width * CGFloat(scale))
        options.height = Int(window.frame.height * CGFloat(scale))
        options.showsCursor = false
        options.ignoreShadowsSingleWindow = true
        options.includeChildWindows = false
        let screenAt = stamp()
        let image = try await SCScreenshotManager.captureImage(contentFilter: filter, configuration: options)
        let screenEnded = stamp()
        let confirmed = try chromeWindow(pid)
        guard confirmed.id == target.id, confirmed.frame == target.frame,
              NSArray(array: observed).isEqual(to: fields()) else {
            throw Blocked("Chrome changed between the accessibility observation and screenshot.")
        }
        guard let writer = CGImageDestinationCreateWithURL(imageURL as CFURL, UTType.png.identifier as CFString, 1, nil) else {
            throw Blocked("Could not create the Chrome PNG.")
        }
        CGImageDestinationAddImage(writer, image, nil)
        guard CGImageDestinationFinalize(writer) else { throw Blocked("Could not save the Chrome PNG.") }
        outcome["screenshot_start"] = screenAt
        outcome["screenshot_end"] = screenEnded
        outcome["screenshot_width"] = image.width
        outcome["screenshot_height"] = image.height
        for i in observed.indices {
            guard let index = observed[i]["index"] as? Int, let rect = bounds(nodes[index].element),
                  let original = observed[i]["bounds"] as? [String: CGFloat], rectangle(rect) == original else {
                throw Blocked("Chrome field moved during capture.")
            }
            let isOccluded = (target.above + confirmed.above).contains { info in
                if let alpha = info[kCGWindowAlpha as String] as? Double, alpha <= 0 { return false }
                guard let raw = info[kCGWindowBounds as String] as? NSDictionary,
                      let frame = CGRect(dictionaryRepresentation: raw) else { return true }
                return frame.intersects(rect)
            }
            let onDisplay = NSScreen.screens.contains { screen in
                guard let id = screen.deviceDescription[NSDeviceDescriptionKey("NSScreenNumber")] as? CGDirectDisplayID
                else { return false }
                return CGDisplayBounds(id).contains(rect)
            }
            observed[i]["visible_region"] = ["x": rect.minX - target.frame.minX, "y": rect.minY - target.frame.minY,
                                         "width": rect.width, "height": rect.height]
            observed[i]["address_bar_unobscured"] = !isOccluded && onDisplay
        }
        outcome["fields"] = observed
    } catch {
        outcome["image_unavailable"] = error.localizedDescription
    }
    return outcome
}

@main
private struct Helper {
    @MainActor static func main() async {
        _ = NSApplication.shared
        let args = Array(CommandLine.arguments.dropFirst())
        guard args.count >= 2 else { exit(64) }
        let destination = URL(fileURLWithPath: args[1])
        let action = args[0]
        do {
            let result: [String: Any]
            switch action {
            case "click", "monitor", "restore":
                runControls(args)
                return
            case "permissions", "request-permissions":
                result = await permissions(request: action == "request-permissions")
            case "select-input":
                let previous = try inputDevice()
                guard let device = loopbackDevice() else { throw Blocked("BlackHole 2ch is unavailable.") }
                try setInput(device)
                result = ["previous_device_id": previous, "device_id": device]
            case "restore-input":
                guard args.count == 4, let previous = AudioDeviceID(args[2]), let chosen = AudioDeviceID(args[3])
                else { throw Blocked("Invalid audio restoration arguments.") }
                if try inputDevice() == chosen { try setInput(previous) }
                result = ["current_device_id": try inputDevice()]
            case "deliver":
                guard args.count == 4 else { throw Blocked("Invalid audio delivery arguments.") }
                result = try await routeAudio(source: URL(fileURLWithPath: args[2]), monitor: URL(fileURLWithPath: args[3]))
            case "codex-snapshot", "codex-press":
                guard args.count == (action == "codex-press" ? 7 : 3), let pid = pid_t(args[2])
                else { throw Blocked("Invalid Codex scope.") }
                result = try codex(pid, press: Array(args.dropFirst(3)))
            case "chrome-state", "chrome-capture":
                guard (action == "chrome-state" ? args.count == 3 : args.count == 5), let pid = pid_t(args[2])
                else { throw Blocked("Invalid Chrome scope.") }
                result = try await chrome(pid, expectedWindow: args.count == 5 ? CGWindowID(args[3]) : nil,
                                         imageURL: args.count == 5 ? URL(fileURLWithPath: args[4]) : nil)
            default: throw Blocked("Unsupported helper action.")
            }
            try writeJSON(["ok": true, "observation": result], to: destination)
        } catch {
            try? writeJSON(["ok": false, "error": error.localizedDescription], to: destination)
            exit(1)
        }
    }
}
