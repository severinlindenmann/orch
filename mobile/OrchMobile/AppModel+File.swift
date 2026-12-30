import Foundation

// A tap on the name of a file that is only on the computer (ORCH-5924, ORCH-5925; relay-api.md "Load on open"): the phone
// asks the ticket's workspace for that one file (`load: true` with `load_file`), waits for the page that brings it and
// opens it. Before the tap nothing of the file leaves the computer. An older relay or an older orch cannot do it yet:
// the person reads that, nothing breaks.

/// What the answer to a tap says. Pure, so every case has a test.
enum FileFetch {
    enum Answer: Equatable, Sendable { case came(TicketSnapshot.Attachment), refused(String) }
    struct Failed: LocalizedError, Equatable { let words: String; var errorDescription: String? { words } }

    /// A big video over a slow line takes its time; after this the computer counts as not reachable.
    static let wait: Duration = .seconds(90)
    /// A newer list may answer an earlier ask: this long the phone waits for the next one before it believes it.
    static let grace: Duration = .seconds(8)

    static func key(workspace: String, ticket: String, file: TicketSnapshot.AwayFile) -> String { "\(workspace)|\(ticket)|\(file.id)" }

    private static func same(_ f: TicketSnapshot.AwayFile, _ g: TicketSnapshot.AwayFile) -> Bool { f.name == g.name && (g.at == nil || f.at == g.at) }

    /// The page as it stands now: the file came, or the computer keeps it back for a reason it did not give before.
    /// nil: not answered yet. `had`: the ids of the files that were here at the tap.
    static func answer(_ view: TicketSnapshot?, for file: TicketSnapshot.AwayFile, had: Set<String>) -> Answer? {
        let new = (view?.attachments ?? []).filter { $0.blobId != nil && $0.name == file.name && !had.contains($0.id) }
        if let came = new.first(where: { file.at == nil || $0.at == file.at }) ?? new.first { return .came(came) }
        guard let now = view?.away.first(where: { same($0, file) }), now.why != file.why else { return nil }
        return why(now.why).map(Answer.refused)
    }
    /// Still no file `grace` after a newer list: what that list says about it.
    static func last(_ view: TicketSnapshot?, for file: TicketSnapshot.AwayFile) -> String {
        guard let now = view?.away.first(where: { same($0, file) }) else { return "This file is no longer on the ticket." }
        return why(now.why) ?? "This computer needs a newer orch to send it."
    }
    /// Why a file stays on the computer, in words; nil = it can be fetched.
    static func why(_ code: String) -> String? {
        switch code {
        case "secret": "It may hold a password or key, so it stays on the computer."
        case "size": "It is too big to send. Open it on the computer."
        case "unreadable": "This kind of file stays on the computer."
        default: nil
        }
    }
    static let silent = "Computer not reachable. Try again."
}

extension AppModel {
    func isFetching(_ file: TicketSnapshot.AwayFile, workspace: String, ticket: String) -> Bool {
        fileFetches.contains(FileFetch.key(workspace: workspace, ticket: ticket, file: file))
    }

    /// Asks for the one file and waits until it is here. Throws `FileFetch.Failed` with the words for the screen, or
    /// `CancellationError` when the person closed it (the file still comes and is then in the ticket's list).
    func fetchFile(_ file: TicketSnapshot.AwayFile, workspace: String, ticket: String,
                   wait limit: Duration = FileFetch.wait, grace: Duration = FileFetch.grace) async throws -> TicketSnapshot.Attachment {
        let key = Self.loadKey(workspace: workspace, ticket: ticket), mark = FileFetch.key(workspace: workspace, ticket: ticket, file: file)
        func view() -> TicketSnapshot? { self.ticket(workspace, ticket)?.view }
        // it came since the row was drawn (closed while it was on its way, then tapped again)
        if view()?.away.contains(where: { $0.id == file.id }) == false,
           case .came(let here)? = FileFetch.answer(view(), for: file, had: []) { return here }
        fileFetches.insert(mark)
        defer { fileFetches.remove(mark) }
        let had = Set((view()?.attachments ?? []).map(\.id)), base = v2.listRev(key) ?? v2.fullRev(key) ?? Int.min
        var request = SendRequest(to: workspace, clientId: UUID().uuidString.lowercased(), ticket: ticket)
        request.load = true
        request.loadFile = .init(name: file.name, at: file.at)
        do {
            try request.validate()
            request.envelope = MessageSigner.envelope(forText: request, phoneId: credentials?.phoneId)
            _ = try await relayClient.send(request)
        } catch {
            if Task.isCancelled { throw CancellationError() }
            if case RelayError.api(let status, _, _) = error, status == 422 { throw FileFetch.Failed(words: "Your server needs an update to send single files.") }
            throw FileFetch.Failed(words: "Could not ask the computer. Check your connection and try again.")
        }
        if useMock { await refresh() }
        let clock = ContinuousClock(), end = clock.now.advanced(by: limit)
        var believe: ContinuousClock.Instant?   // a newer list came: from when on it counts as the answer
        while true {
            try Task.checkCancellation()
            switch FileFetch.answer(view(), for: file, had: had) {
            case .came(let a)?: return a
            case .refused(let words)?: throw FileFetch.Failed(words: words)
            case nil: break
            }
            if believe == nil, useMock || (v2.listRev(key) ?? Int.min) > base { believe = clock.now.advanced(by: useMock ? .zero : grace) }
            if let believe, clock.now >= believe { throw FileFetch.Failed(words: FileFetch.last(view(), for: file)) }
            guard clock.now < end else { throw FileFetch.Failed(words: FileFetch.silent) }
            let step = min(liveUp ? TicketLoad.fallback : TicketLoad.poll, (believe ?? end) - clock.now, end - clock.now)
            if await v2Changed.wait(upTo: max(step, .milliseconds(10))) { continue }
            if !Task.isCancelled { await pullItemsNow() }
        }
    }
}
