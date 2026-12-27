import Foundation

// What the person marked as read on Needs you (ORCH-6352): Read all on a workspace and "Mark as read" on a ticket take its
// entries out of the list and its red number. It is this phone's own note: nothing is answered by it, the question stays open
// on its ticket and on the computer. Opening a ticket never writes here: a question only looked at stays on the list.

struct NeedsRead: Codable, Equatable, Sendable {
    /// One entry as it was when it was read. Its words are part of it: a changed question is a new one.
    struct Mark: Codable, Equatable, Sendable { let id: String; let stamp: String }
    /// The newest last. Settled ones are not looked for: the oldest go when there are more than `limit`.
    private(set) var marks: [Mark] = []

    static let defaultsKey = "needsRead"
    static let limit = 1000

    mutating func add(_ new: [Mark]) {
        let ids = Set(new.map(\.id))
        marks = Array((marks.filter { !ids.contains($0.id) } + new).suffix(Self.limit))
    }
    mutating func remove(_ old: [Mark]) { marks.removeAll { old.contains($0) } }

    static func load(_ defaults: UserDefaults = .standard) -> NeedsRead {
        defaults.data(forKey: defaultsKey).flatMap { try? JSONDecoder().decode(NeedsRead.self, from: $0) } ?? NeedsRead()
    }
    func save(_ defaults: UserDefaults = .standard) {
        if marks.isEmpty { defaults.removeObject(forKey: Self.defaultsKey) }
        else if let data = try? JSONEncoder().encode(self) { defaults.set(data, forKey: Self.defaultsKey) }
    }

    /// The same words give the same stamp after a restart and an update (Swift's own hash does not): FNV-1a.
    static func stamp(_ words: [String]) -> String {
        var h: UInt64 = 0xcbf29ce484222325
        for byte in words.joined(separator: "\u{1f}").utf8 { h = (h ^ UInt64(byte)) &* 0x100000001b3 }
        return String(h, radix: 16)
    }
}

extension NeedsYouRules {
    static let markRead = "Mark as read"
    static let readExplain = "Reading answers nothing: these are still open on their tickets and on your computer."
    static func readLine(_ count: Int) -> String { "\(count) read, still open" }
    static func readDone(_ title: String) -> String { "\(title) is read. Nothing was answered." }

    /// What still counts, and what the person marked as read.
    static func split(_ all: List, read: NeedsRead) -> (left: List, read: List) {
        guard !read.marks.isEmpty else { return (all, List()) }
        let marks = Dictionary(read.marks.map { ($0.id, $0.stamp) }, uniquingKeysWith: { _, new in new })
        func isRead(_ m: NeedsRead.Mark) -> Bool { marks[m.id] == m.stamp }
        return (List(holds: all.holds.filter { !isRead($0.mark) }, results: all.results.filter { !isRead($0.mark) }),
                List(holds: all.holds.filter { isRead($0.mark) }, results: all.results.filter { isRead($0.mark) }))
    }
}

extension NeedsYouRules.Hold {
    var mark: NeedsRead.Mark {
        let words: [String]
        if let c = item.command { words = [c.title, c.task, c.paramsSha] }
        else if let r = item.request { words = [r.title, r.details] + r.options.map(\.label) }
        else if let q = item.question { words = [q.message.body.text] + q.message.body.options }
        else { words = [item.text] }
        return .init(id: id, stamp: NeedsRead.stamp(words))
    }
}
extension NeedsYouRules.Result {
    var conversation: ConversationID { .topic(workspace: workspace, ticket: ticket) }
    /// A new round of the review is another message with another time.
    var mark: NeedsRead.Mark { .init(id: id, stamp: NeedsRead.stamp([at])) }
}
extension NeedsYouRules.List {
    /// Its entries of one workspace, or of one chat there.
    func of(_ workspace: String, chat: ConversationID? = nil) -> NeedsYouRules.List {
        .init(holds: holds.filter { $0.conversation.workspace == workspace && (chat == nil || $0.conversation == chat) },
              results: results.filter { $0.workspace == workspace && (chat == nil || $0.conversation == chat) })
    }
    var marks: [NeedsRead.Mark] { holds.map(\.mark) + results.map(\.mark) }
    /// "<workspace>|<ticket>" of its tickets.
    var tickets: Set<String> {
        Set(holds.compactMap { h in h.conversation.ticket.map { h.conversation.workspace + "|" + $0 } } + results.map { $0.workspace + "|" + $0.ticket })
    }
}
