import Foundation

/// The filter on top of the Tickets page (ORCH-6353). The choice stays after a restart: it is the person's default, so there is
/// no setting for it.
struct TicketFilter: Codable, Equatable, Sendable {
    enum Show: String, Codable, CaseIterable, Sendable {
        case all, active, needs
        var words: String { switch self { case .all: "All"; case .active: "Active"; case .needs: NeedsYouRules.title } }
    }
    var show = Show.all
    /// Only these workspaces, in the order they were picked; empty = every one.
    var workspaces: [String] = []

    static let defaultsKey = "ticketFilter"
    static let allWorkspaces = "All workspaces", showAll = "Show all tickets"

    init(show: Show = .all, workspaces: [String] = []) { self.show = show; self.workspaces = workspaces }
    /// A word of a newer app never loses the rest of the choice.
    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        show = (try? c.decodeIfPresent(Show.self, forKey: .show)) ?? .all
        workspaces = (try? c.decodeIfPresent([String].self, forKey: .workspaces)) ?? []
    }
    static func load(_ defaults: UserDefaults = .standard) -> TicketFilter {
        defaults.data(forKey: defaultsKey).flatMap { try? JSONDecoder().decode(TicketFilter.self, from: $0) } ?? TicketFilter()
    }
    func save(_ defaults: UserDefaults = .standard) {
        if self == TicketFilter() { defaults.removeObject(forKey: Self.defaultsKey) }
        else if let data = try? JSONEncoder().encode(self) { defaults.set(data, forKey: Self.defaultsKey) }
    }

    mutating func toggle(_ workspace: String) {
        if workspaces.contains(workspace) { workspaces.removeAll { $0 == workspace } } else { workspaces.append(workspace) }
    }
    /// The picked workspaces that are on the lists now. One that was hidden or removed since filters nothing; none left = every one.
    func picked(_ shown: Set<String>) -> [String] { workspaces.filter(shown.contains) }
    func isOn(_ shown: Set<String>) -> Bool { show != .all || !picked(shown).isEmpty }

    /// `status`: nil = the phone let go of the ticket (an old finished one). `needs`: it has an entry on Needs you.
    /// Won't do counts as done (`Ticket.Status`).
    func keeps(workspace: String, status: Ticket.Status?, needs: Bool, shown: Set<String>) -> Bool {
        guard shown.contains(workspace) else { return false }
        let only = picked(shown)
        guard only.isEmpty || only.contains(workspace) else { return false }
        switch show {
        case .all: return true
        case .active: return status != nil && status != .done
        case .needs: return needs
        }
    }

    /// "Active · Pilatus and Home"
    func words(_ shown: Set<String>, name: (String) -> String) -> String {
        let names = TicketFindRules.names(picked(shown).map(name))
        return [show == .all ? "" : show.words, names].filter { !$0.isEmpty }.joined(separator: " · ")
    }
    static func hides(_ count: Int, by words: String) -> String {
        "The filter \(words) hides \(count == 1 ? "1 ticket" : "\(count) tickets")."
    }
}

extension AppModel {
    /// The Tickets page as it stands: hidden workspaces are never on it, the filter thins out the rest.
    struct TicketTabPage { var pins: [PinnedTicket] = []; var recent: [Ticket] = []; var hiddenByFilter = 0 }

    func ticketPage(_ limit: Int = TicketTabRules.recentStep) -> TicketTabPage {
        let shown = Set(shownWorkspaces.map(\.id)), f = ticketFilter
        guard f.isOn(shown) else { return TicketTabPage(pins: shownPins, recent: recentTickets(limit)) }
        let needs = f.show == .needs ? needsYou.tickets : []
        let pins = shownPins.filter { p in f.keeps(workspace: p.workspace, status: ticket(p.workspace, p.ticket)?.status, needs: needs.contains(p.id), shown: shown) }
        let recent = recentTickets(limit) { t in
            f.keeps(workspace: t.workspace, status: t.status, needs: t.ticket.map { needs.contains(t.workspace + "|" + $0) } ?? false, shown: shown)
        }
        // counted only when there is nothing to show: then the page says what hides the rest
        let hidden = pins.isEmpty && recent.isEmpty ? shownPins.count + recentTickets(.max).count : 0
        return TicketTabPage(pins: pins, recent: recent, hiddenByFilter: hidden)
    }
}
