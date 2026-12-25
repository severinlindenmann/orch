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
        app.launchArguments += ["-resetState", "YES", "-relayMode", "mock", "-seedPaired", "YES", "-mockFind", "YES"]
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
}
