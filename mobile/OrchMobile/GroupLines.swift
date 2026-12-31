import Foundation

/// The lines of a group between workspaces that came through the one feed (orch.msg/2 to `person`, ORCH-6756), in the
/// form the groups, the ticket chats and the lists read. Since 2 December a workspace sends a group's line only this way,
/// so without this no group showed on the phone. `V2Fold.notes` holds only what passed FeedCheck, so every line here did.
/// The same reading as the web app (relay/web/app/rules.js `groupItems`); shared examples:
/// contracts/vectors/group-feed-v1.json.
struct GroupLines {
    /// The group lines, newest first, like the older list of texts.
    private(set) var lines: [PhoneMessage] = []
    /// Everything else a workspace told its person, unchanged. A line whose group this app cannot read stays here: it
    /// still shows as a line of its ticket.
    private(set) var plain: [V2Message] = []
    private var notes: [String: V2Message] = [:]
    private var known: [String: (note: V2Message, line: PhoneMessage)] = [:]

    /// Takes the feed's notes; true when a group line came, changed or went.
    mutating func read(_ new: [String: V2Message]) -> Bool {
        guard new != notes else { return false }
        notes = new
        var next: [String: (note: V2Message, line: PhoneMessage)] = [:], rest: [V2Message] = []
        for (id, note) in new {
            if let old = known[id], old.note == note { next[id] = old }
            else if let line = Self.line(note) { next[id] = (note, line) }
            else { rest.append(note) }
        }
        known = next
        if rest != plain { plain = rest }
        let sorted = next.values.map(\.line).sorted { Self.newer($0, $1) }
        guard sorted != lines else { return false }
        lines = sorted
        return true
    }

    /// One note as a text of its group; nil when it is no group line or the group in it cannot be read.
    static func line(_ m: V2Message) -> PhoneMessage? {
        guard m.kind == "message", let raw = m.raw["body"], raw["group"]?.object != nil,
              let data = try? JSONEncoder().encode(raw),
              var body = try? JSONCoding.decoder.decode(TextBody.self, from: data), body.group != nil else { return nil }
        body.text = text(summary: m.summary, details: m.details)
        return PhoneMessage(message: TextMessage(id: m.id, from: m.from, to: m.to, type: "text", createdAt: m.createdAt,
                                                 ticket: m.ticketId, body: body, key: m.ticketKey, replyTo: m.replyTo),
                            workspaceName: m.workspaceName ?? m.fromName ?? "Workspace")
    }

    /// What a workspace writes as the summary of a line without words (a group was created, a member joined; onesend.py).
    /// Never shown to a person.
    static let noText = "(no text)"

    /// The words as they were written: the summary and what the sender left of the text. A summary that was cut (it ends
    /// in "…") stands whole in the details.
    static func text(summary: String, details: String?) -> String {
        guard let details, !details.isEmpty else { return summary == noText ? "" : summary }
        return summary.hasSuffix("…") ? details : summary + "\n" + details
    }

    /// The older list and the feed's lines as one list, newest first. A line that is on both stands once.
    static func merged(_ messages: [PhoneMessage], _ lines: [PhoneMessage]) -> [PhoneMessage] {
        guard !lines.isEmpty else { return messages }
        let listed = Set(messages.map(\.id))
        var rest = lines.filter { !listed.contains($0.id) }[...]
        var out: [PhoneMessage] = []
        out.reserveCapacity(messages.count + rest.count)
        for m in messages {
            while let first = rest.first, first.message.createdAt > m.message.createdAt { out.append(rest.removeFirst()) }
            out.append(m)
        }
        return out + rest
    }

    /// When and in which order `GroupStore.build` takes the feed's lines. A start reads the whole feed at once, so "seen
    /// now" would hold back every line after a gap for ten minutes and count old groups as made this hour: a line counts
    /// from when it was written, never later than when it came. Lines of one group go in the group's own order.
    static func place(_ lines: [PhoneMessage], after count: Int, seen: inout [String: Date], arrival: inout [String: Int]) {
        let oldest = lines.reversed().filter { arrival[$0.id] == nil && $0.message.body.group != nil }
        func key(_ m: PhoneMessage) -> GroupKey { GroupKey(host: m.message.body.group!.host, id: m.message.body.group!.id) }
        var waiting = Dictionary(grouping: oldest, by: key).mapValues { group in
            group.sorted {
                ($0.message.body.group?.seq ?? Int.max, $0.message.createdAt, $0.id) < ($1.message.body.group?.seq ?? Int.max, $1.message.createdAt, $1.id)
            }[...]
        }
        for (offset, slot) in oldest.enumerated() {
            guard let m = waiting[key(slot)]?.popFirst() else { continue }
            arrival[m.id] = count + offset
            if let written = ConversationRules.date(m.message.createdAt) { seen[m.id] = min(seen[m.id] ?? written, written) }
        }
    }

    private static func newer(_ a: PhoneMessage, _ b: PhoneMessage) -> Bool {
        (a.message.createdAt, a.message.body.group?.seq ?? 0, a.id) > (b.message.createdAt, b.message.body.group?.seq ?? 0, b.id)
    }
}

/// Both parts of the texts the app shows: the older list and the group lines of the feed (AppModel.texts).
struct TextSources: Equatable { var messages: [PhoneMessage]; var lines: [PhoneMessage] }

extension RequestCard {
    /// A member's allow question for a task of a group, as it comes on the feed (ORCH-6785), in the form
    /// `GroupStore.approvalCard` checks: the same rule as for one of the older list. nil = no such question, or its
    /// workspace does not name the group.
    var groupQuestion: Question? {
        guard forPerson, message.ticketOwner == owner, let body = message.raw["body"], body["allow_question"] == .bool(true),
              let host = body["group_ref"]?["host"]?.string, let group = body["group_ref"]?["id"]?.string else { return nil }
        let asked = QuestionBody(questionId: body["question_id"]?.string ?? "", title: nil, text: GroupLines.text(summary: message.summary, details: message.details),
                                 options: options.map(\.label), recommended: nil, scope: body["scope"]?.string, allowQuestion: true,
                                 groupRef: GroupRef(host: host, id: group))
        return Question(message: QuestionMessage(schema: V2.schema, id: id, from: owner, to: message.to, type: "question", createdAt: message.createdAt,
                                                 ticket: message.ticketId, body: asked, key: message.ticketKey), workspaceName: message.workspaceName ?? "Workspace")
    }
}

extension V2Message {
    /// A group line this app cannot read as one (a newer form): who wrote it, so it never shows as the host's own words.
    /// "you" for the person's own, a workspace id for another member, nil when the host wrote it or it is no group line.
    var groupWriter: String? {
        guard let body = raw["body"], body["group"] != nil else { return nil }
        if body["by"]?.string == "you" { return "you" }
        guard let ws = body["origin"]?["from"]?.string ?? body["by"]?.string, ws.hasPrefix("ws_"), ws != from else { return nil }
        return ws
    }
}
