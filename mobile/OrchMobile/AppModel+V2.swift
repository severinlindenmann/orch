import Foundation

// The new message format in the app (ORCH-2600; contracts/message-standard.md §5.4, §5.5, §5.7, §5.9, §6).
// The phone tells the relay it reads v2, reads its items (command cards, their state, the Always list, read marks),
// and writes decisions, read marks, Take backs and the commands of an @ tag with a task. All of it is best effort:
// an older relay (404 on the item list, no `msg` in settings) leaves the phone as it was.
extension AppModel {
    var phoneId: String? { credentials?.phoneId ?? (useMock ? "ph_iphone0001" : nil) }
    /// The relay stores v2 for this phone (it said so and the relay took it).
    var readsV2: Bool { settings.msg?.readsV2 == true }

    /// One pass per refresh: say what the phone reads (once per start, only to a relay that knows it), then read the
    /// new items and apply the workspaces' read marks.
    func syncV2() async {
        await declareCaps()
        if readsV2 { await flushKept() }
        await loadItems()
        applyReadMarks()
    }

    private func declareCaps() async {
        guard !v2CapsTold, let have = settings.msg else { return }   // no `msg`: an older relay, v1 only
        v2CapsTold = true
        let want = V2Caps.phone
        if Set(have.versions) == Set(want.versions) && Set(have.actions ?? []) == Set(want.actions ?? []) { return }
        if let st = try? await relayClient.updateSettings(SettingsPatch(msg: want)) { setSettings(st) }
        else { v2CapsTold = false }   // tried again with the next refresh
    }

    private func loadItems() async {
        guard !v2Missing else { return }
        var fold = v2, cursor = v2Cursor, pages = 0
        while pages < 10 {
            let page: PhoneItemsPage
            do { page = try await relayClient.items(after: cursor, limit: 200) }
            catch RelayError.api(404, _, _) { v2Missing = true; return }
            catch { break }
            for item in page.items { if let m = V2Message(item) { fold.apply(m) } }
            if let n = page.next { cursor = n }
            pages += 1
            if page.more != true { break }
        }
        v2Cursor = cursor
        // a pending choice is done once the workspace said something other than "open"
        for (id, _) in v2Pending {
            if let c = fold.commands[id], c.value != nil, c.value != "open" { setV2Pending(id, nil) }
            if let g = fold.grants[id], g.takenBackAt != nil { setV2Pending(id, nil) }
        }
        setV2(fold)
    }

    /// Read on the computer = read here (§6.3): a workspace's mark of `n` chat lines marks this phone's copy of that chat
    /// read up to the n-th chat line it knows (never past the time of the mark). The phone's lines are the ticket's
    /// newest ones, so on a long history it marks fewer, never more, than the computer read.
    private func applyReadMarks() {
        var r = readState
        for (chat, mark) in v2.reads {
            guard let t = mark.ticket, (v2ReadApplied[chat] ?? -1) < mark.upTo else { continue }
            v2ReadApplied[chat] = mark.upTo
            guard let at = Self.readUpTo(lines: self.ticket(mark.workspace, t)?.view?.historyTail ?? [], upTo: mark.upTo, markAt: mark.at) else { continue }
            r.markRead(ReadState.ticketKey(mark.workspace, t), upTo: at)
        }
        setReadState(r)
    }

    /// The time up to which `upTo` chat lines are read: the `upTo`-th chat line of the history (oldest first), or the
    /// last one the phone has when the mark goes further; never later than the mark itself. nil = nothing read.
    static func readUpTo(lines: [TicketSnapshot.Line], upTo: Int, markAt: String) -> String? {
        let chat = lines.filter { $0.chat && $0.at != nil }
        guard upTo > 0, !chat.isEmpty else { return nil }
        let line = chat[min(upTo, chat.count) - 1].at!
        return min(line, markAt)
    }

    /// Read here = read on the computer: the number of chat lines of the ticket this phone has seen. Sent once per new
    /// mark, only when the relay stores v2 for this phone; the workspace never moves its mark back or past its last line.
    func sendReadMark(workspace: String, ticket: String) {
        guard readsV2, let phone = phoneId, let t = self.ticket(workspace, ticket) else { return }
        let lines = (t.view?.historyTail ?? []).filter(\.chat).count
        let key = ReadState.ticketKey(workspace, ticket)
        guard lines > 0, lines > (v2ReadSent[key] ?? 0) else { return }
        v2ReadSent[key] = lines
        UserDefaults.standard.set(v2ReadSent, forKey: "v2ReadSent")
        let msg = V2Build.read(workspace: workspace, ticket: ticket, key: t.key, upTo: lines, phone: phone)
        Task { [weak self] in
            do { _ = try await self?.relayClient.sendV2(msg) }
            catch { self?.forgetReadMark(key, lines) }   // tried again when the chat is read next
        }
    }
    private func forgetReadMark(_ key: String, _ lines: Int) {
        if v2ReadSent[key] == lines { v2ReadSent[key] = nil; UserDefaults.standard.set(v2ReadSent, forKey: "v2ReadSent") }
    }

    /// The name of a workspace (or this phone) as the cards show it.
    func senderName(_ id: String) -> String {
        if id.hasPrefix("ph_") { return id == phoneId ? "This phone" : "Another phone" }
        if let w = workspace(id) { return WorkspaceAlias.name(for: w) }
        return "Another workspace"
    }

    /// Allow once / Always (with the scope the card showed) / No on a command card (§5.4). The card keeps the choice
    /// until the workspace says what became of it; a refusal brings the buttons back with the reason.
    func decide(_ card: CommandCard, choice: String, scope: AlwaysScope? = nil) async {
        guard v2Pending[card.id] == nil, card.isOpen, let phone = phoneId else { return }
        setV2Pending(card.id, choice)
        let key = card.id + "|" + choice + "|" + (scope?.rawValue ?? "")
        let cid = v2ClientIds[key] ?? UUID().uuidString.lowercased()
        v2ClientIds[key] = cid
        UserDefaults.standard.set(v2ClientIds, forKey: "v2ClientIds")   // the same choice keeps its id after a restart (§3.1)
        let msg = V2Build.decision(card, choice: choice, scope: scope, phone: phone, clientId: cid)
        do {
            _ = try await relayClient.sendV2(msg)
            announceV2(choice == "no" ? "Not allowed. \(senderName(card.target)) is told." : "Allowed. \(senderName(card.target)) is told.")
            await loadItems()
        } catch {
            setV2Pending(card.id, nil)
            showProblem(Self.v2Problem(error, workspace: senderName(card.target)))
        }
    }

    /// Take back an Always from the phone (ORCH-2622): the workspace takes it back and tells every place.
    func takeBack(_ grant: GrantItem) async {
        guard v2Pending[grant.id] == nil, grant.isLive, let phone = phoneId else { return }
        setV2Pending(grant.id, "take_back")
        do {
            _ = try await relayClient.sendV2(V2Build.takeBack(grant, phone: phone))
            announceV2("Taking it back. \(senderName(grant.receiver)) asks again next time.")
            await loadItems()
        } catch {
            setV2Pending(grant.id, nil)
            showProblem(Self.v2Problem(error, workspace: senderName(grant.receiver)))
        }
    }

    /// An @ tag with a task in a ticket chat (§5.9): besides the message, a start_ticket command from this phone to each
    /// tagged workspace on its list. The tagged workspace runs it under an Always for this phone, else asks its person.
    func sendTaskCommands(text: String, mentions: [String], host: String, ticket: String, seed: String) async {
        guard readsV2, let phone = phoneId else { return }
        let names = mentions.compactMap { workspace($0).map(WorkspaceAlias.name(for:)) }
        let title = V2Build.taskTitle(text, names: names + mentions.compactMap { workspace($0)?.displayName })
        let key = self.ticket(host, ticket)?.key
        for ws in mentions where ws != host && workspace(ws) != nil {
            let msg = V2Build.taskCommand(to: ws, text: text, title: title, host: host, ticket: ticket, ticketKey: key, phone: phone, seed: seed)
            await sendKept(msg, workspace: ws)
        }
        await loadItems()
    }

    /// Send a command; when it did not reach the relay, keep the exact message (same id, same bytes) and send it again
    /// with the next refresh, so a retry is the same command (§6.4) and the tagged workspace still gets it.
    private func sendKept(_ msg: JSONValue, workspace ws: String) async {
        do { _ = try await relayClient.sendV2(msg); dropKept(msg) }
        catch {
            if Self.isRetryable(error) { keep(msg) } else { dropKept(msg) }
            showProblem(Self.v2Problem(error, workspace: senderName(ws)))
        }
    }
    static func isRetryable(_ error: Error) -> Bool {
        if error is URLError { return true }
        if case RelayError.network = error { return true }
        if case RelayError.api(let status, _, _) = error { return status == 408 || status == 429 || status >= 500 }
        return false
    }
    private static let keptKey = "v2KeptCommands"
    private var kept: [JSONValue] {
        get { (UserDefaults.standard.data(forKey: Self.keptKey)).flatMap { try? JSONDecoder().decode([JSONValue].self, from: $0) } ?? [] }
        set { UserDefaults.standard.set(try? JSONEncoder().encode(Array(newValue.suffix(20))), forKey: Self.keptKey) }
    }
    private func keep(_ m: JSONValue) { if !kept.contains(where: { $0["id"] == m["id"] }) { kept += [m] } }
    private func dropKept(_ m: JSONValue) { kept = kept.filter { $0["id"] != m["id"] } }
    /// The kept commands, once per refresh; a refusal (not a lost connection) drops it.
    func flushKept() async {
        for m in kept {
            do { _ = try await relayClient.sendV2(m); dropKept(m) }
            catch { if !Self.isRetryable(error) { dropKept(m) } else { break } }
        }
    }

    private func announceV2(_ text: String) { showAnnouncement(text) }

    /// Plain words for a refused v2 send; never the relay's own text for anything but a 4xx it explains.
    static func v2Problem(_ error: Error, workspace: String) -> String {
        switch error {
        case RelayError.api(422, "needs_update", _): return "\(workspace) needs an update for this."
        case RelayError.api(409, _, _): return "This was already decided somewhere else."
        case RelayError.api(403, _, _): return "\(workspace) does not take this from your phone."
        case RelayError.api(404, _, _): return "Your server needs an update for this."
        case RelayError.network, is URLError: return "No connection. Try again in a moment."
        default: return "That did not go through. Try again."
        }
    }
}
