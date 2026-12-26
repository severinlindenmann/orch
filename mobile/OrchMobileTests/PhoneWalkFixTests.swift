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
