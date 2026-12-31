import XCTest

/// ORCH-6756: a group between workspaces whose lines come on the one feed, as every workspace sends them today: it is in
/// the list, its room names who wrote each line, a file opens, and a text written there is sent. With pictures at the
/// normal and the largest text size (the mobile workflow keeps them as the run's "phone-shots").
final class GroupFeedUITests: XCTestCase {
    private static let slow: TimeInterval = 20
    override func setUp() { continueAfterFailure = false }

    @MainActor private func element(_ app: XCUIApplication, _ id: String) -> XCUIElement { app.descendants(matching: .any)[id].firstMatch }
    @MainActor private func snap(_ app: XCUIApplication, _ name: String) throws {
        sleep(1)
        let shot = app.screenshot()
        let kept = XCTAttachment(screenshot: shot)   // in the result bundle too: a run of named tests writes no phone-shots
        kept.name = "group-feed-\(name)"; kept.lifetime = .keepAlways
        add(kept)
        guard let out = ProcessInfo.processInfo.environment["ORCH_DRAFT_SHOTS"], FileManager.default.fileExists(atPath: out) else { return }
        try shot.pngRepresentation.write(to: URL(fileURLWithPath: out).appendingPathComponent("group-feed-\(name).png"))
    }
    @MainActor private func openGroup(_ size: String?, _ name: String) throws -> XCUIApplication {
        let app = XCUIApplication()
        app.launchArguments += ["-resetState", "YES", "-relayMode", "mock", "-homeTab", "chats", "-seedPaired", "YES",
                                "-mockGroups", "YES", "-mockGroupFeed", "YES"]
        if let size { app.launchArguments += ["-UIPreferredContentSizeCategoryName", size] }
        app.launch()
        let room = app.buttons["room-ws_finance001"]
        XCTAssertTrue(room.waitForExistence(timeout: Self.slow))
        app.revealWhole(room); room.tap()
        let row = element(app, "group-13-ws_finance001-grp_t_cartax2027")
        app.revealWhole(row)
        XCTAssertTrue(row.waitForExistence(timeout: Self.slow), "the group is under its workspace")
        try snap(app, name + "-list")
        row.tap()
        XCTAssertTrue(element(app, "group-members").waitForExistence(timeout: Self.slow))
        return app
    }

    @MainActor func testTheGroupItsFileAndAnAnswer() throws {
        let app = try openGroup(nil, "normal")
        let words = app.descendants(matching: .any).matching(NSPredicate(format: "label CONTAINS %@", "It is from March")).firstMatch
        XCTAssertTrue(words.waitForExistence(timeout: Self.slow), "a member's line")
        XCTAssertTrue(app.descendants(matching: .any).matching(NSPredicate(format: "label CONTAINS %@", "I will pay it on Friday")).firstMatch.exists)
        XCTAssertGreaterThan(app.staticTexts.matching(NSPredicate(format: "label == %@", "Home")).count, 0, "who wrote it")
        // the room opens at the open question (ORCH-6785); the file is further down, at the newest lines
        // by element(): with an unread count the button's own id is "jump-latest-jump-latest" (ORCH-6821)
        let jump = element(app, "jump-latest")
        XCTAssertTrue(jump.waitForExistence(timeout: Self.slow), "opened above the newest lines")
        jump.tap(); XCTAssertTrue(jump.waitForNonExistence(timeout: Self.slow))
        try snap(app, "normal-room")
        let file = app.buttons.matching(NSPredicate(format: "label == %@", "Open Car tax letter")).allElementsBoundByIndex.last
        let picture = try XCTUnwrap(file, "the file of a line")
        XCTAssertTrue(picture.isHittable)
        picture.tap()
        let close = element(app, "artifact-close")
        XCTAssertTrue(close.waitForExistence(timeout: Self.slow), "the file opens")
        try snap(app, "normal-file")
        close.tap()
        let field = element(app, "composer-field")
        XCTAssertTrue(field.waitForExistence(timeout: Self.slow))
        field.tap()
        // the words go in one step: typing them key by key is slow on a busy machine
        field.typeText("Thanks both")
        element(app, "composer-send").tap()
        let sent = app.descendants(matching: .any).matching(NSPredicate(format: "label CONTAINS %@", "Thanks both")).firstMatch
        XCTAssertTrue(sent.waitForExistence(timeout: Self.slow))
        try snap(app, "normal-sent")
    }

    /// ORCH-6785: the permission of a member is answered on the group's card.
    @MainActor private func answersThePermission(_ size: String?, _ name: String) throws {
        let app = try openGroup(size, name + "-permission")
        let once = app.buttons["Allow once"]
        XCTAssertTrue(once.waitForExistence(timeout: Self.slow), "the room opens at the open question, with its answers")
        XCTAssertTrue(app.buttons["Always"].exists); XCTAssertTrue(app.buttons["No"].exists)
        try snap(app, name + "-permission-card")
        // ORCH-6821: the button exists also when the room stayed at the newest lines; at the normal size it must be on screen
        if size == nil {
            let onScreen = XCTNSPredicateExpectation(predicate: NSPredicate(format: "hittable == true"), object: once)
            XCTAssertEqual(XCTWaiter.wait(for: [onScreen], timeout: Self.slow), .completed, "the room opens at the open question")
        } else {
            // the question is read first, then one button under the other, so no word breaks
            XCTAssertTrue(app.staticTexts["Bank: let Finance give tasks?"].firstMatch.isHittable, "the room opens at the question")
            XCTAssertLessThanOrEqual(once.frame.maxY, app.buttons["Always"].frame.minY)
            XCTAssertLessThanOrEqual(app.buttons["Always"].frame.maxY, app.buttons["No"].frame.minY)
        }
        XCTAssertGreaterThanOrEqual(once.frame.height, 44, "the whole button takes a tap, not only its words")
        app.revealWhole(once); once.tap()
        XCTAssertTrue(app.staticTexts["You allowed Bank once"].firstMatch.waitForExistence(timeout: Self.slow))
        XCTAssertFalse(once.exists)
        try snap(app, name + "-permission-answered")
    }
    @MainActor func testThePermissionIsAnsweredInTheGroup() throws { try answersThePermission(nil, "normal") }
    @MainActor func testThePermissionAtTheLargestText() throws { try answersThePermission("UICTContentSizeCategoryAccessibilityXXXL", "largest") }

    @MainActor func testTheGroupAtTheLargestText() throws {
        let app = try openGroup("UICTContentSizeCategoryAccessibilityXXXL", "largest")
        // the room opens at the open question; at this size that fills the screen, the newest line is further down
        XCTAssertTrue(app.staticTexts["Waiting for your OK"].firstMatch.waitForExistence(timeout: Self.slow))
        try snap(app, "largest-question")
        let newest = app.descendants(matching: .any).matching(NSPredicate(format: "label CONTAINS %@", "I will pay it on Friday")).firstMatch
        let jump = app.buttons["jump-latest"]
        for _ in 0..<8 where !newest.exists { if jump.exists, jump.isHittable { jump.tap() } else { element(app, "group-messages").swipeUp() } }
        XCTAssertTrue(newest.waitForExistence(timeout: Self.slow))
        try snap(app, "largest-room")
        for i in 1...3 { element(app, "group-messages").swipeDown(); try snap(app, "largest-room-\(i)") }
    }
}
