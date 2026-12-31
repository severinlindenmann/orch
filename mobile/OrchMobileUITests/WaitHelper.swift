import XCTest

extension XCUIElement {
    /// For an element the test taps next: looks at once, and only then waits as `waitForExistence` does.
    /// XCTest's own wait looks for the first time after a whole second; in a full run (27 Dec 2026) the element was
    /// there at that first look in 683 of 786 waits, on GitHub's Macs 11 minutes of nothing (ORCH-4972).
    /// Before a tap that second proves little: `tap()` itself waits until the app is idle and finds the element again.
    /// Before a read (`exists` of something else, `label`, a picture) keep `waitForExistence`: there the second gives the
    /// screen time to show what must NOT be there. Keep it after typing or swiping too: the app may still be taking that
    /// in, and a tap that comes at once can be undone by it (run 52103395412).
    func waitToTap(timeout: TimeInterval) -> Bool { exists || waitForExistence(timeout: timeout) }
}
