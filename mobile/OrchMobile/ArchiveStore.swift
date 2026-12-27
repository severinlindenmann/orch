import Foundation

/// Phone-local archive, delete and auto-archive of chats (PLAN-A section 2). Nothing here reaches the relay or the workspace.
/// A chat key is `ReadState.key(id)`. Every stamp is the chat's latest item/update time (`lastAt`) when the person acted, so newer
/// activity brings an archived chat back without any event handling: a chat is archived only while its latest activity is not newer
/// than the stamp.
struct ArchiveStore: Codable, Equatable, Sendable {
    /// Archived by hand: key -> latest item/update time at that moment.
    var manual: [String: String] = [:]
    /// Moved back by hand: auto-archive leaves the chat alone until a newer message arrives.
    var kept: [String: String] = [:]
    /// "Delete" on this phone: messages up to this time are hidden.
    var erased: [String: String] = [:]
    /// Auto-archive after N days (3, 7, 14, 30); 0 = off.
    var autoDays = 0

    static let dayChoices = [3, 7, 14, 30]
    static let defaultsKey = "chatArchive"

    static func load(_ defaults: UserDefaults = .standard) -> ArchiveStore {
        defaults.data(forKey: defaultsKey).flatMap { try? JSONDecoder().decode(ArchiveStore.self, from: $0) } ?? ArchiveStore()
    }
    func save(_ defaults: UserDefaults = .standard) {
        if let data = try? JSONEncoder().encode(self) { defaults.set(data, forKey: Self.defaultsKey) }
    }

    /// `status` is nil for General, which is always there (ORCH-6216): it is never archived, not by hand and not by a mark
    /// an older app left. Only its old messages are (`GeneralArchive`). `muted`: a muted workspace's archived chat stays archived.
    func isArchived(key: String, status: TopicStatus?, lastAt: String?, muted: Bool, now: Date = Date()) -> Bool {
        guard status != nil else { return false }
        let last = lastAt ?? ""
        if let stamp = manual[key], muted || stamp >= last { return true }
        guard autoDays > 0, status == .done, let date = ShellTime.date(lastAt) else { return false }
        if let stamp = kept[key], stamp >= last { return false }
        return now.timeIntervalSince(date) >= Double(autoDays) * 86_400
    }

    mutating func archive(_ key: String, lastAt: String?) { manual[key] = lastAt ?? ""; kept[key] = nil }
    mutating func moveBack(_ key: String, lastAt: String?) { manual[key] = nil; kept[key] = lastAt ?? "" }
    mutating func erase(_ key: String, upTo at: String) { erased[key] = at; manual[key] = nil; kept[key] = nil }
    func erasedUpTo(_ key: String) -> String? { erased[key] }

    /// Delete is offered for finished ticket chats only (an open ticket's chat is derived from the ticket and would
    /// reappear; General is always there).
    static func canDelete(_ status: TopicStatus?) -> Bool {
        guard let status else { return false }
        return status == .done || status == .dropped || status == .stopped || status == .didntWork
    }
}

/// One archived chat in the "Archived" list.
struct ArchivedChat: Identifiable, Equatable, Sendable {
    let id: ConversationID
    let workspaceId: String
    let title: String
    let status: TopicStatus?
    let lastAt: String?
    let byHand: Bool
}

extension ArchiveStore {
    /// Splits the ticket chats of one workspace into what the list shows and what is archived. General is always shown.
    func split(_ summary: WorkspaceSummary, now: Date = Date()) -> (topics: [TopicSummary], archived: [ArchivedChat]) {
        let muted = summary.isMuted, ws = summary.id
        var shown: [TopicSummary] = [], archived: [ArchivedChat] = []
        for topic in summary.topics {
            // A topic the workspace has not acked yet cannot be archived.
            let key = ReadState.key(topic.id)
            if !topic.isStarting, isArchived(key: key, status: topic.status, lastAt: topic.lastAt, muted: muted, now: now) {
                archived.append(ArchivedChat(id: topic.id, workspaceId: ws, title: topic.title,
                                             status: topic.status, lastAt: topic.lastAt, byHand: manual[key] != nil))
            } else { shown.append(topic) }
        }
        return (shown, archived.sorted { ($0.lastAt ?? "") > ($1.lastAt ?? "") })
    }
}

/// Old messages of the General chat (ORCH-6216). The chat stays; with "Archive old chats automatically" on, its messages
/// of N days and older move behind "Older messages". Worked out from the messages each time and never stored: a phone
/// with a wrong clock shows them again as soon as the clock is right.
enum GeneralArchive {
    /// The newest time that counts as old: N x 24 hours before now, the same rule as for finished chats (exactly 3 days is
    /// old; summer and winter time change nothing). nil = the setting is off.
    static func cutoff(days: Int, now: Date) -> String? {
        days > 0 ? SharedISO.iso.string(from: now.addingTimeInterval(-Double(days) * 86_400)) : nil
    }
    /// Times are UTC in one format, so they compare as text, to the second (no date is parsed: a chat can hold thousands).
    static func isOld(_ at: String, _ cutoff: String) -> Bool { at.prefix(19) <= cutoff.prefix(19) }

    /// Never archived, however old: a question or card still open, a text of this phone the computer does not have yet,
    /// something unread.
    static func stays(_ item: ConvItem, openQuestions: Set<String>, unread: (ConvItem) -> Bool) -> Bool {
        switch item.kind {
        case .question: if openQuestions.contains(item.id) { return true }
        case .command: if item.command?.isOpen == true { return true }
        case .request: if item.request?.needsOK == true { return true }
        case .message, .accepted: break
        }
        switch item.receipt {
        case .queued, .sent, .failed: return true
        case .delivered, .started, .read, nil: return unread(item)
        }
    }
}

/// What the open General chat draws: the messages that are not archived, and of those the newest `step` first; more join
/// at the top as the person scrolls up. A plain box (noting something here draws nothing). While the chat is open nothing
/// it showed goes away: the time the archive starts at, the read marks and the exceptions stay as they were at the start,
/// until the day or the setting changes.
final class GeneralWindow {
    static let step = 60
    /// How many the chat opens with: more than any phone shows, few enough to stand there at once.
    static let opening = 24
    struct Slice: Equatable {
        var items: [ConvItem] = []
        /// More messages are on this phone above the first one shown.
        var more = false
        /// How many of the loaded messages are archived.
        var archived = 0
        var cutoff: String?
    }
    private var key: String?
    private var cutoff: String?
    private var unread: (ConvItem) -> Bool = { _ in false }
    private var kept = Set<String>()
    private var first: (row: String, at: String)?
    private var source: [ConvItem] = []
    private var open = Set<String>()
    private var shown: [ConvItem] = []

    /// `all`: the chat's messages, oldest first.
    func slice(_ all: [ConvItem], chat: String, days: Int, today: String, now: Date, openQuestions: Set<String>, read: ReadState) -> Slice {
        let key = "\(chat)|\(days)|\(today)"
        if key != self.key {
            if self.key?.hasPrefix(chat + "|") != true { first = nil }
            self.key = key; kept = []; source = []; shown = []
            cutoff = GeneralArchive.cutoff(days: days, now: now)
            unread = read.unreadTest(chat)
        }
        if all != source || openQuestions != open {   // the same list is one pointer check
            source = all; open = openQuestions
            guard let cutoff else { shown = all; return cut() }
            let start = all.firstIndex { !GeneralArchive.isOld($0.at, cutoff) } ?? all.count
            let stay = all[..<start].filter { kept.contains($0.rowID) || GeneralArchive.stays($0, openQuestions: openQuestions, unread: unread) }
            kept.formUnion(stay.map(\.rowID))
            shown = stay + all[start...]
        }
        return cut()
    }

    private func cut() -> Slice {
        guard !shown.isEmpty else { first = nil; return Slice(archived: source.count, cutoff: cutoff) }
        var from = max(0, shown.count - Self.opening)
        if let first, let i = shown.lastIndex(where: { $0.rowID == first.row }) ?? shown.firstIndex(where: { $0.at >= first.at }) { from = min(i, from) }
        first = (shown[from].rowID, shown[from].at)
        return Slice(items: Array(shown[from...]), more: from > 0, archived: source.count - shown.count, cutoff: cutoff)
    }

    /// The person reached the top: `step` more. The row that was first is returned, to keep the place.
    func grow() -> String? {
        guard let old = first, let i = shown.lastIndex(where: { $0.rowID == old.row }), i > 0 else { return nil }
        let from = max(0, i - Self.step)
        first = (shown[from].rowID, shown[from].at)
        return old.row
    }
    /// Opens the window up to one message (a question tapped elsewhere). False: it is not in what the chat shows.
    func reach(_ id: String) -> Bool {
        guard let i = shown.lastIndex(where: { $0.id == id }) else { return false }
        if let f = first, let now = shown.lastIndex(where: { $0.rowID == f.row }), now <= i { return true }
        first = (shown[i].rowID, shown[i].at)
        return true
    }
}
