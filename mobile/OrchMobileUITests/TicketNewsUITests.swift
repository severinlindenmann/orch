import XCTest

/// News of a ticket (ORCH-5921): no line before the person writes, then "News on", one tap ends it.
final class TicketNewsUITests: XCTestCase {
    private let slow: TimeInterval = 20

    override func setUp() { continueAfterFailure = false }
    @MainActor private func shot(_ app: XCUIApplication, _ name: String) {
        let a = XCTAttachment(screenshot: app.screenshot()); a.name = name; a.lifetime = .keepAlways; add(a)
    }

    @MainActor func testAnOwnLineTurnsNewsOnAndOneTapTurnsThemOff() {
        let app = XCUIApplication()
        app.launchArguments = ["-resetState", "YES", "-relayMode", "mock", "-homeTab", "chats", "-seedPaired", "YES", "-openChat", "ws_pilatus001", "-openTicket", "t_7k3f9q"]
        app.launch()
        let field = app.descendants(matching: .any)["composer-field"].firstMatch
        XCTAssertTrue(field.waitForExistence(timeout: slow))
        let news = app.buttons["ticket-news"]
        XCTAssertFalse(news.exists, "opening a ticket does not turn its news on")
        field.tap(); field.typeText("How far are you?")
        app.descendants(matching: .any)["composer-send"].firstMatch.tap()
        XCTAssertTrue(news.waitForExistence(timeout: slow))
        XCTAssertTrue(news.label.contains("News on"))
        shot(app, "ticket-news-on")
        news.tap()
        let off = XCTNSPredicateExpectation(predicate: NSPredicate(format: "label CONTAINS 'News off'"), object: news)
        XCTAssertEqual(XCTWaiter.wait(for: [off], timeout: slow), .completed)
        shot(app, "ticket-news-off")
    }
}
