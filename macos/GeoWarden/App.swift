import AppKit
import SwiftUI

@main
struct GeoWardenApp: App {
    @NSApplicationDelegateAdaptor(AppDelegate.self) private var delegate
    @ObservedObject private var store = Store.shared

    var body: some Scene {
        MenuBarExtra {
            MenuContent()
        } label: {
            Image(systemName: store.symbol)
        }
    }
}

final class AppDelegate: NSObject, NSApplicationDelegate {
    func applicationDidFinishLaunching(_ notification: Notification) {
        Task { @MainActor in
            Store.shared.start()
            if CommandLine.arguments.contains("--open") {
                PanelController.shared.show()
            }
        }
    }

    // Opening the app again from Finder/Launchpad shows the panel.
    func applicationShouldHandleReopen(_ sender: NSApplication, hasVisibleWindows flag: Bool) -> Bool {
        Task { @MainActor in PanelController.shared.show() }
        return true
    }
}

struct MenuContent: View {
    @ObservedObject private var store = Store.shared

    var body: some View {
        let t = store.t
        Text(t("state.\(store.state)"))
        Divider()
        Button(t("action.open")) { PanelController.shared.show() }
        Button(t("action.check_now")) { store.checkNow() }
        Button(store.snapshot?.config.paused == true ? t("action.resume") : t("action.pause")) {
            store.togglePaused()
        }
        .disabled(store.snapshot == nil)
        Divider()
        Button(t("action.quit_tray")) { NSApp.terminate(nil) }
    }
}

/// The panel is a plain AppKit window so it never pops up by itself at login.
@MainActor
final class PanelController {
    static let shared = PanelController()
    private var window: NSWindow?

    func show() {
        if window == nil {
            let host = NSHostingController(rootView: PanelView())
            let w = NSWindow(contentViewController: host)
            w.title = "GeoWarden"
            w.styleMask = [.titled, .closable, .miniaturizable]
            w.isReleasedWhenClosed = false
            w.setContentSize(NSSize(width: 500, height: 640))
            w.center()
            window = w
        }
        NSApp.activate(ignoringOtherApps: true)
        window?.makeKeyAndOrderFront(nil)
    }
}
