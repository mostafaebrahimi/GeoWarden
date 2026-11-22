import SwiftUI

func stateColor(_ state: String) -> Color {
    switch state {
    case "protected": return .green
    case "blocked": return .red
    case "attention", "unknown": return .orange
    default: return .gray
    }
}

struct PanelView: View {
    @ObservedObject private var store = Store.shared

    var body: some View {
        let t = store.t
        VStack(spacing: 0) {
            if let message = store.message {
                HStack(alignment: .top) {
                    Image(systemName: message.isError ? "exclamationmark.triangle.fill" : "checkmark.circle.fill")
                        .foregroundColor(message.isError ? .orange : .green)
                    Text(message.text).fixedSize(horizontal: false, vertical: true)
                    Spacer()
                    Button { store.message = nil } label: { Image(systemName: "xmark") }
                        .buttonStyle(.borderless)
                }
                .padding(10)
                .background(Color.secondary.opacity(0.12))
            }
            TabView {
                OverviewView().tabItem { Text(t("tab.overview")) }
                LocationView().tabItem { Text(t("tab.location")) }
                SettingsView().tabItem { Text(t("tab.settings")) }
            }
            .padding(12)
        }
        .frame(width: 500, height: 640)
        .environment(\.layoutDirection, t.rtl ? .rightToLeft : .leftToRight)
    }
}

struct ShieldBadge: View {
    let state: String

    var body: some View {
        ZStack {
            Image(systemName: "shield.fill")
                .resizable()
                .scaledToFit()
                .foregroundColor(stateColor(state))
            Image(systemName: "mappin")
                .font(.system(size: 46, weight: .bold))
                .foregroundColor(.white)
                .offset(y: -6)
        }
        .frame(width: 120, height: 132)
    }
}

struct OverviewView: View {
    @ObservedObject private var store = Store.shared

    var body: some View {
        let t = store.t
        let state = store.state
        VStack(spacing: 10) {
            Button { store.togglePaused() } label: { ShieldBadge(state: state) }
                .buttonStyle(.plain)
                .disabled(store.snapshot == nil)
                .padding(.top, 8)
            Text(t("state.\(state)"))
                .font(.title3.bold())
                .foregroundColor(stateColor(state))
                .multilineTextAlignment(.center)
            Text(t(state == "paused" ? "shield.hint.paused" : "shield.hint.active"))
                .foregroundColor(.secondary)

            if let snap = store.snapshot {
                Grid(alignment: .leading, horizontalSpacing: 14, verticalSpacing: 6) {
                    row(t("overview.public_ip"), snap.status.ip ?? t("overview.unavailable"))
                    row(t("overview.ip_country"), snap.status.country.map { "\(Countries.name($0)) (\($0))" }
                        ?? t("overview.unavailable"))
                    row(t("overview.timezone"), snap.status.zone ?? "-")
                    row(t("overview.required"), "\(Countries.name(snap.config.country)) (\(snap.config.country))")
                    row(t("overview.last_check"), snap.status.lastCheck.map {
                        Date(timeIntervalSince1970: $0).formatted(date: .omitted, time: .standard)
                    } ?? t("overview.never"))
                    row(t("overview.services"), snap.services.joined(separator: ", "))
                }
                .padding(.top, 6)
                Text(reasonLines(snap).joined(separator: "\n"))
                    .foregroundColor(.red)
                    .multilineTextAlignment(.center)
                    .fixedSize(horizontal: false, vertical: true)
            } else {
                Text(t("error.offline")).foregroundColor(.red).multilineTextAlignment(.center)
            }
            Spacer()
            Button(t("action.check_now")) { store.checkNow() }
                .keyboardShortcut(.defaultAction)
        }
        .frame(maxWidth: .infinity)
    }

    @ViewBuilder
    private func row(_ key: String, _ value: String) -> some View {
        GridRow {
            Text(key).foregroundColor(.secondary).gridColumnAlignment(.trailing)
            Text(value).textSelection(.enabled)
        }
    }

    private func reasonLines(_ snap: Snapshot) -> [String] {
        let t = store.t
        var lines = (snap.status.reasons ?? []).map { t($0.key, $0.args.values) }
        if !lines.isEmpty && snap.status.state == "paused" {
            lines.insert(t("overview.would_block"), at: 0)
        }
        lines += snap.status.errors ?? []
        if snap.applied.contains("internet") { lines.append(t("overview.internet_cut")) }
        let closed = snap.closed ?? []
        if !closed.isEmpty && (snap.config.reopenClosedSessions ?? true) && snap.status.state != "protected" {
            lines.append(t("overview.closed_pending", ["count": String(closed.count)]))
        }
        return lines
    }
}

struct LocationView: View {
    @ObservedObject private var store = Store.shared
    @State private var query = ""
    @State private var pickingCountry = false
    @State private var zone = ""
    @State private var customText = ""
    @State private var loadedZones: [String] = []

    var body: some View {
        let t = store.t
        let snap = store.snapshot
        VStack(alignment: .leading, spacing: 8) {
            Text(t("location.country"))
            Button {
                pickingCountry.toggle()
            } label: {
                HStack {
                    Text(snap.map { "\(Countries.name($0.config.country)) (\($0.config.country))" } ?? "-")
                    Spacer()
                    Image(systemName: "chevron.down")
                }
                .contentShape(Rectangle())
            }
            .popover(isPresented: $pickingCountry, arrowEdge: .bottom) { countryPicker }

            Text(t("location.zones")).padding(.top, 8)
            HStack {
                Picker("", selection: $zone) {
                    ForEach(snap?.allowedZones ?? [], id: \.self) { Text($0).tag($0) }
                }
                .labelsHidden()
                Button(t("location.set_zone")) { if !zone.isEmpty { store.setTimezone(zone) } }
            }

            Text(t("location.custom_list")).padding(.top, 8)
            TextEditor(text: $customText)
                .font(.system(.body, design: .monospaced))
                .border(Color.secondary.opacity(0.3))
            HStack {
                Button(t("location.save_list")) {
                    guard let code = snap?.config.country else { return }
                    let zones = customText.split(whereSeparator: \.isNewline)
                        .map { $0.trimmingCharacters(in: .whitespaces) }.filter { !$0.isEmpty }
                    store.update(["custom_timezones": [code: zones]], done: t("location.saved"))
                }
                Button(t("location.reset_list")) {
                    guard let code = snap?.config.country else { return }
                    store.update(["custom_timezones": [code: [String]()]])
                }
            }
            Text(t("location.zone_help").replacingOccurrences(of: "timedatectl list-timezones",
                                                               with: "systemsetup -listtimezones"))
                .font(.footnote).foregroundColor(.secondary)
        }
        .onAppear { sync(force: true) }
        .onChange(of: store.snapshot) { _ in sync(force: false) }
    }

    private var countryPicker: some View {
        let t = store.t
        let q = query.lowercased()
        let matches = Countries.all.filter { q.isEmpty || $0.name.lowercased().contains(q) || $0.code.lowercased().contains(q) }
        return VStack(spacing: 6) {
            TextField(t("location.search"), text: $query)
                .textFieldStyle(.roundedBorder)
                .onSubmit { if let first = matches.first { choose(first.code) } }
            List(matches) { country in
                Button("\(country.name) (\(country.code))") { choose(country.code) }
                    .buttonStyle(.plain)
            }
        }
        .padding(8)
        .frame(width: 340, height: 360)
    }

    private func choose(_ code: String) {
        pickingCountry = false
        query = ""
        if code != store.snapshot?.config.country { store.update(["country": code]) }
    }

    /// Copies service values into editable fields, without clobbering edits in progress.
    private func sync(force: Bool) {
        guard let snap = store.snapshot else { return }
        if force || snap.allowedZones != loadedZones {
            loadedZones = snap.allowedZones
            customText = snap.allowedZones.joined(separator: "\n")
            if let current = snap.status.zone, snap.allowedZones.contains(current) {
                zone = current
            } else {
                zone = snap.allowedZones.first ?? ""
            }
        }
    }
}

struct SettingsView: View {
    @ObservedObject private var store = Store.shared
    private let layers = ["processes", "internet", "firewall", "hosts", "browsers"]

    var body: some View {
        let t = store.t
        let config = store.snapshot?.config
        VStack(alignment: .leading, spacing: 8) {
            Picker(t("settings.language"), selection: Binding(
                get: { store.t.code },
                set: { store.setLanguage($0) })) {
                ForEach(Translator.languages()) { Text($0.name).tag($0.code) }
            }
            .frame(maxWidth: 300)

            Stepper(value: Binding(
                get: { config?.intervalSeconds ?? 30 },
                set: { store.update(["interval_seconds": $0]) }), in: 10...3600, step: 5) {
                Text("\(t("settings.interval")): \(config?.intervalSeconds ?? 30)")
            }

            Text(t("settings.layers")).padding(.top, 6)
            ForEach(layers, id: \.self) { layer in
                Toggle(t("layer.\(layer)"), isOn: Binding(
                    get: { config?.layers[layer] ?? (layer != "internet") },
                    set: { store.update(["layers": [layer: $0]]) }))
                if layer == "internet" {
                    Text(t("settings.internet_warning"))
                        .font(.footnote).foregroundColor(.secondary)
                        .fixedSize(horizontal: false, vertical: true)
                        .padding(.leading, 20)
                }
            }
            Toggle(t("settings.block_unknown"), isOn: Binding(
                get: { config?.blockWhenCountryUnknown ?? false },
                set: { store.update(["block_when_country_unknown": $0]) }))
                .padding(.top, 6)
            Toggle(t("settings.reopen"), isOn: Binding(
                get: { config?.reopenClosedSessions ?? true },
                set: { store.update(["reopen_closed_sessions": $0]) }))

            Text(t("settings.activity")).padding(.top, 6)
            List(store.snapshot?.activity ?? []) { entry in
                HStack(alignment: .top) {
                    Text(Date(timeIntervalSince1970: entry.ts).formatted(date: .omitted, time: .standard))
                        .foregroundColor(.secondary)
                    Text(t(entry.key, entry.args.values))
                }
            }
        }
        .disabled(store.snapshot == nil)
    }
}
