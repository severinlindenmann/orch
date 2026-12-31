import CryptoKit
import SwiftUI
import XCTest
@testable import OrchMobile

/// CryptoKit's Ed25519 private key type (its name is spelled once, here).
private typealias WorkspaceKeyPair = Curve25519.Signing.PrivateKey

/// ORCH-4234 (step 0 of the smoothness plan): counted work on realistic data with real envelopes. Each everyday moment (first
/// load, a quiet 10 s poll, one new message, a read mark, opening a 300-message chat, a poll while that chat is open)
/// prints one line "PERFWORK <moment> envelope_checks=.. cache_drops=.. derived_builds=.. markdown_parses=..
/// bubble_bodies=.. disk_reads=.. disk_writes=.. ms=..". Counts, not milliseconds, so the shared CI Mac does not make
/// them flaky. Every moment has a budget in `PerfBudgets` (step 4, ORCH-4240): a count over it fails the test. The
/// assertions also prove the fixture is real (every message passes its envelope check) and the counters see work.
@MainActor
final class PerfWorkTests: XCTestCase {
    private struct Page<T: Encodable>: Encodable { let items: [T]; let next: String? }

    private static let workspaceCount = 6
    /// Messages in the one big ticket chat, and spread over the other chats.
    private static let bigChat = 300, spread = 300, questionCount = 20
    private let phone = "ph_perfwork01"

    private var keys: [String: WorkspaceKeyPair] = [:]
    private var box: MessageBox?
    private var model: AppModel?
    private var window: UIWindow?
    private var stateDirs: [URL] = []
    private var lines: [String] = []
    private var workspaces: [Workspace] = []
    private var workspaceList: ListBox?

    /// One list answer of the stub relay the test can change (set on the main thread, read on the URL loading thread).
    private final class ListBox: @unchecked Sendable {
        private let lock = NSLock()
        private var kept: Data
        init(_ d: Data) { kept = d }
        var data: Data {
            get { lock.lock(); defer { lock.unlock() }; return kept }
            set { lock.lock(); kept = newValue; lock.unlock() }
        }
    }

    override func tearDown() async throws {
        window?.isHidden = true; window = nil
        model?.trust.clear(); model = nil
        Keychain.delete(); StubProtocol.handler = nil; StubProtocol.latency = 0
        for d in stateDirs { try? FileManager.default.removeItem(at: d) }
        stateDirs = []
        UserDefaults.standard.removeObject(forKey: AppModel.signedOnlyKey)
    }

    // MARK: fixture

    private func wsId(_ i: Int) -> String { "ws_perfwork0\(i)" }

    /// Real text: some plain lines, some helper answers with a list, bold, code and a link (what the markdown parser sees).
    private func text(_ n: Int) -> String {
        switch n % 4 {
        case 0: return "Message \(n) about the quarterly numbers and the board deck"
        case 1: return "Done with step \(n):\n\n- **tests** pass on CI\n- the `relay` change is in\n- see https://example.com/pr/\(n)\n\nNext: the review."
        case 2: return "Short answer \(n)"
        default: return "## Summary \(n)\n\n1. Read the plan\n2. Fixed the *flicker*\n\n> Owner asked for this on Monday"
        }
    }

    private func sealedMessage(_ n: Int, workspace: Int, ticket: String, minutesAgo: Int, words: String? = nil) throws -> PhoneMessage {
        let ws = wsId(workspace), words = words ?? text(n)
        let created = MessageSigner.nowMs() - Int64(minutesAgo) * 60_000
        let d = MessageSigner.Draft(from: ws, to: "phones", createdMs: created, body: ["text": words], ticket: ticket)
        let e = try MessageSigner.envelope(d, key: keys[ws]!)
        let outer: [String: Any] = ["message": ["id": d.id, "from": ws, "to": "phones", "type": "text",
                                                "created_at": SignedCheck.iso(created), "ticket": ticket, "key": "PW-\(n % 90)",
                                                "body": ["text": words], "envelope": e],
                                    "workspace_name": "Perf workspace \(workspace)"]
        return try JSONCoding.decoder.decode(PhoneMessage.self, from: JSONSerialization.data(withJSONObject: outer))
    }

    private func sealedQuestion(_ i: Int) throws -> Question {
        let ws = wsId(i % Self.workspaceCount)
        let body: [String: Any] = ["question_id": "q\(i)", "text": "Ship part \(i)?", "options": ["yes", "no"], "recommended": "yes"]
        let d = MessageSigner.Draft(from: ws, to: "phones", type: "question", body: body, ticket: "t_pwork\(i % Self.workspaceCount)x\(i % 5)")
        let e = try MessageSigner.envelope(d, key: keys[ws]!)
        let outer: [String: Any] = ["message": ["schema": "orch.msg/1", "id": d.id, "from": ws, "to": "phones", "type": "question",
                                                "created_at": SignedCheck.iso(d.createdMs), "ticket": d.ticket!, "body": body,
                                                "key": "PW-\(i)", "envelope": e],
                                    "workspace_name": "Perf workspace \(i % Self.workspaceCount)"]
        return try JSONCoding.decoder.decode(Question.self, from: JSONSerialization.data(withJSONObject: outer))
    }

    private var bigTicket: String { "t_pworkbig0" }

    /// Six workspaces, each with its own key, all accepted on this phone; 600 messages with envelopes (300 in one ticket
    /// chat) and 20 such questions behind a stub relay that pages like the real one.
    private func loadedModel(total: Int = PerfWorkTests.bigChat + PerfWorkTests.spread) async throws -> AppModel {
        let c = Credentials(relay: URL(string: "https://relay.test")!, phoneId: phone, token: "orn_perfwork", phoneName: "Test")
        Keychain.save(c)
        var workspaces: [Workspace] = []
        for i in 0..<Self.workspaceCount {
            let k = WorkspaceKeyPair(), raw = [UInt8](k.publicKey.rawRepresentation)
            keys[wsId(i)] = k
            workspaces.append(Workspace(id: wsId(i), name: "Perf workspace \(i)", description: nil, tags: [], online: true,
                                        lastSeen: SignedCheck.iso(MessageSigner.nowMs()), openQuestions: 3,
                                        signingKey: WorkspaceKey(alg: "ed25519", publicKey: MessageSignature.b64urlEncode(raw),
                                                                 keyId: MessageSignature.keyId(raw))))
        }
        var msgs: [PhoneMessage] = []
        for n in 0..<total {
            if n % 2 == 0, n / 2 < Self.bigChat {
                msgs.append(try sealedMessage(n, workspace: 0, ticket: bigTicket, minutesAgo: total - n))
            } else {
                let w = n % Self.workspaceCount
                msgs.append(try sealedMessage(n, workspace: w, ticket: "t_pwork\(w)x\(n % 5)", minutesAgo: total - n))
            }
        }
        let qs = try (0..<Self.questionCount).map(sealedQuestion)
        let enc = JSONCoding.encoder
        let lists = ListBox(try enc.encode(Page(items: workspaces, next: nil)))
        workspaceList = lists
        self.workspaces = workspaces
        let qJSON = try enc.encode(Page(items: qs, next: nil))
        let emptyJSON = Data(#"{"items":[]}"#.utf8)
        let b = MessageBox(msgs.sorted { $0.message.createdAt > $1.message.createdAt })
        box = b
        StubProtocol.handler = { req in
            switch req.url?.path {
            case "/v1/phone/workspaces": return (200, lists.data)
            case "/v1/phone/questions": return (200, qJSON)
            case "/v1/phone/messages": return (200, b.page(for: req))
            case "/v1/phone/settings": return (200, try! enc.encode(PhoneSettings()))
            case "/v1/phone/send": return (200, Data(#"{"id":"msg_perfworksent1"}"#.utf8))
            default: return (200, emptyJSON)
            }
        }
        let dir = FileManager.default.temporaryDirectory.appendingPathComponent("perfwork-\(UUID().uuidString)")
        stateDirs.append(dir)
        try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
        let m = AppModel(useMock: false, session: StubProtocol.session(), outboxDirectory: dir,
                         speechCache: dir.appendingPathComponent("sp"), systemAudioControls: false)
        model = m
        // Accepted before the first load, as on a phone in daily use ("Accepted workspaces only" stays on).
        for w in workspaces { XCTAssertTrue(m.trust.accept(w.id, key: w.signingKey!.publicKey, name: w.name)) }
        m.pageSize = 100   // the app's poll page
        return m
    }

    /// The relay's message list; the test adds to it on the main thread while the URL loading thread reads it.
    private final class MessageBox: @unchecked Sendable {
        private let lock = NSLock()
        private var all: [PhoneMessage]
        init(_ i: [PhoneMessage]) { all = i }
        func insert(_ m: PhoneMessage) { lock.lock(); all.insert(m, at: 0); lock.unlock() }
        /// Runs on the URL loading thread: no closure of the main-actor test may run here (Swift 6 traps).
        func page(for req: URLRequest) -> Data {
            lock.lock(); let items = all; lock.unlock()
            let query = req.url.flatMap { URLComponents(url: $0, resolvingAgainstBaseURL: false) }?.queryItems ?? []
            var limit: Int?, after: Int?
            for q in query {
                if q.name == "limit" { limit = q.value.flatMap(Int.init) }
                if q.name == "after", let v = q.value, v.hasPrefix("c") { after = Int(v.dropFirst()) }
            }
            let start = after ?? 0
            guard let limit, start + limit < items.count else {
                return try! JSONCoding.encoder.encode(Page(items: Array(items.dropFirst(start)), next: nil))
            }
            return try! JSONCoding.encoder.encode(Page(items: Array(items[start..<start + limit]), next: "c\(start + limit)"))
        }
    }

    // MARK: counting

    /// Runs one moment with fresh counters and prints its counted work.
    @discardableResult
    private func work(_ name: String, _ body: () async throws -> Void) async rethrows -> [String: Int] {
        PerfCount.reset()
        let t0 = ContinuousClock.now, cpu0 = mainThreadCPU()
        try await body()
        let d = ContinuousClock.now - t0, cpu = mainThreadCPU() - cpu0
        let ms = Double(d.components.seconds) * 1000 + Double(d.components.attoseconds) / 1e15
        let c = PerfCount.snapshot()
        let parts = PerfCount.Kind.allCases.map { "\($0.rawValue)=\(c[$0.rawValue] ?? 0)" }.joined(separator: " ")
        let line = "PERFWORK \(name) \(parts) main_cpu_ms=\(Int(cpu.rounded())) ms=\(Int(ms.rounded()))"
        print(line)
        lines.append(line)
        for over in PerfBudgets.broken(name, c) { XCTFail("PERFWORK budget broken: " + over) }
        return c
    }

    /// CPU time the main thread has used so far, in ms: waiting is not in it, so it says how long a moment keeps the thread
    /// that draws the frames busy. Called on the main thread (this class is on the main actor).
    private func mainThreadCPU() -> Double {
        var t = timespec()
        clock_gettime(CLOCK_THREAD_CPUTIME_ID, &t)
        return Double(t.tv_sec) * 1000 + Double(t.tv_nsec) / 1e6
    }

    /// Lets SwiftUI draw what changed (the main run loop turns while the test waits).
    private func settle() async throws {
        window?.layoutIfNeeded()
        try await Task.sleep(for: .milliseconds(400))
        window?.layoutIfNeeded()
    }

    /// Waits (at most 5 s, for a busy CI Mac) until the chat drew its first bubbles.
    private func drawn() async throws {
        for _ in 0..<50 where PerfCount.value(.bubbleBody) == 0 { try await Task.sleep(for: .milliseconds(100)) }
        try await settle()
    }

    private func newMessage(_ n: Int) throws -> PhoneMessage {
        try sealedMessage(10_000 + n, workspace: 0, ticket: bigTicket, minutesAgo: 0)
    }

    // MARK: the moments

    func testCountedWorkOfEverydayMoments() async throws {
        let m = try await loadedModel()

        let first = try await work("a_first_load") { await m.refresh(retry: false) }
        XCTAssertEqual(m.messages.count, m.pageSize, "the newest page (the app polls 100): every message passed its envelope check and is shown")
        XCTAssertEqual(m.questions.count, Self.questionCount, "every question passed its envelope check")
        XCTAssertGreaterThanOrEqual(first["envelope_checks"] ?? 0, m.pageSize + Self.questionCount,
                                    "the counter sees the real envelope checks of the first load")
        _ = m.workspaceSummaries

        // The 10 s poll when nothing is new (the most common moment of all).
        let quiet = try await work("b_quiet_poll") { await m.refresh(retry: false, quiet: true); _ = m.workspaceSummaries }
        // ORCH-4235 (step 1a): each signature is checked once; a quiet poll checks none and touches no disk on the main thread
        XCTAssertEqual(quiet["envelope_checks"], 0, "a quiet poll checks no signature again")
        XCTAssertEqual(quiet["main_thread_disk"], 0, "a quiet poll does no disk work on the main thread")

        // One new message arrives on the next poll.
        box!.insert(try newMessage(1))
        let one = try await work("c_one_new_message") { await m.refresh(retry: false, quiet: true); _ = m.workspaceSummaries }
        XCTAssertEqual(m.messages.count, m.pageSize + 1)
        XCTAssertEqual(one["envelope_checks"], 1, "only the new message is checked")

        // A read mark in another chat.
        try await work("d_read_mark") { m.markRead(.topic(workspace: wsId(1), ticket: "t_pwork1x1")); _ = m.workspaceSummaries }

        // Opening the 300-message chat: the list is built and the visible bubbles drawn.
        let chat = ConversationID.topic(workspace: wsId(0), ticket: bigTicket)
        let opened = try await work("e_open_300_message_chat") {
            let w = UIWindow(frame: CGRect(x: 0, y: 0, width: 390, height: 844))
            w.rootViewController = UIHostingController(rootView: NavigationStack { ConversationView(id: chat) }
                .environment(m).environment(HiddenQuestions()))
            w.makeKeyAndVisible()
            window = w
            try await drawn()
        }
        XCTAssertGreaterThan(opened["bubble_bodies"] ?? 0, 0, "the open chat drew its bubbles (body runs are counted)")

        // While that chat is open: a quiet poll, one new message, a read mark elsewhere.
        let quietOpen = try await work("f_quiet_poll_chat_open") { await m.refresh(retry: false, quiet: true); try await settle() }
        XCTAssertEqual(quietOpen["envelope_checks"], 0, "a quiet poll with a chat open checks no signature again")
        XCTAssertEqual(quietOpen["main_thread_disk"], 0, "and does no disk work on the main thread")
        box!.insert(try newMessage(2))
        try await work("g_new_message_chat_open") { await m.refresh(retry: false, quiet: true); try await settle() }
        try await work("h_read_mark_elsewhere_chat_open") {
            m.markRead(.topic(workspace: wsId(2), ticket: "t_pwork2x2")); try await settle()
        }
        // Nothing changes at all: what one idle second with the chat open costs.
        try await work("i_idle_chat_open") { try await settle() }

        // ORCH-4235: a cold start from the saved lists shows the checked rows at once, without checking them again.
        window?.isHidden = true; window = nil
        m.persistSnapshotNow()
        let dir = try XCTUnwrap(stateDirs.last)
        LocalSnapshotStore.flush(at: LocalSnapshotStore.url(besideOutbox: dir))
        let restart = try await work("j_cold_start_from_snapshot") {
            let again = AppModel(useMock: false, session: StubProtocol.session(), outboxDirectory: dir,
                                 speechCache: dir.appendingPathComponent("sp"), systemAudioControls: false)
            await again.restored()
            XCTAssertEqual(again.messages.count, m.messages.count, "every kept message is shown at once")
            XCTAssertEqual(again.questions.count, Self.questionCount, "every kept question is shown at once")
        }
        XCTAssertEqual(restart["envelope_checks"], 0, "a cold start checks no saved row again")

        let report = (["PERFWORK report (ORCH-4234): counted work per moment, \(Self.bigChat + Self.spread) messages with envelopes, "
                       + "\(Self.questionCount) questions, \(Self.workspaceCount) accepted workspaces"] + lines).joined(separator: "\n")
        let a = XCTAttachment(string: report)
        a.name = "perf-work-report"; a.lifetime = .keepAlways
        add(a)
    }

    // MARK: ORCH-5789: 3,300 tickets, as the owner's phone had on 24 Dec 2026

    /// What an older app kept: 100 open tickets and 3,200 finished ones over the last 40 days, one in five with its full
    /// page (it was opened), each with one note.
    private func foldOf3300() throws -> V2Fold {
        let ws = wsId(0), now = Date()
        func add(_ o: [String: Any], to f: inout V2Fold) throws {
            let raw = try JSONDecoder().decode(JSONValue.self, from: JSONSerialization.data(withJSONObject: o))
            f.apply(try XCTUnwrap(V2Message(PhoneItem(message: raw, workspaceName: "Perf workspace 0"))))
        }
        var fold = V2Fold()
        for n in 0..<3300 {
            let open = n < 100, t = "t_feed\(n)", at = SharedISO.iso.string(from: now.addingTimeInterval(-Double(n) / 3300 * 40 * 86_400))
            var view: [String: Any] = ["title": "Ticket \(n) with a title of a usual length", "status": open ? "ready" : "done", "running": false]
            if n % 5 != 0 { view["light"] = true } else {
                view["summary"] = String(repeating: "What was done and what is next. ", count: 6)
                view["checklist"] = (0..<6).map { ["text": "Step \($0) of the work on this ticket", "done": true] }
                view["history_tail"] = (0..<10).map { ["id": "m_h\(n)x\($0)", "at": at, "who": "Claude", "role": "agent", "chat": true, "text": text($0)] }
            }
            let base: [String: Any] = ["schema": "orch.msg/2", "from": ws, "to": "person", "chat": V2.chatId(workspace: ws, ticket: t),
                                       "created_at": at, "ticket": ["id": t, "key": "PW-\(n)", "owner": ws]]
            try add(base.merging(["id": "m_p\(n)", "kind": "state", "subtype": "ticket",
                                  "state": ["ticket_view": view, "rev": 1, "at": at]]) { $1 }, to: &fold)
            try add(base.merging(["id": "m_n\(n)", "kind": "message", "subtype": "update", "summary": text(n),
                                  "body": ["update": ["kind": open ? "note" : "result", "title": "Done"]]]) { $1 }, to: &fold)
        }
        return fold
    }

    private func mainCPU() -> Double {
        var t = timespec(); clock_gettime(CLOCK_THREAD_CPUTIME_ID, &t)
        return Double(t.tv_sec) * 1000 + Double(t.tv_nsec) / 1e6
    }
    private func mainMsNow(_ name: String, since c0: Double) -> Double {
        let ms = mainCPU() - c0
        print("PERF3300 \(name) main_cpu_ms=\(Int(ms.rounded()))")
        return ms
    }

    /// CPU time of the main thread for one moment, in ms (waiting is not in it).
    private func mainMs(_ name: String, _ body: () async throws -> Void) async rethrows -> Double {
        let c0 = mainCPU(), t0 = ContinuousClock.now
        try await body()
        let ms = mainCPU() - c0, d = ContinuousClock.now - t0
        print("PERF3300 \(name) main_cpu_ms=\(Int(ms.rounded())) wall_ms=\(Int(d / .milliseconds(1)))")
        return ms
    }

    /// The start, the first list and one new message with 3,300 tickets kept by an older app.
    func testStartAndOneMessageWith3300Tickets() async throws {
        let m = try await loadedModel()
        await m.refresh(retry: false)
        m.setV2(try foldOf3300()); m.feedCursor = "c1"
        m.persistSnapshotNow()
        let dir = try XCTUnwrap(stateDirs.last), url = LocalSnapshotStore.url(besideOutbox: dir)
        LocalSnapshotStore.flush(at: url)
        print("PERF3300 file_kb=\(((try? Data(contentsOf: url))?.count ?? 0) / 1024)")

        // The start now waits for a read off the main thread, and meanwhile the app that hosts the tests may still be drawing
        // its own first screens there: begin when the main thread is quiet, so only this start is measured.
        var idle = 0.0
        for _ in 0..<60 {
            idle = try await mainMs("idle_500_ms") { try await Task.sleep(for: .milliseconds(500)) }
            if idle < 10 { break }
        }
        XCTAssertLessThan(idle, 10, "the main thread never got quiet: the numbers below hold other work too")
        var kept: AppModel?
        let start = await mainMs("start") {
            let cpu0 = mainCPU()
            kept = AppModel(useMock: false, session: StubProtocol.session(), outboxDirectory: dir,
                            speechCache: dir.appendingPathComponent("sp"), systemAudioControls: false)
            _ = mainMsNow("start_before_the_first_picture", since: cpu0)
            await kept!.restored()
        }
        let again = try XCTUnwrap(kept)
        let first = await mainMs("first_list") { _ = again.workspaceSummaries }
        let at = V2.now()
        let plain = try JSONDecoder().decode(JSONValue.self, from: JSONSerialization.data(withJSONObject: [
            "schema": "orch.msg/2", "id": "m_live000000000001", "from": wsId(0), "to": "person", "chat": V2.chatId(workspace: wsId(0), ticket: "t_feed3"),
            "created_at": at, "kind": "message", "subtype": "update", "ticket": ["id": "t_feed3", "key": "PW-3", "owner": wsId(0)],
            "summary": "One new message", "body": ["update": ["kind": "note", "title": "Note"]]] as [String: Any]))
        let raw = try FeedSign.body(plain, key: XCTUnwrap(keys[wsId(0)]))   // its workspace is accepted: only signed words show (ORCH-5779)
        let one = await mainMs("one_message") {
            again.queueLive(PhoneItem(message: raw, workspaceName: "Perf workspace 0")); again.flushLive(); _ = again.workspaceSummaries
        }
        XCTAssertNotNil(again.v2.notes["m_live000000000001"])
        again.persistSnapshotNow(); LocalSnapshotStore.flush(at: url)
        print("PERF3300 tickets_kept=\(again.v2.tickets.count) lines=\(again.v2.old?.count ?? 0) file_kb=\(((try? Data(contentsOf: url))?.count ?? 0) / 1024)")
        // every start after that one reads the small file
        var later: AppModel?
        let next = await mainMs("next_start") {
            later = AppModel(useMock: false, session: StubProtocol.session(), outboxDirectory: dir,
                             speechCache: dir.appendingPathComponent("sp"), systemAudioControls: false)
            await later!.restored()
        }
        XCTAssertEqual(later?.v2.tickets.count, 200); XCTAssertEqual(later?.v2.old?.count, 3100)
        XCTAssertNotNil(later?.v2.notes["m_live000000000001"])
        XCTAssertLessThan(next, 400, "next start")
        XCTAssertEqual(again.v2.tickets.count, 200, "the 100 open tickets and the newest 100 finished ones")
        XCTAssertEqual(again.v2.old?.count, 3100, "a line of every other one, for search and open")
        // CPU time of the main thread, about three times what the CI Macs needed (numbers in the pull request)
        XCTAssertLessThan(start, 400, "start"); XCTAssertLessThan(first, 400, "first list"); XCTAssertLessThan(one, 400, "one message")
    }

    /// ORCH-4238: a ticket chat of 120 messages, which is drawn whole (ConversationRules.wholeListRows). What one new
    /// message, a poll where only a workspace's last contact moved, and sending a text cost while it is open.
    func testCountedWorkWhileALongChatIsOpen() async throws {
        let m = try await loadedModel(total: 240)
        m.pageSize = 240
        await m.refresh(retry: false)
        XCTAssertEqual(m.messages.count, 240)
        let chat = ConversationID.topic(workspace: wsId(0), ticket: bigTicket)
        XCTAssertEqual(m.conversationItems(chat).filter { $0.kind == .message }.count, 120)
        let opened = try await work("k_open_120_message_chat") {
            let w = UIWindow(frame: CGRect(x: 0, y: 0, width: 390, height: 844))
            w.rootViewController = UIHostingController(rootView: NavigationStack { ConversationView(id: chat) }
                .environment(m).environment(HiddenQuestions()))
            w.makeKeyAndVisible()
            window = w
            try await drawn()
        }
        XCTAssertGreaterThanOrEqual(opened["bubble_bodies"] ?? 0, 120, "the whole chat is drawn")

        try moveLastContact(by: 60_000)
        let moved = try await work("l_poll_last_contact_moved_120_open") { await m.refresh(retry: false, quiet: true); try await settle() }
        XCTAssertEqual(moved["bubble_bodies"], 0, "no message changed: no bubble is drawn again")
        XCTAssertEqual(moved["cache_drops"], 0, "a moved last contact empties no prepared data")
        XCTAssertEqual(m.lastSeen(of: wsId(0)), workspaces.first?.lastSeen, "the poll brought the new last contact")

        box!.insert(try newMessage(3))
        let arrived = try await work("m_new_message_120_open") { await m.refresh(retry: false, quiet: true); try await settle() }
        XCTAssertLessThanOrEqual(arrived["bubble_bodies"] ?? 0, 5, "one new message draws its own bubble, not the whole chat")
        XCTAssertEqual(m.conversationItems(chat).filter { $0.kind == .message }.count, 121)

        let sent = try await work("n_send_a_text_120_open") {
            _ = try await m.send(MessageDraft(text: "Thanks, please go on"), to: .topic(workspace: wsId(0), ticket: bigTicket))
            try await settle()
        }
        XCTAssertLessThanOrEqual(sent["bubble_bodies"] ?? 0, 10, "each step of a send draws the sent bubble, not the whole chat")
        XCTAssertEqual(m.conversationItems(chat).last?.text, "Thanks, please go on")

        // The same chat closed and opened again: nothing in it changed.
        window?.isHidden = true; window = nil
        let reopened = try await work("o_reopen_120_message_chat") { open(chat, m); try await drawn() }

        XCTAssertGreaterThanOrEqual(reopened["bubble_bodies"] ?? 0, 120, "the whole chat is drawn again")
        XCTAssertEqual(reopened["markdown_parses"], 0, "but no text is parsed a second time")

        // The once-a-minute read with the workspace list and the chat both read after it, as on the phone.
        _ = m.workspaceSummaries
        try moveLastContact(by: 120_000)
        let listed = try await work("p_last_contact_moved_list_and_chat_read") {
            await m.refresh(retry: false, quiet: true)
            _ = m.workspaceSummaries; _ = m.tickets; _ = m.conversationItems(chat)
            try await settle()
        }
        // The clock goes on by a minute and nothing else happens.
        let now = Date()
        m.clock = { now }
        _ = m.workspaceSummaries; _ = m.tickets; _ = m.conversationItems(chat); _ = m.archivedCount
        m.clock = { now.addingTimeInterval(61) }
        let minute = try await work("q_a_minute_passes_list_and_chat_read") {
            _ = m.workspaceSummaries; _ = m.tickets; _ = m.conversationItems(chat); _ = m.archivedCount
        }
        XCTAssertEqual(listed["cache_drops"], 0, "a moved last contact empties no prepared data")
        XCTAssertEqual(minute["cache_drops"], 0, "a passing minute empties no prepared data")
        XCTAssertLessThanOrEqual(minute["derived_builds"] ?? 9, 2, "only who is online and what archives itself is looked at again")

        let a = XCTAttachment(string: lines.joined(separator: "\n"))
        a.name = "perf-work-long-chat"; a.lifetime = .keepAlways
        add(a)
    }

    /// ORCH-4238: twenty longer helper texts (a list, bold words, an address, a ticket key), opened, then opened again.
    func testCountedWorkOfLongHelperTexts() async throws {
        let m = try await loadedModel(total: 0)
        let ticket = "t_pworklong0"
        for n in 0..<20 {
            box!.insert(try sealedMessage(20_000 + n, workspace: 0, ticket: ticket, minutesAgo: 20 - n, words: """
            Part \(n) is **ready** for you:
            - The totals of file \(n) are checked
            - The report is at https://example.com/report/\(n)
            - See ORCH-\(100 + n)
            """))
        }
        await m.refresh(retry: false)
        let chat = ConversationID.topic(workspace: wsId(0), ticket: ticket)
        XCTAssertEqual(m.conversationItems(chat).filter { $0.kind == .message }.count, 20)
        let long = try await work("r_open_20_long_texts") { open(chat, m); try await drawn() }
        window?.isHidden = true; window = nil
        let again = try await work("s_reopen_20_long_texts") { open(chat, m); try await drawn() }
        XCTAssertGreaterThan(long["markdown_parses"] ?? 0, 0)
        XCTAssertEqual(again["markdown_parses"], 0, "each text is parsed once and kept")
    }

    /// ORCH-4238: a read mark or a new message redraws only what it changed, with a chat or the Chats list on screen.
    func testCountedRedrawsOfAReadMarkAndANewMessage() async throws {
        let m = try await loadedModel(total: 240)
        m.pageSize = 240
        await m.refresh(retry: false)
        let chat = ConversationID.topic(workspace: wsId(0), ticket: bigTicket)
        _ = m.workspaceSummaries

        open(chat, m); try await drawn()
        let elsewhere = try await work("t_read_mark_elsewhere_chat_open") {
            m.markRead(.topic(workspace: wsId(1), ticket: "t_pwork1x1")); try await settle()
        }
        // The first chat after a start: in the first list SwiftUI did not ask the rows' own == (Steady.swift).
        box!.insert(try newMessage(5))
        let inChat = try await work("w_new_message_first_chat_open") { await m.refresh(retry: false, quiet: true); try await settle() }
        window?.isHidden = true; window = nil

        let w = UIWindow(frame: CGRect(x: 0, y: 0, width: 390, height: 844))
        w.rootViewController = UIHostingController(rootView: ChatsListView().environment(m).environment(HiddenQuestions()))
        w.makeKeyAndVisible(); window = w
        for _ in 0..<50 where PerfCount.value(.listRow) == 0 { try await Task.sleep(for: .milliseconds(100)) }
        // The first list of a fresh app is drawn in more than one go: count only once a whole second drew no row.
        var rows = -1
        for _ in 0..<10 where rows != PerfCount.value(.listRow) { rows = PerfCount.value(.listRow); try await Task.sleep(for: .seconds(1)) }
        let listRead = try await work("u_read_mark_list_open") {
            m.markRead(.topic(workspace: wsId(3), ticket: "t_pwork3x3")); try await settle()
        }
        // A chat with a ticket (its question made one): the list shows only those, the big chat above has none.
        let words = "The new line of the first workspace"
        box!.insert(try sealedMessage(10_004, workspace: 0, ticket: "t_pwork0x0", minutesAgo: 0, words: words))
        let listNew = try await work("v_new_message_list_open") { await m.refresh(retry: false, quiet: true); try await settle() }
        let shown = try XCTUnwrap(m.workspaceSummaries.first { $0.id == wsId(0) })
        XCTAssertEqual(WorkspacesListRules.preview(shown).text, words, "the row has something new to show")

        XCTAssertEqual(elsewhere["chat_bodies"], 0, "a read mark in another chat does not redraw the open one")
        XCTAssertEqual(elsewhere["bubble_bodies"], 0)
        XCTAssertEqual(inChat["bubble_bodies"], 1, "a new message draws its own bubble only")
        XCTAssertLessThanOrEqual(listRead["list_rows"] ?? 99, 1, "a read mark redraws its own row only")
        XCTAssertLessThanOrEqual(listNew["list_rows"] ?? 99, 1, "a new message redraws its own row only")
        XCTAssertGreaterThan(listNew["list_rows"] ?? 0, 0, "and that row is drawn")

        let a = XCTAttachment(string: lines.joined(separator: "\n"))
        a.name = "perf-work-redraws"; a.lifetime = .keepAlways
        add(a)
    }

    private func open(_ chat: ConversationID, _ m: AppModel) {
        let w = UIWindow(frame: CGRect(x: 0, y: 0, width: 390, height: 844))
        w.rootViewController = UIHostingController(rootView: NavigationStack { ConversationView(id: chat) }
            .environment(m).environment(HiddenQuestions()))
        w.makeKeyAndVisible()
        window = w
    }

    /// The relay's list says every workspace was heard from later; nothing else in it changed.
    private func moveLastContact(by ms: Int64) throws {
        workspaces = workspaces.map {
            Workspace(id: $0.id, name: $0.name, description: nil, tags: [], online: true,
                      lastSeen: SignedCheck.iso(MessageSigner.nowMs() + ms), openQuestions: 3, signingKey: $0.signingKey)
        }
        workspaceList!.data = try JSONCoding.encoder.encode(Page(items: workspaces, next: nil))
    }

    /// ORCH-4238: what makes a bubble draw again: anything it shows, never the closures the chat makes new on every draw.
    func testABubbleIsDrawnAgainOnlyWhenWhatItShowsChanged() {
        func bubble(_ text: String = "Hello", receipt: Receipt? = .sent, quoted: String? = nil, wait: String? = nil,
                    readOnly: Bool = false, day: Date = .distantPast) -> MessageBubble {
            MessageBubble(item: ConvItem(id: "msg_1", at: "2026-12-24T10:00:00Z", side: .me, text: text, receipt: receipt),
                          conversationId: .topic(workspace: "ws_a", ticket: "t_1"), conversationLanguage: "en", workspaceName: "Marketing",
                          quotedText: quoted, onRetry: {}, onDiscard: {}, waitNote: wait, readOnly: readOnly, day: day)
        }
        XCTAssertTrue(bubble() == bubble(), "new closures alone draw nothing again")
        XCTAssertFalse(bubble() == bubble("Hello again"))
        XCTAssertFalse(bubble() == bubble(receipt: .delivered), "the ticks change")
        XCTAssertFalse(bubble() == bubble(quoted: "Earlier"))
        XCTAssertFalse(bubble() == bubble(wait: "Try again later"))
        XCTAssertFalse(bubble() == bubble(readOnly: true))
        XCTAssertFalse(bubble() == bubble(day: Date(timeIntervalSince1970: 1_790_000_000)), "14:05 becomes Yesterday")
    }

    // MARK: the budgets' own rules

    func testACountOverItsBudgetIsNamedAndSoIsAMomentWithoutOne() {
        let budgets: [String: PerfBudgets.Budget] = ["poll": [.derivedBuild: 2]]
        XCTAssertEqual(PerfBudgets.broken("poll", ["derived_builds": 2], budgets: budgets), [])
        XCTAssertEqual(PerfBudgets.broken("poll", ["derived_builds": 3, "envelope_checks": 1], budgets: budgets),
                       ["poll: envelope_checks is 1, the budget is 0", "poll: derived_builds is 3, the budget is 2"])
        XCTAssertEqual(PerfBudgets.broken("new_moment", [:], budgets: budgets).count, 1)
    }

    // MARK: the logger's own rules (no device needed)

    func testLateFramesAreSortedIntoHitchFreezeAndHang() {
        let f = 1.0 / 60
        XCTAssertNil(PerfLog.classify(gap: f, frame: f).late, "on time")
        XCTAssertNil(PerfLog.classify(gap: f * 1.4, frame: f).late, "a little late is still on time")
        XCTAssertEqual(PerfLog.classify(gap: f * 3, frame: f).late, .hitch)
        XCTAssertEqual(PerfLog.classify(gap: f * 3, frame: f).hitchMs, f * 2 * 1000, accuracy: 0.01, "the time beyond one frame")
        XCTAssertEqual(PerfLog.classify(gap: 0.15, frame: f).late, .freeze)
        XCTAssertEqual(PerfLog.classify(gap: 0.3, frame: 1.0 / 120).late, .hang)
        XCTAssertNil(PerfLog.classify(gap: 0.3, frame: 0).late, "no frame time: nothing to say")
    }

    func testTheScreenNameCarriesNoIds() {
        XCTAssertEqual(PerfLog.screenName(tab: .chats, route: .ticket(workspace: "ws_secret01", ticket: "t_secret")), "ticket chat")
        XCTAssertEqual(PerfLog.screenName(tab: .chats, route: nil), "chats")
        XCTAssertEqual(PerfLog.screenName(tab: .settings, route: .group(host: "ws_x", id: "g")), "settings")
    }

    func testALateFrameNamesTheMainThreadWorkThatRanBeforeIt() {
        let log = WorkLog()
        log.record("AppModel.checked", ms: 180, onMain: true, end: 100.0)
        log.record("Markdown.inline", ms: 2, onMain: true, end: 100.0)        // too small to name
        log.record("BlobDiskCache.write", ms: 40, onMain: false, end: 100.0)  // not on the main thread
        log.record("AppModel.load", ms: 30, onMain: true, end: 90.0)          // long before the frame
        XCTAssertEqual(log.mainWork(within: 0.3, now: 100.1), ["AppModel.checked 180ms"])
        let t = log.totals()
        XCTAssertEqual(t["Markdown.inline"]?.mainRuns, 1)
        XCTAssertEqual(t["BlobDiskCache.write"]?.mainRuns, 0)
        XCTAssertEqual(t["BlobDiskCache.write"]?.runs, 1)
    }

    func testTheReportHasEveryPartAndNoMessageText() throws {
        var s = PerfLog.Stored(build: "2.0.0 (1)", since: Date(timeIntervalSince1970: 1_790_000_000))
        s.screens["ticket chat"] = PerfLog.ScreenStats(activeSeconds: 10, frames: 600, hitchMs: 80, hitches: 3, freezes: 1, hangs: 0)
        s.worst = [PerfLog.Event(at: Date(timeIntervalSince1970: 1_790_000_100), ms: 140, late: .freeze, screen: "ticket chat",
                                 work: ["AppModel.checked 120ms"])]
        var w = WorkLog.Total(); w.runs = 4; w.mainRuns = 4; w.mainMs = 300; w.maxMs = 120
        let r = PerfLog.report(s, counts: ["envelope_checks": 700], work: ["AppModel.checked": w], device: "iPhone17,1", os: "27.1",
                               metrics: [], diagnostics: [], now: Date(timeIntervalSince1970: 1_790_000_200))
        for key in ["build", "device", "ios", "since", "screens", "worst_moments", "named_work", "counted_work",
                    "metrickit_metrics", "metrickit_diagnostics"] {
            XCTAssertNotNil(r[key], key)
        }
        let chat = try XCTUnwrap((r["screens"] as? [String: [String: Any]])?["ticket chat"])
        XCTAssertEqual(chat["hitch_ms_per_s"] as? Double, 8)
        XCTAssertEqual(chat["freezes_over_100ms"] as? Int, 1)
        XCTAssertTrue(JSONSerialization.isValidJSONObject(r))
    }
}
