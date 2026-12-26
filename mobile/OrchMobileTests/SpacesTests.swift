import XCTest
@testable import OrchMobile

/// ORCH-4228: a workspace's open Spaces, their chat and what needs the person in them.
@MainActor
final class SpacesTests: XCTestCase {
    private let trip = SpaceRef(id: "s_trip27", name: "World Trip 2027")

    private func question(_ id: String = "m_q1", key: String? = "TRIP-3", at: String = "2026-12-25T10:00:00Z", text: String = "Rail or bus?") -> ConvItem {
        var body = QuestionBody(questionId: "q1", title: "Peru", text: text, options: ["Rail", "Bus"], recommended: nil)
        body.space = trip
        var item = ConvItem(id: id, at: at, side: .them, kind: .question, text: text)
        item.question = Question(message: QuestionMessage(schema: "orch.msg/1", id: id, from: "ws_a", to: "phones", type: "question", createdAt: at,
                                                          ticket: "t_3", body: body, key: key), workspaceName: "A")
        return item
    }
    private func line(_ id: String, _ at: String, _ text: String, from: String? = "Lead helper") -> ConvItem {
        var item = ConvItem(id: id, at: at, side: from == nil ? .me : .them, text: text)
        item.sender = from
        return item
    }

    private func workspace(_ spaces: String?) throws -> Workspace {
        let extra = spaces.map { #", "spaces": "# + $0 } ?? ""
        let json = #"{"id": "ws_a", "name": "A", "tags": [], "online": true, "open_questions": 0"# + extra + "}"
        return try JSONCoding.decoder.decode(Workspace.self, from: Data(json.utf8))
    }

    func testTheListIsReadForgivingly() throws {
        XCTAssertNil(try workspace(nil).spaces, "an older relay sends none")
        let w = try workspace(#"""
        [{"id": "s_trip27", "name": "World Trip 2027", "icon": "🌍", "goal": "Ten weeks", "ends": "2027-09-30", "open": 4, "done": 2, "working": 1, "chat": "t_lead01"},
         {"id": "trip", "name": "Bad id", "open": 0, "done": 0, "working": 0}, {"id": "s_house1"}, "x",
         {"id": "s_trip27", "name": "Twice", "open": 0, "done": 0, "working": 0},
         {"id": "s_house2", "name": "House", "open": 0, "done": 0, "working": 0, "chat": "a|b", "later": true}]
        """#)
        XCTAssertEqual(w.spaces?.map(\.name), ["World Trip 2027", "House"])
        XCTAssertEqual(w.spaces?.first, WorkspaceSpace(id: "s_trip27", name: "World Trip 2027", icon: "🌍", goal: "Ten weeks", ends: "2027-09-30",
                                                       open: 4, done: 2, working: 1, chat: "t_lead01"))
        XCTAssertNil(w.spaces?.last?.chat)
        XCTAssertEqual(try JSONCoding.decoder.decode(Workspace.self, from: JSONCoding.encoder.encode(w)), w, "the phone's kept copy")
        XCTAssertEqual(SpaceRules.chatKeys([w]), ["ws_a|t_lead01"])
    }

    func testTheWordsOfARowAndTheHead() {
        XCTAssertEqual(SpaceRules.status(waiting: 2, working: 3, reachable: true).words, "2 waiting")
        XCTAssertEqual(SpaceRules.status(waiting: 0, working: 1, reachable: true).words, "1 helper working")
        XCTAssertEqual(SpaceRules.status(waiting: 0, working: 0, reachable: true).words, "Nothing waits")
        XCTAssertEqual(SpaceRules.status(waiting: 2, working: 0, reachable: false).words, "Computer not reachable")
        let now = ConversationRules.date("2027-01-02T12:00:00Z")!
        var s = WorkspaceSpace(id: "s_trip27", name: "Trip", ends: "2027-01-15", open: 9, done: 5, working: 3)
        XCTAssertEqual(SpaceRules.facts(s, now: now), ["Ends 15 Jan", "9 open", "5 done", "3 helpers working"])
        s.ends = "2028-03-01"; s.open = 0; s.done = 0; s.working = 0
        XCTAssertEqual(SpaceRules.facts(s, now: now), ["Ends 1 Mar 2028"])
        XCTAssertNil(SpaceRules.day("2027-13-40", now: now))
        XCTAssertEqual(SpaceRules.leadLine(working: true, reachable: true), "Lead helper · working…")
    }

    func testAQuestionShowsOnceInTheChat() {
        let lines = [line("a", "2026-12-25T09:00:00Z", "Hello"),
                     line("r", "2026-12-25T10:00:01Z", "TRIP-3 Peru asks: Rail  or bus?", from: "orch"),
                     line("s", "2026-12-25T10:00:02Z", "TRIP-3 Peru asks: Something else?", from: "orch"),
                     line("l", "2026-12-25T10:00:03Z", "TRIP-3 Peru asks: Rail or bus?")]
        let open = SpaceRules.items(lines: lines, asked: [.init(item: question(), isOpen: true)])
        XCTAssertEqual(open.map(\.id), ["a", "m_q1", "s", "l"], "only orch's own line about this question goes")
        let closed = SpaceRules.items(lines: lines, asked: [.init(item: question(), isOpen: false)])
        XCTAssertEqual(closed.map(\.id), ["a", "r", "s", "l"], "closed another way: its line stays")
        var answered = question(at: "2026-12-25T08:00:00Z"); answered.answer = "Rail"
        XCTAssertEqual(SpaceRules.items(lines: lines, asked: [.init(item: answered, isOpen: false)]).count, 4, "older than the chat's lines")
    }

    func testAFinishedReportNamesItsTicket() {
        let done = SpaceRules.finished(line("f", "2026-12-25T11:00:00Z", "TRIP-4 Book the flight is finished and in Review (4 of 4 steps done).", from: "orch"))
        XCTAssertEqual(done.label, "Finished")
        XCTAssertEqual(done.text, "TRIP-4 · Book the flight\nIt is finished and in Review (4 of 4 steps done).")
        let said = line("g", "2026-12-25T11:00:00Z", "TRIP-4 Book the flight is finished and in Done.")
        XCTAssertEqual(SpaceRules.finished(said), said, "the lead's own words stay")
    }

    func testTheChatOfASpaceIsNoRowAmongTheChats() {
        let w = Workspace(id: "ws_a", name: "A", description: nil, tags: [], online: true, openQuestions: 0)
        func ticket(_ t: String) -> TicketUpdate {
            TicketUpdate(id: "m_" + t, workspace: "ws_a", workspaceName: "A", ticket: t, kind: "note", title: t, text: "x", replyTo: nil,
                         at: "2026-12-25T10:00:00Z", ticketView: TicketSnapshot(title: t, status: "open"))
        }
        let tickets = TicketBuilder.build(updates: [ticket("t_lead01"), ticket("t_other1")], questions: [], answers: [:])
        var d = ConversationInputs(workspaces: [w], tickets: tickets)
        XCTAssertEqual(ConversationBuilder.topics(workspace: "ws_a", d, read: ReadState()).count, 2)
        d.spaceChats = ["ws_a|t_lead01"]
        XCTAssertEqual(ConversationBuilder.topics(workspace: "ws_a", d, read: ReadState()).compactMap(\.id.ticket), ["t_other1"])
    }

    func testARequestFromTheFeedNamesItsSpace() throws {
        func request(_ body: String) throws -> RequestCard {
            let json = #"{"schema": "orch.msg/2", "id": "m_req1", "from": "ws_a", "to": "person", "kind": "request", "subtype": "question", "summary": "Rail or bus?", "created_at": "2026-12-25T10:00:00Z", "ticket": {"id": "t_3", "owner": "ws_a", "key": "TRIP-3"}, "request": {"options": [], "respondents": ["human:owner"]}, "body": "# + body + "}"
            let message = try JSONDecoder().decode(JSONValue.self, from: Data(json.utf8))   // the raw item, its keys as sent
            return RequestCard(message: try XCTUnwrap(V2Message(PhoneItem(message: message, workspaceName: "A"))))
        }
        XCTAssertEqual(try request(#"{"question_id": "q1", "space": {"id": "s_trip27", "name": "World Trip 2027"}}"#).space, trip)
        XCTAssertNil(try request(#"{"question_id": "q1", "space": {"id": "trip", "name": "x"}}"#).space)
        XCTAssertNil(try request(#"{"question_id": "q1"}"#).space)
    }
}
