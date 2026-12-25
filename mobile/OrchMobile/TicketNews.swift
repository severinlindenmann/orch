import Foundation

/// News of a ticket (ORCH-5921, relay-api.md "What rings"): a ticket the person wrote in or started on the phone rings
/// until it is done and seen, or 7 days after their last line. The relay keeps the list; the phone shows and ends it.
struct TicketNews: Codable, Sendable, Equatable {
    let workspace: String
    let ticket: String
    var until: String
    /// New lines and results since the person last looked, on any device.
    var unseen: Int
}
/// Body of `PATCH /v1/phone/tickets/<ws>/<ticket>`: on or off, or "I have seen it".
struct TicketNewsPatch: Codable, Sendable, Equatable {
    var news: Bool? = nil
    var seen: Bool? = nil
    static let seen = TicketNewsPatch(seen: true)
}
struct TicketNewsList: Codable, Sendable, Equatable { let ticketNews: [TicketNews] }

enum TicketNewsRules {
    static let on = "News on"
    static let off = "News off"
    static let onLine = "Until it is done and you have seen it, or 7 days after your last line."
    static let offLine = "This ticket no longer rings. Questions and results to check still do."

    static func find(_ list: [TicketNews]?, workspace: String, ticket: String?) -> TicketNews? {
        guard let ticket else { return nil }
        return list?.first { $0.workspace == workspace && $0.ticket == ticket }
    }
    /// What the lists count as unread, by chat key.
    static func unseen(_ list: [TicketNews]?) -> [String: Int] {
        var out: [String: Int] = [:]
        for n in list ?? [] where n.unseen > 0 { out[ReadState.key(.topic(workspace: n.workspace, ticket: n.ticket))] = n.unseen }
        return out
    }
    /// The list as it reads once the relay took `patch` (what the phone shows while it is on its way).
    static func applied(_ patch: TicketNewsPatch, to list: [TicketNews]?, workspace: String, ticket: String) -> [TicketNews]? {
        guard var out = list else { return nil }   // an older relay: nothing to show
        guard let i = out.firstIndex(where: { $0.workspace == workspace && $0.ticket == ticket }) else { return out }
        if patch.news == false { out.remove(at: i) } else if patch.seen == true { out[i].unseen = 0 }
        return out
    }
}
