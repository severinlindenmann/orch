import XCTest

final class WontDoUITests: XCTestCase {
    override func setUp() { continueAfterFailure = false }

    @MainActor
    func testInvoiceTasksShowWontDoReason() {
        let app = XCUIApplication()
        app.launchArguments = ["-resetState", "YES", "-relayMode", "mock", "-homeTab", "chats", "-seedPaired", "YES", "-openChat", "ws_reports001"]
        app.launch()
        // Ticket chats sit under their workspace (draft A, ORCH-2599).
        let ticket = app.buttons["ticket-ws_reports001|t_9k2m4q"]
        XCTAssertTrue(ticket.waitForExistence(timeout: 15))
        app.reveal(ticket)
        ticket.tap()
        let tasks = app.descendants(matching: .any)["tasks-toggle"]
        XCTAssertTrue(tasks.waitForExistence(timeout: 10))
        tasks.tap()
        XCTAssertTrue(app.staticTexts["Won't do · Nobody uses it"].waitForExistence(timeout: 10))
    }
}
