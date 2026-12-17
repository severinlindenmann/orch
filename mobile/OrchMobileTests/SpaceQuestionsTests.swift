import XCTest
@testable import OrchMobile

/// ORCH-4413 (Space Review 2): the open questions of a Space's tickets are ONE row per Space on the workspace screen
/// ("World Trip 2027", "3 waiting"), and leave the one-row-per-ticket question rows.
final class SpaceQuestionsTests: XCTestCase {
    private let trip = SpaceRef(id: "s_trip27", name: "World Trip 2027")
    private let house = SpaceRef(id: "s_house1", name: "House")

    private func question(_ id: String, from ws: String = "w1", ticket: String? = "t1", at: String, space: SpaceRef? = nil,
                          review: Bool = false) -> Question {
        var body = QuestionBody(questionId: id, title: "Ticket \(ticket ?? "-")", text: "OK \(id)?",
                                options: review ? ["accept", "changes"] : ["Yes", "No"], recommended: nil, review: review ? true : nil)
        body.space = space
        return Question(message: QuestionMessage(schema: "orch.msg/1", id: id, from: ws, to: "phones", type: "question",
                                                 createdAt: at, ticket: ticket, body: body), workspaceName: ws)
    }

    func testOneRowPerSpaceOldestFirstWithItsCount() {
        let qs = [question("a", ticket: "t1", at: "2026-12-17T10:00:00Z", space: trip),
                  question("b", ticket: "t2", at: "2026-12-17T09:00:00Z", space: trip),
                  question("c", ticket: "t3", at: "2026-12-17T08:00:00Z", space: house),
                  question("d", ticket: "t4", at: "2026-12-17T07:00:00Z"),
                  question("e", from: "w2", ticket: "t5", at: "2026-12-17T06:00:00Z", space: trip),
                  question("r", ticket: "t1", at: "2026-12-17T05:00:00Z", space: trip, review: true)]
        let rows = SpaceQuestionRules.rows(qs, answers: [:], workspace: "w1")
        XCTAssertEqual(rows.map(\.space.name), ["House", "World Trip 2027"], "the Space waiting longest first")
        XCTAssertEqual(rows[1].questions.map(\.id), ["b", "a"], "oldest first; another workspace and the review question stay out")
        XCTAssertEqual(SpaceQuestionRules.waiting(rows[1].questions.count), "2 waiting")
        XCTAssertEqual(SpaceQuestionRules.spoken(rows[1]), "World Trip 2027, 2 questions wait for you")
        XCTAssertEqual(SpaceQuestionRules.spoken(rows[0]), "House, 1 question waits for you")
        // answered questions leave the row; the last one answered takes the row away
        XCTAssertEqual(SpaceQuestionRules.rows(qs, answers: ["c": "Yes", "a": "No"], workspace: "w1").map(\.questions).map { $0.map(\.id) }, [["b"]])
        XCTAssertEqual(SpaceQuestionRules.questions(qs, answers: [:], workspace: "w1", space: "s_house1").map(\.id), ["c"])
        XCTAssertEqual(SpaceQuestionRules.questions(qs, answers: [:], workspace: "w1", space: "s_other1").count, 0)
    }

    func testASpaceQuestionHasNoRowOfItsOwnOnTheWorkspaceScreen() {
        let qs = [question("a", ticket: "t1", at: "2026-12-17T10:00:00Z", space: trip),
                  question("d", ticket: "t4", at: "2026-12-17T07:00:00Z")]
        XCTAssertEqual(WorkspaceChatsRules.questionsWithoutRow(qs, answers: [:], workspace: "w1", rows: []).map(\.id), ["d"])
    }

    func testARenamedSpaceShowsItsNewestName() {
        let qs = [question("a", ticket: "t1", at: "2026-12-17T08:00:00Z", space: trip),
                  question("b", ticket: "t2", at: "2026-12-17T09:00:00Z", space: SpaceRef(id: "s_trip27", name: "Trip 2027"))]
        XCTAssertEqual(SpaceQuestionRules.rows(qs, answers: [:], workspace: "w1").map(\.space.name), ["Trip 2027"])
    }

    func testTheSpaceIsReadForgivingly() throws {
        func body(_ space: String) throws -> QuestionBody {
            let json = #"{"question_id": "q1", "text": "OK?", "options": ["Yes", "No"], "space": "# + space + "}"
            return try JSONCoding.decoder.decode(QuestionBody.self, from: Data(json.utf8))
        }
        XCTAssertEqual(try body(#"{"id": "s_trip27", "name": " World Trip 2027 "}"#).space, trip)
        XCTAssertNil(try body(#""World Trip""#).space, "a wrong type leaves the question as before")
        XCTAssertNil(try body(#"{"id": "trip", "name": "World Trip"}"#).space, "an id the workspace never makes")
        XCTAssertNil(try body(#"{"id": "s_trip27", "name": "World\nTrip"}"#).space, "a name of two lines")
        XCTAssertNil(try body(#"{"id": "s_trip27", "name": "  "}"#).space)
        XCTAssertNil(try body("{\"id\": \"s_trip27\", \"name\": \"" + String(repeating: "x", count: 81) + "\"}").space)
        let none = try JSONCoding.decoder.decode(QuestionBody.self, from: Data(#"{"question_id": "q1", "text": "OK?", "options": ["Yes"]}"#.utf8))
        XCTAssertNil(none.space)
    }

    func testTheSpaceScreenHasItsOwnRoute() {
        XCTAssertEqual(PerfLog.screenName(tab: .chats, route: .space(workspace: "w1", id: "s_trip27")), "space questions")
    }
}
