import Foundation

/// Reads the same JSON catalogs as the Linux build (Resources/locales/<code>.json).
struct Language: Identifiable, Hashable {
    let code: String
    let name: String
    var id: String { code }
}

struct Translator {
    private(set) var code: String
    private(set) var rtl = false
    private var messages: [String: String] = [:]
    private static let fallback: [String: String] = load("en")?.messages ?? [:]

    init(code: String) {
        self.code = "en"
        setLanguage(code)
    }

    mutating func setLanguage(_ newCode: String) {
        guard let catalog = Translator.load(newCode) else { return }
        code = newCode
        rtl = catalog.rtl
        messages = catalog.messages
    }

    static func languages() -> [Language] {
        guard let dir = Bundle.main.resourceURL?.appendingPathComponent("locales"),
              let files = try? FileManager.default.contentsOfDirectory(atPath: dir.path) else {
            return [Language(code: "en", name: "English")]
        }
        return files.filter { $0.hasSuffix(".json") }.sorted().compactMap { file -> Language? in
            let code = String(file.dropLast(5))
            return load(code).map { Language(code: code, name: $0.name) }
        }
    }

    private static func load(_ code: String) -> (name: String, rtl: Bool, messages: [String: String])? {
        guard let url = Bundle.main.resourceURL?.appendingPathComponent("locales/\(code).json"),
              let data = try? Data(contentsOf: url),
              let object = try? JSONSerialization.jsonObject(with: data) as? [String: Any] else { return nil }
        return (object["name"] as? String ?? code,
                object["rtl"] as? Bool ?? false,
                object["messages"] as? [String: String] ?? [:])
    }

    func callAsFunction(_ key: String, _ args: [String: String] = [:]) -> String {
        var text = messages[key] ?? Translator.fallback[key] ?? key
        for (name, value) in args {
            text = text.replacingOccurrences(of: "{\(name)}", with: value)
        }
        return text
    }
}
