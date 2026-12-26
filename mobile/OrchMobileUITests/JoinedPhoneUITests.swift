import XCTest

/// Where Hide and Read all, General chat and the walk through the app meet (ORCH-6215, ORCH-6216, ORCH-6217), tapped
/// against the mock relay. Pictures stay in the result bundle.
@MainActor final class JoinedPhoneUITests: XCTestCase {
    override func setUp() { continueAfterFailure = false }
    private let ws = "ws_pilatus001"

    private func launch(_ extra: [String], reset: Bool = true) -> XCUIApplication {
        let app = XCUIApplication()
        app.launchArguments += (reset ? ["-resetState", "YES"] : []) + ["-relayMode", "mock", "-homeTab", "chats", "-seedPaired", "YES", "-uitest", "-mockGeneral", "YES"] + extra
        app.launch()
        return app
    }
    private func el(_ app: XCUIApplication, _ id: String) -> XCUIElement { app.descendants(matching: .any)[id].firstMatch }
    private func text(_ app: XCUIApplication, _ words: String) -> XCUIElement {
        app.staticTexts.matching(NSPredicate(format: "label CONTAINS %@", words)).firstMatch
    }
    private func shot(_ app: XCUIApplication, _ name: String) {
        sleep(1)
        let a = XCTAttachment(screenshot: app.screenshot()); a.name = name; a.lifetime = .keepAlways; add(a)
    }

    /// 392 messages: the chat starts with a few, passes the length from which it is laid out lazily while scrolling up,
    /// and still reaches its first day without a jump back to the end.
    func testALongGeneralChatIsReachedToItsFirstDay() {
        let app = launch(["-mockGeneralLong", "YES", "-open", "general:\(ws)"])
        XCTAssertTrue(el(app, "composer-field").waitForExistence(timeout: 20))
        let list = el(app, "conversation-view"), oldest = text(app, "of day 10 is saved")
        for _ in 0..<60 where !(oldest.exists && oldest.isHittable) { list.swipeDown(velocity: .fast) }
        XCTAssertTrue(oldest.isHittable, "the first day is reached")
        XCTAssertTrue(el(app, "jump-latest").exists, "growing never jumped to the end")
        shot(app, "joined-long-general-first-day")
        el(app, "jump-latest").tap()
        XCTAssertTrue(el(app, "jump-latest").waitForNonExistence(timeout: 10), "one tap back to the newest message")
    }

    /// Archive after 3 days, then: a search finds an archived message and opens its day; a ticket named in a message
    /// under Older messages opens, and Back returns to that day.
    func testAnArchivedMessageIsFoundAndItsTicketLinkOpens() {
        var app = launch(["-startTab", "settings"])
        let toggle = el(app, "auto-archive")
        XCTAssertTrue(toggle.waitForExistence(timeout: 20))
        app.revealWhole(toggle, margin: 100); toggle.tap()
        let days = el(app, "auto-archive-days")
        XCTAssertTrue(days.waitForExistence(timeout: 5)); app.revealWhole(days, margin: 100); days.tap()
        let three = el(app, "auto-archive-3")
        XCTAssertTrue(three.waitForExistence(timeout: 5)); three.tap()
        app.terminate()

        app = launch([], reset: false)
        let search = app.textFields["chat-search"]
        XCTAssertTrue(search.waitForExistence(timeout: 20)); search.tap(); search.typeText("step 6 of day 10")
        let hit = app.buttons.matching(NSPredicate(format: "label CONTAINS 'step 6 of day 10'")).firstMatch
        XCTAssertTrue(hit.waitForExistence(timeout: 10)); shot(app, "joined-search-archived"); hit.tap()
        XCTAssertTrue(app.buttons["Back to chat"].firstMatch.waitForExistence(timeout: 10), "its day, to read")
        XCTAssertTrue(text(app, "of day 10 is saved").waitForExistence(timeout: 5)); shot(app, "joined-search-archived-day")
        app.terminate()

        app = launch(["-open", "general:\(ws)"], reset: false)
        let clock = el(app, "chat-history")
        XCTAssertTrue(clock.waitForExistence(timeout: 20)); clock.tap()
        let day = app.descendants(matching: .any).matching(NSPredicate(format: "identifier BEGINSWITH 'history-day-'"))
        XCTAssertTrue(day.firstMatch.waitForExistence(timeout: 10)); day.firstMatch.tap()
        let chip = app.buttons["chip-PIL-12"].firstMatch
        XCTAssertTrue(chip.waitForExistence(timeout: 10)); app.revealWhole(chip); shot(app, "joined-old-day-link"); chip.tap()
        XCTAssertTrue(el(app, "chat-info").waitForExistence(timeout: 10))
        XCTAssertTrue(app.buttons["Ticket info"].firstMatch.waitForExistence(timeout: 10), "the ticket opens in front, not under the sheet")
        shot(app, "joined-old-day-ticket")
    }
}
