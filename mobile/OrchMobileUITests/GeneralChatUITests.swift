import XCTest

/// General chat (ORCH-6216) against the mock relay: always first, one running chat, its old messages behind
/// "Older messages". `testShots` keeps pictures in the result bundle.
@MainActor final class GeneralChatUITests: XCTestCase {
    override func setUp() { continueAfterFailure = false }
    private let row = "general-ws_pilatus001"

    private func launch(_ extra: [String], reset: Bool = true) -> XCUIApplication {
        let app = XCUIApplication()
        app.launchArguments += (reset ? ["-resetState", "YES"] : []) + ["-relayMode", "mock", "-homeTab", "chats", "-seedPaired", "YES", "-uitest", "-mockGeneral", "YES"] + extra
        app.launch()
        return app
    }
    private func el(_ app: XCUIApplication, _ id: String) -> XCUIElement { app.descendants(matching: .any)[id].firstMatch }
    private func shot(_ app: XCUIApplication, _ name: String) {
        sleep(1)
        let a = XCTAttachment(screenshot: app.screenshot()); a.name = name; a.lifetime = .keepAlways; add(a)
    }

    func testGeneralIsFirstAndCannotBeArchived() {
        let app = launch(["-mockSpaces", "YES", "-openChat", "ws_pilatus001"])
        let general = app.buttons[row]
        XCTAssertTrue(general.waitForExistence(timeout: 20))
        XCTAssertTrue(general.label.contains("General chat"), general.label)
        for id in ["space-", "ticket-"] {
            let other = app.descendants(matching: .any).matching(NSPredicate(format: "identifier BEGINSWITH %@", id)).firstMatch
            if other.exists { XCTAssertLessThan(general.frame.minY, other.frame.minY, "above every \(id) row") }
        }
        general.swipeLeft()
        XCTAssertFalse(app.buttons["Archive"].waitForExistence(timeout: 2), "it is always there")
        XCTAssertFalse(app.buttons["Delete"].exists)
    }

    func testScrollingBackKeepsThePlace() {
        let app = launch(["-open", "general:ws_pilatus001"])
        XCTAssertTrue(el(app, "composer-field").waitForExistence(timeout: 20))
        XCTAssertTrue(app.staticTexts["48 so far, 6 more than last year."].firstMatch.waitForExistence(timeout: 10), "it opens at its newest message")
        // (the list behind the chat has the same words as its preview: one of the two must be on screen)
        let newest = app.staticTexts.matching(NSPredicate(format: "label == '48 so far, 6 more than last year.'"))
        XCTAssertTrue(newest.allElementsBoundByIndex.contains { $0.isHittable }, "and that message is on screen, not below the box")
        XCTAssertFalse(el(app, "jump-latest").exists)
        let list = el(app, "conversation-view")
        // yesterday's messages are in the same chat, no other screen is needed
        let older = app.staticTexts.matching(NSPredicate(format: "label CONTAINS 'of day 1 is saved'")).firstMatch
        for _ in 0..<8 where !(older.exists && older.isHittable) { list.swipeDown() }
        XCTAssertTrue(older.isHittable, "yesterday is reached by scrolling")
        // and what is above the first 60 joins without a tap
        // (the chat's very first message: a swipe on a busy Mac can go past a later one, which then lies below the screen for good)
        let oldest = app.staticTexts.matching(NSPredicate(format: "label CONTAINS 'I can answer your phone'"))
        func atTheTop() -> Bool { oldest.allElementsBoundByIndex.contains { $0.isHittable } }
        for _ in 0..<40 where !atTheTop() { list.swipeDown() }
        XCTAssertTrue(atTheTop(), "the first day is reached too")
        XCTAssertTrue(el(app, "jump-latest").exists, "still scrolled up: growing never jumped to the end")
    }

    func testOldMessagesMoveToOlderMessages() {
        var app = launch(["-startTab", "settings"])
        let toggle = el(app, "auto-archive")
        XCTAssertTrue(toggle.waitForExistence(timeout: 20))
        app.revealWhole(toggle, margin: 100); toggle.tap()
        let days = el(app, "auto-archive-days")
        XCTAssertTrue(days.waitForExistence(timeout: 5)); app.revealWhole(days, margin: 100); days.tap()
        let three = el(app, "auto-archive-3")
        XCTAssertTrue(three.waitForExistence(timeout: 5)); three.tap()
        app.terminate()   // the setting stays; the next start keeps what is on the phone
        app = launch(["-openChat", "ws_pilatus001"], reset: false)
        let general = app.buttons[row]
        XCTAssertTrue(general.waitForExistence(timeout: 20), "the chat itself stays"); general.tap()
        let list = el(app, "conversation-view")
        XCTAssertTrue(list.waitForExistence(timeout: 10))
        let archive = el(app, "older-archive")
        // whole and below the header: half under it counts as hittable, but the tap then lands on the header
        for _ in 0..<20 where !(archive.exists && archive.frame.minY > 116) { list.swipeDown() }
        XCTAssertTrue(archive.isHittable, "Older messages stands at the top")
        shot(app, "general-older-row")
        archive.tap()
        XCTAssertTrue(el(app, "history-list").waitForExistence(timeout: 10))
        let day = app.descendants(matching: .any).matching(NSPredicate(format: "identifier BEGINSWITH 'history-day-'"))
        XCTAssertGreaterThanOrEqual(day.count, 4, "the days of 5, 6, 8 and 10 days ago")
        shot(app, "general-older-list")
        let field = app.searchFields.firstMatch
        field.tap(); field.typeText("of day 10")
        XCTAssertTrue(day.firstMatch.waitForExistence(timeout: 5), "a search finds archived messages")
        shot(app, "general-older-search")
        day.firstMatch.tap()
        XCTAssertTrue(app.staticTexts.matching(NSPredicate(format: "label CONTAINS 'of day 10'")).firstMatch.waitForExistence(timeout: 10))
    }

    func testShots() {
        for (suffix, extra) in [("", []), ("-large-text", ["-UIPreferredContentSizeCategoryName", "UICTContentSizeCategoryAccessibilityL"])] as [(String, [String])] {
            var app = launch(["-openChat", "ws_pilatus001"] + extra)
            XCTAssertTrue(app.buttons[row].waitForExistence(timeout: 20))
            shot(app, "general-workspace" + suffix)
            app.terminate()
            app = launch(["-open", "general:ws_pilatus001"] + extra)
            XCTAssertTrue(el(app, "composer-field").waitForExistence(timeout: 20))
            shot(app, "general-chat" + suffix)
            el(app, "conversation-view").swipeDown(); el(app, "conversation-view").swipeDown()
            shot(app, "general-scrolled" + suffix)
            app.terminate()
        }
    }
}
