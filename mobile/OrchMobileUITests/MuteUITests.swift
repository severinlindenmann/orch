import XCTest

final class MuteUITests: XCTestCase {
    /// On a slow CI runner one lookup of an element took 3 to 4 s, so a 5 s wait ended before the second look although
    /// the app had changed within a second of the tap (ORCH-4765, seen in the recordings). A wait ends as soon as it is true.
    private let slow: TimeInterval = 20

    override func setUp() { continueAfterFailure = false }

    func testMuteAllAndTurnOn() {
        let app = XCUIApplication()
        app.launchArguments = ["-resetState", "YES", "-relayMode", "mock", "-homeTab", "chats", "-seedPaired", "YES"]
        app.launch()
        XCTAssertTrue(app.buttons["settings-button"].waitForExistence(timeout: 15))
        app.buttons["settings-button"].tap()
        let toggle = app.switches["mute-all"]
        XCTAssertTrue(toggle.waitForExistence(timeout: slow))
        toggle.tap()
        XCTAssertTrue(app.buttons["1 hour"].waitForExistence(timeout: slow))
        app.buttons["1 hour"].tap()
        let enabled = XCTNSPredicateExpectation(predicate: NSPredicate(format: "value == '1'"), object: toggle)
        XCTAssertEqual(XCTWaiter.wait(for: [enabled], timeout: slow), .completed)
        app.navigationBars.buttons.firstMatch.tap()
        let banner = app.descendants(matching: .any)["mute-all-banner"].firstMatch
        XCTAssertTrue(banner.waitForExistence(timeout: slow))
        app.buttons["mute-all-off"].tap()
        let gone = XCTNSPredicateExpectation(predicate: NSPredicate(format: "exists == false"), object: banner)
        XCTAssertEqual(XCTWaiter.wait(for: [gone], timeout: slow), .completed)
    }

    func testWorkspaceMuteShowsOnRow() {
        let app = XCUIApplication()
        app.launchArguments = ["-resetState", "YES", "-relayMode", "mock", "-homeTab", "chats", "-seedPaired", "YES", "-openChat", "ws_pilatus001"]
        app.launch()
        let mute = app.buttons["chat-mute"]
        XCTAssertTrue(mute.waitForExistence(timeout: 15))
        mute.tap()
        let forever = app.buttons["Until I unmute"]
        XCTAssertTrue(forever.waitForExistence(timeout: slow))
        forever.tap()
        let unmuting = XCTNSPredicateExpectation(predicate: NSPredicate(format: "label == 'Unmute'"), object: mute)
        XCTAssertEqual(XCTWaiter.wait(for: [unmuting], timeout: slow), .completed)
        // -openChat may sit below the workspace screen: go back until the Chats list shows.
        let row = app.buttons["room-ws_pilatus001"]
        for _ in 0..<3 where !row.exists {
            let back = app.buttons["BackButton"].firstMatch
            guard back.waitForExistence(timeout: 3) else { break }
            back.tap()
            _ = row.waitForExistence(timeout: 3)
        }
        XCTAssertTrue(row.waitForExistence(timeout: slow))
        // The row is one button: its children (the bell-slash) are merged into its label.
        XCTAssertTrue(row.images["Muted"].exists || row.label.contains("Muted"), "row label: \(row.label)")
    }

    func testX8MuteOneWorkspaceOthersStillOn() {
        let app = XCUIApplication()
        app.launchArguments = ["-resetState", "YES", "-relayMode", "mock", "-homeTab", "chats", "-seedPaired", "YES", "-openChat", "ws_reports001"]
        app.launch()
        let mute = app.buttons["chat-mute"]
        XCTAssertTrue(mute.waitForExistence(timeout: 15))
        waitForLabel("Mute", on: mute)
        mute.tap()
        let forever = app.buttons["Until I unmute"]
        XCTAssertTrue(forever.waitForExistence(timeout: slow))
        forever.tap()
        waitForLabel("Unmute", on: mute)

        returnToChats(app, workspace: "ws_reports001")
        let reports = app.buttons["room-ws_reports001"]
        let pilatus = app.buttons["room-ws_pilatus001"]
        waitForMutedRow(reports, muted: true)
        XCTAssertTrue(pilatus.waitForExistence(timeout: slow))
        waitForMutedRow(pilatus, muted: false)

        reports.tap()
        XCTAssertTrue(mute.waitForExistence(timeout: slow))
        waitForLabel("Unmute", on: mute)
        mute.tap()
        waitForLabel("Mute", on: mute)
        returnToChats(app, workspace: "ws_reports001")
        waitForMutedRow(reports, muted: false)
    }

    func testMuteOneGroup() {
        let app = XCUIApplication()
        app.launchArguments = ["-resetState", "YES", "-relayMode", "mock", "-homeTab", "chats", "-seedPaired", "YES", "-mockMuteGroupPair", "YES"]
        app.launch()
        XCTAssertTrue(app.descendants(matching: .any)["chat-search"].firstMatch.waitForExistence(timeout: 15))
        // Existing group UI tests navigate via the list; there is no group launch route.
        openGroup(app, host: "ws_finance001")
        let mute = app.buttons["chat-mute"]
        waitForLabel("Mute", on: mute)
        mute.tap()
        XCTAssertTrue(app.buttons["1 hour"].waitForExistence(timeout: slow))
        app.buttons["1 hour"].tap()
        waitForLabel("Unmute", on: mute)
        XCTAssertTrue(app.buttons["group-back"].waitForExistence(timeout: slow))
        app.buttons["group-back"].tap()

        openGroup(app, host: "ws_home000001")
        waitForLabel("Mute", on: mute)
        app.buttons["group-back"].tap()
        openGroup(app, host: "ws_finance001")
        waitForLabel("Unmute", on: mute)
    }

    func testMuteAllShowsBannerAcrossScreens() {
        let app = XCUIApplication()
        let arguments = ["-relayMode", "mock", "-homeTab", "chats", "-seedPaired", "YES", "-mockPersistMuteAll", "YES"]
        app.launchArguments = ["-resetState", "YES"] + arguments
        app.launch()
        XCTAssertTrue(app.buttons["settings-button"].waitForExistence(timeout: 15))
        app.buttons["settings-button"].tap()
        let toggle = app.switches["mute-all"]
        XCTAssertTrue(toggle.waitForExistence(timeout: slow))
        toggle.tap()
        XCTAssertTrue(app.buttons["1 hour"].waitForExistence(timeout: slow))
        app.buttons["1 hour"].tap()
        let enabled = XCTNSPredicateExpectation(predicate: NSPredicate(format: "value == '1'"), object: toggle)
        XCTAssertEqual(XCTWaiter.wait(for: [enabled], timeout: slow), .completed)
        app.navigationBars.buttons.firstMatch.tap()
        let banner = app.descendants(matching: .any)["mute-all-banner"].firstMatch
        XCTAssertTrue(banner.waitForExistence(timeout: slow))
        let room = app.buttons["room-ws_pilatus001"]
        XCTAssertTrue(room.waitForExistence(timeout: slow))
        room.tap()
        XCTAssertTrue(app.buttons["chat-mute"].waitForExistence(timeout: slow))
        returnToChats(app, workspace: "ws_pilatus001")
        XCTAssertTrue(banner.waitForExistence(timeout: slow))

        app.terminate()
        app.launchArguments = arguments // Preserve the fake relay's state across the process restart.
        app.launch()
        XCTAssertTrue(room.waitForExistence(timeout: 15))
        XCTAssertTrue(banner.waitForExistence(timeout: slow))
        XCTAssertTrue(app.buttons["mute-all-off"].waitForExistence(timeout: slow))
        app.buttons["mute-all-off"].tap()
        let gone = XCTNSPredicateExpectation(predicate: NSPredicate(format: "exists == false"), object: banner)
        XCTAssertEqual(XCTWaiter.wait(for: [gone], timeout: slow), .completed)
    }

    private func waitForLabel(_ label: String, on element: XCUIElement) {
        XCTAssertTrue(element.waitForExistence(timeout: slow))
        let expectation = XCTNSPredicateExpectation(predicate: NSPredicate(format: "label == %@", label), object: element)
        XCTAssertEqual(XCTWaiter.wait(for: [expectation], timeout: slow), .completed)
    }

    private func waitForMutedRow(_ row: XCUIElement, muted: Bool) {
        // Slow CI runners can take more than five seconds to refresh the workspace row.
        XCTAssertTrue(row.waitForExistence(timeout: 15))
        let predicate = NSPredicate { object, _ in
            guard let row = object as? XCUIElement, row.exists else { return false }
            return (row.images["Muted"].exists || row.label.contains("Muted")) == muted
        }
        let expectation = XCTNSPredicateExpectation(predicate: predicate, object: row)
        XCTAssertEqual(XCTWaiter.wait(for: [expectation], timeout: 15), .completed, "row label: \(row.label)")
    }

    private func returnToChats(_ app: XCUIApplication, workspace: String) {
        let row = app.buttons["room-" + workspace]
        for _ in 0..<3 where !row.exists {
            let back = app.buttons["BackButton"].firstMatch
            guard back.waitForExistence(timeout: 3) else { break }
            back.tap()
            _ = row.waitForExistence(timeout: 3)
        }
        XCTAssertTrue(row.waitForExistence(timeout: slow))
    }

    private func openGroup(_ app: XCUIApplication, host: String) {
        let row = app.descendants(matching: .any)["group-\(host.utf8.count)-\(host)-grp_t_mutepair"].firstMatch
        // Draft A: a group sits under its workspace. Go back to the Workspaces list, then into the group's workspace.
        let search = app.descendants(matching: .any)["chat-search"].firstMatch
        for _ in 0..<3 where !search.exists {
            let back = app.buttons["BackButton"].firstMatch
            guard back.waitForExistence(timeout: 3) else { break }
            back.tap()
            _ = search.waitForExistence(timeout: 3)
        }
        XCTAssertTrue(search.waitForExistence(timeout: slow))
        let room = app.buttons["room-" + host]
        if room.waitForExistence(timeout: 5) { room.tap() }   // a group whose workspace is not listed stays on the first screen
        for _ in 0..<6 where !(row.exists && row.isHittable) { app.swipeUp() }
        // Returning from a room preserves the list offset; the other host may be above it.
        for _ in 0..<6 where !(row.exists && row.isHittable) { app.swipeDown() }
        XCTAssertTrue(row.waitForExistence(timeout: slow))
        XCTAssertTrue(row.isHittable)
        row.tap()
        XCTAssertTrue(app.buttons["group-members"].waitForExistence(timeout: slow))
        XCTAssertEqual(app.buttons["group-members"].label, "Mute isolation")
    }

}
