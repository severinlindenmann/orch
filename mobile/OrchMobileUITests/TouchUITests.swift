import XCTest

/// ORCH-4236 (iPhone smooth 1b, touch that works): swipe back from the screen edge in a chat and a group room, a scroll
/// that starts on a voice memo, the keyboard while an answer sends, tap to record.
/// An extension of ConversationUITests so it runs in the pull request's UI smoke set (mobile.yml).
extension ConversationUITests {
    private func touchApp(_ extra: [String]) -> XCUIApplication {
        let app = XCUIApplication()
        app.launchArguments += ["-resetState", "YES", "-relayMode", "mock", "-homeTab", "chats", "-seedPaired", "YES", "-fakeVoice", "YES"] + extra
        app.launch()
        return app
    }
    private func any(_ app: XCUIApplication, _ id: String) -> XCUIElement { app.descendants(matching: .any)[id].firstMatch }
    private func need(_ app: XCUIApplication, _ e: XCUIElement, _ what: String, timeout: TimeInterval = 20) {
        if !e.waitForExistence(timeout: timeout) { XCTFail("\(what) missing. Screen: " + String(app.debugDescription.prefix(3500))) }
    }
    private func gone(_ e: XCUIElement, timeout: TimeInterval = 10) -> Bool {
        let away = XCTNSPredicateExpectation(predicate: NSPredicate(format: "exists == false"), object: e)
        return XCTWaiter.wait(for: [away], timeout: timeout) == .completed
    }
    /// A finger from the very left edge across the screen, as a person goes back.
    private func swipeFromLeftEdge(_ app: XCUIApplication) {
        let start = app.coordinate(withNormalizedOffset: CGVector(dx: 0, dy: 0.5)).withOffset(CGVector(dx: 2, dy: 0))
        let end = app.coordinate(withNormalizedOffset: CGVector(dx: 0.9, dy: 0.5))
        start.press(forDuration: 0.05, thenDragTo: end, withVelocity: .default, thenHoldForDuration: 0.1)
    }
    private func openGeneral(_ app: XCUIApplication) {
        let general = app.buttons["general-ws_pilatus001"]
        need(app, general, "General on the workspace page", timeout: 15)
        general.tap()
        need(app, any(app, "composer-field"), "the General chat")
    }

    func testSwipeBackFromEdgeLeavesTheChat() {
        let app = touchApp(["-openChat", "ws_pilatus001"])
        openGeneral(app)
        let chat = any(app, "conversation-view")
        need(app, chat, "the chat screen")
        swipeFromLeftEdge(app)
        XCTAssertTrue(gone(chat), "the edge swipe leaves the chat")
        XCTAssertTrue(app.buttons["general-ws_pilatus001"].waitForExistence(timeout: 5), "back on the workspace page")
    }

    func testSwipeBackFromEdgeLeavesTheGroupRoom() {
        let app = touchApp(["-mockGroups", "YES", "-mockLongGroup", "YES"])   // the group GroupRoomScrollUITests opens
        need(app, any(app, "chat-search"), "the Workspaces list", timeout: 15)
        app.openWorkspace("ws_finance001")
        let row = any(app, "group-13-ws_finance001-grp_t_cartax2027")
        need(app, row, "the group row")
        for _ in 0..<8 where !row.isHittable { app.swipeUp() }
        row.tap()
        let members = any(app, "group-members")
        need(app, members, "the group room")
        swipeFromLeftEdge(app)
        XCTAssertTrue(gone(members), "the edge swipe leaves the group room")
        XCTAssertTrue(row.waitForExistence(timeout: 5), "back on the workspace page")
    }

    func testTapToRecordStartsAndTapSends() {
        let app = touchApp(["-openChat", "ws_pilatus001"])
        openGeneral(app)
        let mic = any(app, "composer-mic")
        need(app, mic, "composer-mic")
        mic.tap()
        // A tap records hands-free at once: the recording row with Send (where the mic was) shows, no "Hold to record".
        let send = app.buttons["rec-send"]
        need(app, send, "the recording row after a tap", timeout: 10)
        XCTAssertFalse(app.staticTexts["Hold to record"].exists, "a tap records, it is not told to hold")
        XCTAssertTrue(app.buttons["rec-pause"].exists, "still recording after the finger left")
        sleep(2)
        send.tap()
        need(app, any(app, "voice-play"), "the voice note bubble after the second tap")
    }

    func testScrollThatStartsOnAVoiceMemoScrolls() {
        let app = touchApp(["-openChat", "ws_pilatus001"])
        openGeneral(app)
        // Messages above and under the memo, so the chat is longer than the screen on both sides of it.
        let field = any(app, "composer-field")
        need(app, field, "composer-field")
        for n in 1...4 {
            field.tap(); field.typeText("Line \(n) above the memo")
            any(app, "composer-send").tap()
        }
        let mic = any(app, "composer-mic")
        need(app, mic, "composer-mic")
        mic.press(forDuration: 1.6)
        need(app, any(app, "voice-play"), "the voice note bubble")
        for n in 1...6 {
            field.tap(); field.typeText("Line \(n) under the memo")
            any(app, "composer-send").tap()
        }
        let chat = any(app, "conversation-view")
        if app.keyboards.firstMatch.exists { chat.swipeDown() }   // the first swipe may only close the keyboard
        let seek = any(app, "voice-seek")
        need(app, seek, "the memo's waveform")
        // Short drags at the left edge, beside the bubbles: a whole swipe goes past the memo and back again, now that the
        // chat also holds its earlier days (ORCH-6216).
        for _ in 0..<12 where !(seek.isHittable && seek.frame.midY > app.frame.height * 0.3 && seek.frame.midY < app.frame.height * 0.6) {
            let from = chat.coordinate(withNormalizedOffset: CGVector(dx: 0.05, dy: 0.3))
            from.press(forDuration: 0.05, thenDragTo: from.withOffset(CGVector(dx: 0, dy: seek.frame.midY > app.frame.height * 0.6 ? -110 : 110)),
                       withVelocity: .default, thenHoldForDuration: 0.2)
        }
        XCTAssertTrue(seek.isHittable, "the waveform is on screen")
        let before = seek.frame.minY, position = seek.value as? String
        // A finger that lands on the waveform and goes up scrolls the chat; the memo's position stays. Up, not down:
        // the chat starts with "fresh start" just above the four lines, so it may already sit at its top (CI, 16 Dec),
        // while the six lines under the memo always leave room to scroll that way.
        let start = seek.coordinate(withNormalizedOffset: CGVector(dx: 0.5, dy: 0.5))
        start.press(forDuration: 0.05, thenDragTo: start.withOffset(CGVector(dx: 0, dy: -150)), withVelocity: .default, thenHoldForDuration: 0.2)
        XCTAssertGreaterThan(before - seek.frame.minY, 60, "the chat scrolled under the finger")
        XCTAssertEqual(seek.value as? String, position, "a vertical swipe does not move the memo's position")
    }

    func testKeyboardStaysWhileAnAnswerSends() {
        // A slow relay (1.2 s a call) makes the answer's send long enough to see the field while it runs.
        let app = touchApp(["-mockReview", "YES", "-openChat", "ws_pilatus001", "-openTicket", "t_reviewfish", "-mockLatencyMs", "1200"])
        let changes = app.buttons["review-changes"]
        need(app, changes, "the review bar", timeout: 30)
        changes.tap()
        XCTAssertTrue(app.keyboards.firstMatch.waitForExistence(timeout: 5), "the keyboard opens for the change note")
        let field = any(app, "composer-field")
        field.typeText("Make the heading blue")
        app.buttons["composer-send"].tap()
        XCTAssertTrue(field.isEnabled, "the field stays enabled while the answer sends")
        XCTAssertTrue(app.keyboards.firstMatch.exists, "the keyboard stays while the answer sends")
        XCTAssertTrue(gone(any(app, "review-bar"), timeout: 20), "the answer went through")
        XCTAssertTrue(app.keyboards.firstMatch.exists, "the keyboard is still there after the send")
    }
}
