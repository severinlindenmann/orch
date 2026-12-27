import XCTest

/// ORCH-6362 on the demo of a phone after months of use (`-mockBig YES`, Home's computer is off): the step in the list of
/// tickets, a computer that is not reachable, the title, the files and Add in a ticket, the bar of the Inbox and the
/// short Settings. The pictures are kept in the result bundle.
final class PhoneTicketsSettingsUITests: XCTestCase {
    override func setUp() { continueAfterFailure = false }
    private let pilatus = "ws_pilatus001", home = "ws_home000001"

    private func snap(_ app: XCUIApplication, _ name: String) {
        let a = XCTAttachment(screenshot: app.screenshot()); a.name = name; a.lifetime = .keepAlways; add(a)
    }
    private func launch(_ extra: [String], big: Bool = true, largest: Bool = false) -> XCUIApplication {
        let app = XCUIApplication()
        app.launchArguments = ["-resetState", "YES", "-relayMode", "mock", "-seedPaired", "YES", "-homeTab", "chats"] + (big ? ["-mockBig", "YES"] : []) + extra
        if largest { app.launchArguments += ["-UIPreferredContentSizeCategoryName", "UICTContentSizeCategoryAccessibilityXXXL"] }
        app.launch()
        return app
    }
    private func el(_ app: XCUIApplication, _ id: String) -> XCUIElement { app.descendants(matching: .any)[id].firstMatch }
    private func back(_ app: XCUIApplication) { app.navigationBars.buttons.element(boundBy: 0).tap() }

    /// Points 3, 4 and 6 in one walk: Files and links opens everything, Add is in Chat info, the title has two lines, and
    /// picked Inbox items have their buttons in the bar only.
    func testTheHeadOfATicketAndTheBarOfTheInbox() {
        var app = launch(["-openChat", pilatus, "-openTicket", "t_big0001"])
        let files = app.buttons["ticket-files"], steps = el(app, "tasks-toggle")
        XCTAssertTrue(files.waitForExistence(timeout: 20)); XCTAssertTrue(steps.exists)
        XCTAssertEqual(files.label, "Files and links, 7")
        XCTAssertEqual(files.frame.midY, steps.frame.midY, accuracy: 2, "one row with the steps")
        XCTAssertFalse(el(app, "team-chat-add").exists, "nobody else takes part: no row for Add")
        snap(app, "six-4-files-button")
        files.tap()
        let all = app.buttons["info-tab-all"]
        XCTAssertTrue(all.waitForExistence(timeout: 10)); XCTAssertTrue(all.isSelected, "all kinds first")
        let picture = app.buttons.matching(NSPredicate(format: "identifier BEGINSWITH 'info-item-'")).firstMatch
        let onComputer = app.buttons["info-away-notes.txt"]
        XCTAssertTrue(picture.waitForExistence(timeout: 10)); XCTAssertTrue(onComputer.exists)
        XCTAssertLessThan(picture.frame.minY, onComputer.frame.minY, "newest first")
        snap(app, "six-4-files-all")
        back(app)
        XCTAssertTrue(files.waitForExistence(timeout: 10))
        app.buttons["chat-info"].tap()
        let add = app.buttons["info-add"]
        XCTAssertTrue(add.waitForExistence(timeout: 10)); app.revealWhole(add)
        snap(app, "six-3-add-in-info")
        add.tap()
        XCTAssertTrue(el(app, "team-add-tab-workspaces").waitForExistence(timeout: 10), "Add stays possible with one workspace")
        app.terminate()

        app = launch(["-openChat", pilatus, "-openTicket", "t_big0041"])
        let title = app.staticTexts["chat-title"]
        XCTAssertTrue(title.waitForExistence(timeout: 20))
        XCTAssertEqual(title.label, "Spring fair offer: send to everybody who asked last year")
        XCTAssertGreaterThan(title.frame.height, 30, "two lines")
        XCTAssertFalse(files.exists, "no files, no links: no button")
        snap(app, "six-3-title")
        let bar = app.navigationBars.firstMatch.frame
        XCTAssertGreaterThanOrEqual(title.frame.minY, bar.minY - 1, "under the clock, not over it")
        XCTAssertLessThanOrEqual(title.frame.maxY, bar.maxY + 1)
        XCTAssertLessThanOrEqual(el(app, "chat-status").frame.maxY, el(app, "tasks-toggle").frame.midY - 6, "the line under it is clear of the steps")
        app.terminate()

        app = launch(["-startTab", "inbox"], big: false)
        let main = app.buttons["inbox-main-b_kitchen00000001"]
        XCTAssertTrue(main.waitForExistence(timeout: 20))
        app.buttons["inbox-tile-m_ib00000000000001"].tap(); app.buttons["inbox-tile-m_ib00000000000002"].tap()
        let words = app.staticTexts["inbox-bar-words"]
        XCTAssertTrue(words.waitForExistence(timeout: 5))
        XCTAssertEqual(words.label, "2 picked, for PIL-412 Kitchen offer Meier")
        for id in ["main", "other", "new", "more"] {
            XCTAssertFalse(app.descendants(matching: .any)["inbox-\(id)-b_kitchen00000001"].exists, "only the bar has buttons: \(id)")
        }
        for id in ["put", "other", "more", "clear"] { XCTAssertTrue(app.descendants(matching: .any)["inbox-bar-\(id)"].firstMatch.exists, id) }
        snap(app, "six-6-inbox-bar")
        app.buttons["inbox-bar-clear"].tap()
        XCTAssertTrue(main.waitForExistence(timeout: 5), "nothing picked: the card has its buttons again")
    }

    /// Points 1 and 2: the list names the step or says that the computer is not reachable; the ticket says since when.
    func testTheStepAndAComputerThatIsNotReachable() {
        var app = launch(["-startTab", "tickets"])
        let works = app.buttons["tickets-recent-ws_reports001|t_big1000"], away = app.buttons["tickets-recent-\(home)|t_big5000"]
        XCTAssertTrue(works.waitForExistence(timeout: 20))
        XCTAssertTrue(works.label.contains("Working · step 1 of 5: Read what is there"), works.label)
        app.reveal(away)
        XCTAssertTrue(away.label.contains("Computer not reachable"), away.label); XCTAssertFalse(away.label.contains("Working"), away.label)
        snap(app, "six-1-list")
        app.terminate()

        app = launch(["-openChat", home, "-openTicket", "t_big5000"])
        let head = el(app, "chat-away"), line = el(app, "composer-away")
        XCTAssertTrue(head.waitForExistence(timeout: 20)); XCTAssertEqual(head.label, "Computer not reachable, Home")
        XCTAssertTrue(line.exists)
        XCTAssertTrue(line.label.hasPrefix("Not reachable since "), line.label)
        XCTAssertTrue(line.label.hasSuffix(". It reads your text when it is back."), line.label)
        snap(app, "six-2-not-reachable")
        app.terminate()

        app = launch(["-openChat", pilatus, "-openTicket", "t_big0001"])
        XCTAssertTrue(app.buttons["ticket-files"].waitForExistence(timeout: 20))
        XCTAssertFalse(el(app, "chat-away").exists); XCTAssertFalse(el(app, "composer-away").exists)
    }

    /// Point 5: the workspaces behind one line, the two security settings behind another, and the end is on the screen.
    func testSettingsFitsOnOneScreen() {
        let app = launch(["-startTab", "settings"])
        let line = app.buttons["settings-workspaces"]
        XCTAssertTrue(line.waitForExistence(timeout: 20))
        XCTAssertTrue(line.label.contains("6 workspaces"), line.label); XCTAssertTrue(line.label.contains("5 online · Home not reachable"), line.label)
        XCTAssertFalse(app.buttons["settings-ws-\(home)"].exists)
        XCTAssertTrue(app.buttons["security-settings"].isHittable, "reached without scrolling")
        snap(app, "six-5-settings")
        app.buttons["security-settings"].tap()
        XCTAssertTrue(app.switches["accepted-only"].waitForExistence(timeout: 10)); XCTAssertTrue(el(app, "phone-fingerprint").exists)
        snap(app, "six-5-security")
        back(app)
        XCTAssertTrue(line.waitForExistence(timeout: 10)); line.tap()
        XCTAssertTrue(app.buttons["settings-ws-\(home)"].waitForExistence(timeout: 10))
        snap(app, "six-5-workspaces")
    }

    /// The title at the largest letters: whole lines inside the bar, nothing of it under the messages.
    func testTheTitleAtTheLargestLetters() {
        let app = launch(["-openChat", pilatus, "-openTicket", "t_big0041"], largest: true)
        let title = app.staticTexts["chat-title"]
        XCTAssertTrue(title.waitForExistence(timeout: 20))
        snap(app, "six-3-title-largest")
        let bar = app.navigationBars.firstMatch.frame
        XCTAssertGreaterThanOrEqual(title.frame.minY, bar.minY - 1); XCTAssertLessThanOrEqual(title.frame.maxY, bar.maxY + 1)
        XCTAssertLessThanOrEqual(title.frame.maxX, app.buttons["chat-info"].frame.minX + 1, "beside the buttons")
    }
}
