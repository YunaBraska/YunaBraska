import AppKit
import ApplicationServices

func fail(_ message: String) -> Never {
    FileHandle.standardError.write(Data("\(message)\n".utf8))
    exit(1)
}

func attribute(_ element: AXUIElement, _ key: String) -> CFTypeRef? {
    var value: CFTypeRef?
    return AXUIElementCopyAttributeValue(element, key as CFString, &value) == .success ? value : nil
}

func buttons(_ element: AXUIElement, depth: Int = 0) -> [(AXUIElement, String)] {
    guard depth < 16 else { return [] }
    let pressable = ["AXButton", "AXRadioButton", "AXTab"].contains(attribute(element, kAXRoleAttribute) as? String ?? "")
    let label = [kAXTitleAttribute, kAXDescriptionAttribute, kAXIdentifierAttribute].compactMap {
        attribute(element, $0) as? String
    }.first { !$0.isEmpty }
    let own = pressable ? label.map { [(element, $0)] } ?? [] : []
    let children = attribute(element, kAXChildrenAttribute) as? [AXUIElement] ?? []
    return own + children.flatMap { buttons($0, depth: depth + 1) }
}

func wait<T>(_ seconds: TimeInterval, _ find: () -> T?) -> T? {
    let deadline = ProcessInfo.processInfo.systemUptime + seconds
    repeat {
        if let result = find() { return result }
        RunLoop.current.run(until: Date(timeIntervalSinceNow: 0.25))
    } while ProcessInfo.processInfo.systemUptime < deadline
    return nil
}

func controls(_ application: AXUIElement) -> [(AXUIElement, String)] {
    let windows = attribute(application, kAXWindowsAttribute) as? [AXUIElement] ?? []
    return windows.flatMap { buttons($0) }
}

func press(_ button: (AXUIElement, String), mayQuit: Bool = false) {
    let result = AXUIElementPerformAction(button.0, kAXPressAction as CFString)
    if mayQuit && result == .cannotComplete {
        // The confirmation can quit the app before it replies to Accessibility.
        // The installed version, signature and new process still have to match.
        print("Accessibility disconnected during relaunch confirmation. Waiting for the installed app.")
        return
    }
    guard result == .success else { fail("Couldn't press \(button.1): \(result.rawValue)") }
    print("Pressed \(button.1)")
}

guard ProcessInfo.processInfo.environment["GITHUB_ACTIONS"] == "true",
      ProcessInfo.processInfo.environment["RUNNER_ENVIRONMENT"] == "github-hosted",
      CommandLine.arguments.count == 4 else { fail("This check requires a disposable GitHub runner") }
guard AXIsProcessTrusted() else { fail("The runner doesn't grant Accessibility to the test process") }
let path = URL(fileURLWithPath: CommandLine.arguments[1]).standardizedFileURL.resolvingSymlinksInPath()
let identifier = CommandLine.arguments[2]
let version = CommandLine.arguments[3]
let openApp = Process()
openApp.executableURL = URL(fileURLWithPath: "/usr/bin/open")
openApp.arguments = ["-n", path.path]
try openApp.run()
openApp.waitUntilExit()
guard openApp.terminationStatus == 0 else { fail("LaunchServices couldn't open the signed app") }

func running() -> NSRunningApplication? {
    NSRunningApplication.runningApplications(withBundleIdentifier: identifier).first {
        $0.bundleURL?.standardizedFileURL.resolvingSymlinksInPath().path == path.path
    }
}

guard let original = wait(15, running) else { fail("The signed baseline didn't start") }
let application = AXUIElementCreateApplication(original.processIdentifier)
let download: () -> (AXUIElement, String)? = {
    controls(application).first { ["Install Update", "Installieren"].contains($0.1) }
}
// Sparkle can defer a scheduled prompt until the app becomes active again.
// Exercise the real activation edge in the runner's desktop session.
var installButton = wait(4, download)
for _ in 0..<4 where installButton == nil {
    _ = original.hide()
    _ = wait(2) { original.isHidden ? true : nil }
    _ = original.unhide()
    _ = original.activate(options: [])
    installButton = wait(5, download)
}
guard let installButton else {
    fail("Sparkle didn't show the install prompt. Active: \(original.isActive). Present: \(controls(application).map(\.1))")
}
press(installButton)

var confirmedRelaunch = false
let replaced = wait(75) { () -> Bool? in
    if !original.isTerminated && !confirmedRelaunch,
       let button = controls(application).first(where: {
           ["Install and Relaunch", "Installieren und neu starten", "SUStatusInstallAndRelaunch"].contains($0.1)
       }) {
        press(button, mayQuit: true)
        confirmedRelaunch = true
    }
    let info = path.appendingPathComponent("Contents/Info.plist")
    guard let bytes = try? Data(contentsOf: info),
          let metadata = (try? PropertyListSerialization.propertyList(from: bytes, format: nil)) as? [String: Any],
          metadata["CFBundleVersion"] as? String == version else { return nil }
    return true
}
guard replaced == true else {
    fail("Sparkle didn't replace the installed bundle. Present: \(controls(application).map(\.1))")
}
guard let relaunched = wait(25, { () -> NSRunningApplication? in
    guard let app = running(), app.processIdentifier != original.processIdentifier,
          app.isFinishedLaunching else { return nil }
    return app
}) else {
    fail("The upgraded app didn't finish relaunching")
}
_ = relaunched.terminate()
guard wait(10, { running() == nil ? true : nil }) == true else { fail("Updated app didn't quit") }
print("Sparkle installed \(version) using the signed app's own updater")
