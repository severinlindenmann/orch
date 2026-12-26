import XCTest

/// Draft A (owner approved 29 Nov, ORCH-2537): Workspaces then chats, summary with Details and a reader, one button style
/// with Allow once / No / More, the @ picker and Chat info. testShots writes the pictures for the review when the folder exists.
final class DraftAUITests: XCTestCase {
    override func setUp() { continueAfterFailure = false }

    private func launch(_ extra: [String] = []) -> XCUIApplication {
        let app = XCUIApplication()
        app.launchArguments += ["-resetState", "YES", "-relayMode", "mock", "-homeTab", "chats", "-seedPaired", "YES", "-undoSeconds", "1"] + extra
        app.launch()
        return app
    }

    func testWorkspacesThenChatsWithoutFiltersOrReview() {
        let app = launch(["-mockReviewStack", "YES"])
        XCTAssertTrue(app.staticTexts["Workspaces"].waitForExistence(timeout: 15))
        XCTAssertTrue(app.descendants(matching: .any)["workspaces-footer"].exists)
        XCTAssertFalse(app.buttons["filter-All"].exists, "no filters")
        XCTAssertFalse(app.buttons["review-stack-row"].exists, "no Review row")
        app.buttons["room-ws_pilatus001"].tap()
        XCTAssertTrue(app.buttons["general-ws_pilatus001"].waitForExistence(timeout: 10))
        XCTAssertTrue(app.buttons["workspace-new-chat"].exists, "+ starts a chat in this workspace")
    }

    func testLongMessageFoldsUnderDetailsAndOpensTheReader() {
        let app = launch(["-mockLong", "YES", "-openChat", "ws_pilatus001", "-openTicket", "t_7k3f9q"])
        let details = app.buttons["details-m_longreport000001"]
        XCTAssertTrue(details.waitForExistence(timeout: 15))
        XCTAssertTrue(app.descendants(matching: .any)["chip-PIL-14"].exists, "ticket key chip in the footer")
        app.revealWhole(details)
        details.tap()
        XCTAssertTrue(app.buttons["reader-back"].waitForExistence(timeout: 10))
        XCTAssertTrue(app.descendants(matching: .any)["md-table"].waitForExistence(timeout: 5), "the table is drawn as cards")
        app.buttons["reader-back"].tap()
        XCTAssertTrue(details.waitForExistence(timeout: 5))
    }

    func testPermissionCardShowsAllowOnceNoAndMore() {
        let app = launch(["-mockAllow", "YES", "-openChat", "ws_pilatus001", "-openTicket", "t_a110w1"])
        XCTAssertTrue(app.buttons["answer-Once"].waitForExistence(timeout: 15))
        XCTAssertTrue(app.buttons["answer-No"].exists)
        XCTAssertFalse(app.buttons["answer-Always"].exists, "Always waits behind More")
        // ORCH-2677: the three fit in one row on this phone
        let once = app.buttons["answer-Once"].frame, more = app.buttons["answer-more"].frame
        XCTAssertEqual(app.buttons["answer-No"].frame.midY, once.midY, accuracy: 2, "Don't allow sits beside Allow once")
        XCTAssertEqual(more.midY, once.midY, accuracy: 2, "More sits in the same row")
        XCTAssertGreaterThan(more.minX, once.maxX)
        app.buttons["answer-more"].tap()
        XCTAssertTrue(app.buttons["answer-Always"].waitForExistence(timeout: 5))
    }

    func testAtPickerListsTheChatsWorkspaces() {
        let app = launch(["-mockTeamChat", "YES", "-openChat", "ws_pilatus001", "-openTicket", "t_7k3f9q"])
        let field = app.textViews["composer-field"].exists ? app.textViews["composer-field"] : app.textFields["composer-field"]
        XCTAssertTrue(field.waitForExistence(timeout: 15))
        field.tap(); field.typeText("@")
        XCTAssertTrue(app.descendants(matching: .any)["mention-picker"].waitForExistence(timeout: 5))
        app.buttons["mention-ws_sales00001"].tap()
        XCTAssertEqual((field.value as? String)?.hasPrefix("@Sales"), true)
    }

    func testChatInfoShowsMediaMembersAndWhoMay() {
        let app = launch(["-openChat", "ws_pilatus001", "-openTicket", "t_q3sum1", "-openInfo", "YES"])
        XCTAssertTrue(app.buttons["info-media"].waitForExistence(timeout: 15))
        XCTAssertTrue(app.descendants(matching: .any)["info-members"].exists)
        app.revealWhole(app.descendants(matching: .any)["info-who-may"])
        XCTAssertTrue(app.descendants(matching: .any)["info-private-line"].exists)
    }

    /// Pictures of each screen next to the mockup, at default text size.
    func testShots() throws {
        // CI: the mobile workflow names the folder (TEST_RUNNER_ORCH_DRAFT_SHOTS) and keeps it as the run's "phone-shots".
        let env = ProcessInfo.processInfo.environment
        let home = env["SIMULATOR_HOST_HOME"] ?? NSHomeDirectory()
        let out = env["ORCH_DRAFT_SHOTS"].map { URL(fileURLWithPath: $0) }
            ?? URL(fileURLWithPath: home).appendingPathComponent("orch-dev/state/phone-draft-a/shots")
        try XCTSkipUnless(FileManager.default.fileExists(atPath: out.path), "no shots folder")
        func snap(_ app: XCUIApplication, _ name: String) throws {
            sleep(2); try app.screenshot().pngRepresentation.write(to: out.appendingPathComponent("\(name).png"))
        }
        var app = launch(["-mockGroups", "YES"])
        XCTAssertTrue(app.staticTexts["Workspaces"].waitForExistence(timeout: 15)); try snap(app, "01-workspaces")
        app.buttons["room-ws_pilatus001"].tap(); XCTAssertTrue(app.buttons["general-ws_pilatus001"].waitForExistence(timeout: 10)); try snap(app, "02-workspace-chats")
        app.terminate()
        app = launch(); let search = app.textFields["chat-search"]
        XCTAssertTrue(search.waitForExistence(timeout: 15)); search.tap(); search.typeText("Q3"); try snap(app, "03-search")
        app.terminate()
        app = launch(["-mockLong", "YES", "-openChat", "ws_pilatus001", "-openTicket", "t_7k3f9q"])
        let details = app.buttons["details-m_longreport000001"]
        XCTAssertTrue(details.waitForExistence(timeout: 15)); app.revealWhole(details); try snap(app, "04-summary-and-details")
        details.tap(); XCTAssertTrue(app.buttons["reader-back"].waitForExistence(timeout: 10)); try snap(app, "05-reader")
        app.swipeUp(); try snap(app, "06-reader-table-code")
        app.terminate()
        app = launch(["-mockAllow", "YES", "-openChat", "ws_pilatus001", "-openTicket", "t_a110w1"])
        XCTAssertTrue(app.buttons["answer-Once"].waitForExistence(timeout: 15)); try snap(app, "07-allow-once-no-more")
        app.buttons["answer-more"].tap(); sleep(1); try snap(app, "08-more-always")
        app.terminate()
        app = launch(["-openChat", "ws_pilatus001", "-openTicket", "t_7k3f9q"])
        XCTAssertTrue(app.buttons.matching(NSPredicate(format: "identifier BEGINSWITH 'request-option-'")).firstMatch.waitForExistence(timeout: 15)); try snap(app, "09-question-buttons")
        app.terminate()
        app = launch(["-mockTeamChat", "YES", "-openChat", "ws_pilatus001", "-openTicket", "t_7k3f9q"])
        let field = app.textViews["composer-field"].exists ? app.textViews["composer-field"] : app.textFields["composer-field"]
        XCTAssertTrue(field.waitForExistence(timeout: 15)); field.tap(); field.typeText("@")
        XCTAssertTrue(app.descendants(matching: .any)["mention-picker"].waitForExistence(timeout: 5)); try snap(app, "10-at-picker-keyboard")
        app.terminate()
        app = launch(["-mockTeamChat", "YES", "-openChat", "ws_pilatus001", "-openTicket", "t_7k3f9q", "-openInfo", "YES"])
        XCTAssertTrue(app.buttons["info-media"].waitForExistence(timeout: 15)); try snap(app, "11-chat-info")
        app.swipeUp(); try snap(app, "12-chat-info-who-may")
        app.terminate()
        app = launch(["-openChat", "ws_pilatus001", "-openTicket", "t_q3sum1", "-openInfo", "YES"])
        XCTAssertTrue(app.buttons["info-media"].waitForExistence(timeout: 15)); app.buttons["info-media"].tap(); sleep(1); try snap(app, "13-media-links-files")
        app.terminate()
        app = launch()
        XCTAssertTrue(app.buttons["new-chat"].waitForExistence(timeout: 15)); app.buttons["new-chat"].tap()
        if app.buttons["nt-type"].waitForExistence(timeout: 10) { app.buttons["nt-type"].tap() }
        sleep(1); try snap(app, "14-new-chat-type-keyboard")
        app.terminate()
        // ORCH-5922: the pinned pages and the dashboard sit on their workspace's screen
        app = launch(["-open", "workspace:ws_reports001"])
        XCTAssertTrue(app.buttons["start-dashboard-ws_reports001"].waitForExistence(timeout: 15)); sleep(5); try snap(app, "15-pinned-pages")
        app.terminate()
        app = launch(["-mockFeed", "YES", "-open", "general:ws_pilatus001"])
        let start = app.buttons["request-option-start"]
        XCTAssertTrue(start.waitForExistence(timeout: 15)); app.revealWhole(start); start.tap()
        XCTAssertTrue(app.descendants(matching: .any)["request-sent"].waitForExistence(timeout: 10)); try snap(app, "16-request-answered-ticks")
    }
}
