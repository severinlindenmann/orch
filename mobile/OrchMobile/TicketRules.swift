import Foundation
import SwiftUI

extension ConversationRules {
    static func needsYouText(position n: Int, of total: Int) -> String {
        total > 1 ? "Needs your OK · \(n) of \(total)" : "Needs your OK"
    }

    /// An open question at this place: one of the older list, or a request of the feed (ORCH-5781).
    static func isOpenQuestion(index: Int, in items: [ConvItem]) -> Bool {
        let item = items[index]
        if let request = item.request { return request.needsOK }
        return item.kind == .question && item.question?.isMakeTicket != true && item.answer == nil && !isStale(index: index, in: items)
    }

    /// The person answered here and the ticket's page is still the one from before: its "Needs your OK" is old news
    /// until the workspace sends the next one (ORCH-5781). `pageAt` = the time of the page the phone shows.
    static func isAnsweredSince(_ pageAt: String, in items: [ConvItem]) -> Bool {
        guard !items.indices.contains(where: { isOpenQuestion(index: $0, in: items) }), let page = date(pageAt) else { return false }
        return items.contains { item in
            guard let s = item.request?.state, s.value == "answered", let at = s.at.flatMap(date) else { return false }
            return at >= page
        }
    }

    /// The person accepted the result here and the ticket's page is still the one from before: its "Ready for review" is
    /// old news until the workspace sends the next one (ORCH-6383). A page after that says how the ticket stands.
    static func isAcceptedSince(_ pageAt: String, in items: [ConvItem]) -> Bool {
        guard let page = date(pageAt) else { return false }
        return items.contains { $0.kind == .accepted && (date($0.at) ?? .distantPast) >= page }
    }

    static func openPosition(of id: String, in items: [ConvItem]) -> (n: Int, of: Int)? {
        let open = items.indices.filter { isOpenQuestion(index: $0, in: items) }
        guard let position = open.firstIndex(where: { items[$0].id == id }) else { return nil }
        return (position + 1, open.count)
    }

    static func answeredText(in items: [ConvItem]) -> String? {
        let questions = items.indices.filter {
            if let r = items[$0].request { return r.needsOK || r.state?.value == "answered" }   // expired or taken back: neither
            return items[$0].kind == .question && items[$0].question?.isMakeTicket != true && !isStale(index: $0, in: items)
        }
        guard !questions.isEmpty else { return nil }
        let answered = questions.filter { items[$0].answer != nil || items[$0].request?.state?.value == "answered" }.count
        return "\(answered) of \(questions.count) answered"
    }
}

struct ArtifactMention: Equatable {
    let range: Range<String.Index>
    let attachmentId: String
}

enum ArtifactMentions {
    static func attributed(_ text: String, attachments: [TicketSnapshot.Attachment]) -> AttributedString {
        var attributed = AttributedString(text)
        for mention in mentions(in: text, attachments: attachments) {
            if let range = Range(mention.range, in: attributed),
               let encoded = mention.attachmentId.addingPercentEncoding(withAllowedCharacters: .alphanumerics),
               let url = URL(string: "orch-artifact://" + encoded) {
                attributed[range].link = url
                attributed[range].foregroundColor = Theme.brand
                attributed[range].underlineStyle = .single
            }
        }
        return attributed
    }

    /// Marks the named files in text that was already formatted (markdown): the same words, now links to the viewer.
    static func mark(_ text: inout AttributedString, attachments: [TicketSnapshot.Attachment]) {
        guard !attachments.isEmpty else { return }
        let plain = String(text.characters)
        for mention in mentions(in: plain, attachments: attachments) {
            guard let range = Range(mention.range, in: text),
                  !text[range].runs.contains(where: { $0.link != nil }),
                  let encoded = mention.attachmentId.addingPercentEncoding(withAllowedCharacters: .alphanumerics),
                  let url = URL(string: "orch-artifact://" + encoded) else { continue }
            text[range].link = url
            text[range].foregroundColor = Theme.brand
            text[range].underlineStyle = .single
        }
    }

    static func attachmentId(from url: URL) -> String? {
        guard url.scheme == "orch-artifact" else { return nil }
        return String(url.absoluteString.dropFirst("orch-artifact://".count)).removingPercentEncoding
    }

    static func mentions(in text: String, attachments: [TicketSnapshot.Attachment]) -> [ArtifactMention] {
        let punctuation = Set(".,;:!?()[]\"'`")
        // Nothing to point at, or a huge text: no per-word work at all.
        let files = attachments.filter { $0.kind != "link" }
        guard !files.isEmpty, text.utf8.count <= 20_000 else { return [] }
        let names = files.map { attachment in
            (id: attachment.id, names: [attachment.name, attachment.label].compactMap { $0?.lowercased() }.filter { !$0.isEmpty })
        }
        return text.split(whereSeparator: { $0.isWhitespace }).compactMap { word in
            var start = word.startIndex
            var end = word.endIndex
            while start < end && punctuation.contains(text[start]) { start = text.index(after: start) }
            while start < end && punctuation.contains(text[text.index(before: end)]) { end = text.index(before: end) }
            let candidate = String(text[start..<end]).lowercased()
            guard candidate.contains("."), !candidate.contains("://"), !candidate.hasPrefix("//"),
                  URL(string: candidate)?.scheme == nil else { return nil }
            guard candidate.range(of: #"\.[\p{L}\p{N}]+"#, options: .regularExpression) != nil else { return nil }
            // An exact name wins over a path-suffix match that happens to come first.
            let match = names.first { $0.names.contains(candidate) } ?? names.first { file in
                file.names.contains { candidate.hasSuffix("/" + $0) || $0.hasSuffix("/" + candidate) }
            }
            guard let match else { return nil }
            return ArtifactMention(range: start..<end, attachmentId: match.id)
        }
    }
}

/// ORCH-1942: the one safe sentence under a "Not sent" bubble: why, when the phone knows it, and what to do.
/// Built from the refusal's status only; the relay's own text never reaches the screen or VoiceOver.
enum NotSentNote {
    static let generic = "Try sending this message again."
    static func text(status: Int?) -> String {
        switch status {
        case 403: "This workspace no longer takes messages from this phone. Ask its owner to add your phone again."
        case 404: "A file in it is no longer on the server. Try again uploads it once more."
        default: generic
        }
    }
    static func text(for item: OutboxItem) -> String { text(status: item.failureStatus) }
    /// What VoiceOver says for the bubble (once: the visible sentence itself is hidden from VoiceOver).
    static func spoken(_ note: String) -> String { "Not sent. \(note)" }
    /// The short banner line outside the chat: names the affected message's workspace and points to the bubble.
    static func banner(workspace: String?) -> String {
        let to = workspace.map { " to \($0)" } ?? ""
        return "A message\(to) was not sent. Open the chat to try again."
    }
    static let answer = "Your answer was not sent. Try answering again."
}

enum QueuedNote {
    static let waiting = "Waiting · will send when online"
    static func text(for item: OutboxItem?) -> String? {
        guard let item, item.sentMessageId == nil, item.failure == nil else { return nil }
        return ThrottleNote.text(for: item) ?? waiting
    }
}
