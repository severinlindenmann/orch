import XCTest
@testable import OrchMobile

/// ORCH-6261: another workspace's request as tiles, and the answer that waits for Send.
final class WorkspaceRequestCardTests: XCTestCase {
    private func body(_ json: String) throws -> QuestionBody {
        try JSONCoding.decoder.decode(QuestionBody.self, from: Data(json.utf8))
    }

    func testARequestCardIsReadWithItsNotes() throws {
        let b = try body(#"{"question_id":"q1","text":"New request","options":["Do it","Answer only","Decline"],"request_card":{"title":"Kitchen asks","said":"Send the menu","notes":{"Do it":"A helper works","Answer only":"You press Send"}}}"#)
        XCTAssertEqual(b.requestCard?.title, "Kitchen asks")
        XCTAssertEqual(b.requestCard?.said, "Send the menu")
        XCTAssertEqual(b.requestCard?.notes["Answer only"], "You press Send")
        XCTAssertEqual(b.requestCard?.isAnswer, false)
    }

    func testAQuestionWithoutItOrWithABrokenOneStaysAPlainQuestion() throws {
        XCTAssertNil(try body(#"{"question_id":"q1","text":"Which day?","options":["A"]}"#).requestCard)
        XCTAssertNil(try body(#"{"question_id":"q1","text":"Which day?","options":["A"],"request_card":"x"}"#).requestCard)
    }

    func testChangeSendsTheEditedAnswerAndOtherCardsTheWordsAsTyped() {
        let answer = WorkspaceRequestCard(title: "The answer", notes: ["Send": "Exactly this"])
        XCTAssertEqual(WorkspaceRequestCard.draft(in: "The answer for Kitchen.\n\nOn Monday.\n\nBring a bag."), "On Monday.\n\nBring a bag.")
        XCTAssertEqual(WorkspaceRequestCard.ownWords("On Tuesday.", card: answer), "Send this:\nOn Tuesday.")
        XCTAssertEqual(WorkspaceRequestCard.ownWords("On Tuesday.", card: nil), "On Tuesday.")
    }
}
