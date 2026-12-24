import Foundation

// The new message format in the app (ORCH-2600; contracts/message-standard.md §5.4, §5.5, §5.7, §5.9, §6, §12).
// The phone tells the relay it reads v2, reads its items (command cards, requests, notes, their state, the Always
// list, read marks), and writes decisions, answers, read marks, Take backs and the commands of an @ tag with a task.
//
// §12 (ORCH-2834): a relay with the one device feed is read with `GET /v1/feed` (pull on every refresh and push, and the
// live stream `/v1/feed/live` while the app is open), and every write goes signed with the phone's own key to
// `POST /v1/feed/messages`. The capability check is the feed itself: a relay that answers 404 there keeps the older
// `/v1/phone/items` and `/v1/phone/messages` (until the cut-over S10, ORCH-2836, removes them). All of it is best
// effort: an older relay (404, no `msg` in settings) leaves the phone as it was.
extension AppModel {
    var phoneId: String? { credentials?.phoneId ?? (useMock ? "ph_iphone0001" : nil) }
    /// The relay stores v2 for this phone (it said so and the relay took it).
    var readsV2: Bool { settings.msg?.readsV2 == true }

    /// One pass per refresh: say what the phone reads (once per start, only to a relay that knows it), then read the
    /// new items and apply the workspaces' read marks.
    func syncV2() async {
        await declareCaps()
        if readsV2 || feedOn == true { await flushKept() }
        await loadItems()
        applyReadMarks()
    }

    /// The relay has the one device feed (§12): nil = not asked yet this start.
    var feedOn: Bool? { feedState }
    /// Writes go to the feed route signed with the phone's key; without a key (paired before keys) the older route.
    /// A key that is only locked away for now (ORCH-3697) still counts: the send waits for the unlock.
    private var signsWrites: Bool { feedOn == true && (PhoneKey.current() != nil || PhoneKey.store.unreadable()) }

    private func declareCaps() async {
        guard !v2CapsTold, let have = settings.msg else { return }   // no `msg`: an older relay, v1 only
        v2CapsTold = true
        let want = V2Caps.phone
        if Set(have.versions) == Set(want.versions) && Set(have.actions ?? []) == Set(want.actions ?? []) { return }
        if let st = try? await relayClient.updateSettings(SettingsPatch(msg: want)) { setSettings(st) }
        else { v2CapsTold = false }   // tried again with the next refresh
    }

    /// One pull of the feed now (Load on open waits for its page this way between the live stream's items).
    func pullItemsNow() async { await loadItems() }

    /// One pull at a time (ORCH-4237): the refresh, a ticket opening and a decision each pulled, two pulls started
    /// from the same fold, and the later end put an older fold back (cards appeared, vanished and came back).
    private func loadItems() async {
        await restored()   // the pull goes on from the kept cursor
        await feedFlight.run { [weak self] in await self?.loadItemsPass() }
    }

    private func loadItemsPass() async {
        let generation = dataGeneration
        if feedState != false {
            if await loadFeed(generation) { return }
        }
        guard !v2Missing, generation == dataGeneration else { return }
        var pulled: [V2Message] = [], cursor = v2Cursor, pages = 0
        while pages < 10 {
            let page: PhoneItemsPage
            do { page = try await relayClient.items(after: cursor, limit: 200) }
            catch RelayError.api(404, _, _) { if generation == dataGeneration { v2Missing = true }; return }
            catch { break }
            pulled += page.items.compactMap { V2Message($0) }
            if let n = page.next { cursor = n }
            pages += 1
            if page.more != true { break }
        }
        guard generation == dataGeneration else { return }   // signed out or paired again meanwhile
        v2Cursor = cursor
        var fold = v2   // what changed during the pull stays: the pages go on top of the fold as it is now
        for m in pulled { fold.apply(m) }
        settle(fold)
    }

    /// One pull of `/v1/feed` from the cursor (§12.2). false = this relay has no feed (404): use the older list.
    /// `generation`: a sign-out or new pairing meanwhile drops the pull, also a 404 of the old relay (ORCH-4237).
    private func loadFeed(_ generation: Int) async -> Bool {
        flushLive()   // live items still waiting go first, so the pull goes on from their cursor
        // Live items that come during the pull wait for its end and then go on top, without those the pull already had
        // (applied again they could undo a newer ticket snapshot, and their cursor would move back).
        var pulled = Set<String>()
        feedPulling = true
        defer { feedPulling = false; if generation == dataGeneration { flushLive(skipping: pulled) } }
        // ORCH-4237: the pages are applied at the end on top of the fold as it is then, not on a copy taken before the
        // awaits (that copy put back an older state). `restart`: the relay did not know the cursor, so read from scratch.
        var items: [V2Message] = [], restart = false, cursor = feedCursor, pages = 0
        while pages < 10 {
            let page: PhoneItemsPage
            do { page = try await relayClient.feed(after: cursor, limit: 200) }
            catch RelayError.api(404, _, _) where feedState == nil {
                guard generation == dataGeneration else { return true }
                feedState = false; return false
            }
            catch RelayError.api(422, _, _) where cursor != nil { cursor = nil; items = []; pulled = []; restart = true; continue }   // a cursor of another relay: read it again
            catch {
                guard generation == dataGeneration else { return true }
                if feedState == nil { return false } else { break }   // not known yet: ask again with the next refresh
            }
            guard generation == dataGeneration else { return true }   // signed out or paired again meanwhile
            feedState = true
            for item in page.items {
                if let id = item.message["id"]?.string { pulled.insert(id) }
                if let m = V2Message(item) { items.append(m) }
            }
            if let n = page.next { cursor = n }
            pages += 1
            if page.more != true { break }
        }
        guard generation == dataGeneration else { return true }
        feedCursor = cursor
        var fold = restart ? V2Fold(keepingOldOf: v2) : v2
        for m in items { fold.apply(m) }
        settle(fold)
        return true
    }

    /// Show a new fold; a choice on its way is done once its owner (or the relay) said something other than "open".
    private func settle(_ fold: V2Fold) {
        for (id, _) in v2Pending {
            if let c = fold.commands[id], c.value != nil, c.value != "open" { setV2Pending(id, nil) }
            if let r = fold.requests[id], let v = r.state?.value, v != "open", v != "read" { setV2Pending(id, nil) }
            if let g = fold.grants[id], g.takenBackAt != nil { setV2Pending(id, nil) }
        }
        setV2(tidied(fold))
    }

    /// ORCH-5789: once an hour, or after many new tickets (a feed read again), old ones go; one that something waits on
    /// again (a new question, a text not sent yet) comes back.
    private func tidied(_ f: V2Fold) -> V2Fold {
        let due = f.tickets.count > feedTidied.tickets + FeedKeep.doneMax || Date().timeIntervalSince(feedTidied.at) > 3600
        guard due || f.old != nil else { return f }
        var f = f
        let needed = FeedKeep.needed(questions: questions, answers: answers, messages: messages, waiting: waitingTickets)
        for key in needed where f.old?[key] != nil { f.bringBack(key) }
        if due { f.forgetOld(needed: needed); feedTidied = (Date(), f.tickets.count) }
        return f
    }

    /// Tickets with something of this phone's that has not left yet.
    var waitingTickets: Set<String> { Set(outbox.items.compactMap { o in o.ticket.map { o.workspace + "|" + $0 } }) }

    /// The person opened a ticket: a forgotten one comes back at once (its page is asked for next), and a finished one
    /// stays for the coming days.
    func keepOpened(workspace: String, ticket: String) {
        let key = workspace + "|" + ticket, now = Date()
        let day = FeedKeep.iso(daysAgo: 1, now)
        guard v2.old?[key] != nil || (v2.tickets[key].map { $0.at < day } == true && (v2.opened?[key] ?? "") < day
                                      && self.ticket(workspace, ticket)?.status == .done) else { return }
        var f = v2
        f.bringBack(key)
        f.opened = (f.opened ?? [:]).merging([key: V2.now(now)]) { $1 }
        setV2(f)
    }

    /// The live stream while the app is open (relay-api.md: the phone may use push plus `/v1/feed`; the stream makes
    /// a decision in the browser show here at once). One stream at a time (the shell runs it once per active scene),
    /// at most 5 reconnects with a growing pause, then the 10 s pull alone until the app opens again.
    func followFeedLive() async {
        guard !useMock || watchInMock else { return }
        var failures = 0
        let generation = dataGeneration
        defer { liveUp = false }
        while !Task.isCancelled, failures < 5, generation == dataGeneration {
            if feedState == false { return }   // an older relay: push and the pull only
            guard feedState == true else {
                try? await Task.sleep(for: .seconds(10)); failures += 1; continue   // the first pull decides
            }
            await restored()
            // ORCH-3535 (issue 4459): a pull still running sets the cursor at its end; the stream goes on from there
            // instead of reading the same rows a second time
            if feedPulling { try? await Task.sleep(for: .seconds(1)); continue }
            let opened = Date()
            do {
                flushLive()
                let stream = try await relayClient.feedLive(after: feedCursor)
                liveUp = true
                for try await item in stream {
                    failures = 0
                    guard generation == dataGeneration else { return }   // an item of the old pairing: never shown
                    queueLive(item)
                    if Task.isCancelled { flushLive(); return }
                }
                liveUp = false
                flushLive()
                failures = Self.liveFailures(failures, cleanEndAfter: Date().timeIntervalSince(opened))
            } catch RelayError.unauthorized { liveUp = false; flushLive(); return }
            catch RelayError.api(let status, _, _) where status == 404 || status == 429 { flushLive(); return }
            catch { liveUp = false; flushLive(); failures += 1 }
            try? await Task.sleep(for: .seconds(2 << min(failures, 4)))
        }
    }

    /// The failure count after a stream that ended without an error (ORCH-3698): one that stayed open a while (a network
    /// change, a proxy closing an idle line) was fine and starts the count again; only one that ended at once counts.
    nonisolated static func liveFailures(_ failures: Int, cleanEndAfter seconds: TimeInterval) -> Int {
        seconds >= 10 ? 0 : failures + 1
    }

    /// A live item waits up to `liveBatchDelay` for the ones after it; a long burst is shown every 100 items. Copying and
    /// comparing the whole fold for every single item froze the phone with many workspaces (ORCH-3276).
    func queueLive(_ item: PhoneItem) {
        livePending.append(item)
        if livePending.count >= 100 || liveBatchDelay == .zero { flushLive(); return }
        guard liveFlushTask == nil else { return }
        liveFlushTask = Task { [weak self, delay = liveBatchDelay] in
            try? await Task.sleep(for: delay)
            guard !Task.isCancelled else { return }
            self?.flushLive()
        }
    }

    /// Shows the waiting live items at once: one fold, one cursor, one redraw. `skipping`: ids a pull just applied.
    func flushLive(skipping: Set<String> = []) {
        guard !feedPulling else { return }   // the pull's end shows them
        liveFlushTask?.cancel(); liveFlushTask = nil
        guard !livePending.isEmpty else { return }
        let items = livePending
        livePending = []
        var fold = v2
        for item in items {
            if let id = item.message["id"]?.string, skipping.contains(id) { continue }
            if let m = V2Message(item) { fold.apply(m) }
            if let c = item.cursor { feedCursor = c }
        }
        settle(fold)
    }

    /// One write of this phone: signed to the feed route on a relay with the feed, else the older route.
    @discardableResult
    func sendDevice(_ msg: JSONValue) async throws -> FeedReceipt {
        // a phone with a key signs: the relay refuses its unsigned write on the older route (ORCH-3140). Before the
        // first feed pull of this start said which relay this is, the signed route is tried first.
        // a key locked away right now (the phone was just locked) throws `PhoneKey.Locked`: never the unsigned route then (ORCH-3697)
        if feedOn != false, let key = try PhoneKey.forSigning() {
            do { return try await relayClient.sendFeed(try FeedSign.body(msg, key: key)) }
            catch RelayError.api(404, _, _) where feedOn == nil {}   // a relay without the feed: the older route
        }
        let r = try await relayClient.sendV2(msg)
        return FeedReceipt(id: r.id, duplicate: r.duplicate)
    }

    /// Read on the computer = read here (§6.3): a workspace's mark of `n` chat lines marks this phone's copy of that chat
    /// read up to the n-th chat line it knows (never past the time of the mark). The phone's lines are the ticket's
    /// newest ones, so on a long history it marks fewer, never more, than the computer read.
    private func applyReadMarks() {
        var r = readState
        for (chat, mark) in v2.reads {
            guard (v2ReadApplied[chat] ?? -1) < mark.upTo else { continue }
            guard let t = mark.ticket else {
                r.markSequenceRead(ReadState.generalKey(mark.workspace), upTo: mark.upTo)
                v2ReadApplied[chat] = mark.upTo
                continue
            }
            v2ReadApplied[chat] = mark.upTo
            guard let at = Self.readUpTo(lines: self.ticket(mark.workspace, t)?.view?.historyTail ?? [], upTo: mark.upTo, markAt: mark.at) else { continue }
            r.markRead(ReadState.ticketKey(mark.workspace, t), upTo: at)
            // ORCH-3018: the ticket's group chat is the same chat, and its notifications up to the mark are seen
            for g in groups.groups where g.key.host == mark.workspace && g.ticket == t { r.markRead(GroupRoomRules.readKey(g), upTo: at) }
            PushClear.clear(workspace: mark.workspace, ticket: t, upTo: PushClear.cutoff(lineAt: at, markAt: mark.at))
        }
        setReadState(r)
    }

    /// Read a ticket's group chat here = read its ticket chat everywhere (ORCH-3018): the group's host keeps the chat.
    func sendGroupReadMark(_ group: PhoneGroup) {
        guard let t = group.ticket else { return }
        sendReadMark(workspace: group.key.host, ticket: t)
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
    func sendReadMark(workspace: String, ticket: String?) {
        guard readsV2 || feedOn == true, let phone = phoneId else { return }
        let t = ticket.flatMap { self.ticket(workspace, $0) }
        let lines: Int
        let key: String
        if let ticket {
            guard let t else { return }
            lines = (t.view?.historyTail ?? []).filter(\.chat).count
            key = ReadState.ticketKey(workspace, ticket)
        } else {
            let visible = Set(conversationItems(.general(workspace: workspace)).map(\.id))
            lines = v2.notes.values.filter {
                visible.contains($0.id) && $0.from == workspace && $0.chat == V2.generalChat(workspace)
            }.compactMap(\.seq).max() ?? 0
            key = ReadState.generalKey(workspace)
        }
        guard lines > 0, lines > (v2ReadSent[key] ?? 0) else { return }
        v2ReadSent[key] = lines
        UserDefaults.standard.set(v2ReadSent, forKey: "v2ReadSent")
        let msg = V2Build.read(workspace: workspace, ticket: ticket, key: t?.key, upTo: lines, phone: phone)
        Task { [weak self] in
            do { try await self?.sendDevice(msg) }
            catch {
                // tried again when the chat is read next; a mark the relay refuses (beyond the chat's last line, a chat it
                // does not know yet) is not sent again for the same lines
                if Self.isRetryable(error) || self?.feedOn != true { self?.forgetReadMark(key, lines) }
            }
        }
    }
    private func forgetReadMark(_ key: String, _ lines: Int) {
        if v2ReadSent[key] == lines { v2ReadSent[key] = nil; UserDefaults.standard.set(v2ReadSent, forKey: "v2ReadSent") }
    }

    /// The name of a workspace (or this phone) as the cards show it. A workspace not on this phone's list takes the
    /// name the relay gave with the item (`named`, ORCH-2854); only without one it is "Another workspace".
    func senderName(_ id: String, named: String? = nil) -> String {
        if id.hasPrefix("ph_") { return id == phoneId ? "This phone" : "Another phone" }
        if let w = workspace(id) { return WorkspaceAlias.name(for: w) }
        return named ?? "Another workspace"
    }

    /// Allow once / Always (with the scope the card showed) / No on a command card (§5.4). The card keeps the choice
    /// until the workspace says what became of it; a refusal brings the buttons back with the reason.
    func decide(_ card: CommandCard, choice: String, scope: AlwaysScope? = nil) async {
        guard v2Pending[card.id] == nil, card.isOpen, let phone = phoneId else { return }
        setV2Pending(card.id, choice); haptic(.light)
        let key = card.id + "|" + choice + "|" + (scope?.rawValue ?? "")
        let msg = choiceMessage(key) { V2Build.decision(card, choice: choice, scope: scope, phone: phone, clientId: $0) }
        do {
            try await sendDevice(msg)
            forgetChoice(key)
            announceV2(choice == "no" ? "Not allowed. \(senderName(card.target)) is told." : "Allowed. \(senderName(card.target)) is told.")
            await loadItems()
        } catch {
            setV2Pending(card.id, nil); haptic(.error)
            if !Self.isRetryable(error) { forgetChoice(key) }
            showProblem(Self.v2Problem(error, workspace: senderName(card.target)))
            if case RelayError.api(409, _, _) = error { await loadItems() }   // shows where it was settled
        }
    }

    /// Answer a request from the feed (§12.3): signed with this phone's key, settled by the relay at once ("Answered on
    /// the phone · from the relay" until the workspace checks it), first answer wins.
    func answerRequest(_ card: RequestCard, option: RequestCard.Option) async {
        guard v2Pending[card.id] == nil, card.isOpen else { return }
        guard let phone = phoneId, signsWrites else { showProblem("Pair this phone again to answer here."); return }
        setV2Answer(card.id, accepted: .some(nil), failed: .some(nil))
        setV2Pending(card.id, option.id); haptic(.light)
        let key = "answer|" + card.id + "|" + option.id
        let msg = choiceMessage(key) { V2Build.answer(card, option: option, phone: phone, clientId: $0) }
        do {
            try await sendDevice(msg)
            forgetChoice(key)
            setV2Answer(card.id, accepted: .some(option.id))
            announceV2("Answered. \(senderName(card.owner)) is told.")
            await loadItems()
        } catch {
            // ORCH-3999: the chosen answer stays in sight as "Not sent" with Try again (it used to vanish without a word)
            setV2Pending(card.id, nil); haptic(.error)
            if !Self.isRetryable(error) { forgetChoice(key) }
            // answered elsewhere first (409): the card's own state says so, never a "Not sent" that cannot be sent again
            if case RelayError.api(409, _, _) = error {} else { setV2Answer(card.id, failed: .some(option.id)) }
            showProblem(Self.v2Problem(error, workspace: senderName(card.owner)))
            if case RelayError.api(409, _, _) = error { await loadItems() }
        }
    }

    /// The message of one choice (§3.1, ORCH-5612): built once and kept, so every retry of the same choice is the same
    /// message (same id, time, grant and client_id) and the relay gives the first result again. A reply lost on the way
    /// used to bring a new message under the old client_id: 409, "already decided somewhere else" for this phone's own tap.
    private func choiceMessage(_ key: String, build: (String) -> JSONValue) -> JSONValue {
        if let kept = v2Choices[key] { return kept }
        let cid = v2ClientIds[key] ?? UUID().uuidString.lowercased()
        v2ClientIds[key] = cid
        UserDefaults.standard.set(v2ClientIds, forKey: "v2ClientIds")   // the same choice keeps its id after a restart (§3.1)
        let msg = build(cid)
        v2Choices[key] = msg
        return msg
    }
    /// The relay gave its word on this choice (taken or refused): nothing is sent again, so nothing is kept.
    private func forgetChoice(_ key: String) { if v2Choices[key] != nil { v2Choices[key] = nil } }

    /// Take back an Always from the phone (ORCH-2622): the workspace takes it back and tells every place.
    func takeBack(_ grant: GrantItem) async {
        guard v2Pending[grant.id] == nil, grant.isLive, let phone = phoneId else { return }
        setV2Pending(grant.id, "take_back")
        do {
            try await sendDevice(V2Build.takeBack(grant, phone: phone))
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
        guard readsV2 || feedOn == true, let phone = phoneId else { return }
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
        do { try await sendDevice(msg); dropKept(msg) }
        catch {
            if Self.isRetryable(error) { keep(msg) } else { dropKept(msg) }
            showProblem(Self.v2Problem(error, workspace: senderName(ws)))
        }
    }
    static func isRetryable(_ error: Error) -> Bool {
        if error is URLError || error is PhoneKey.Locked { return true }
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
            do { try await sendDevice(m); dropKept(m) }
            catch { if !Self.isRetryable(error) { dropKept(m) } else { break } }
        }
    }

    private func announceV2(_ text: String) { showAnnouncement(text) }

    /// Plain words for a refused v2 send; never the relay's own text for anything but a 4xx it explains.
    static func v2Problem(_ error: Error, workspace: String) -> String {
        switch error {
        case RelayError.api(422, "needs_update", _): return "\(workspace) needs an update for this."
        case RelayError.api(409, "already_answered", _): return "This was already answered somewhere else."
        case RelayError.api(409, _, _): return "This was already decided somewhere else."
        case RelayError.api(403, "no_key", _), RelayError.api(422, "bad_signature", _): return "Pair this phone again to answer here."
        case RelayError.api(403, _, _): return "\(workspace) does not take this from your phone."
        case RelayError.api(404, _, _): return "Your server needs an update for this."
        case RelayError.network, is URLError: return "No connection. Try again in a moment."
        case is PhoneKey.Locked: return "Unlock your iPhone, then try again."
        default: return "That did not go through. Try again."
        }
    }
}
