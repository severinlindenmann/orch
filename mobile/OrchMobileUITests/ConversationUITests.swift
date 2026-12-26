import XCTest

/// The v3 conversation screen against MockRelay: text with receipts, a question with undo, hold-to-record, voice bubble.
final class ConversationUITests: XCTestCase {
    override func setUp() { continueAfterFailure = false }

    private func launch(_ extra: [String]) -> XCUIApplication {
        let app = XCUIApplication()
        app.launchArguments += ["-resetState", "YES", "-relayMode", "mock", "-homeTab", "chats", "-seedPaired", "YES", "-fakeVoice", "YES"] + extra
        app.launch()
        // -openChat lands on the workspace page (General row + topics): open General when that is what we asked for.
        if !extra.contains("-openTicket"), let g = Optional(app.buttons["general-ws_pilatus001"]), g.waitForExistence(timeout: 15) { g.tap() }
        return app
    }
    /// Waits for an element; on failure the message carries the screen's accessibility tree (CI logs are quiet).
    private func must(_ app: XCUIApplication, _ e: XCUIElement, _ what: String, timeout: TimeInterval = 20) {
        if !e.waitForExistence(timeout: timeout) { XCTFail("\(what) missing. Screen: " + String(app.debugDescription.prefix(3500))) }
    }
    private func el(_ app: XCUIApplication, _ id: String) -> XCUIElement { app.descendants(matching: .any)[id].firstMatch }

    func testTextSendShowsReceiptAndBubble() {
        let app = launch(["-openChat", "ws_pilatus001"])
        let field = el(app, "composer-field")
        must(app, field, "composer-field")
        field.tap(); field.typeText("Please check the totals")
        el(app, "composer-send").tap()
        XCTAssertFalse((field.value as? String ?? "").contains("totals"), "Send clears the field immediately")
        XCTAssertTrue(app.staticTexts["Please check the totals"].waitForExistence(timeout: 10), "my bubble")
        let any = ["receipt-queued", "receipt-sent", "receipt-delivered", "receipt-started"].contains { el(app, $0).waitForExistence(timeout: 5) }
        XCTAssertTrue(any, "a receipt under my bubble")
        XCTAssertFalse((field.value as? String ?? "").contains("totals"), "the field is empty again")
    }

    /// ORCH-4238: iOS (or the person) ends the app in the middle of a text; it is in the field after the next start.
    func testATypedTextIsStillThereAfterTheAppWasKilled() {
        let app = launch(["-openChat", "ws_pilatus001"])
        let field = el(app, "composer-field")
        must(app, field, "composer-field")
        field.tap(); field.typeText("Half a thought about the totals")
        Thread.sleep(forTimeInterval: 2)   // written half a second after the last letter; a busy CI Mac is slower
        app.terminate()

        let again = XCUIApplication()
        again.launchArguments += ["-relayMode", "mock", "-homeTab", "chats", "-seedPaired", "YES", "-fakeVoice", "YES", "-openChat", "ws_pilatus001"]
        again.launch()
        let general = again.buttons["general-ws_pilatus001"]
        if general.waitForExistence(timeout: 15) { general.tap() }
        let kept = el(again, "composer-field")
        must(again, kept, "composer-field after the restart")
        let there = expectation(for: NSPredicate(format: "value CONTAINS 'Half a thought about the totals'"), evaluatedWith: kept)
        wait(for: [there], timeout: 10)
        XCTAssertTrue(el(again, "composer-send").exists, "and can be sent")
    }

    func testHeaderSaysGeneralChatAndHasRoundIconActions() {
        let app = launch(["-openChat", "ws_pilatus001"])
        let title = el(app, "chat-title")
        must(app, title, "chat title")
        XCTAssertEqual(title.label, "General chat", "one name on the row, the chat and the web app (ORCH-6216)")
        let history = el(app, "chat-history"), info = el(app, "chat-info")
        must(app, history, "Older messages"); must(app, info, "Info")
        XCTAssertEqual(history.label, "Older messages")
        XCTAssertFalse(history.staticTexts["Older messages"].exists)
        XCTAssertEqual(history.frame.width, 44, accuracy: 1)
        XCTAssertEqual(history.frame.height, 44, accuracy: 1)
        XCTAssertEqual(info.frame.width, history.frame.width, accuracy: 1)
        XCTAssertEqual(info.frame.midY, history.frame.midY, accuracy: 1)
        history.tap()
        XCTAssertFalse(app.staticTexts.matching(NSPredicate(format: "label CONTAINS ' · helper'")).firstMatch.exists)
    }

    func testQuestionUndoThenAnswered() {
        let app = launch(["-openChat", "ws_pilatus001", "-openTicket", "t_7k3f9q", "-undoSeconds", "12"])   // 12 s: a busy CI Mac was slower than 6 s to tap Undo
        let timestamp = el(app, "request-option-timestamp")
        XCTAssertTrue(timestamp.waitForExistence(timeout: 20))
        timestamp.tap()
        let undo = app.buttons.matching(NSPredicate(format: "identifier BEGINSWITH 'undo-'")).firstMatch
        XCTAssertTrue(undo.waitForExistence(timeout: 5), "the undo window shows")
        XCTAssertEqual(el(app, "request-chosen").label, "TIMESTAMP", "the tapped answer shows at once, Undo under it")
        XCTAssertFalse(el(app, "request-option-date").exists, "the other options leave with the tap")
        undo.tap()
        XCTAssertTrue(el(app, "request-option-date").waitForExistence(timeout: 5), "back to the open question")
        el(app, "request-option-date").tap()
        let state = app.staticTexts["request-state"]
        XCTAssertTrue(state.waitForExistence(timeout: 30), "the card says it is answered")
        XCTAssertTrue(state.label.hasPrefix("Answered"), state.label)
        XCTAssertTrue(app.staticTexts["DATE"].exists, "with the second answer")
        XCTAssertFalse(app.staticTexts["TIMESTAMP"].exists, "the undone one was not sent")
    }

    /// ORCH-3430: under a General text the line says where it went; Move picks a place, Undo takes it back, and after the
    /// window the workspace's new line shows. An unsure text gets the Where does this go? card instead.
    func testSortedLineMoveWithUndo() {
        let app = launch(["-openChat", "ws_pilatus001", "-undoSeconds", "6"])
        let field = el(app, "composer-field")
        must(app, field, "composer-field")
        field.tap(); field.typeText("Sort the Linde booking")
        el(app, "composer-send").tap()
        let line = app.staticTexts.matching(NSPredicate(format: "identifier BEGINSWITH 'sorted-line-'")).firstMatch
        must(app, line, "the sorted line")
        XCTAssertTrue(line.label.contains("Added to Quarterly numbers"), line.label)
        let move = app.buttons.matching(NSPredicate(format: "identifier BEGINSWITH 'sorted-move-'")).firstMatch
        must(app, move, "Move")
        move.tap()
        must(app, el(app, "move-to-t_9m2x4b"), "the Move sheet offers orch's option")
        el(app, "move-to-chat").tap()
        let undo = app.buttons.matching(NSPredicate(format: "identifier BEGINSWITH 'sorted-undo-'")).firstMatch
        must(app, undo, "Undo", timeout: 5)
        XCTAssertTrue(app.staticTexts["Kept in General chat"].exists, "the line says the Move at once")
        undo.tap()
        must(app, line, "the old line is back after Undo", timeout: 5)
        XCTAssertTrue(line.label.contains("Added to Quarterly numbers"))
        move.tap()
        must(app, el(app, "move-to-t_9m2x4b"), "the Move sheet")
        el(app, "move-to-t_9m2x4b").tap()
        let moved = app.staticTexts.matching(NSPredicate(format: "label CONTAINS 'Website launch' AND label CONTAINS 'moved by you'")).firstMatch
        XCTAssertTrue(moved.waitForExistence(timeout: 20), "the workspace's new line after the window")

        field.tap(); field.typeText("Unsure about the offsite")
        el(app, "composer-send").tap()
        let card = app.descendants(matching: .any).matching(NSPredicate(format: "identifier BEGINSWITH 'sorted-card-'")).firstMatch
        must(app, card, "the Where does this go? card")
        XCTAssertTrue(app.staticTexts["Where does this go?"].exists)
        let keep = app.buttons.matching(NSPredicate(format: "identifier BEGINSWITH 'sorted-pick-' AND identifier ENDSWITH '-chat'")).firstMatch
        must(app, keep, "Keep in General chat on the card")
        keep.tap()
        XCTAssertTrue(app.buttons.matching(NSPredicate(format: "identifier BEGINSWITH 'sorted-undo-'")).firstMatch.waitForExistence(timeout: 5), "the card's pick has Undo too")
    }

    func testHoldToRecordSendsVoiceNote() {
        let app = launch(["-openChat", "ws_pilatus001"])
        let mic = el(app, "composer-mic")
        must(app, mic, "composer-mic")
        mic.press(forDuration: 1.6)
        XCTAssertTrue(el(app, "voice-play").waitForExistence(timeout: 20), "the voice note bubble appears")
    }

    func testStartedChipOpensTheTopicOncePerAck() {
        let app = launch(["-openChat", "ws_pilatus001"])
        let field = el(app, "composer-field")
        must(app, field, "composer-field")
        field.tap(); field.typeText("Start the board summary")
        el(app, "composer-send").tap()
        let chip = app.buttons.matching(NSPredicate(format: "identifier BEGINSWITH 'started-chip-'")).firstMatch
        XCTAssertTrue(chip.waitForExistence(timeout: 15), "the ack that names a ticket shows a chip")
        XCTAssertTrue(chip.label.contains("started"))
        XCTAssertEqual(app.buttons.matching(NSPredicate(format: "identifier BEGINSWITH 'started-chip-'")).count, 1, "one chip per ack")
        chip.tap()
        must(app, el(app, "composer"), "the topic screen")
        XCTAssertTrue(el(app, "chat-title").waitForExistence(timeout: 5))
    }

    func testAttachSheetOffersEveryKind() {
        let app = launch(["-openChat", "ws_pilatus001"])
        let plus = el(app, "composer-attach")
        must(app, plus, "composer-attach")
        plus.tap()
        // Camera is hidden when the device has none (Simulator); the other three are always offered.
        for kind in ["photos", "files", "location"] {
            XCTAssertTrue(el(app, "media-\(kind)").waitForExistence(timeout: 5), kind)
        }
        if UIDevice.current.userInterfaceIdiom == .phone, el(app, "media-camera").exists {
            XCTAssertTrue(el(app, "media-camera").isHittable, "a shown Camera tile is usable")
        }
    }
}
