import Foundation

/// String-valued view of a JSON object whose values may be strings, numbers or booleans.
struct Args: Decodable, Equatable {
    var values: [String: String] = [:]

    private struct Key: CodingKey {
        var stringValue: String
        var intValue: Int? { nil }
        init?(stringValue: String) { self.stringValue = stringValue }
        init?(intValue: Int) { return nil }
    }

    init() {}

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: Key.self)
        for key in c.allKeys {
            if let s = try? c.decode(String.self, forKey: key) {
                values[key.stringValue] = s
            } else if let i = try? c.decode(Int.self, forKey: key) {
                values[key.stringValue] = String(i)
            } else if let d = try? c.decode(Double.self, forKey: key) {
                values[key.stringValue] = String(d)
            } else if let b = try? c.decode(Bool.self, forKey: key) {
                values[key.stringValue] = String(b)
            }
        }
    }
}

struct Reason: Decodable, Equatable {
    let key: String
    let args: Args
}

struct Status: Decodable, Equatable {
    let state: String
    let reasons: [Reason]?
    let ip: String?
    let country: String?
    let zone: String?
    let lastCheck: Double?
    let errors: [String]?

    enum CodingKeys: String, CodingKey {
        case state, reasons, ip, country, zone, errors
        case lastCheck = "last_check"
    }
}

struct Config: Decodable, Equatable {
    let paused: Bool
    let country: String
    let intervalSeconds: Int
    let blockWhenCountryUnknown: Bool
    let reopenClosedSessions: Bool?
    let language: String
    let layers: [String: Bool]

    enum CodingKeys: String, CodingKey {
        case paused, country, language, layers
        case intervalSeconds = "interval_seconds"
        case blockWhenCountryUnknown = "block_when_country_unknown"
        case reopenClosedSessions = "reopen_closed_sessions"
    }
}

struct Activity: Decodable, Equatable, Identifiable {
    let ts: Double
    let level: String
    let key: String
    let args: Args
    var id: String { "\(ts)-\(key)" }
}

struct ClosedApp: Decodable, Equatable, Sendable {
    let id: String
    let kind: String
    let cwd: String?
    let sessionId: String?
    let terminal: String?
    let exe: String?

    enum CodingKeys: String, CodingKey {
        case id, kind, cwd, terminal, exe
        case sessionId = "session_id"
    }
}

struct Snapshot: Decodable, Equatable {
    let version: String
    let config: Config
    let status: Status
    let allowedZones: [String]
    let applied: [String]
    let services: [String]
    let activity: [Activity]
    let closed: [ClosedApp]?

    enum CodingKeys: String, CodingKey {
        case version, config, status, applied, services, activity, closed
        case allowedZones = "allowed_zones"
    }
}

struct Country: Identifiable, Hashable {
    let code: String
    let name: String
    var id: String { code }
}

/// Countries from the bundled tzdata iso3166.tab.
enum Countries {
    static let all: [Country] = {
        guard let url = Bundle.main.url(forResource: "iso3166", withExtension: "tab"),
              let text = try? String(contentsOf: url, encoding: .utf8) else { return [] }
        return text.split(separator: "\n").compactMap { line -> Country? in
            if line.hasPrefix("#") { return nil }
            let parts = line.split(separator: "\t", maxSplits: 1)
            guard parts.count == 2 else { return nil }
            return Country(code: String(parts[0]), name: String(parts[1]))
        }.sorted { $0.name < $1.name }
    }()

    static func name(_ code: String?) -> String {
        guard let code else { return "" }
        return all.first { $0.code == code }?.name ?? code
    }
}
