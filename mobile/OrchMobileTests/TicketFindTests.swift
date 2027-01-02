import XCTest
@testable import OrchMobile

/// Find a ticket (ORCH-5923, contracts/vectors/phone-find-v1.json): what the phone sends, whom it asks, how the answers
/// join its own results, the words for a computer that is off, silent or too old, and opening a ticket it never had.
final class TicketFindTests: XCTestCase {
    private let cid = "5a0c7f52-3b1e-4c6d-9f20-7a1b2c3d4e5f"
    private let now = ISO8601DateFormatter().date(from: "2026-12-25T10:00:00Z")!

    override func setUp() async throws { Keychain.delete() }
    override func tearDown() async throws { Keychain.delete() }

    private func vector() throws -> [String: Any] {
        let root = URL(fileURLWithPath: #filePath).deletingLastPathComponent().deletingLastPathComponent().deletingLastPathComponent()
        let data = try Data(contentsOf: root.appendingPathComponent("contracts/vectors/phone-find-v1.json"))
        return try XCTUnwrap(JSONSerialization.jsonObject(with: data) as? [String: Any])
    }
    private func message(_ json: Any) throws -> V2Message {
        let raw = try JSONDecoder().decode(JSONValue.self, from: JSONSerialization.data(withJSONObject: json))
        return try XCTUnwrap(V2Message(PhoneItem(message: raw, workspaceName: "Pilatus")))
    }
    private func ws(_ id: String, seen: String?, search: Bool? = true, hidden: Bool? = nil) -> Workspace {
        var w = Workspace(id: id, name: id, description: nil, tags: [], online: false, lastSeen: seen, openQuestions: 0)
        w.ticketSearch = search; w.hidden = hidden
        return w
    }
    private func hit(_ t: String, _ title: String, at: String, key: String? = nil, status: String = "done") -> FoundTicket {
        FoundTicket(workspace: "ws_pilatus001", ticket: t, key: key, title: title, status: status, at: at)
    }

    // MARK: the request

    func testEveryRequestOfTheContract() throws {
        for c in try XCTUnwrap(vector()["requests"] as? [[String: Any]]) {
            let name = c["name"] as? String ?? "?", want = c["expect"] as? Int == 201
            guard name != "unknown field", let r = try? JSONCoding.decoder.decode(SendRequest.self, from: JSONSerialization.data(withJSONObject: try XCTUnwrap(c["request"])))
            else { XCTAssertFalse(want, name); continue }   // the phone's own type has no unknown fields to send
            XCTAssertEqual((try? r.validate()) != nil, want, name)
            guard want else { continue }
            let wire = try XCTUnwrap(JSONSerialization.jsonObject(with: JSONCoding.encoder.encode(r)) as? [String: Any])
            let body = wire.filter { MessageSigner.sendBodyKeys.contains($0.key) }
            XCTAssertEqual(NSDictionary(dictionary: body), try XCTUnwrap(c["stored_body"] as? NSDictionary), "the same body the relay stores: \(name)")
        }
    }

    func testASearchIsNeverABubble() throws {
        let body = try JSONCoding.decoder.decode(TextBody.self, from: Data(#"{"general":true,"find":{"words":"flower"},"client_id":"x"}"#.utf8))
        XCTAssertTrue(body.isFind && body.isSilentResult)
        let again = try JSONCoding.decoder.decode(TextBody.self, from: JSONCoding.encoder.encode(body))
        XCTAssertTrue(again.isSilentResult, "kept on the phone between starts")
    }

    func testTheWordsAreOneLineAndNotTooShort() {
        XCTAssertNil(TicketFindRules.words(" f "))
        XCTAssertEqual(TicketFindRules.words("  flower \n order "), "flower order")
        XCTAssertEqual(TicketFindRules.words(String(repeating: "x", count: 300))?.count, 200)
    }

    // MARK: the answer

    func testEveryAnswerOfTheContractFoldsIn() throws {
        for c in try XCTUnwrap(vector()["answers"] as? [[String: Any]]) where c["ok"] as? Bool == true {
            var fold = V2Fold()
            let m = try message(XCTUnwrap(c["message"]))
            XCTAssertTrue(FeedCheck.isChecked(m), "titles from a workspace are checked like its other messages")
            fold.apply(m)
            let a = try XCTUnwrap(fold.found?[cid], c["name"] as? String ?? "?")
            let found = ((c["message"] as? [String: Any])?["state"] as? [String: Any])?["found"] as? [String: Any]
            XCTAssertEqual(a.hits.count, (found?["hits"] as? [Any])?.count)
            XCTAssertEqual(a.more, found?["more"] as? Int ?? 0)
            XCTAssertTrue(fold.notes.isEmpty && fold.requests.isEmpty && fold.tickets.isEmpty, "nothing in a chat, nothing unread")
        }
    }

    func testOnlyTheNewestAnswersAreKept() throws {
        var fold = V2Fold()
        var c = try XCTUnwrap((vector()["answers"] as? [[String: Any]])?.first?["message"] as? [String: Any])
        for i in 0..<20 {
            c["id"] = String(format: "m_fd%014d", i); c["created_at"] = String(format: "2026-12-25T10:00:%02dZ", i)
            c["state"] = ["at": "2026-12-25T10:00:00Z", "found": ["find": String(format: "5a0c7f52-3b1e-4c6d-9f20-7a1b2c3d4e%02d", i), "hits": []]]
            fold.apply(try message(c))
        }
        XCTAssertEqual(fold.found?.count, FoundAnswer.keep)
        XCTAssertNotNil(fold.found?["5a0c7f52-3b1e-4c6d-9f20-7a1b2c3d4e19"])
    }

    // MARK: whom it asks

    func testAComputerThatIsOffOrTooOldIsNamedAndNotAsked() {
        let f = TicketFindRules.start("flower", workspaces: [
            ws("ws_on", seen: "2026-12-25T09:58:00Z"), ws("ws_off", seen: "2026-12-25T07:00:00Z"),
            ws("ws_old", seen: "2026-12-25T09:59:00Z", search: false), ws("ws_hidden", seen: "2026-12-25T09:59:00Z", hidden: true)], now: now)
        XCTAssertEqual(f.places, ["ws_on": .asking, "ws_off": .off, "ws_old": .oldOrch])
        XCTAssertEqual(TicketFindRules.notes(f) { ["ws_on": "Pilatus", "ws_off": "Bank", "ws_old": "Sales"][$0]! }, [
            .asking("Asking Pilatus…"), .line("Bank is off, so its older tickets are not searched."),
            .line("Sales needs an orch update before older tickets can be searched.")])
    }

    func testAnOlderRelayIsSaidOnce() {
        let f = TicketFindRules.start("flower", workspaces: [ws("ws_a", seen: "2026-12-25T09:59:00Z", search: nil), ws("ws_b", seen: nil, search: nil)], now: now)
        XCTAssertTrue(f.relayOld && f.places.isEmpty)
        XCTAssertEqual(TicketFindRules.notes(f) { $0 }, [.line("Your server needs an update before older tickets can be searched.")])
    }

    func testAnAnswerCountsOnlyFromTheComputerThatWasAsked() throws {
        let f = TicketFindRules.start("flower", workspaces: [ws("ws_pilatus001", seen: "2026-12-25T09:59:00Z"), ws("ws_other0001", seen: "2026-12-25T09:59:00Z")], now: now)
        let a = try XCTUnwrap(FoundAnswer(message(XCTUnwrap((vector()["answers"] as? [[String: Any]])?.first?["message"]))))
        XCTAssertEqual(TicketFindRules.take(f, sent: [cid: "ws_other0001"], answers: [cid: a]), f, "another workspace's word")
        let got = TicketFindRules.take(f, sent: [cid: "ws_pilatus001"], answers: [cid: a])
        XCTAssertEqual(got.places, ["ws_pilatus001": .answered, "ws_other0001": .asking])
        XCTAssertEqual(got.hits.map(\.title), ["Flower order 2025, which supplier"])
    }

    // MARK: the list

    func testOrderAndNoTicketTwice() {
        let hits = [hit("t_note00", "Compare suppliers", at: "2026-12-01T10:00:00Z"), hit("t_old000", "Flower order", at: "2026-01-01T10:00:00Z"),
                    hit("t_new000", "Order of flowers: flower list", at: "2026-06-01T10:00:00Z"), hit("t_key000", "Other", at: "2020-01-01T10:00:00Z", key: "PIL-8")]
        XCTAssertEqual(TicketFindRules.ordered(hits, words: "flower order").map(\.ticket), ["t_new000", "t_old000", "t_note00", "t_key000"])
        XCTAssertEqual(TicketFindRules.ordered(hits, words: "pil-8").first?.ticket, "t_key000")
        let left = TicketFindRules.new(hits, shown: ["ws_pilatus001|t_old000"], erased: ["t:ws_pilatus001|t_new000": "2026-07-01T10:00:00Z"])
        XCTAssertEqual(left.map(\.ticket), ["t_note00", "t_key000"], "shown already, or its chat was deleted here since")
    }

    func testTheLinesOfAHit() {
        var utc = Calendar(identifier: .gregorian); utc.timeZone = TimeZone(identifier: "UTC")!
        func line(_ h: FoundTicket) -> String { TicketFindRules.line(h, workspace: "Pilatus", now: now, calendar: utc) }
        XCTAssertEqual(line(hit("t_a00000", "x", at: "2026-03-14T10:00:00Z", key: "PIL-8")), "PIL-8 · Pilatus · Done 14 Mar")
        XCTAssertEqual(line(hit("t_a00000", "x", at: "2025-03-14T10:00:00Z", status: "dropped")), "Pilatus · Stopped 14 Mar 2025")
        XCTAssertEqual(line(hit("t_a00000", "x", at: "2026-03-14T10:00:00Z", status: "open")), "Pilatus · Not started")
    }

    func testNoMatchSaysWhoWasSearched() {
        XCTAssertEqual(TicketFindRules.nothing(nil), "No match on this phone.")
        var f = TicketFind(words: "x", startedAt: now, places: ["a": .asking])
        XCTAssertEqual(TicketFindRules.nothing(f), "No match on this phone.")
        f.places = ["a": .answered]
        XCTAssertEqual(TicketFindRules.nothing(f), "No match on this phone or your computers.")
        f.places = ["a": .answered, "b": .off]
        XCTAssertEqual(TicketFindRules.nothing(f), "No match on this phone or the computers that answered.")
        XCTAssertEqual(TicketFindRules.names(["Bank", "Home", "Sales", "Shop"]), "Bank, Home and 2 more")
    }

    func testManyMoreIsNotGivenAsANumber() {
        var f = TicketFind(words: "x", startedAt: now, places: ["a": .answered])
        f.more = 7
        XCTAssertEqual(TicketFindRules.notes(f) { $0 }, [.line("7 more match. Add a word to find the right one.")])
        f.more = TicketFindRules.moreMax
        XCTAssertEqual(TicketFindRules.notes(f) { $0 }, [.line("Many more match. Add a word to find the right one.")])
    }

    // MARK: the app against the mock relay

    @MainActor
    private func model() async throws -> (AppModel, MockRelay) {
        let dir = FileManager.default.temporaryDirectory.appendingPathComponent("find-\(UUID().uuidString)").appendingPathComponent("outbox")
        UserDefaults.standard.set(true, forKey: "mockFind")
        addTeardownBlock {
            UserDefaults.standard.removeObject(forKey: "mockFind")
            try? FileManager.default.removeItem(at: dir.deletingLastPathComponent())
        }
        let m = AppModel(useMock: true, voiceMode: .scripted, outboxDirectory: dir,
                         speechCache: dir.appendingPathComponent("sp"), systemAudioControls: false)
        await m.signIn(address: AppModel.demoAddress, phoneName: "T"); await m.finishSetup(allowNotifications: false)
        XCTAssertFalse(m.workspaces.isEmpty, "a phone that is not paired has nobody to ask")
        return (m, try XCTUnwrap(m.relayClient as? MockRelay))
    }

    @MainActor
    func testAFoundTicketJoinsAndOpensWithItsTitleAtOnce() async throws {
        let (m, mock) = try await model()
        await m.findOnComputers("flower supplier")
        let hits = m.foundElsewhere("flower  supplier", shown: ChatSearchResult())
        XCTAssertEqual(hits.map(\.ticket), ["t_flower8", "t_compare5"])
        XCTAssertEqual(m.ticketFind?.places[MockRelay.pilatus], .answered)
        XCTAssertEqual(m.ticketFind?.places[MockRelay.reports], .off)
        XCTAssertNil(m.ticket(MockRelay.pilatus, "t_flower8"))
        m.openFound(try XCTUnwrap(hits.first))
        XCTAssertEqual(m.path, [.ticket(workspace: MockRelay.pilatus, ticket: "t_flower8")])
        let t = try XCTUnwrap(m.ticket(MockRelay.pilatus, "t_flower8"))
        XCTAssertEqual(t.displayTitle, "Flower order 2025, which supplier"); XCTAssertEqual(t.key, "PIL-8")
        await m.loadTicket(workspace: MockRelay.pilatus, ticket: "t_flower8", wait: .milliseconds(50))
        let loads = await mock.requests.filter { $0.load == true }.map(\.ticket)
        XCTAssertEqual(loads, ["t_flower8"], "opening it asks the computer for the page")
        XCTAssertNotNil(m.ticket(MockRelay.pilatus, "t_flower8"))
    }

    @MainActor
    func testLeavingWhileAComputerIsAskedNeverCallsItSilent() async throws {
        let (m, mock) = try await model()
        await mock.setFindSilent([MockRelay.pilatus])
        let ask = Task { await m.findOnComputers("flower") }
        for _ in 0..<200 where m.ticketFind?.places[MockRelay.pilatus] != .asking { try await Task.sleep(for: .milliseconds(10)) }
        XCTAssertEqual(m.ticketFind?.places[MockRelay.pilatus], .asking)
        ask.cancel(); await ask.value
        XCTAssertEqual(m.ticketFind?.places[MockRelay.pilatus], .asking)
        await mock.setFindSilent([])
        await m.findOnComputers("flower")
        XCTAssertEqual(m.ticketFind?.places[MockRelay.pilatus], .answered, "back on the search: asked again")
    }

    @MainActor
    func testASilentComputerIsNamedAndTheSameWordsAreNotAskedTwice() async throws {
        let (m, mock) = try await model()
        await mock.setFindSilent([MockRelay.pilatus])
        await m.findOnComputers("flower", wait: .milliseconds(50))
        XCTAssertEqual(m.ticketFind?.places[MockRelay.pilatus], .silent)
        await m.findOnComputers("flower", wait: .milliseconds(50))
        var asked = await mock.requests.filter { $0.find != nil }.count
        XCTAssertEqual(asked, 1)
        await mock.setFindSilent([])
        await m.findOnComputers("flower", again: true)
        asked = await mock.requests.filter { $0.find != nil }.count
        XCTAssertEqual(asked, 2, "Try again asks")
        XCTAssertEqual(m.ticketFind?.places[MockRelay.pilatus], .answered)
    }
}
