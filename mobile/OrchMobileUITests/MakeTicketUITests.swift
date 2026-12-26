import XCTest

final class MakeTicketUITests: XCTestCase {
    override func setUp() { continueAfterFailure = false }

    func testMakeTicket() {
        let app = XCUIApplication()
        app.launchArguments += ["-resetState", "YES", "-relayMode", "mock", "-homeTab", "chats", "-seedPaired", "YES",
                                "-mockMakeTicket", "YES", "-watchLoop", "YES", "-openChat", "ws_pilatus001"]
        app.launch()
        let general = app.buttons["general-ws_pilatus001"]
        XCTAssertTrue(general.waitForExistence(timeout: 20))
        general.tap()
        let card = app.descendants(matching: .any)["make-ticket-card"].firstMatch
        XCTAssertTrue(card.waitForExistence(timeout: 10))
        let make = app.buttons["make-ticket"]
        XCTAssertTrue(make.waitForExistence(timeout: 10))
        make.tap()
        let progressOrMade = card.staticTexts.matching(NSPredicate(format: "label == %@ OR label BEGINSWITH %@", "Making ticket…", "Ticket made")).firstMatch
        XCTAssertTrue(progressOrMade.waitForExistence(timeout: 10))
        XCTAssertTrue(card.staticTexts.matching(NSPredicate(format: "label BEGINSWITH %@", "Ticket made")).firstMatch.waitForExistence(timeout: 10))
        XCTAssertFalse(make.exists)
        XCTAssertFalse(app.buttons["make-ticket-not-now"].exists)
    }

    func testMakeTicketRefused() {
        let app = XCUIApplication()
        app.launchArguments += ["-resetState", "YES", "-relayMode", "mock", "-homeTab", "chats", "-seedPaired", "YES",
                                "-mockMakeTicket", "YES", "-watchLoop", "YES", "-mockMakeTicketRefuse", "YES", "-openChat", "ws_pilatus001"]
        app.launch()
        let general = app.buttons["general-ws_pilatus001"]
        XCTAssertTrue(general.waitForExistence(timeout: 20))
        general.tap()
        let make = app.buttons["make-ticket"]
        XCTAssertTrue(make.waitForExistence(timeout: 10))
        make.tap()
        let card = app.descendants(matching: .any)["make-ticket-card"].firstMatch
        XCTAssertTrue(card.staticTexts["Couldn't make the ticket"].waitForExistence(timeout: 10))
        XCTAssertFalse(make.exists)
        XCTAssertFalse(app.buttons["make-ticket-not-now"].exists)
    }
}
