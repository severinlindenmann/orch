import Foundation

/// The one set of words for the step a working ticket is on and for a computer that is not reachable (ORCH-6362):
/// the list of tickets, a ticket's chat and Needs you all say it with these.
enum TicketStepWords {
    struct Step: Equatable, Sendable {
        let number: Int, total: Int, name: String
        /// "step 2 of 4: Read the export file"; a step without words is only "step 2 of 4".
        var words: String { "step \(number) of \(total)" + (name.isEmpty ? "" : ": " + name) }
    }
    enum Tone: Equatable, Sendable { case working, notReachable }
    struct Line: Equatable, Sendable { let words: String; let tone: Tone }

    static let working = "Working"
    static let notReachable = "Computer not reachable"

    /// The first step that is still open. Steps a person declined ("Won't do") do not count, as in the steps sheet.
    /// nil = no steps, all done, or the page does not carry every step (then the number would be a guess).
    static func step(_ view: TicketSnapshot?) -> Step? {
        guard let view, view.totalCount == view.checklist.count else { return nil }
        let steps = view.checklist.filter { !$0.wontDo }
        guard let i = steps.firstIndex(where: { !$0.done }) else { return nil }
        let name = steps[i].text.split(whereSeparator: { $0.isWhitespace }).joined(separator: " ")
        return Step(number: i + 1, total: steps.count, name: name)
    }

    /// The line of a working ticket: "Working · step 2 of 4: Read the export file", or that its computer is not
    /// reachable. nil = the ticket is not being worked on: it keeps the words it has.
    static func line(_ status: TopicStatus, view: TicketSnapshot?, reachable: Bool) -> Line? {
        guard status == .working else { return nil }
        guard reachable else { return Line(words: notReachable, tone: .notReachable) }
        return Line(words: [working, step(view)?.words].compactMap { $0 }.joined(separator: " · "), tone: .working)
    }

    /// Above the message box of a ticket: "Not reachable since 05:57. It reads your text when it is back."
    static func waits(_ presence: Presence, now: Date = Date(), calendar: Calendar = .current) -> String {
        var since = ""
        if case .lastSeen = presence {
            since = " since" + presence.text(now: now, calendar: calendar).dropFirst("Last seen".count)
        }
        return "Not reachable\(since). It reads your text when it is back."
    }

    /// The presence when the computer is known to be away, else nil. Judged at the time of the last answer from the
    /// server: a phone that was in a pocket for an hour, or has no connection itself, knows nothing about the computer.
    static func away(connection: AppModel.Connection, lastSeen: String?, asOf: Date?, now: Date) -> Presence? {
        guard connection == .ok, let asOf else { return nil }
        let presence = Presence.of(lastSeen: lastSeen, now: min(asOf, now))
        return presence.isOnline ? nil : presence
    }
}

extension AppModel {
    /// nil = reachable, or this phone does not know (no connection, nothing loaded yet).
    func away(_ workspaceId: String, now: Date = Date()) -> Presence? {
        TicketStepWords.away(connection: connection, lastSeen: lastSeen(of: workspaceId), asOf: lastUpdated, now: now)
    }
}
