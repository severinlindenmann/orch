import XCTest
@testable import OrchMobile

/// ORCH-6361: Needs you as one walk: accept there, on to the next, what is going on, why an answer is suggested.
@MainActor final class NeedsWalkTests: XCTestCase {
    private let ws = MockRelay.pilatus, t = MockRelay.reviewTicketId, qid = "m_review000000001"
    private var dir: URL!
    private var savedKeyStore = PhoneKey.store
    private let flags = ["mockReview", "mockWalk"]
    private let keys = ["v2ClientIds", "v2Choices", "v2KeptCommands", "chatRead", "v2ReadSent", HeldAccept.key]

    override func setUp() async throws {
        Keychain.delete(); savedKeyStore = PhoneKey.store; PhoneKey.store = .memory()
        dir = FileManager.default.temporaryDirectory.appendingPathComponent("walk-" + UUID().uuidString)
        for k in keys { UserDefaults.standard.removeObject(forKey: k) }
        for f in flags { UserDefaults.standard.set(true, forKey: f) }
    }
    override func tearDown() async throws {
        Keychain.delete(); PhoneKey.store = savedKeyStore; try? FileManager.default.removeItem(at: dir)
        for k in keys + flags { UserDefaults.standard.removeObject(forKey: k) }
    }

    private func model(hold: Double = 0.3) async throws -> (AppModel, MockRelay) {
        let m = AppModel(useMock: true, voiceMode: .scripted, outboxDirectory: dir, speechCache: dir.appendingPathComponent("sp"), systemAudioControls: false)
        m.acceptHold = hold
        await m.signIn(address: AppModel.demoAddress, phoneName: "T"); await m.finishSetup(allowNotifications: false)
        await m.refresh()
        return (m, try XCTUnwrap(m.mock))
    }
    private func result(_ m: AppModel) throws -> NeedsYouRules.Result { try XCTUnwrap(m.needsYou.results.first { $0.ticket == t }) }
    private func stamp(_ m: AppModel) throws -> String { try XCTUnwrap(m.resultLook(workspace: ws, ticket: t, asked: try result(m).at)?.stamp) }
    private func accepts(_ mock: MockRelay) async -> [AnswerRequest] { await mock.answerRequests.filter { $0.questionMessageId == qid } }
    private func until(_ what: String, _ done: () async -> Bool) async {
        for _ in 0..<100 { if await done() { return }; try? await Task.sleep(for: .milliseconds(50)) }
        XCTFail(what)
    }

    // MARK: 1 · Accept on the card

    func testAcceptIsSentOnceAfterItsTime() async throws {
        let (m, mock) = try await model(hold: 1)
        let r = try result(m), s = try stamp(m)
        m.acceptResult(r, seen: s); m.acceptResult(r, seen: s)   // a double tap
        XCTAssertNotNil(HeldAccept.all[qid], "kept on the phone from the tap on")
        XCTAssertEqual(m.pendingAnswers[qid], "accept")
        m.sendChosenAnswersNow()   // leaving the app does not cut the time to undo short
        try? await Task.sleep(for: .milliseconds(300))
        var sent = await accepts(mock); XCTAssertEqual(sent.count, 0)
        await until("sent") { await !self.accepts(mock).isEmpty }
        await until("off the list") { m.needsYou.results.allSatisfy { $0.id != self.qid } }
        await m.sendAccept(qid); await m.resumeAccepts()
        sent = await accepts(mock)
        XCTAssertEqual(sent.map(\.answer), ["accept"]); XCTAssertTrue(HeldAccept.all.isEmpty)
    }

    func testUndoSendsNothingAndItCanBeAcceptedAgain() async throws {
        let (m, mock) = try await model()
        let r = try result(m), s = try stamp(m)
        m.acceptResult(r, seen: s)
        m.undoAnswer(try XCTUnwrap(m.questions.first { $0.id == qid }))
        XCTAssertTrue(HeldAccept.all.isEmpty); XCTAssertNil(m.pendingAnswers[qid])
        try? await Task.sleep(for: .milliseconds(600))
        let none = await accepts(mock); XCTAssertEqual(none.count, 0)
        m.acceptResult(r, seen: s)
        await until("sent") { await self.accepts(mock).count == 1 }
    }

    func testAClosedAppSendsItAtTheNextStart() async throws {
        let (m, mock) = try await model()
        let q = try XCTUnwrap(m.questions.first { $0.id == qid })
        // what the closed app left: tapped a minute ago, never sent
        HeldAccept.all = [qid: HeldAccept(id: qid, workspace: ws, ticket: t, seen: try stamp(m), question: q, at: Date().addingTimeInterval(-60))]
        await m.resumeAccepts(); await m.resumeAccepts()
        let sent = await accepts(mock)
        XCTAssertEqual(sent.map(\.answer), ["accept"]); XCTAssertTrue(HeldAccept.all.isEmpty)
    }

    func testAnAppOpenedAgainInTimeStillOffersUndo() async throws {
        let (m, mock) = try await model(hold: 30)
        let q = try XCTUnwrap(m.questions.first { $0.id == qid })
        HeldAccept.all = [qid: HeldAccept(id: qid, workspace: ws, ticket: t, seen: try stamp(m), question: q)]
        await m.resumeAccepts()
        XCTAssertEqual(m.pendingAnswers[qid], "accept")
        m.undoAnswer(q)
        XCTAssertTrue(HeldAccept.all.isEmpty)
        let sent = await accepts(mock); XCTAssertEqual(sent.count, 0)
    }

    func testAResultThatChangedIsNotAccepted() async throws {
        let (m, mock) = try await model()
        let r = try result(m), s = try stamp(m)
        await mock.changeWalkResult(WalkMock.view(blob: WalkMock.other, rev: "r2"))
        await m.refresh()
        XCTAssertNotEqual(try stamp(m), s)
        m.acceptResult(r, seen: s)   // a card drawn before the change
        XCTAssertTrue(HeldAccept.all.isEmpty); XCTAssertEqual(m.message, HeldAccept.changed)
        // it changes in the 5 seconds
        m.acceptHold = 1; m.acceptResult(r, seen: try stamp(m))
        await mock.changeWalkResult(WalkMock.view(blob: WalkMock.picture, rev: "r3"))
        await m.refresh()
        await until("dropped") { HeldAccept.all.isEmpty }
        let sent = await accepts(mock); XCTAssertEqual(sent.count, 0)
        XCTAssertNil(m.pendingAnswers[qid], "the card offers it again"); XCTAssertNotNil(try? result(m))
    }

    /// A result of the feed has no outbox: its Accept is written down before it is sent and goes with the next refresh.
    func testAnAcceptOfTheFeedWaitsForAConnection() async throws {
        let (m, mock) = try await model()
        await mock.seedV2([MockV2.ticketQuestion()]); await mock.setFeedOn(true)
        m.feedState = nil; m.feedCursor = nil; m.v2Missing = false
        await m.refresh()
        let c = try XCTUnwrap(m.v2.requests[MockV2.ticketQuestionId])
        HeldAccept.all = [c.id: HeldAccept(id: c.id, workspace: c.owner, ticket: try XCTUnwrap(c.message.ticketId), seen: "s", request: c)]
        await mock.setOffline(true)
        await m.answerRequest(c, option: c.options[0], keeps: true)
        XCTAssertTrue(m.waitsForConnection(c.id), "written down"); XCTAssertNotNil(HeldAccept.all[c.id], "with what the person saw")
        XCTAssertNil(m.v2Failed[c.id], "nothing to do for the person")
        await mock.setOffline(false)
        await m.refresh(); await m.refresh()
        XCTAssertFalse(m.waitsForConnection(c.id)); XCTAssertNil(HeldAccept.all[c.id]); XCTAssertEqual(m.v2Accepted[c.id], c.options[0].id)
        let sent = await mock.feedSent.filter { $0["reply_to"]?.string == c.id }
        XCTAssertEqual(Set(sent.map { $0["id"]?.string }).count, 1, "always the same message")
    }

    func testAnAcceptThatWaitedIsNotSentForAnotherFile() async throws {
        let (m, mock) = try await model()
        let r = try result(m), q = try XCTUnwrap(m.questions.first { $0.id == qid })
        HeldAccept.all = [qid: HeldAccept(id: qid, workspace: ws, ticket: t, seen: try stamp(m), question: q)]
        XCTAssertFalse(m.acceptIsStale(r.id))
        await mock.changeWalkResult(WalkMock.view(blob: WalkMock.other, rev: "r2"))
        await m.refresh()
        m.keep(.object(["id": .string("m_kept"), "reply_to": .string(qid), "answer": .object(["option": .string("accept")])]))
        XCTAssertTrue(m.waitsForConnection(qid)); XCTAssertTrue(m.acceptIsStale(qid))
        await m.flushKept()
        XCTAssertFalse(m.waitsForConnection(qid)); XCTAssertTrue(HeldAccept.all.isEmpty); XCTAssertEqual(m.message, HeldAccept.changed)
        let sent = await mock.feedSent.filter { $0["reply_to"]?.string == self.qid }; XCTAssertEqual(sent.count, 0)
    }

    func testAWorkspaceTakenOffThePhoneTakesItsAcceptAlong() async throws {
        let (m, mock) = try await model(hold: 1)
        m.acceptResult(try result(m), seen: try stamp(m))
        await m.removeWorkspace(ws)
        XCTAssertTrue(HeldAccept.all.isEmpty)
        try? await Task.sleep(for: .milliseconds(1300))
        let sent = await accepts(mock); XCTAssertEqual(sent.count, 0)
    }

    func testWhatBecomesOfAHeldAccept() {
        let held = HeldAccept(id: "m_2", workspace: ws, ticket: t, seen: "s")
        XCTAssertEqual(HeldAccept.check(held, answering: false, open: "m_2", stamp: "s"), .send)
        XCTAssertEqual(HeldAccept.check(held, answering: true, open: "m_2", stamp: "s"), .already, "the outbox or the relay has one")
        XCTAssertEqual(HeldAccept.check(held, answering: false, open: nil, stamp: "s"), .closed)
        XCTAssertEqual(HeldAccept.check(held, answering: false, open: "m_3", stamp: "s"), .changed, "a newer round")
        XCTAssertEqual(HeldAccept.check(held, answering: false, open: "m_2", stamp: "s2"), .changed)
        XCTAssertEqual(HeldAccept.check(held, answering: false, open: "m_2", stamp: nil), .changed, "several files by now")
        let now = Date()
        XCTAssertEqual(HeldAccept(id: "a", workspace: ws, ticket: t, seen: "s", at: now.addingTimeInterval(600)).left(of: 5, now: now), 5, "the clock was set back")
        XCTAssertEqual(HeldAccept(id: "a", workspace: ws, ticket: t, seen: "s", at: now.addingTimeInterval(-9)).left(of: 5, now: now), 0)
    }

    private func view(_ a: [TicketSnapshot.Attachment], total: Int? = nil) -> TicketSnapshot {
        var v = TicketSnapshot(title: "R", status: "review", attachments: a); v.filesTotal = total ?? a.filter(\.isBlob).count; return v
    }
    func testOnlyOnePictureOrPageIsShown() {
        let chat = ConversationID.topic(workspace: ws, ticket: t)
        let picture = TicketSnapshot.Attachment(kind: "image", blobId: "b_1", name: "a.png", artifactId: "a_1", rev: "1")
        var page = TicketSnapshot.Attachment(kind: "file", blobId: "b_2", name: "a.html", artifactId: "a_2", rev: "1")
        let pr = TicketSnapshot.Attachment(kind: "pr", url: "https://example.com/pull/1")
        func one(_ v: TicketSnapshot?, current: Bool = true) -> String? { ResultLook.single(v, current: current, in: chat)?.item.id }
        XCTAssertEqual(one(view([picture, pr])), "a_1"); XCTAssertEqual(one(view([page])), "a_2")
        XCTAssertNil(one(view([picture, page])), "two files")
        page.preview = "a_1"
        XCTAssertEqual(one(view([page, picture])), "a_2", "a page and its own picture are one result")
        XCTAssertNil(one(view([]))); XCTAssertNil(one(nil)); XCTAssertNil(one(view([picture]), current: false), "the list of the round before")
        XCTAssertNil(one(view([picture], total: 3)), "the list was cut")
        XCTAssertNil(one(view([picture, .init(kind: "link", url: "https://example.com")])))
        XCTAssertNil(one(view([.init(kind: "html", url: "https://en.wikipedia.org/wiki/Fish", artifactId: "a_3")])), "a page of the web opens in the browser")
        XCTAssertNil(one(view([.init(kind: "file", blobId: "b_3", name: "a.pdf", artifactId: "a_3")])))
        XCTAssertNil(one(view([.init(kind: "image", blobId: "b_1", name: "a.png", size: 50_000_000, artifactId: "a_1")])), "too large")
        var silent = view([picture]); silent.filesTotal = nil
        XCTAssertNil(one(silent), "nobody said there is only one")
        XCTAssertTrue(ResultLook.isCurrent(list: "2026-12-27T09:00:20Z", asked: "2026-12-27T09:00:20Z"))
        XCTAssertFalse(ResultLook.isCurrent(list: "2026-12-27T08:59:50Z", asked: "2026-12-27T09:00:00Z")); XCTAssertFalse(ResultLook.isCurrent(list: nil, asked: "2026-12-27T09:00:00Z"))
        var changed = picture; changed.rev = "2"
        XCTAssertNotEqual(ResultLook.single(view([picture]), current: true, in: chat)?.stamp, ResultLook.single(view([changed]), current: true, in: chat)?.stamp)
    }

    func testAcceptOnlyForWhatWasSeen() {
        XCTAssertEqual(ResultLook.button(shown: .loading, opened: false), .open)
        XCTAssertEqual(ResultLook.button(shown: .failed, opened: false), .open)
        XCTAssertEqual(ResultLook.button(shown: .start, opened: false), .look, "longer than the card")
        XCTAssertEqual(ResultLook.button(shown: .start, opened: true), .accept)
        XCTAssertEqual(ResultLook.button(shown: .whole, opened: false), .accept)
        XCTAssertTrue(ResultLook.fit(height: 100, width: 100).whole); XCTAssertFalse(ResultLook.fit(height: 300, width: 100).whole)
        XCTAssertFalse(ResultLook.fit(height: 0, width: 0).whole)
        XCTAssertTrue(ResultLook.measured(["h": 300, "w": 370, "wide": 370, "more": false]).whole)
        XCTAssertFalse(ResultLook.measured(["h": 300, "w": 370, "wide": 900, "more": false]).whole, "wider than the card")
        XCTAssertFalse(ResultLook.measured(["h": 300, "w": 370, "wide": 370, "more": true]).whole, "a list that scrolls inside")
        XCTAssertFalse(ResultLook.measured(nil).whole)
        XCTAssertFalse(ResultLook.fit(height: 10, width: 400).whole, "so wide that the card cuts its sides")
        func app(_ paths: [String]) -> PublishContent { .bundle(PublishBundle(entry: "index.html", files: paths.map { .init(path: $0, type: $0.hasSuffix("html") ? "text/html" : "image/png", data: Data()) }), name: "a") }
        XCTAssertTrue(ResultLook.hasMore(app(["index.html", "two.html"]))); XCTAssertFalse(ResultLook.hasMore(app(["index.html", "a.png"])))
    }

    // MARK: 2 · on to the next

    private func hold(_ id: String, _ ticket: String) -> NeedsYouRules.Hold {
        .init(conversation: .topic(workspace: ws, ticket: ticket), item: ConvItem(id: id, at: "2026-12-27T08:00:00Z", side: .them, kind: .question, text: "?"))
    }
    func testTheNextOneFollowsTheOrderOfTheList() {
        let mine = ConversationID.topic(workspace: ws, ticket: "t_1")
        let r = NeedsYouRules.Result(id: "m_r", workspace: ws, ticket: "t_3", key: nil, title: "R", at: "2026-12-27T07:00:00Z")
        let list = NeedsYouRules.List(holds: [hold("m_1", "t_1"), hold("m_2", "t_2")], results: [r])
        XCTAssertNil(WalkRules.next(list, after: mine, busy: []), "this chat still asks something")
        let next = WalkRules.next(list, after: mine, busy: ["m_1"])
        XCTAssertEqual(next, .init(id: "m_2", chat: .topic(workspace: ws, ticket: "t_2"), kind: "Question", left: 2))
        XCTAssertEqual(WalkRules.next(list, after: mine, busy: ["m_1", "m_2"])?.kind, "Result")
        XCTAssertNil(WalkRules.next(list, after: mine, busy: ["m_1", "m_2", "m_r"]))
        XCTAssertEqual(WalkRules.count(1), "1 more needs you"); XCTAssertEqual(WalkRules.count(2), "2 more need you")
    }
    func testTheBarComesOnlyAfterAnAnswerInThisChat() async throws {
        let (m, _) = try await model()
        let chat = ConversationID.topic(workspace: ws, ticket: t), opened = Date()
        XCTAssertNil(m.nextNeed(after: chat, opened: opened))
        await m.answer(try XCTUnwrap(m.questions.first { $0.id == qid }), with: "accept")
        XCTAssertNotNil(m.nextNeed(after: chat, opened: opened))
        XCTAssertNil(m.nextNeed(after: chat, opened: Date().addingTimeInterval(1)), "opened again later")
        XCTAssertNil(m.nextNeed(after: .general(workspace: ws), opened: opened))
        m.walkFrom = nil
        XCTAssertNil(m.nextNeed(after: chat, opened: opened), "closed")
    }

    // MARK: 3 · nothing needs the person

    private func ticket(_ id: String, _ status: Ticket.Status, at: String, ws: String = "ws_a", view: TicketSnapshot? = nil) -> Ticket {
        Ticket(id: id, workspace: ws, workspaceName: "A", ticket: id, title: "T " + id, text: "", status: status, kind: "note", at: at, question: nil, view: view)
    }
    func testWhatIsGoingOn() {
        var cal = Calendar(identifier: .gregorian); cal.timeZone = TimeZone(identifier: "UTC")!
        let now = SharedISO.iso.date(from: "2026-12-27T12:00:00Z")!
        let steps = TicketSnapshot(checklist: [.init(text: "a", done: true), .init(text: "Read the export file")])
        let all = [ticket("w1", .working, at: "2026-12-27T08:00:00Z", view: steps), ticket("w2", .working, at: "2026-12-26T08:00:00Z", ws: "ws_off"),
                   ticket("w3", .working, at: "2026-12-27T09:00:00Z", ws: "ws_hidden"), ticket("d1", .done, at: "2026-12-27T07:00:00Z"),
                   ticket("d2", .done, at: "2026-12-26T23:00:00Z"), ticket("r1", .review, at: "2026-12-27T07:00:00Z")]
            + (0..<5).map { ticket("x\($0)", .done, at: "2026-12-27T1\($0):00:00Z") }
        func lists(_ t: [Ticket]) -> IdleRules.Lists { IdleRules.lists(t, shown: ["ws_a", "ws_off"], erased: [:], now: now, calendar: cal) { $0 != "ws_off" } }
        let out = lists(all)
        XCTAssertEqual(out.working.map(\.ticket), ["w1", "w2"])
        XCTAssertEqual(out.working.map { $0.line?.words }, ["Working · step 2 of 2: Read the export file", "Computer not reachable"])
        XCTAssertEqual(out.finished.map(\.ticket), ["x4", "x3", "x2"], "three at most, the newest first")
        XCTAssertEqual(lists([ticket("d2", .done, at: "2026-12-26T23:00:00Z"), ticket("d1", .done, at: "2026-12-27T07:00:00Z")]).finished.map(\.ticket), ["d1"], "only today's")
        XCTAssertTrue(lists([ticket("d2", .done, at: "2026-12-26T23:00:00Z")]).isEmpty)
    }

    // MARK: 4 · why an answer is suggested

    func testTheReasonAsInTheContract() throws {
        let root = URL(fileURLWithPath: #filePath).deletingLastPathComponent().deletingLastPathComponent().deletingLastPathComponent()
        let data = try Data(contentsOf: root.appendingPathComponent("contracts/vectors/question-because-v1.json"))
        let valid = try XCTUnwrap((JSONSerialization.jsonObject(with: data) as? [String: Any])?["valid"] as? [[String: Any]])
        XCTAssertEqual(valid.count, 5)
        for v in valid {
            let name = v["name"] as? String ?? "?", shows = v["shows"] as? [String: String]
            let q = try JSONCoding.decoder.decode(Question.self, from: JSONSerialization.data(withJSONObject: ["message": v["message"]!, "workspace_name": "W"]))
            let line = SuggestionRules.line(q)
            // the words of its button (two options in capitals read "Timestamp" and "Date" there)
            XCTAssertEqual(line?.option, shows?["option"].map { QuestionCardRules.label(q, $0) }, name); XCTAssertEqual(line?.reason, shows?["reason"], name)
        }
    }
    func testTheReasonOfAFeedRequest() {
        func card(_ because: String?) -> RequestCard {
            RequestCard(message: V2Message(checked: MockV2.ticketRequest("m_because00000001", ticket: "t_1", question: "Which?", options: ["TIMESTAMP", "DATE"], because: because).message, workspaceName: "W"))
        }
        XCTAssertEqual(SuggestionRules.line(card("It keeps\nthe time."))?.reason, "It keeps the time.")
        XCTAssertEqual(SuggestionRules.line(card("x"))?.lead, "Suggested: TIMESTAMP.")
        XCTAssertNil(SuggestionRules.line(card(nil))); XCTAssertNil(SuggestionRules.line(card("  ")))
        XCTAssertEqual(SuggestionRules.line(card(String(repeating: "x", count: 900)))?.reason.count, SuggestionRules.maxReason)
    }
}
