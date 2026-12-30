import XCTest

final class TalkInsteadUITests: XCTestCase {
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

    /// ORCH-6572: "Type instead" has a way back.
    func testTypeInsteadLeadsBackToTalking() {
        let app = launch(["-fakeVoice", "YES", "-openNewChat", "YES"])
        XCTAssertTrue(app.buttons["nt-type"].waitToTap(timeout: 20)); app.buttons["nt-type"].tap()
        let talk = app.buttons["nt-talk"]
        XCTAssertTrue(talk.waitForExistence(timeout: 10))
        snap(app, "type-instead")
        talk.tap()
        XCTAssertTrue(app.buttons["nt-done"].waitForExistence(timeout: 10))
    }
}
