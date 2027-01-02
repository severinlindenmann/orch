import Foundation
#if canImport(UIKit)
import UIKit
#endif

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
        // an Accept that waited goes out only for the result as it is now (ORCH-6361)
        if kept.contains(where: { $0["answer"] != nil }) { await loadItems() }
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
        feedWhole = false
        if feedState != false {
            if await loadFeed(generation) { return }
        }
        guard !v2Missing, generation == dataGeneration else { return }
        let reread = feedReread && feedState == false
        if reread { feedReread = false }
        var pulled: [V2Message] = [], cursor = reread ? nil : v2Cursor, pages = 0, whole = false
        while pages < 10 {
            let page: PhoneItemsPage
            do { page = try await relayClient.items(after: cursor, limit: 200) }
            catch RelayError.api(404, _, _) { if generation == dataGeneration { v2Missing = true }; return }
            catch { break }
            pulled += page.items.compactMap { V2Message($0) }
            if let n = page.next { cursor = n }
            pages += 1
            if page.more != true { whole = true; break }
        }
        let verdicts = await feedVerdicts(pulled)
        guard generation == dataGeneration else { return }   // signed out or paired again meanwhile
        v2Cursor = cursor
        var fold = v2   // what changed during the pull stays: the pages go on top of the fold as it is now
        if reread { fold.startReread() }
        for (m, v) in zip(pulled, verdicts) { fold.take(m, v) }
        settle(fold); feedWhole = whole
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
        // `reread` (ORCH-5779): after Accept the whole feed is read again on top of the fold, so what waited shows. The
        // fold on screen stays until the last page is here; a lost connection leaves the wish for the next pull.
        let reread = feedReread
        feedReread = false
        var items: [V2Message] = [], restart = false, cursor = reread ? nil : feedCursor, pages = 0, whole = false
        while pages < (reread ? 50 : 10) {
            let page: PhoneItemsPage
            do { page = try await relayClient.feed(after: cursor, limit: 200) }
            catch RelayError.api(404, _, _) where feedState == nil {
                guard generation == dataGeneration else { return true }
                feedState = false; feedReread = reread; return false
            }
            catch RelayError.api(422, _, _) where cursor != nil { cursor = nil; items = []; pulled = []; restart = true; continue }   // a cursor of another relay: read it again
            catch {
                guard generation == dataGeneration else { return true }
                if reread { feedReread = true; return feedState != nil }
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
            if page.more != true { whole = true; break }
        }
        guard generation == dataGeneration else { return true }
        let verdicts = await feedVerdicts(items)
        guard generation == dataGeneration else { return true }
        feedCursor = cursor
        var base = v2
        if reread { base.startReread() }   // first: lines of old tickets never checked go too, also when the relay lost the cursor
        var fold = restart ? V2Fold(keepingOldOf: base) : base
        for (m, v) in zip(items, verdicts) { fold.take(m, v) }
        settle(fold); feedWhole = whole
        return true
    }

    /// The check of a pull (FeedCheck, ORCH-5779). A key accepted or a switch turned while it ran: checked again.
    private func feedVerdicts(_ items: [V2Message]) async -> [FeedCheck.Verdict?] {
        while true {
            let keys = feedKeys
            let verdicts = await FeedCheck.verdicts(items, keys)
            if keys == feedKeys { return verdicts }
        }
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
    /// a decision in the browser show here at once). One stream at a time (the shell runs it once per active scene).
    /// ORCH-4238: it comes back by itself, however often it failed, with a pause that grows to a minute (after 5
    /// failures it used to stay away until the app was opened again); the 10 s pull runs while it is down.
    func followFeedLive() async {
        guard !useMock || watchInMock else { return }
        var failures = 0
        let generation = dataGeneration
        defer { liveUp = false }
        while !Task.isCancelled, generation == dataGeneration {
            if feedState == false { return }   // an older relay: push and the pull only
            guard feedState == true else {
                try? await Task.sleep(for: liveWait); continue   // the first pull decides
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
                    if let words = item.words { takeWords(words) } else { queueLive(item) }
                    if Task.isCancelled { flushLive(); return }
                }
                liveUp = false
                flushLive()
                failures = Self.liveFailures(failures, cleanEndAfter: Date().timeIntervalSince(opened))
            } catch RelayError.unauthorized { liveUp = false; flushLive(); return }
            catch RelayError.api(let status, _, _) where status == 404 || status == 429 { flushLive(); failures = max(failures + 1, 5) }   // asked to wait: the long pause
            catch { liveUp = false; flushLive(); failures += 1 }
            try? await Task.sleep(for: livePause(failures))
        }
    }

    /// The pause before the live stream is opened again: 2, 4, 8, 16, 32, then every 60 seconds.
    nonisolated static func livePause(after failures: Int) -> Duration { .seconds(min(60, 2 << min(max(failures, 0), 5))) }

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
        let keys = feedKeys
        for item in items {
            if let id = item.message["id"]?.string, skipping.contains(id) { continue }
            if let m = V2Message(item) { fold.take(m, FeedCheck.verdict(m, keys)) }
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
        guard let mark = readMark(workspace: workspace, ticket: ticket) else { return }
        rememberReadMark(mark)
        Task { [weak self] in
            do { try await self?.sendDevice(mark.message) }
            catch {
                // tried again when the chat is read next; a mark the relay refuses (beyond the chat's last line, a chat it
                // does not know yet) is not sent again for the same lines
                if Self.isRetryable(error) || self?.feedOn != true { self?.forgetReadMark(mark.key, mark.lines) }
            }
        }
    }
    struct OutgoingReadMark { let key: String; let lines: Int; let message: JSONValue }
    /// The mark of a chat as it stands now; nil = nothing new to tell, or nobody who understands it. `seenOnly`: only up
    /// to this phone's own mark (Read all is told later: what came meanwhile stays unread, ORCH-6215).
    func readMark(workspace: String, ticket: String?, seenOnly: Bool = false) -> OutgoingReadMark? {
        guard readsV2 || feedOn == true, let phone = phoneId else { return nil }
        let t = ticket.flatMap { self.ticket(workspace, $0) }
        let lines: Int
        let key: String
        if let ticket {
            guard let t else { return nil }
            key = ReadState.ticketKey(workspace, ticket)
            let mark = seenOnly ? readState.seen[key] ?? "" : nil
            lines = (t.view?.historyTail ?? []).filter { $0.chat && (mark == nil || ($0.at ?? "") <= mark!) }.count
        } else {
            let visible = Set(conversationItems(.general(workspace: workspace)).map(\.id))
            lines = v2.notes.values.filter {
                visible.contains($0.id) && $0.from == workspace && $0.chat == V2.generalChat(workspace)
            }.compactMap(\.seq).filter { !seenOnly || $0 <= readState.sequenceRead(ReadState.generalKey(workspace)) }.max() ?? 0
            key = ReadState.generalKey(workspace)
        }
        guard lines > 0, lines > (v2ReadSent[key] ?? 0) else { return nil }
        return OutgoingReadMark(key: key, lines: lines,
                                message: V2Build.read(workspace: workspace, ticket: ticket, key: t?.key, upTo: lines, phone: phone))
    }
    func rememberReadMark(_ m: OutgoingReadMark) {
        v2ReadSent[m.key] = m.lines
        UserDefaults.standard.set(v2ReadSent, forKey: "v2ReadSent")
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
            walked(V2Place.conversation(card.message, workspaces: Set(workspaces.map(\.id))))
            announceV2(choice == "no" ? "Not allowed. \(senderName(card.target)) is told." : "Allowed. \(senderName(card.target)) is told.")
            await loadItems()
        } catch {
            setV2Pending(card.id, nil); haptic(.error)
            if !Self.isRetryable(error) { forgetChoice(key) }
            showProblem(Self.v2Problem(error, workspace: senderName(card.target)))
            if case RelayError.api(409, _, _) = error { await loadItems() }   // shows where it was settled
        }
    }

    // MARK: a request's answer with undo (ORCH-5780, the same 2 s as the older card)

    /// Tap on an option or Discard: the card shows it at once, it is sent when the undo window ends or when the app
    /// leaves the screen (`sendChosenAnswersNow`).
    func chooseRequest(_ card: RequestCard, option: RequestCard.Option) {
        guard v2Chosen[card.id] == nil, v2Pending[card.id] == nil, card.isOpen, keptAnswer(to: card.id)?.isWaiting != true else { return }
        guard phoneId != nil, signsWrites else { showProblem("Pair this phone again to answer here."); return }
        setV2Answer(card.id, accepted: .some(nil), failed: .some(nil))
        setV2Chosen(card.id, ChosenRequest(card: card, option: option)); haptic(.light)
        v2ChosenTimers[card.id] = Task { [weak self, undoDelay] in
            try? await Task.sleep(for: undoDelay)
            guard !Task.isCancelled else { return }
            await self?.sendChosenRequest(card.id)
        }
    }
    func undoRequest(_ id: String) {
        guard v2Chosen[id] != nil else { return }
        takeBackHeld(id)   // tapped on its notification (ORCH-5927)
        takeBackAccept(id)
        v2ChosenTimers[id]?.cancel(); v2ChosenTimers[id] = nil; setV2Chosen(id, nil)
        haptic(.light)
    }
    /// Ends the undo window and sends the answer (a second call does nothing).
    func sendChosenRequest(_ id: String) async {
        guard let chosen = v2Chosen[id] else { return }
        v2ChosenTimers[id] = nil; setV2Chosen(id, nil)
        await answerRequest(v2.requests[id] ?? chosen.card, option: chosen.option)
    }
    func sendChosenRequestsNow() {
        // one tapped on a notification waits out its own time: coming back to take it back must not send it
        // (an Accept on Needs you too: ORCH-6361)
        let held = Set(HeldAnswer.all.keys).union(HeldAccept.all.keys), ids = v2Chosen.keys.filter { !held.contains($0) }
        guard !ids.isEmpty else { return }
        for id in ids { v2ChosenTimers[id]?.cancel() }
        #if canImport(UIKit)
        let holder = BackgroundTaskHolder()
        holder.id = UIApplication.shared.beginBackgroundTask(withName: "orch-request") { MainActor.assumeIsolated { holder.end() } }
        #endif
        Task { [weak self] in
            for id in ids { await self?.sendChosenRequest(id) }
            #if canImport(UIKit)
            holder.end()
            #endif
        }
    }
    // MARK: a member's allow question on its group's card (ORCH-6785)

    /// The questions this group's cards ask for, from the feed and the older list. One of the feed counts only where this
    /// phone can answer there; else the card says where to answer.
    func groupQuestions(_ group: PhoneGroup) -> [Question] {
        let asked = Set(group.messages.compactMap { $0.event?.questionMessage })
        let feed = phoneId != nil && signsWrites ? asked.compactMap { v2.requests[$0]?.groupQuestion } : []
        return feed + questions.filter { q in asked.contains(q.id) && !feed.contains { $0.id == q.id } }
    }
    /// Questions that need no answer from this phone any more: answered here or anywhere, on their way, or closed.
    var groupQuestionsDone: Set<String> {
        Set(answers.keys).union(pendingAnswers.keys).union(queuedAnswers.keys).union(v2Chosen.keys).union(v2Pending.keys).union(v2Accepted.keys)
            .union(v2.requests.values.filter { !$0.isOpen }.map(\.id))
    }
    /// The word this phone answered a feed question with, once the relay took it; nil when its workspace counts another
    /// answer or did not take this one.
    func ownFeedAnswer(_ id: String) -> String? {
        guard let card = v2.requests[id], let option = v2Accepted[id],
              RequestAnswerRules.receipt(pending: false, accepted: true, failed: false, state: card.state) != nil else { return nil }
        return card.options.first { $0.id == option }?.label
    }

    /// The option this phone chose, by the id it is kept under (own words and Discard are no options of the request).
    func requestOption(_ card: RequestCard, id: String) -> RequestCard.Option? {
        switch id {
        case RequestCard.Option.ownId: return RequestCard.Option.own(keptAnswer(to: card.id)?.answer ?? v2OwnWords[card.id] ?? "")
        case RequestCard.Option.discardId: return RequestCard.Option.discard
        default: return card.options.first { $0.id == id }
        }
    }

    /// Answer a request from the feed (§12.3): signed with this phone's key, settled by the relay at once ("Answered on
    /// the phone · sent" until the workspace checks it), first answer wins.
    /// `coldStart`: iOS woke the app for a tap on a notification, and the first pull may not have said yet which relay this is.
    /// `keeps` (an Accept whose time to undo is over, ORCH-6361): the message is written down first and goes out again with
    /// every refresh until the relay had its say, also after a restart: always the same message, so it counts once.
    func answerRequest(_ card: RequestCard, option: RequestCard.Option, coldStart: Bool = false, keeps: Bool = false) async {
        guard v2Pending[card.id] == nil, card.isOpen else { return }
        dropRefusedAnswer(to: card.id)   // one answer per question; a refused one with files makes room (ORCH-6312)
        guard keptAnswer(to: card.id) == nil else { return }
        guard let phone = phoneId, signsWrites || (coldStart && feedOn == nil && PhoneKey.current() != nil) else { showProblem("Pair this phone again to answer here."); return }
        setV2Answer(card.id, accepted: .some(nil), failed: .some(nil))
        if option.kind == .own { v2OwnWords[card.id] = option.label }
        setV2Pending(card.id, option.id); haptic(.light)
        // other words are another answer; the same words again are the same message
        let words = option.kind == .own ? "|\(V2.sha256(option.label).prefix(16))" : ""
        let key = "answer|\(card.id)|\(option.id)\(words)"
        let msg = choiceMessage(key) { V2Build.answer(card, option: option, phone: phone, clientId: $0) }
        if keeps { keep(msg) }
        do {
            try await sendDevice(msg)
            forgetChoice(key); dropKept(msg)
            setV2Answer(card.id, accepted: .some(option.id)); keepReview(card.id, words: option.label)
            walked(V2Place.conversation(card.message, workspaces: Set(workspaces.map(\.id))))
            announceV2((option.kind == .discard ? "Discarded. " : "Answered. ") + "\(senderName(card.owner)) is told.")
            await loadItems()
        } catch {
            // ORCH-3999: the chosen answer stays in sight as "Not sent" with Try again (it used to vanish without a word)
            setV2Pending(card.id, nil)
            if keeps, Self.isRetryable(error) { announceV2("No connection. Your answer waits on this phone."); return }
            haptic(.error)
            if !Self.isRetryable(error) { forgetChoice(key); dropKept(msg) }
            // answered elsewhere first (409): the card's own state says so, never a "Not sent" that cannot be sent again
            if case RelayError.api(409, _, _) = error {} else { setV2Answer(card.id, failed: .some(option.id)) }
            showProblem(Self.v2Problem(error, workspace: senderName(card.owner)))
            if case RelayError.api(409, _, _) = error { await loadItems() }
        }
    }

    /// Own words with files to a feed question (ORCH-6312): the message is built now and waits in the outbox behind its files.
    func answerRequest(_ card: RequestCard, words: String, typed: String, files: [DraftFile], in target: SendTarget) async throws {
        guard let phone = phoneId, signsWrites else { throw V2AnswerProblem.pairAgain }
        let msg = V2Build.answer(card, option: .own(words), phone: phone, clientId: UUID().uuidString.lowercased())
        setV2Answer(card.id, accepted: .some(nil), failed: .some(nil))
        try await answerWithFiles(files, to: card.id, feed: msg, answer: words, typed: typed, in: target)
        v2OwnWords[card.id] = words
        walked(V2Place.conversation(card.message, workspaces: Set(workspaces.map(\.id))))
    }
    enum V2AnswerProblem: LocalizedError {
        case pairAgain
        var errorDescription: String? { "Pair this phone again to answer here." }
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
        let generation = dataGeneration
        do { try await sendDevice(msg); dropKept(msg) }
        catch {
            guard generation == dataGeneration else { return }   // signed out meanwhile: nothing of the old pairing is kept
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
    private var kept: [JSONValue] {
        get {
            if let keptCommands { return keptCommands }
            let list = KeptCommands.load(KeptCommands.url(besideOutbox: outboxDirectory))
            keptCommands = list
            return list ?? []
        }
        set {
            let list = Array(newValue.suffix(20))
            guard list != kept else { return }
            keptCommands = list
            KeptCommands.save(list, to: KeptCommands.url(besideOutbox: outboxDirectory))
        }
    }
    /// A command this phone wrote stands in its own copy of the feed at once, also while it waits for a connection.
    func remember(_ msg: JSONValue) {
        guard let m = V2Message(PhoneItem(message: msg)) else { return }
        var f = v2; f.apply(m); setV2(f)
    }
    func keep(_ m: JSONValue) { if !kept.contains(where: { $0["id"] == m["id"] }) { kept += [m] } }
    private func dropKept(_ m: JSONValue) { kept = kept.filter { $0["id"] != m["id"] } }
    /// The kept commands, once per refresh; a refusal (not a lost connection) drops it.
    func flushKept() async {
        let generation = dataGeneration
        for m in kept {
            guard generation == dataGeneration else { return }   // signed out meanwhile: never sent under the next pairing
            if let id = m["reply_to"]?.string, m["answer"] != nil, acceptIsStale(id) {
                dropKept(m); HeldAccept.all[id] = nil; showProblem(HeldAccept.changed); continue
            }
            if m["answer"] != nil, !feedWhole { continue }   // what is open now is not known: with the next refresh
            do {
                try await sendDevice(m); dropKept(m)
                // an Accept that waited for a connection (ORCH-6361)
                if let id = m["reply_to"]?.string, let option = m["answer"]?["option"]?.string {
                    HeldAccept.all[id] = nil
                    setV2Answer(id, accepted: .some(option)); keepReview(id, words: HeldAccept.word)
                }
            } catch { if !Self.isRetryable(error) { dropKept(m); if let id = m["reply_to"]?.string { HeldAccept.all[id] = nil } } else { break } }
        }
    }

    func dropKeptAnswer(to id: String) { kept = kept.filter { $0["reply_to"]?.string != id || $0["answer"] == nil } }
    /// The answer to this request waits here for a connection.
    func waitsForConnection(_ id: String) -> Bool { kept.contains { $0["reply_to"]?.string == id && $0["answer"] != nil } }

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
