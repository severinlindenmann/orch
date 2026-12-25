import XCTest
@testable import OrchMobile

/// ORCH-5789: the phone lets go of finished tickets nobody needs, and nothing the person needs goes with them.
final class ForgetOldTests: XCTestCase {
    private let ws = "ws_old0000001"
    private let now = Date()
    private func at(_ daysAgo: Double) -> String { V2.now(now.addingTimeInterval(-daysAgo * 86_400)) }
    private func key(_ t: String) -> String { ws + "|" + t }

    private func msg(_ o: [String: Any], _ t: String?) -> V2Message {
        var o = o
        o["schema"] = "orch.msg/2"; o["from"] = o["from"] ?? ws; o["to"] = o["to"] ?? "person"
        if let t { o["ticket"] = ["id": t, "key": "OLD-" + t.dropFirst(5), "owner": ws]; o["chat"] = V2.chatId(workspace: ws, ticket: t) }
        let raw = try! JSONDecoder().decode(JSONValue.self, from: JSONSerialization.data(withJSONObject: o))
        return V2Message(PhoneItem(message: raw, workspaceName: "Old workspace"))!
    }
    private func page(_ t: String, _ status: String, _ days: Double, rev: Int = 5, light: Bool = false) -> V2Message {
        msg(["id": "m_p\(t)\(rev)", "created_at": at(days), "kind": "state", "subtype": "ticket",
             "state": ["rev": rev, "at": at(days), "ticket_view": ["title": "Title of \(t)", "status": status, "running": false, "light": light]]], t)
    }
    private func note(_ id: String, _ t: String?, _ days: Double) -> V2Message {
        msg(["id": id, "created_at": at(days), "kind": "message", "subtype": "note", "summary": "note \(id)"], t)
    }
    private func request(_ id: String, _ t: String?, _ days: Double) -> V2Message {
        msg(["id": id, "created_at": at(days), "kind": "request", "subtype": "question", "summary": "Ship it?",
             "request": ["respondents": ["human:owner"], "options": [["id": "a", "label": "Yes"]]]], t)
    }
    private func answered(_ id: String, _ days: Double) -> V2Message {
        msg(["id": "m_s" + id, "created_at": at(days), "kind": "state", "subtype": "item",
             "state": ["of": id, "value": "answered", "rev": 2, "at": at(days)]], nil)
    }
    /// 30 finished tickets of today, so nothing older is among the newest that always stay.
    private func busy() -> V2Fold { V2Fold.fold((0..<30).map { page("t_new\($0)", "done", 0) }) }

    func testAnOldFinishedTicketLeavesALineAndEverythingOpenStays() {
        var f = busy()
        for m in [page("t_old1", "done", 30), note("m_old1", "t_old1", 30), request("m_req1", "t_old1", 30), answered("m_req1", 30),
                  page("t_open1", "ready", 60), page("t_rev1", "review", 60), page("t_wait1", "waiting", 60)] { f.apply(m) }
        f.forgetOld(now: now)
        XCTAssertNil(f.tickets[key("t_old1")]); XCTAssertNil(f.notes["m_old1"]); XCTAssertNil(f.requests["m_req1"])
        XCTAssertNil(f.fullRev(key("t_old1")), "a page that comes when it is opened counts as new")
        XCTAssertEqual(f.old?[key("t_old1")]?.title, "Title of t_old1")
        XCTAssertEqual(f.old?[key("t_old1")]?.rev, 5)
        for t in ["t_open1", "t_rev1", "t_wait1"] { XCTAssertNotNil(f.tickets[key(t)], "\(t): open work and results to check stay") }
        XCTAssertEqual(f.tickets.count, 33); XCTAssertEqual(f.old?.count, 1)
        let once = f; f.forgetOld(now: now)
        XCTAssertEqual(f, once, "a second pass changes nothing")
    }

    func testWhatSomethingWaitsOnStaysWhateverItsAge() {
        var f = busy()
        for t in ["t_ask1", "t_text1", "t_seen1", "t_talk1", "t_gone1"] { f.apply(page(t, "done", 40)) }
        f.apply(request("m_open1", "t_ask1", 40))          // never answered
        f.apply(note("m_talk1", "t_talk1", 2))             // a plain note does not move the ticket's own time
        f.opened = [key("t_seen1"): at(3), key("t_gone1"): at(8)]
        f.forgetOld(now: now, needed: [key("t_text1")])    // a text not sent yet
        for t in ["t_ask1", "t_text1", "t_seen1", "t_talk1"] { XCTAssertNotNil(f.tickets[key(t)], t) }
        XCTAssertNotNil(f.requests["m_open1"])
        XCTAssertNil(f.tickets[key("t_gone1")], "opened over a week ago")
    }

    func testAQuietWorkspaceKeepsItsNewestAndABusyOneHasALimit() {
        var quiet = V2Fold.fold((0..<25).map { page("t_q\($0)", "done", 40 + Double($0)) })
        quiet.forgetOld(now: now)
        XCTAssertEqual(quiet.tickets.count, FeedKeep.doneMin); XCTAssertNotNil(quiet.tickets[key("t_q0")]); XCTAssertNil(quiet.tickets[key("t_q24")])
        var full = V2Fold.fold((0..<150).map { page("t_b\($0)", "done", Double($0) / 100) })
        full.forgetOld(now: now)
        XCTAssertEqual(full.tickets.count, FeedKeep.doneMax); XCTAssertEqual(full.old?.count, 50)
    }

    func testNewsBringsAForgottenTicketBackWithItsTitleAndAnOldCopyDoesNot() {
        var f = busy(); f.apply(page("t_back1", "done", 30)); f.apply(page("t_back2", "done", 30)); f.apply(page("t_back3", "done", 30))
        f.forgetOld(now: now)
        XCTAssertEqual(f.old?.count, 3)
        f.apply(page("t_back1", "done", 31, rev: 4))
        XCTAssertNil(f.tickets[key("t_back1")], "an older copy is old news")
        f.apply(note("m_news", "t_back1", 0))
        XCTAssertEqual(f.tickets[key("t_back1")]?.ticketView?.title, "Title of t_back1", "never the note's text as its title")
        f.apply(page("t_back2", "active", 0, rev: 6, light: true))
        XCTAssertEqual(f.tickets[key("t_back2")]?.ticketView?.status, "active")
        f.apply(request("m_req2", "t_back3", 0))
        XCTAssertEqual(f.tickets[key("t_back3")]?.ticketView?.title, "Title of t_back3")
        XCTAssertEqual(f.old?.count, 0)
    }

    func testLooseNotesStayAsLongAsTheRelayHasThem() {
        var f = V2Fold.fold((0..<210).map { note("m_g\($0)", nil, $0 < 205 ? 1 : 100) })
        f.forgetOld(now: now)
        XCTAssertEqual(f.notes.count, 205)
        var few = V2Fold.fold((0..<10).map { note("m_g\($0)", nil, 400) })
        few.forgetOld(now: now)
        XCTAssertEqual(few.notes.count, 10, "the newest ones stay whatever their age")
    }

    func testAFoldOfTodaysAppIsReadAndALineSurvivesReadingTheFeedAgain() throws {
        var f = busy(); f.apply(page("t_old1", "done", 30))
        let today = try JSONEncoder().encode(f)
        let text = String(decoding: today, as: UTF8.self)
        XCTAssertFalse(text.contains("\"old\"") || text.contains("\"opened\""), "what an app without them wrote")
        var kept = try JSONDecoder().decode(V2Fold.self, from: today)
        XCTAssertEqual(kept, f)
        kept.forgetOld(now: now)
        XCTAssertEqual(try JSONDecoder().decode(V2Fold.self, from: JSONEncoder().encode(kept)), kept)
        XCTAssertNotNil(V2Fold(keepingOldOf: kept).old?[key("t_old1")])
    }

    func testSearchFindsAForgottenTicketByTitleAndKey() {
        let w = Workspace(id: ws, name: "Old", description: nil, tags: [], online: true, lastSeen: nil, openQuestions: 0)
        let line = OldTicket(title: "Quarterly tax form", key: "OLD-77", status: "done", kind: "result", at: at(30), workspaceName: "Old", rev: 1)
        var d = ChatData(workspaces: [w], old: [key("t_tax"): line, "ws_removed0001|t_x": line])
        for q in ["tax", "old-77"] { XCTAssertEqual(ChatBuilder.search(q, d, rows: []).chats.map(\.id), [key("t_tax")], q) }
        XCTAssertEqual(MessageLinks.ticket(key: "OLD-77", workspace: ws, in: [], old: d.old), "t_tax", "its key in a message opens it")
        XCTAssertNil(MessageLinks.ticket(key: "OLD-77", workspace: "ws_removed0001", in: [], old: d.old), "only in its own workspace")
        d.erased = [ReadState.ticketKey(ws, "t_tax"): at(29)]
        XCTAssertTrue(ChatBuilder.search("tax", d, rows: []).chats.isEmpty, "deleted on this phone")
    }

    @MainActor
    func testOpeningAForgottenTicketShowsItAtOnceAndAsksForItsPage() async {
        Keychain.save(Credentials(relay: URL(string: "https://relay.test")!, phoneId: "ph_oldopen01", token: "orn_old", phoneName: "Test"))
        defer { Keychain.delete(); StubProtocol.handler = nil }
        StubProtocol.handler = { r in
            r.url?.path == "/v1/phone/send" ? (200, Data(#"{"id":"m_load0000000001"}"#.utf8)) : (200, Data(#"{"items":[]}"#.utf8))
        }
        let dir = FileManager.default.temporaryDirectory.appendingPathComponent("old-\(UUID().uuidString)")
        defer { try? FileManager.default.removeItem(at: dir) }
        let m = AppModel(useMock: false, session: StubProtocol.session(), outboxDirectory: dir.appendingPathComponent("outbox"),
                         speechCache: dir.appendingPathComponent("sp"), systemAudioControls: false)
        await m.restored()
        var f = busy(); f.apply(page("t_old0001", "done", 30)); f.forgetOld(now: now); m.setV2(f)
        StubProtocol.seen = []
        XCTAssertEqual(m.ticket(ws, "t_old0001")?.displayTitle, "Title of t_old0001")
        let open = Task { await m.loadTicket(workspace: ws, ticket: "t_old0001", wait: .seconds(20)) }
        let end = Date().addingTimeInterval(10)
        while !StubProtocol.seen.contains(where: { $0.url?.path == "/v1/phone/send" }), Date() < end { try? await Task.sleep(for: .milliseconds(20)) }
        XCTAssertNotNil(m.v2.tickets[key("t_old0001")])
        XCTAssertEqual(m.ticketLoadWords(workspace: ws, ticket: "t_old0001"), "Loading…")
        var g = m.v2; g.apply(page("t_old0001", "done", 30)); m.setV2(g)   // the same revision the phone had before
        await open.value
        XCTAssertNil(m.ticketLoadWords(workspace: ws, ticket: "t_old0001"))
        g = m.v2; g.forgetOld(now: now)
        XCTAssertNotNil(g.tickets[key("t_old0001")], "it stays for the coming days")
    }
}
