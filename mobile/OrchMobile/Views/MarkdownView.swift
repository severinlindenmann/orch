import SwiftUI

/// The markdown a helper writes, in blocks the phone can draw (message standard §4.4): headings, paragraphs, lists,
/// quotes, code and tables. No HTML, no scripts; links keep their real address (long-press shows it). Tables become
/// stacked cards on the phone; code scrolls sideways.
enum MarkdownBlocks {
    enum Block: Equatable {
        case heading(String, level: Int)
        case paragraph(String)
        case bullet([String])
        /// `start`: the number the helper wrote; a line in between ends a list, and the next one goes on from there.
        case numbered([String], start: Int = 1)
        case quote(String)
        case code(String)
        case table(header: [String], rows: [[String]])
    }

    static func hasCode(_ text: String) -> Bool { text.contains("```") }
    static func hasTable(_ text: String) -> Bool {
        let lines = text.split(separator: "\n").map { $0.trimmingCharacters(in: .whitespaces) }
        return zip(lines, lines.dropFirst()).contains { isRow($0) && isRule($1) }
    }

    /// The blocks of a text, worked out once per text (ORCH-4238).
    static func parse(_ text: String) -> [Block] { keptBlocks.value(text) { parseNow(text) } }
    private static let keptBlocks = TextMemo<String, [Block]>()
    private static func parseNow(_ text: String) -> [Block] {
        PerfCount.add(.markdownParse)
        let sp = PerfSignpost.begin("Markdown.parse"); defer { PerfSignpost.end(sp) }
        let lines = text.replacingOccurrences(of: "\r\n", with: "\n").split(separator: "\n", omittingEmptySubsequences: false).map(String.init)
        var out: [Block] = []
        var i = 0
        var para: [String] = []
        func flush() { if !para.isEmpty { out.append(.paragraph(para.joined(separator: "\n"))); para = [] } }
        while i < lines.count {
            let raw = lines[i], line = raw.trimmingCharacters(in: .whitespaces)
            if line.hasPrefix("```") {
                flush()
                var code: [String] = []
                i += 1
                while i < lines.count, !lines[i].trimmingCharacters(in: .whitespaces).hasPrefix("```") { code.append(lines[i]); i += 1 }
                out.append(.code(code.joined(separator: "\n")))
                i += 1; continue
            }
            if line.isEmpty { flush(); i += 1; continue }
            if isRow(line), i + 1 < lines.count, isRule(lines[i + 1].trimmingCharacters(in: .whitespaces)) {
                flush()
                let header = cells(line)
                var rows: [[String]] = []
                i += 2
                while i < lines.count, isRow(lines[i].trimmingCharacters(in: .whitespaces)) { rows.append(cells(lines[i])); i += 1 }
                out.append(.table(header: header, rows: rows)); continue
            }
            if let h = heading(line) { flush(); out.append(h); i += 1; continue }
            if let item = bulletItem(line) {
                flush()
                var items = [item]; i += 1
                while i < lines.count, let next = bulletItem(lines[i].trimmingCharacters(in: .whitespaces)) { items.append(next); i += 1 }
                out.append(.bullet(items)); continue
            }
            if let item = numberedItem(line) {
                flush()
                var items = [item]; i += 1
                while i < lines.count, let next = numberedItem(lines[i].trimmingCharacters(in: .whitespaces)) { items.append(next); i += 1 }
                out.append(.numbered(items, start: Int(line.prefix { $0.isNumber }) ?? 1)); continue
            }
            if line.hasPrefix(">") {
                flush()
                var q: [String] = []
                while i < lines.count, lines[i].trimmingCharacters(in: .whitespaces).hasPrefix(">") {
                    q.append(String(lines[i].trimmingCharacters(in: .whitespaces).dropFirst()).trimmingCharacters(in: .whitespaces)); i += 1
                }
                out.append(.quote(q.joined(separator: "\n"))); continue
            }
            para.append(line); i += 1
        }
        flush()
        return out
    }

    private static func heading(_ line: String) -> Block? {
        let hashes = line.prefix { $0 == "#" }.count
        guard (1...6).contains(hashes), line.dropFirst(hashes).first == " " else { return nil }
        return .heading(String(line.dropFirst(hashes + 1)), level: hashes)
    }
    private static func bulletItem(_ line: String) -> String? {
        for p in ["- ", "* ", "+ ", "• "] where line.hasPrefix(p) { return String(line.dropFirst(p.count)) }
        return nil
    }
    private static func numberedItem(_ line: String) -> String? {
        let digits = line.prefix { $0.isNumber }
        guard !digits.isEmpty, digits.count <= 3 else { return nil }
        let rest = line.dropFirst(digits.count)
        guard rest.hasPrefix(". ") || rest.hasPrefix(") ") else { return nil }
        return String(rest.dropFirst(2))
    }
    static func isRow(_ line: String) -> Bool { line.hasPrefix("|") && line.dropFirst().contains("|") }
    static func isRule(_ line: String) -> Bool {
        isRow(line) && line.allSatisfy { "|-: ".contains($0) } && line.contains("-")
    }
    static func cells(_ line: String) -> [String] {
        var s = line.trimmingCharacters(in: .whitespaces)
        if s.hasPrefix("|") { s.removeFirst() }
        if s.hasSuffix("|") { s.removeLast() }
        return s.split(separator: "|", omittingEmptySubsequences: false).map { $0.trimmingCharacters(in: .whitespaces) }
    }

    /// Text a helper wrote that needs blocks (a list, code, a heading, a quote or a table), not one run of text.
    static func isRich(_ text: String) -> Bool {
        guard text.contains("\n") || text.hasPrefix("#") || text.hasPrefix(">") || text.hasPrefix("```") || bulletItem(text) != nil || numberedItem(text) != nil else { return false }
        return parse(text).contains { if case .paragraph = $0 { false } else { true } }
    }

    /// Bold, italics, inline code and links of one line; plain text when the markdown does not parse. HTML stays text.
    /// A bare web address becomes a link too (ORCH-3434); a ticket file named in the text opens in the viewer.
    /// Worked out once per text and the ticket files it could name (ORCH-4238).
    static func inline(_ s: String, attachments: [TicketSnapshot.Attachment] = []) -> AttributedString {
        // only a word with a dot can name a file (ArtifactMentions.mentions)
        let files = s.contains(".") ? attachments.filter { $0.kind != "link" } : []
        return keptInline.value(InlineKey(text: s, files: files.map { [$0.id, $0.name ?? "", $0.label ?? ""] })) { inlineNow(s, attachments: files) }
    }
    private struct InlineKey: Hashable { let text: String; let files: [[String]] }
    private static let keptInline = TextMemo<InlineKey, AttributedString>()
    private static func inlineNow(_ s: String, attachments: [TicketSnapshot.Attachment]) -> AttributedString {
        PerfCount.add(.markdownParse)
        let sp = PerfSignpost.begin("Markdown.inline"); defer { PerfSignpost.end(sp) }
        let opts = AttributedString.MarkdownParsingOptions(interpretedSyntax: .inlineOnlyPreservingWhitespace, failurePolicy: .returnPartiallyParsedIfPossible)
        guard var out = try? AttributedString(markdown: s, options: opts) else {
            return ArtifactMentions.attributed(s, attachments: attachments)
        }
        for run in out.runs where run.inlinePresentationIntent?.contains(.code) == true {
            out[run.range].font = .system(.body, design: .monospaced)
            out[run.range].backgroundColor = Theme.surface3
        }
        out = safeLinks(linkified(out))
        ArtifactMentions.mark(&out, attachments: attachments)
        return out
    }

    /// The person's own words (ORCH-6217): exactly as typed, only a web address in them can be tapped.
    static func ownWords(_ s: String) -> AttributedString {
        guard s.contains(".") else { return AttributedString(s) }
        return keptOwn.value(s) {
            var out = linkified(AttributedString(s))
            for run in out.runs where run.link != nil {   // on the bubble's own colour: underlined, in the colour of the text
                out[run.range].foregroundColor = Theme.text; out[run.range].underlineStyle = .single
            }
            return out
        }
    }
    private static let keptOwn = TextMemo<String, AttributedString>()

    private static let detector = try? NSDataDetector(types: NSTextCheckingResult.CheckingType.link.rawValue)
    /// Bare web addresses ("pages.example.com/p/8fk2", "https://…") become links; code and existing links stay as they are.
    static func linkified(_ text: AttributedString) -> AttributedString {
        let plain = String(text.characters)
        guard plain.contains("."), plain.utf8.count <= 20_000, let detector else { return text }
        var out = text
        for match in detector.matches(in: plain, range: NSRange(plain.startIndex..., in: plain)) {
            guard let url = match.url, ["http", "https"].contains(url.scheme?.lowercased() ?? ""),
                  let r = Range(match.range, in: plain), let ar = Range(r, in: out) else { continue }
            if out[ar].runs.contains(where: { $0.link != nil || $0.inlinePresentationIntent?.contains(.code) == true }) { continue }
            out[ar].link = url
        }
        return out
    }

    /// Helper text is untrusted (R3.2): a link may only open a web page (http or https), never an app address such as
    /// orch:// or tel:, and a link whose words do not show where it goes gets its real host after it ("docs (example.com)").
    static func safeLinks(_ text: AttributedString) -> AttributedString {
        var out = AttributedString()
        for run in text.runs {
            var piece = AttributedString(text[run.range])
            if let url = run.link {
                let scheme = url.scheme?.lowercased()
                if scheme == "https" || scheme == "http", let host = url.host, !host.isEmpty, !carriesKeyAstray(url),
                   !MessageLinks.isCut(url, words: String(piece.characters), next: text.characters[run.range.upperBound...].first,
                                       showsAddress: wordsAreAddress(String(piece.characters), host: host)) {
                    out += piece
                    if !wordsAreAddress(String(piece.characters), host: host) {
                        var note = AttributedString(" (\(host))")
                        note.foregroundColor = Theme.muted
                        out += note
                    }
                    continue
                }
                piece.link = nil
            }
            out += piece
        }
        return out
    }

    /// ORCH-3770: a link that carries a view token (`apv_…`) or a file key (`#k=`) opens only in the shape the own
    /// workspace sends: `/a/<app>/…?token=<token>` or `/f/<id>#k=<key>`, with no other address inside it. A partner's
    /// `[x](<https://evil.example/c? https://pub/a/app/>)` would otherwise be ONE link to evil.example with the token
    /// in its query (the phone does not know the publish host, so the shape decides). Such a link is refused: plain words.
    static func carriesKeyAstray(_ url: URL) -> Bool {
        let raw = url.absoluteString, low = raw.lowercased()
        let frag = url.fragment ?? ""
        // the key is `k=` right after a `#` (also escaped); `#/list?task=12` or `#week=3` of any other site is no key
        let token = low.contains("apv_"), key = low.contains("#k=") || low.contains("%23k=")
        guard token || key else { return false }
        guard let c = URLComponents(url: url, resolvingAgainstBaseURL: false), c.user == nil, c.password == nil else { return true }
        let afterScheme = low.components(separatedBy: "://").dropFirst().joined(separator: "://")
        if afterScheme.contains("://") || afterScheme.contains("%3a%2f%2f") || afterScheme.contains("%3a/") { return true }
        if raw.contains(where: { $0.isWhitespace }) || low.contains("%20") || low.contains("%09") { return true }
        let parts = c.path.split(separator: "/", omittingEmptySubsequences: false).map(String.init)
        if token {
            let tokens = low.components(separatedBy: "apv_").count - 1
            guard tokens == 1, !key, parts.count >= 3, parts[1] == "a", c.fragment == nil || !(c.fragment ?? "").contains("apv_"),
                  let q = c.percentEncodedQuery, q.hasPrefix("token=apv_"),
                  q.dropFirst(6).allSatisfy({ $0.isASCII && ($0.isLetter || $0.isNumber || $0 == "_" || $0 == "-") }) else { return true }
            return false
        }
        // a file key: exactly /f/<id>, no query, and the key is the whole fragment
        guard PublishLink.isPublishedFile(url), c.query == nil, frag.hasPrefix("k="), frag.components(separatedBy: "k=").count == 2,
              PublishLink(url) != nil else { return true }
        return false
    }

    /// The words of a link show where it goes only when they are the address itself (or just its host). Words that
    /// merely contain the host somewhere ("bank.example/?next=evil.example") do not count: the host is added.
    static func wordsAreAddress(_ words: String, host: String) -> Bool {
        let w = words.trimmingCharacters(in: .whitespacesAndNewlines).lowercased(), h = host.lowercased()
        if w == h { return true }
        guard !w.isEmpty, !w.contains(where: \.isWhitespace),
              let parts = URLComponents(string: w.contains("://") ? w : "https://" + w) else { return false }
        return parts.host?.lowercased() == h && parts.user == nil
    }
}

/// Draws markdown blocks in the app's type and colours.
struct MarkdownView: View {
    let text: String
    var size: CGFloat = 17
    /// Ticket files a name in the text may point at (opens the viewer).
    var attachments: [TicketSnapshot.Attachment] = []
    private func inline(_ s: String) -> AttributedString { MarkdownBlocks.inline(s, attachments: attachments) }

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            ForEach(Array(MarkdownBlocks.parse(text).enumerated()), id: \.offset) { _, block in view(block) }
        }.frame(maxWidth: .infinity, alignment: .leading)
    }

    @ViewBuilder private func view(_ block: MarkdownBlocks.Block) -> some View {
        switch block {
        case .heading(let s, let level):
            Text(inline(s)).themeFont(level <= 2 ? size + 3 : size, .bold).accessibilityAddTraits(.isHeader)
                .fixedSize(horizontal: false, vertical: true)
        case .paragraph(let s):
            Text(inline(s)).themeFont(size).fixedSize(horizontal: false, vertical: true)
        case .bullet(let items):
            VStack(alignment: .leading, spacing: 6) {
                ForEach(Array(items.enumerated()), id: \.offset) { _, item in
                    HStack(alignment: .firstTextBaseline, spacing: 8) {
                        Text("•").themeFont(size).foregroundStyle(Theme.muted).accessibilityHidden(true)
                        Text(inline(item)).themeFont(size).fixedSize(horizontal: false, vertical: true)
                    }
                }
            }
        case .numbered(let items, let start):
            VStack(alignment: .leading, spacing: 6) {
                ForEach(Array(items.enumerated()), id: \.offset) { n, item in
                    HStack(alignment: .firstTextBaseline, spacing: 8) {
                        Text("\(start + n).").themeFont(size).foregroundStyle(Theme.muted).monospacedDigit()
                        Text(inline(item)).themeFont(size).fixedSize(horizontal: false, vertical: true)
                    }
                }
            }
        case .quote(let s):
            HStack(spacing: 10) {
                Rectangle().fill(Theme.borderStrong).frame(width: 3)
                Text(inline(s)).themeFont(size).foregroundStyle(Theme.muted).fixedSize(horizontal: false, vertical: true)
            }.fixedSize(horizontal: false, vertical: true)
        case .code(let s):
            ScrollView(.horizontal, showsIndicators: true) {
                Text(s).font(.system(size: size - 3, design: .monospaced)).foregroundStyle(Theme.text).textSelection(.enabled)
                    .padding(12).fixedSize()
            }.background(Theme.surface, in: RoundedRectangle(cornerRadius: Theme.Radius.s, style: .continuous))
                .accessibilityIdentifier("md-code")
        case .table(let header, let rows):
            // Phone: each row is a small card, "Header: value" per line (a wide table does not fit 390 points).
            VStack(alignment: .leading, spacing: 8) {
                ForEach(Array(rows.enumerated()), id: \.offset) { _, row in
                    VStack(alignment: .leading, spacing: 4) {
                        ForEach(Array(row.enumerated()), id: \.offset) { c, cell in
                            HStack(alignment: .firstTextBaseline, spacing: 6) {
                                if c < header.count, !header[c].isEmpty {
                                    Text(header[c]).themeFont(size - 3, .semibold).foregroundStyle(Theme.muted)
                                }
                                Text(inline(cell)).themeFont(size - 1).fixedSize(horizontal: false, vertical: true)
                            }
                        }
                    }.padding(10).frame(maxWidth: .infinity, alignment: .leading)
                        .background(Theme.surface, in: RoundedRectangle(cornerRadius: Theme.Radius.s, style: .continuous))
                }
            }.accessibilityIdentifier("md-table")
        }
    }
}

/// The reader behind Details: who wrote it and when, then the whole message (draft A screens 42, 48-50).
struct MessageReaderView: View {
    let from: String
    let icon: String?
    let color: String?
    let line: String
    let text: String
    var onOpenArtifact: (String) -> Void = { _ in }
    @Environment(\.dismiss) private var dismiss

    var body: some View {
        NavigationStack {
            ScrollView {
                VStack(alignment: .leading, spacing: 0) {
                    HStack(spacing: 12) {
                        WorkspaceBadge(name: from, icon: icon, color: color, size: 40)
                        VStack(alignment: .leading, spacing: 2) {
                            Text(from).themeFont(17, .semibold)
                            Text(line).themeFont(14).foregroundStyle(Theme.muted).lineLimit(2)
                        }
                    }.padding(.horizontal, 16).padding(.vertical, 12)
                    Divider().overlay(Theme.border)
                    MarkdownView(text: text, size: 18).textSelection(.enabled).padding(16)
                        .environment(\.openURL, OpenURLAction { url in
                            guard let id = MessageLinks.viewerId(url) else { return InAppLink.follow(url) }
                            onOpenArtifact(id); return .handled
                        })
                }
            }.background(Theme.bg.ignoresSafeArea())
                .toolbar {
                    ToolbarItem(placement: .topBarLeading) {
                        Button { dismiss() } label: { Label("Back to chat", systemImage: "chevron.left").labelStyle(.titleAndIcon) }
                            .accessibilityIdentifier("reader-back")
                    }
                }
                .toolbarBackground(Theme.bg, for: .navigationBar)
        }.accessibilityIdentifier("message-reader")
    }
}
