import XCTest

/// ORCH-4228: Spaces on the phone (owner pick A): on top of their workspace, with Chat and Needs you side by side.
final class SpacesUITests: XCTestCase {
    override func setUp() { continueAfterFailure = false }

    private func launch() -> XCUIApplication {
        let app = XCUIApplication()
        app.launchArguments += ["-resetState", "YES", "-relayMode", "mock", "-seedPaired", "YES", "-undoSeconds", "1", "-mockSpaces", "YES",
                                "-open", "workspace:ws_pilatus001"]
        app.launch()
        return app
    }
    private func snap(_ app: XCUIApplication, _ name: String) {
        let shot = XCTAttachment(screenshot: app.screenshot())
        shot.name = name; shot.lifetime = .keepAlways
        add(shot)
    }

    func testChatAndNeedsYouOfASpace() {
        let app = launch()
        let row = app.buttons["space-ws_pilatus001|s_winter27"]
        XCTAssertTrue(row.waitForExistence(timeout: 15))
        XCTAssertTrue(row.label.contains("2 waiting"), row.label)
        XCTAssertFalse(app.buttons["ticket-ws_pilatus001|t_winterlead"].exists, "the chat of a Space is no row among the chats")
        snap(app, "spaces-1-workspace")
        row.tap()
        XCTAssertTrue(app.buttons["space-part-chat"].waitForExistence(timeout: 10))
        XCTAssertTrue(app.staticTexts["PIL-37 · Launch mail"].waitForExistence(timeout: 10), "the question names its ticket")
        snap(app, "spaces-2-chat")
        app.buttons["space-part-needs"].tap()
        let mail = app.buttons["needs-open-m_spacemail000001"], pay = app.buttons["needs-open-m_spacepay0000001"]
        XCTAssertTrue(pay.waitForExistence(timeout: 10)); XCTAssertTrue(mail.exists)
        XCTAssertFalse(app.buttons["needs-open-m_q1date0ts0000001"].exists, "a question outside the Space")
        snap(app, "spaces-3-needs")
        let yes = app.buttons["answer-Yes"]
        app.revealWhole(yes); yes.tap()
        XCTAssertTrue(mail.waitForNonExistence(timeout: 15), "answered: the card leaves")
        XCTAssertTrue(pay.exists)
        app.buttons["space-part-chat"].tap()
        let field = app.descendants(matching: .any)["composer-field"]
        XCTAssertTrue(field.waitForExistence(timeout: 10))
        field.tap(); field.typeText("Start with the shop page")
        app.buttons["composer-send"].tap()
        XCTAssertTrue(app.staticTexts.containing(NSPredicate(format: "label CONTAINS %@", "Start with the shop page")).firstMatch.waitForExistence(timeout: 10))
        snap(app, "spaces-4-sent")
        app.buttons["chat-back"].tap()
        XCTAssertTrue(row.waitForExistence(timeout: 10))
    }

    func testASpaceWithNothingYet() {
        let app = launch()
        let row = app.buttons["space-ws_pilatus001|s_camp2027"]
        XCTAssertTrue(row.waitForExistence(timeout: 15)); row.tap()
        XCTAssertTrue(app.descendants(matching: .any)["space-nothing-said"].waitForExistence(timeout: 10))
        snap(app, "spaces-5-nothing-said")
        app.buttons["space-part-needs"].tap()
        XCTAssertTrue(app.staticTexts["space-needs-empty"].waitForExistence(timeout: 10))
        XCTAssertFalse(app.descendants(matching: .any)["composer-field"].exists)
    }
}
