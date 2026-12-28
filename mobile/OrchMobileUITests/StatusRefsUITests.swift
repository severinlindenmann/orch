import XCTest

/// W5-S: ticket chats show their status under their workspace (draft A, ORCH-2599), and the info screen lists References.
final class StatusRefsUITests: XCTestCase {
    override func setUp() { continueAfterFailure = false }

    private func launch(_ chat: String?) -> XCUIApplication {
        let app = XCUIApplication()
        app.launchArguments += ["-resetState", "YES", "-relayMode", "mock", "-homeTab", "chats", "-seedPaired", "YES"] + (chat.map { ["-openChat", $0] } ?? [])
        app.launch()
        return app
    }
    private func shot(_ app: XCUIApplication, _ name: String) {
        let home = ProcessInfo.processInfo.environment["SIMULATOR_HOST_HOME"] ?? NSHomeDirectory()
        let dir = URL(fileURLWithPath: home).appendingPathComponent("orch-dev/state/mobile-v3-messenger/build/shots/w5s")
        guard FileManager.default.fileExists(atPath: dir.path) else { return }
        try? app.screenshot().pngRepresentation.write(to: dir.appendingPathComponent("\(name).png"))
    }
    private func el(_ app: XCUIApplication, _ id: String) -> XCUIElement { app.descendants(matching: .any)[id].firstMatch }

    func testTicketChatsShowStatusUnderTheirWorkspace() {
        let app = launch("ws_pilatus001")
        let open = app.buttons["ticket-ws_pilatus001|t_7k3f9q"]
        XCTAssertTrue(open.waitForExistence(timeout: 20), "the ticket chat with an open question is under its workspace")
        XCTAssertTrue(open.label.contains("Needs your OK"), open.label)
        XCTAssertFalse(app.buttons["ticket-ws_reports001|t_9k2m4q"].exists, "another workspace's chat is not listed here")
        XCTAssertFalse(app.buttons["done-toggle"].exists, "no Done fold (draft A): finished chats are in the same list")
        let q3 = app.buttons["ticket-ws_pilatus001|t_q3sum1"]
        app.reveal(q3)
        XCTAssertTrue(q3.waitForExistence(timeout: 5), "the finished chat is listed")
        shot(app, "1-ticket-chats")
    }

    func testWorkspaceScreenListsItsChats() {
        let app = launch("ws_reports001")
        XCTAssertTrue(app.buttons["general-ws_reports001"].waitForExistence(timeout: 20))
        XCTAssertTrue(app.buttons["ticket-ws_reports001|t_9k2m4q"].exists, "the working ticket chat")
        XCTAssertTrue(app.buttons["workspace-new-chat"].exists, "a new chat starts here")
        shot(app, "3-workspace-chats")
    }

    func testInfoScreenListsReferences() {
        let app = launch("ws_pilatus001")
        let q3 = app.buttons["ticket-ws_pilatus001|t_q3sum1"]
        XCTAssertTrue(q3.waitForExistence(timeout: 20))
        app.reveal(q3)
        q3.tap()
        let info = el(app, "chat-info")
        XCTAssertTrue(info.waitToTap(timeout: 10)); info.tap()
        XCTAssertTrue(app.buttons["info-media"].waitToTap(timeout: 10)); app.buttons["info-media"].tap()
        let tab = app.buttons["info-tab-links"]
        XCTAssertTrue(tab.waitForExistence(timeout: 10))
        XCTAssertTrue(tab.label.hasPrefix("Links"), tab.label)
        tab.tap()
        // The web address is also a link the ticket shared, so it stands once, as that link, under the references (ORCH-6362).
        let webAddress = app.buttons.matching(NSPredicate(format: "identifier BEGINSWITH %@", "info-item-link|https://docs.pilatus.ch/board-q3"))
        for _ in 0..<4 where !webAddress.firstMatch.exists { app.swipeUp() }
        XCTAssertTrue(webAddress.firstMatch.waitForExistence(timeout: 5), "web address card")
        XCTAssertEqual(webAddress.count, 1, "the web address stands once")
        XCTAssertFalse(el(app, "info-ref-ref0").exists, "and not a second time as a reference")
        let ticketRow = app.descendants(matching: .any).matching(NSPredicate(format: "label CONTAINS %@", "Rename field X in ingestion job")).firstMatch
        for _ in 0..<3 where !ticketRow.exists { app.swipeUp() }
        XCTAssertTrue(ticketRow.waitForExistence(timeout: 5), "ticket row with title (key behind Details)")
        let fileReference = el(app, "info-ref-ref3")
        app.reveal(fileReference)
        // The Details disclosure may be the element itself (SwiftUI folds the id onto the disclosure button).
        let details = fileReference.buttons["Details"]
        if details.exists { details.tap() } else { fileReference.tap() }
        XCTAssertTrue(app.staticTexts["docs/board/q3.md:12"].waitForExistence(timeout: 5), "file reference under Details")
        shot(app, "4-references")
        for _ in 0..<3 where !el(app, "info-ref-ref1").isHittable { app.swipeDown() }
        el(app, "info-ref-ref1").tap()   // opens that topic
        // The referenced topic opened: its ticket chat status line (tasks toggle); "tasks-card" no longer exists.
        // The referenced topic opened: a ticket chat (conversation view) with that topic's title in its header.
        XCTAssertTrue(app.descendants(matching: .any)["conversation-view"].firstMatch.waitForExistence(timeout: 10))
        let openedTitle = app.staticTexts.matching(NSPredicate(format: "label CONTAINS %@", "Rename field X in ingestion job")).firstMatch
        XCTAssertTrue(openedTitle.waitForExistence(timeout: 10), "the referenced topic's chat is open")
        shot(app, "5-reference-opened")
    }

    /// Mobile mode off: no empty banner row. The pinned row, then General chat sit right below the header (workspace screen) and the search field right
    /// below the title row (chats list).
    func testNoEmptyBannerGapWithMobileModeOff() {
        let app = launch("ws_pilatus001")
        let general = app.buttons["general-ws_pilatus001"]
        XCTAssertTrue(general.waitForExistence(timeout: 20))
        XCTAssertFalse(app.descendants(matching: .any).matching(NSPredicate(format: "identifier BEGINSWITH 'mobile-mode-banner-'")).firstMatch.exists)
        let nav = app.navigationBars.firstMatch
        let pinned = el(app, "start-ws_pilatus001")   // ORCH-6216: above the chats, never between General chat and the next one
        XCTAssertTrue(pinned.exists, "the pinned row shows")
        XCTAssertLessThan(pinned.frame.minY - nav.frame.maxY, 40, "the pinned row sits right below the header")
        XCTAssertGreaterThanOrEqual(general.frame.minY, pinned.frame.maxY, "General chat comes after the pinned row")
        XCTAssertLessThan(general.frame.minY - pinned.frame.maxY, 40, "General chat sits right below the pinned row")
        shot(app, "7-workspace-no-gap")
        app.terminate()

        let chats = XCUIApplication()
        chats.launchArguments += ["-resetState", "YES", "-relayMode", "mock", "-homeTab", "chats", "-seedPaired", "YES"]
        chats.launch()
        let search = el(chats, "chat-search"), top = chats.staticTexts["Workspaces"].firstMatch   // the title sits between the buttons and the search field
        XCTAssertTrue(search.waitForExistence(timeout: 20))
        XCTAssertLessThan(search.frame.minY - top.frame.maxY, 40, "search sits right below the title row")
        shot(chats, "8-chats-no-gap")
    }
}
