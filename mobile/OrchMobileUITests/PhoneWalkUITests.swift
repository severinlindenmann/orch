import XCTest

/// ORCH-6217: the daily ways through the app on a phone after months of use (`-mockBig YES`): 6 workspaces, 300 open
/// tickets, 5,000 messages. Every step keeps a picture and prints "WALK ui_<step> <ms>" from the tap until the wanted
/// thing is there (the test tool's own waiting is in it, so compare runs, not single numbers).
final class PhoneWalkUITests: XCTestCase {
    private let files = "ws_pilatus001|t_big0001", long = "ws_pilatus001|t_big0000", old = "ws_sales00001|t_big2048"
    private var step = 0

    override func setUp() { continueAfterFailure = true }

    private func launch(_ extra: [String] = [], reset: Bool = true) -> XCUIApplication {
        let app = XCUIApplication()
        app.launchArguments = (reset ? ["-resetState", "YES", "-seedPaired", "YES"] : []) + ["-relayMode", "mock", "-mockBig", "YES", "-undoSeconds", "1"] + extra
        app.launch()
        return app
    }
    private func snap(_ app: XCUIApplication, _ name: String) {
        step += 1
        let a = XCTAttachment(screenshot: app.screenshot()); a.name = String(format: "walk-%02d-%@", step, name); a.lifetime = .keepAlways; add(a)
    }
    private func any(_ app: XCUIApplication, _ id: String) -> XCUIElement { app.descendants(matching: .any)[id].firstMatch }
    @discardableResult
    private func timed(_ name: String, _ wanted: XCUIElement, timeout: TimeInterval = 40, line: UInt = #line, _ act: () -> Void) -> Bool {
        act()
        let start = Date(), there = wanted.waitForExistence(timeout: timeout)
        print(String(format: "WALK ui_%@ %.0f%@", name, Date().timeIntervalSince(start) * 1000, there ? "" : " MISSING"))
        XCTAssertTrue(there, name, line: line)
        return there
    }
    private func tab(_ app: XCUIApplication, _ name: String) { app.tabBars.buttons[name].tap() }
    private func selectedTab(_ app: XCUIApplication) -> String {
        for b in app.tabBars.buttons.allElementsBoundByIndex where b.isSelected { return b.label }
        return "none"
    }

    /// Needs you: open the app, answer with a button and in own words; then the app again with the network gone.
    func testNeedsYouAndANetworkThatIsGone() {
        var app = launch()
        let first = app.buttons["needs-open-m_bigask000000000"]
        timed("first_start_needs_you", first) {}
        snap(app, "needs-you")
        let yes = app.buttons["answer-The cheaper one"]
        app.revealWhole(yes)
        yes.tap()
        let start = Date()
        XCTAssertTrue(first.waitForNonExistence(timeout: 20))
        print(String(format: "WALK ui_answer_card_leaves %.0f", Date().timeIntervalSince(start) * 1000))
        snap(app, "answered")
        let own = app.buttons["question-write-own"].firstMatch
        if own.waitForExistence(timeout: 5) { app.revealWhole(own); own.tap(); Thread.sleep(forTimeInterval: 1); snap(app, "own-words") }
        Thread.sleep(forTimeInterval: 4)   // the saved copy is written a moment after the last change
        app.terminate()
        app = launch(["-mockLatencyMs", "20000"], reset: false)
        timed("start_again_needs_you", app.buttons.matching(NSPredicate(format: "identifier BEGINSWITH 'needs-open-'")).firstMatch) {}
        snap(app, "start-again")
        app.terminate()
        app = launch(["-mockFail", "YES"], reset: false)
        timed("no_network_needs_you", app.buttons.matching(NSPredicate(format: "identifier BEGINSWITH 'needs-open-'")).firstMatch) {}
        Thread.sleep(forTimeInterval: 3); snap(app, "no-network-saved")
        app.terminate()
        app = launch(["-mockFail", "YES"])
        Thread.sleep(forTimeInterval: 5)
        let untrue = ["Needs you": "Nothing needs you.", "Tickets": "No tickets yet.", "Workspaces": "No chats yet", "Inbox": "Nothing waiting"]
        for t in ["Needs you", "Tickets", "Workspaces", "Inbox"] {
            tab(app, t); Thread.sleep(forTimeInterval: 1); snap(app, "no-network-new-\(t)")
            // nothing was loaded, so nobody knows (a combined element carries the words in its label)
            let line = app.descendants(matching: .any).matching(NSPredicate(format: "label CONTAINS %@", untrue[t] ?? "")).firstMatch
            XCTAssertFalse(line.exists, "\(t) says \(untrue[t] ?? "")")
        }
    }

    /// Tickets: a new one, an old one by search, and a link to another ticket, with the way back each time.
    func testTicketsAndTheWayBack() {
        let app = launch(["-startTab", "tickets"])
        let row = app.buttons["tickets-recent-\(files)"], list = any(app, "message-list")
        timed("tickets_first_rows", row) {}
        snap(app, "tickets")
        for _ in 0..<6 { app.swipeUp() }
        snap(app, "tickets-end-of-list")
        for _ in 0..<8 { app.swipeDown() }
        app.revealWhole(row)
        timed("open_new_ticket", list) { row.tap() }
        Thread.sleep(forTimeInterval: 1); snap(app, "ticket")
        let chip = app.buttons["chip-PIL-105"].firstMatch
        for _ in 0..<6 where !chip.isHittable { app.swipeDown() }
        if chip.isHittable {
            snap(app, "links-in-a-message")
            chip.tap(); Thread.sleep(forTimeInterval: 2)
            print("WALK tab_after_ticket_link \(selectedTab(app))"); snap(app, "ticket-link-opened")
            app.buttons["chat-back"].firstMatch.tap(); Thread.sleep(forTimeInterval: 1)
            print("WALK tab_after_back \(selectedTab(app)) in_ticket \(app.staticTexts["Spring fair offer: first draft"].exists)"); snap(app, "ticket-link-back")
            XCTAssertTrue(app.staticTexts["Spring fair offer: first draft"].exists, "Back returns to the ticket the link was in")
        } else { XCTFail("the link to PIL-105 is not on screen"); snap(app, "no-chip") }
        app.terminate()

        let again = launch(["-startTab", "tickets"])
        let search = again.textFields["ticket-search"]
        XCTAssertTrue(search.waitForExistence(timeout: 20))
        search.tap(); snap(again, "search-keyboard")
        let hit = again.buttons["tickets-here-\(old)"]
        timed("search_old_ticket", hit) { search.typeText("sal-148") }
        snap(again, "search-ticket")
        if hit.exists { timed("open_old_ticket", any(again, "conversation-view")) { hit.tap() }; snap(again, "old-ticket-at-once"); Thread.sleep(forTimeInterval: 3); snap(again, "old-ticket") }
    }

    /// Workspaces: search a common word, one workspace, General, the long chat and sending a text.
    func testWorkspacesSearchLongChatAndSend() {
        let app = launch(["-homeTab", "chats"])
        let room = app.buttons["room-ws_pilatus001"]
        timed("workspaces_first_rows", room) {}
        snap(app, "workspaces")
        let search = app.textFields["chat-search"]
        search.tap()
        timed("search_common_word", app.staticTexts.matching(NSPredicate(format: "label ==[c] 'Messages'")).firstMatch) { search.typeText("offer") }
        snap(app, "search-messages")
        app.buttons["Clear search"].tap(); app.swipeDown()
        if app.keyboards.count > 0 { search.typeText("\n") }
        timed("open_workspace", app.buttons["general-ws_pilatus001"]) { room.tap() }
        snap(app, "workspace")
        timed("open_general", any(app, "conversation-view")) { app.buttons["general-ws_pilatus001"].tap() }
        Thread.sleep(forTimeInterval: 1); snap(app, "general")
        app.buttons["chat-back"].firstMatch.tap()
        let chat = app.buttons["ticket-\(long)"].firstMatch
        app.revealWhole(chat)
        timed("open_long_chat", any(app, "message-list")) { chat.tap() }
        Thread.sleep(forTimeInterval: 1); snap(app, "long-chat")
        let start = Date()
        for _ in 0..<6 { app.swipeDown(velocity: .fast) }
        print(String(format: "WALK ui_long_chat_six_flings %.0f", Date().timeIntervalSince(start) * 1000))
        snap(app, "long-chat-up")
        if app.buttons["jump-latest"].exists { app.buttons["jump-latest"].tap(); Thread.sleep(forTimeInterval: 1) }
        let field = any(app, "composer-field")
        if field.waitForExistence(timeout: 5) {
            field.tap(); field.typeText("See https://example.com/new-offer please"); snap(app, "typing")
            timed("send_text", app.staticTexts.matching(NSPredicate(format: "label CONTAINS 'new-offer'")).firstMatch) { app.buttons["composer-send"].tap() }
            Thread.sleep(forTimeInterval: 2); snap(app, "sent")
        } else { XCTFail("no message field") }
    }

    /// The files of a ticket: a picture, a PDF and a sound that are still on the computer; then a picture is sent.
    func testFilesAndSendingAPicture() {
        let app = launch(["-openChat", "ws_pilatus001", "-openTicket", "t_big0001", "-openInfo", "YES", "-fakePhoto", "YES"])
        let media = any(app, "info-media")
        XCTAssertTrue(media.waitForExistence(timeout: 20)); app.revealWhole(media); media.tap()
        timed("open_picture_from_computer", any(app, "artifact-share")) { app.buttons["info-away-stand.png"].tap() }
        snap(app, "file-picture"); app.buttons["artifact-close"].tap()
        let files = app.buttons["info-tab-files"]
        XCTAssertTrue(files.waitForExistence(timeout: 10)); files.tap()
        for (name, step) in [("offer-spring-fair.pdf", "open_pdf"), ("walk-through.wav", "open_sound"), ("notes.txt", "open_text")] {
            let row = app.buttons["info-away-\(name)"]
            app.revealWhole(row)
            timed(step, any(app, "artifact-share")) { row.tap() }
            snap(app, "file-\(name)"); app.buttons["artifact-close"].tap()
            _ = row.waitForNonExistence(timeout: 10)
        }
        for _ in 0..<2 { app.navigationBars.buttons.firstMatch.tap(); Thread.sleep(forTimeInterval: 1) }
        let attach = app.buttons["composer-attach"]
        guard attach.waitForExistence(timeout: 5) else { snap(app, "no-chat"); return XCTFail("not back in the ticket") }
        timed("attach_sheet", app.buttons["media-fake-photo"]) { attach.tap() }
        snap(app, "attach"); app.buttons["media-fake-photo"].tap(); Thread.sleep(forTimeInterval: 2); snap(app, "picture-chosen")
        let send = app.buttons["media-send"]
        guard send.waitForExistence(timeout: 5) else { return }
        timed("send_picture", app.buttons.matching(NSPredicate(format: "identifier BEGINSWITH 'image-'")).firstMatch) { send.tap() }
        Thread.sleep(forTimeInterval: 2); snap(app, "picture-sent")
    }

    /// The same screens with very large letters.
    func testLargeLetters() {
        let app = launch(["-UIPreferredContentSizeCategoryName", "UICTContentSizeCategoryAccessibilityXL"])
        XCTAssertTrue(app.buttons["needs-open-m_bigask000000000"].waitForExistence(timeout: 30))
        snap(app, "large-needs-you")
        for t in ["Tickets", "Workspaces", "Inbox"] { tab(app, t); Thread.sleep(forTimeInterval: 2); snap(app, "large-\(t)") }
        tab(app, "Tickets")
        let row = app.buttons["tickets-recent-\(files)"]
        app.revealWhole(row); row.tap(); Thread.sleep(forTimeInterval: 2); snap(app, "large-ticket")
    }
}
