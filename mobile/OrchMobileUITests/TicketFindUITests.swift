import XCTest

/// The search that also asks the computers (ORCH-5923) on the demo relay: the phone's own hits, the older ones from a
/// computer, the one that is off by name, and a found ticket opened. Saves its pictures to ORCH_DRAFT_SHOTS when the
/// mobile workflow names that folder (the run's "phone-shots").
final class TicketFindUITests: XCTestCase {
    private func snap(_ app: XCUIApplication, _ name: String) {
        let a = XCTAttachment(screenshot: app.screenshot()); a.name = name; a.lifetime = .keepAlways; add(a)
        if let dir = ProcessInfo.processInfo.environment["ORCH_DRAFT_SHOTS"], FileManager.default.fileExists(atPath: dir) {
            try? app.screenshot().pngRepresentation.write(to: URL(fileURLWithPath: dir).appendingPathComponent("find-\(name).png"))
        }
    }

    func testAnOldTicketIsFoundOnAComputerAndOpens() {
        let app = XCUIApplication()
        app.launchArguments += ["-resetState", "YES", "-relayMode", "mock", "-homeTab", "chats", "-seedPaired", "YES", "-mockFind", "YES"]
        app.launch()
        let search = app.textFields["chat-search"]
        XCTAssertTrue(search.waitForExistence(timeout: 20))
        search.tap(); search.typeText("flower")
        let hit = app.buttons["found-ws_pilatus001|t_flower8"]
        XCTAssertTrue(hit.waitForExistence(timeout: 15), "found on the computer")
        XCTAssertTrue(app.staticTexts["Reports is off, so its older tickets are not searched."].exists)
        snap(app, "01-older-from-your-computers")
        hit.tap()
        XCTAssertTrue(app.staticTexts["Flower order 2025, which supplier"].firstMatch.waitForExistence(timeout: 10), "the ticket opens")
        snap(app, "02-opened")
    }

    /// The round button starts a ticket from the Tickets tab: the new chat opens there, and Back returns to the list.
    func testANewTicketStartsFromTheTicketsTab() {
        let app = XCUIApplication()
        app.launchArguments += ["-resetState", "YES", "-relayMode", "mock", "-seedPaired", "YES", "-startTab", "tickets"]
        app.launch()
        let new = app.buttons["tickets-new"]
        XCTAssertTrue(new.waitForExistence(timeout: 20)); XCTAssertEqual(new.label, "New ticket")
        XCTAssertTrue(app.buttons.matching(NSPredicate(format: "identifier BEGINSWITH 'tickets-recent-'")).firstMatch.waitForExistence(timeout: 15))
        snap(app, "06-tickets-by-day")
        new.tap()
        let type = app.buttons["nt-type"]
        XCTAssertTrue(type.waitForExistence(timeout: 10)); type.tap()
        let field = app.descendants(matching: .any)["topic-field"].firstMatch   // the New ticket screen's own field, not a chat's
        XCTAssertTrue(field.waitForExistence(timeout: 10)); field.tap(); expectKeyboardFocus(field)
        field.typeText("Compare three quotes for the flyer")
        app.buttons["topic-start"].tap()
        let back = app.buttons["chat-back"]
        XCTAssertTrue(back.waitForExistence(timeout: 15), "the new chat opens in this tab")
        XCTAssertTrue(app.staticTexts.matching(NSPredicate(format: "label CONTAINS 'Compare three quotes'")).firstMatch.waitForExistence(timeout: 10), "it shows the sent text")
        snap(app, "07-tickets-new-chat")
        XCTAssertTrue(back.isHittable); back.tap()
        XCTAssertTrue(new.waitForExistence(timeout: 10), "Back returns to Tickets")
    }

    /// ORCH-6353: the chosen filter is there after a restart; a hidden workspace's tickets are off the list and the
    /// search still finds them, saying they are hidden.
    func testTheFilterStaysAndHiddenTicketsAreOnlyFoundBySearch() {
        let app = XCUIApplication()
        let args = ["-relayMode", "mock", "-seedPaired", "YES"]
        app.launchArguments = ["-resetState", "YES", "-homeTab", "chats"] + args
        app.launch()
        let room = app.buttons["room-ws_pilatus001"]
        XCTAssertTrue(room.waitForExistence(timeout: 20))
        room.press(forDuration: 1.2)
        let hide = app.buttons["Hide on this phone"].firstMatch
        XCTAssertTrue(hide.waitForExistence(timeout: 10)); hide.tap()
        app.tabBars.buttons["Tickets"].tap()
        let open = app.buttons["tickets-filter-open"]
        XCTAssertTrue(open.waitForExistence(timeout: 10))
        open.tap()
        XCTAssertTrue(open.isSelected)
        let hiddenRows = app.buttons.matching(NSPredicate(format: "identifier CONTAINS 'ws_pilatus001|'"))
        XCTAssertEqual(hiddenRows.count, 0, "not on the Tickets page")
        snap(app, "08-tickets-filter-open")

        XCUIDevice.shared.press(.home)   // as a person leaves the app: what was chosen is written down
        app.terminate()
        app.launchArguments = ["-resetState", "NO", "-startTab", "tickets"] + args
        app.launch()
        XCTAssertTrue(open.waitForExistence(timeout: 20))
        XCTAssertTrue(open.isSelected, "there after a restart")
        let search = app.textFields["ticket-search"]
        search.tap(); search.typeText("PIL")
        XCTAssertTrue(app.buttons.matching(NSPredicate(format: "identifier BEGINSWITH 'tickets-hidden-ws_pilatus001|'")).firstMatch.waitForExistence(timeout: 15), "search finds it")
        XCTAssertTrue(app.staticTexts["Hidden on this phone"].firstMatch.exists, "and says so")
        snap(app, "09-tickets-search-hidden")
    }

    /// The Tickets tab: recent tickets before typing, a found old ticket opens in the tab's own stack, and pinning it
    /// puts it on top.
    func testTheTicketsTabFindsOpensAndPins() {
        let app = XCUIApplication()
        app.launchArguments += ["-resetState", "YES", "-relayMode", "mock", "-seedPaired", "YES", "-mockFind", "YES", "-startTab", "tickets"]
        app.launch()
        let search = app.textFields["ticket-search"]
        XCTAssertTrue(search.waitForExistence(timeout: 20))
        XCTAssertTrue(app.buttons.matching(NSPredicate(format: "identifier BEGINSWITH 'tickets-recent-'")).firstMatch.waitForExistence(timeout: 15), "recent tickets")
        snap(app, "03-tickets-recent")
        search.tap(); search.typeText("flower")
        let hit = app.buttons["found-ws_pilatus001|t_flower8"]
        XCTAssertTrue(hit.waitForExistence(timeout: 15), "found on the computer")
        snap(app, "04-tickets-search")
        hit.tap()
        let info = app.buttons["chat-info"]
        XCTAssertTrue(info.waitForExistence(timeout: 10), "the ticket opens")
        info.tap()
        let pin = app.buttons["info-pin"]
        XCTAssertTrue(pin.waitForExistence(timeout: 10))
        pin.tap()
        app.navigationBars.buttons.firstMatch.tap()
        XCTAssertTrue(info.waitForExistence(timeout: 10))
        app.navigationBars.buttons.firstMatch.tap()
        let clear = app.buttons["Clear search"]
        XCTAssertTrue(clear.waitForExistence(timeout: 10), "Back returns to the Tickets tab")
        clear.tap()
        XCTAssertTrue(app.buttons["tickets-pinned-ws_pilatus001|t_flower8"].waitForExistence(timeout: 10), "pinned on top")
        snap(app, "05-tickets-pinned")
    }
}
