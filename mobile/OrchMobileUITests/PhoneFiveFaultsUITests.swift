import XCTest

/// ORCH-6358 on the demo relay: what a person answered to a result stays in the chat, and the last row of a question is
/// one row. The other tests take the pictures at the largest letters, of the search and of Settings.
final class PhoneFiveFaultsUITests: XCTestCase {
    override func setUp() { continueAfterFailure = false }
    private func snap(_ app: XCUIApplication, _ name: String) {
        let a = XCTAttachment(screenshot: app.screenshot()); a.name = name; a.lifetime = .keepAlways; add(a)
    }
    private func launch(_ extra: [String], reset: Bool = true, largest: Bool = false) -> XCUIApplication {
        let app = XCUIApplication()
        app.launchArguments = ["-resetState", reset ? "YES" : "NO", "-relayMode", "mock", "-seedPaired", "YES"] + extra
        if largest { app.launchArguments += ["-UIPreferredContentSizeCategoryName", "UICTContentSizeCategoryAccessibilityXXXL"] }
        app.launch()
        return app
    }
    private let review = ["-homeTab", "chats", "-mockReview", "YES", "-openChat", "ws_pilatus001", "-openTicket", "t_reviewfish"]
    private func words(_ app: XCUIApplication, _ text: String) -> XCUIElementQuery {
        app.descendants(matching: .any).matching(NSPredicate(format: "label CONTAINS %@", text))
    }

    func testTheAnswerStaysInTheChatAndAQuestionEndsInOneRow() {
        // 4: Write your own, Discard and the date side by side, on both kinds of question card
        for (args, id) in [(["-homeTab", "chats", "-openChat", "ws_pilatus001", "-openTicket", "t_7k3f9q"], "request"),
                           (["-mockSpaces", "YES", "-homeTab", "chats", "-openChat", "ws_pilatus001", "-openTicket", "t_wintermail"], "question")] {
            let app = launch(args)
            let own = app.buttons[id + "-write-own"].firstMatch, discard = app.buttons[id + "-discard"].firstMatch
            XCTAssertTrue(own.waitForExistence(timeout: 20)); XCTAssertTrue(discard.exists)
            app.revealWhole(own)
            snap(app, "five-4-row-" + id)
            XCTAssertEqual(own.frame.midY, discard.frame.midY, accuracy: 2, "one row")
            XCTAssertGreaterThan(discard.frame.minX, own.frame.maxX)
            app.terminate()
        }

        // 1: Accept
        var app = launch(review)
        XCTAssertTrue(app.buttons["review-accept"].waitForExistence(timeout: 20))
        app.buttons["review-accept"].tap()
        let line = app.descendants(matching: .any)["accepted-line"].firstMatch
        XCTAssertTrue(line.waitForExistence(timeout: 15)); XCTAssertTrue(line.label.contains("You accepted this"), line.label)
        let top = app.descendants(matching: .any)["chat-status"].firstMatch   // ORCH-6383
        XCTAssertTrue(top.waitForExistence(timeout: 5)); XCTAssertTrue(top.label.hasPrefix("Status: Accepted, "), top.label)
        snap(app, "five-1-accepted")
        app.terminate()

        // 1: Ask for changes
        app = launch(review)
        XCTAssertTrue(app.buttons["review-changes"].waitForExistence(timeout: 20))
        app.buttons["review-changes"].tap()
        XCTAssertTrue(app.keyboards.firstMatch.waitForExistence(timeout: 5))
        app.descendants(matching: .any)["composer-field"].firstMatch.typeText("Make the heading blue")
        app.buttons["composer-send"].tap()
        XCTAssertTrue(app.descendants(matching: .any)["review-bar"].firstMatch.waitForNonExistence(timeout: 15))
        XCTAssertTrue(words(app, "Make the heading blue").firstMatch.waitForExistence(timeout: 10))
        snap(app, "five-1-changes")
    }

    func testLargestLettersBreakNoWord() {
        var app = launch(["-homeTab", "chats"], largest: true)
        let title = app.staticTexts["Workspaces"].firstMatch
        XCTAssertTrue(title.waitForExistence(timeout: 20))
        snap(app, "five-3-workspaces")
        XCTAssertLessThan(title.frame.height, 100, "one line: two lines of the largest letters are about 140 high")
        app.terminate()
        app = launch(["-homeTab", "chats", "-openNewChat", "YES"], largest: true)
        XCTAssertTrue(words(app, "Pilatus").firstMatch.waitForExistence(timeout: 20))
        snap(app, "five-3-new-ticket")
    }

    func testTwoWordsFindATicketAndSettingsHasOneHeadingStyle() {
        var app = launch(["-homeTab", "chats"])
        let search = app.textFields["chat-search"].firstMatch
        XCTAssertTrue(search.waitForExistence(timeout: 20)); search.tap(); search.typeText("job rename")
        XCTAssertTrue(words(app, "Rename field X in ingestion job").firstMatch.waitForExistence(timeout: 10), "both words, the other way round")
        snap(app, "five-2-search")
        app.terminate()
        app = launch(["-startTab", "settings"])
        XCTAssertTrue(app.staticTexts["This phone"].waitForExistence(timeout: 20)); XCTAssertFalse(app.staticTexts["THIS PHONE"].exists)
        snap(app, "five-5-settings")
        app.swipeUp()
        snap(app, "five-5-settings-end")
    }
}
