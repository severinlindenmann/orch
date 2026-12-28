import XCTest

/// ORCH-6552: faults found on the phone in the full test of December 2026 that only a running app shows.
final class FullTestPhoneUITests: XCTestCase {
    override func setUp() { continueAfterFailure = false }

    private func launch(_ extra: [String], reset: Bool = true) -> XCUIApplication {
        let app = XCUIApplication()
        app.launchArguments = (reset ? ["-resetState", "YES"] : []) + ["-relayMode", "mock", "-homeTab", "chats", "-seedPaired", "YES"] + extra
        app.launch()
        return app
    }
    private func any(_ app: XCUIApplication, _ id: String) -> XCUIElement { app.descendants(matching: .any)[id].firstMatch }
    private func snap(_ app: XCUIApplication, _ name: String) {
        let a = XCTAttachment(screenshot: app.screenshot()); a.name = "fault-" + name; a.lifetime = .keepAlways; add(a)
    }
    private func unread(_ label: String) -> Int {
        label.firstMatch(of: /(\d+) unread/).flatMap { Int($0.1) } ?? 0
    }

    /// The search said 6, 4 and 3 unread for tickets whose row says 1.
    func testTheSearchCountsUnreadAsTheListDoes() {
        let app = launch(["-openChat", "ws_pilatus001"])
        let rows = app.buttons.matching(NSPredicate(format: "identifier BEGINSWITH 'ticket-ws_pilatus001|'"))
        XCTAssertTrue(rows.firstMatch.waitForExistence(timeout: 20))
        var listed: [String: Int] = [:]
        for row in rows.allElementsBoundByIndex { listed[row.identifier] = unread(row.label) }
        snap(app, "unread-list")
        app.buttons["BackButton"].firstMatch.tap()
        let search = any(app, "chat-search")
        XCTAssertTrue(search.waitForExistence(timeout: 10)); search.tap(); search.typeText("PIL")
        XCTAssertTrue(rows.firstMatch.waitForExistence(timeout: 15))
        snap(app, "unread-search")
        var compared = 0
        for row in rows.allElementsBoundByIndex {
            guard let there = listed[row.identifier] else { continue }
            XCTAssertEqual(unread(row.label), there, row.label); compared += 1
        }
        XCTAssertGreaterThan(compared, 1)
        XCTAssertGreaterThan(listed.values.max() ?? 0, 0, "one of them has news")
        for word in ["today", "yesterday"] {
            XCTAssertEqual(rows.matching(NSPredicate(format: "label CONTAINS %@", ", " + word + " ·")).count, 0, "a line starts with a capital")
        }
    }

    /// A new ticket that waits for the network: its row said "Getting started…" twice, and its info opened General chat's.
    func testANewTicketSaysOnceThatItStarts() {
        let first = launch([])
        XCTAssertTrue(any(first, "room-ws_pilatus001").waitForExistence(timeout: 20))
        sleep(2)   // the snapshot is written
        first.terminate()
        let app = launch(["-mockFail", "YES", "-openNewChat", "YES"], reset: false)
        XCTAssertTrue(app.buttons["nt-type"].waitToTap(timeout: 20)); app.buttons["nt-type"].tap()
        let field = any(app, "topic-field")
        XCTAssertTrue(field.waitForExistence(timeout: 10)); field.tap(); field.typeText("Book the team lunch")
        app.buttons["topic-start"].tap()
        XCTAssertTrue(any(app, "composer").waitForExistence(timeout: 20))
        snap(app, "starting-chat")
        let info = any(app, "chat-info")
        if info.exists {
            info.tap(); sleep(2)
            snap(app, "starting-info")
            XCTAssertFalse(app.staticTexts["Your ongoing chat with your helper"].exists, "the info of another chat")
            app.buttons["BackButton"].firstMatch.tap()
        }
        app.terminate()
        let again = launch(["-mockFail", "YES"], reset: false)
        again.openWorkspace("ws_pilatus001")
        let row = again.buttons.matching(NSPredicate(format: "label CONTAINS 'Getting started'")).firstMatch
        XCTAssertTrue(row.waitForExistence(timeout: 20))
        snap(again, "starting-row")
        XCTAssertEqual(row.label.components(separatedBy: "Getting started").count - 1, 1, row.label)
    }

    /// A group that is not on this phone (any more) had no way back: its bar is hidden and the header needs the group.
    func testAGroupThatIsNotHereHasAWayBack() {
        let app = launch(["-open", "group:ws_pilatus001:grp_t_nothere"])
        XCTAssertTrue(app.staticTexts["This group is not on this phone."].waitForExistence(timeout: 20))
        snap(app, "group-missing")
        let back = app.buttons["group-back"]
        XCTAssertTrue(back.exists, "a way back")
        back.tap()
        XCTAssertTrue(any(app, "chat-search").waitForExistence(timeout: 10))
    }

    /// "Finished groups" in Older messages stood on black, the days above on the ground of the app.
    func testOlderMessagesHaveOneGround() throws {
        let app = launch(["-open", "general:ws_pilatus001"])
        XCTAssertTrue(any(app, "chat-history").waitToTap(timeout: 20)); any(app, "chat-history").tap()
        let line = app.staticTexts["No finished groups yet."]
        XCTAssertTrue(line.waitForExistence(timeout: 15))
        sleep(1)
        snap(app, "older-ground")
        let shot = try XCTUnwrap(app.screenshot().image.cgImage)
        let scale = CGFloat(shot.width) / app.frame.width
        func colour(_ x: CGFloat, _ y: CGFloat) throws -> [UInt8] {
            let cut = try XCTUnwrap(shot.cropping(to: CGRect(x: x * scale, y: y * scale, width: 1, height: 1)))
            var out = [UInt8](repeating: 0, count: 4)
            let c = try XCTUnwrap(CGContext(data: &out, width: 1, height: 1, bitsPerComponent: 8, bytesPerRow: 4, space: CGColorSpaceCreateDeviceRGB(),
                                            bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue))
            c.draw(cut, in: CGRect(x: 0, y: 0, width: 1, height: 1))
            return out
        }
        let row = try colour(app.frame.width - 6, line.frame.midY), ground = try colour(app.frame.width - 6, app.frame.maxY - 60)
        for i in 0..<3 { XCTAssertEqual(Int(row[i]), Int(ground[i]), accuracy: 4, "\(row) on \(ground)") }
    }
}
