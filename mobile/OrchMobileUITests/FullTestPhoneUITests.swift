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

    /// Starts a ticket in Pilatus without a network, so that it stays in "Getting started…". The workspace is set:
    /// without it the sheet takes the one used last, which another test may have changed.
    private func startTicketOffline() -> XCUIApplication {
        let pilatus = ["-newTopicLastWorkspace", "ws_pilatus001"]
        let first = launch([])
        XCTAssertTrue(any(first, "room-ws_pilatus001").waitForExistence(timeout: 20))
        sleep(2)   // the snapshot is written
        first.terminate()
        let app = launch(["-mockFail", "YES", "-openNewChat", "YES"] + pilatus, reset: false)
        XCTAssertTrue(app.buttons["nt-type"].waitToTap(timeout: 20)); app.buttons["nt-type"].tap()
        let field = any(app, "topic-field")
        XCTAssertTrue(field.waitForExistence(timeout: 10)); field.tap(); field.typeText("Book the team lunch")
        app.buttons["topic-start"].tap()
        XCTAssertTrue(any(app, "composer").waitForExistence(timeout: 20))
        snap(app, "starting-chat")
        return app
    }

    /// The info button of a ticket that is still starting opened General chat's info.
    func testAStartingTicketHasNoInfoOfAnotherChat() {
        let app = startTicketOffline()
        let info = any(app, "chat-info")
        if info.exists {
            info.tap(); sleep(2)
            snap(app, "starting-info")
            XCTAssertFalse(app.staticTexts["Your ongoing chat with your helper"].exists, "the info of another chat")
        }
    }

    /// Its row said "Getting started…" twice. The row cannot be tapped yet, so it is not a button.
    func testANewTicketSaysOnceThatItStarts() {
        let app = startTicketOffline()
        sleep(2)   // the queued ticket is written
        app.terminate()
        let again = launch(["-mockFail", "YES"], reset: false)
        again.openWorkspace("ws_pilatus001")
        let mine = NSPredicate(format: "identifier BEGINSWITH 'ticket-s:' AND label BEGINSWITH 'Book the team lunch'")
        let row = again.descendants(matching: .any).matching(mine).firstMatch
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

    private let largest = ["-UIPreferredContentSizeCategoryName", "UICTContentSizeCategoryAccessibilityXXXL"]

    /// Settings > Voice at the largest letters: "Auto (long answers)" broke into nine lines and stood over the rows below.
    func testVoiceSettingsRowsDoNotStandOnEachOther() {
        let app = launch(["-startTab", "settings"] + largest)
        let voice = any(app, "voice-settings")
        XCTAssertTrue(voice.waitForExistence(timeout: 20)); app.reveal(voice); voice.tap()
        let menu = app.buttons["voice-replies-menu"], german = app.switches["I speak Swiss German"]
        XCTAssertTrue(menu.waitForExistence(timeout: 10)); XCTAssertTrue(german.exists)
        sleep(1)
        snap(app, "voice-settings")
        XCTAssertLessThanOrEqual(menu.frame.maxY, german.frame.minY + 1, "\(menu.frame) over \(german.frame)")
        XCTAssertGreaterThanOrEqual(menu.frame.minY, app.navigationBars.firstMatch.frame.maxY - 1, "\(menu.frame) over the bar")
    }

    /// New ticket by voice at the largest letters: Edit left no line of the words to see.
    func testTheWordsCanBeSeenWhileEditingAtTheLargestLetters() {
        let app = launch(["-fakeVoice", "YES", "-openNewChat", "YES"] + largest)
        let mic = any(app, "nt-mic")
        XCTAssertTrue(mic.waitForExistence(timeout: 20)); app.reveal(mic); mic.tap()
        let done = app.buttons["nt-done"]
        XCTAssertTrue(done.waitForExistence(timeout: 10)); sleep(3); app.reveal(done); done.tap()
        let edit = app.buttons["nt-edit"]
        XCTAssertTrue(edit.waitForExistence(timeout: 15)); app.reveal(edit); edit.tap()
        let field = app.textViews["nt-edit-field"]
        XCTAssertTrue(field.waitForExistence(timeout: 10)); sleep(1)
        snap(app, "edit-largest")
        let seen = field.frame.intersection(app.frame)
        XCTAssertGreaterThan(seen.isNull ? 0 : seen.height, 60, "one line of the words at least, \(field.frame)")
    }

    /// Cancel throws the comments away, but the pin stayed painted on a PDF (not on a page or a picture).
    func testCancelTakesThePinOffThePDF() throws {
        let app = launch(["-m3Host", "viewer-pdf"])
        let comment = app.buttons["artifact-comment"]
        XCTAssertTrue(comment.waitForExistence(timeout: 20)); sleep(1)
        XCTAssertGreaterThanOrEqual(app.buttons["artifact-details"].frame.height, 44, "Details is large enough for a finger")
        comment.tap()
        XCTAssertTrue(app.buttons["artifact-add-pin"].waitToTap(timeout: 10)); app.buttons["artifact-add-pin"].tap()
        let text = any(app, "pin-text")
        XCTAssertTrue(text.waitForExistence(timeout: 10)); text.tap(); text.typeText("Shorter please")
        app.buttons["pin-save"].tap()
        XCTAssertTrue(app.buttons["pin-chip-1"].waitForExistence(timeout: 10)); sleep(1)
        snap(app, "pdf-pinned")
        XCTAssertGreaterThan(try greenInTheMiddle(app, from: app.buttons["pin-chip-1"].frame.maxY + 8, to: app.buttons["artifact-cancel-comments"].frame.minY - 20), 5, "the pin is there")
        app.buttons["artifact-cancel-comments"].tap()
        XCTAssertTrue(app.buttons["artifact-looks-good"].waitForExistence(timeout: 10)); sleep(2)
        snap(app, "pdf-cancelled")
        XCTAssertEqual(try greenInTheMiddle(app, from: app.buttons["artifact-details"].frame.maxY + 8, to: app.buttons["artifact-looks-good"].frame.minY - 20), 0, "no pin is left")
    }
    /// How many points of the screen's middle line have the green of a pin.
    private func greenInTheMiddle(_ app: XCUIApplication, from: CGFloat, to: CGFloat) throws -> Int {
        let shot = try XCTUnwrap(app.screenshot().image.cgImage), scale = CGFloat(shot.width) / app.frame.width
        let height = Int(to - from)
        let cut = try XCTUnwrap(shot.cropping(to: CGRect(x: (app.frame.midX - 6) * scale, y: from * scale, width: 1, height: CGFloat(height) * scale)))
        var out = [UInt8](repeating: 0, count: height * 4)
        let c = try XCTUnwrap(CGContext(data: &out, width: 1, height: height, bitsPerComponent: 8, bytesPerRow: 4, space: CGColorSpaceCreateDeviceRGB(),
                                        bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue))
        c.interpolationQuality = .none
        c.draw(cut, in: CGRect(x: 0, y: 0, width: 1, height: height))
        return stride(from: 0, to: out.count, by: 4).filter { Int(out[$0 + 1]) > Int(out[$0]) + 60 }.count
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
