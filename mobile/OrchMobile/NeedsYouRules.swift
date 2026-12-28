import Foundation

/// The Needs you list (ORCH-5922, owner pick 25 Dec): what waits for the person in every workspace. What holds up
/// work comes first (questions, requests and commands), then results to check; the oldest first in both.
enum NeedsYouRules {
    static let title = "Needs you"
    static let holdsTitle = "Holds up work"
    static let resultsTitle = "Results to check"
    static let empty = "Nothing needs you."
    static let openResult = "Open the result"
    static let openFull = "Open in full"
    static let notSent = "Your Accept was not sent. Try again."

    /// One card that holds up work: the chat it is in and the chat's own item (the card is drawn from it).
    struct Hold: Equatable, Identifiable {
        let conversation: ConversationID
        let item: ConvItem
        var id: String { item.id }
        var kind: String { item.command != nil || item.question?.isAllow == true ? "Permission" : "Question" }
        /// The Space its ticket is in (ORCH-4228).
        var space: SpaceRef? { item.space }
    }

    /// One finished result that waits for a look. It opens its ticket chat, where Accept and Ask for changes are.
    struct Result: Equatable, Identifiable {
        let id: String
        let workspace: String
        let ticket: String
        let key: String?
        let title: String
        let at: String
    }

    struct List: Equatable {
        var holds: [Hold] = []
        var results: [Result] = []
        var count: Int { holds.count + results.count }
        /// The cards on screen, in order: what the slide-in animation follows.
        var ids: [String] { holds.map(\.id) + results.map(\.id) }
    }

    /// The chats that may hold something open. `known`: the workspaces on this phone.
    static func candidates(questions: [Question], answers: [String: String], requests: [RequestCard], commands: [CommandCard],
                           known: Set<String>) -> Set<ConversationID> {
        var out = Set<ConversationID>()
        for q in questions where !q.isReview && !q.isMakeTicket && answers[q.id] == nil {
            let ws = q.message.from
            out.insert(q.message.ticket.map { .topic(workspace: ws, ticket: $0) } ?? .general(workspace: ws))
        }
        for r in requests where r.needsOK { out.insert(V2Place.conversation(r.message, workspaces: known)) }
        for c in commands where c.isOpen { out.insert(V2Place.conversation(c, workspaces: known)) }
        return out
    }

    /// The open cards of those chats, by the chat's own rule (an answered, finished or outdated one is not open).
    /// `answered`: requests this phone already answered and the workspace has not closed yet.
    static func holds(_ chats: [(ConversationID, [ConvItem])], known: Set<String>, answered: Set<String>) -> [Hold] {
        var seen = Set<String>(), out: [Hold] = []
        for (chat, items) in chats where known.contains(chat.workspace) {
            for index in items.indices {
                let item = items[index]
                let open = item.command.map(\.isOpen) ?? ConversationRules.isOpenQuestion(index: index, in: items)
                guard open, !answered.contains(item.id), seen.insert(item.id).inserted else { continue }
                out.append(Hold(conversation: chat, item: item))
            }
        }
        return out.sorted { ($0.item.at, $0.id) < ($1.item.at, $1.id) }
    }

    /// The results to check: the open review questions and review requests, one per ticket (the newest round).
    static func results(questions: [Question], answers: [String: String], requests: [RequestCard], answered: Set<String>,
                        known: Set<String>, ticket: (String, String) -> (title: String, key: String?)?) -> [Result] {
        var newest: [String: (id: String, ws: String, ticket: String, key: String?, title: String?, at: String)] = [:]
        func take(_ id: String, _ ws: String, _ t: String, _ key: String?, _ title: String?, _ at: String) {
            guard known.contains(ws) else { return }
            if let old = newest[ws + "|" + t], (old.at, old.id) >= (at, id) { return }
            newest[ws + "|" + t] = (id, ws, t, key, title, at)
        }
        for q in questions where q.isReview && answers[q.id] == nil {
            guard let t = q.message.ticket else { continue }
            take(q.id, q.message.from, t, q.message.key, q.message.body.title, q.message.createdAt)
        }
        for r in requests where r.isReview && r.isOpen && !answered.contains(r.id) {
            guard let t = r.message.ticketId else { continue }
            take(r.id, r.owner, t, r.message.ticketKey, r.title, r.message.createdAt)
        }
        return newest.values.map { n in
            let known = ticket(n.ws, n.ticket)
            return Result(id: n.id, workspace: n.ws, ticket: n.ticket, key: n.key ?? known?.key,
                          title: known?.title ?? n.title ?? "Result", at: n.at)
        }.sorted { ($0.at, $0.id) < ($1.at, $1.id) }
    }

    /// "Question · Pilatus · PIL-44": the card's first line.
    static func place(_ kind: String, workspace: String, key: String?, time: String = "") -> String {
        [kind, workspace, key ?? "", time].filter { !$0.isEmpty }.joined(separator: " · ")
    }
}

extension AppModel {
    /// What the list and its red number show: what waits for the person and was not marked as read here (ORCH-6352).
    var needsYou: NeedsYouRules.List { needsSplit.left }
    var needsSplit: (left: NeedsYouRules.List, read: NeedsYouRules.List) { NeedsYouRules.split(needsOpen, read: needsRead) }
    /// Everything that waits for the person, from every workspace, read or not.
    var needsOpen: NeedsYouRules.List {
        let known = Set(workspaces.map(\.id)), shown = Set(shownWorkspaces.map(\.id))
        let requests = Array(v2.requests.values)
        let answered = Set(v2Accepted.keys)
        let chats = NeedsYouRules.candidates(questions: questions, answers: answers, requests: requests,
                                             commands: Array(v2.commands.values), known: known)
        return NeedsYouRules.List(
            holds: NeedsYouRules.holds(chats.filter { shown.contains($0.workspace) }.map { ($0, conversationItems($0)) }, known: shown,
                                       answered: answered),
            results: NeedsYouRules.results(questions: questions, answers: answers, requests: requests, answered: answered,
                                           known: shown) { ws, t in self.ticket(ws, t).map { ($0.displayTitle, $0.key) } })
    }
}
