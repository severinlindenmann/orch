import XCTest

/// ORCH-5924/5925/5926 on the mock relay (`-mockAwayFiles YES`: PIL-12 has files that are only on the computer).
/// The pictures are kept in the result bundle.
final class FetchFileUITests: XCTestCase {
    override func setUp() { continueAfterFailure = false }

    private func snap(_ app: XCUIApplication, _ name: String) {
        let picture = XCTAttachment(screenshot: app.screenshot())
        picture.name = name; picture.lifetime = .keepAlways
        add(picture)
    }
    private func launch(_ extra: [String]) -> XCUIApplication {
        let app = XCUIApplication()
        app.launchArguments += ["-resetState", "YES", "-relayMode", "mock", "-seedPaired", "YES", "-mockAwayFiles", "YES"] + extra
        app.launch()
        return app
    }
    private func any(_ app: XCUIApplication, _ id: String) -> XCUIElement { app.descendants(matching: .any)[id].firstMatch }

    private func openMedia() -> XCUIApplication {
        let app = launch(["-openChat", "ws_pilatus001", "-openTicket", "t_q3sum1", "-openInfo", "YES"])
        let media = any(app, "info-media")
        XCTAssertTrue(media.waitForExistence(timeout: 20))
        app.revealWhole(media)
        media.tap()
        return app
    }

    func testATapOnAPictureNameOpensThePicture() {
        let app = openMedia()
        for name in ["start-page-390.png", "menu-open.jpg"] {
            let tile = app.buttons["info-away-\(name)"]
            XCTAssertTrue(tile.waitForExistence(timeout: 10), name)
            if name == "start-page-390.png" { snap(app, "files-1-pictures") }
            tile.tap()
            XCTAssertTrue(any(app, "artifact-share").waitForExistence(timeout: 15), "the picture is here: \(name)")
            XCTAssertFalse(any(app, "artifact-problem").exists)
            snap(app, "files-2-\(name)")
            app.buttons["artifact-close"].tap()
            XCTAssertTrue(tile.waitForNonExistence(timeout: 10), "now a picture among the others")
        }
        XCTAssertTrue(app.buttons["info-away-basket-3-items.png"].exists, "a file that was not tapped stays on the computer")
        snap(app, "files-3-pictures-after")
    }

    func testEveryKindOfFileOpensOrIsHandedOn() {
        let app = openMedia()
        let files = app.buttons["info-tab-files"]
        XCTAssertTrue(files.waitForExistence(timeout: 10)); files.tap()
        XCTAssertTrue(app.buttons["info-away-offer-spring-fair.pdf"].waitForExistence(timeout: 10))
        snap(app, "files-4-list")
        for (name, marker) in [("offer-spring-fair.pdf", "artifact-page-count"), ("price-table-walk.wav", "artifact-share"),
                             ("notes.txt", "artifact-share"), ("prices-2027.xlsx", "artifact-share-file")] {
            let row = app.buttons["info-away-\(name)"]
            app.revealWhole(row)
            row.tap()
            let shown = marker == "artifact-page-count" ? app.staticTexts["artifact-subtitle"] : any(app, marker)
            XCTAssertTrue(shown.waitForExistence(timeout: 15), name)
            XCTAssertFalse(any(app, "artifact-problem").exists, name)
            if name.hasSuffix(".pdf") {
                let pages = XCTNSPredicateExpectation(predicate: NSPredicate(format: "label CONTAINS '3 pages'"), object: shown)
                XCTAssertEqual(XCTWaiter.wait(for: [pages], timeout: 10), .completed, "the PDF is shown page by page")
            }
            snap(app, "files-5-\(name)")
            app.buttons["artifact-close"].tap()
            XCTAssertTrue(row.waitForNonExistence(timeout: 10), name)
        }
        let kept = any(app, "info-away-logins.txt")
        app.revealWhole(kept)
        XCTAssertTrue(kept.label.contains("password or key"), "a file that stays says why")
        XCTAssertFalse(app.buttons["info-away-logins.txt"].exists)
        snap(app, "files-6-list-after")
    }

    /// A link in a question opens over the chat; Done brings back the same card at the same place.
    func testALinkOpensOverTheChatAndDoneReturnsToTheSameLine() {
        let app = launch(["-mockFeed", "YES", "-open", "general:ws_pilatus001"])
        let card = any(app, "request-m_mockrequest00001")
        XCTAssertTrue(card.waitForExistence(timeout: 20))
        app.revealWhole(card)
        let link = app.links.firstMatch
        XCTAssertTrue(link.exists)
        let place = card.frame.minY
        link.tap()
        let done = app.buttons["Done"].firstMatch
        XCTAssertTrue(done.waitForExistence(timeout: 20), "the page opens inside the app")
        XCTAssertEqual(app.state, .runningForeground)
        snap(app, "links-1-over-the-chat")
        done.tap()
        XCTAssertTrue(done.waitForNonExistence(timeout: 10))
        XCTAssertTrue(card.isHittable)
        XCTAssertEqual(card.frame.minY, place, accuracy: 2, "the same line")
        snap(app, "links-2-back")
    }
}
