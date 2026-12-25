import XCTest
@testable import OrchMobile

/// ORCH-5781: "Needs your OK" counts the questions of the feed (requests) like the older ones: the filter and its count,
/// the row's words, the banner in the chat and the header. Answered, expired and taken-back ones do not count. Only what
/// the app had before the fix is called here, so the same file shows the fault on the older code.
final class FeedCountsTests: XCTestCase {
    private let ws = "ws_pilatus001", ticket = "t_7k3f9q"
    private let now = ISO8601DateFormatter().date(from: "2026-12-24T10:00:00Z")!

    private func request(_ id: String, inTicket: Bool = true, state: String? = nil, expires: String? = nil,
                         subtype: String = "question", options: [String] = ["yes", "no"]) -> RequestCard {
        var rq: [String: JSONValue] = [
            "options": .array(options.map { .object(["id": .string($0), "label": .string($0)]) }), "respondents": .array([.string("human:owner")])]
        if let expires { rq["expires_at"] = .string(expires) }
        var m: [String: JSONValue] = [
            "schema": .string(V2.schema), "id": .string(id), "from": .string(ws), "to": .string("person"),
            "chat": .string(inTicket ? V2.chatId(workspace: ws, ticket: ticket) : V2.generalChat(ws)),
            "created_at": .string("2026-12-24T09:00:00Z"), "kind": .string("request"), "subtype": .string(subtype),
            "summary": .string("Send the list?"), "request": .object(rq)]
        if inTicket { m["ticket"] = .object(["id": .string(ticket), "owner": .string(ws)]) }
        return RequestCard(message: V2Message(PhoneItem(message: .object(m), workspaceName: "Pilatus"))!,
                           state: state.map { V2ItemState(value: $0, rev: 1, where_: "phone", at: "2026-12-24T09:30:00Z", fromRelay: true) })
    }
    private func inputs(_ requests: [RequestCard]) -> ConversationInputs {
        let page = TicketUpdate(id: "m_page000000000001", workspace: ws, workspaceName: "Pilatus", ticket: ticket, kind: "note", title: "Plant list",
                                text: "", replyTo: nil, at: "2026-12-24T09:00:00Z", key: "PIL-13",
                                ticketView: TicketSnapshot(title: "Plant list", status: "waiting", running: false))
        return ConversationInputs(
            workspaces: [Workspace(id: ws, name: "Pilatus", description: nil, tags: [], online: true, lastSeen: nil, openQuestions: 0)],
            tickets: TicketBuilder.build(updates: [page], questions: [], answers: [:]), now: now, requests: requests)
    }
    private func items(_ requests: [RequestCard]) -> [ConvItem] {
        ConversationBuilder.items(.topic(workspace: ws, ticket: ticket), inputs(requests))
    }
    private var closed: [RequestCard] {
        [request("m_answered00000001", state: "answered"), request("m_expired000000001", state: "expired"),
         request("m_takenback0000001", state: "taken_back"), request("m_pastdate00000001", expires: "2026-12-01T00:00:00Z")]
    }

    func testTheFilterAndTheRowCountFeedQuestions() throws {
        let open = [request("m_open000000000001"), request("m_open000000000002", inTicket: false)]
        let summaries = ConversationBuilder.summaries(inputs(open + closed), read: ReadState())
        XCTAssertEqual(summaries.first?.openQuestions, 2, "one in the ticket, one in General; the closed ones do not count")
        XCTAssertEqual(WorkspacesListRules.filtered(summaries, .needsYou).map(\.id), [ws])
        XCTAssertEqual(ChatsRowRules.needsYouSpoken(try XCTUnwrap(summaries.first).openQuestions), "2 questions need your OK")
        let done = ConversationBuilder.summaries(inputs(closed), read: ReadState())
        XCTAssertEqual(done.first?.openQuestions, 0)
        XCTAssertTrue(WorkspacesListRules.filtered(done, .needsYou).isEmpty)
    }

    func testAReviewRoundIsNoQuestion() {
        let review = request("m_review0000000001", subtype: "review", options: ["accept", "changes"])
        XCTAssertEqual(ConversationBuilder.summaries(inputs([review]), read: ReadState()).first?.openQuestions, 0)
        XCTAssertTrue(ConversationRules.openQuestionIds(in: items([review])).isEmpty, "the Review bar has those")
    }

    func testTheBannerAndThePositionCountFeedQuestions() {
        let its = items([request("m_open000000000001"), request("m_open000000000002")] + closed)
        XCTAssertEqual(ConversationRules.openQuestionIds(in: its), ["m_open000000000001", "m_open000000000002"])
        XCTAssertEqual(ConversationRules.questionsBanner(in: its), "2 questions")
        XCTAssertEqual(ConversationRules.openPosition(of: "m_open000000000002", in: its)?.n, 2)
        XCTAssertNil(ConversationRules.openPosition(of: "m_answered00000001", in: its))
        XCTAssertNil(ConversationRules.questionsBanner(in: items(closed)))
    }

    func testTheHeaderIsQuietWhileTheCardAsks() {
        let its = items([request("m_open000000000001")])
        XCTAssertNil(ConversationRules.headerStatus(.waitingOnYou, openQuestions: ConversationRules.openQuestionIds(in: its).count, reviewBar: false),
                     "the open card says it already")
    }
}
