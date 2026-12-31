import XCTest
@testable import OrchMobile

/// Tap-lag measurements (phone-perf, owner point C). Each measurement prints one line "PERF <name> <ms>" (best of 5);
/// nothing asserts a timing (CI machines vary). The only assertions are the rebuild-count invariants of the derived-data cache.
/// Workspaces x chats x messages of one run; `base` is the original 6 x 25 x 600, `many` the ORCH-3434 fixture
/// (30 workspaces with 200 chats each).
struct PerfScale: Sendable {
    var workspaces: Int, topics: Int, messages: Int, questions: Int
    static let base = PerfScale(workspaces: 6, topics: 25, messages: 600, questions: 20)
    static let many = PerfScale(workspaces: 30, topics: 200, messages: 12_000, questions: 60)
}

@MainActor
final class PerfTests: XCTestCase {
    private struct Page<T: Encodable>: Encodable { let items: [T]; let next: String? }

    private static let workspaceCount = 6, topicsPerWorkspace = 25, messageCount = 600, questionCount = 20

    private func iso(_ n: Int) -> String {
        let d = Date(timeIntervalSince1970: 1_790_000_000 + Double(n) * 60)
        return ISO8601DateFormatter().string(from: d)
    }

    private func synthetic(_ scale: PerfScale = .base) -> (workspaces: [Workspace], messages: [PhoneMessage], questions: [Question], updates: [TicketUpdate]) {
        let ws = (0..<scale.workspaces).map {
            Workspace(id: "ws_perf\($0)", name: "Perf workspace \($0)", description: nil, tags: [], online: true, lastSeen: iso(0), openQuestions: 3)
        }
        var msgs: [PhoneMessage] = []
        for n in 0..<scale.messages {
            let w = ws[n % ws.count], ticket = "t_\(w.id)_\((n / ws.count) % scale.topics)"
            let fromPhone = n % 5 == 0
            let body = TextBody(text: "Message \(n) about the quarterly numbers and the board deck", clientId: fromPhone ? "c\(n)" : nil)
            msgs.append(PhoneMessage(message: TextMessage(id: "m_perf\(n)", from: fromPhone ? "ph_perf01" : w.id, to: fromPhone ? w.id : "ph_perf01",
                                                          type: "text", createdAt: iso(n), ticket: ticket, body: body, key: "PF-\(n % 90)"),
                                     workspaceName: w.name, deliveredAt: fromPhone ? iso(n) : nil, clientId: fromPhone ? "c\(n)" : nil))
        }
        let qs = (0..<scale.questions).map { i -> Question in
            let w = ws[i % ws.count]
            return Question(message: QuestionMessage(schema: "orch.msg/1", id: "m_perfq\(i)", from: w.id, to: "phones", type: "question",
                                                     createdAt: iso(scale.messages + i), ticket: "t_\(w.id)_\(i % scale.topics)",
                                                     body: QuestionBody(questionId: "q\(i)", title: "Question \(i)", text: "Which one?",
                                                                        options: ["A", "B"], recommended: "A"), key: "PF-\(i)"),
                            workspaceName: w.name)
        }
        // A chat row per ticket needs a ticket update from its workspace (the `base` run keeps its original none).
        let ups: [TicketUpdate] = scale.messages < 1000 ? [] : ws.flatMap { w in
            (0..<scale.topics).map { t in
                TicketUpdate(id: "u_\(w.id)_\(t)", workspace: w.id, workspaceName: w.name, ticket: "t_\(w.id)_\(t)", kind: t % 3 == 0 ? "working" : "result",
                             title: "Topic \(t) of \(w.name)", text: "Update \(t)", replyTo: nil, at: iso(t), key: "PF-\(t)")
            }
        }
        return (ws, msgs, qs, ups)
    }

    private func loadedModel(_ scale: PerfScale = .base) async -> AppModel {
        let c = Credentials(relay: URL(string: "https://relay.test")!, phoneId: "ph_perf01", token: "orn_perf", phoneName: "Test")
        Keychain.save(c)
        let s = synthetic(scale)
        let enc = JSONCoding.encoder
        let wsJSON = try! enc.encode(Page(items: s.workspaces, next: nil))
        let qJSON = try! enc.encode(Page(items: s.questions, next: nil))
        let emptyJSON = Data(#"{"items":[]}"#.utf8)
        let upJSON = try! enc.encode(Page(items: s.updates, next: nil))
        let box = MessageBox(s.messages.sorted { $0.message.createdAt > $1.message.createdAt })
        StubProtocol.handler = { req in
            switch req.url?.path {
            case "/v1/phone/workspaces": return (200, wsJSON)
            case "/v1/phone/questions": return (200, qJSON)
            case "/v1/phone/messages": return (200, box.page(for: req))   // honours `limit` like the relay (the app polls 100)
            case "/v1/phone/updates": return (200, upJSON)
            case "/v1/phone/settings": return (200, try! enc.encode(PhoneSettings()))
            case "/v1/phone/answer": return (200, Data(#"{"id":"m_answer0001"}"#.utf8))
            default: return (200, emptyJSON)
            }
        }
        UserDefaults.standard.set(false, forKey: AppModel.signedOnlyKey)   // the sample rows carry no envelope (ORCH-2764)
        let dir = FileManager.default.temporaryDirectory.appendingPathComponent("perf-model-\(UUID().uuidString)")
        stateDirs.append(dir)   // own outbox and snapshot: nothing leaks from one test into the next
        try! FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
        let m = AppModel(useMock: false, session: StubProtocol.session(), outboxDirectory: dir,
                         speechCache: dir.appendingPathComponent("sp"), systemAudioControls: false)
        m.pageSize = max(1000, scale.messages)
        await m.refresh()
        currentBox = box
        return m
    }
    private final class MessageBox: @unchecked Sendable {
        var items: [PhoneMessage] { didSet { json = try! JSONCoding.encoder.encode(Page(items: items, next: nil)) } }
        private(set) var json: Data
        init(_ i: [PhoneMessage]) { items = i; json = try! JSONCoding.encoder.encode(Page(items: i, next: nil)) }
        /// Runs on the URL loading thread: no closure of the main-actor test may run here (Swift 6 traps).
        func page(for req: URLRequest) -> Data {
            let query = req.url.flatMap { URLComponents(url: $0, resolvingAgainstBaseURL: false) }?.queryItems ?? []
            var limit: Int?
            for q in query where q.name == "limit" { limit = q.value.flatMap(Int.init) }
            guard let limit, limit < items.count else { return json }
            return try! JSONCoding.encoder.encode(Page(items: Array(items.prefix(limit)), next: "c\(limit)"))
        }
    }
    private var currentBox: MessageBox?
    private var stateDirs: [URL] = []

    override func tearDown() async throws {
        Keychain.delete(); StubProtocol.handler = nil; StubProtocol.latency = 0
        for d in stateDirs { try? FileManager.default.removeItem(at: d) }
        stateDirs = []
        UserDefaults.standard.removeObject(forKey: AppModel.signedOnlyKey)
    }

    /// Best of 5, in ms; prints "PERF <name> <ms>".
    @discardableResult
    private func timed(_ name: String, _ body: () -> Void) -> Double {
        var best = Double.infinity
        for _ in 0..<5 {
            let t = ContinuousClock().measure(body)
            best = min(best, Double(t.components.seconds) * 1000 + Double(t.components.attoseconds) / 1e15)
        }
        print(String(format: "PERF %@ %.2f", name, best))
        return best
    }

    /// What one Chats list body reads (ChatsListView): summaries x4, the archived count, the inputs.
    private func chatsListBody(_ m: AppModel) {
        for _ in 0..<4 { _ = m.workspaceSummaries }
        _ = m.archivedCount
        _ = m.conversationInputs
    }

    func testBaselineSyntheticState() async throws {
        let m = await loadedModel()
        XCTAssertEqual(m.messages.count, Self.messageCount)
        XCTAssertEqual(m.workspaces.count, Self.workspaceCount)
        let summaries = m.workspaceSummaries
        XCTAssertFalse(summaries.isEmpty)

        timed("a_chats_list_body_reads", { chatsListBody(m) })

        let topic = summaries.flatMap(\.topics).max { $0.lastAt ?? "" < $1.lastAt ?? "" }!.id
        timed("b_open_topic_resolve_items_split") {
            let id = m.resolve(topic)
            let items = m.conversationItems(id)
            _ = ChatDay.split(items, today: ChatDay.key(for: Date()))
        }

        // c) one new message arrives: merge into 600, then what the list reads again.
        var n = 0
        let box = currentBox!
        var best = Double.infinity
        for _ in 0..<5 {
            n += 1
            let new = PhoneMessage(message: TextMessage(id: "m_new\(n)", from: "ws_perf0", to: "ph_perf01", type: "text", createdAt: iso(10_000 + n),
                                                       ticket: "t_ws_perf0_0", body: TextBody(text: "New \(n)")), workspaceName: "Perf workspace 0")
            box.items.insert(new, at: 0)
            let t0 = ContinuousClock.now
            await m.reloadMessages()
            chatsListBody(m)
            let d = ContinuousClock.now - t0
            best = min(best, Double(d.components.seconds) * 1000 + Double(d.components.attoseconds) / 1e15)
        }
        print(String(format: "PERF c_message_arrives_merge_plus_reads %.2f", best))
    }

    /// Step 3: what the Chats list formats per row (time text, last seen, relative text) for 600 rows.
    func testFormatterCost() {
        let isos = (0..<600).map { iso($0) }
        let now = Date(timeIntervalSince1970: 1_790_000_000 + 600 * 60)
        timed("d_format_600_rows") {
            for s in isos { _ = ChatBuilder.timeText(s, now: now); _ = ShellTime.short(s, now: now); _ = lastSeenText(s, online: false, now: now) }
        }
        XCTAssertFalse(ShellTime.short("2026-11-11T14:02:30.250Z", now: now).isEmpty, "fractional seconds still parse")
    }

    /// Step 4: avatars, presence lines and group rows share one clock instead of one TimelineView each.
    func testMinuteClockIsShared() {
        XCTAssertTrue(MinuteClock.shared === MinuteClock.shared)
        XCTAssertLessThan(abs(MinuteClock.shared.now.timeIntervalSinceNow), 3600 * 24)
    }

    /// Step 5: pictures decode off the main actor at <= 600 px and are remembered per blob id.
    func testInlineThumbnailIsBoundedAndCached() async throws {
        Thumbnail.evictAll()
        let renderer = UIGraphicsImageRenderer(size: CGSize(width: 3000, height: 2000))
        let data = renderer.jpegData(withCompressionQuality: 0.8) { ctx in UIColor.red.setFill(); ctx.fill(CGRect(x: 0, y: 0, width: 3000, height: 2000)) }
        XCTAssertNil(Thumbnail.cached(id: "blob_perf"))
        let first = await Thumbnail.decoded(id: "blob_perf", data: data)
        let image = try XCTUnwrap(first)
        XCTAssertLessThanOrEqual(max(image.size.width, image.size.height) * image.scale, 600)
        XCTAssertTrue(Thumbnail.cached(id: "blob_perf") === image, "the second look is a cache hit, no decode")
        let again = await Thumbnail.decoded(id: "blob_perf", data: Data())
        XCTAssertTrue(again === image, "a hit needs no bytes")
        let b = ContinuousClock().measure { for _ in 0..<5 { _ = Thumbnail.image(from: data) } }
        print("PERF e_decode_3000px_to_2048_x5 \(b)")
        let c = ContinuousClock().measure { for _ in 0..<5 { _ = Thumbnail.image(from: data, maxPixel: 600) } }
        print("PERF e_decode_3000px_to_600_x5 \(c)")
    }

    /// Step 6: the merge is incremental. A poll with nothing new changes nothing; new ones land in order; a changed copy replaces the old one.
    func testMergeIsIncrementalAndKeepsOrder() async throws {
        let m = await loadedModel()
        let box = currentBox!
        let base = m.derivedRebuilds
        let sorted0 = m.messages.map(\.id)
        await m.reloadMessages()
        XCTAssertEqual(m.messages.map(\.id), sorted0, "same page again: same list")
        XCTAssertEqual(m.derivedRebuilds, base, "nothing new: nothing rebuilt")
        // an old message arrives late (older than most) plus a new one on top
        let old = PhoneMessage(message: TextMessage(id: "m_late", from: "ws_perf0", to: "ph_perf01", type: "text", createdAt: iso(300) ,
                                                   ticket: "t_ws_perf0_0", body: TextBody(text: "Late")), workspaceName: "Perf workspace 0")
        let new = PhoneMessage(message: TextMessage(id: "m_top", from: "ws_perf0", to: "ph_perf01", type: "text", createdAt: iso(30_000),
                                                   ticket: "t_ws_perf0_0", body: TextBody(text: "Top")), workspaceName: "Perf workspace 0")
        box.items.insert(contentsOf: [new, old], at: 0)
        await m.reloadMessages()
        XCTAssertEqual(m.messages.count, Self.messageCount + 2)
        XCTAssertEqual(m.messages.first?.id, "m_top")
        let times = m.messages.map(\.message.createdAt), ids = m.messages.map(\.id)
        XCTAssertTrue(zip(times, times.dropFirst()).allSatisfy { $0 >= $1 }, "still newest first")
        XCTAssertEqual(ids.firstIndex(of: "m_late").map { $0 + 1 }, ids.firstIndex(of: "m_perf300"), "of one second: as the relay lists them, not by id (ORCH-5844)")
        XCTAssertEqual(Set(m.messages.map(\.id)).count, m.messages.count, "no duplicates")
    }

    /// ORCH-5844: texts of one second stand in the order the relay lists them, never by their random ids, and a list kept
    /// in the wrong order is put right by the next page.
    func testTextsOfOneSecondKeepTheOrderTheyWereWrittenIn() async throws {
        let m = await loadedModel()
        func mine(_ id: String, _ text: String, at: Int = 60_000) -> PhoneMessage {
            PhoneMessage(message: TextMessage(id: id, from: "ph_perf01", to: "ws_perf0", type: "text", createdAt: iso(at),
                                              ticket: nil, body: TextBody(text: text, general: true)), workspaceName: "Perf workspace 0", clientId: "c" + id)
        }
        let first = mine("m_c", "twelve trays"), second = mine("m_a", "no, fourteen"), third = mine("m_b", "for Friday")
        let older = mine("m_z", "older", at: 59_999), chat = ConversationID.general(workspace: "ws_perf0")
        m.testMerge([first, second, third, older])   // as an older app kept them: wrong
        m.testMerge([third, second, first, older])   // the relay's page, newest first
        XCTAssertEqual(m.messages.prefix(4).map(\.id), ["m_b", "m_a", "m_c", "m_z"])
        XCTAssertEqual(m.conversationItems(chat).suffix(4).map(\.text), ["older", "twelve trays", "no, fourteen", "for Friday"])
        let fourth = mine("m_0", "thanks")
        m.testMerge([fourth, third])   // the page now ends inside that second: the known places stay
        XCTAssertEqual(m.messages.filter { $0.message.createdAt == iso(60_000) }.map(\.id).filter { $0 != "m_0" }, ["m_b", "m_a", "m_c"])
    }

    /// Step 6: the queue is in memory at once, the file follows on a background queue; the last state wins.
    func testOutboxWritesAreCoalescedAndLandOnDisk() async throws {
        let dir = FileManager.default.temporaryDirectory.appendingPathComponent("perf-outbox-\(UUID().uuidString)")
        defer { try? FileManager.default.removeItem(at: dir) }
        let ob = Outbox(directory: dir, phone: "ph_iphone0001")
        var last: OutboxItem?
        let ms = Double(ContinuousClock().measure {
            for i in 0..<50 { last = try? ob.enqueue(MessageDraft(text: "msg \(i)"), to: .general(workspace: "ws_pilatus001")) }
        }.components.attoseconds) / 1e15
        print(String(format: "PERF f_outbox_50_enqueues %.2f", ms))
        XCTAssertEqual(ob.items.count, 50, "in memory at once")
        ob.flushWrites()
        let again = Outbox(directory: dir, phone: "ph_iphone0001")
        XCTAssertEqual(again.items.count, 50)
        XCTAssertEqual(again.items.last?.clientId, last?.clientId)
        XCTAssertNil(ob.lastSaveError)
    }

    func testDerivedDataIsRebuiltOnlyWhenAnInputChanges() async throws {
        let m = await loadedModel()
        _ = m.workspaceSummaries
        let base = m.derivedRebuilds
        for _ in 0..<4 { _ = m.workspaceSummaries }
        _ = m.conversationInputs; _ = m.archivedCount; _ = m.tickets; _ = m.chatRooms
        XCTAssertEqual(m.derivedRebuilds, base, "reads with no change in between rebuild nothing")
        let before = m.workspaceSummaries
        let box = currentBox!
        box.items.insert(PhoneMessage(message: TextMessage(id: "m_arrive", from: "ws_perf0", to: "ph_perf01", type: "text", createdAt: iso(20_000),
                                                           ticket: "t_ws_perf0_0", body: TextBody(text: "Arrived")), workspaceName: "Perf workspace 0"), at: 0)
        await m.reloadMessages()
        for _ in 0..<4 { _ = m.workspaceSummaries }
        XCTAssertEqual(m.derivedRebuilds, base + 1, "a new message = exactly one more rebuild on the next read")
        XCTAssertNotEqual(m.workspaceSummaries, before, "and the rebuilt summaries show it")
        m.markRead(.general(workspace: "ws_perf0"))
        _ = m.workspaceSummaries; _ = m.workspaceSummaries
        XCTAssertLessThanOrEqual(m.derivedRebuilds, base + 2, "a read-state change is one more rebuild at most")
    }

    /// ORCH-3434: only a workspace whose inputs changed is rebuilt, and the list always equals a full rebuild.
    func testSummariesRebuildOnlyTheChangedWorkspace() async throws {
        let m = await loadedModel()
        XCTAssertEqual(m.workspaceSummaries, ConversationBuilder.summaries(m.conversationInputs, read: m.readState))
        // a read mark in one workspace
        let before = m.readState
        m.markRead(.topic(workspace: "ws_perf1", ticket: "t_ws_perf1_1"))
        XCTAssertEqual(m.workspaceSummaries, ConversationBuilder.summaries(m.conversationInputs, read: m.readState))
        if m.readState != before { XCTAssertEqual(m.lastSummaryBuilds, 1, "a read mark rebuilds only its own workspace") }
        // a new message in another
        currentBox!.items.insert(PhoneMessage(message: TextMessage(id: "m_inc", from: "ws_perf2", to: "ph_perf01", type: "text", createdAt: iso(40_000),
                                                                   ticket: "t_ws_perf2_2", body: TextBody(text: "Fresh")), workspaceName: "Perf workspace 2"), at: 0)
        await m.reloadMessages()
        let after = m.workspaceSummaries
        XCTAssertEqual(m.lastSummaryBuilds, 1)
        XCTAssertEqual(after, ConversationBuilder.summaries(m.conversationInputs, read: m.readState))
        XCTAssertEqual(after.first?.id, "ws_perf2", "newest activity first, as before")
        XCTAssertEqual(after.first?.lastAt, iso(40_000))
        // ORCH-3460: the kept keys are the same as keys built from scratch
        var memo = WorkspaceSummaryKey.Memo()
        XCTAssertEqual(memo.keys(m.conversationInputs, read: m.readState), WorkspaceSummaryKey.all(m.conversationInputs, read: m.readState))
        m.markRead(.general(workspace: "ws_perf1"))
        XCTAssertEqual(memo.keys(m.conversationInputs, read: m.readState), WorkspaceSummaryKey.all(m.conversationInputs, read: m.readState))
    }

    func testChatKeysNameTheirWorkspace() {
        let k = WorkspaceSummaryKey.workspace(ofChatKey:)
        XCTAssertEqual(k(ReadState.key(.general(workspace: "ws_a1"))), "ws_a1")
        XCTAssertEqual(k(ReadState.key(.topic(workspace: "ws_a1", ticket: "t_9"))), "ws_a1")
        XCTAssertEqual(k(ReadState.key(.starting(workspace: "ws_a1", id: "c|x"))), "ws_a1")
        XCTAssertEqual(k("seq:" + ReadState.key(.general(workspace: "ws_a1"))), "ws_a1")
        XCTAssertEqual(k(ReadState.workspaceKey("ws_a1")), "ws_a1")
        XCTAssertNil(k("nonsense"))
    }

    private func ms(_ d: Duration) -> Double { Double(d.components.seconds) * 1000 + Double(d.components.attoseconds) / 1e15 }

    /// ORCH-3434: 30 workspaces x 200 chats (6 000 ticket updates, 12 000 messages, 60 questions). Prints
    /// "PERF many_<name> <ms>" per step; CI logs give the numbers before and after. Asserts only behaviour.
    func testManyWorkspaces() async throws {
        let m = await loadedModel(.many)
        XCTAssertEqual(m.workspaces.count, 30)
        XCTAssertEqual(m.messages.count, PerfScale.many.messages)
        let summaries = m.workspaceSummaries
        XCTAssertEqual(summaries.count, 30)
        XCTAssertGreaterThanOrEqual(summaries.map(\.topics.count).max() ?? 0, 200)
        m.pageSize = 100   // the app's poll page from here on

        timed("many_a_chats_list_body_reads", { chatsListBody(m) })
        timed("many_a2_chats_list_order") { _ = WorkspacesListRules.ordered(m.workspaceSummaries) }
        let busiest = summaries.max { $0.topics.count < $1.topics.count }!
        timed("many_b_open_workspace_body") {   // what one WorkspaceView body computes
            let parts = m.split(busiest)
            _ = WorkspaceChatsRules.ordered(parts.topics)
            _ = GroupRoomRules.rows(m.groups).filter { $0.key.host == busiest.id }
            _ = WorkspaceChatsRules.questionsWithoutRow(m.questions, answers: m.answers, workspace: busiest.id,
                                                        rows: Set(busiest.topics.compactMap { $0.id.ticket }))
        }
        let topic = busiest.topics.max { $0.lastAt ?? "" < $1.lastAt ?? "" }!.id
        timed("many_c_open_topic_resolve_items_split") {
            let id = m.resolve(topic)
            _ = ChatDay.split(m.conversationItems(id), today: ChatDay.key(for: Date()))
        }

        // d) what one change costs: every derived value cold, piece by piece (any new message or answer does this)
        var cold: [String: Double] = [:]
        for _ in 0..<3 {
            m.dropSummaryMemoForTests()
            for (name, read) in [("tickets", { _ = m.tickets }), ("chat_data", { _ = m.chatData }), ("inputs", { _ = m.conversationInputs }),
                                 ("summaries", { _ = m.workspaceSummaries }), ("archived", { _ = m.archivedCount })] as [(String, () -> Void)] {
                let d = ms(ContinuousClock().measure(read))
                cold[name] = min(cold[name] ?? .infinity, d)
            }
        }
        for (name, v) in cold.sorted(by: { $0.key < $1.key }) { print(String(format: "PERF many_d_cold_%@ %.2f", name, v)) }
        _ = m.workspaceSummaries
        timed("many_d2_summaries_after_a_change_elsewhere") { m.invalidateDerivedForTests(); _ = m.workspaceSummaries }
        XCTAssertEqual(m.lastSummaryBuilds, 0, "nothing of a workspace changed: no workspace rebuilt")
        // ORCH-3460: a read mark reuses the tickets and the unchanged workspaces' keys (were 110 ms and ~255 ms)
        let ticketsBefore = m.tickets
        XCTAssertFalse(ticketsBefore.isEmpty)
        let readBefore = m.readState
        let d3 = ms(ContinuousClock().measure {
            m.markRead(.topic(workspace: "ws_perf3", ticket: "t_ws_perf3_3")); _ = m.tickets; _ = m.workspaceSummaries
        })
        print(String(format: "PERF many_d3_read_mark_tickets_and_summaries %.2f (read state changed: %@)", d3, m.readState != readBefore ? "yes" : "no"))
        ticketsBefore.withUnsafeBufferPointer { old in
            m.tickets.withUnsafeBufferPointer { new in XCTAssertEqual(old.baseAddress, new.baseAddress, "tickets reused, not rebuilt") }
        }
        XCTAssertLessThanOrEqual(m.lastSummaryBuilds, 1)
        XCTAssertEqual(m.workspaceSummaries, ConversationBuilder.summaries(m.conversationInputs, read: m.readState))

        // e) one new message on a poll of 100: the merge, then what the list reads again
        let box = currentBox!
        var merge = Double.infinity, reads = Double.infinity
        for n in 0..<3 {
            box.items.insert(PhoneMessage(message: TextMessage(id: "m_many\(n)", from: "ws_perf0", to: "ph_perf01", type: "text", createdAt: iso(50_000 + n),
                                                               ticket: "t_ws_perf0_0", body: TextBody(text: "New \(n)")), workspaceName: "Perf workspace 0"), at: 0)
            let t0 = ContinuousClock.now
            await m.reloadMessages()
            let t1 = ContinuousClock.now
            chatsListBody(m)
            merge = min(merge, ms(t1 - t0)); reads = min(reads, ms(ContinuousClock.now - t1))
        }
        XCTAssertEqual(m.lastSummaryBuilds, 1, "one new message: one workspace rebuilt")
        XCTAssertEqual(m.workspaceSummaries, ConversationBuilder.summaries(m.conversationInputs, read: m.readState),
                       "the reused rows equal a full rebuild")
        print(String(format: "PERF many_e_poll_merge %.2f", merge))
        print(String(format: "PERF many_e_reads_after_new_message %.2f", reads))
        let tq = ContinuousClock.now
        await m.refresh(retry: false, quiet: true)
        print(String(format: "PERF many_e3_quiet_refresh %.2f", ms(ContinuousClock.now - tq)))

        // f) the answer path with 20 ms per request (a phone network): from the end of the undo window to "Sent",
        // and with the check in the back that used to run before "Sent" showed.
        StubProtocol.latency = 0.02
        let q = try XCTUnwrap(m.questions.first)
        let t0 = ContinuousClock.now
        await m.answer(q, with: "A")
        print(String(format: "PERF many_f_answer_until_sent %.2f", ms(ContinuousClock.now - t0)))
        XCTAssertEqual(m.answers[q.id], "A", "the relay's receipt marks it answered")
        XCTAssertEqual(m.answerStatus(q), .sent)
        await m.reconcileTask?.value
        print(String(format: "PERF many_f2_answer_plus_background_check %.2f", ms(ContinuousClock.now - t0)))
    }
}
