import XCTest
@testable import OrchMobile

/// ORCH-3018: read follows what the person does. An answer reads its chat up to the question (nothing after it);
/// a helper's progress line in a ticket chat is not unread (as on the dashboard); a read on another device takes
/// only the notifications it covers.
@MainActor
final class ReadFollowsActionTests: XCTestCase {
    private func item(_ id: String, _ at: String, label: String? = nil, replyTo: String? = nil, typed: Bool = false,
                      otherWs: String? = nil, kind: ConvItem.Kind = .message) -> ConvItem {
        var i = ConvItem(id: id, at: at, side: .them, text: id)
        i.label = label; i.replyTo = replyTo; i.typedName = typed; i.senderWs = otherWs; i.kind = kind
        return i
    }

    func testATicketChatCountsWhatNeedsYouNotHelperProgress() {
        let items = [
            item("progress", "2026-12-04T09:00:00Z"),
            item("result", "2026-12-04T09:01:00Z", label: "RESULT"),
            item("reply", "2026-12-04T09:02:00Z", replyTo: "m_mine"),
            item("person", "2026-12-04T09:03:00Z", typed: true),
            item("sales", "2026-12-04T09:04:00Z", otherWs: "ws_sales"),
            item("ask", "2026-12-04T09:05:00Z", kind: .request),
        ]
        let r = ReadState()
        XCTAssertEqual(r.unread(ReadState.ticketKey("ws_a", "t_abcdef"), in: items), 5, "only the progress line does not count")
        XCTAssertEqual(r.unread(ReadState.generalKey("ws_a"), in: items), 6, "General counts every incoming message")
    }

    func testAnsweringReadsTheChatUpToTheQuestionOnly() async {
        defer { Keychain.delete(); UserDefaults.standard.removeObject(forKey: "mockFail"); UserDefaults.standard.removeObject(forKey: "chatRead") }
        Keychain.delete(); UserDefaults.standard.removeObject(forKey: "chatOutbox"); UserDefaults.standard.removeObject(forKey: "chatRead")
        UserDefaults.standard.set(true, forKey: "mockFail")
        let model = AppModel(useMock: true)
        let q = MockRelay.teamAskQuestion
        model.markAnswered(q)
        let key = ReadState.key(ReadRules.conversation(of: q))
        XCTAssertEqual(key, ReadState.ticketKey(q.message.from, "t_7k3f9q"))
        let before = item("before", "2026-11-04T10:30:00Z", label: "RESULT"), after = item("after", "2026-11-04T10:45:00Z", label: "RESULT")
        XCTAssertEqual(model.readState.unread(key, in: [before, after]), 1, "a result after the question stays unread")
        model.markAnswered(q)
        XCTAssertEqual(model.readState.seen[key], q.message.createdAt, "a mark never moves back or past the question")
    }

    func testAReadElsewhereTakesOnlyTheNotificationsItCovers() {
        let mark = SharedISO.iso.date(from: "2026-12-04T09:00:00Z")!
        let notes = [
            PushClear.Note(id: "old", workspace: "ws_a", ticket: "t_abcdef", date: mark.addingTimeInterval(-60)),
            PushClear.Note(id: "same", workspace: "ws_a", ticket: "t_abcdef", date: mark),
            PushClear.Note(id: "newer", workspace: "ws_a", ticket: "t_abcdef", date: mark.addingTimeInterval(5)),
            PushClear.Note(id: "other-ticket", workspace: "ws_a", ticket: "t_zzzzzz", date: mark.addingTimeInterval(-60)),
            PushClear.Note(id: "other-ws", workspace: "ws_b", ticket: "t_abcdef", date: mark.addingTimeInterval(-60)),
            PushClear.Note(id: "general", workspace: "ws_a", ticket: nil, date: mark.addingTimeInterval(-60)),
        ]
        XCTAssertEqual(PushClear.covered(notes, workspace: "ws_a", ticket: "t_abcdef", upTo: mark), ["old", "same"])
    }

    func testANotificationShortlyAfterTheLastLineReadIsCoveredButNeverOneAfterTheReading() {
        let iso = { (s: String) in SharedISO.iso.date(from: s)! }
        XCTAssertEqual(PushClear.cutoff(lineAt: "2026-12-04T09:00:00Z", markAt: "2026-12-04T09:05:00Z"), iso("2026-12-04T09:01:00Z"))
        XCTAssertEqual(PushClear.cutoff(lineAt: "2026-12-04T09:00:00Z", markAt: "2026-12-04T09:00:20Z"), iso("2026-12-04T09:00:20Z"))
        XCTAssertNil(PushClear.cutoff(lineAt: "nonsense", markAt: "2026-12-04T09:00:20Z"))
    }
}
