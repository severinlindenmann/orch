import Foundation

// The Tickets tab (ORCH-5923): the tickets the person pinned on this phone, then the recent ones of all workspaces.
// This file is the pure part and the pins; Views/TicketsView.swift shows it.

/// A pinned ticket. Its title is kept, so it stays listed and opens after the phone let go of the ticket itself.
struct PinnedTicket: Codable, Equatable, Sendable, Identifiable {
    var workspace: String
    var ticket: String
    var key: String?
    var title: String
    var id: String { workspace + "|" + ticket }
}

enum TicketTabRules {
    static let title = "Tickets"
    static let searchPlaceholder = "Search tickets"
    static let pinned = "Pinned", recent = "Recent", onThisPhone = "On this phone"
    static let empty = "No tickets yet."
    static let pin = "Pin this ticket", unpin = "Unpin"
    /// How many recent tickets are listed at once; the next ones come when the end of the list is reached.
    static let recentStep = 30

    static let defaultsKey = "ticketPins"
    static func load(_ defaults: UserDefaults = .standard) -> [PinnedTicket] {
        defaults.data(forKey: defaultsKey).flatMap { try? JSONDecoder().decode([PinnedTicket].self, from: $0) } ?? []
    }
    static func save(_ pins: [PinnedTicket], _ defaults: UserDefaults = .standard) {
        if pins.isEmpty { defaults.removeObject(forKey: defaultsKey) }
        else { defaults.set(try? JSONEncoder().encode(pins), forKey: defaultsKey) }
    }

    /// Newest first, across all workspaces: no pinned one (it is above), no chat without a ticket, none twice and none the
    /// person deleted on this phone since its last change.
    static func recentTickets(_ tickets: [Ticket], pins: [PinnedTicket], erased: [String: String], limit: Int = recentStep) -> [Ticket] {
        var seen = Set(pins.map(\.id)), out: [Ticket] = []
        // a plain loop: a lazy filter runs its test more than once, and this one remembers what it saw
        for t in tickets.sorted(by: { ($0.at, $1.id) > ($1.at, $0.id) }) where out.count < limit {
            guard let id = t.ticket, t.at > (erased[ReadState.ticketKey(t.workspace, id)] ?? "") else { continue }
            if seen.insert(t.workspace + "|" + id).inserted { out.append(t) }
        }
        return out
    }

    /// The state in a few words: a finished ticket says only how it ended, not the start of its last message.
    static func state(_ t: Ticket) -> String {
        guard t.status == .done else { return t.stateLine }
        return t.kind == "failure" ? "Did not work" : t.kind == "stopped" ? "Stopped" : "Done"
    }

    /// "PIL-31 · Pilatus · Working on it"
    static func line(key: String?, workspace: String, state: String, time: String = "") -> String {
        [key ?? "", workspace, state, time].filter { !$0.isEmpty }.joined(separator: " · ")
    }
}

extension AppModel {
    func recentTickets(_ limit: Int = TicketTabRules.recentStep) -> [Ticket] {
        // straight from the tickets (ORCH-6217): the chat rows also count what is unread in every chat, which no line here says
        let data = chatData, known = Set(shownWorkspaces.map(\.id))   // not those hidden on this phone (ORCH-6215)
        return TicketTabRules.recentTickets(data.tickets.filter { known.contains($0.workspace) }, pins: shownPins, erased: data.erased, limit: limit)
    }

    func isPinned(_ workspaceId: String, _ ticketId: String) -> Bool {
        ticketPins.contains { $0.workspace == workspaceId && $0.ticket == ticketId }
    }

    /// The phone lets go of old finished tickets (ORCH-5789): the pin brings the short line back, and Load on open asks
    /// the computer for the page.
    func learnPin(_ p: PinnedTicket) {
        learnFound(FoundTicket(workspace: p.workspace, ticket: p.ticket, key: p.key, title: p.title, status: "done", at: ""))
    }

    /// The newest pin is the first one.
    func togglePin(_ workspaceId: String, _ ticketId: String) {
        if isPinned(workspaceId, ticketId) { ticketPins.removeAll { $0.workspace == workspaceId && $0.ticket == ticketId }; return }
        let t = ticket(workspaceId, ticketId)
        ticketPins.insert(PinnedTicket(workspace: workspaceId, ticket: ticketId, key: t?.key, title: t?.displayTitle ?? "Ticket"), at: 0)
    }
}
