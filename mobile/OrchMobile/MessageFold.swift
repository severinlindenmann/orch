import Foundation

/// Summary first, the rest folded under one label, Details (message standard §4.3, §4.4, §9; draft A, ORCH-2537).
/// A message with its own `summary` (orch.msg/2) shows that; an older message gets the first-line summary: the first
/// non-empty line without markdown marks, cut at 199 characters plus "…". Details are the rest without that line, so
/// nothing repeats. The text is never parsed for a literal "Details" heading.
enum MessageFold {
    struct Folded: Equatable {
        let summary: String
        let details: String
        /// "short version": the summary was taken from the first line, not written by the sender.
        let fromFirstLine: Bool
    }

    static let summaryLimit = 200
    /// Short messages stay whole: at most this many characters and lines, and no code block or table.
    static let wholeChars = 320
    /// Empty lines do not count (ORCH-6217): a list of three with a line above and below was hidden behind "Done with part 1:".
    static let wholeLines = 5

    /// nil = show the text as it is (short, plain).
    static func fold(_ text: String, summary: String? = nil) -> Folded? { kept.value([text, summary]) { foldNow(text, summary: summary) } }
    private static let kept = TextMemo<[String?], Folded?>()
    private static func foldNow(_ text: String, summary: String?) -> Folded? {
        let body = text.trimmingCharacters(in: .whitespacesAndNewlines)
        if let s = summary?.trimmingCharacters(in: .whitespacesAndNewlines), !s.isEmpty {
            return body.isEmpty || body == s ? nil : Folded(summary: s, details: body, fromFirstLine: false)
        }
        guard needsFold(body) else { return nil }
        return Folded(summary: firstLineSummary(body), details: rest(body), fromFirstLine: true)
    }

    static func needsFold(_ text: String) -> Bool {
        let lines = text.split(separator: "\n", omittingEmptySubsequences: true)
        return text.count > wholeChars || lines.count > wholeLines || MarkdownBlocks.hasCode(text) || MarkdownBlocks.hasTable(text)
    }

    /// `ms_fallback_summary`: the first non-empty line, markdown marks and control characters dropped, cut at 199 + "…".
    static func firstLineSummary(_ text: String) -> String {
        let line = text.split(separator: "\n").map { String($0) }
            .first { !$0.trimmingCharacters(in: .whitespaces).isEmpty && !$0.trimmingCharacters(in: .whitespaces).hasPrefix("```") } ?? ""
        let plain = stripMarks(line)
        guard plain.count > summaryLimit else { return plain }
        return MessageLinks.wholeAddresses(String(plain.prefix(summaryLimit - 1)).trimmingCharacters(in: .whitespaces)) + "…"
    }

    /// `ms_rest`: the text without its first non-empty line.
    static func rest(_ text: String) -> String {
        var lines = text.split(separator: "\n", omittingEmptySubsequences: false).map(String.init)
        if let i = lines.firstIndex(where: { !$0.trimmingCharacters(in: .whitespaces).isEmpty && !$0.trimmingCharacters(in: .whitespaces).hasPrefix("```") }) {
            lines.remove(at: i)
        }
        return lines.joined(separator: "\n").trimmingCharacters(in: .whitespacesAndNewlines)
    }

    static func stripMarks(_ line: String) -> String {
        var s = line.trimmingCharacters(in: .whitespaces)
        for prefix in ["###### ", "##### ", "#### ", "### ", "## ", "# ", "> ", "- ", "* ", "+ "] where s.hasPrefix(prefix) {
            s.removeFirst(prefix.count); break
        }
        s = s.replacingOccurrences(of: "**", with: "").replacingOccurrences(of: "__", with: "").replacingOccurrences(of: "`", with: "")
        s = s.unicodeScalars.filter { !CharacterSet.controlCharacters.contains($0) && !bidi.contains($0.value) }.map(String.init).joined()
        return s.trimmingCharacters(in: .whitespaces)
    }
    private static let bidi: Set<UInt32> = [0x202A, 0x202B, 0x202C, 0x202D, 0x202E, 0x2066, 0x2067, 0x2068, 0x2069, 0x200E, 0x200F]

    /// "2 min read · code · a table · 1 file": what waits under Details. Files are counted from attachments only.
    static func meta(_ details: String, files: Int = 0) -> String {
        var parts = ["\(readMinutes(details)) min read"]
        if MarkdownBlocks.hasCode(details) { parts.append("code") }
        if MarkdownBlocks.hasTable(details) { parts.append("a table") }
        if files > 0 { parts.append(files == 1 ? "1 file" : "\(files) files") }
        return parts.joined(separator: " · ")
    }

    /// About 200 words a minute, at least one.
    static func readMinutes(_ text: String) -> Int {
        let words = text.split { $0.isWhitespace }.count
        return max(1, Int((Double(words) / 200).rounded(.up)))
    }
}

/// Ticket keys and pull request numbers named in a message: chips in the item's footer (message standard §9).
enum MessageChips {
    /// opensDirectly: the text holds a whole link (a shared file's key or an app's token, ORCH-3539) that opens
    /// without sign-in; it gets the key mark (ORCH-3550).
    enum Chip: Hashable { case ticket(String), pullRequest(Int), opensDirectly }

    static func find(_ text: String, limit: Int = 4) -> [Chip] { Array(kept.value(text) { findNow(text) }.prefix(limit)) }
    private static let kept = TextMemo<String, [Chip]>()
    private static func findNow(_ text: String) -> [Chip] {
        var out: [Chip] = []
        let ns = text as NSString
        if hasWholeLink(text) { out.append(.opensDirectly) }
        for m in keyPattern.matches(in: text, range: NSRange(location: 0, length: ns.length)) {
            let chip = Chip.ticket(ns.substring(with: m.range(at: 1)))
            if !out.contains(chip) { out.append(chip) }
        }
        for m in prPattern.matches(in: text, range: NSRange(location: 0, length: ns.length)) {
            guard let r = (1..<m.numberOfRanges).map({ m.range(at: $0) }).first(where: { $0.location != NSNotFound }) else { continue }
            if let n = Int(ns.substring(with: r)), !out.contains(.pullRequest(n)) { out.append(.pullRequest(n)) }
        }
        return out
    }

    /// "ORCH-2537", "FERN-20": capitals, a dash, digits; not part of a longer word or path.
    private static let keyPattern = try! NSRegularExpression(pattern: #"(?<![A-Za-z0-9/_-])([A-Z][A-Z0-9]{1,9}-[0-9]{1,6})(?![A-Za-z0-9_-])"#)
    /// "PR 3600", "pull request #3600", "#3600" or a GitHub pull link.
    private static let prPattern = try! NSRegularExpression(pattern: #"\bPR\s*#?([0-9]{1,6})\b|\bpull request\s*#?([0-9]{1,6})\b|/pull/([0-9]{1,6})\b|(?<![A-Za-z0-9&/])#([0-9]{2,6})\b"#, options: [.caseInsensitive])

    /// An https link to a shared file with its key (`/f/<id>#k=…`) or to an app with its token (`/a/<name>/…?token=…`).
    static func hasWholeLink(_ text: String) -> Bool {
        let ns = text as NSString
        for m in linkPattern.matches(in: text, range: NSRange(location: 0, length: ns.length)) {
            guard let parts = URLComponents(string: ns.substring(with: m.range)), parts.scheme == "https", parts.host?.isEmpty == false else { continue }
            let segments = parts.path.split(separator: "/", omittingEmptySubsequences: false)
            guard segments.count >= 3, segments[0].isEmpty, !segments[2].isEmpty else { continue }
            if segments[1] == "f", (parts.fragment ?? "").split(separator: "&").contains(where: { $0.hasPrefix("k=") && $0.count > 2 }) { return true }
            if segments[1] == "a", parts.queryItems?.contains(where: { $0.name == "token" && !($0.value ?? "").isEmpty }) == true { return true }
        }
        return false
    }
    private static let linkPattern = try! NSRegularExpression(pattern: #"https://[^\s<>"')\]]+"#)

    /// The address of a pull request when the text links it (github.com/<owner>/<repo>/pull/<n>); nil = no link.
    static func pullRequestURL(_ n: Int, in text: String) -> URL? {
        let ns = text as NSString
        let re = try! NSRegularExpression(pattern: #"https://github\.com/[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+/pull/\#(n)\b"#)
        guard let m = re.firstMatch(in: text, range: NSRange(location: 0, length: ns.length)) else { return nil }
        return URL(string: ns.substring(with: m.range))
    }
}
