import XCTest

final class InboxCloseUITests: XCTestCase {
    override func setUp() { continueAfterFailure = false }

    private func launch(_ extra: [String]) -> XCUIApplication {
        let app = XCUIApplication()
        app.launchArguments = ["-resetState", "YES", "-relayMode", "mock", "-homeTab", "chats", "-seedPaired", "YES"] + extra
        app.launch()
        return app
    }
    private func any(_ app: XCUIApplication, _ id: String) -> XCUIElement { app.descendants(matching: .any)[id].firstMatch }
    private func snap(_ app: XCUIApplication, _ name: String) {
        let a = XCTAttachment(screenshot: app.screenshot()); a.name = name; a.lifetime = .keepAlways; add(a)
    }

    /// ORCH-6572: every sheet of the Inbox can be closed with a button.
    func testAnInboxItemHasACloseButton() {
        let app = launch(["-startTab", "inbox"])
        let open = app.buttons["inbox-open-m_ib00000000000001"]
        XCTAssertTrue(open.waitToTap(timeout: 20)); open.tap()
        let details = any(app, "inbox-item-details")
        XCTAssertTrue(details.waitForExistence(timeout: 10))
        snap(app, "inbox-item-close")
        app.buttons["Close"].firstMatch.tap()
        XCTAssertTrue(details.waitForNonExistence(timeout: 10))
    }
}
