import Foundation
#if canImport(UIKit)
import UIKit
#endif

// Read all (ORCH-6215): every chat of one workspace is read. On this phone at once; the person's other devices hear of
// it when the Undo is over, because a read mark never moves back there.

/// One Read all that can still be taken back: the marks as they were and as Read all set them.
struct ReadAllUndo {
    let workspace: String
    let before: [String: String]
    let after: [String: String]
    let chats: Set<String>
    /// What an earlier Read all still had to tell of these chats: Undo leaves that to be told.
    let waiting: [String: Int]
}

extension ReadState {
    /// "g:<ws>" and "t:<ws>|<ticket>" back to the chat; nil for the other keys (groups, sequence marks).
    static func conversation(ofKey key: String) -> ConversationID? {
        if key.hasPrefix("g:") { return .general(workspace: String(key.dropFirst(2))) }
        guard key.hasPrefix("t:"), let bar = key.firstIndex(of: "|") else { return nil }
        return .topic(workspace: String(key[key.index(key.startIndex, offsetBy: 2)..<bar]), ticket: String(key[key.index(after: bar)...]))
    }
    /// The marks Read all changed go back; a chat the person read further since then keeps its newer mark.
    func takingBack(_ u: ReadAllUndo) -> ReadState {
        var marks = seen
        for (key, value) in u.after where marks[key] == value { marks[key] = u.before[key] }
        return ReadState(seen: marks)
    }
}

extension AppModel {
    static let readAllKey = "readAllWaiting"

    /// Marks every chat of the workspace read, its Spaces' and group chats too. False = nothing was unread.
    @discardableResult
    func readAll(_ workspace: String) -> Bool {
        endReadAllUndo()
        guard let summary = allWorkspaceSummaries.first(where: { $0.id == workspace }) else { return false }
        var chats = ([summary.general.unread > 0 ? summary.general.id : nil] + summary.topics.map { $0.unread > 0 ? $0.id : nil }).compactMap { $0 }
        chats += spaceChats.filter { $0.hasPrefix(workspace + "|") }
            .map { ConversationID.topic(workspace: workspace, ticket: String($0.dropFirst(workspace.count + 1))) }.filter { unread($0) > 0 }
        let before = readState
        var r = before, waiting: [String: Int] = [:]
        let news = TicketNewsRules.unseen(settings.ticketNews)
        for id in chats {
            let key = ReadState.key(id), items = conversationItems(id)
            waiting[key] = news[key] ?? 0
            if let last = ReadRules.readUpTo(items.map { ($0.id, $0.at, $0.incoming) }, atBottom: true) { r.markRead(key, upTo: last) }
            if case .general = id, let seq = items.compactMap(\.seq).max() { r.markSequenceRead(key, upTo: seq) }
        }
        for g in groups.groups where g.key.host == workspace {
            let key = GroupRoomRules.readKey(g), items = GroupRoomRules.readItems(g)
            guard before.unread(key, in: items) > 0, let last = items.filter(\.incoming).map(\.at).max() else { continue }
            r.markRead(key, upTo: last)
            if let t = g.ticket { let k = ReadState.ticketKey(workspace, t); waiting[k] = waiting[k] ?? news[k] ?? 0 }   // the same chat (ORCH-3018)
        }
        guard r != before || !waiting.isEmpty else { return false }
        haptic(.tick)
        let after = r.seen.filter { before.seen[$0.key] != $0.value }
        readAllUndo = ReadAllUndo(workspace: workspace, before: before.seen, after: after, chats: Set(waiting.keys),
                                  waiting: readAllWaiting.filter { waiting[$0.key] != nil })
        setReadState(r)
        readAllWaiting.merge(waiting) { _, new in new }   // kept on disk: told also when the app ends right now
        readAllTimer = Task { [weak self, readAllDelay] in
            try? await Task.sleep(for: readAllDelay)
            guard !Task.isCancelled, let self else { return }
            self.endReadAllUndo()
            await self.sendReadAll()
        }
        return true
    }

    func undoReadAll() {
        guard let u = readAllUndo else { return }
        readAllTimer?.cancel(); readAllTimer = nil; readAllUndo = nil
        haptic(.light)
        setReadState(readState.takingBack(u))
        readAllWaiting = readAllWaiting.filter { !u.chats.contains($0.key) }.merging(u.waiting) { _, old in old }
    }

    /// The Undo is over: the notifications already shown go too.
    private func endReadAllUndo() {
        guard let u = readAllUndo else { return }
        readAllTimer?.cancel(); readAllTimer = nil; readAllUndo = nil
        PushClear.clear(workspace: u.workspace)
    }

    /// Tells the workspaces and the relay, one chat after the other. What does not get through (no connection, a busy
    /// relay) stays and goes with the next refresh.
    func sendReadAll() async {
        guard !readAllWaiting.isEmpty, feedOn != nil || readsV2 || useMock else { return }
        await readAllFlight.run { [weak self] in await self?.sendReadAllPass() }
    }
    private func sendReadAllPass() async {
        let generation = dataGeneration
        for (key, count) in readAllWaiting.sorted(by: { $0.key < $1.key }) where readAllUndo?.chats.contains(key) != true {
            guard let id = ReadState.conversation(ofKey: key) else { readAllWaiting[key] = nil; continue }
            if let mark = readMark(workspace: id.workspace, ticket: id.ticket, seenOnly: true) {
                do { try await sendDevice(mark.message); if generation == dataGeneration { rememberReadMark(mark) } }
                catch { if Self.isRetryable(error) { return } }   // a refused mark is not sent again
            }
            guard generation == dataGeneration else { return }
            if count > 0, let t = id.ticket, let n = ticketNews(id.workspace, t), n.unseen <= count {
                do {
                    let list = try await relayClient.setTicketNews(workspace: id.workspace, ticket: t, .seen)
                    guard generation == dataGeneration else { return }
                    setTicketNews(list)
                } catch { if Self.isRetryable(error) { return } }
            }
            if readAllUndo?.chats.contains(key) != true { readAllWaiting[key] = nil }
        }
    }

    /// The app leaves the screen: the Undo is over and the marks go now.
    func sendReadAllNow() {
        endReadAllUndo()
        guard !readAllWaiting.isEmpty else { return }
        #if canImport(UIKit)
        let holder = BackgroundTaskHolder()
        holder.id = UIApplication.shared.beginBackgroundTask(withName: "orch-read-all") { MainActor.assumeIsolated { holder.end() } }
        #endif
        Task { [weak self] in
            await self?.sendReadAll()
            #if canImport(UIKit)
            holder.end()
            #endif
        }
    }

    /// News Read all took in and the relay does not know yet do not count as unread; newer ones do.
    func newsLeft(_ news: [String: Int]) -> [String: Int] {
        readAllWaiting.isEmpty ? news : news.filter { $0.value > readAllWaiting[$0.key] ?? 0 }
    }
}
