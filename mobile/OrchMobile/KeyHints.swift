import Foundation

/// ORCH-3550 (A1): a password or token typed in the phone chat. Before Send the phone looks for one with a short
/// list of distinctive shapes, a subset of the workspace's one scanner (workspace/src/orch/secretscan.py). The cases
/// both sides must find are in contracts/vectors/key-hints-v1.json. What this list misses the workspace still hides,
/// as before. Typed text only: a spoken token is never offered (its words went through transcription).
enum KeyHints {
    enum Found: Equatable {
        case none
        /// One value (it may stand in the text more than once): it can be kept as a key or removed.
        case one(value: String, name: String)
        /// Two different values, or a value inside a web address: it can only be removed.
        case removeOnly(values: [String])
    }

    static let minLength = 8, maxLength = 4096, nameMax = 24
    static let removedMark = "[removed]"

    private struct Rule { let regex: NSRegularExpression; let name: String; let group: Int }
    private static func rule(_ pattern: String, _ name: String, group: Int = 0, caseless: Bool = false) -> Rule {
        Rule(regex: try! NSRegularExpression(pattern: pattern, options: caseless ? [.caseInsensitive] : []), name: name, group: group)
    }
    private static let rules: [Rule] = [
        rule(#"(?<![A-Za-z0-9])(?:orn|orcc|orp|ora|ors|whk|opk|apv|odt)_[A-Za-z0-9_-]{16,}"#, "orch-token"),
        rule(#"(?<![A-Za-z0-9])(?:sk|pk|rk)[-_](?:live|test|proj|ant)?[-_]?[A-Za-z0-9_-]{16,}"#, "api-key"),
        rule(#"(?<![A-Za-z0-9])whsec_[A-Za-z0-9]{24,}"#, "webhook-secret"),
        rule(#"(?<![A-Za-z0-9])(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{20,}|(?<![A-Za-z0-9])github_pat_[A-Za-z0-9_]{20,}"#, "github-token"),
        rule(#"(?<![A-Za-z0-9])glpat-[A-Za-z0-9_-]{16,}"#, "gitlab-token"),
        rule(#"(?<![A-Za-z0-9])(?:xox[abceprs]|xoxe\.xox[bp]|xapp)-[A-Za-z0-9-]{10,}"#, "slack-token"),
        rule(#"(?<![A-Za-z0-9])(?:AKIA|ASIA)[0-9A-Z]{16}(?![A-Za-z0-9])"#, "aws-key"),
        rule(#"(?<![A-Za-z0-9_-])eyJ[A-Za-z0-9_-]{10,}+\.[A-Za-z0-9_-]{10,}+\.[A-Za-z0-9_-]{5,}"#, "token"),
        rule(#"(?<![A-Za-z0-9])AIza[0-9A-Za-z_-]{35}"#, "google-api-key"),
        rule(#"(?<![A-Za-z0-9])hf_[A-Za-z0-9]{30,}"#, "huggingface-token"),
        rule(#"(?<![A-Za-z0-9])npm_[A-Za-z0-9]{36}"#, "npm-token"),
        rule(#"\b(?:bearer|basic)\s+([A-Za-z0-9._~+/=-]{12,})"#, "token", group: 1, caseless: true),
    ]
    private static let link = try! NSRegularExpression(pattern: #"[a-z][a-z0-9+.-]*://\S+"#, options: [.caseInsensitive])

    /// The value(s) the text holds, in the order they first stand in it.
    static func find(_ text: String) -> Found {
        let ns = text as NSString
        let whole = NSRange(location: 0, length: ns.length)
        let links = link.matches(in: text, range: whole).map(\.range)
        var values: [String] = [], names: [String: String] = [:], inLink = false
        var taken: [NSRange] = []
        for r in rules {
            for m in r.regex.matches(in: text, range: whole) {
                let range = m.range(at: r.group)
                guard range.location != NSNotFound, range.length >= minLength,
                      !taken.contains(where: { NSIntersectionRange($0, range).length > 0 }) else { continue }
                taken.append(range)
                let value = ns.substring(with: range)
                if links.contains(where: { NSIntersectionRange($0, range).length > 0 }) { inLink = true }
                if !values.contains(value) { values.append(value); names[value] = r.name }
            }
        }
        guard let first = values.first else { return .none }
        if values.count > 1 || inLink || first.count > maxLength { return .removeOnly(values: values) }
        return .one(value: first, name: names[first] ?? "key")
    }

    /// "Remove it and send": every found value is cut out of the text; nothing of it leaves the phone.
    static func removing(_ values: [String], from text: String) -> String {
        values.sorted { $0.count > $1.count }.reduce(text) { $0.replacingOccurrences(of: $1, with: removedMark) }
    }

    /// "Keep it as a key and send": the text says [key <name>] where the value was.
    static func keeping(_ value: String, as name: String, in text: String) -> String {
        text.replacingOccurrences(of: value, with: "[key \(name)]")
    }

    /// A key name as the workspace takes it: lower-case letters, digits and dashes, a letter first, at most 24.
    static func nameOK(_ name: String) -> Bool {
        name.range(of: #"^[a-z][a-z0-9-]{1,23}$"#, options: .regularExpression) != nil
    }

    /// What the person typed, made into a key name (spaces and other marks become dashes).
    static func cleanName(_ typed: String) -> String {
        let lowered = typed.lowercased().map { ("a"..."z").contains(String($0)) || ("0"..."9").contains(String($0)) ? $0 : "-" }
        let joined = String(lowered).split(separator: "-").joined(separator: "-")
        return String(joined.prefix(nameMax))
    }
}
