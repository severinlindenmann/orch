import XCTest

/// Team chat step 1 (ORCH-1169): Chats lists the ticket chats next to the workspaces; a ticket chat names who wrote
/// each message and keeps its question card and composer. Screenshots go to ORCH_SHOTS_DIR when it is set
/// (xcodebuild: TEST_RUNNER_ORCH_SHOTS_DIR=<folder>).
final class TicketChatsUITests: XCTestCase {
    override func setUpWithError() throws { continueAfterFailure = false }
    /// How long a wait for something on screen may take. A wait ends as soon as the thing is there, so a long limit costs
    /// nothing on a healthy machine. On the CI Mac one look at the screen took up to 30 s while the machine was busy
    /// with the simulator's first start, so two looks used up a 15 s wait (ORCH-2572, hunt run 46474715945).
    private let wait: TimeInterval = 60

    private func launch(_ extra: [String] = []) -> XCUIApplication {
        let app = XCUIApplication()
        app.launchArguments += ["-resetState", "YES", "-relayMode", "mock", "-seedPaired", "YES", "-mockTicketChat", "YES"] + extra
        app.launch()
        return app
    }
    private func el(_ app: XCUIApplication, _ id: String) -> XCUIElement { app.descendants(matching: .any)[id].firstMatch }
    private func shot(_ app: XCUIApplication, _ name: String) throws {
        let png = app.screenshot().pngRepresentation
        let attachment = XCTAttachment(data: png, uniformTypeIdentifier: "public.png")
        attachment.name = name; attachment.lifetime = .keepAlways; add(attachment)
        if let dir = ProcessInfo.processInfo.environment["ORCH_SHOTS_DIR"], !dir.isEmpty {
            try png.write(to: URL(fileURLWithPath: dir).appendingPathComponent("\(name).png"))
        }
    }

    func testTicketChatsListAndTicketChatWithNames() throws {
        let app = launch()
        // Chats: "Ticket chats" with PIL-13 and the workspace chats under "Workspaces".
        let list = el(app, "ticket-chats")
        XCTAssertTrue(list.waitForExistence(timeout: wait), "the Ticket chats list shows on Chats")
        XCTAssertTrue(app.staticTexts["Ticket chats"].exists)
        XCTAssertTrue(app.staticTexts["Workspaces"].exists, "the workspace chats sit under their own heading")
        let row = el(app, "ticket-ws_pilatus001|t_7k3f9q")
        XCTAssertTrue(row.waitForExistence(timeout: wait))
        XCTAssertTrue(el(app, "room-ws_pilatus001").exists, "the workspace chat is still there")
        try shot(app, "ticket-chats-list")

        // The ticket chat: names above the incoming messages, the question card and the box to write.
        app.reveal(row); row.tap()
        let nina = el(app, "chat-sender-m_tcnina0000000001")
        XCTAssertTrue(nina.waitForExistence(timeout: wait), "a name typed on the computer shows above its message")
        XCTAssertTrue(nina.label.contains("Nina Weber · not signed in"), nina.label)
        let helper = el(app, "chat-sender-m_tcclaude00000002")
        XCTAssertTrue(helper.exists)
        XCTAssertTrue(helper.label.contains("Claude · "), helper.label)
        XCTAssertFalse(el(app, "chat-sender-m_tcyou00000000003").exists, "your own message has no name")
        XCTAssertTrue(app.staticTexts["Fine, pick what is safer."].exists)
        XCTAssertTrue(el(app, "answer-TIMESTAMP").waitForExistence(timeout: wait), "the question card with its options")
        XCTAssertTrue(el(app, "composer-field").exists, "the box to write")
        try shot(app, "ticket-chat-names")

        el(app, "answer-TIMESTAMP").tap()
        _ = app.buttons.matching(NSPredicate(format: "identifier BEGINSWITH 'undo-'")).firstMatch.waitForExistence(timeout: 5)
        try shot(app, "ticket-chat-answered")
    }

    /// Owner 21 Nov (q3): a ticket chat opened from Chats keeps everything the topic chat had: photo, file, location
    /// and voice in the box to write, and the chat's info with its Photos, Files and Links.
    func testTicketChatKeepsAttachmentsAndInfo() throws {
        // Quarantined (ORCH-2572): in about two of five full CI runs the app itself hangs after "Send photo" here,
        // on both tries ("process main thread busy for 30.0s", ci runs 46478792012 and 46490865960), never when this
        // class runs alone (52 repeats). The cause in the app is not found yet. A manual run of mobile.yml with
        // quarantined=true runs it and keeps a sample of the hanging app (app-busy-*.txt) for the fix.
        try XCTSkipUnless(ProcessInfo.processInfo.environment["ORCH_UITEST_QUARANTINED"] == "1",
                          "quarantined (ORCH-2572): the app hangs after a photo is sent in a ticket chat; set TEST_RUNNER_ORCH_UITEST_QUARANTINED=1")
        let app = launch(["-fakePhoto", "YES", "-fakeLocation", "YES"])
        let row = el(app, "ticket-ws_pilatus001|t_7k3f9q")
        XCTAssertTrue(row.waitForExistence(timeout: wait), "the ticket chat is on Chats")
        app.reveal(row); row.tap()
        let plus = el(app, "composer-attach")
        XCTAssertTrue(plus.waitForExistence(timeout: wait), "the + for attachments")
        XCTAssertTrue(el(app, "composer-mic").exists, "the microphone for a voice message")

        // Photo. Every sheet button is found by its identifier with firstMatch (el): `app.buttons[id]` reads the whole
        // screen to be sure there is only one, which timed out on the slow CI simulator while the sheet came up
        // ("Timed out while evaluating UI query", ORCH-2389).
        plus.tap()
        XCTAssertTrue(el(app, "media-fake-photo").waitForExistence(timeout: wait))
        XCTAssertTrue(el(app, "media-fake-pdf").exists, "Files")
        XCTAssertTrue(el(app, "media-location").exists, "Location")
        try shot(app, "ticket-chat-attach")
        el(app, "media-fake-photo").tap()
        XCTAssertTrue(el(app, "media-send").waitForExistence(timeout: wait)); el(app, "media-send").tap()
        // The sent photo and file are found by their exact label with firstMatch, like the place below: a
        // BEGINSWITH predicate over every button read the whole screen and timed out on the CI simulator right after
        // the sheet closed ("Timed out while evaluating UI query", ci run on develop 4cc90c22).
        let image = app.buttons["Open photo.jpg"].firstMatch
        XCTAssertTrue(image.waitForExistence(timeout: wait), "the photo shows in the ticket chat")

        // File: goes out at once.
        plus.tap()
        XCTAssertTrue(el(app, "media-fake-pdf").waitForExistence(timeout: wait)); el(app, "media-fake-pdf").tap()
        let file = app.buttons["Open Offer-Q3.pdf"].firstMatch
        XCTAssertTrue(file.waitForExistence(timeout: wait), "the file shows in the ticket chat")

        // Location.
        plus.tap()
        XCTAssertTrue(el(app, "media-location").waitForExistence(timeout: wait)); el(app, "media-location").tap()
        XCTAssertTrue(el(app, "media-send").waitForExistence(timeout: wait)); el(app, "media-send").tap()
        XCTAssertTrue(app.buttons["Open in Maps"].firstMatch.waitForExistence(timeout: wait), "the place shows in the ticket chat")
        try shot(app, "ticket-chat-attachments-sent")

        // The chat's info: Photos and Files of this ticket chat.
        el(app, "chat-info").tap()
        XCTAssertTrue(el(app, "info-tab-photos").waitForExistence(timeout: wait), "Photos in the ticket chat's info")
        XCTAssertTrue(el(app, "info-tab-files").exists, "Files in the ticket chat's info")
        try shot(app, "ticket-chat-info")
    }

    /// A ticket chat with the helper's results: its info lists Photos, Files and Links (as the topic info did).
    func testTicketChatInfoListsPhotosFilesAndLinks() throws {
        let app = launch(["-openChat", "ws_pilatus001", "-openTicket", "t_q3sum1"])
        let info = el(app, "chat-info")
        XCTAssertTrue(info.waitForExistence(timeout: wait)); info.tap()
        for tab in ["photos", "files", "links"] {
            XCTAssertTrue(el(app, "info-tab-\(tab)").waitForExistence(timeout: wait), "\(tab) in the ticket chat's info")
        }
        el(app, "info-tab-links").tap()
        try shot(app, "ticket-chat-info-links")
    }
}
