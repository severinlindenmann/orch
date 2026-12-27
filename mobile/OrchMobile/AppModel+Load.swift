import Foundation

// Load on open (ORCH-3541, relay-api.md "Load on open"): the phone keeps a light row per ticket (title, status, last
// line); when the person opens a ticket it asks the ticket's workspace for the full page (`POST /v1/phone/send` with
// `ticket` and `load: true`, with its envelope like every send). The workspace answers with the full ticket_view (every file it
// may send, the others as On the computer only) to the person's devices; it folds in through the feed like any
// snapshot (newest revision wins). Files download only when tapped (`AppModel.blob`).

/// The state of one ticket's load as the ticket screen shows it.
struct TicketLoad: Equatable, Sendable {
    enum Phase: Equatable, Sendable { case loading, failed }
    var phase: Phase
    var startedAt: Date
    /// The full page's revision when the load started: a newer one ends it.
    var baseRev: Int?

    /// How long the phone waits for the page before it says the computer is not reachable.
    static let wait: Duration = .seconds(30)
    /// Between two pulls while it waits and no live stream is up (only a push or a pull can bring the page then).
    static let poll: Duration = .milliseconds(1500)
    /// While the live stream is up the page comes through it: a pull only when nothing came for this long (ORCH-4237).
    static let fallback: Duration = .seconds(5)
    /// One ask per ticket in this time (opening a ticket again and again sends nothing new).
    static let again: TimeInterval = 60

    /// Words for the screen (plain, no ids). nil = nothing to say.
    static func words(_ load: TicketLoad?, hasFullPage: Bool) -> String? {
        switch load?.phase {
        case .loading: return hasFullPage ? nil : "Loading…"
        case .failed: return hasFullPage ? "Computer not reachable. This is the last copy." : "Computer not reachable"
        case nil: return nil
        }
    }
}

extension AppModel {
    static func loadKey(workspace: String, ticket: String) -> String { "\(workspace)|\(ticket)" }

    /// The strip's words for a ticket: a failed load whose page came later says nothing any more.
    func ticketLoadWords(workspace: String, ticket: String) -> String? {
        let key = Self.loadKey(workspace: workspace, ticket: ticket)
        var load = ticketLoads[key]
        if load?.phase == .failed, let rev = v2.fullRev(key), rev > (load?.baseRev ?? Int.min) { load = nil }
        return TicketLoad.words(load, hasFullPage: hasFullPage(workspace: workspace, ticket: ticket))
    }

    /// The ticket has a full page on this phone (not only its light row).
    func hasFullPage(workspace: String, ticket: String) -> Bool {
        v2.fullRev(Self.loadKey(workspace: workspace, ticket: ticket)) != nil
            || tickets.first { $0.workspace == workspace && $0.ticket == ticket }?.view.map { $0.light != true && !$0.checklist.isEmpty } == true
    }

    /// Opening a ticket: ask its workspace for the full page (once per `TicketLoad.again`), then wait for it up to
    /// `wait`. One load per ticket at a time; a cancelled task (the screen closed) stops waiting, and a page
    /// that comes later still folds in through the feed.
    /// ORCH-5504: an ask whose wait was cut off (the person left before the page came) keeps its base revision and
    /// time. Opening the ticket again within `TicketLoad.again` measures against that base: the page that came
    /// meanwhile is the answer (the computer sends nothing for a second ask within 30 seconds, relay-api.md "Load
    /// on open"), so there is nothing to ask or wait for; when it has not come yet, the phone asks again and any
    /// page newer than that base ends the wait.
    /// `opened` false: a card on Needs you shows its result; the person did not open the ticket (ORCH-6361).
    func loadTicket(workspace: String, ticket: String, opened: Bool = true, now: Date = Date(), wait limit: Duration = TicketLoad.wait) async {
        if opened, !isSpaceChat(workspace, ticket) { rememberOpenTicket(workspace: workspace, ticket: ticket) }   // the share sheet offers it first (ORCH-4004)
        await restored()
        if opened { keepOpened(workspace: workspace, ticket: ticket) }
        let key = Self.loadKey(workspace: workspace, ticket: ticket)
        if ticketLoads[key]?.phase == .loading { return }
        if let asked = ticketLoadAsked[key], now.timeIntervalSince(asked) < TicketLoad.again, ticketLoads[key] == nil { return }
        let cut = ticketLoadCut[key].flatMap { (0..<TicketLoad.again).contains(now.timeIntervalSince($0.at)) ? $0 : nil }
        ticketLoadCut[key] = nil
        if let c = cut, let rev = v2.fullRev(key), rev > (c.base ?? Int.min) {
            ticketLoadAsked[key] = c.at; ticketLoads[key] = nil   // the cut-off ask was answered meanwhile
            return
        }
        ticketLoadAsked[key] = now
        let base = cut.map(\.base) ?? v2.fullRev(key)
        /// The screen closed while the page was awaited: remembered from the first ask, so the time never slides.
        func leftEarly() { ticketLoadAsked[key] = nil; ticketLoadCut[key] = (base, cut?.at ?? now) }
        ticketLoads[key] = TicketLoad(phase: .loading, startedAt: now, baseRev: base)
        // whatever way this ends (cancelled, thrown, timed out), a load never stays "loading"
        defer { if ticketLoads[key]?.phase == .loading { ticketLoads[key] = nil } }
        var request = SendRequest(to: workspace, clientId: UUID().uuidString.lowercased(), ticket: ticket)
        request.load = true
        do {
            try request.validate()
            request.envelope = MessageSigner.envelope(forText: request, phoneId: credentials?.phoneId)
            _ = try await relayClient.send(request)
        } catch {
            if !Task.isCancelled { ticketLoads[key]?.phase = .failed }
            ticketLoadAsked[key] = nil   // the next open asks again (the defer clears a cancelled one)
            if let cut { ticketLoadCut[key] = cut }   // the earlier ask may still be answered
            return
        }
        if useMock { ticketLoads[key] = nil; return }   // the demo relay's tickets already carry their full pages
        // ORCH-4237: wait for the answer to arrive (the live stream, or a push that refreshes) instead of pulling on a
        // 1.5 s grid; a pull only when nothing came in the wait (every 5 s with the stream up, 1.5 s without it).
        let clock = ContinuousClock(), end = clock.now.advanced(by: limit)
        while clock.now < end {
            if Task.isCancelled { leftEarly(); return }
            if let rev = v2.fullRev(key), rev > (base ?? Int.min) { ticketLoads[key] = nil; return }
            let wait = min(liveUp ? TicketLoad.fallback : TicketLoad.poll, end - clock.now)
            if await v2Changed.wait(upTo: wait) { continue }   // something came: look again at once
            if Task.isCancelled { continue }
            await pullItemsNow()
        }
        if let rev = v2.fullRev(key), rev > (base ?? Int.min) { ticketLoads[key] = nil; return }
        ticketLoads[key]?.phase = .failed
        ticketLoadAsked[key] = nil
    }
}
