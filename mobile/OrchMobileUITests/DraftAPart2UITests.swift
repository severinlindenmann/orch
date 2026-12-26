import XCTest

/// Draft A part 2 (ORCH-2600): a command card from the relay with Allow once / No / More, the Always list in chat info
/// with Take back, on the mock relay (`-mockCommands YES`: Management asks Pilatus to start a ticket, Reports may make
/// tickets in Pilatus without asking).
final class DraftAPart2UITests: XCTestCase {
    override func setUp() { continueAfterFailure = false }

    private func launch(_ extra: [String]) -> XCUIApplication {
        let app = XCUIApplication()
        app.launchArguments += ["-resetState", "YES", "-relayMode", "mock", "-homeTab", "chats", "-seedPaired", "YES", "-mockCommands", "YES"] + extra
        app.launch()
        return app
    }

    func testCommandCardAllowOnceShowsItsState() {
        let app = launch(["-open", "general:ws_pilatus001"])
        let card = app.descendants(matching: .any)["command-m_mockcommand0001"]
        XCTAssertTrue(card.waitForExistence(timeout: 15))
        app.revealWhole(card)
        XCTAssertEqual(app.staticTexts["command-headline"].label, "Another workspace wants to start a ticket here")
        XCTAssertEqual(app.staticTexts["command-task"].label, "Run the switch-over test on Friday and send me the result.", "the whole task on the card")
        XCTAssertTrue(app.buttons["command-no"].exists)
        XCTAssertFalse(app.buttons["command-always-workspace"].exists, "Always waits behind More")
        app.buttons["command-allow-once"].tap()
        let state = app.staticTexts["command-state"]
        XCTAssertTrue(state.waitForExistence(timeout: 10))
        XCTAssertEqual(state.label, "Allowed on the phone · from the relay", "decided through the feed, until the workspace says its word")
        XCTAssertFalse(app.buttons["command-allow-once"].exists, "the buttons go after the decision")
    }

    /// The one device feed (§12, ORCH-2834, `-mockFeed YES`): Pilatus asks its person; the answer is settled by the relay
    /// at once and says so until the workspace checks it.
    func testRequestFromTheFeedAnsweredOnThePhone() {
        let app = launch(["-mockFeed", "YES", "-open", "general:ws_pilatus001"])
        let card = app.descendants(matching: .any)["request-m_mockrequest00001"]
        XCTAssertTrue(card.waitForExistence(timeout: 15))
        app.revealWhole(card)
        XCTAssertEqual(app.staticTexts["request-title"].label, "Plan ready. Start work?")
        let start = app.buttons["request-option-start"]
        XCTAssertTrue(start.exists)
        XCTAssertTrue(app.buttons["request-option-wait"].exists)
        start.tap()
        let state = app.staticTexts["request-state"]
        XCTAssertTrue(state.waitForExistence(timeout: 10))
        XCTAssertEqual(state.label, "Answered on the phone · from the relay")
        XCTAssertFalse(app.buttons["request-option-start"].exists, "the buttons go after the answer")
        // ORCH-3999: the tapped answer stays in sight as the person's own line with its ticks
        XCTAssertTrue(app.descendants(matching: .any)["request-sent"].exists, "the chosen answer shows on the card")
        let a = XCTAttachment(screenshot: app.screenshot()); a.name = "feed-request-answered"; a.lifetime = .keepAlways; add(a)
    }

    /// ORCH-5792: an address in a question is a link, and a ticket key named in it opens that ticket.
    func testAQuestionsLinkAndTicketKeyOpen() {
        let app = launch(["-mockFeed", "YES", "-open", "general:ws_pilatus001"])
        let card = app.descendants(matching: .any)["request-m_mockrequest00001"]
        XCTAssertTrue(card.waitForExistence(timeout: 15))
        app.revealWhole(card)
        let a = XCTAttachment(screenshot: app.screenshot()); a.name = "feed-request-links"; a.lifetime = .keepAlways; add(a)
        XCTAssertTrue(app.links.firstMatch.exists, "the address in the question is a link")
        let key = app.buttons["chip-PIL-12"]
        XCTAssertTrue(key.exists, "the ticket key is a button")
        let before = app.staticTexts["chat-title"].label
        key.tap()
        let opened = XCTNSPredicateExpectation(predicate: NSPredicate(format: "label != %@", before), object: app.staticTexts["chat-title"].firstMatch)
        XCTAssertEqual(XCTWaiter.wait(for: [opened], timeout: 10), .completed, "the ticket's chat opened")
        let b = XCTAttachment(screenshot: app.screenshot()); b.name = "feed-request-ticket-opened"; b.lifetime = .keepAlways; add(b)
    }

    func testMoreSpellsOutTheAlwaysScope() {
        let app = launch(["-open", "general:ws_pilatus001"])
        let more = app.buttons["command-more"]
        XCTAssertTrue(more.waitForExistence(timeout: 15))
        app.revealWhole(more)
        more.tap()
        let always = app.buttons["command-always-chat"]
        XCTAssertTrue(always.waitForExistence(timeout: 5))
        XCTAssertEqual(always.label, "Always let Another workspace start tickets in this chat")
        XCTAssertTrue(app.buttons["command-always-workspace"].exists)
        always.tap()
        XCTAssertTrue(app.staticTexts["command-state"].waitForExistence(timeout: 10))
    }

    func testChatInfoListsTheAlwaysAndTakesItBack() {
        let app = launch(["-openChat", "ws_pilatus001", "-openTicket", "t_7k3f9q", "-openInfo", "YES"])
        let whoMay = app.descendants(matching: .any)["info-who-may"]
        XCTAssertTrue(whoMay.waitForExistence(timeout: 15))
        app.revealWhole(whoMay)
        let line = app.staticTexts["grant-line-g_mockreports001"]
        XCTAssertTrue(line.waitForExistence(timeout: 10))
        XCTAssertEqual(line.label, "Reports may make tickets anywhere in this workspace without asking")
        let takeBack = app.buttons["grant-take-back-g_mockreports001"]
        XCTAssertTrue(takeBack.exists)
        takeBack.tap()
        // the workspace takes it back and says so: the line goes, Reports asks first again
        let deadline = Date().addingTimeInterval(10)
        while line.exists && Date() < deadline { usleep(200_000) }
        XCTAssertFalse(line.exists, "the Always is gone from the list")
    }

    /// Pictures of the card, its states and the Always list, for the review (full suite only, like DraftAUITests.testShots).
    func testShots() throws {
        let env = ProcessInfo.processInfo.environment
        let home = env["SIMULATOR_HOST_HOME"] ?? NSHomeDirectory()
        let out = env["ORCH_DRAFT_SHOTS"].map { URL(fileURLWithPath: $0) }
            ?? URL(fileURLWithPath: home).appendingPathComponent("orch-dev/state/phone-draft-a/shots")
        try XCTSkipUnless(FileManager.default.fileExists(atPath: out.path), "no shots folder")
        func snap(_ app: XCUIApplication, _ name: String) throws {
            sleep(2); try app.screenshot().pngRepresentation.write(to: out.appendingPathComponent("\(name).png"))
        }
        var app = launch(["-open", "general:ws_pilatus001"])
        let card = app.descendants(matching: .any)["command-m_mockcommand0001"]
        XCTAssertTrue(card.waitForExistence(timeout: 15)); app.revealWhole(card); try snap(app, "p2-01-command-card")
        app.buttons["command-more"].tap(); XCTAssertTrue(app.buttons["command-always-chat"].waitForExistence(timeout: 5)); try snap(app, "p2-02-command-more")
        app.buttons["command-always-chat"].tap(); XCTAssertTrue(app.staticTexts["command-state"].waitForExistence(timeout: 10)); try snap(app, "p2-03-command-allowed")
        app.terminate()
        app = launch(["-openChat", "ws_pilatus001", "-openTicket", "t_7k3f9q", "-openInfo", "YES"])
        let whoMay = app.descendants(matching: .any)["info-who-may"]
        XCTAssertTrue(whoMay.waitForExistence(timeout: 15)); app.revealWhole(whoMay); try snap(app, "p2-04-who-may-take-back")
        app.terminate()
    }
}
