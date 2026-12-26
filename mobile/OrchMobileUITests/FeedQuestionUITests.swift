import XCTest

/// The feed's question card (`request-…`, RequestCardView) on the demo relay: own words, Undo, Discard, pictures
/// (ORCH-5780), the banner (ORCH-5781) and what waits until Accept (ORCH-5779).
final class FeedQuestionUITests: XCTestCase {
    private let ws = "ws_pilatus001"
    override func setUp() { continueAfterFailure = false }

    private func launch(_ extra: [String]) -> XCUIApplication {
        let app = XCUIApplication()
        app.launchArguments += ["-resetState", "YES", "-relayMode", "mock", "-homeTab", "chats", "-seedPaired", "YES", "-mockFeed", "YES"] + extra
        app.launch()
        return app
    }
    private func el(_ app: XCUIApplication, _ id: String) -> XCUIElement { app.descendants(matching: .any)[id].firstMatch }
    private func text(_ app: XCUIApplication, _ part: String) -> XCUIElement {
        app.staticTexts.matching(NSPredicate(format: "label CONTAINS %@", part)).firstMatch
    }
    private func shot(_ app: XCUIApplication, _ name: String) {
        let a = XCTAttachment(screenshot: app.screenshot()); a.name = name; a.lifetime = .keepAlways; add(a)
    }

    func testAnswerInOwnWords() {
        let app = launch(["-open", "topic:\(ws):t_7k3f9q"])
        let card = el(app, "request-m_mockticketq00001")   // the topic has another open question in the same form
        let own = card.buttons["request-write-own"]
        XCTAssertTrue(own.waitForExistence(timeout: 20)); app.revealWhole(own)
        XCTAssertEqual(card.staticTexts["request-title"].label, "Which name for the new column?")
        XCTAssertTrue(text(app, "Needs your OK · 2 of 2").exists, "the older question and this one")
        XCTAssertTrue(app.buttons["questions-banner"].exists, "2 questions")
        shot(app, "feed-question-open")
        own.tap()
        let field = app.textViews["composer-field"].exists ? app.textViews["composer-field"] : app.textFields["composer-field"]
        XCTAssertTrue(field.waitForExistence(timeout: 5)); field.typeText("Call it ordered_on")
        shot(app, "feed-question-own-words-typing")
        app.buttons["composer-send"].tap()
        let state = app.staticTexts["request-state"]
        XCTAssertTrue(state.waitForExistence(timeout: 10))
        XCTAssertEqual(state.label, "Answered on the phone · from the relay")
        XCTAssertTrue(text(app, "Call it ordered_on").exists, "the words stay in sight on the card")
        XCTAssertFalse(own.exists)
        XCTAssertFalse(app.buttons["questions-banner"].exists, "one question is left")
        shot(app, "feed-question-own-words-answered")
    }

    func testUndoThenDiscard() {
        let app = launch(["-undoSeconds", "6", "-open", "topic:\(ws):t_7k3f9q"])
        let option = app.buttons["request-option-order_date"], discard = el(app, "request-m_mockticketq00001").buttons["request-discard"]
        XCTAssertTrue(discard.waitForExistence(timeout: 20)); app.revealWhole(discard)
        option.tap()
        let undo = app.buttons["undo-m_mockticketq00001"]
        XCTAssertTrue(undo.waitForExistence(timeout: 5)); shot(app, "feed-question-undo")
        undo.tap()
        XCTAssertTrue(option.waitForExistence(timeout: 5), "the card asks again")
        discard.tap()
        XCTAssertTrue(undo.waitForExistence(timeout: 5), "Discard has Undo too")
        let state = app.staticTexts["request-state"]
        XCTAssertTrue(state.waitForExistence(timeout: 20))
        XCTAssertEqual(state.label, "No longer needed")
        shot(app, "feed-question-discarded")
    }

    func testAnOptionShowsItsPicture() {
        let app = launch(["-open", "topic:\(ws):t_q3sum1"])
        let choose = app.buttons["request-option-version_a"]
        XCTAssertTrue(choose.waitForExistence(timeout: 20)); app.revealWhole(choose)
        XCTAssertTrue(app.buttons["question-preview-a_bbbbbbbbbbbb"].exists)
        XCTAssertLessThanOrEqual(app.buttons["question-preview-a_bbbbbbbbbbbb"].frame.maxX, app.buttons["request-option-version_b"].frame.minX,
                                 "the picture stays in its own column")
        shot(app, "feed-question-picture")
    }

    func testWhatCameThroughTheFeedWaitsUntilAccept() {
        let app = launch(["-mockSigningKey", "YES", "-open", "workspace:\(ws)"])
        let accept = app.buttons["accept-workspace"]
        XCTAssertTrue(accept.waitForExistence(timeout: 20))
        XCTAssertTrue(text(app, "4 messages wait until you accept.").waitForExistence(timeout: 10))
        shot(app, "feed-waits-until-accept")
        accept.tap()
        XCTAssertTrue(accept.waitForNonExistence(timeout: 10))
        let general = app.buttons["general-\(ws)"]
        XCTAssertTrue(general.waitForExistence(timeout: 10)); general.tap()
        XCTAssertTrue(el(app, "request-m_mockrequest00001").waitForExistence(timeout: 15), "shown after Accept")
        shot(app, "feed-shown-after-accept")
    }
}
