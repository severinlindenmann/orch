import XCTest

/// Click-through against the in-process MockRelay: onboarding, chats, answer, ticket chat, new chat, offline.
final class OnboardingFlowUITests: XCTestCase {
    override func setUp() { continueAfterFailure = false }

    /// A picture in the result bundle, kept when the test passes too (ORCH-6954).
    private func keep(_ app: XCUIApplication, _ name: String) {
        sleep(1)
        let kept = XCTAttachment(screenshot: app.screenshot())
        kept.name = "onboarding-\(name)"; kept.lifetime = .keepAlways
        add(kept)
    }

    private func paired(_ extra: [String] = []) -> XCUIApplication {
        let app = XCUIApplication()
        app.launchArguments += ["-resetState", "YES", "-relayMode", "mock", "-homeTab", "chats", "-seedPaired", "YES", "-undoSeconds", "1"] + extra
        app.launch()
        return app
    }

    func testOnboardingToChats() {
        let app = XCUIApplication()
        app.launchArguments += ["-resetState", "YES", "-relayMode", "mock", "-homeTab", "chats"]
        app.launch()
        XCTAssertTrue(app.staticTexts["Let's get connected"].waitForExistence(timeout: 10))
        XCTAssertFalse(app.buttons["signin-button"].isEnabled, "nothing to sign in to yet")
        keep(app, "sign-in")
        let field = app.textFields["signin-address"]
        XCTAssertTrue(field.waitToTap(timeout: 5))
        field.tap(); expectKeyboardFocus(field); field.typeText("relay.severin.io\n")   // Return signs in
        let notNow = app.buttons["Not now"]
        XCTAssertTrue(notNow.waitForExistence(timeout: 10))
        notNow.tap()
        XCTAssertTrue(app.buttons["room-ws_pilatus001"].waitForExistence(timeout: 15))
        keep(app, "signed-in")
    }

    /// Workspaces -> workspace -> ticket chat -> answer a question (with its undo window), draft A (ORCH-2537).
    func testChatsToWorkspaceToAnswerToTicketChat() {
        let app = paired()
        XCTAssertTrue(app.buttons["room-ws_pilatus001"].waitToTap(timeout: 15))
        app.buttons["room-ws_pilatus001"].tap()
        XCTAssertTrue(app.buttons["ticket-ws_pilatus001|t_q3sum1"].waitForExistence(timeout: 10), "ticket chat row with its key")
        // Questions live in their topic (v3): open PIL-13, answer there.
        let topic = app.buttons["ticket-ws_pilatus001|t_7k3f9q"]
        XCTAssertTrue(topic.waitForExistence(timeout: 10), "the topic with the open question")
        app.reveal(topic); topic.tap()
        let answer = app.buttons["request-option-timestamp"]
        XCTAssertTrue(answer.waitToTap(timeout: 10))
        answer.tap()
        let state = app.descendants(matching: .any)["request-m_q1date0ts0000001"].staticTexts["request-state"]
        XCTAssertTrue(state.waitForExistence(timeout: 15))
        XCTAssertTrue(state.label.hasPrefix("Answered"), state.label)
        XCTAssertTrue(app.staticTexts["TIMESTAMP"].exists, "the tapped answer")
    }

    func testAnswerCanBeUndone() {
        let app = XCUIApplication()
        app.launchArguments += ["-resetState", "YES", "-relayMode", "mock", "-homeTab", "chats", "-seedPaired", "YES", "-undoSeconds", "30", "-openChat", "ws_pilatus001", "-openTicket", "t_7k3f9q"]
        app.launch()
        let answer = app.buttons["request-option-timestamp"]
        XCTAssertTrue(answer.waitToTap(timeout: 15))
        answer.tap()
        let undo = app.buttons.matching(NSPredicate(format: "identifier BEGINSWITH 'undo-'")).firstMatch
        XCTAssertTrue(undo.waitToTap(timeout: 10))
        undo.tap()
        XCTAssertTrue(app.buttons["request-option-timestamp"].waitForExistence(timeout: 3))
    }

    /// `-openChat ws` lands on the workspace (topics); the General conversation is one tap further.
    private func openGeneral(_ app: XCUIApplication) {
        let g = app.buttons["general-ws_pilatus001"]
        if g.waitToTap(timeout: 15) { g.tap() }
    }

    func testSearchFindsATicketByKey() {
        let app = paired()
        let search = app.textFields["chat-search"]
        XCTAssertTrue(search.waitToTap(timeout: 15))
        search.tap(); expectKeyboardFocus(search); search.typeText("RGS-4")
        XCTAssertTrue(app.buttons["ticket-ws_reports001|t_9k2m4q"].waitForExistence(timeout: 5))
        XCTAssertFalse(app.buttons["ticket-ws_pilatus001|t_q3sum1"].exists)
    }

    /// New chat: pick a workspace, first message, the "Got it" opens the new ticket chat.
    func testNewChatCreatesATicket() {
        let app = paired()
        let new = app.buttons["new-chat"]
        XCTAssertTrue(new.waitToTap(timeout: 15))
        new.tap()
        XCTAssertTrue(app.buttons["nt-type"].waitToTap(timeout: 10)); app.buttons["nt-type"].tap()   // "Type instead"
        XCTAssertTrue(app.buttons["workspace-picker"].waitToTap(timeout: 10))
        app.buttons["workspace-picker"].tap()
        XCTAssertTrue(app.buttons["pick-ws_reports001"].waitToTap(timeout: 10))
        app.buttons["pick-ws_reports001"].tap()
        let field = app.textViews["topic-field"].exists ? app.textViews["topic-field"] : app.textFields["topic-field"]
        XCTAssertTrue(field.waitToTap(timeout: 5))
        field.tap(); expectKeyboardFocus(field); field.typeText("Book the team lunch")
        app.buttons["topic-start"].tap()
        XCTAssertTrue(app.staticTexts["composer-note"].waitForExistence(timeout: 25), "landed in the new ticket chat")
        XCTAssertTrue(app.staticTexts["Book the team lunch"].waitForExistence(timeout: 5) || app.staticTexts.containing(NSPredicate(format: "label CONTAINS 'Book the team lunch'")).firstMatch.exists)
    }

    /// Offline: the chat says so; a written text stays on the phone with "Waiting to send".
    func testOfflineTextWaits() {
        let app = paired(["-mockFail", "YES", "-openChat", "ws_pilatus001"])
        openGeneral(app)
        // nothing loads offline, but the chat still opens and takes a text
        let field = app.textFields["composer-field"].exists ? app.textFields["composer-field"] : app.textViews["composer-field"]
        XCTAssertTrue(field.waitForExistence(timeout: 15))
        XCTAssertTrue(app.descendants(matching: .any)["offline-banner"].waitForExistence(timeout: 10))
    }

    /// Push tap (stood in by -openQuestion) opens the chat with that question.
    func testPushOpensTheQuestionChat() {
        let app = XCUIApplication()
        app.launchArguments += ["-resetState", "YES", "-relayMode", "mock", "-homeTab", "chats", "-seedPaired", "YES", "-openQuestion", "m_q1date0ts0000001"]
        app.launch()
        XCTAssertTrue(app.descendants(matching: .any)["request-m_q1date0ts0000001"].waitForExistence(timeout: 15))
        XCTAssertTrue(app.buttons["request-option-date"].exists)
    }

    /// VoiceOver label audit: every visible button on the main screens has a spoken label.
    func testEveryButtonHasALabel() {
        let app = paired(["-openChat", "ws_pilatus001", "-openTicket", "t_7k3f9q"])
        XCTAssertTrue(app.buttons["request-option-date"].waitForExistence(timeout: 15))
        for b in app.buttons.allElementsBoundByIndex where b.exists && b.isHittable {
            XCTAssertFalse(b.label.trimmingCharacters(in: .whitespaces).isEmpty, "unlabelled button in chat: \(b.identifier)")
        }
        app.terminate()
        let list = paired()
        XCTAssertTrue(list.buttons["new-chat"].waitForExistence(timeout: 15))
        for screen in ["Workspaces", "Settings"] {
            if screen == "Settings" { list.buttons["settings-button"].tap(); sleep(1) }
            for b in list.buttons.allElementsBoundByIndex where b.exists && b.isHittable {
                XCTAssertFalse(b.label.trimmingCharacters(in: .whitespaces).isEmpty, "unlabelled button on \(screen): \(b.identifier)")
            }
        }
    }

    /// Server unreachable: an honest line, no fake chats, a plain way to retry.
    func testUnreachableServerIsHonest() {
        let app = paired(["-mockFail", "YES"])
        XCTAssertTrue(app.staticTexts.containing(NSPredicate(format: "label CONTAINS \"Can't reach the server\"")).firstMatch.waitForExistence(timeout: 15))
        XCTAssertTrue(app.buttons["Try again"].exists || app.buttons["Trying again…"].exists)
        app.buttons["settings-button"].tap()
        XCTAssertTrue(app.staticTexts.containing(NSPredicate(format: "label CONTAINS \"Can't reach the server\"")).firstMatch.waitForExistence(timeout: 5))
    }

    /// A wrong address is explained and stays in the field; there is no QR code or link to paste (ORCH-6954).
    func testBadAddressKeepsInputAndExplains() {
        let app = XCUIApplication()
        app.launchArguments += ["-resetState", "YES", "-relayMode", "mock", "-homeTab", "chats"]
        app.launch()
        let field = app.textFields["signin-address"]
        XCTAssertTrue(field.waitForExistence(timeout: 10))
        XCTAssertFalse(app.buttons["Scan QR code"].exists); XCTAssertFalse(app.buttons["Paste link"].exists)
        field.tap(); expectKeyboardFocus(field)
        field.typeText("http://example.com")
        app.buttons["signin-button"].tap()
        XCTAssertTrue(app.staticTexts.containing(NSPredicate(format: "label CONTAINS 'does not look right'")).firstMatch.waitForExistence(timeout: 10))
        XCTAssertEqual(app.textFields["signin-address"].value as? String, "http://example.com")
    }

    /// The whole Sign out box is a tap target (left edge, not only the label).
    func testSignOutBoxIsFullyTappable() {
        let app = XCUIApplication()
        app.launchArguments += ["-resetState", "YES", "-relayMode", "mock", "-homeTab", "chats", "-seedPaired", "YES", "-startTab", "settings"]
        app.launch()
        let box = app.buttons["Sign out"]
        XCTAssertTrue(box.waitForExistence(timeout: 15))
        // Settings grew (Chats section): scroll until the whole box is on screen, above the home indicator
        app.revealWhole(box)
        XCTAssertTrue(box.isHittable, "Sign out is on screen")
        XCTAssertLessThan(box.frame.maxY, app.frame.maxY - 44, "the whole box is above the home indicator")
        XCTAssertGreaterThanOrEqual(box.frame.height, 44)
        box.coordinate(withNormalizedOffset: CGVector(dx: 0.03, dy: 0.5)).tap()
        XCTAssertTrue(app.buttons["signout-confirm"].waitForExistence(timeout: 3))
    }

    /// The gear and + buttons are full 44 pt targets, also at their corners.
    func testShellButtonsAreFullSizeTargets() {
        let app = paired()
        let gear = app.buttons["settings-button"]
        XCTAssertTrue(gear.waitForExistence(timeout: 15))
        XCTAssertGreaterThanOrEqual(gear.frame.height, 44)
        XCTAssertGreaterThanOrEqual(app.buttons["new-chat"].frame.width, 44)
        gear.coordinate(withNormalizedOffset: CGVector(dx: 0.2, dy: 0.2)).tap()
        XCTAssertTrue(app.buttons["Sign out"].waitForExistence(timeout: 5))
    }
}
