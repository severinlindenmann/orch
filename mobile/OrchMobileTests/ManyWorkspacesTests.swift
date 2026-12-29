import XCTest
@testable import OrchMobile

/// ORCH-3276: with 7 workspaces and all their tickets on one phone the app froze and was killed. The workspace list built
/// every topic by scanning every message again; the live feed copied and compared its whole state for each item. These
/// tests load that much data and check the lists stay quick and still put every message in the right chat.
@MainActor
final class ManyWorkspacesTests: XCTestCase {
    private static let workspaceCount = 7, ticketsPerWorkspace = 120, messageCount = 6000, questionCount = 70

    private func iso(_ n: Int) -> String {
        ISO8601DateFormatter().string(from: Date(timeIntervalSince1970: 1_790_000_000 + Double(n) * 60))
    }

    /// 7 workspaces, 840 tickets, 6000 messages (ticket talk, General talk, phone texts, receipts with a day), 70 questions.
    private func inputs() -> ConversationInputs {
        let ws = (0..<Self.workspaceCount).map {
            Workspace(id: "ws_many\($0)", name: "Workspace \($0)", description: nil, tags: [], online: true, lastSeen: iso(0), openQuestions: 0)
        }
        var updates: [TicketUpdate] = []
        for (wi, w) in ws.enumerated() {
            for t in 0..<Self.ticketsPerWorkspace {
                updates.append(TicketUpdate(id: "u_\(wi)_\(t)", workspace: w.id, workspaceName: w.name, ticket: "t_\(wi)_\(t)", kind: t % 7 == 0 ? "result" : "working",
                                            title: "Ticket \(t) of \(w.name)", text: "Working on it", replyTo: nil, at: iso(t), key: "MW\(wi)-\(t)"))
            }
        }
        var msgs: [PhoneMessage] = []
        for n in 0..<Self.messageCount {
            let wi = n % ws.count, w = ws[wi]
            let fromPhone = n % 5 == 0
            let general = n % 11 == 0
            let ticket: String? = general ? nil : "t_\(wi)_\((n / ws.count) % Self.ticketsPerWorkspace)"
            var body = TextBody(text: "Message \(n) about the quarterly numbers", clientId: fromPhone ? "c\(n)" : nil)
            if general { body.general = true }
            msgs.append(PhoneMessage(message: TextMessage(id: "m_many\(n)", from: fromPhone ? "ph_many01" : w.id, to: fromPhone ? w.id : "ph_many01",
                                                          type: "text", createdAt: iso(n), ticket: ticket, body: body),
                                     workspaceName: w.name, deliveredAt: fromPhone ? iso(n) : nil, clientId: fromPhone ? "c\(n)" : nil))
        }
        let qs = (0..<Self.questionCount).map { i -> Question in
            let wi = i % ws.count, w = ws[wi]
            return Question(message: QuestionMessage(schema: "orch.msg/1", id: "m_manyq\(i)", from: w.id, to: "phones", type: "question",
                                                     createdAt: iso(Self.messageCount + i), ticket: i % 3 == 0 ? nil : "t_\(wi)_\(i)",
                                                     body: QuestionBody(questionId: "q\(i)", title: "Question \(i)", text: "Which one?",
                                                                        options: ["A", "B"], recommended: "A"), key: "MW\(wi)-\(i)"),
                            workspaceName: w.name)
        }
        let tickets = TicketBuilder.build(updates: updates, questions: qs, answers: [:])
        return ConversationInputs(workspaces: ws, messages: msgs.sorted { $0.message.createdAt > $1.message.createdAt }, tickets: tickets, questions: qs)
    }

    /// The whole workspace list (every General and every topic) from that much data: well under a second on a phone;
    /// the bound is wide because CI machines vary. Before ORCH-3276 this took tens of seconds.
    func testWorkspaceListWithSevenWorkspacesStaysQuick() {
        let d = inputs()
        XCTAssertGreaterThanOrEqual(d.tickets.count, Self.workspaceCount * Self.ticketsPerWorkspace)
        var summaries: [WorkspaceSummary] = []
        let t = ContinuousClock().measure { summaries = ConversationBuilder.summaries(d, read: ReadState(seen: [:])) }
        let ms = Double(t.components.seconds) * 1000 + Double(t.components.attoseconds) / 1e15
        print(String(format: "PERF many_workspaces_list %.2f", ms))
        XCTAssertEqual(summaries.count, Self.workspaceCount)
        XCTAssertEqual(summaries.map(\.topics.count).reduce(0, +), Self.workspaceCount * Self.ticketsPerWorkspace)
        XCTAssertLessThan(ms, 5000, "the list of 7 workspaces with 840 tickets builds in seconds at most")
    }

    /// Sorting the inputs into conversations once gives each chat exactly the messages and questions it had when every
    /// chat scanned all of them (the rule before ORCH-3276, written out here as the reference).
    func testEveryMessageLandsInTheSameChatAsBefore() {
        let d = inputs()
        let ix = ConversationBuilder.index(d)
        let p = ConversationBuilder.prepare(d)
        var ids: [ConversationID] = []
        for w in d.workspaces {
            ids.append(.general(workspace: w.id))
            ids += d.tickets.filter { $0.workspace == w.id }.compactMap { $0.ticket }.map { .topic(workspace: w.id, ticket: $0) }
        }
        for (n, id) in ids.enumerated() {
            var want = Set<String>()
            for pm in d.messages where pm.workspaceId == id.workspace && !pm.message.body.isSilentResult {
                if ConversationBuilder.conversation(of: pm, ix, d) == id { want.insert(pm.id) }
                else if case .topic(_, let t) = id, pm.fromPhone, pm.message.ticket == nil, ix.ticketOfPhoneText[pm.id] == t { want.insert(pm.id) }
            }
            for q in d.questions where !q.isReview && q.message.from == id.workspace {
                let qid: ConversationID = q.message.ticket.map { .topic(workspace: id.workspace, ticket: $0) } ?? .general(workspace: id.workspace)
                if qid == id { want.insert(q.id) }
            }
            let items = ConversationBuilder.items(id, d, p)
            let got = Set(items.map(\.id))
            XCTAssertTrue(got.isSubset(of: want), "\(id): nothing from another chat")
            XCTAssertEqual(want.subtracting(got), [], "\(id): nothing missing")
            if n % 50 == 0 { XCTAssertEqual(items, ConversationBuilder.items(id, d), "the prepared and the plain call agree") }
        }
    }

    /// A General phone text gets the day of its latest receipt, without a scan of every message per bubble.
    func testGeneralBubbleTakesTheDayOfItsLatestReceipt() {
        let w = Workspace(id: "ws_day0001", name: "Day", description: nil, tags: [], online: true, lastSeen: iso(0), openQuestions: 0)
        var phoneBody = TextBody(text: "Plan my day", clientId: "c_day1"); phoneBody.general = true
        let phone = PhoneMessage(message: TextMessage(id: "m_dayphone", from: "ph_many01", to: w.id, type: "text", createdAt: iso(1), ticket: nil, body: phoneBody),
                                 workspaceName: w.name, deliveredAt: iso(1), clientId: "c_day1")
        func receipt(_ id: String, _ n: Int, day: String) -> PhoneMessage {
            var b = TextBody(text: "On it"); b.update = TextUpdate(kind: "working"); b.day = day
            return PhoneMessage(message: TextMessage(id: id, from: w.id, to: "ph_many01", type: "text", createdAt: iso(n), ticket: nil, body: b, replyTo: "m_dayphone"),
                                workspaceName: w.name)
        }
        let d = ConversationInputs(workspaces: [w], messages: [receipt("m_r2", 3, day: "2026-12-07"), receipt("m_r1", 2, day: "2026-12-06"), phone])
        let item = ConversationBuilder.items(.general(workspace: w.id), d).first { $0.id == "m_dayphone" }
        XCTAssertEqual(item?.day, "2026-12-07")
    }

    /// A burst of live feed items is shown together: one fold, one cursor, one redraw.
    func testLiveFeedItemsAreAppliedTogether() {
        let m = AppModel(useMock: true)
        m.liveBatchDelay = .seconds(60)
        let before = m.contentRevision, notes0 = m.v2.notes.count
        for i in 0..<30 {
            let b: [String: JSONValue] = ["schema": .string(V2.schema), "created_at": .string(iso(i)), "id": .string(String(format: "m_live%012d", i)),
                                          "from": .string(MockRelay.pilatus), "to": .string("person"), "kind": .string("message"),
                                          "subtype": .string("update"), "summary": .string("Update \(i)")]
            m.queueLive(PhoneItem(message: .object(b), cursor: "cur\(i)"))
        }
        XCTAssertEqual(m.contentRevision, before, "nothing redraws while the burst comes in")
        m.flushLive()
        XCTAssertEqual(m.v2.notes.count, notes0 + 30)
        XCTAssertEqual(m.feedCursor, "cur29")
        XCTAssertEqual(m.contentRevision, before + 1, "the whole burst is one change")
        m.flushLive()
        XCTAssertEqual(m.contentRevision, before + 1, "nothing waiting: nothing changes")
    }

    /// Live items that come while a pull runs wait for its end; those the pull already had are not applied again and
    /// do not move the cursor back.
    func testLiveItemsWaitForAPullAndSkipWhatItHad() {
        let m = AppModel(useMock: true)
        m.liveBatchDelay = .seconds(60)
        func note(_ i: Int) -> PhoneItem {
            PhoneItem(message: .object(["schema": .string(V2.schema), "created_at": .string(iso(i)), "id": .string(String(format: "m_pull%012d", i)),
                                        "from": .string(MockRelay.pilatus), "to": .string("person"), "kind": .string("message"),
                                        "subtype": .string("update"), "summary": .string("Update \(i)")]), cursor: "pc\(i)")
        }
        m.feedCursor = "pulled_to_here"
        m.feedPulling = true
        m.queueLive(note(1)); m.queueLive(note(2))
        m.flushLive()
        XCTAssertEqual(m.livePending.count, 2, "they wait while the pull runs")
        m.feedPulling = false
        m.flushLive(skipping: [String(format: "m_pull%012d", 1), String(format: "m_pull%012d", 2)])
        XCTAssertEqual(m.feedCursor, "pulled_to_here", "the pull had them: the cursor stays")
        XCTAssertTrue(m.livePending.isEmpty)
        m.queueLive(note(3))
        m.flushLive()
        XCTAssertEqual(m.feedCursor, "pc3", "a newer one moves it on")
    }
}
