import Foundation
import CryptoKit
import UIKit

/// In-process fake of the phone endpoints with the shared dataset (Pilatus Workspace + Reports).
/// Same rules as the real relay: first answer wins (409 already_answered), `send` only to reachable workspaces.
actor MockRelay: RelayAPI {
    static let pilatus = "ws_pilatus001", reports = "ws_reports001"
    private(set) var sent: [(to: String, text: String)] = []
    /// Every `send` request that reached the relay (duplicates excluded), for tests.
    private(set) var requests: [SendRequest] = []
    private(set) var uploads: [String: Data] = [:]
    private var clientIds: [String: String] = [:]          // client_id -> message id (send and answer share one namespace)
    /// New-topic message id -> the ticket its ack named (ORCH-3546: an extra take sent with `join` goes on it).
    private var topicOfMessage: [String: String] = [:]
    private var mutes: [String: String?] = [:]
    private var hiddenOnes: Set<String> = []
    private var removed: Set<String> = []
    private var usedCodes: Set<String> = []
    private var phoneSettings = PhoneSettings()
    private(set) var newsPatches: [TicketNewsPatch] = []
    private var generalReceipts: [PhoneMessage] = []
    /// Test hooks. `autoDeliver`: the workspace acks (delivered_at) a phone text at once. `offline`: every call fails like no network.
    private(set) var autoDeliver = true
    var offline = false
    enum SpeechMode { case ok, capReached, off, failed }
    var speechMode: SpeechMode = .ok
    private var uploadFailures: [Int] = [], sendFailures: [Int] = [], answerFailures: [Int] = []
    /// Test hooks: the next upload / send calls fail with these statuses (one status per call), then work again.
    func queueUploadFailures(_ s: [Int]) { uploadFailures = s }
    func queueSendFailures(_ s: [Int]) { sendFailures = s }
    /// The next answers are refused with these statuses (ORCH-3694), one per answer.
    func queueAnswerFailures(_ s: [Int]) { answerFailures = s }
    private(set) var uploadCalls = 0
    /// Test hook (ORCH-3540): while on, every upload hangs like a big video on a slow network (at most 10 s).
    private var holdingUploads = false
    func holdUploads(_ on: Bool) { holdingUploads = on }
    /// Every answer request that reached the relay, duplicates included (ORCH-2126: a retry carries the original id and body).
    private(set) var answerRequests: [AnswerRequest] = []
    /// Test hooks (ORCH-2126): `holdAnswers` stores an answer, then keeps its reply back until `releaseAnswers`;
    /// `loseNextAnswerReply` stores the next answer and then fails like a dropped connection.
    private var holdAnswers = false, loseNextAnswerReply = false
    private var heldReplies: [CheckedContinuation<Void, Never>] = []
    var heldAnswerCount: Int { heldReplies.count }
    func setHoldAnswers(_ v: Bool) { holdAnswers = v }
    func releaseAnswers() { let h = heldReplies; heldReplies = []; for c in h { c.resume() } }
    func setLoseNextAnswerReply() { loseNextAnswerReply = true }
    /// Review stack: every verdict the relay accepted (question message id, verdict, plain answer), for tests.
    private(set) var verdicts: [(question: String, verdict: ReviewVerdict, answer: String)] = []
    /// The workspace's result for a verdict: `-mockReviewResult changed|applied` (nothing when unset: the card stays "Sent").
    private let reviewResult = UserDefaults.standard.string(forKey: "mockReviewResult")
    private var reviewResultOverride: String?
    func setReviewResult(_ r: String?) { reviewResultOverride = r }
    func setAutoDeliver(_ v: Bool) { autoDeliver = v }
    /// The result of the walk gets another picture (or another file) while it waits for the person.
    func changeWalkResult(_ view: TicketSnapshot) {
        updateLog.append(TicketUpdate(id: "m_walkchange" + String(updateLog.count), workspace: Self.pilatus, workspaceName: "Pilatus Workspace", ticket: Self.reviewTicketId,
                                      kind: "result", title: view.title, text: "A new version.", replyTo: nil, at: Self.now(), key: "DT-2", ticketView: view))
    }
    func setOffline(_ v: Bool) { offline = v }
    /// Test hooks (ORCH-5517, #6358): settings changes equal to one of these are slow, and then refused or saved; every
    /// other one is saved at once. The same for a refused Mute all.
    private var slowRefusedSettings: [SettingsPatch] = [], slowSavedSettings: [SettingsPatch] = [], slowRefusedMuteAll = false
    func refuseSettingsSlowly(_ p: SettingsPatch...) { slowRefusedSettings = p }
    func saveSettingsSlowly(_ p: SettingsPatch...) { slowSavedSettings = p }
    func refuseMuteAllSlowly() { slowRefusedMuteAll = true }
    func setSpeechMode(_ m: SpeechMode) { speechMode = m }
    private(set) var speechRequests: [(id: String, lang: String?)] = []
    private var answered: [String: String] = [:]
    private var signedOut = false
    /// The relay took a sign-out of this phone (tests, ORCH-3695).
    var isSignedOut: Bool { signedOut }
    private var counter = 0, updateCounter = 0
    private let latency: Duration

    /// Simulator evidence hooks: `-mockLatencyMs N`, `-mockFail YES` (network error), `-mockEmpty YES` (no workspaces or questions).
    private let fail = UserDefaults.standard.bool(forKey: "mockFail")
    private let empty = UserDefaults.standard.bool(forKey: "mockEmpty")

    #if DEBUG
    // Opt-in fake server storage for the mute-all relaunch UI test only.
    private static let muteAllStorageKey = "mockPersistedMuteAllUntil"
    #endif

    /// `today` (the app on the demo relay, so the screen tests see it): the plain ticket questions come as feed requests,
    /// the card people see (ORCH-5780). Unit tests of the older card keep the default.
    init(latency: Duration? = nil, today: Bool = false) {
        #if DEBUG
        if UserDefaults.standard.bool(forKey: "mockPersistMuteAll") {
            if UserDefaults.standard.bool(forKey: "resetState") {
                UserDefaults.standard.removeObject(forKey: Self.muteAllStorageKey)
            }
            phoneSettings.muteAllUntil = UserDefaults.standard.string(forKey: Self.muteAllStorageKey)
        }
        // Same title AND group id, different host: mute identity must include the host.
        // Separate opt-in leaves existing group/room counts unchanged.
        if UserDefaults.standard.bool(forKey: "mockMuteGroupPair") {
            names[GroupMock.finance] = "Finance"
            names[GroupMock.home] = "Home"
            for host in [GroupMock.finance, GroupMock.home] {
                received.append(PhoneMessage(message: TextMessage(id: "m_mutepair_" + host,
                    from: host, to: "phones", type: "text", createdAt: Self.now(), ticket: "t_mutepair",
                    body: TextBody(text: "Group mute isolation fixture", group: GroupInfo(
                        id: "grp_t_mutepair", host: host, title: "Mute isolation",
                        members: [GroupMember(ws: host, name: names[host] ?? "Workspace")], seq: 1)),
                    key: "MUTE-1", replyTo: nil), workspaceName: names[host] ?? "Workspace"))
            }
        }
        #endif
        if UserDefaults.standard.bool(forKey: "mockMakeTicket") { all.append(Self.makeTicketQuestion) }
        // Team chat step 2 (ORCH-1175): PIL-13's chat holds Sales (added by you) and Bank (older orch), a line from Sales and
        // the helper's ask to add Reports. Opt-in keeps other counts unchanged.
        if UserDefaults.standard.bool(forKey: "mockTeamChat") {
            teamOn = true
            names[Self.sales] = "Sales"; names[Self.bank] = "Bank"
            received.append(Self.teamCopy(id: "m_teamsales0000001", text: "Sales here: the dealer prices are 8% under list; both field types work for us.",
                                          origin: Self.sales, at: "2026-11-04T10:36:00Z", members: Self.teamStart, seq: 4))
            if !today { all.append(Self.teamAskQuestion) }
        }
        // Team chat step 1 (ORCH-1169): PIL-13 gets chat lines with names before its open question. Opt-in keeps other counts unchanged.
        if UserDefaults.standard.bool(forKey: "mockTicketChat") {
            updateLog.append(TicketUpdate(id: "m_ticketchatupd001", workspace: Self.pilatus, workspaceName: "Pilatus Workspace",
                ticket: "t_7k3f9q", kind: "question", title: "Rename field X in ingestion job", text: "DATE or TIMESTAMP?", replyTo: nil,
                at: "2026-11-04T10:41:00Z", key: "PIL-13", ticketView: Self.ticketChatView))
        }
        if UserDefaults.standard.bool(forKey: "mockReview") {
            all.append(Self.reviewQuestion)
            updateLog.append(TicketUpdate(id: "m_reviewupdate001", workspace: Self.pilatus, workspaceName: "Pilatus Workspace",
                ticket: Self.reviewTicketId, kind: "result", title: Self.reviewView.title, text: "Your fish test page is ready.", replyTo: nil,
                at: Self.now(), key: "DT-2", ticketView: UserDefaults.standard.bool(forKey: "mockWalk") ? WalkMock.view() : Self.reviewView))
        }
        // ORCH-6361: with -mockReview the result is one picture; one ticket at work, one finished today, a reason under a question
        if UserDefaults.standard.bool(forKey: "mockWalk") {
            updateLog += WalkMock.updates(at: Self.now())
            if let i = all.firstIndex(where: { $0.id == "m_q1date0ts0000001" }) { all[i] = WalkMock.withReason(all[i]) }
        }
        #if DEBUG
        // #465: an agent's result still awaits the person's verdict. Opt-in keeps other fixture counts unchanged.
        if UserDefaults.standard.bool(forKey: "mockDoneReview") {
            for (ticket, title) in [("t_donerev1", "Done, verdict asked"), ("t_donerev2", "Done, no question")] {
                updateLog.append(TicketUpdate(id: "m_doneupdate_" + ticket, workspace: Self.pilatus, workspaceName: "Pilatus Workspace",
                    ticket: ticket, kind: "result", title: title, text: "The helper finished the work.", replyTo: nil,
                    at: Self.now(), ticketView: TicketSnapshot(title: title, status: "review", running: false)))
            }
            all.append(Question(message: QuestionMessage(schema: "orch.msg/1", id: "m_donereview00001", from: Self.pilatus,
                to: "phones", type: "question", createdAt: Self.now(), ticket: "t_donerev1",
                body: QuestionBody(questionId: "review-1", title: "Done, verdict asked", text: "Is this done?",
                    options: ["accept", "changes"], recommended: nil, review: true)), workspaceName: "Pilatus Workspace"))
        }
        #endif
        #if DEBUG
        // ORCH-742: a saved ticket Prepare filled (Prepared, What I found) and one it is still preparing. Opt-in.
        if UserDefaults.standard.bool(forKey: "mockAwayFiles"), let i = updateLog.firstIndex(where: { $0.ticket == "t_q3sum1" }) { updateLog[i] = Self.withAway(updateLog[i]) }
        if UserDefaults.standard.bool(forKey: "mockPrepare") {
            for (ticket, key, view) in [("t_prepspring", "PIL-31", Self.preparedView), ("t_prepsurvey", "PIL-32", Self.preparingView)] {
                updateLog.append(TicketUpdate(id: "m_prepupdate_" + ticket, workspace: Self.pilatus, workspaceName: "Pilatus Workspace",
                    ticket: ticket, kind: "note", title: view.title ?? "", text: "Saved.", replyTo: nil, at: Self.now(), key: key, ticketView: view))
            }
        }
        #endif
        if UserDefaults.standard.bool(forKey: "mockReviewStack") { all.append(contentsOf: MockReviewStack.questions) }
        if UserDefaults.standard.bool(forKey: "mockRunCards") { all.append(contentsOf: MockReviewStack.runQuestions) }
        if UserDefaults.standard.bool(forKey: "mockAllow") { all.append(Self.allowQuestion) }
        if UserDefaults.standard.bool(forKey: "mockGroups") {
            for (id, name) in GroupMock.names where names[id] == nil { names[id] = name }
            #if DEBUG
            let long = UserDefaults.standard.bool(forKey: "mockLongGroup")
            #else
            let long = false
            #endif
            // `-mockGroupFeed YES` (ORCH-6756): the group's lines come on the one feed, as from a workspace of today
            if UserDefaults.standard.bool(forKey: "mockGroupFeed") {
                feedOn = true
                v2Log += GroupMock.feed(GroupMock.messages(long: long, feed: true))
                // `-mockGroupAskOld YES`: Bank's orch is from before ORCH-6785 and does not name the group
                v2Log.append(GroupMock.feedQuestion(at: V2.now(), named: !UserDefaults.standard.bool(forKey: "mockGroupAskOld")))
            } else {
                received.append(contentsOf: GroupMock.messages(long: long))
                all.append(GroupMock.question(at: Self.now()))
            }
        }
        #if DEBUG
        if UserDefaults.standard.bool(forKey: "mockSpaces") { all += SpaceMock.questions; updateLog += SpaceMock.updates }
        if UserDefaults.standard.bool(forKey: "mockBig") {   // ORCH-6217: a phone after months of use, in place of the small demo
            names = Dictionary(uniqueKeysWithValues: MockBig.names.map { ($0.id, $0.name) })
            all = MockBig.questions(); updateLog = MockBig.updates(); received = MockBig.messages(); sentMessages = []
        }
        #endif
        if UserDefaults.standard.bool(forKey: "mockMemo") { received.append(Self.memo) }
        if UserDefaults.standard.bool(forKey: "mockLong") { received.append(Self.longReport) }   // draft A Details shots (ORCH-2537)
        if let state = UserDefaults.standard.string(forKey: "mockToolAlert") { received.append(Self.toolAlert(state)) }
        if UserDefaults.standard.bool(forKey: "mockChatDays") { let d = Self.chatDays(); sentMessages += d.sent; received += d.received }
        if UserDefaults.standard.bool(forKey: "mockGeneral") { let d = Self.generalDays(); sentMessages += d.sent; received += d.received }
        if UserDefaults.standard.bool(forKey: "mockEarlier") {
            for (id, name) in GroupMock.names where names[id] == nil { names[id] = name }
            received += Self.earlierDays()
        }
        // Command cards, the Always list and Take back (ORCH-2600): Management asks Pilatus to start a ticket, Reports may
        // make tickets in Pilatus without asking. Opt-in keeps other counts unchanged.
        if UserDefaults.standard.bool(forKey: "mockCommands") {
            phoneSettings.msg = V2Caps(versions: [1])   // the relay knows v1 only until the app says it reads v2
            v2Log = MockV2.seed()
        }
        // The one device feed (§12, ORCH-2834): the relay has `/v1/feed`; Pilatus asks its person a request there.
        if UserDefaults.standard.bool(forKey: "mockFeed") {
            feedOn = true
            if v2Log.isEmpty { v2Log = MockV2.seed() }
            v2Log.append(MockV2.request())
            // two plain questions of tickets as a workspace of today sends them (ORCH-5780): own words and Discard are taken,
            // the second shows a picture for an option
            v2Log += [MockV2.ticketQuestion(), MockV2.pictureQuestion()]
            // `-mockSigningKey YES`: Pilatus signs what it sends; its words wait until it is accepted (ORCH-5779)
            if UserDefaults.standard.bool(forKey: "mockSigningKey") { v2Log = v2Log.map(MockV2.signed) }
        }
        // ORCH-5928: `-mockRun on|off`: a helper of Pilatus renames photos and can be stopped; off = its computer is off
        if let run = UserDefaults.standard.string(forKey: "mockRun") {
            feedOn = true
            v2Log.append(MockV2.running(at: V2.now(Date().addingTimeInterval(run == "off" ? -1800 : -120))))
        }
        // ORCH-5927: `-demoAnswerPush YES`: a question with two short options, signed, as its notification brings it
        if UserDefaults.standard.bool(forKey: "demoAnswerPush") { feedOn = true; v2Log.append(MockV2.dayPush) }
        let ms = UserDefaults.standard.integer(forKey: "mockLatencyMs")
        self.latency = latency ?? .milliseconds(ms > 0 ? ms : 150)
        // The sample questions of tickets move from the older list to the feed, with their ticket's page (title and key), as
        // a workspace of today sends them (onesend.py `to_person`). Same message ids. Here in `init`: no method call yet.
        if today, !empty {   // a comma: `&&` would capture self and end the access to its properties here
            var plain = all.filter { $0.message.id == "m_q1date0ts0000001" || $0.message.id == "m_q2friday00000002" }
            all.removeAll { q in plain.contains { $0.id == q.id } }
            if UserDefaults.standard.bool(forKey: "mockTeamChat") { plain.append(Self.teamAskQuestion) }
            feedOn = true
            for q in plain {
                let m = q.message
                guard let ticket = m.ticket else { continue }
                v2Log.append(MockV2.ticketRequest(m.id, ticket: ticket, question: m.body.text, options: m.body.options,
                                                  at: m.createdAt, recommended: m.body.recommended, because: m.body.because, questionId: m.body.questionId,
                                                  from: m.from, workspaceName: q.workspaceName))
                // `-mockSigningKey YES`: signed like the other requests, so it waits for Accept too
                if UserDefaults.standard.bool(forKey: "mockSigningKey"), let last = v2Log.indices.last { v2Log[last] = MockV2.signed(v2Log[last]) }
                guard !updateLog.contains(where: { $0.workspace == m.from && $0.ticket == ticket }) else { continue }
                let title = m.body.title ?? m.body.text
                updateLog.append(TicketUpdate(id: "m_upd_" + ticket, workspace: m.from, workspaceName: q.workspaceName, ticket: ticket,
                    kind: "question", title: title, text: m.body.text, replyTo: nil, at: m.createdAt, key: m.key,
                    ticketView: TicketSnapshot(title: title, status: "waiting", running: false)))
            }
        }
    }

    // MARK: orch.msg/2 (ORCH-2600)

    /// Every v2 item the phone can list, oldest first, and every v2 message the phone sent (tests read both).
    private(set) var v2Log: [PhoneItem] = []
    private(set) var v2Sent: [JSONValue] = []
    private var v2Rev: [String: Int] = [:]
    func seedV2(_ items: [PhoneItem]) { v2Log = items }
    /// Test hook: what the relay says this phone reads (nil = an older relay without `msg`).
    func setSettingsMsg(_ caps: V2Caps?) { phoneSettings.msg = caps }
    func appendV2(_ item: PhoneItem) { v2Log.append(item) }

    func items(after: String?, limit: Int?) async throws -> PhoneItemsPage {
        try await check()
        let start = after.flatMap(Int.init) ?? 0
        guard start >= 0, start <= v2Log.count else { throw Self.invalid("`after` is not a place in this list.") }
        let n = min(max(limit ?? 100, 1), 200)
        let page = Array(v2Log[start..<min(v2Log.count, start + n)])
        return PhoneItemsPage(items: page, next: page.isEmpty ? nil : String(start + page.count), more: start + page.count < v2Log.count)
    }

    func sendV2(_ m: JSONValue) async throws -> V2Receipt {
        try await check()
        guard m["schema"]?.string == V2.schema, let id = m["id"]?.string, m["from"]?.string == "ph_iphone0001" else {
            throw Self.invalid("Send an orch.msg/2 message here.")
        }
        if let same = v2Sent.first(where: { $0["id"]?.string == id }) {
            if same == m { return V2Receipt(id: id, duplicate: true) }
            throw RelayError.api(status: 409, code: "conflict", message: "This message id was already used for another message.")
        }
        guard let to = m["to"]?.string, reachable(to) else {
            throw RelayError.api(status: 403, code: "not_allowed", message: "That workspace is not on this phone's list.")
        }
        v2Sent.append(m)
        v2Log.append(PhoneItem(message: m, workspaceName: names[to]))
        // the workspace's answer, as commands.sync would send it on its next pull
        switch (m["kind"]?.string, m["subtype"]?.string) {
        case ("message", "decision"):
            guard let of = m["reply_to"]?.string, let card = v2Log.first(where: { $0.message["id"]?.string == of }) else { break }
            let choice = m["decision"]?["choice"]?.string
            let value = choice == "no" ? "refused" : "allowed"
            v2Log.append(MockV2.item(of: of, from: to, value: value, rev: nextRev(of), where_: "phone", by: "human:ph_iphone0001"))
            if choice == "always", let cmd = card.message.object {
                let scope = m["decision"]?["grant"]?["scope"] ?? .object(["of": .string("chat"), "chat": cmd["chat"] ?? .null])
                v2Log.append(MockV2.grant(id: "g_mock" + V2.randomTail(8), sender: cmd["from"]?.string ?? "", receiver: to,
                                          action: cmd["subtype"]?.string ?? "start_ticket", scope: scope))
            }
        case ("state", "grant"):
            if var g = m["state"]?["grant"]?.object {
                g["taken_back_by"] = .string("human:ph_iphone0001")
                v2Log.append(PhoneItem(message: MockV2.state(from: to, chat: m["chat"]?.string, subtype: "grant",
                                                             state: ["grant": .object(g), "at": .string(V2.now())]), workspaceName: names[to]))
            }
        case ("command", "stop_ticket"):
            if !workspaceOff { finishStop(id, from: to, ticket: m["ticket"]) }
        case ("command", _):
            v2Log.append(MockV2.item(of: id, from: to, value: "open", rev: nextRev(id), where_: nil, by: nil))
        default: break
        }
        return V2Receipt(id: id)
    }
    /// ORCH-5928: the computer of the Stop demo is off: a Stop waits on the server (`-mockRun off`).
    private var workspaceOff = UserDefaults.standard.string(forKey: "mockRun") == "off"
    /// The workspace stops the helper as commands.py `stop_run` does: Stopping at once, then stopped and a page without a run.
    private func finishStop(_ id: String, from: String, ticket: JSONValue?) {
        v2Log.append(MockV2.item(of: id, from: from, value: "allowed", rev: nextRev(id), where_: "phone", by: "human:ph_iphone0001"))
        v2Log.append(MockV2.item(of: id, from: from, value: "started", rev: nextRev(id), where_: nil, by: nil))
        Task {
            try? await Task.sleep(for: .seconds(2))
            v2Log.append(MockV2.item(of: id, from: from, value: "finished", rev: nextRev(id), where_: "phone", by: "human:ph_iphone0001"))
            v2Log.append(MockV2.page(from: from, ticket: ticket?["id"]?.string ?? "", view: ["title": .string("Rename the product photos"), "status": .string("active"),
                                                                                                "running": .bool(false), "light": .bool(true)], rev: 2))
        }
    }
    private func nextRev(_ of: String) -> Int { v2Rev[of, default: 1] += 1; return v2Rev[of]! }

    /// Find a ticket (ORCH-5923): the answers the demo app, which has no feed, takes itself; `findSilent` never answer (tests).
    private var foundItems: [PhoneItem] = []
    private var findSilent: Set<String> = []
    func takeFound() -> [PhoneItem] { defer { foundItems = [] }; return foundItems }
    func setFindSilent(_ ws: Set<String>) { findSilent = ws }

    // MARK: The one device feed (message-standard.md §12, ORCH-2834)

    /// The relay has `/v1/feed` (a relay before §12 answers 404 and the phone keeps `/v1/phone/items`).
    private(set) var feedOn = false
    /// Every signed body the phone sent to `/v1/feed/messages`, envelope included (tests read them).
    private(set) var feedSent: [JSONValue] = []
    /// The relay's settled value per item (§12.3: first wins).
    private var settledAt: [String: FeedReceipt.Settled] = [:]
    func setFeedOn(_ on: Bool) { feedOn = on }
    /// client_id -> the answer or decision first sent under it (§3.1: identical again = the first result, else 409).
    private var feedChoices: [String: JSONValue] = [:]
    /// Test hook: the next answer or decision is taken and settled, but its reply never reaches the phone (ORCH-5612).
    private var loseNextReply = false
    func loseNextFeedReply() { loseNextReply = true }
    /// Test hook: the item's owner says its word with the next rev (confirms or overrides the relay, §12.4).
    func ownerState(of: String, from: String, value: String, where_: String) {
        v2Log.append(MockV2.item(of: of, from: from, value: value, rev: nextRev(of), where_: where_, by: nil))
        settledAt[of] = .init(value: value, where_: where_)
    }
    /// Test hook: another device of the person answered or decided first; the relay settled it (§12.3).
    func settledElsewhere(of: String, from: String, value: String, where_: String) {
        v2Log.append(MockV2.item(of: of, from: from, value: value, rev: nextRev(of), where_: where_, by: "human:ph_browser0001", relay: true))
        settledAt[of] = .init(value: value, where_: where_)
    }

    func feed(after: String?, limit: Int?) async throws -> PhoneItemsPage {
        try await check()
        guard feedOn else { throw RelayError.api(status: 404, code: "not_found", message: "Not found.") }
        let start = after.flatMap(Int.init) ?? 0
        guard start >= 0, start <= v2Log.count else { throw Self.invalid("`after` is not a place in this feed.") }
        let n = min(max(limit ?? 100, 1), 200)
        var page = Array(v2Log[start..<min(v2Log.count, start + n)])
        for i in page.indices { page[i].cursor = String(start + i + 1) }
        return PhoneItemsPage(items: page, next: page.isEmpty ? nil : String(start + page.count), more: start + page.count < v2Log.count)
    }

    func feedLive(after: String?) async throws -> AsyncThrowingStream<PhoneItem, Error> {
        let page = try await feed(after: after, limit: 200)
        return AsyncThrowingStream { cont in
            for item in page.items { cont.yield(item) }
            cont.finish()
        }
    }

    func sendFeed(_ body: JSONValue) async throws -> FeedReceipt {
        try await check()
        guard feedOn else { throw RelayError.api(status: 404, code: "not_found", message: "Not found.") }
        guard var m = body.object, let env = m.removeValue(forKey: "envelope") else {
            throw RelayError.api(status: 422, code: "bad_signature", message: "The signature does not check with this device's key.")
        }
        let msg = JSONValue.object(m)
        // the relay's check (relay feed.rs check_device_sig): the key from the pairing, the signature, the same message
        guard let key = PhoneKey.current() else {
            throw RelayError.api(status: 403, code: "no_key", message: "This device has no signing key. Pair it again to answer, decide or mark as read.")
        }
        let pub = [UInt8](key.publicKey.rawRepresentation)
        guard let envAny = try? JSONSerialization.jsonObject(with: Data(env.canonical.utf8)),
              let e = try? MessageSignature.readEnvelope(envAny), e.keyId == MessageSignature.keyId(pub),
              MessageSignature.verifyRaw(pub: pub, data: MessageSignature.signatureInput(purpose: "msg", signed: e.signed), sig: e.sig) else {
            throw RelayError.api(status: 422, code: "bad_signature", message: "The signature does not check with this device's key.")
        }
        guard (try? JSONDecoder().decode(JSONValue.self, from: Data(e.signed))) == msg else {
            throw RelayError.api(status: 422, code: "signed_mismatch", message: "The request does not say what the signed message says.")
        }
        guard msg["relay"] == nil, msg["via"] == nil else { throw Self.invalid("`via` and `relay` are set only by the relay. Send the message without them.") }
        feedSent.append(body)
        let sub = msg["subtype"]?.string ?? ""
        guard msg["kind"]?.string == "message", sub == "answer" || sub == "decision" else {
            if msg["kind"]?.string == "state", sub == "read" {
                guard let to = msg["to"]?.string, reachable(to) else { throw RelayError.api(status: 403, code: "not_allowed", message: "Not on this device's list.") }
                var w = m; w["via"] = .object(["by": .string("phone"), "person": .string("human:ph_iphone0001"), "verified": .bool(true)])
                v2Log.append(PhoneItem(message: .object(w), workspaceName: names[to]))
                return FeedReceipt(id: msg["id"]?.string)
            }
            let r = try await sendV2(msg)
            return FeedReceipt(id: r.id, duplicate: r.duplicate)
        }
        // §12.3: settle at once, first wins; the relay writes the item's state from its owner with `relay`
        guard let of = msg["reply_to"]?.string, let item = v2Log.first(where: { $0.message["id"]?.string == of })?.message,
              let to = msg["to"]?.string, reachable(to) else {
            throw RelayError.api(status: 404, code: "not_found", message: "No such item.")
        }
        // the same client_id again, before the item's state (relay feed.rs settle)
        let cid = msg[sub]?["client_id"]?.string
        if let cid, let first = feedChoices[cid] {
            guard first == msg else { throw RelayError.api(status: 409, code: "conflict", message: "This client_id was already used for another answer.") }
            return FeedReceipt(id: msg["id"]?.string, settled: settledAt[of], duplicate: true)
        }
        if let done = settledAt[of] {
            throw RelayError.api(status: 409, code: sub == "answer" ? "already_answered" : "already_decided",
                                 message: "Already settled \(done.where_ ?? "")")
        }
        if sub == "answer" {   // the relay's check (msgv2.rs, ms_answer): a listed option, or own words where they are taken
            let rq = item["request"], a = msg["answer"], listed = rq?["options"]?.array?.contains { $0["id"] == a?["option"] } == true
            let own = a?["option"]?.string == "other" && rq?["free_text"] == .bool(true) && a?["text"]?.string?.isEmpty == false
            guard a?["option"]?.string == "other" ? own : listed else { throw Self.invalid("That is not an option of this request.") }
        }
        let value = sub == "answer" ? "answered" : (msg["decision"]?["choice"]?.string == "no" ? "refused" : "allowed")
        var w = m; w["via"] = .object(["by": .string("phone"), "person": .string("human:ph_iphone0001"), "verified": .bool(true)])
        v2Log.append(PhoneItem(message: .object(w), workspaceName: names[to]))
        let rev = nextRev(of)
        v2Log.append(MockV2.item(of: of, from: item["kind"]?.string == "command" ? (item["command"]?["target"]?.string ?? to) : (item["from"]?.string ?? to),
                                 value: value, rev: rev, where_: "phone", by: "human:ph_iphone0001", relay: true))
        let st = FeedReceipt.Settled(value: value, rev: rev, where_: "phone", at: V2.now())
        settledAt[of] = st
        if of == Self.teamAskQuestion.id, msg["answer"]?["option"]?.string == "add" { teamAdd(Self.reports) }
        if msg["body"]?["discard"] == .bool(true) {   // the workspace closes it (onesend.py device_answer)
            v2Log.append(MockV2.item(of: of, from: to, value: "taken_back", rev: nextRev(of), where_: "phone", by: nil, reason: "Discarded by the person"))
        }
        if let cid { feedChoices[cid] = msg }
        if loseNextReply { loseNextReply = false; throw URLError(.networkConnectionLost) }
        return FeedReceipt(id: msg["id"]?.string, settled: st)
    }

    static var makeTicketQuestion: Question {
        Question(message: QuestionMessage(schema: "orch.msg/1", id: "m_maketicket00001", from: pilatus,
            to: "phones", type: "question", createdAt: now(), ticket: nil,
            body: QuestionBody(questionId: "proposal-m_maketicket00001", title: "Check the backups",
                text: "Here is a ticket for Friday 13 Nov.", options: ["make", "not_now"], recommended: nil,
                proposal: "make_ticket", when: "2026-11-13")), workspaceName: "Pilatus Workspace")
    }

    private var names = [pilatus: "Pilatus Workspace", reports: "Reports"]
    private var all: [Question] = [
        Question(message: QuestionMessage(schema: "orch.msg/1", id: "m_q1date0ts0000001", from: pilatus, to: "phones", type: "question",
                                          createdAt: "2026-11-04T10:41:00Z", ticket: "t_7k3f9q",
                                          body: QuestionBody(questionId: "q1", title: "Rename field X in ingestion job", text: "DATE or TIMESTAMP?",
                                                             options: ["DATE", "TIMESTAMP"], recommended: "TIMESTAMP"), key: "PIL-13"),
                 workspaceName: "Pilatus Workspace"),
        Question(message: QuestionMessage(schema: "orch.msg/1", id: "m_q2friday00000002", from: reports, to: "phones", type: "question",
                                          createdAt: "2026-11-04T10:50:00Z", ticket: "t_r2w8k3",
                                          body: QuestionBody(questionId: "q1", title: "Weekly report", text: "Send the report on Friday this week?",
                                                             options: ["Yes", "No"], recommended: "Yes"), key: "RGS-5"),
                 workspaceName: "Reports"),
    ]

    // MARK: Team chat step 2 (-mockTeamChat YES)
    static let sales = "ws_sales00001", bank = "ws_bank000001"
    private var teamOn = false
    private var teamSeq = 4
    private var teamMembers = teamStart
    static let teamStart: [GroupMember] = [
        GroupMember(ws: pilatus, name: "Pilatus Workspace", look: GroupLook(icon: "mountain", color: "teal"), joinedAt: "2026-11-04T10:20:00Z", orchVersion: "0.9.5", chatGroups: 2),
        GroupMember(ws: sales, name: "Sales", look: GroupLook(icon: "briefcase", color: "amber"), addedBy: "you", joinedAt: "2026-11-04T10:25:00Z", orchVersion: "0.9.5", chatGroups: 2),
        GroupMember(ws: bank, name: "Bank", look: GroupLook(icon: "wallet", color: "blue"), addedBy: pilatus, joinedAt: "2026-11-04T10:28:00Z"),
    ]
    /// The helper may only ask: "Add Reports to this chat?" with Add / Not now (a plain two-option question, ORCH-1173).
    static let teamAskQuestion = Question(message: QuestionMessage(schema: "orch.msg/1", id: "m_teamaskadd000001", from: pilatus, to: "phones", type: "question",
        createdAt: "2026-11-04T10:39:00Z", ticket: "t_7k3f9q",
        body: QuestionBody(questionId: "q2", title: "Rename field X in ingestion job", text: "Add Reports to this chat? Its helper knows the monthly report.",
                           options: ["Add", "Not now"], recommended: "Add"), key: "PIL-13"), workspaceName: "Pilatus Workspace")
    /// A quiet copy of a group message the ticket's workspace sends the phones (chat groups §2, v2 members).
    private static func teamCopy(id: String, text: String, origin: String, at: String, event: GroupEvent? = nil, members: [GroupMember], seq: Int) -> PhoneMessage {
        let group = GroupInfo(id: "grp_t_7k3f9q", host: Self.pilatus, title: "Rename field X in ingestion job", members: members, seq: seq)
        return PhoneMessage(message: TextMessage(id: id, from: Self.pilatus, to: "phones", type: "text", createdAt: at, ticket: "t_7k3f9q",
            body: TextBody(text: text, update: TextUpdate(kind: "note"), group: group, groupEvent: event, by: origin, via: "helper",
                           origin: GroupOrigin(id: id + "o", from: origin, at: at)), key: "PIL-13"), workspaceName: "Pilatus Workspace")
    }
    /// The ticket's workspace adds a workspace the person chose (Add sheet or the helper's card) and tells the phones.
    private func teamAdd(_ ws: String) {
        guard teamOn, !teamMembers.contains(where: { $0.ws == ws }) else { return }
        let at = Self.now()
        teamMembers.append(GroupMember(ws: ws, name: names[ws] ?? "Workspace", addedBy: "you", joinedAt: at, orchVersion: "0.9.5", chatGroups: 2))
        counter += 1
        teamSeq += 1
        received.append(Self.teamCopy(id: String(format: "m_teamadd%09d", counter), text: "You added \(names[ws] ?? "a workspace") to this chat", origin: Self.pilatus, at: at,
                                      event: GroupEvent(kind: "member_added", ws: ws, name: names[ws], fromSeq: teamSeq), members: teamMembers, seq: teamSeq))
    }

    /// Texts workspaces sent to this phone (the mock has one reply from Pilatus waiting).
    private var received: [PhoneMessage] = [
        PhoneMessage(message: TextMessage(id: "m_reply0phone00001", from: pilatus, to: "ph_iphone0001", type: "text",
                                          createdAt: "2026-11-04T10:44:00Z", ticket: nil,
                                          body: TextBody(text: "Yes, I can answer your phone. The report is ready.")),
                     workspaceName: "Pilatus Workspace"),
    ]

    /// A tool warning (contracts/tool-alert.md) on the Pilatus workspace: `-mockToolAlert soon|renew|works` (screenshots, UI tests).
    static func toolAlert(_ state: String) -> PhoneMessage {
        let text = state == "renew"
            ? "The Claude Code login stopped working. Helpers stopped on 3 tickets and start no new work: DM1-12, DM1-14, DM1-15. Renew it on your computer."
            : state == "works" ? "The Claude Code login works again."
            : "The Claude Code login ends on Monday 23 November at 22:24. After that helpers stop on 3 tickets: DM1-12, DM1-14, DM1-15. Renew it on your computer."
        let alert = ToolAlert(name: "claude", label: "Claude Code login", kind: "login", state: state, endsAt: "2026-11-23T21:24:00Z",
                              stops: state == "works" ? [] : ["DM1-12", "DM1-14", "DM1-15"], noNewWork: state == "renew")
        return PhoneMessage(message: TextMessage(id: "m_mocktoolalert01", from: pilatus, to: "phones", type: "text", createdAt: now(), ticket: nil,
                                                 body: TextBody(text: text, toolAlert: alert)),
                            workspaceName: "Pilatus Workspace")
    }

    /// A long answer the workspace marked `speak`: shows the memo bubble (screenshots, UI tests): `-mockMemo YES`.
    /// Dated now: Chat shows only today (older days live in History).
    static var memo: PhoneMessage { PhoneMessage(message: TextMessage(id: "m_memo0phone00001", from: pilatus, to: "ph_iphone0001", type: "text",
                                      createdAt: now(), ticket: nil,
                                      body: TextBody(text: "The Q3 numbers are in. Revenue is up eight percent, costs are flat, and the board summary will be ready this afternoon.",
                                                     speak: SpeakHint(lang: "en", summary: "Q3 is up eight percent."))),
                 workspaceName: "Pilatus Workspace") }
    /// A long helper message with markdown, a table, code and a pull request: summary first, the rest under Details.
    static var longReport: PhoneMessage { PhoneMessage(message: TextMessage(id: "m_longreport000001", from: pilatus, to: "ph_iphone0001", type: "text",
        createdAt: now(), ticket: "t_7k3f9q",
        body: TextBody(text: """
        **The ingestion job now reads TIMESTAMP;** nothing else needs you.

        What I changed:
        - field X renamed in the job and the two reports
        - PIL-14 can start once you agree, see PR 3612

        | Report | Rows | State |
        |---|---|---|
        | Monthly | 12,400 | checked |
        | Weekly | 3,100 | checked |

        The check I ran:
        ```
        uv run pytest -q tests/test_ingest.py
        42 passed in 3.1s
        ```
        If you want the old name back, say so and I undo it in one step.
        """), key: "PIL-13"), workspaceName: "Pilatus Workspace") }
    private var sentMessages: [PhoneMessage] = [
        PhoneMessage(message: TextMessage(id: "m_seedsent00000001", from: "ph_iphone0001", to: pilatus, type: "text",
                                          createdAt: "2026-11-05T10:32:00Z", ticket: nil, body: TextBody(text: "Can you make the Q3 summary for the board?")),
                     workspaceName: "Pilatus Workspace"),
    ]

    /// Fake ticket snapshots (the shape the workspace will send as `ticket_view`).
    private static let q3Results: TicketSnapshot = {
        let json = #"""
        {"results":[
          {"id":"a_cccccccccccc","from":"agent","checked":true,"title":"Q3 totals checked","at":"2026-11-05T11:20:00Z",
           "doc":{"schema":"orch.blocks/1","from":"agent","blocks":[
             {"type":"summary","text":"Q3 totals match the finance sheet."},
             {"type":"kv","items":[{"key":"Sheet total","value":"CHF 1 204 300"},{"key":"Report total","value":"CHF 1 204 300"}]},
             {"type":"file","path":"q3-chart.png","label":"Q3 chart","preview":"image"}]}},
          {"id":"j_q3export","from":"job","title":"Q3 export","at":"2026-11-05T11:18:00Z",
           "doc":{"schema":"orch.blocks/1","from":"job","blocks":[
             {"type":"table","title":"Q3 export rows","columns":[{"key":"region","label":"Region"},{"key":"amount","label":"Amount"}],
              "rows":[{"region":"North","amount":420000},{"region":"South","amount":384300},{"region":"West","amount":400000}],"total_rows":40},
             {"type":"progress","label":"Rows exported","done":40,"total":40}]}},
          {"id":"a_dddddddddddd","from":"orch","title":"Invoice check","at":"2026-11-05T11:10:00Z",
           "doc":{"schema":"orch.blocks/1","from":"orch","blocks":[
             {"type":"summary","text":"45 invoices checked."},
             {"type":"table","title":"Checked invoices","columns":[{"key":"invoice","label":"Invoice"},{"key":"amount","label":"Amount","kind":"number"}],
              "rows":[{"invoice":"INV-1000","amount":100},{"invoice":"INV-1001","amount":105},{"invoice":"INV-1002","amount":110},{"invoice":"INV-1003","amount":115},{"invoice":"INV-1004","amount":120},{"invoice":"INV-1005","amount":125},{"invoice":"INV-1006","amount":130},{"invoice":"INV-1007","amount":135},{"invoice":"INV-1008","amount":140},{"invoice":"INV-1009","amount":145},{"invoice":"INV-1010","amount":150},{"invoice":"INV-1011","amount":155},{"invoice":"INV-1012","amount":160},{"invoice":"INV-1013","amount":165},{"invoice":"INV-1014","amount":170},{"invoice":"INV-1015","amount":175},{"invoice":"INV-1016","amount":180},{"invoice":"INV-1017","amount":185},{"invoice":"INV-1018","amount":190},{"invoice":"INV-1019","amount":195}],"total_rows":45},
             {"type":"link","url":"https://docs.pilatus.ch/invoices","label":"Invoice list"},
             {"type":"summary","text":"More on the computer"}]}}
        ]}
        """#
        return (try? JSONCoding.decoder.decode(TicketSnapshot.self, from: Data(json.utf8))) ?? TicketSnapshot()
    }()
    static let q3View = TicketSnapshot(
        title: "Q3 summary for the board", status: "done", agent: "Claude", summary: "Pulled the numbers, drew the charts, the board deck is ready.",
        checklist: ["Read the Q3 sheet", "Check the totals", "Prepare the summary", "Draw the charts", "Review the board deck"].map { .init(text: $0, done: true) },
        running: false,
        attachments: [.init(kind: "image", title: "q3-chart.png", blobId: "b_chart", name: "q3-chart.png", size: 48_000, at: "2026-11-05T11:19:00Z", artifactId: "a_bbbbbbbbbbbb", rev: "r1"),
                      .init(kind: "link", title: "Board deck draft", url: "https://docs.pilatus.ch/board-q3", at: "2026-11-05T11:19:30Z", linkType: "Link", icon: "link"),
                      .init(kind: "file", title: "test-report.pdf", name: "test-report.pdf", size: 84_000, at: "2026-11-05T11:19:40Z")],
        historyTail: [.init(at: "2026-11-05T10:34:00Z", by: "Claude", role: "agent", text: "Pulled the numbers from the Q3 sheet."),
                      .init(at: "2026-11-05T10:37:00Z", by: "Claude", role: "agent", text: "Draft is ready, charts next.")],
        refs: [.init(rawKind: "url", url: "https://docs.pilatus.ch/board-q3", title: "Board deck draft"),
               .init(rawKind: "ticket", ticket: "t_7k3f9q"),
               .init(rawKind: "artifact", ticket: "t_q3sum1", name: "q3-chart.png"),
               .init(rawKind: "file", path: "docs/board/q3.md", line: 12)],
        results: q3Results.results)
    static let invoiceView = TicketSnapshot(
        title: "Invoice CSV export", status: "active", agent: "Claude", summary: "Writing the export.",
        checklist: [.init(text: "Read the invoice table", done: true), .init(text: "Choose the columns", done: true),
                    .init(text: "Email the old format", wontDo: true, reason: "Nobody uses it"), .init(text: "Write the export", done: false),
                    .init(text: "Add a test", done: false)],
        running: true,
        attachments: [.init(kind: "link", title: "Fix invoice export #142", url: "https://github.com/pilatus/reports/pull/142", at: "2026-11-05T15:10:00Z",
                            linkType: "GitHub · Pull request", icon: "github", mono: "GH", status: "review")],
        historyTail: [.init(at: "2026-11-05T15:05:00Z", by: "You", role: "person", text: "Please add an export for the invoices."),
                      .init(at: "2026-11-05T15:08:00Z", by: "Claude", role: "agent", text: "Reading the invoice table first.")])

    /// Chat lines of PIL-13 (-mockTicketChat YES): a name typed on the computer, the helper, and you.
    static let ticketChatView = TicketSnapshot(
        title: "Rename field X in ingestion job", status: "waiting", agent: "Claude", summary: "Renaming field X; one choice is open.",
        checklist: [.init(text: "Find every use of field X", done: true), .init(text: "Rename it", done: false)], running: false,
        historyTail: [.init(at: "2026-11-04T10:30:00Z", by: "Claude", role: "agent", text: "Started on the rename."),
                      .init(at: "2026-11-04T10:32:00Z", by: "you", role: "person", text: "Field X also feeds the monthly report.",
                            chat: true, messageId: "m_tcnina0000000001", name: "Nina Weber"),
                      .init(at: "2026-11-04T10:35:00Z", by: "Claude", role: "agent", text: "I checked the report: both types work there.",
                            chat: true, messageId: "m_tcclaude00000002"),
                      .init(at: "2026-11-04T10:38:00Z", by: "you", role: "person", text: "Fine, pick what is safer.",
                            chat: true, messageId: "m_tcyou00000000003")])

    /// Work updates per (workspace, ticket), newest per ticket is what the feed returns.
    private var updateLog: [TicketUpdate] = [
        TicketUpdate(id: "m_upd0000000000001", workspace: pilatus, workspaceName: "Pilatus Workspace", ticket: "t_q3sum1", kind: "result",
                     title: "Q3 summary", text: "Q3 summary is ready. Have a look at artifacts/test-report.pdf in the shared folder. notes/old-plan.md is not attached.", replyTo: nil, at: "2026-11-05T11:20:00Z",
                     key: "PIL-12", ticketView: MockRelay.q3View),
        TicketUpdate(id: "m_upd0000000000002", workspace: reports, workspaceName: "Reports", ticket: "t_9k2m4q", kind: "working",
                     title: "Invoice CSV export", text: "Working on: Invoice CSV export", replyTo: nil, at: "2026-11-05T15:12:00Z",
                     key: "RGS-4", ticketView: MockRelay.invoiceView),
    ]

    #if DEBUG
    /// -mockPrepare YES (ORCH-742): what Prepare read for a saved ticket, and one still preparing.
    static let preparedView: TicketSnapshot = {
        var v = TicketSnapshot(title: "Spring newsletter for the shop customers", status: "open",
                               checklist: ["Write the text", "Pick the four photos", "Send it to Anna for her OK"].map { .init(text: $0, done: false) }, running: false)
        v.prepare = TicketPrepare(state: "prepared", at: "2026-11-19T08:41:00Z")
        v.found = TicketFound(sources: [
            .init(name: "MKT-214 Spring newsletter", link: "https://acme.example/browse/MKT-214", opened: true, lines: "One mail with the new garden range, four photos attached, Anna approves before it goes out."),
            .init(name: "PIL-7 Autumn newsletter (October)", opened: true, lines: "Same customer list and layout; 41 of 100 opened it."),
            .init(name: "Email from Anna, yesterday", opened: false, why: "No mail connection is set up for this workspace."),
        ], facts: ["Asked by Anna Keller (marketing)", "For 1,400 shop customers", "By Tuesday 3 March"], at: "2026-11-19T08:41:00Z")
        return v
    }()
    static let preparingView: TicketSnapshot = {
        var v = TicketSnapshot(title: "Customer survey results", status: "open", running: true)
        v.prepare = TicketPrepare(state: "preparing", at: "2026-11-19T08:50:00Z")
        return v
    }()
    #endif

    /// Ready-for-review fixture enabled with -mockReview YES.
    static let reviewTicketId = "t_reviewfish"
    static let reviewView = TicketSnapshot(title: "Test HTML page about fish", status: "review",
        checklist: ["Create page", "Add fish facts", "Review page"].map { .init(text: $0, done: true) }, running: false,
        attachments: [.init(kind: "html", title: "Fish facts", url: "https://en.wikipedia.org/wiki/Fish", name: "fish.html", artifactId: "a_f15f15f15f15", rev: "r1")])
    static var reviewQuestion: Question {
        Question(message: QuestionMessage(schema: "orch.msg/1", id: "m_review000000001", from: pilatus, to: "phones", type: "question",
            createdAt: now(), ticket: reviewTicketId, body: QuestionBody(questionId: "review-1", title: reviewView.title,
                text: "Is this done?", options: ["accept", "changes"], recommended: nil, review: true), key: "DT-2"),
            workspaceName: "Pilatus Workspace")
    }

    static let allowQuestion = Question(
        message: QuestionMessage(schema: "orch.msg/1", id: "m_q3allow00000003", from: pilatus, to: "phones", type: "question",
                                 createdAt: "2026-11-05T09:30:00Z", ticket: "t_a110w1",
                                 body: QuestionBody(questionId: "q1", title: "Prepare Q3 numbers",
                                                    text: "Reports wants Pilatus Workspace to: Prepare Q3 numbers.",
                                                    options: ["Once", "Always", "No"], recommended: nil), key: "PIL-14"),
        workspaceName: "Pilatus Workspace")

    /// Simulator and test hook: an allow question arrives.
    func deliverAllow() { if !all.contains(where: { $0.id == Self.allowQuestion.id }) { all.append(Self.allowQuestion) } }
    /// Simulator and test hook: the workspace reports on a ticket.
    func deliverUpdate(workspace: String, ticket: String, kind: String, title: String?, text: String, replyTo: String? = nil, key: String? = nil, view: TicketSnapshot? = nil) {
        updateCounter += 1
        updateLog.append(TicketUpdate(id: String(format: "m_upd%013d", updateCounter + 100), workspace: workspace, workspaceName: names[workspace] ?? workspace,
                                      ticket: ticket, kind: kind, title: title, text: text, replyTo: replyTo, at: ISO8601DateFormatter().string(from: Date()), key: key, ticketView: view))
    }

    /// Screenshot hook `-mockChatDays YES`: a Chat with a closed day (History) and today's messages with `by`/`day` (round-8 draft).
    private static func chatDays() -> (sent: [PhoneMessage], received: [PhoneMessage]) {
        let f = ISO8601DateFormatter()
        let now = Date()
        func text(_ id: String, _ ago: TimeInterval, mine: Bool, _ t: String, by: String, day: String) -> PhoneMessage {
            var body = TextBody(text: t, general: true); body.by = by; body.via = mine ? "phone" : "helper"; body.day = day
            return PhoneMessage(message: TextMessage(id: id, from: mine ? "ph_iphone0001" : Self.pilatus, to: mine ? Self.pilatus : "ph_iphone0001", type: "text",
                                                     createdAt: f.string(from: now.addingTimeInterval(-ago)), ticket: nil, body: body), workspaceName: "Pilatus Workspace")
        }
        let today = ChatDay.key(for: now), yesterday = ChatDay.key(for: now.addingTimeInterval(-86_400))
        return ([text("m_cd_y1", 90_000, mine: true, "That's everything for today, thanks.", by: "you", day: yesterday),
                 text("m_cd_t1", 600, mine: true, "Good morning. What is due next?", by: "you", day: today)],
                [text("m_cd_y2", 89_900, mine: false, "All set. Your tickets are saved.", by: Self.pilatus, day: yesterday),
                 text("m_cd_t2", 540, mine: false, "Your car tax is due on 30 Nov.", by: Self.pilatus, day: today)])
    }

    /// Test and screenshot hook `-mockGeneral YES` (ORCH-6216): a General chat of ten days with Pilatus, 104 messages; `-mockGeneralLong YES`: 392.
    static func generalDays(now: Date = Date()) -> (sent: [PhoneMessage], received: [PhoneMessage]) {
        let f = ISO8601DateFormatter()
        var sent: [PhoneMessage] = [], received: [PhoneMessage] = []
        func add(_ id: String, _ ago: TimeInterval, mine: Bool, _ t: String) {
            var body = TextBody(text: t, general: true); body.by = mine ? "you" : Self.pilatus; body.via = mine ? "phone" : "helper"
            let m = PhoneMessage(message: TextMessage(id: id, from: mine ? "ph_iphone0001" : Self.pilatus, to: mine ? Self.pilatus : "ph_iphone0001", type: "text",
                                                      createdAt: f.string(from: now.addingTimeInterval(-ago)), ticket: nil, body: body),
                                 workspaceName: "Pilatus Workspace", deliveredAt: mine ? f.string(from: now.addingTimeInterval(-ago + 1)) : nil)
            if mine { sent.append(m) } else { received.append(m) }
        }
        let talk = [("What is still open for the spring fair?", "Two things: the stand plan and the flyer."),
                    ("Who prints the flyer?", "The print shop in Lucerne, by Friday."),
                    ("Please remind me on Thursday.", "I will. The stand plan is with the organiser."),
                    ("How many people signed up?", "48 so far, 6 more than last year.")]
        let perDay = UserDefaults.standard.bool(forKey: "mockGeneralLong") ? 32 : 8
        for day in [10, 8, 6, 5, 2, 1] {
            for n in 0..<perDay {
                let t = talk[n % talk.count], at = Double(day) * 86_400 + Double(perDay - n) * 600
                add("m_gd\(day)q\(n)", at, mine: true, n < 4 ? t.0 : "And then? (\(n))")
                add("m_gd\(day)a\(n)", at - 60, mine: false, n < 4 ? t.1 : "Done, step \(n) of day \(day) is saved." + (n == 7 ? " See PIL-12." : ""))
            }
        }
        for (n, t) in talk.enumerated() {
            add("m_gd0q\(n)", Double(4 - n) * 180, mine: true, t.0)
            add("m_gd0a\(n)", Double(4 - n) * 180 - 60, mine: false, t.1)
        }
        return (sent, received)
    }

    /// Test hook `-mockEarlier YES` (with `-mockGroups YES`): Finance's Chat has three earlier days; "car tax" is only in a
    /// finished group's title, never in these messages.
    static func earlierDays(now: Date = Date()) -> [PhoneMessage] {
        let f = ISO8601DateFormatter()
        let lines = [(3, "The 2025 invoice from the garage is filed."), (3, "I added it to the household folder."),
                     (2, "Reminder: renew the parking permit."), (1, "Insurance renewal is due in December.")]
        return lines.enumerated().map { i, line in
            let at = now.addingTimeInterval(-Double(line.0) * 86_400)
            var body = TextBody(text: line.1, general: true); body.by = GroupMock.finance; body.via = "helper"; body.day = ChatDay.key(for: at)
            return PhoneMessage(message: TextMessage(id: String(format: "m_earlier%05d", i), from: GroupMock.finance, to: "ph_iphone0001", type: "text",
                                                     createdAt: f.string(from: at), ticket: nil, body: body), workspaceName: "Finance")
        }
    }

    /// Simulator and test hook: a workspace writes to the phone after launch (a text push arrived).
    func deliverText(from workspace: String, text: String) {
        counter += 1
        received.append(PhoneMessage(message: TextMessage(id: String(format: "m_wstext%010d", counter), from: workspace, to: "ph_iphone0001",
                                                          type: "text", createdAt: ISO8601DateFormatter().string(from: Date()), ticket: nil,
                                                          body: TextBody(text: text)),
                                     workspaceName: names[workspace] ?? workspace))
    }

    private func check() async throws {
        try? await Task.sleep(for: latency)
        if signedOut { throw RelayError.unauthorized }
        if fail || offline { throw URLError(.notConnectedToInternet) }
    }
    private func reachable(_ ws: String) -> Bool { names[ws] != nil && !removed.contains(ws) }
    private static func now() -> String { ISO8601DateFormatter().string(from: Date()) }
    private static func invalid(_ m: String) -> RelayError { .api(status: 422, code: "invalid", message: m) }

    private(set) var pairedPublicKey: String?
    func pair(code: String, name: String, publicKey: String?) async throws -> PairResponse {
        pairedPublicKey = publicKey
        try? await Task.sleep(for: latency)
        guard code.hasPrefix("pc_") else { throw RelayError.api(status: 404, code: "not_found", message: "This invitation is not valid any more.") }
        // The live relay answers 401 (not 404) for an unknown or used pair code.
        if code.hasPrefix("pc_expired") { throw RelayError.api(status: 401, code: "unauthorized", message: "Missing or wrong token.") }
        signedOut = false
        return PairResponse(phoneId: "ph_iphone0001", token: "orn_mock", workspaces: [
            WorkspaceRef(id: Self.pilatus, name: "Pilatus Workspace"), WorkspaceRef(id: Self.reports, name: "Reports")])
    }
    private var signInState = ""
    func signInStart(challenge: String, state: String, name: String) async throws -> URL {
        signInState = state
        return URL(string: "https://relay.severin.io/signin/sf_mock")!
    }
    /// What the relay's page sends the app back to, for the mock and its tests.
    func signInBack() -> URL { URL(string: "orch://signin/back?code=sc_mock&state=\(signInState)")! }
    func signInToken(code: String, verifier: String, publicKey: String?) async throws -> PairResponse {
        guard code == "sc_mock" else { throw RelayError.api(status: 400, code: "invalid_grant", message: "This sign-in has ended.") }
        return try await pair(code: "pc_mock", name: "iPhone", publicKey: publicKey)
    }
    func registerPush(apnsToken: String, sandbox: Bool) async throws { try await check() }

    func workspaces() async throws -> [Workspace] {
        try await check()
        if empty { return [] }
        func open(_ ws: String) -> Int { all.filter { !$0.isReview && !$0.isMakeTicket && $0.message.from == ws && answered[$0.id] == nil }.count }
        var list = [
            Workspace(id: Self.pilatus, name: "Pilatus Workspace", description: "Data pipelines for the Pilatus client",
                      tags: ["client", "data", "ingestion"], online: true, lastSeen: Self.now(), openQuestions: open(Self.pilatus),
                      icon: "wallet", color: "amber"),
            Workspace(id: Self.reports, name: "Reports", description: "Weekly and monthly reporting",
                      tags: ["reports", "scheduler"], online: true,
                      // the demo of the search on the computers names one that is off
                      lastSeen: UserDefaults.standard.bool(forKey: "mockFind") ? "2026-11-04T10:50:00Z" : Self.now(), openQuestions: open(Self.reports),
                      can: WorkspaceCan(chat: true, tasks: false, files: false)),
        ]
        // ORCH-2846: the admin lets Pilatus and Reports talk with each other; Home (when listed) with nobody.
        list[0].talksWith = [Self.reports]
        list[1].talksWith = [Self.pilatus]
        // ORCH-3542 Start tab: Reports has a dashboard (a .invalid name: never answers, shows "not reachable from here")
        // and three pins; Pilatus has one app and no dashboard address yet.
        list[1].dashboardUrl = "https://reports.invalid"
        list[1].pins = [WorkspacePin(kind: "app", title: "Board app", url: "https://pub.invalid/a/board/"),
                        WorkspacePin(kind: "file", title: "Q3 report", url: "https://pub.invalid/f/f_q3rep01"),
                        WorkspacePin(kind: "app", title: "Price list", url: "https://pub.invalid/a/prices/")]
        list[0].pins = [WorkspacePin(kind: "app", title: "Team planner", url: "https://pub.invalid/a/planner/")]
        if names["ws_home000001"] != nil {
            list.append(Workspace(id: "ws_home000001", name: "Home", description: "", tags: [], online: false, lastSeen: nil, openQuestions: 0))
        }
        for (id, name) in names.sorted(by: { $0.key < $1.key }) where !list.contains(where: { $0.id == id }) {
            list.append(Workspace(id: id, name: name, description: "", tags: [], online: true, lastSeen: Self.now(), openQuestions: open(id)))
        }
        #if DEBUG
        if UserDefaults.standard.bool(forKey: "mockBig") { list = MockBig.workspaces(open: open) }
        if UserDefaults.standard.bool(forKey: "mockSpaces") { list[0].spaces = SpaceMock.spaces; list[0].lastSeen = Self.now() }
        #endif
        if let run = UserDefaults.standard.string(forKey: "mockRun") {
            list[0].online = run == "on"; list[0].lastSeen = V2.now(Date().addingTimeInterval(run == "on" ? 0 : -1800))
        }
        for i in list.indices { list[i].hidden = hiddenOnes.contains(list[i].id); list[i].ticketSearch = true }
        // ORCH-5923: `-mockFind YES` shows one computer that is on and one that is off
        if UserDefaults.standard.bool(forKey: "mockFind") { list[0].lastSeen = Self.now() }
        // Screenshots of Accept (ORCH-1204): `-mockSigningKey YES` lists a key for Pilatus, not accepted yet on the phone.
        if UserDefaults.standard.bool(forKey: "mockSigningKey"), let i = list.firstIndex(where: { $0.id == Self.pilatus }) {
            list[i].signingKey = Self.pilatusKey
        }
        return list.filter { !removed.contains($0.id) }.map { var w = $0; w.mutedUntil = mutes[w.id] ?? nil; return w }
    }
    static let pilatusKey: WorkspaceKey = {
        // A fixed demo key for screenshots, never a real workspace's key.
        let raw = [UInt8]((try? Curve25519.Signing.PrivateKey(rawRepresentation: Data(repeating: 7, count: 32)))?.publicKey.rawRepresentation ?? Data())
        return WorkspaceKey(alg: "ed25519", publicKey: MessageSignature.b64urlEncode(raw), keyId: MessageSignature.keyId(raw))
    }()
    func questions() async throws -> [Question] {
        try await check()
        if empty { return [] }
        return (all + Self.relayChanged.questions).filter { answered[$0.id] == nil && takenBack[$0.id] == nil }
    }
    /// ORCH-1296 evidence (`-mockRelayChanged YES`, with `-mockSigningKey YES`): Pilatus signed a question and a text with
    /// the demo key, and this "relay" lists other words for both. The phone must show the signed words.
    static let relayChanged: (questions: [Question], messages: [PhoneMessage]) = {
        guard UserDefaults.standard.bool(forKey: "mockRelayChanged"),
              let key = try? Curve25519.Signing.PrivateKey(rawRepresentation: Data(repeating: 7, count: 32)) else { return ([], []) }
        let qBody: [String: Any] = ["question_id": "q-backup", "text": "Delete the old backups?", "options": ["yes", "no"], "recommended": "no"]
        let qd = MessageSigner.Draft(id: "m_relaychangedq001", from: pilatus, to: "phones", type: "question", body: qBody, ticket: "t_pil042")
        let td = MessageSigner.Draft(id: "m_relaychangedt001", from: pilatus, to: "phones", body: ["text": "Do not deploy tonight."])
        guard let qe = try? MessageSigner.envelope(qd, key: key), let te = try? MessageSigner.envelope(td, key: key) else { return ([], []) }
        func env(_ e: [String: Any]) -> SignedEnvelope? {
            guard let k = e["key_id"] as? String, let sd = e["signed"] as? String, let sg = e["sig"] as? String else { return nil }
            return SignedEnvelope(sigV: 1, keyId: k, signed: sd, sig: sg)
        }
        let at = ISO8601DateFormatter().string(from: Date())
        let q = Question(message: QuestionMessage(schema: "orch.msg/1", id: qd.id, from: pilatus, to: "phones", type: "question", createdAt: at,
                                                  ticket: "t_pil042",
                                                  body: QuestionBody(questionId: "q-backup", title: nil, text: "Keep the old backups?",
                                                                     options: ["yes", "no"], recommended: "yes"),
                                                  envelope: env(qe)),
                         workspaceName: "Pilatus Workspace")
        var t = TextMessage(id: td.id, from: pilatus, to: "phones", type: "text", createdAt: at, ticket: nil, body: TextBody(text: "Deploy now."))
        t.envelope = env(te)
        return ([q], [PhoneMessage(message: t, workspaceName: "Pilatus Workspace")])
    }()
    /// Questions their workspace took back (id -> reason). Same rules as the relay: no more answers (409 taken_back).
    private var takenBack: [String: String] = [:]
    /// Test / evidence hook: the workspace takes the question back. `text` = false only closes it on the relay (the phone has not
    /// seen the text yet), so the next answer meets `409 taken_back`.
    func takeBack(_ questionId: String, reason: String, sendText: Bool = true) {
        guard let q = all.first(where: { $0.id == questionId }), takenBack[questionId] == nil else { return }
        takenBack[questionId] = reason
        guard sendText else { return }
        counter += 1
        received.append(PhoneMessage(message: TextMessage(id: String(format: "m_tbmock%011d", counter), from: q.message.from, to: "phones", type: "text",
            createdAt: Self.now(), ticket: q.message.ticket, body: TextBody(text: "Taken back: \(reason)", takenBack: TakenBack(reason: reason)),
            key: q.message.key, replyTo: q.id), workspaceName: q.workspaceName))
    }
    func messages(after: String?, limit: Int?) async throws -> ListResponse<PhoneMessage> {
        try await check()
        if empty { return ListResponse(items: [], next: nil) }
        let all = listed()
        var start = 0
        if let after {
            guard let i = all.firstIndex(where: { $0.id == after }) else { throw Self.invalid("after is not in this view") }
            start = i + 1
        }
        let n = min(max(limit ?? 50, 1), 100)
        let page = Array(all.dropFirst(start).prefix(n))
        return ListResponse(items: page, next: start + n < all.count ? page.last?.id : nil)
    }
    /// Everything `/messages` lists, newest first.
    private func listed() -> [PhoneMessage] {
        if empty { return [] }
        inboxNoteIfOn()
        // The real relay lists work updates (texts with `update`) in /messages too.
        let updateTexts = updateLog.map { u in
            PhoneMessage(message: TextMessage(id: u.id, from: u.workspace, to: "ph_iphone0001", type: "text", createdAt: u.at, ticket: u.ticket,
                                              body: TextBody(text: u.text, update: TextUpdate(kind: u.kind, title: u.title), ticketView: u.ticketView),
                                              key: u.key, replyTo: u.replyTo),
                         workspaceName: u.workspaceName)
        }
        let all = (received + sentMessages + updateTexts + generalReceipts + inboxNotes + Self.relayChanged.messages).filter { !removed.contains($0.workspaceId) }
            .sorted { ($0.message.createdAt, $0.id) > ($1.message.createdAt, $1.id) }
        return all
    }
    func ticketMessages(workspace: String, ticket: String, after: String?, limit: Int) async throws -> TicketMessagesPage {
        try await check()
        let all = listed().filter { $0.workspaceId == workspace && $0.message.ticket == ticket }
        let start = after.flatMap { a in all.firstIndex { $0.id == a } }.map { $0 + 1 } ?? 0
        let page = Array(all.dropFirst(start).prefix(limit))
        return TicketMessagesPage(items: page, next: start + limit < all.count ? page.last?.id : nil, ticket: ticket)
    }
    func updates() async throws -> [TicketUpdate] {
        try await check()
        if empty { return [] }
        var newest: [String: TicketUpdate] = [:]
        for u in updateLog where (newest["\(u.workspace)|\(u.ticket)"]?.at ?? "") <= u.at { newest["\(u.workspace)|\(u.ticket)"] = u }
        return newest.values.sorted { $0.at > $1.at }
    }
    func answer(_ r: AnswerRequest) async throws -> SendReceipt {
        try await check()
        // Simulator evidence hook `-mockFailAnswers YES`: reads work, sending an answer fails like no network (the card stays "Saved on this phone").
        if UserDefaults.standard.bool(forKey: "mockFailAnswers") { throw URLError(.notConnectedToInternet) }
        answerRequests.append(r)
        if !answerFailures.isEmpty { let s = answerFailures.removeFirst(); throw RelayError.api(status: s, code: "invalid", message: "This answer does not fit the question.") }
        if let id = clientIds[r.clientId] { return SendReceipt(id: id, clientId: r.clientId, duplicate: true) }
        guard all.contains(where: { $0.id == r.questionMessageId }) else { throw RelayError.api(status: 404, code: "not_found", message: "Question not found.") }
        // Simulator evidence hook `-mockRace YES`: another phone answered "DATE" a moment before this one.
        if UserDefaults.standard.bool(forKey: "mockRace"), answered[r.questionMessageId] == nil { answered[r.questionMessageId] = "DATE" }
        if let reason = takenBack[r.questionMessageId] {
            throw RelayError.api(status: 409, code: "taken_back", message: "This question was taken back: \(reason)")
        }
        if let a = answered[r.questionMessageId] {
            throw RelayError.api(status: 409, code: "already_answered", message: "This question was already answered: \(a).")
        }
        if r.discard != nil {
            // Same checks as the relay: only true, never with a verdict, only on a ticket question (q<n>).
            guard r.discard == true, r.verdict == nil, let q = all.first(where: { $0.id == r.questionMessageId }),
                  QuestionCardRules.isTicketQuestion(q.message.body.questionId) else {
                throw Self.invalid("Only a ticket question can be discarded.")
            }
        }
        if let v = r.verdict {
            // Same checks as the relay: a verdict needs the question's digest.
            guard let q = all.first(where: { $0.id == r.questionMessageId }), q.message.body.digest == v.digest, v.isValid else {
                throw Self.invalid("This answer does not fit the question.")
            }
            // ...and every added file is an upload of this phone with that size (ORCH-444).
            for f in v.note?.files ?? [] {
                guard let d = uploads[f.blobId] else { throw RelayError.api(status: 404, code: "not_found", message: "Upload the file first (POST /v1/phone/blobs).") }
                guard d.count == f.size else { throw Self.invalid("An attachment's size does not match the uploaded file.") }
            }
            verdicts.append((r.questionMessageId, v, r.answer))
        }
        answered[r.questionMessageId] = r.answer
        counter += 1
        let id = String(format: "m_an5wer%010d", counter)
        clientIds[r.clientId] = id
        if r.questionMessageId == Self.teamAskQuestion.id, r.answer == "Add" { teamAdd(Self.reports) }
        if r.questionMessageId == "m_maketicket00001", r.answer == "make" {
            let refused = UserDefaults.standard.bool(forKey: "mockMakeTicketRefuse")
            Task {
                try? await Task.sleep(for: .milliseconds(1500))
                self.deliverMakeTicketResult(refused: refused)
            }
        }
        if let v = r.verdict, let q = all.first(where: { $0.id == r.questionMessageId }) {
            let mode = reviewResultOverride ?? reviewResult
            if let mode { deliverReviewResult(q, mode: mode, summary: r.answer) }
        }
        if loseNextAnswerReply { loseNextAnswerReply = false; throw URLError(.networkConnectionLost) }
        if holdAnswers { await withCheckedContinuation { heldReplies.append($0) } }
        return SendReceipt(id: id, clientId: r.clientId)
    }
    /// A workspace result text for a phone verdict (never pushed; the phone's "Received").
    private func deliverReviewResult(_ q: Question, mode: String, summary: String) {
        let result: ReviewResult, text: String
        switch mode {
        case "changed": result = ReviewResult(result: "changed"); text = "This changed. Look at it again"
        case "refused": result = ReviewResult(result: "refused", reason: "invalid"); text = "Couldn't use your answer"
        default: result = ReviewResult(result: "applied", summary: summary); text = "Got it"
        }
        counter += 1
        received.append(PhoneMessage(message: TextMessage(id: String(format: "m_rvres%011d", counter), from: q.message.from, to: "ph_iphone0001", type: "text",
            createdAt: Self.now(), ticket: q.message.ticket, body: TextBody(text: text, reviewResult: result), key: q.message.key, replyTo: q.id),
            workspaceName: q.workspaceName))
    }
    private func deliverMakeTicketResult(refused: Bool) {
        let result = refused ? ProposalResult(result: "refused", reason: "unavailable") : ProposalResult(result: "made", key: "PIL-15")
        received.append(PhoneMessage(message: TextMessage(id: "m_maketicketres01", from: Self.pilatus,
            to: refused ? "ph_iphone0001" : "phones", type: "text", createdAt: Self.now(), ticket: nil,
            body: TextBody(text: refused ? "Couldn't make the ticket" : "Ticket made: PIL-15", proposalResult: result),
            replyTo: "m_maketicket00001"), workspaceName: "Pilatus Workspace"))
    }

    /// `-mockAwayFiles YES` (ORCH-5924/5925): PIL-12 with files that are only on the computer, one of every kind.
    static func awayRows() -> [TicketSnapshot.AwayFile] {
        let at = "2026-11-05T11:15:00Z"
        return [("start-page-390.png", 64_000, "local"), ("menu-open.jpg", 58_000, "local"), ("basket-3-items.png", 71_000, "local"),
                ("offer-spring-fair.pdf", 24_000, "local"), ("price-table-walk.wav", 16_044, "local"), ("notes.txt", 60, "local"),
                ("prices-2027.xlsx", 18_000, "local"), ("full-recording.mp4", 61_000_000, "size"), ("logins.txt", 90, "secret")]
            .map { TicketSnapshot.AwayFile(name: $0.0, size: $0.1, at: at, why: $0.2) }
    }
    private static func withAway(_ u: TicketUpdate) -> TicketUpdate {
        var u = u
        u.ticketView?.away = awayRows()
        let here = u.ticketView?.attachments.count ?? 0
        u.ticketView?.filesTotal = awayRows().count + here
        return u
    }
    /// Test hook: PIL-12 gets the files that are only on the computer.
    func seedAwayFiles() { if let i = updateLog.firstIndex(where: { $0.ticket == "t_q3sum1" }) { updateLog[i] = Self.withAway(updateLog[i]) } }
    /// The computer's answer to a tap: the ticket's page with that file first, or a row that says why it stays.
    private func bring(_ f: SendRequest.LoadFile, to ws: String, ticket: String?) {
        guard let i = updateLog.lastIndex(where: { $0.workspace == ws && $0.ticket == ticket }), var view = updateLog[i].ticketView,
              let row = view.away.first(where: { $0.name == f.name && $0.at == f.at }), row.why == "local" else { return }
        let id = "b_away" + f.name.filter { $0.isLetter || $0.isNumber }
        guard let data = Self.awayBytes(f.name) else { return }
        uploads[id] = data
        view.away.removeAll { $0 == row }
        view.attachments.insert(.init(kind: FileFace.kind(name: f.name) == .picture ? "image" : "file", title: f.name, blobId: id, name: f.name,
                                      size: data.count, at: f.at, artifactId: "a_" + String(format: "%012d", view.attachments.count + 700), rev: "r1"), at: 0)
        updateLog[i].ticketView = view
    }
    private static func awayBytes(_ name: String) -> Data? {
        switch FileFace.kind(name: name) {
        case .picture:
            return UIGraphicsImageRenderer(size: CGSize(width: 390, height: 520)).pngData { c in
                UIColor(red: 0.12, green: 0.3, blue: 0.27, alpha: 1).setFill(); c.fill(CGRect(x: 0, y: 0, width: 390, height: 520))
                (name as NSString).draw(at: CGPoint(x: 40, y: 240), withAttributes: [.foregroundColor: UIColor.white, .font: UIFont.boldSystemFont(ofSize: 24)])
            }
        case .pdf:
            return UIGraphicsPDFRenderer(bounds: CGRect(x: 0, y: 0, width: 420, height: 594)).pdfData { c in
                for page in 1...3 {
                    c.beginPage()
                    ("Offer for the spring fair, page \(page)" as NSString).draw(at: CGPoint(x: 40, y: 60), withAttributes: [.font: UIFont.boldSystemFont(ofSize: 18)])
                }
            }
        case .audio:   // two seconds of silence, 8 kHz, 8 bit, one channel
            func le(_ v: UInt32, _ n: Int) -> Data { Data((0..<n).map { UInt8((v >> (8 * UInt32($0))) & 255) }) }
            let n: UInt32 = 16_000
            var d = Data("RIFF".utf8) + le(36 + n, 4) + Data("WAVEfmt ".utf8) + le(16, 4) + le(1, 2) + le(1, 2)
            d += le(8000, 4) + le(8000, 4) + le(1, 2) + le(8, 2) + Data("data".utf8) + le(n, 4)
            return d + Data(repeating: 128, count: Int(n))
        case .text: return Data("The hall opens at eight.\nThe stand is number twelve.\n".utf8)
        default: return Data(repeating: 80, count: 18_000)
        }
    }

    func send(_ r: SendRequest) async throws -> SendReceipt {
        try await check()
        if let id = clientIds[r.clientId] { return SendReceipt(id: id, clientId: r.clientId, duplicate: true) }
        if !sendFailures.isEmpty { let s = sendFailures.removeFirst(); throw RelayError.api(status: s, code: "error", message: "Try again later.") }
        do { try r.validate() } catch { throw Self.invalid("Nothing valid to send.") }
        guard reachable(r.to) else { throw RelayError.api(status: 403, code: "not_allowed", message: "This phone may not reach that workspace.") }
        var blobs = r.attachments?.map(\.blobId) ?? []
        if let v = r.voice { blobs.append(v.blobId) }
        blobs += r.feedback?.pins.compactMap(\.voiceBlobId) ?? []
        for b in blobs where uploads[b] == nil { throw RelayError.api(status: 404, code: "not_found", message: "Upload not found.") }
        for a in r.attachments ?? [] where uploads[a.blobId]?.count != a.size { throw Self.invalid("Size does not match the upload.") }
        requests.append(r)
        let to = r.to
        if let mv = r.move { return mockMove(mv, r, to: to) }
        if let a = r.inbox { return mockInbox(a, r, to: to) }
        if r.load == true {   // Load on open (ORCH-3541): the demo tickets already carry their full pages
            if let f = r.loadFile { bring(f, to: r.to, ticket: r.ticket) }
            counter += 1
            let id = String(format: "m_ph0nesend%06d", counter)
            clientIds[r.clientId] = id
            return SendReceipt(id: id, clientId: r.clientId)
        }
        if let f = r.find {   // Find a ticket (ORCH-5923): the workspace answers with one state `found`
            counter += 1
            let id = String(format: "m_ph0nesend%06d", counter)
            clientIds[r.clientId] = id
            if !findSilent.contains(to) {
                let item = PhoneItem(message: MockV2.found(for: f.words, find: r.clientId, from: to), workspaceName: names[to])
                v2Log.append(item); foundItems.append(item)
            }
            return SendReceipt(id: id, clientId: r.clientId)
        }
        if r.drop == true {   // Send to orch (ORCH-4004): the workspace keeps it in its Inbox and answers with one quiet ack
            counter += 1
            let id = String(format: "m_ph0nesend%06d", counter)
            clientIds[r.clientId] = id
            var body = TextBody(text: r.text ?? "", clientId: r.clientId, attachments: r.attachments ?? [])
            body.isDrop = true
            sentMessages.append(PhoneMessage(message: TextMessage(id: id, from: "ph_iphone0001", to: to, type: "text", createdAt: Self.now(), ticket: r.ticket, body: body),
                                             workspaceName: names[to] ?? to, deliveredAt: nil, clientId: r.clientId))
            guard autoDeliver else { return SendReceipt(id: id, clientId: r.clientId) }
            deliver(id: id)
            let n = max(1, (r.attachments?.count ?? 0) + ((r.text ?? "").isEmpty ? 0 : 1))
            let words = r.ticket != nil ? "On PIL-12: \(n) item\(n == 1 ? "" : "s")" : "In the Inbox: \(n) item\(n == 1 ? "" : "s")"
            generalReceipts.append(PhoneMessage(message: TextMessage(id: String(format: "m_dr0pack%010d", counter), from: to, to: "ph_iphone0001", type: "text",
                                                                     createdAt: Self.now(), ticket: r.ticket,
                                                                     body: TextBody(text: words, update: TextUpdate(kind: "ack"), general: r.ticket == nil ? true : nil),
                                                                     replyTo: id),
                                                workspaceName: names[to] ?? to))
            return SendReceipt(id: id, clientId: r.clientId)
        }
        sent.append((to, r.text ?? ""))
        if let t = r.ticket { ownLine(to, t) }
        counter += 1
        let id = String(format: "m_ph0nesend%06d", counter)
        clientIds[r.clientId] = id
        let at = Self.now()
        let joined = r.join == true ? r.replyTo.flatMap { topicOfMessage[$0] } : nil   // ORCH-3546: an extra take of a new topic
        let isNewTopic = r.ticket == nil && r.general != true && joined == nil
        let newTicket = String(format: "t_ph%06d", counter)
        if isNewTopic { topicOfMessage[id] = newTicket }
        var body = TextBody(text: r.text ?? "", clientId: r.clientId, general: r.general, attachments: r.attachments ?? [], voice: r.voice, location: r.location, feedback: r.feedback)
        body.join = r.join
        sentMessages.append(PhoneMessage(message: TextMessage(id: id, from: "ph_iphone0001", to: to, type: "text", createdAt: at, ticket: r.ticket, body: body, replyTo: r.replyTo),
                                         workspaceName: names[to] ?? to, deliveredAt: nil, clientId: r.clientId))
        guard autoDeliver else { return SendReceipt(id: id, clientId: r.clientId) }
        deliver(id: id)
        // The relay add-on's "Got it": a new ticket for a new topic, the same ticket for a reply, a General receipt in General.
        let label = String((r.text ?? (r.voice?.transcript ?? "Message")).prefix(40)).trimmingCharacters(in: .whitespaces)
        // Test hook: a General text that begins with "Start " makes the workspace open a topic (the ack names the ticket; mockup "PIL-15 started").
        let startsTopic = r.general == true && (r.text ?? "").hasPrefix("Start ")
        // Test hook (ORCH-3430): a General text that begins with "Sort " gets a "Sorted for you" line (on PIL-12, Move
        // offers PIL-14); one that begins with "Unsure " gets the Where does this go? card.
        if r.general == true, let t = r.text, t.hasPrefix("Sort ") || t.hasPrefix("Unsure ") {
            let line = t.hasPrefix("Sort ")
                ? SortedLine(where: Self.mockQuarterly, why: "you named it", bestGuess: false, options: [Self.mockWebsite])
                : SortedLine(where: SortedPlace(kind: "chat"), why: "orch is not sure", bestGuess: false, unsure: true, options: [Self.mockQuarterly, Self.mockWebsite])
            sortedNote(line, about: id, from: to)
        }
        if r.general == true {
            generalReceipts.append(PhoneMessage(message: TextMessage(id: String(format: "m_gen4ck%010d", counter), from: to, to: "ph_iphone0001", type: "text", createdAt: at,
                                                                     ticket: startsTopic ? newTicket : nil,
                                                                     body: TextBody(text: "Got it", update: TextUpdate(kind: "ack"), general: true),
                                                                     key: startsTopic ? "\(to == Self.pilatus ? "PIL" : "RGS")-\(20 + counter)" : nil, replyTo: id),
                                                workspaceName: names[to] ?? to))
        } else {
            let prior = updateLog.last { $0.ticket == (r.ticket ?? joined) && $0.workspace == to }   // the feed's snapshot and key stay with the ticket
            let newKey = "\(to == Self.pilatus ? "PIL" : "RGS")-\(20 + counter)"
            deliverUpdate(workspace: to, ticket: r.ticket ?? joined ?? newTicket, kind: "ack", title: label, text: "Got it: \(label)", replyTo: id,
                          key: isNewTopic ? newKey : prior?.key,
                          view: isNewTopic ? TicketSnapshot(title: label, status: "active", agent: "Claude", running: true) : prior?.ticketView)
        }
        // The relay keeps the team choice and says so (`-mockOldRelay YES`: an older relay drops it).
        if r.team != nil, !UserDefaults.standard.bool(forKey: "mockOldRelay") {
            if let add = r.team?.add {
                // `-mockTeamRefuse YES`: the ticket's workspace cannot add it and says why on the Add text (ORCH-2814)
                if UserDefaults.standard.bool(forKey: "mockTeamRefuse") {
                    let name = names[add] ?? "That workspace"
                    let why = "\(TeamChatRules.refusedPrefix)\(name): \(name) is not connected both ways for text, so it can't join the group. Ask the admin to let both workspaces send texts to each other."
                    if feedOn {   // as a workspace of today sends it (ORCH-6785)
                        v2Log.append(MockV2.updateNote(from: to, ticket: r.ticket ?? newTicket, text: why, replyTo: id, workspaceName: names[to]))
                    } else {
                        deliverUpdate(workspace: to, ticket: r.ticket ?? newTicket, kind: "note", title: nil, text: why, replyTo: id)
                    }
                } else { teamAdd(add) }
            }
            return SendReceipt(id: id, clientId: r.clientId, team: true)
        }
        return SendReceipt(id: id, clientId: r.clientId)
    }
    // MARK: Inbox (ORCH-4005): the workspace's Inbox as the phone's Inbox tab shows it

    /// The demo Inbox shows from the start with `-startTab inbox` or `-demoInbox YES` (screenshots); any Inbox action or a
    /// "+" drop starts it too.
    private var inboxOn = UserDefaults.standard.string(forKey: "startTab") == "inbox" || UserDefaults.standard.bool(forKey: "demoInbox")
    private var inboxRev = 0
    private var inboxDone: [InboxSnapshot.Done] = []
    private var inboxNotes: [PhoneMessage] = []
    static let kitchen = InboxSnapshot.TicketRef(id: "t_kitch412", key: "PIL-412", title: "Kitchen offer Meier")
    private var inboxGroups: [InboxSnapshot.Group] = {
        let ago = { (m: Double) in ISO8601DateFormatter().string(from: Date().addingTimeInterval(-m * 60)) }
        let meta = InboxSnapshot.Meta(taken: String(ago(3).prefix(19)), place: "47.3769, 8.5417", camera: "iPhone 17")
        return [
            .init(batch: "b_kitchen00000001", cameAt: ago(2), source: "phone", mine: true, fromName: "Severin",
                  proposal: .init(ticket: MockRelay.kitchen, sure: 72, why: "Same place and time as the site visit on PIL-412. The voice note names Brunner and the offer."),
                  items: [.init(id: "m_ib00000000000001", kind: "picture", name: "Kitchen, left wall.heic", meta: meta, where: "waiting"),
                          .init(id: "m_ib00000000000002", kind: "picture", name: "Kitchen, counter.heic", meta: meta, where: "waiting"),
                          .init(id: "m_ib00000000000003", kind: "picture", name: "Cupboard doors.heic", meta: meta, where: "waiting"),
                          .init(id: "m_ib00000000000004", kind: "voice", words: "The counter is three metres twenty. On the left wall the outlet moves.", where: "waiting")]),
            .init(batch: "b_mailinvoice0001", cameAt: ago(95), source: "mail", fromName: "offers@example.com",
                  proposal: .init(why: "No open ticket is about this invoice."),
                  items: [.init(id: "m_ib00000000000005", kind: "file", name: "Invoice 2026-118.pdf", words: "Invoice for the December delivery", where: "waiting")]),
        ]
    }()

    private func inboxView() -> InboxSnapshot {
        let waiting = inboxGroups.reduce(0) { $0 + $1.items.filter(\.waiting).count }
        return InboxSnapshot(rev: inboxRev, at: Self.now(), waiting: waiting, byItselfToday: nil, done: inboxDone.isEmpty ? nil : Array(inboxDone.suffix(10)),
                             groups: inboxGroups.sorted { (!$0.items.contains(where: \.waiting) ? 1 : 0, $1.cameAt) < (!$1.items.contains(where: \.waiting) ? 1 : 0, $0.cameAt) })
    }

    private func sendInboxNote(from ws: String = pilatus) {
        inboxOn = true
        inboxRev += 1; counter += 1
        let v = inboxView()
        var body = TextBody(text: v.waiting == 0 ? "Inbox: nothing waiting" : "Inbox: \(v.waiting) waiting", update: TextUpdate(kind: "note"), general: true)
        body.inboxView = v; body.isInbox = true
        inboxNotes = [PhoneMessage(message: TextMessage(id: String(format: "m_inb0xv1ew%06d", counter), from: ws, to: "ph_iphone0001", type: "text",
                                                        createdAt: Self.now(), ticket: nil, body: body), workspaceName: names[ws] ?? ws)]
    }

    /// The demo Inbox note, once the demo Inbox is on (the first read sends it).
    private func inboxNoteIfOn() { if inboxOn && inboxNotes.isEmpty { sendInboxNote() } }

    /// "+" in the demo: the drop shows in the Inbox at once.
    func dropIntoInbox(files: [String], text: String?, workspace: String) {
        counter += 1
        var items = files.enumerated().map { i, n in
            InboxSnapshot.Item(id: String(format: "m_ib%02d%012d", i, counter), kind: n.lowercased().hasSuffix(".m4a") ? "voice" : "picture", name: n, where: "waiting")
        }
        if let t = text, !t.isEmpty { items.append(.init(id: String(format: "m_ibtx%012d", counter), kind: "text", words: t, where: "waiting")) }
        guard !items.isEmpty else { return }
        inboxGroups.insert(.init(batch: String(format: "b_mockdrop%06d", counter), cameAt: Self.now(), source: "phone", mine: true, items: items), at: 0)
        sendInboxNote(from: workspace)
    }

    private func mockInbox(_ a: InboxAction, _ r: SendRequest, to: String) -> SendReceipt {
        counter += 1
        let id = String(format: "m_ph0nein6x%06d", counter)
        clientIds[r.clientId] = id
        var body = TextBody(clientId: r.clientId, general: true)
        body.inbox = a; body.isInbox = true
        sentMessages.append(PhoneMessage(message: TextMessage(id: id, from: "ph_iphone0001", to: to, type: "text", createdAt: Self.now(), ticket: nil, body: body),
                                         workspaceName: names[to] ?? to, deliveredAt: Self.now(), clientId: r.clientId))
        let ids = Set(a.items ?? [])
        var done = InboxSnapshot.Done(clientId: r.clientId, ok: true)
        func move(_ change: (inout InboxSnapshot.Item) -> Void) {
            for g in inboxGroups.indices { for i in inboxGroups[g].items.indices where ids.contains(inboxGroups[g].items[i].id) { change(&inboxGroups[g].items[i]) } }
        }
        switch a.do {
        case .put:
            let t = a.ticket == Self.kitchen.id ? Self.kitchen : InboxSnapshot.TicketRef(id: a.ticket ?? "t_unknown", title: "A ticket")
            move { $0.where = "ticket"; $0.ticket = t; $0.how = "person" }
            done.ticket = t
        case .new:
            let t = InboxSnapshot.TicketRef(id: "t_mocknew01", key: "PIL-30", title: a.title ?? "Files from the Inbox")
            move { $0.where = "ticket"; $0.ticket = t; $0.how = "person" }
            done.ticket = t
        case .back, .restore: move { $0.where = "waiting"; $0.ticket = nil }
        case .delete: for g in inboxGroups.indices { inboxGroups[g].items.removeAll { ids.contains($0.id) } }
        case .load: break
        }
        inboxGroups.removeAll { $0.items.isEmpty }
        if a.do != .load { inboxDone.append(done) }
        sendInboxNote(from: to)
        return SendReceipt(id: id, clientId: r.clientId)
    }

    static let mockQuarterly = SortedPlace(kind: "ticket", ticket: "t_7k3f9q", key: "PIL-12", title: "Quarterly numbers")
    static let mockWebsite = SortedPlace(kind: "ticket", ticket: "t_9m2x4b", key: "PIL-14", title: "Website launch")
    /// The workspace's quiet General note with its line about one of this phone's texts (relay-api.md "Sorted for you").
    private func sortedNote(_ line: SortedLine, about textId: String, from ws: String) {
        counter += 1
        var body = TextBody(text: line.where.isTicket ? "Added to \(line.where.key ?? "")" : "In Chat", update: TextUpdate(kind: "note"), general: true)
        body.sorted = line; body.isSorting = true
        generalReceipts.append(PhoneMessage(message: TextMessage(id: String(format: "m_s0rted%010d", counter), from: ws, to: "ph_iphone0001", type: "text",
                                                                 createdAt: Self.now(), ticket: nil, body: body, replyTo: textId),
                                            workspaceName: names[ws] ?? ws))
    }
    /// A Move of one of this phone's texts: stored like the relay does (a silent text), and the workspace answers with the
    /// new line at once. Only this phone's own texts to that workspace (else 404, like the relay).
    private func mockMove(_ mv: ItemMove, _ r: SendRequest, to: String) -> SendReceipt {
        counter += 1
        let id = String(format: "m_ph0nem0ve%06d", counter)
        clientIds[r.clientId] = id
        var body = TextBody(clientId: r.clientId, general: true)
        body.move = mv; body.isSorting = true
        sentMessages.append(PhoneMessage(message: TextMessage(id: id, from: "ph_iphone0001", to: to, type: "text", createdAt: Self.now(), ticket: nil, body: body, replyTo: nil),
                                         workspaceName: names[to] ?? to, deliveredAt: Self.now(), clientId: r.clientId))
        let line: SortedLine
        switch mv.to {
        case "chat": line = SortedLine(where: SortedPlace(kind: "chat"), why: "kept in Chat by you", bestGuess: false)
        case "new": line = SortedLine(where: SortedPlace(kind: "ticket", ticket: "t_mocknew01", key: "PIL-30", title: "New ticket"), why: "made a new ticket", bestGuess: false)
        default:
            let p = [Self.mockQuarterly, Self.mockWebsite].first { $0.ticket == mv.to } ?? SortedPlace(kind: "ticket", ticket: mv.to, title: "A ticket")
            line = SortedLine(where: p, why: "moved by you", bestGuess: false)
        }
        sortedNote(line, about: mv.item, from: to)
        return SendReceipt(id: id, clientId: r.clientId)
    }
    private func deliver(id: String) {
        guard let i = sentMessages.firstIndex(where: { $0.id == id }) else { return }
        sentMessages[i].deliveredAt = Self.now()
    }
    /// Test hook: the workspace acks every waiting phone text (second tick).
    func deliverPending() { for m in sentMessages where m.deliveredAt == nil { deliver(id: m.id) } }
    /// Test hook: the workspace says it started on a phone text (`working`, reply_to = that text).
    func deliverWorking(workspace: String, ticket: String, replyTo: String) {
        deliverUpdate(workspace: workspace, ticket: ticket, kind: "working", title: nil, text: "Working on it", replyTo: replyTo)
    }
    func uploadBlob(file: URL, contentType: String) async throws -> BlobUpload {
        try await check()
        uploadCalls += 1
        var held = 0
        while holdingUploads && held < 1000 { try? await Task.sleep(for: .milliseconds(10)); held += 1 }
        if !uploadFailures.isEmpty { let s = uploadFailures.removeFirst(); throw RelayError.api(status: s, code: "error", message: "Try again later.") }
        let d = try Data(contentsOf: file)
        guard !d.isEmpty else { throw Self.invalid("Empty upload.") }
        guard d.count <= 25 * 1024 * 1024 else { throw RelayError.api(status: 413, code: "too_large", message: "File too large.") }
        counter += 1
        let id = String(format: "b_up%014d", counter)
        uploads[id] = d
        return BlobUpload(blobId: id, size: d.count, sha256: SHA256.hash(data: d).map { String(format: "%02x", $0) }.joined())
    }
    func speech(messageId: String, lang: String?) async throws -> Data {
        try await check()
        speechRequests.append((messageId, lang))
        if let l = lang, !["de", "en"].contains(l) { throw Self.invalid("lang") }
        switch speechMode {
        case .capReached: throw RelayError.api(status: 402, code: "tts_cap_reached", message: "Read-aloud budget used up.")
        case .off: throw RelayError.api(status: 503, code: "tts_off", message: "Read-aloud is off.")
        case .failed: throw RelayError.api(status: 502, code: "tts_failed", message: "Read-aloud failed.")
        case .ok: break
        }
        guard let m = (updateLog.map(\.id) + received.map(\.id)).first(where: { $0 == messageId }) else { throw RelayError.api(status: 404, code: "not_found", message: "Nothing to read aloud.") }
        return Data("ID3-mock-mp3-\(m)-\(lang ?? "en")".utf8)
    }
    func settings() async throws -> PhoneSettings {
        try await check()
        phoneSettings.groupMutes = phoneSettings.groupMutes?.filter { MuteRules.isMuted($0.mutedUntil) }
        return phoneSettings
    }
    func muteAll(_ mute: Mute) async throws -> PhoneSettings {
        try await check()
        if slowRefusedMuteAll {
            try? await Task.sleep(for: latency * 3)
            throw Self.invalid("mute")
        }
        phoneSettings.muteAllUntil = mute.wire
        #if DEBUG
        if UserDefaults.standard.bool(forKey: "mockPersistMuteAll") {
            if let value = mute.wire { UserDefaults.standard.set(value, forKey: Self.muteAllStorageKey) }
            else { UserDefaults.standard.removeObject(forKey: Self.muteAllStorageKey) }
        }
        #endif
        return try await settings()
    }
    func setGroupMute(_ key: GroupKey, mute: Mute) async throws -> GroupMute {
        try await check()
        guard reachable(key.host) else { throw RelayError.api(status: 404, code: "not_found", message: "Workspace not found.") }
        let result = GroupMute(host: key.host, id: key.id, mutedUntil: mute.wire)
        var active = (phoneSettings.groupMutes ?? []).filter { $0.key != key && MuteRules.isMuted($0.mutedUntil) }
        if MuteRules.isMuted(result.mutedUntil) {
            guard active.count < 100 else { throw Self.invalid("group mutes") }
            active.append(result)
        }
        phoneSettings.groupMutes = active
        return result
    }
    func setTicketNews(workspace: String, ticket: String, _ patch: TicketNewsPatch) async throws -> [TicketNews] {
        try await check()
        newsPatches.append(patch)
        if patch.news == true { ownLine(workspace, ticket) }
        phoneSettings.ticketNews = TicketNewsRules.applied(patch, to: phoneSettings.ticketNews ?? [], workspace: workspace, ticket: ticket)
        return phoneSettings.ticketNews ?? []
    }
    /// An own line turns the news of its ticket on for 7 days, as the relay does (ORCH-5921).
    private func ownLine(_ workspace: String, _ ticket: String) {
        var list = (phoneSettings.ticketNews ?? []).filter { $0.workspace != workspace || $0.ticket != ticket }
        list.insert(TicketNews(workspace: workspace, ticket: ticket, until: SharedISO.iso.string(from: Date().addingTimeInterval(7 * 86400)), unseen: 0), at: 0)
        phoneSettings.ticketNews = list
    }
    /// Test hook: the ticket got `count` new lines while the phone was away.
    func addNews(_ workspace: String, _ ticket: String, count: Int) {
        guard let i = phoneSettings.ticketNews?.firstIndex(where: { $0.workspace == workspace && $0.ticket == ticket }) else { return }
        phoneSettings.ticketNews?[i].unseen += count
    }
    func updateSettings(_ p: SettingsPatch) async throws -> PhoneSettings {
        try await check()
        guard p.isValid else { throw Self.invalid("settings") }
        if slowRefusedSettings.contains(p) {
            try? await Task.sleep(for: latency * 3)
            throw Self.invalid("settings")
        }
        if slowSavedSettings.contains(p) { try? await Task.sleep(for: latency * 6) }
        if let v = p.speak { phoneSettings.speak = v }
        if let v = p.swissGerman { phoneSettings.swissGerman = v }
        if let v = p.ttsCapUsd { phoneSettings.ttsCapUsd = v }
        if let v = p.msg { phoneSettings.msg = v }
        return phoneSettings
    }
    func redeem(code: String) async throws -> RedeemResponse {
        try await check()
        guard code.hasPrefix("pc_") else { throw RelayError.api(status: 404, code: "not_found", message: "Invitation not found.") }
        if usedCodes.contains(code) || code.hasPrefix("pc_expired") { throw RelayError.api(status: 410, code: "gone", message: "This invitation was already used or has expired.") }
        usedCodes.insert(code)
        names["ws_home000001"] = "Home"; removed.remove("ws_home000001")
        return RedeemResponse(workspaces: [WorkspaceRef(id: "ws_home000001", name: "Home")])
    }
    func setMute(workspace: String, mute: Mute) async throws -> Workspace {
        try await check()
        guard reachable(workspace) else { throw RelayError.api(status: 404, code: "not_found", message: "Workspace not found.") }
        mutes[workspace] = .some(mute.wire)
        guard let w = try await workspaces().first(where: { $0.id == workspace }) else { throw RelayError.api(status: 404, code: "not_found", message: "Workspace not found.") }
        return w
    }
    func setHidden(workspace: String, hidden: Bool) async throws -> Workspace {
        try await check()
        guard reachable(workspace) else { throw RelayError.api(status: 404, code: "not_found", message: "Workspace not found.") }
        if hidden { hiddenOnes.insert(workspace) } else { hiddenOnes.remove(workspace) }
        guard let w = try await workspaces().first(where: { $0.id == workspace }) else { throw RelayError.api(status: 404, code: "not_found", message: "Workspace not found.") }
        return w
    }
    func turnOffMobileMode(workspace: String) async throws {}
    func removeWorkspace(_ id: String) async throws {
        try await check()
        guard reachable(id) else { throw RelayError.api(status: 404, code: "not_found", message: "Workspace not found.") }
        removed.insert(id)
    }
    /// Fixed transcript, whatever the audio is.
    static let transcript = "Send the weekly report on Friday."
    func transcribe(audio: Data, language: String?) async throws -> Transcript {
        try await check()
        return Transcript(text: Self.transcript, language: language ?? "en", duration: 3.2)
    }
    func signOut() async throws { try await check(); signedOut = true }
    /// A small bar chart for the fake `b_chart` blob; anything else is not found.
    func blob(id: String) async throws -> Data {
        try await check()
        if let b = MockReviewStack.blobs[id] { return b.data }
        if let d = uploads[id] { return d }   // a photo sent in this run shows as sent
        if let d = WalkMock.picture(id) { return d }
        guard id == "b_chart" || (UserDefaults.standard.bool(forKey: "mockGroups") && id == "b_0123456789abcdef") else { throw RelayError.api(status: 404, code: "not_found", message: "Image not found.") }
        let r = UIGraphicsImageRenderer(size: CGSize(width: 240, height: 140))
        return r.pngData { c in
            UIColor(red: 0.08, green: 0.09, blue: 0.11, alpha: 1).setFill(); c.fill(CGRect(x: 0, y: 0, width: 240, height: 140))
            for (i, h) in [40.0, 60, 52, 95].enumerated() {
                (i == 3 ? UIColor(red: 0.18, green: 0.78, blue: 0.64, alpha: 1) : UIColor(red: 0.12, green: 0.3, blue: 0.27, alpha: 1)).setFill()
                c.fill(CGRect(x: 20 + CGFloat(i) * 55, y: 120 - h, width: 40, height: h))
            }
        }
    }
}


/// The walk through Needs you (ORCH-6361): a result that is one picture, a ticket at work and one finished today.
enum WalkMock {
    static let picture = "b_walkpicture001", other = "b_walkpicture002", tall = "b_walkpicture003"
    static let workingTicket = "t_walkwork1", doneTicket = "t_walkdone1"
    static let because = "The old files carry a time of day; DATE would lose it."

    static func view(blob: String = picture, rev: String = "r1") -> TicketSnapshot {
        var view = TicketSnapshot(title: "Test HTML page about fish", status: "review", summary: "Your fish test page is ready.",
                       checklist: ["Create page", "Add fish facts", "Review page"].map { .init(text: $0, done: true) }, running: false,
                       attachments: [.init(kind: "image", title: "Fish facts", blobId: blob, name: "fish.png", size: 40_000, artifactId: "a_f15f15f15f16", rev: rev)])
        view.filesTotal = 1
        return view
    }
    static func updates(at: String) -> [TicketUpdate] {
        let steps: [TicketSnapshot.Task] = [.init(text: "Find the files", done: true), .init(text: "Read the export file"), .init(text: "Compare the totals"), .init(text: "Write the summary")]
        return [TicketUpdate(id: "m_walkupdate0001", workspace: MockRelay.reports, workspaceName: "Reports", ticket: workingTicket, kind: "working",
                             title: "Monthly totals for November", text: "Reading the export file.", replyTo: nil, at: at, key: "RGS-4",
                             ticketView: TicketSnapshot(title: "Monthly totals for November", status: "active", checklist: steps, running: true, started: true)),
                TicketUpdate(id: "m_walkupdate0002", workspace: MockRelay.pilatus, workspaceName: "Pilatus Workspace", ticket: doneTicket, kind: "result",
                             title: "Sort the supplier list", text: "The list is sorted.", replyTo: nil, at: at, key: "PIL-12",
                             ticketView: TicketSnapshot(title: "Sort the supplier list", status: "done", running: false))]
    }
    static func withReason(_ q: Question) -> Question {
        let m = q.message
        var body = m.body; body.because = because
        return Question(message: QuestionMessage(schema: m.schema, id: m.id, from: m.from, to: m.to, type: m.type, createdAt: m.createdAt, ticket: m.ticket,
                                                 body: body, key: m.key), workspaceName: q.workspaceName)
    }
    /// A drawn page about fish; `tall` is longer than a card.
    static func picture(_ id: String) -> Data? {
        guard [picture, other, tall].contains(id) else { return nil }
        let size = CGSize(width: 600, height: id == tall ? 1500 : 560), ink = UIColor(red: 0.1, green: 0.16, blue: 0.2, alpha: 1)
        let format = UIGraphicsImageRendererFormat(); format.scale = 2
        return UIGraphicsImageRenderer(size: size, format: format).pngData { c in
            UIColor(red: 0.95, green: 0.97, blue: 0.98, alpha: 1).setFill(); c.fill(CGRect(origin: .zero, size: size))
            func say(_ text: String, _ y: CGFloat, _ font: UIFont) {
                NSString(string: text).draw(in: CGRect(x: 40, y: y, width: 520, height: 200), withAttributes: [.font: font, .foregroundColor: ink])
            }
            say(id == other ? "Birds" : "Fish", 36, .systemFont(ofSize: 56, weight: .bold))
            say("Fish live in water and breathe with gills. There are more than 34,000 known kinds, from the reef to the deep sea.", 120, .systemFont(ofSize: 26))
            UIColor(red: 0.18, green: 0.55, blue: 0.68, alpha: 1).setFill()
            UIBezierPath(ovalIn: CGRect(x: 150, y: 290, width: 260, height: 130)).fill()
            let tail = UIBezierPath(); tail.move(to: CGPoint(x: 390, y: 355)); tail.addLine(to: CGPoint(x: 480, y: 300)); tail.addLine(to: CGPoint(x: 480, y: 410)); tail.close(); tail.fill()
            UIColor.white.setFill(); UIBezierPath(ovalIn: CGRect(x: 190, y: 330, width: 22, height: 22)).fill()
            say("Most fish are covered with scales.", 470, .systemFont(ofSize: 26))
        }
    }
}

/// The v2 sample data of the mock (ORCH-2600): one command card waiting in Pilatus, one Always of Reports. Cards are dated
/// now: a chat shows today's lines and keeps earlier days behind "Earlier" (ChatDay).
enum MockV2 {
    static let management = "ws_mgmt000001"
    static let commandId = "m_mockcommand0001"
    static let grantId = "g_mockreports001"

    static func state(from: String, chat: String?, subtype: String, state: [String: JSONValue], ticket: JSONValue? = nil) -> JSONValue {
        var m: [String: JSONValue] = [
            "schema": .string(V2.schema), "id": .string(V2.newId()), "from": .string(from), "to": .string("phones"),
            "chat": .string(chat ?? V2.generalChat(from)), "created_at": .string(V2.now()), "kind": .string("state"),
            "subtype": .string(subtype), "state": .object(state)]
        if let ticket { m["ticket"] = ticket }
        return .object(m)
    }
    /// A computer's answer to a search (ORCH-5923): the demo's old tickets that hold every word.
    static func found(for words: String, find: String, from: String) -> JSONValue {
        let old: [(String, String, String, String, String)] = from != MockRelay.pilatus ? [] : [
            ("t_flower8", "PIL-8", "Flower order 2025, which supplier", "done", "2026-03-14T10:00:00Z"),
            ("t_compare5", "PIL-5", "Compare three flower suppliers", "done", "2026-03-02T10:00:00Z"),
            ("t_booth0003", "PIL-3", "Booth plan for the spring fair", "dropped", "2025-11-20T10:00:00Z")]
        let parts = TicketFindRules.plain(words).split(separator: " ")
        let hits = old.filter { t in parts.allSatisfy { TicketFindRules.plain(t.1 + " " + t.2).contains($0) } }.map { t in
            JSONValue.object(["id": .string(t.0), "key": .string(t.1), "title": .string(t.2), "status": .string(t.3), "at": .string(t.4)])
        }
        var m = state(from: from, chat: nil, subtype: "found",
                      state: ["at": .string(V2.now()), "found": .object(["find": .string(find), "hits": .array(hits)])]).object ?? [:]
        m["to"] = .string("person")
        return .object(m)
    }
    static func item(of: String, from: String, value: String, rev: Int, where_: String?, by: String?, relay: Bool = false, reason: String? = nil) -> PhoneItem {
        var st: [String: JSONValue] = ["of": .string(of), "value": .string(value), "rev": .int(rev), "at": .string(V2.now())]
        if let where_ { st["where"] = .string(where_) }
        if let by { st["by"] = .string(by) }
        if let reason { st["reason"] = .string(reason) }
        var m = state(from: from, chat: nil, subtype: "item", state: st)
        // the relay's own field on state it settled (§12.3), outside every sender's bytes
        if relay, case .object(var o) = m { o["relay"] = .object(["settled": .bool(true), "at": .string(V2.now())]); m = .object(o) }
        return PhoneItem(message: m, workspaceName: nil)
    }
    static let requestId = "m_mockrequest00001"
    /// "Plan ready. Start work?" from Pilatus to its person (§12.1 `person`), in its General.
    static func request() -> PhoneItem {
        let from = MockRelay.pilatus
        let m: JSONValue = .object([
            "schema": .string(V2.schema), "id": .string(requestId), "from": .string(from), "to": .string("person"),
            "chat": .string(V2.generalChat(from)), "created_at": .string(V2.now()), "kind": .string("request"),
            "subtype": .string("question"), "summary": .string("Plan ready. Start work?"),
            "details": .string("The plan has three steps. The first one changes the backup job. PIL-12 waits for it. The plan: https://docs.example.com/plan"),
            "request": .object(["options": .array([
                .object(["id": .string("start"), "label": .string("Start work"), "recommended": .bool(true)]),
                .object(["id": .string("wait"), "label": .string("Wait")])]),
                "respondents": .array([.string("human:owner")])]),
            "via": .object(["by": .string("workspace")])])
        return PhoneItem(message: m, workspaceName: "Pilatus Workspace")
    }
    static let runTicket = "t_photos1", runId = "r_demo01", dayQuestionId = "m_mockdayquestion1"
    /// A ticket's page from its workspace (§6.1 `state` `ticket`).
    static func page(from: String, ticket: String, view: [String: JSONValue], rev: Int, at: String = V2.now()) -> PhoneItem {
        guard var o = state(from: from, chat: V2.chatId(workspace: from, ticket: ticket), subtype: "ticket",
                            state: ["ticket_view": .object(view), "rev": .int(rev), "at": .string(at)],
                            ticket: .object(["id": .string(ticket), "key": .string("PIL-58"), "owner": .string(from)])).object
        else { return PhoneItem(message: .null) }
        o["to"] = .string("person")
        return PhoneItem(message: .object(o), workspaceName: "Pilatus Workspace")
    }
    /// The ticket of picture phone-8: a helper works on it and its page names the run (ORCH-5928).
    static func running(at: String) -> PhoneItem {
        page(from: MockRelay.pilatus, ticket: runTicket, view: [
            "title": .string("Rename the product photos"), "status": .string("active"), "running": .bool(true),
            "run": .object(["id": .string(runId), "since": .string(at), "doing": .string("Renames photos")]),
            "checklist": .array([.object(["text": .string("List the photos"), "done": .bool(true)]), .object(["text": .string("Rename them"), "done": .bool(false)])]),
            "history_tail": .array([
                .object(["at": .string(at), "who": .string("You"), "role": .string("person"), "text": .string("Rename the product photos of 2027"), "chat": .bool(true), "id": .string("h_1")]),
                .object(["at": .string(at), "who": .string("Claude"), "role": .string("agent"), "text": .string("I am renaming all 2,000 photos in the shop folder now."), "chat": .bool(true), "id": .string("h_2")])]),
        ], rev: 1, at: at)
    }
    /// "Friday or Monday?" of picture phone-7 (ORCH-5927).
    static func dayQuestion() -> PhoneItem {
        let q = ticketRequest(dayQuestionId, ticket: "t_7k3f9q", question: "Friday or Monday?", options: ["Friday", "Monday"])
        var o = q.message.object ?? [:], t = o["ticket"]?.object ?? [:]
        t["key"] = .string("PIL-13"); o["ticket"] = .object(t)
        return PhoneItem(message: .object(o), workspaceName: q.workspaceName)
    }
    static let ticketQuestionId = "m_mockticketq00001", pictureQuestionId = "m_mockpictureq0001"
    /// "Which name for the new column?" on PIL-13, in the form a workspace of today sends (onesend.py `to_person`).
    static func ticketQuestion(freeText: Bool = true) -> PhoneItem {
        ticketRequest(ticketQuestionId, ticket: "t_7k3f9q", question: "Which name for the new column?",
                      options: ["order_date", "ordered_at"], freeText: freeText)
    }
    static func pictureQuestion() -> PhoneItem {
        ticketRequest(pictureQuestionId, ticket: "t_q3sum1", question: "Which chart goes into the summary?",
                      options: ["Version A", "Version B"], previews: ["Version A": "a_bbbbbbbbbbbb"])
    }
    /// A quiet note on a ticket that answers one of the person's texts (onesend.py `to_person`): its first line as the summary.
    static func updateNote(from: String, ticket: String, text: String, replyTo: String, workspaceName: String?) -> PhoneItem {
        let cut = text.count > 200
        var m: [String: JSONValue] = [
            "schema": .string(V2.schema), "id": .string(V2.newId()), "from": .string(from), "to": .string("person"),
            "chat": .string(V2.chatId(workspace: from, ticket: ticket)), "created_at": .string(V2.now()), "kind": .string("message"), "subtype": .string("update"),
            "ticket": .object(["id": .string(ticket), "owner": .string(from)]), "reply_to": .string(replyTo),
            "summary": .string(cut ? String(text.prefix(199)) + "…" : text), "summary_source": .string("first_line"),
            "body": .object(["update": .object(["kind": .string("note")])])]
        if cut { m["details"] = .string(text) }
        return PhoneItem(message: .object(m), workspaceName: workspaceName)
    }
    static func ticketRequest(_ id: String, ticket: String, question: String, options: [String], freeText: Bool = true,
                              previews: [String: String] = [:], expiresAt: String? = nil, at: String = V2.now(),
                              recommended: String? = nil, because: String? = nil, questionId: String = "q7", from: String = MockRelay.pilatus,
                              workspaceName: String = "Pilatus Workspace") -> PhoneItem {
        var request: [String: JSONValue] = [
            "question_id": .string(questionId), "respondents": .array([.string("human:owner")]),
            "options": .array(options.enumerated().map { (i, label) -> JSONValue in
                var o: [String: JSONValue] = ["id": .string(label.lowercased().replacingOccurrences(of: " ", with: "_")), "label": .string(label)]
                if recommended.map({ $0 == label }) ?? (i == 0) { o["recommended"] = .bool(true) }
                return .object(o)
            })]
        if freeText { request["free_text"] = .bool(true) }
        if let expiresAt { request["expires_at"] = .string(expiresAt) }
        var body: [String: JSONValue] = ["question_id": .string(questionId)]
        if !previews.isEmpty { body["previews"] = .object(previews.mapValues(JSONValue.string)) }
        if let because { body["because"] = .string(because) }
        return PhoneItem(message: .object([
            "schema": .string(V2.schema), "id": .string(id), "from": .string(from), "to": .string("person"),
            "chat": .string(V2.chatId(workspace: from, ticket: ticket)), "created_at": .string(at), "kind": .string("request"),
            "ticket": .object(["id": .string(ticket), "owner": .string(from)]),
            "subtype": .string("question"), "summary": .string(question), "request": .object(request), "body": .object(body)]),
                         workspaceName: workspaceName)
    }
    /// The day question as its push brings it.
    static var dayPush: PhoneItem { signed(dayQuestion()) }
    /// An item of Pilatus with its signature (the demo key `pilatusKey` lists); every other item unchanged.
    static func signed(_ item: PhoneItem) -> PhoneItem {
        guard item.message["from"]?.string == MockRelay.pilatus, item.message["to"]?.string == "person", var o = item.message.object,
              let key = try? Curve25519.Signing.PrivateKey(rawRepresentation: Data(repeating: 7, count: 32)) else { return item }
        o["via"] = nil   // set by the relay, outside the signed bytes
        guard let body = try? FeedSign.body(.object(o), key: key) else { return item }
        return PhoneItem(message: body, workspaceName: item.workspaceName, cursor: item.cursor, fromName: item.fromName)
    }
    static func grant(id: String, sender: String, receiver: String, action: String, scope: JSONValue) -> PhoneItem {
        let g: [String: JSONValue] = ["id": .string(id), "sender": .string(sender), "receiver": .string(receiver), "action": .string(action),
                                      "scope": scope, "created_at": .string("2026-11-30T09:00:00Z"), "created_by": .string("human:Severin")]
        return PhoneItem(message: state(from: receiver, chat: scope["chat"]?.string, subtype: "grant", state: ["grant": .object(g), "at": .string(V2.now())]),
                         workspaceName: nil)
    }
    static func command() -> PhoneItem {
        let target = MockRelay.pilatus, chat = V2.generalChat(target)
        var cmd: [String: JSONValue] = ["target": .string(target), "title": .string("Test the second server"),
                                        "task": .string("Run the switch-over test on Friday and send me the result.")]
        cmd["params_sha256"] = .string(V2.paramsSha(subtype: "start_ticket", chat: chat, command: cmd))
        let m: JSONValue = .object([
            "schema": .string(V2.schema), "id": .string(commandId), "from": .string(management), "to": .string(target),
            "chat": .string(chat), "created_at": .string(V2.now()), "kind": .string("command"),
            "subtype": .string("start_ticket"), "summary": .string("Test the second server"), "command": .object(cmd),
            "via": .object(["by": .string("workspace")])])
        return PhoneItem(message: m, workspaceName: "Pilatus Workspace")
    }
    static func seed() -> [PhoneItem] {
        [command(),
         item(of: commandId, from: MockRelay.pilatus, value: "open", rev: 1, where_: nil, by: nil),
         grant(id: grantId, sender: MockRelay.reports, receiver: MockRelay.pilatus, action: "make_ticket", scope: .object(["of": .string("workspace")]))]
    }
}
