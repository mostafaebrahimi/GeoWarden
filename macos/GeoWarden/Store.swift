import AppKit
import Foundation

/// Polls the root service and exposes its state to the menu bar and the panel.
@MainActor
final class Store: ObservableObject {
    static let shared = Store()

    @Published private(set) var snapshot: Snapshot?
    @Published var message: (text: String, isError: Bool)?
    @Published private(set) var t = Translator(code: "en")

    private var timer: Timer?
    private var polling = false
    private var reopening = false
    private var languageSynced = false

    var state: String { snapshot?.status.state ?? "offline" }

    /// Menu-bar symbol for each state (template images follow the menu bar's colours).
    var symbol: String {
        switch state {
        case "protected": return "checkmark.shield.fill"
        case "blocked": return "xmark.shield.fill"
        case "attention", "unknown": return "exclamationmark.shield.fill"
        case "paused": return "shield.slash"
        default: return "shield"
        }
    }

    func start() {
        guard timer == nil else { return }
        poll()
        timer = Timer.scheduledTimer(withTimeInterval: 2, repeats: true) { _ in
            Task { @MainActor in Store.shared.poll() }
        }
    }

    func poll() {
        guard !polling else { return }
        polling = true
        Task.detached {
            let snap = try? Client.status()
            await MainActor.run {
                Store.shared.polling = false
                Store.shared.apply(snap)
            }
        }
    }

    private func apply(_ snap: Snapshot?) {
        if let snap, !languageSynced {
            languageSynced = true
            t.setLanguage(snap.config.language)
        }
        if snapshot != snap { snapshot = snap }
        if let snap { reopenIfAllowed(snap) }
    }

    // MARK: commands

    func request(_ command: String, _ params: [String: Any] = [:], timeout: Int = 8, done: String? = nil) {
        // [String: Any] is not Sendable; serialise it before leaving the main actor.
        let body = (try? JSONSerialization.data(withJSONObject: params)) ?? Data("{}".utf8)
        Task.detached {
            let params = (try? JSONSerialization.jsonObject(with: body) as? [String: Any]) ?? [:]
            do {
                _ = try Client.call(command, params: params, timeout: timeout)
                await MainActor.run {
                    if let done { Store.shared.message = (done, false) }
                    Store.shared.poll()
                }
            } catch {
                await MainActor.run { Store.shared.report(error) }
            }
        }
    }

    private func report(_ error: Error) {
        switch error {
        case ClientError.failed(let code, let text):
            message = (code == "permission" ? t("error.permission") : t("error.generic", ["message": text]), true)
        case ClientError.unavailable:
            message = (t("error.offline"), true)
        default:
            message = (t("error.generic", ["message": error.localizedDescription]), true)
        }
    }

    func checkNow() { request("check") }
    func setPaused(_ paused: Bool) { request("set_paused", ["paused": paused]) }
    func togglePaused() { if let snapshot { setPaused(!snapshot.config.paused) } }
    func update(_ patch: [String: Any], done: String? = nil) { request("update_config", ["patch": patch], done: done) }
    func setTimezone(_ zone: String) { request("set_timezone", ["zone": zone], timeout: 30) }

    func setLanguage(_ code: String) {
        t.setLanguage(code)
        update(["language": code])
    }

    // MARK: reopen closed Claude apps

    private func reopenIfAllowed(_ snap: Snapshot) {
        guard snap.status.state == "protected",
              snap.config.reopenClosedSessions ?? true,
              let closed = snap.closed, !closed.isEmpty,
              !reopening else { return }
        reopening = true
        let ids = closed.map(\.id)
        Task.detached {
            // Acknowledge first so a later poll can never reopen the same session twice.
            _ = try? Client.call("forget_closed", params: ["ids": ids])
            await MainActor.run {
                for app in closed { Reopener.reopen(app) }
                Store.shared.reopening = false
                Store.shared.poll()
            }
        }
    }
}
