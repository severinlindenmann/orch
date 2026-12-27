import XCTest

/// The Inbox tab (ORCH-4005, look M) on the demo relay: a drop card with its one main button, picking part of a drop,
/// the bar that names the ticket, Undo, and an item opened with time, place and camera. Saves its pictures to
/// ORCH_DRAFT_SHOTS when the mobile workflow names that folder (the run's "phone-shots").
final class InboxUITests: XCTestCase {
    private func launch() -> XCUIApplication {
        let app = XCUIApplication()
        app.launchArguments += ["-resetState", "YES", "-relayMode", "mock", "-homeTab", "chats", "-seedPaired", "YES", "-undoSeconds", "4", "-startTab", "inbox"]
        app.launch()
        return app
    }

    private func snap(_ app: XCUIApplication, _ name: String) {
        let a = XCTAttachment(screenshot: app.screenshot()); a.name = name; a.lifetime = .keepAlways; add(a)
        if let dir = ProcessInfo.processInfo.environment["ORCH_DRAFT_SHOTS"], FileManager.default.fileExists(atPath: dir) {
            try? app.screenshot().pngRepresentation.write(to: URL(fileURLWithPath: dir).appendingPathComponent("inbox-\(name).png"))
        }
    }

    func testPickPartOfADropPutItOnTheProposedTicketAndUndo() {
        let app = launch()
        let any = app.descendants(matching: .any)
        XCTAssertTrue(any["inbox-drop-b_kitchen00000001"].waitForExistence(timeout: 20), "the drop card")
        let main = app.buttons["inbox-main-b_kitchen00000001"]
        XCTAssertTrue(main.waitForExistence(timeout: 5))
        XCTAssertEqual(main.label, "Put all 4 on PIL-412 Kitchen offer Meier")
        XCTAssertTrue(app.buttons["inbox-other-b_kitchen00000001"].exists)
        XCTAssertTrue(app.buttons["inbox-new-b_kitchen00000001"].exists)
        snap(app, "01-drops")

        app.buttons["inbox-tile-m_ib00000000000001"].tap()
        app.buttons["inbox-tile-m_ib00000000000002"].tap()
        XCTAssertTrue(any["inbox-selected-b_kitchen00000001"].waitForExistence(timeout: 5))
        XCTAssertEqual(app.staticTexts["inbox-selected-b_kitchen00000001"].label, "2 of 4 selected")
        XCTAssertFalse(main.exists, "items picked: the card has no buttons (ORCH-6362)")
        XCTAssertFalse(app.buttons["inbox-other-b_kitchen00000001"].exists)
        XCTAssertEqual(app.staticTexts["inbox-bar-words"].label, "2 picked, for PIL-412 Kitchen offer Meier")
        let bar = app.buttons["inbox-bar-put"]
        XCTAssertTrue(bar.waitForExistence(timeout: 5))
        XCTAssertEqual(bar.label, "Put 2 on PIL-412")
        snap(app, "02-selected")

        bar.tap()
        let undo = app.buttons["inbox-undo"]
        XCTAssertTrue(undo.waitForExistence(timeout: 5), "Undo after Put")
        XCTAssertTrue(main.waitForExistence(timeout: 5))
        XCTAssertEqual(main.label, "Put all 2 on PIL-412 Kitchen offer Meier", "the two put items left the waiting ones")
        snap(app, "03-put-with-undo")
        undo.tap()
        XCTAssertTrue(main.waitForExistence(timeout: 5))
        XCTAssertEqual(main.label, "Put all 4 on PIL-412 Kitchen offer Meier", "Undo before the send: nothing moved")
    }

    func testAnItemOpensWithTimePlaceAndCameraAndPlusOffersTheWays() {
        let app = launch()
        let open = app.buttons["inbox-open-m_ib00000000000001"]
        XCTAssertTrue(open.waitForExistence(timeout: 20))
        open.tap()
        XCTAssertTrue(app.descendants(matching: .any)["inbox-item-details"].waitForExistence(timeout: 5))
        XCTAssertTrue(app.staticTexts["iPhone 17"].exists)
        snap(app, "04-item-opened")
        app.swipeDown(velocity: .fast)

        let plus = app.buttons["inbox-add"]
        XCTAssertTrue(plus.waitForExistence(timeout: 5))
        plus.tap()
        XCTAssertTrue(app.buttons["Voice note"].waitForExistence(timeout: 5))
        XCTAssertTrue(app.buttons["Photo, camera or file"].exists)
        snap(app, "05-plus")
    }

    func testTheMailDropProposesANewTicket() {
        let app = launch()
        let main = app.buttons["inbox-main-b_mailinvoice0001"]
        app.swipeUp()
        XCTAssertTrue(main.waitForExistence(timeout: 20))
        XCTAssertEqual(main.label, "New ticket")
        XCTAssertTrue(app.staticTexts["No open ticket is about this invoice."].exists)
        snap(app, "06-new-ticket-proposed")
    }
}
