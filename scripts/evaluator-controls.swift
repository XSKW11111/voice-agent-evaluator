import AppKit
import CryptoKit

@MainActor func runControls(_ args: [String]) {
    guard args.count >= 2, let bundle = Bundle.main.resourceURL else { exit(1) }
    let root = Bundle.main.bundleURL.deletingLastPathComponent().deletingLastPathComponent()
    let parent = root.appendingPathComponent(".cache/browser-address-live", isDirectory: true)
    let dir = URL(fileURLWithPath: args[1], isDirectory: true).resolvingSymlinksInPath()
    guard dir.deletingLastPathComponent().path == parent.resolvingSymlinksInPath().path,
          dir.lastPathComponent.hasPrefix("controls-") else { exit(1) }

    func save(_ object: [String: Any]) {
        do {
            let payload = try JSONSerialization.data(withJSONObject: object)
            try payload.write(to: dir.appendingPathComponent("result.json"), options: .withoutOverwriting)
        } catch { exit(1) }
    }

    func fail(_ message: String) -> Never {
        save(["error": message])
        exit(1)
    }

    guard args.count >= 3, let pid = Int32(args[2]), pid > 0,
          let app = NSRunningApplication(processIdentifier: pid) else { fail("Target app unavailable.") }
    switch args[0] {
    case "click":
        guard args.count == 9, ["com.openai.codex", "com.openai.chat"].contains(app.bundleIdentifier ?? ""),
              app.bundleURL?.path == "/Applications/ChatGPT.app",
              ["Dictate", "Stop dictation", "Cancel dictation", "Send"].contains(args[3]) else {
            fail("Invalid composer control.")
        }
    case "monitor", "restore":
        guard args.count == 4, app.bundleIdentifier == "com.google.Chrome" else {
            fail("Invalid browser target.")
        }
    default: fail("Unknown control operation.")
    }

    let source = bundle.appendingPathComponent("controls.py")
    guard let data = try? Data(contentsOf: source),
          SHA256.hash(data: data).map({ String(format: "%02x", $0) }).joined() == "CONTROL_DIGEST",
          let script = String(data: data, encoding: .utf8) else { fail("Unexpected controls code.") }
    let child = Process()
    child.executableURL = URL(fileURLWithPath: "/usr/bin/python3")
    child.environment = ["PATH": "/usr/bin:/bin", "HOME": NSHomeDirectory()]
    child.arguments = ["-I", "-S", "-B", "-c", script, args[0], dir.path] + Array(args.dropFirst(2))
    child.currentDirectoryURL = root
    do {
        try child.run()
        child.waitUntilExit()
        if child.terminationStatus != 0 { fail("Native controls failed.") }
    } catch { fail("Could not launch the bundled controls.") }
}
