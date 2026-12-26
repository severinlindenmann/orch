import XCTest

/// ORCH-5927: a question answered from its notification, and taken back; ORCH-5928: a helper stopped and continued.
final class AnswerAndStopUITests: XCTestCase {
    private let ws = "ws_pilatus001"
    private var springboard: XCUIApplication { MainActor.assumeIsolated { XCUIApplication(bundleIdentifier: "com.apple.springboard") } }
    override func setUp() { continueAfterFailure = false }

    private func launch(_ extra: [String]) -> XCUIApplication {
        let app = XCUIApplication()
        app.launchArguments += ["-resetState", "YES", "-relayMode", "mock", "-homeTab", "chats", "-seedPaired", "YES"] + extra
        app.launch()
        return app
    }
    private func shot(_ name: String) {
        let a = XCTAttachment(screenshot: XCUIScreen.main.screenshot()); a.name = name; a.lifetime = .keepAlways; add(a)
    }
    private func notice(_ words: String) -> XCUIElement {
        springboard.descendants(matching: .any).matching(NSPredicate(format: "label CONTAINS %@", words)).firstMatch
    }

    private func openTheQuestionsButtons() {
        let allow = springboard.buttons["Allow"]
        if allow.waitForExistence(timeout: 10) { allow.tap() }
        XCUIDevice.shared.press(.home)
        let banner = notice("Friday or Monday?")
        XCTAssertTrue(banner.waitForExistence(timeout: 30), "no notification")
        shot("answer-1-notification")
        banner.press(forDuration: 1.2)
        XCTAssertTrue(springboard.buttons["Friday"].waitForExistence(timeout: 10), "its options are buttons")
        XCTAssertTrue(springboard.buttons["Monday"].exists)
        XCTAssertTrue(springboard.buttons["Open the ticket"].exists)
        shot("answer-2-buttons")
        springboard.buttons["Friday"].tap()
        XCTAssertTrue(notice("Answered: Friday").waitForExistence(timeout: 10))
        shot("answer-3-answered")
    }

    func testAnswerOnTheNotification() {
        let app = launch(["-demoAnswerPush", "YES"])
        openTheQuestionsButtons()
        sleep(10)   // the time to take it back is over
        app.activate()
        // the answer the relay took stands on the ticket's card
        let row = app.buttons["room-\(ws)"]
        XCTAssertTrue(row.waitForExistence(timeout: 15))
        XCTAssertFalse(app.buttons["request-option-friday"].exists)
        shot("answer-5-later")
    }

    func testATapTakesTheAnswerBack() {
        let app = launch(["-demoAnswerPush", "YES", "-demoHeldSeconds", "60"])
        openTheQuestionsButtons()
        notice("Answered: Friday").tap()
        XCTAssertTrue(app.wait(for: .runningForeground, timeout: 15))
        let option = app.buttons["request-option-friday"]
        XCTAssertTrue(option.waitForExistence(timeout: 20), "the question asks again")
        XCTAssertFalse(app.staticTexts["request-state"].exists)
        shot("answer-4-taken-back")
    }

    func testStopAndContinue() {
        let app = launch(["-mockRun", "on", "-open", "topic:\(ws):t_photos1"])
        let pill = app.buttons["helper-pill"]
        XCTAssertTrue(pill.waitForExistence(timeout: 20)); XCTAssertTrue(pill.isHittable)
        XCTAssertTrue(app.buttons["chat-info"].exists)
        shot("stop-1-ticket")
        pill.tap()
        let stop = app.buttons["helper-stop"], title = app.staticTexts["helper-title"]
        XCTAssertTrue(stop.waitForExistence(timeout: 5))
        XCTAssertEqual(title.label, "The helper is working")
        XCTAssertTrue(app.staticTexts["helper-line"].label.hasPrefix("Renames photos · since "))
        shot("stop-2-sheet")
        stop.tap()
        XCTAssertTrue(app.staticTexts["Stopping…"].waitForExistence(timeout: 5)); shot("stop-3-stopping")
        let go = app.buttons["helper-continue"]
        XCTAssertTrue(go.waitForExistence(timeout: 30))
        XCTAssertTrue(title.label.hasPrefix("Stopped at ")); shot("stop-4-stopped")
        go.tap()
        XCTAssertTrue(app.staticTexts.matching(NSPredicate(format: "label CONTAINS 'Continue'")).firstMatch.waitForExistence(timeout: 10))
        XCTAssertTrue(pill.waitForNonExistence(timeout: 10), "the person went on")
        shot("stop-5-continued")
    }

    func testTheComputerIsOff() {
        let app = launch(["-mockRun", "off", "-open", "topic:\(ws):t_photos1"])
        let pill = app.buttons["helper-pill"]
        XCTAssertTrue(pill.waitForExistence(timeout: 20)); pill.tap()
        app.buttons["helper-stop"].tap()
        XCTAssertTrue(app.staticTexts["Will stop when the computer is back."].waitForExistence(timeout: 10))
        shot("stop-6-computer-off")
    }
}
