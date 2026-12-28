import Foundation

/// The Stop of a working helper on a ticket (ORCH-5928, message-standard.md §5.7): the same rule as the web app's
/// (relay/web/app/rules.js `stopView`, cases in contracts/vectors/web-app-rules-v1.json).
enum StopRules {
    enum Show: String, Sendable { case working, stopping, waiting, again, stopped }
    /// The newest Stop of a ticket, from any device of the person.
    struct Last: Equatable, Sendable {
        var run: String
        /// The workspace's word (§6.2); `open` = none yet.
        var state = "open"
        var at: String? = nil
        var reason: String? = nil
        /// Seconds since it was sent.
        var age: Double = 0
    }

    /// `later`: the person wrote after it; `closed`: the ticket is done; `ran`: the last run the ticket named.
    /// nil = nothing to show.
    static func show(run: String?, last: Last?, online: Bool, later: Bool, closed: Bool, ran: String? = nil) -> Show? {
        if let last, last.run == run ?? ran ?? last.run {
            if last.state == "finished" { return run != nil || (!later && !closed) ? .stopped : nil }
            if ["refused", "failed", "expired", "taken_back"].contains(last.state) { return run != nil ? .again : nil }
            if !online { return .waiting }
            // a workspace that is there answers in seconds; without an answer the button comes back
            if last.age > 120 && last.state != "started" { return run != nil ? .again : nil }
            return .stopping
        }
        return run != nil ? .working : nil
    }

    /// `away`: the computer is not reachable, so nobody knows that it works; the button stays, a Stop waits for it (ORCH-6362).
    static func pill(_ s: Show, away: Bool = false) -> String {
        if away, s == .working || s == .again { return "Stop" }
        return switch s { case .working, .again: "Working"; case .stopping, .waiting: "Stopping…"; case .stopped: "Stopped" }
    }
    static func title(_ s: Show, at: String?, away: Bool = false) -> String {
        if away, s == .working { return TicketStepWords.notReachable }
        return switch s {
        case .working: "The helper is working"
        case .stopping: "Stopping…"
        case .waiting: "Will stop when the computer is back."
        case .again: "Not stopped"
        case .stopped: at.map { "Stopped at \($0)" } ?? "Stopped"
        }
    }
    /// "Renames photos · since 14:02 · on Pilatus"; the reason of a Stop that did not work; what a Stop leaves.
    static func line(_ s: Show, run: TicketSnapshot.Run?, since: String?, workspace: String, reason: String?) -> String {
        switch s {
        case .again: return reason.flatMap { $0.isEmpty ? nil : $0 } ?? "No answer yet. Tap Stop again."
        case .stopped: return "What is done stays done."
        case .working, .stopping, .waiting:
            guard let run else { return "" }
            return [run.doing.flatMap { $0.isEmpty ? nil : $0 }, since.map { "since " + $0 }, "on " + workspace].compactMap { $0 }.joined(separator: " · ")
        }
    }
    /// "14:02" today, "24 Dec 14:02" before; nil = a time that does not read.
    static func time(_ iso: String?, now: Date = Date()) -> String? {
        guard let iso, let d = SharedISO.iso.date(from: iso) ?? SharedISO.isoFraction.date(from: iso) else { return nil }
        let f = DateFormatter(); f.locale = Locale(identifier: "en_GB")
        f.dateFormat = Calendar.current.isDate(d, inSameDayAs: now) ? "HH:mm" : "d MMM HH:mm"
        return f.string(from: d)
    }
}

extension AppModel {
    private static func stopKey(_ workspace: String, _ ticket: String) -> String { "stop|\(workspace)|\(ticket)" }

    /// The newest Stop of this ticket: one on its way from here, else the newest the phone knows.
    func lastStop(workspace: String, ticket: String, now: Date = Date()) -> StopRules.Last? {
        if let run = v2Pending[Self.stopKey(workspace, ticket)] { return .init(run: run) }
        guard let c = v2.commands.values.filter({ $0.isStop && $0.target == workspace && $0.commandTicket == ticket })
            .max(by: { ($0.message.createdAt, $0.id) < ($1.message.createdAt, $1.id) }) else { return nil }
        let age = SharedISO.iso.date(from: c.message.createdAt).map { now.timeIntervalSince($0) } ?? 0
        return .init(run: c.stopRun, state: c.value ?? "open", at: c.at ?? c.message.createdAt, reason: c.reason, age: age)
    }

    /// Stop the helper this ticket's page names. Without a connection the exact message is kept and goes out with the next
    /// refresh; when the computer is off the server keeps it. It names one run, so a late one never stops later work.
    func stopHelper(workspace: String, ticket: String) async {
        let key = Self.stopKey(workspace, ticket), t = self.ticket(workspace, ticket)
        guard v2Pending[key] == nil, let run = t?.view?.run, let phone = phoneId else { return }
        setV2Pending(key, run.id); haptic(.light)
        defer { setV2Pending(key, nil) }
        let msg = V2Build.stopCommand(workspace: workspace, ticket: ticket, ticketKey: t?.key, run: run.id, phone: phone)
        do { try await sendDevice(msg) }
        catch {
            guard Self.isRetryable(error) else {
                haptic(.error); showProblem(Self.v2Problem(error, workspace: senderName(workspace))); return
            }
            keep(msg)
        }
        remember(msg)
        await pullItemsNow()
    }

    /// Looks how the Stop went, a few times at most: the live connection says it at once, but it can be down just now.
    func followStop(workspace: String, ticket: String, after: [Duration] = [.seconds(3), .seconds(6), .seconds(12)]) async {
        for wait in after {
            guard let last = lastStop(workspace: workspace, ticket: ticket), ["open", "allowed", "started"].contains(last.state) else { return }
            guard (try? await Task.sleep(for: wait)) != nil else { return }
            await pullItemsNow()
        }
    }

    /// Go on after a Stop: a text on the ticket, like any other the person writes there.
    func continueHelper(workspace: String, ticket: String) async {
        do { _ = try await send(MessageDraft(text: "Continue"), to: .topic(workspace: workspace, ticket: ticket)) }
        catch { showProblem("That did not go through. Try again.") }
    }
}
