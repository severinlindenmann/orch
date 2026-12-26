import SwiftUI
import XCTest
@testable import OrchMobile

/// The faults the walk through the app found (ORCH-6217), each as a rule.
@MainActor
final class PhoneWalkFixTests: XCTestCase {
    private func ticket(_ n: Int) -> Ticket {
        Ticket(id: "ws_a|t_\(n)", workspace: "ws_a", workspaceName: "A", ticket: "t_\(n)", title: "T \(n)", text: "", status: .working, kind: "note",
               at: String(format: "2026-12-%02dT10:%02d:00Z", 1 + n / 60, n % 60), question: nil, key: nil, view: nil)
    }

    func testRecentTicketsGoOnToTheOldest() {
        let all = (0..<300).map(ticket)
        XCTAssertEqual(TicketTabRules.recentTickets(all, pins: [], erased: [:]).count, TicketTabRules.recentStep)
        let more = TicketTabRules.recentTickets(all, pins: [], erased: [:], limit: 330)
        XCTAssertEqual(more.count, 300); XCTAssertEqual(more.first?.ticket, "t_299"); XCTAssertEqual(more.last?.ticket, "t_0")
    }

    func testAnAddressInOwnWordsCanBeTappedAndTheWordsStayAsTyped() {
        let typed = "See https://example.com/new-offer, *please*"
        let shown = MarkdownBlocks.ownWords(typed)
        XCTAssertEqual(String(shown.characters), typed, "no formatting of what the person wrote")
        XCTAssertEqual(shown.runs.compactMap(\.link).map(\.absoluteString), ["https://example.com/new-offer"])
        XCTAssertTrue(MarkdownBlocks.ownWords("Yes. Thank you.").runs.compactMap(\.link).isEmpty)
    }

    func testAPreviewSaysWhatItIs() {
        func words(_ kind: String, _ name: String? = nil) -> String { OptionPreview.kindWords(.init(kind: kind, name: name)) }
        XCTAssertEqual(words("image"), "Picture"); XCTAssertEqual(words("html"), "Web page preview")
        XCTAssertEqual(words("file", "Offer.PDF"), "PDF"); XCTAssertEqual(words("file", "a.txt"), "File"); XCTAssertEqual(words("link"), "Link")
    }

    func testAFoundGeneralMessageOpensTheChatItIsIn() {
        let ws = Workspace(id: "ws_a", name: "A", description: nil, tags: [], online: true, lastSeen: nil, openQuestions: 0)
        let m = PhoneMessage(message: TextMessage(id: "m1", from: "ws_a", to: "phones", type: "text", createdAt: "2026-12-20T10:00:00Z", ticket: nil,
                                                  body: TextBody(text: "The flowers came")), workspaceName: "A")
        var d = ChatData(); d.workspaces = [ws]; d.messages = [m]
        XCTAssertEqual(ChatBuilder.search("flowers", d, rows: []).messages.map(\.route), [.general("ws_a")])
    }

    func testALinkOpensInItsOwnTabAndIsTheSameActionOnEveryDraw() {
        var path: [ChatRoute] = [.ticket(workspace: "ws_a", ticket: "t_1")]
        let stack = Binding(get: { path }, set: { path = $0 })
        let open = OpenRoute(tab: .tickets) { stack.wrappedValue.append($0) }
        open(.ticket(workspace: "ws_a", ticket: "t_2"))
        XCTAssertEqual(path, [.ticket(workspace: "ws_a", ticket: "t_1"), .ticket(workspace: "ws_a", ticket: "t_2")])
        XCTAssertEqual(open, OpenRoute(tab: .tickets) { _ in }); XCTAssertNotEqual(open, OpenRoute(tab: .needs) { _ in })
    }

    func testAShortListWithEmptyLinesStaysWhole() {
        XCTAssertNil(MessageFold.fold("Done with part 1:\n\n- three offers compared\n- the cheapest is 4% under\n- see the page\n\nNext: the letter."))
        XCTAssertNotNil(MessageFold.fold("One\nTwo\nThree\nFour\nFive\nSix"), "six lines of words still fold")
    }

    func testTheWorkspaceRowNamesTheTicketThatWaits() {
        func topic(_ t: String, _ s: TopicStatus, _ at: String) -> TopicSummary {
            TopicSummary(id: .topic(workspace: "ws_a", ticket: t), title: t, key: nil, status: s, lastLine: "line of \(t)", lastAt: at, unread: 0, isStarting: false, ticket: nil)
        }
        let ws = Workspace(id: "ws_a", name: "A", description: nil, tags: [], online: true, lastSeen: nil, openQuestions: 1)
        let s = WorkspaceSummary(workspace: ws, presence: .unknown, general: ConversationSummary(id: .general(workspace: "ws_a"), lastLine: "", lastAt: nil, unread: 0), topics: [topic("Newest", .working, "2026-12-26T10:00:00Z"), topic("Asks", .waitingOnYou, "2026-12-25T10:00:00Z")], openQuestions: 1)
        XCTAssertEqual(WorkspacesListRules.waiting(s)?.title, "Asks")
        XCTAssertEqual(WorkspacesListRules.preview(s).title, "Newest")
    }

    func testOneClockOnEveryScreen() throws {
        let at = "2026-12-26T09:05:00Z", now = try XCTUnwrap(ShellTime.date("2026-12-26T09:30:00Z"))
        XCTAssertEqual(ChatBuilder.timeText(at, now: now), ShellTime.short(at, now: now))
        XCTAssertEqual(ShellTime.clock(try XCTUnwrap(ShellTime.date(at))), ShellTime.short(at, now: now))
    }

    func testFoundTicketsAreNewestFirstAcrossWorkspaces() {
        let rows = ["ws_a", "ws_b"].enumerated().map { i, w in
            RoomRow(workspace: Workspace(id: w, name: w, description: nil, tags: [], online: true, lastSeen: nil, openQuestions: 0), lastLine: "", lastAt: nil, unread: 0,
                    openQuestions: 0, tickets: [TicketRow(ticket: ticket(i), unread: 0), TicketRow(ticket: ticket(i + 100), unread: 0)])
        }
        XCTAssertEqual(ChatBuilder.search("T ", ChatData(), rows: rows).chats.map(\.ticket.ticket), ["t_101", "t_100", "t_1", "t_0"])
    }

    func testAResultSaysWhenItCame() {
        XCTAssertEqual(NeedsYouRules.place("Result", workspace: "Bank", key: "BNK-3", time: "14:02"), "Result · Bank · BNK-3 · 14:02")
        XCTAssertEqual(NeedsYouRules.place("Question", workspace: "Bank", key: nil), "Question · Bank")
    }

    /// A first start without network: nothing is known, so no screen may say that nothing waits.
    func testAFailedFirstLoadIsNotAnEmptyPhone() async {
        UserDefaults.standard.set(true, forKey: "mockFail"); defer { UserDefaults.standard.removeObject(forKey: "mockFail") }
        Keychain.save(Credentials(relay: URL(string: "https://relay.test")!, phoneId: "ph_iphone0001", token: "orn_walk", phoneName: "Test")); defer { Keychain.delete() }
        let dir = FileManager.default.temporaryDirectory.appendingPathComponent("walkfix-\(UUID().uuidString)")
        defer { try? FileManager.default.removeItem(at: dir) }
        let m = AppModel(useMock: true, outboxDirectory: dir, speechCache: dir.appendingPathComponent("sp"), systemAudioControls: false)
        await m.refresh()
        XCTAssertTrue(m.showsLoadingPlaceholder, "still nothing known"); XCTAssertNotNil(m.message, "the reason is shown, with Try again")
    }
}
