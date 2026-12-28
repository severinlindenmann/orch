import XCTest

/// ORCH-4240: the Test build part of Settings, where the person turns on sending the smoothness report after a freeze.
/// Saves its pictures to ORCH_DRAFT_SHOTS when the mobile workflow names that folder (the run's "phone-shots").
final class SmoothnessReportUITests: XCTestCase {
    private func snap(_ app: XCUIApplication, _ name: String) {
        let a = XCTAttachment(screenshot: app.screenshot()); a.name = name; a.lifetime = .keepAlways; add(a)
        if let dir = ProcessInfo.processInfo.environment["ORCH_DRAFT_SHOTS"], FileManager.default.fileExists(atPath: dir) {
            try? app.screenshot().pngRepresentation.write(to: URL(fileURLWithPath: dir).appendingPathComponent("smoothness-\(name).png"))
        }
    }

    func testTheTestBuildSettings() {
        let app = XCUIApplication()
        app.launchArguments += ["-resetState", "YES", "-relayMode", "mock", "-seedPaired", "YES", "-startTab", "settings",
                                "-perfLog", "YES"]
        app.launch()
        let share = app.descendants(matching: .any)["share-smoothness-report"]
        XCTAssertTrue(app.descendants(matching: .any)["settings-connection"].waitForExistence(timeout: 20))
        app.revealWhole(share)
        XCTAssertTrue(share.waitForExistence(timeout: 10))
        app.swipeUp()
        let send = app.switches["freeze-reports"]
        app.revealWhole(send)
        XCTAssertTrue(send.waitForExistence(timeout: 10))
        XCTAssertEqual(send.value as? String, "0", "off until the person turns it on")
        snap(app, "settings")
        send.switches.firstMatch.tap()
        let place = app.buttons["freeze-reports-workspace"]
        XCTAssertTrue(place.waitForExistence(timeout: 10), "then it asks where to")
        XCTAssertEqual(send.value as? String, "1")
        app.swipeUp()
        snap(app, "settings-on")
        // the place can be changed, and the line under the switch names the new one
        place.tap()
        let others = app.buttons.matching(NSPredicate(format: "identifier BEGINSWITH 'freeze-to-' AND isSelected == NO"))
        XCTAssertTrue(others.firstMatch.waitForExistence(timeout: 5), "the menu lists the other workspaces")
        snap(app, "settings-pick")
        let name = others.firstMatch.label
        others.firstMatch.tap()
        XCTAssertTrue(app.staticTexts["At most once a day, to the Inbox of \(name), through your relay."].waitForExistence(timeout: 5))
    }
}
