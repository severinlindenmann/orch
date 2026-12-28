import XCTest

extension XCUIApplication {
    /// Scrolls a list row up until it sits clear of the bottom edge.
    func reveal(_ row: XCUIElement) {
        for _ in 0..<5 {
            let limit = frame.maxY - 24
            if row.exists, row.frame.midY < limit, row.frame.midY > 0 { return }
            swipeUp()
        }
    }

    /// Draft A: the chats of a workspace sit one tap under the Workspaces list.
    func openWorkspace(_ workspace: String, timeout: TimeInterval = 20, file: StaticString = #filePath, line: UInt = #line) {
        let room = buttons["room-" + workspace]
        XCTAssertTrue(room.waitToTap(timeout: timeout), "\(workspace) is on the Workspaces list", file: file, line: line)
        room.tap()
    }

    /// Scrolls up until the WHOLE element is on screen and clear of the home-indicator strip. `isHittable` only checks the
    /// centre: a box half under the bottom edge is "hittable", but a tap near its edge lands in the system gesture area.
    func revealWhole(_ element: XCUIElement, margin: CGFloat = 44) {
        for _ in 0..<8 {
            // Ask for the frame only of a row that is there: a lazy list has not drawn a row further down yet, and reading its frame fails the test.
            if element.exists, element.frame.minY > 0, element.frame.maxY < frame.maxY - margin { return }
            swipeUp()
        }
    }
}
