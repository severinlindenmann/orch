import XCTest

/// ORCH-5929: a new and an old ticket, the lists, and one tap on a link and a file of every kind, with tickets shaped
/// like real ones. Prints "REAL ui_<step> <ms>" (the test tool's own waiting is in it) and keeps pictures.
final class RealShapeUITests: XCTestCase {
    private let ws = "ws_pilatus001"
    private var step = 0

    override func setUp() { continueAfterFailure = true }

    private func launch(_ extra: [String]) -> XCUIApplication {
        let app = XCUIApplication()
        app.launchArguments = ["-resetState", "YES", "-seedPaired", "YES", "-relayMode", "mock", "-mockBig", "YES", "-mockReal", "YES", "-undoSeconds", "1"] + extra
        app.launch()
        return app
    }
    private func snap(_ app: XCUIApplication, _ name: String) {
        step += 1
        let a = XCTAttachment(screenshot: app.screenshot()); a.name = String(format: "real-%02d-%@", step, name); a.lifetime = .keepAlways; add(a)
    }
    private func any(_ app: XCUIApplication, _ id: String) -> XCUIElement { app.descendants(matching: .any)[id].firstMatch }
    @discardableResult
    private func timed(_ name: String, _ wanted: XCUIElement, timeout: TimeInterval = 30, _ act: () -> Void) -> Bool {
        act()
        let start = Date(), there = wanted.waitForExistence(timeout: timeout)
        print(String(format: "REAL ui_%@ %.0f%@", name, Date().timeIntervalSince(start) * 1000, there ? "" : " MISSING"))
        return there
    }

    func testListsAndOpeningANewAndAnOldTicket() {
        var app = launch([])
        timed("start_needs_you", app.buttons.matching(NSPredicate(format: "identifier BEGINSWITH 'needs-'")).firstMatch) {}
        snap(app, "needs-you")
        app.swipeUp(); snap(app, "needs-you-end"); app.terminate()
        app = launch(["-startTab", "tickets"])
        let row = app.buttons["tickets-recent-\(ws)|t_realnew"]
        timed("tickets_first_rows", row) {}
        snap(app, "tickets")
        app.swipeUp(); snap(app, "tickets-further-down"); app.swipeDown(); app.swipeDown()
        app.revealWhole(row)
        timed("open_new_ticket", any(app, "message-list")) { row.tap() }
        snap(app, "new-ticket-at-once")
        let start = Date(); app.swipeDown(velocity: .fast)
        print(String(format: "REAL ui_new_ticket_one_fling %.0f", Date().timeIntervalSince(start) * 1000))
        snap(app, "new-ticket-scrolled"); app.terminate()
        app = launch(["-startTab", "tickets"])
        let search = app.textFields["ticket-search"]
        XCTAssertTrue(search.waitForExistence(timeout: 20)); search.tap()
        let hit = app.buttons["tickets-here-\(ws)|t_realold"]
        timed("search_old_ticket", hit) { search.typeText("orch-9003") }
        if hit.exists { timed("open_old_ticket", any(app, "conversation-view")) { hit.tap() }; snap(app, "old-ticket-at-once"); Thread.sleep(forTimeInterval: 2); snap(app, "old-ticket") }
        else { XCTFail("the old ticket is not found"); snap(app, "no-old-ticket") }
    }

    /// A link in a message: it opens over the app and Done brings the ticket back.
    func testLinksInAMessage() {
        let app = launch(["-openChat", ws, "-openTicket", "t_realfiles"])
        XCTAssertTrue(any(app, "message-list").waitForExistence(timeout: 30))
        snap(app, "links")
        for (name, part) in [("web_link", "example.com/reports"), ("pull_request_link", "orch/pull/6844")] {
            let link = app.links.matching(NSPredicate(format: "label CONTAINS %@", part)).firstMatch
            for _ in 0..<4 where !link.isHittable { app.swipeDown() }
            guard link.isHittable else { print("REAL tap_\(name) NOT ON SCREEN"); XCTFail(name); snap(app, "no-\(name)"); continue }
            print("REAL tap_\(name) label_is_whole \(link.label.hasSuffix(name == "web_link" ? "#totals" : "/6844"))")
            let done = app.buttons["Done"].firstMatch
            if timed("tap_\(name)", done, { link.tap() }) { Thread.sleep(forTimeInterval: 2); snap(app, "\(name)-open"); done.tap(); _ = done.waitForNonExistence(timeout: 10) }
            else { XCTFail(name); snap(app, "no-\(name)") }
        }
        let chip = app.buttons["chip-ORCH-9003"].firstMatch
        for _ in 0..<4 where !chip.isHittable { app.swipeUp() }
        if chip.isHittable { timed("tap_ticket_key", app.buttons["chat-back"].firstMatch) { chip.tap() }; Thread.sleep(forTimeInterval: 2); snap(app, "ticket-key-open") }
        else { print("REAL tap_ticket_key NOT ON SCREEN"); XCTFail("ticket key"); snap(app, "no-ticket-key") }
    }

    /// One file of every kind from the ticket's media screen.
    func testAFileOfEveryKind() {
        let app = launch(["-openChat", ws, "-openTicket", "t_realfiles", "-openInfo", "YES"])
        let media = any(app, "info-media")
        XCTAssertTrue(media.waitForExistence(timeout: 30)); app.revealWhole(media); media.tap()
        func open(_ name: String) {
            let row = app.buttons["info-away-\(name)"]
            app.revealWhole(row)
            guard row.exists else { print("REAL file \(name) NOT LISTED"); XCTFail(name); snap(app, "no-\(name)"); return }
            let share = any(app, "artifact-share")
            let there = timed("open_\(name)", share) { row.tap() }
            Thread.sleep(forTimeInterval: 3)
            print("REAL file \(name) shown \(there) problem \(any(app, "artifact-problem").exists)")
            snap(app, "file-\(name)")
            app.buttons["artifact-close"].tap()
            _ = row.waitForNonExistence(timeout: 10)
        }
        open("stand.png")
        let tab = app.buttons["info-tab-files"]
        XCTAssertTrue(tab.waitForExistence(timeout: 10)); tab.tap()
        for name in ["clip.mp4", "sound.wav", "offer.pdf", "notes.txt", "run.log"] { open(name) }
        let webm = any(app, "info-away-clip.webm")
        app.revealWhole(webm)
        print("REAL file clip.webm row '\(webm.label)' can_tap \(app.buttons["info-away-clip.webm"].exists)")
        snap(app, "file-webm-row")
        // the links of the ticket
        let links = app.buttons["info-tab-links"]
        for _ in 0..<5 where !links.isHittable { app.swipeDown() }
        if links.isHittable { links.tap(); Thread.sleep(forTimeInterval: 1); snap(app, "links-tab") } else { print("REAL links_tab NOT ON SCREEN") }
    }
}
