import AppKit
import Foundation

/// Reopens Claude apps that the service closed while access was blocked.
@MainActor
enum Reopener {
    static func reopen(_ app: ClosedApp) {
        if app.kind == "claude-desktop" {
            openClaudeDesktop()
        } else {
            openTerminal(for: app)
        }
    }

    private static func openClaudeDesktop() {
        let url = URL(fileURLWithPath: "/Applications/Claude.app")
        if FileManager.default.fileExists(atPath: url.path) {
            NSWorkspace.shared.openApplication(at: url, configuration: NSWorkspace.OpenConfiguration())
        } else if let found = NSWorkspace.shared.urlForApplication(withBundleIdentifier: "com.anthropic.claudefordesktop") {
            NSWorkspace.shared.openApplication(at: found, configuration: NSWorkspace.OpenConfiguration())
        }
    }

    static func quote(_ s: String) -> String {
        "'" + s.replacingOccurrences(of: "'", with: "'\\''") + "'"
    }

    /// A .command file opened by Terminal/iTerm: resumes the session, then leaves a shell open.
    static func script(for app: ClosedApp, selfPath: String) -> String {
        let resume: String
        if let id = app.sessionId, !id.isEmpty {
            resume = "--resume \(quote(id))"
        } else {
            resume = "--continue"
        }
        let inner = "if command -v claude >/dev/null 2>&1; then claude \(resume); "
            + "else \"$HOME/.local/bin/claude\" \(resume); fi; exec \"${SHELL:-/bin/zsh}\" -l"
        let cwd = app.cwd ?? NSHomeDirectory()
        return """
        #!/bin/zsh
        cd \(quote(cwd)) 2>/dev/null || cd ~
        rm -f \(quote(selfPath))
        exec "${SHELL:-/bin/zsh}" -lic \(quote(inner))

        """
    }

    private static func openTerminal(for app: ClosedApp) {
        let path = FileManager.default.temporaryDirectory
            .appendingPathComponent("geowarden-resume-\(UUID().uuidString).command").path
        do {
            try script(for: app, selfPath: path).write(toFile: path, atomically: true, encoding: .utf8)
            try FileManager.default.setAttributes([.posixPermissions: 0o700], ofItemAtPath: path)
        } catch {
            return
        }
        let useITerm = app.terminal == "iTerm"
            && NSWorkspace.shared.urlForApplication(withBundleIdentifier: "com.googlecode.iterm2") != nil
        let process = Process()
        process.executableURL = URL(fileURLWithPath: "/usr/bin/open")
        process.arguments = ["-a", useITerm ? "iTerm" : "Terminal", path]
        try? process.run()
    }
}
