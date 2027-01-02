import XCTest
@testable import OrchMobile

/// Bugs found by reading the phone app, third round (after ORCH-5053 and ORCH-5158). Each test fails on develop
/// before its fix.
final class PhoneReadBugs3Tests: XCTestCase {
    var dir: URL!
    override func setUp() async throws {
        Keychain.delete()
        dir = FileManager.default.temporaryDirectory.appendingPathComponent("read3-" + UUID().uuidString, isDirectory: true)
    }
    override func tearDown() async throws {
        Keychain.delete(); try? FileManager.default.removeItem(at: dir)
        UserDefaults.standard.removeObject(forKey: "shareLastOpen")
    }

    @MainActor private func model() -> AppModel {
        AppModel(useMock: true, voiceMode: .scripted, outboxDirectory: dir, speechCache: dir.appendingPathComponent("sp"), systemAudioControls: false)
    }
    @MainActor private func pair(_ m: AppModel) async {
        await m.signIn(address: AppModel.demoAddress, phoneName: "T"); await m.finishSetup(allowNotifications: false)
    }

    // MARK: 1. The phone's own voice read links, view tokens and file keys aloud

    /// contracts/vectors/phone-v3-v1.json `speech_text`, the two cases of ORCH-3693 the phone's copy never had: a word
    /// that holds a link (in brackets, quotes, glued to a word, any scheme or case) or a view token or file key is
    /// read as "link", the same words the relay's voice says.
    func testOwnVoiceSaysLinkForEveryWordThatHoldsALinkOrAKey() {
        let brackets = "Done (https://pub.example/a/demo/?token=apv_FAKE1) and \"https://pub.example/f/f_1#k=FAKE2\" or "
            + "<HTTPS://pub.example/a/b/?token=apv_FAKE3>, [x](https://pub.example/f/f_2#k=FAKE4) 'https://pub.example/a/c/?token=apv_FAKE5'."
        XCTAssertEqual(SpokenText.make(text: brackets), "Done link and link or link link link")
        let glued = "See:https://pub.example/a/x/?token=apv_FAKE6 or ftp://files.example/y, https:*//pub.example/f/f_3#k=FAKE7 "
            + "pub.example/a/z/?token=apv_FAKE8 now."
        XCTAssertEqual(SpokenText.make(text: glued), "link or link link link now.")
        for said in [SpokenText.make(text: brackets), SpokenText.make(text: glued), SpokenText.make(text: "x", summary: glued)] {
            for part in ["FAKE", "token", "k=", "://", "pub.example"] { XCTAssertFalse(said.contains(part), "\(part) is read aloud: \(said)") }
        }
        // a mark that combines with the character before it does not hide the link
        XCTAssertEqual(SpokenText.make(text: "See https://\u{301}pub.example/x now."), "See link now.")
        // what was right before stays right
        XCTAssertEqual(SpokenText.make(text: "**Done.** See `report.md`\n\n# Next\nhttps://example.ch/x?y=1 for details."),
                       "Done. See report.md Next link for details.")
        XCTAssertEqual(SpokenText.make(text: "** ``` #"), "")
        // a summary of blanks only is no summary (relay `spoken_text`): the text is read
        XCTAssertEqual(SpokenText.make(text: "Report is ready.", summary: "  \n"), "Report is ready.")
    }

    // MARK: 2. Sign-out left the Inbox actions of the old pairing

    /// An Inbox action in its undo window (or one not sent, or refused) stayed after sign-out: it was still sent when
    /// the window ended, and its row showed again over the Inbox of the next pairing.
    @MainActor func testSignOutDropsInboxActionsThatWait() async throws {
        let m = model(); await pair(m)
        let mock = try XCTUnwrap(m.mock)
        m.undoDelay = .milliseconds(300)
        m.chooseInbox(InboxAction(do: .delete, items: ["m_ib00000000000001"]), workspace: MockRelay.pilatus, words: "Deleted")
        XCTAssertEqual(m.inboxPending.count, 1)
        await m.signOut()
        XCTAssertTrue(m.inboxPending.isEmpty, "nothing of the old pairing waits in the Inbox")
        try await Task.sleep(for: .milliseconds(700))
        let sent = await mock.requests.filter { $0.inbox != nil }
        XCTAssertTrue(sent.isEmpty, "an action chosen before sign-out is not sent after it")
    }

    // MARK: 3. Sign-out kept "asked a moment ago", so the next pairing did not ask

    /// The phone asks a ticket's workspace for the full page once a minute. Sign-out kept that minute: paired again at
    /// once, opening the same ticket asked nothing, and the ticket stayed on its light row.
    @MainActor func testAfterSignOutAndPairingAgainATicketIsAskedForAgain() async throws {
        let m = model(); await pair(m)
        let mock = try XCTUnwrap(m.mock)
        await m.loadTicket(workspace: MockRelay.pilatus, ticket: "t_q3sum1")
        let before = await mock.requests.filter { $0.load == true }.count
        XCTAssertEqual(before, 1)
        m.teamAsked[AppModel.teamKey(MockRelay.pilatus, "t_q3sum1")] = [MockRelay.reports: Date()]
        await m.signOut()
        XCTAssertTrue(m.ticketLoadAsked.isEmpty && m.ticketLoads.isEmpty && m.inboxLoadAsked.isEmpty && m.teamAsked.isEmpty,
                      "what the old pairing asked for is forgotten")
        XCTAssertNil(UserDefaults.standard.object(forKey: AppModel.shareLastOpenKey), "which ticket was open last is forgotten too")
        await pair(m)
        await m.loadTicket(workspace: MockRelay.pilatus, ticket: "t_q3sum1")
        let after = await mock.requests.filter { $0.load == true }.count
        XCTAssertEqual(after, before + 1, "the new pairing asks for the ticket's page")
    }
}
