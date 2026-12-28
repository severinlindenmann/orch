import Foundation

// Find a ticket (ORCH-5923): one quiet send per computer that is on (`POST /v1/phone/send` with `find`), then wait for their
// answers in the feed, as Load on open does (AppModel+Load.swift). A hit joins the list the moment it comes.

extension AppModel {
    /// Asks the computers for `query`; `withHidden`: also those hidden on this phone (the Tickets page, ORCH-6353). Cancelled when the person types on or leaves; what came until then stays.
    func findOnComputers(_ query: String, again: Bool = false, withHidden: Bool = false, now: Date = Date(), wait limit: Duration = TicketFind.wait) async {
        guard let words = TicketFindRules.words(query) else { ticketFind = nil; return }
        if !again, let f = ticketFind, f.words == words, f.asking.isEmpty, f.withHidden || !withHidden || hiddenHere.hidden.isEmpty, now.timeIntervalSince(f.startedAt) < TicketFind.again { return }
        var f = TicketFindRules.start(words, workspaces: (withHidden ? workspaces : shownWorkspaces).map(current), now: now)
        f.withHidden = withHidden
        if let had = ticketFind, had.words == words { f.hits = had.hits }   // asked again: the hits stay on the screen
        ticketFind = f
        // Time is up: who has not answered is named. Left before that (a ticket opened, typed on): nobody was silent, and
        // coming back to the same words asks again.
        defer { if !Task.isCancelled, ticketFind?.words == words, let left = ticketFind?.asking { for ws in left { ticketFind?.places[ws] = .silent } } }

        var sent: [String: String] = [:]   // client_id -> workspace
        let relay = relayClient
        await withTaskGroup(of: (String, TicketFind.Place?).self) { group in
            for ws in f.asking {
                var r = SendRequest(to: ws, clientId: UUID().uuidString.lowercased(), general: true)
                r.find = FindWords(words: words)
                guard (try? r.validate()) != nil else { continue }
                r.envelope = MessageSigner.envelope(forText: r, phoneId: credentials?.phoneId)
                sent[r.clientId] = ws
                let request = r
                group.addTask {
                    do { _ = try await relay.send(request); return (ws, nil) }
                    catch RelayError.api(422, "needs_update", _) { return (ws, .oldOrch) }
                    catch { return (ws, .silent) }
                }
            }
            for await (ws, place) in group { if let place, ticketFind?.words == words { ticketFind?.places[ws] = place } }
        }
        if let mock, feedOn != true {   // the demo has no feed: its answers are taken as the feed would bring them
            var fold = v2
            for m in await mock.takeFound().compactMap(V2Message.init) { fold.apply(m) }
            setV2(fold)
        }

        let clock = ContinuousClock(), end = clock.now.advanced(by: limit)
        while !Task.isCancelled, let f = ticketFind, f.words == words {
            let next = TicketFindRules.take(f, sent: sent, answers: v2.found ?? [:])
            if next != f { ticketFind = next }
            if next.asking.isEmpty { sayFound(next); return }
            guard clock.now < end else { return }
            let pause = min(liveUp ? TicketLoad.fallback : TicketLoad.poll, end - clock.now)
            if await v2Changed.wait(upTo: pause) || Task.isCancelled { continue }
            await pullItemsNow()
        }
    }

    private func sayFound(_ f: TicketFind) {
        guard !f.hits.isEmpty else { return }
        showAnnouncement(f.hits.count == 1 ? "1 ticket from your computers" : "\(f.hits.count) tickets from your computers")
    }

    /// The hits for what is typed now, without the ones the phone's own results show.
    func foundElsewhere(_ query: String, shown: ChatSearchResult, withHidden: Bool = false) -> [FoundTicket] {
        guard let f = ticketFind, f.words == TicketFindRules.words(query) else { return [] }
        let known = Set((withHidden ? workspaces : shownWorkspaces).map(\.id))
        let mine = Set(shown.chats.map { $0.ticket.workspace + "|" + ($0.ticket.ticket ?? "") })
        return TicketFindRules.new(f.hits.filter { known.contains($0.workspace) }, shown: mine, erased: chatData.erased)
    }

    func nothingFound(_ query: String) -> String {
        TicketFindRules.nothing(ticketFind.flatMap { $0.words == TicketFindRules.words(query) ? $0 : nil })
    }

    /// Opens a ticket a computer found, in the Workspaces stack.
    func openFound(_ h: FoundTicket) {
        learnFound(h)
        path.append(.ticket(workspace: h.workspace, ticket: h.ticket))
    }

    /// A found ticket the phone does not know gets its short line first (as a finished ticket it let go of, ORCH-5789):
    /// the title is there at once, and Load on open asks the computer for the page.
    func learnFound(_ h: FoundTicket) {
        if ticket(h.workspace, h.ticket) == nil {
            var f = v2
            f.old = (f.old ?? [:]).merging([h.id: OldTicket(title: h.title, key: h.key, status: h.status, kind: "note", at: h.at,
                                                            workspaceName: workspace(h.workspace)?.name ?? "", rev: nil)]) { mine, _ in mine }
            setV2(f)
        }
    }
}
