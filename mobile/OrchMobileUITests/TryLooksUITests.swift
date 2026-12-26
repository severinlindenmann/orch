import XCTest

/// ORCH-6277/ORCH-6289: the name over an opened link, and when a workspace's name stands on its page.
final class TryLooksUITests: XCTestCase {
    override func setUp() { continueAfterFailure = true }
    private func launch(_ extra: [String]) -> XCUIApplication {
        let app = XCUIApplication()
        app.launchArguments = ["-resetState", "YES", "-seedPaired", "YES", "-relayMode", "mock", "-mockBig", "YES"] + extra
        app.launch(); return app
    }
    private func keep(_ s: XCUIScreenshot, _ name: String) { let a = XCTAttachment(screenshot: s); a.name = name; a.lifetime = .keepAlways; add(a) }
    /// How many bright points stand in a part of the screen (points of a phone 390 wide or so).
    private func bright(_ s: XCUIScreenshot, _ r: CGRect) -> Int {
        guard let all = s.image.cgImage else { return -1 }
        let k = CGFloat(all.width) / s.image.size.width
        guard let c = all.cropping(to: CGRect(x: r.minX * k, y: r.minY * k, width: r.width * k, height: r.height * k)) else { return -1 }
        var px = [UInt8](repeating: 0, count: c.width * c.height)
        guard let ctx = CGContext(data: &px, width: c.width, height: c.height, bitsPerComponent: 8, bytesPerRow: c.width, space: CGColorSpaceCreateDeviceGray(), bitmapInfo: 0) else { return -1 }
        ctx.draw(c, in: CGRect(x: 0, y: 0, width: c.width, height: c.height))
        return px.reduce(0) { $0 + ($1 > 170 ? 1 : 0) }
    }

    func testLinkPageLooks() {
        for look in ["a", "b", "c", "d"] {
            let app = launch(["-openChat", "ws_pilatus001", "-openTicket", "t_big0000", "-tryLook", look])
            XCTAssertTrue(app.descendants(matching: .any)["message-list"].firstMatch.waitForExistence(timeout: 30))
            var tries = 0
            while !(app.links.firstMatch.exists && app.links.firstMatch.isHittable), tries < 6 { app.swipeDown(velocity: .slow); tries += 1 }
            app.links.firstMatch.tap()
            XCTAssertTrue(app.buttons["Done"].firstMatch.waitForExistence(timeout: 20), look)
            Thread.sleep(forTimeInterval: 6)
            keep(XCUIScreen.main.screenshot(), "look-link-\(look)")
            app.terminate()
        }
    }

    func testWhenAWorkspacesNameIsThere() {
        for look in ["large", "inline", "bar"] {
            let app = launch(["-homeTab", "chats", "-tryLook", look])
            let room = app.buttons["room-ws_pilatus001"]
            XCTAssertTrue(room.waitForExistence(timeout: 30)); Thread.sleep(forTimeInterval: 2)
            for round in 0..<2 {
                room.tap()
                let start = Date(); var shots: [(Int, XCUIScreenshot)] = []
                while Date().timeIntervalSince(start) < 3 { let t = Int(Date().timeIntervalSince(start) * 1000); shots.append((t, XCUIScreen.main.screenshot())) }
                // the big title stands under the round buttons, the small one between them
                let line = shots.map { "\($0.0):\(bright($0.1, CGRect(x: 16, y: 108, width: 300, height: 50)))/\(bright($0.1, CGRect(x: 80, y: 60, width: 150, height: 44)))" }
                print("WALK ui_name_\(look) round \(round) " + line.joined(separator: " "))
                for (t, s) in shots where round == 0 { keep(s, "look-name-\(look)-\(String(format: "%04d", t))") }
                app.navigationBars.buttons.firstMatch.tap()
                XCTAssertTrue(room.waitForExistence(timeout: 10)); Thread.sleep(forTimeInterval: 1.5)
            }
            app.terminate()
        }
    }
}
