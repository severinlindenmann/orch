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

/// The filter of the Tickets page (ORCH-6353). The one chosen last stays, also after a restart: that is the person's
/// default, with nothing else to set. It filters the recent tickets; pinned ones are picked by hand and always show.
enum TicketFilter: String, CaseIterable, Identifiable, Sendable {
    case all, open, needsYou, review, working, done
    static let defaultsKey = "ticketFilter"
    static let empty = "No tickets with this filter."
    var id: String { rawValue }
    /// The words of the rows' own status line.
    var title: String {
        switch self {
        case .all: "All"
        case .open: "Open"
        case .needsYou: TopicStatus.waitingOnYou.label
        case .review: TopicStatus.review.label
        case .working: TopicStatus.working.label
        case .done: TopicStatus.done.label
        }
    }
    func keeps(_ status: Ticket.Status) -> Bool {
        switch self {
        case .all: true
        case .open: status != .done
        case .needsYou: status == .needsYou
        case .review: status == .review
        case .working: status == .working
        case .done: status == .done
        }
    }
}

enum TicketTabRules {
    static let title = "Tickets"
    static let searchPlaceholder = "Search tickets"
    static let pinned = "Pinned", onThisPhone = "On this phone"
    static let empty = "No tickets yet."
    static let newTicket = "New ticket"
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

    /// One day of the list: its heading and its tickets, newest first (owner's pick on ORCH-6217).
    struct Day: Identifiable, Equatable {
        let id: String
        let heading: String
        var tickets: [Ticket]
    }
    /// The recent tickets (newest first) by the day of their last change.
    static func days(_ recent: [Ticket], now: Date = Date(), calendar: Calendar = .current) -> [Day] {
        var out: [Day] = []
        for t in recent {
            let heading = ShellTime.date(t.at).map { ShellTime.heading($0, now: now, calendar: calendar) } ?? "Earlier"
            if out.last?.heading == heading { out[out.count - 1].tickets.append(t) }
            else { out.append(Day(id: "\(out.count)-\(heading)", heading: heading, tickets: [t])) }
        }
        return out
    }

    /// "PIL-31 · Pilatus"; with the largest letters the time stands here too.
    static func line(key: String?, workspace: String, time: String = "") -> String {
        [key ?? "", workspace, time].filter { !$0.isEmpty }.joined(separator: " · ")
    }
}

extension AppModel {
    func recentTickets(_ limit: Int = TicketTabRules.recentStep, filter: TicketFilter = .all) -> [Ticket] {
        // straight from the tickets (ORCH-6217): the chat rows also count what is unread in every chat, which no line here says
        let data = chatData, known = Set(shownWorkspaces.map(\.id))   // not those hidden on this phone (ORCH-6215)
        return TicketTabRules.recentTickets(data.tickets.filter { known.contains($0.workspace) && filter.keeps($0.status) }, pins: shownPins, erased: data.erased, limit: limit)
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
