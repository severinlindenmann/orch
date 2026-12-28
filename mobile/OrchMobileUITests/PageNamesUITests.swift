import Network
import XCTest

/// ORCH-6277/ORCH-6289: the names at the top of a page can be read: over an opened link, and on a workspace's page.
final class PageNamesUITests: XCTestCase {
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

    /// Three times: with a bar colour of our own the name was black in some openings and white in others.
    func testTheSiteNameOverAnOpenedLinkCanBeRead() {
        for round in 0..<3 {
            let app = launch(["-openChat", "ws_pilatus001", "-openTicket", "t_big0000"])
            XCTAssertTrue(app.descendants(matching: .any)["message-list"].firstMatch.waitForExistence(timeout: 30))
            var tries = 0
            while !(app.links.firstMatch.exists && app.links.firstMatch.isHittable), tries < 6 { app.swipeDown(velocity: .slow); tries += 1 }
            app.links.firstMatch.tap()
            XCTAssertTrue(app.buttons["Done"].firstMatch.waitForExistence(timeout: 20))
            Thread.sleep(forTimeInterval: 5)
            let s = XCUIScreen.main.screenshot(); keep(s, "names-link-\(round)")
            // the name stands between the two round buttons, 110 points wide in the middle of the bar
            let name = CGRect(x: s.image.size.width / 2 - 55, y: 92, width: 110, height: 26)
            let light = bright(s, name), all = Int(name.width * name.height * s.image.scale * s.image.scale)
            print("WALK ui_link_name round \(round) light \(light) of \(all)")
            func readable() { if light < all / 2 { XCTAssertGreaterThan(light, 200, "the page is dark, so its name is light") } }   // no network: a white page, black name
            // Known fault, open in ORCH-6590: a page that loads slowly is white before it is dark. iOS turns the name black for
            // the white and leaves it so. Only the first opening is that slow; it may fail until the app has a way round it.
            let known = XCTExpectedFailure.Options(); known.isStrict = false
            if round == 0 { XCTExpectFailure("ORCH-6590: black name after a white first moment", options: known) { readable() } } else { readable() }
            app.terminate()
        }
    }

    /// ORCH-6590: a slow page is white first and dark later, and iOS 26 then left the name black on dark.
    func testTheSiteNameFollowsAPageThatTurnsDarkLate() throws {
        let app = launch(["-openChat", "ws_pilatus001", "-openTicket", "t_big0000", "-mockLink", try serveLatePage()])
        XCTAssertTrue(app.descendants(matching: .any)["message-list"].firstMatch.waitForExistence(timeout: 30))
        var link: XCUIElement? { app.links.allElementsBoundByIndex.last { $0.exists && $0.isHittable } }
        var tries = 0
        while link == nil, tries < 6 { app.swipeDown(velocity: .slow); tries += 1 }
        link?.tap()
        XCTAssertTrue(app.buttons["Done"].firstMatch.waitForExistence(timeout: 20))
        Thread.sleep(forTimeInterval: 10)   // the page turns dark after 4 s
        let s = XCUIScreen.main.screenshot(); keep(s, "names-link-late")
        let name = CGRect(x: s.image.size.width / 2 - 55, y: 92, width: 110, height: 26)
        XCTAssertLessThan(bright(s, name), Int(name.width * name.height * s.image.scale * s.image.scale) / 2, "the page has turned dark")
        XCTAssertGreaterThan(bright(s, name), 200, "the page is dark, so its name is light")
    }

    private var listener: NWListener?
    override func tearDown() { listener?.cancel() }
    /// A page of this computer's own: white for 4 s, then dark, as a page is whose colours come late.
    private func serveLatePage() throws -> String {
        let html = "<!doctype html><meta name=viewport content='width=device-width'><body style='background:#fff;height:2000px'><p>Page</p><script>setTimeout(()=>{document.body.style.background='#222';document.documentElement.style.background='#222';document.body.style.color='#fff'},4000)</script>"
        let body = Data(html.utf8), server = try NWListener(using: .tcp, on: .any)
        let ready = expectation(description: "page server")
        server.stateUpdateHandler = { if case .ready = $0 { ready.fulfill() } }
        server.newConnectionHandler = { c in
            c.start(queue: .global())
            c.receive(minimumIncompleteLength: 1, maximumLength: 65_536) { _, _, _, _ in
                let head = Data("HTTP/1.1 200 OK\r\nContent-Type: text/html\r\nCache-Control: no-store\r\nContent-Length: \(body.count)\r\nConnection: close\r\n\r\n".utf8)
                c.send(content: head + body, completion: .contentProcessed { _ in c.cancel() })
            }
        }
        server.start(queue: .global()); wait(for: [ready], timeout: 10); listener = server
        return "http://127.0.0.1:\(server.port!.rawValue)/page"
    }

    func testAWorkspacesNameIsThereAtOnce() {
        let app = launch(["-homeTab", "chats"])
        let room = app.buttons["room-ws_pilatus001"]
        XCTAssertTrue(room.waitForExistence(timeout: 30))
        for round in 0..<2 {
            room.tap()
            XCTAssertTrue(app.buttons["general-ws_pilatus001"].waitForExistence(timeout: 10))
            let s = XCUIScreen.main.screenshot(); keep(s, "names-workspace-\(round)")
            XCTAssertGreaterThan(bright(s, CGRect(x: 65, y: 60, width: 150, height: 44)), 500, "the name stands in the bar")
            app.navigationBars.buttons.firstMatch.tap()
            XCTAssertTrue(room.waitForExistence(timeout: 10))
        }
    }
}
