import XCTest
@testable import OrchMobile

/// Team chat step 1 in the app: the Ticket chats list on Chats and names in a ticket chat (ORCH-1169).
final class TicketChatsTests: XCTestCase {
    private func ticket(_ t: String, view: TicketSnapshot? = nil, status: Ticket.Status = .working, at: String = "2026-11-21T09:00:00Z") -> Ticket {
        var x = Ticket(id: "ws_a|\(t)", workspace: "ws_a", workspaceName: "Marketing", ticket: t, title: "Launch", text: "Working on it",
                       status: status, kind: "working", at: at, question: nil)
        x.key = "MKT-7"; x.view = view
        return x
    }

    // MARK: History lines carry chat, id and name

    func testHistoryLineDecodesChatIdAndTypedName() throws {
        let json = #"{"history_tail":[{"at":"2026-11-21T09:01:00Z","who":"you","role":"person","text":"Keep the old colours","chat":true,"id":"m_a1b2c3d4e5f6g7h8","name":" Nina​  Weber "},{"at":"2026-11-21T09:00:00Z","who":"Claude","role":"agent","text":"Finished a task: Draft","name":"Ignored"}]}"#
        let view = try JSONCoding.decoder.decode(TicketSnapshot.self, from: Data(json.utf8))
        XCTAssertEqual(view.historyTail.count, 2)
        guard view.historyTail.count == 2 else { return }
        XCTAssertTrue(view.historyTail[0].chat)
        XCTAssertEqual(view.historyTail[0].messageId, "m_a1b2c3d4e5f6g7h8")
        XCTAssertEqual(view.historyTail[0].name, "Nina Weber", "invisible characters and extra spaces are cleaned on the phone too")
        XCTAssertFalse(view.historyTail[1].chat)
        XCTAssertNil(view.historyTail[1].name, "only a chat line carries a typed name")
        // Round trip (the phone stores snapshots).
        let again = try JSONCoding.decoder.decode(TicketSnapshot.self, from: JSONCoding.encoder.encode(view))
        XCTAssertEqual(again.historyTail, view.historyTail)
    }

    func testChatNamesClean() {
        XCTAssertNil(ChatNames.clean("  \n "))
        XCTAssertEqual(ChatNames.clean("Lea\nBrunner"), "Lea Brunner")
        XCTAssertEqual(ChatNames.clean(String(repeating: "x", count: 80))?.count, ChatNames.maxLength)
    }

    // MARK: Ticket chat items

    func testOlderChatLinesStayWhenNewerOnesPushThemOutOfTheWindow() {
        // #2372: the snapshot window keeps only the newest chat lines; lines from the computer seen before stay.
        func line(_ n: Int) -> TicketSnapshot.Line {
            .init(at: "2026-11-21T09:0\(n):00Z", by: "you", role: "person", text: "Line \(n)", chat: true, messageId: "m_keep00000000000\(n)", name: "Nina")
        }
        func update(_ id: String, _ lines: [TicketSnapshot.Line]) -> TicketUpdate {
            TicketUpdate(id: id, workspace: "ws_a", workspaceName: "Marketing", ticket: "t_1", kind: "note", title: "Launch", text: "",
                         replyTo: nil, at: lines.last!.at!, ticketView: TicketSnapshot(historyTail: lines))
        }
        let worked = TicketSnapshot.Line(at: "2026-11-21T09:00:30Z", by: "Claude", role: "agent", text: "Finished a task: Draft")
        let tickets = TicketBuilder.build(updates: [update("u1", [worked, line(1), line(2)]), update("u2", [line(2), line(3)])],
                                          questions: [], answers: [:])
        let items = ConversationBuilder.items(.topic(workspace: "ws_a", ticket: "t_1"), ConversationInputs(messages: [], tickets: tickets))
        XCTAssertEqual(items.map(\.text), ["Line 1", "Line 2", "Line 3"], "each chat line once, the older one kept")
        XCTAssertFalse(tickets[0].view!.historyTail.contains(worked), "only chat lines are kept, not old history")
    }

    /// ORCH-3018: "an answer to your message" counts as unread. In a ticket chat the helper's answer is a line of the
    /// ticket and names no message it replies to, so the first helper line after the person's own is the answer.
    func testTheAnswerToMyLineInATicketChatIsUnreadOnceNotEveryLineAfterIt() {
        func line(_ n: Int, _ role: String, _ text: String, name: String? = nil) -> TicketSnapshot.Line {
            .init(at: "2026-11-21T09:0\(n):00Z", by: role == "person" ? "you" : "Claude", role: role, text: text, chat: true,
                  messageId: "m_answer00000000\(n)", name: name)
        }
        func unread(_ lines: [TicketSnapshot.Line], messages: [PhoneMessage] = [], read: ReadState = ReadState()) -> Int {
            let id = ConversationID.topic(workspace: "ws_a", ticket: "t_1")
            let items = ConversationBuilder.items(id, ConversationInputs(messages: messages, tickets: [ticket("t_1", view: TicketSnapshot(historyTail: lines))]))
            return read.unread(ReadState.key(id), in: items)
        }
        let before = line(1, "agent", "Reading the files"), mine = line(2, "person", "Is it ready?")
        let answer = line(3, "agent", "Yes, one step is left"), more = (4...8).map { line($0, "agent", "Progress \($0)") }
        XCTAssertEqual(unread([before]), 0, "a helper's own progress stays quiet")
        XCTAssertEqual(unread([before, mine, answer]), 1, "the answer to my line is unread")
        XCTAssertEqual(unread([before, mine, answer] + more), 1, "ten lines in a row are one mark")
        XCTAssertEqual(unread([before, mine]), 0)
        var read = ReadState(); read.markRead(ReadState.ticketKey("ws_a", "t_1"), upTo: answer.at!)
        XCTAssertEqual(unread([before, mine, answer] + more, read: read), 0, "read once, quiet again")
        // my line written on this phone: it is in the list as a relay message, the ticket's copy of it is skipped
        let sent = PhoneMessage(message: TextMessage(id: mine.messageId!, from: "ph_1", to: "ws_a", type: "text", createdAt: mine.at!, ticket: "t_1",
                                                     body: TextBody(text: mine.text)), workspaceName: "Marketing")
        XCTAssertEqual(unread([before, mine, answer], messages: [sent]), 1)
    }

    func testTicketChatShowsChatLinesWithNamesOnce() {
        let view = TicketSnapshot(historyTail: [
            .init(at: "2026-11-21T09:00:00Z", by: "Claude", role: "agent", text: "Finished a task: Draft"),                       // not a chat line
            .init(at: "2026-11-21T09:01:00Z", by: "you", role: "person", text: "Keep the old colours", chat: true, messageId: "m_aaaaaaaaaaaaaaa1", name: "Nina Weber"),
            .init(at: "2026-11-21T09:02:00Z", by: "Claude", role: "agent", text: "Will do", chat: true, messageId: "m_aaaaaaaaaaaaaaa2"),
            .init(at: "2026-11-21T09:03:00Z", by: "you", role: "person", text: "Thanks", chat: true, messageId: "m_aaaaaaaaaaaaaaa3"),
            .init(at: "2026-11-21T09:04:00Z", by: "Claude", role: "agent", text: "Here is the draft", chat: true, messageId: "m_aaaaaaaaaaaaaaa4"),
        ])
        // The helper's last answer also came as a relay message with the same id: shown once.
        let relayCopy = PhoneMessage(message: TextMessage(id: "m_aaaaaaaaaaaaaaa4", from: "ws_a", to: "ph_1", type: "text", createdAt: "2026-11-21T09:04:00Z",
                                                          ticket: "t_1", body: TextBody(text: "Here is the draft", update: TextUpdate(kind: "result"))), workspaceName: "Marketing")
        let items = ConversationBuilder.items(.topic(workspace: "ws_a", ticket: "t_1"), ConversationInputs(messages: [relayCopy], tickets: [ticket("t_1", view: view)]))
        XCTAssertEqual(items.map(\.text), ["Keep the old colours", "Will do", "Thanks", "Here is the draft"])
        XCTAssertEqual(items[0].side, .them, "a typed name is someone writing on the computer")
        XCTAssertEqual(items[0].sender, "Nina Weber"); XCTAssertTrue(items[0].typedName)
        XCTAssertEqual(items[1].sender, "Claude"); XCTAssertFalse(items[1].typedName)
        XCTAssertEqual(items[2].side, .me, "you on the computer without a typed name is you")
        XCTAssertNil(items[3].sender, "the relay copy wins: the workspace's helper")
        XCTAssertEqual(ChatNames.caption(items[0], workspaceName: "Marketing"), "Nina Weber · not signed in")
        XCTAssertEqual(ChatNames.caption(items[1], workspaceName: "Marketing"), "Claude · Marketing")
        XCTAssertEqual(ChatNames.caption(items[3], workspaceName: "Marketing"), "Marketing")
    }

    func testSameTextWithOwnIdIsStillShownAndOldLinesCannotBeAnswered() {
        let view = TicketSnapshot(historyTail: [
            .init(at: "2026-11-21T09:01:00Z", by: "you", role: "person", text: "Thanks", chat: true, messageId: "m_bbbbbbbbbbbbbbb1"),
            .init(at: "2026-11-21T09:02:00Z", by: "Claude", role: "agent", text: "Old line", chat: true),
        ])
        let phoneThanks = PhoneMessage(message: TextMessage(id: "m_bbbbbbbbbbbbbbb0", from: "ph_1", to: "ws_a", type: "text", createdAt: "2026-11-21T09:00:00Z",
                                                            ticket: "t_1", body: TextBody(text: "Thanks")), workspaceName: "Marketing")
        let items = ConversationBuilder.items(.topic(workspace: "ws_a", ticket: "t_1"), ConversationInputs(messages: [phoneThanks], tickets: [ticket("t_1", view: view)]))
        XCTAssertEqual(items.map(\.text), ["Thanks", "Thanks", "Old line"], "a second Thanks with its own id is a second message")
        XCTAssertFalse(ChatNames.isLocalId(items[1].id))
        XCTAssertTrue(ChatNames.isLocalId(items[2].id), "an old line without an id gets a phone-only id and no Reply")
    }

    func testGeneralNeverShowsTicketChatLines() {
        let view = TicketSnapshot(historyTail: [.init(at: "2026-11-21T09:02:00Z", by: "Claude", role: "agent", text: "Will do", chat: true)])
        let items = ConversationBuilder.items(.general(workspace: "ws_a"), ConversationInputs(tickets: [ticket("t_1", view: view)]))
        XCTAssertTrue(items.isEmpty)
    }

    func testCaptionOnlyOnTheFirstBubbleOfARun() {
        func them(_ id: String, _ sender: String?) -> ConvItem { var i = ConvItem(id: id, at: "2026-11-21T09:0\(id)Z", side: .them, text: id); i.sender = sender; return i }
        let me = ConvItem(id: "3", at: "2026-11-21T09:03Z", side: .me, text: "me")
        let items = [them("1", "Claude"), them("2", "Claude"), me, them("4", "Claude"), them("5", nil)]
        XCTAssertEqual(items.indices.map { ChatNames.showsCaption(at: $0, in: items) }, [true, false, false, true, true])
    }

    // MARK: Ticket chats list

    private func topic(_ t: String, _ status: TopicStatus, at: String, unread: Int = 0, starting: Bool = false) -> TopicSummary {
        TopicSummary(id: starting ? .starting(workspace: "ws_a", id: t) : .topic(workspace: "ws_a", ticket: t), title: t, key: "MKT-1", status: status,
                     lastLine: "Claude: on it", lastAt: at, unread: unread, isStarting: starting, ticket: nil)
    }

    // MARK: Draft A (ORCH-2537): Workspaces first, then the chats of one workspace

    private func summary(_ id: String, _ topics: [TopicSummary], general: String = "", generalAt: String? = nil, presence: Presence = .unknown) -> WorkspaceSummary {
        WorkspaceSummary(workspace: Workspace(id: id, name: id, description: nil, tags: [], online: true, lastSeen: nil, openQuestions: 0),
                         presence: presence, general: ConversationSummary(id: .general(workspace: id), lastLine: general, lastAt: generalAt, unread: 0),
                         topics: topics, openQuestions: 0)
    }

    /// ORCH-5517: a row that waits starts with "Needs your OK: " also when its newest line is in a topic.
    func testARowThatWaitsStartsWithNeedsYourOKAlsoInATopic() {
        typealias R = WorkspacesListRules
        let inTopic = R.preview(summary("ws_a", [topic("Mini GPS", .review, at: "2026-11-21T10:00:00Z")]))
        XCTAssertEqual(R.parts(inTopic, needsYou: true), [.needsYou("Needs your OK: "), .title("Mini GPS: "), .line("Claude: on it")])
        XCTAssertEqual(R.parts(inTopic, needsYou: false), [.title("Mini GPS: "), .line("Claude: on it")])
        let general = R.preview(summary("ws_g", [], general: "Hello", generalAt: "2026-11-21T10:00:00Z"))
        XCTAssertEqual(R.parts(general, needsYou: true), [.needsYou("Needs your OK: "), .line("Hello")])
        let busy = R.preview(summary("ws_a", [topic("Mini GPS", .working, at: "2026-11-21T10:00:00Z")]))
        XCTAssertEqual(R.parts(busy, needsYou: true), [.needsYou("Needs your OK: "), .title("Mini GPS: "), .working("working…")])
    }

    /// ORCH-6374: nobody knows that a computer that is not reachable works.
    func testARowOfAComputerThatIsAwayNeverSaysWorking() {
        typealias R = WorkspacesListRules
        let busy = summary("ws_a", [topic("Mini GPS", .working, at: "2026-11-21T10:00:00Z")])
        XCTAssertEqual(R.preview(busy, away: true), .init(title: "Mini GPS", text: "Computer not reachable", working: false))
        XCTAssertEqual(R.preview(busy, away: true, told: true), .init(title: "Mini GPS", text: "Claude: on it", working: false), "the row says it above")
        let done = summary("ws_a", [topic("Mini GPS", .done, at: "2026-11-21T10:00:00Z")])
        XCTAssertEqual(R.preview(done, away: true).text, "Claude: on it")
    }

    func testWorkspacesNewestActivityFirst() {
        let a = summary("ws_a", [topic("t_old", .working, at: "2026-11-20T09:00:00Z")])
        let b = summary("ws_b", [topic("t_new", .review, at: "2026-11-21T08:00:00Z")])
        let c = summary("ws_c", [])
        XCTAssertEqual(WorkspacesListRules.ordered([a, c, b]).map(\.id), ["ws_b", "ws_a", "ws_c"])
    }

    func testWorkspaceRowShowsNewestChatTitleThenItsLine() {
        let a = summary("ws_a", [topic("Mini GPS", .review, at: "2026-11-21T10:00:00Z"), topic("Old", .done, at: "2026-11-20T10:00:00Z")])
        XCTAssertEqual(WorkspacesListRules.preview(a), .init(title: "Mini GPS", text: "Claude: on it", working: false))
        let busy = summary("ws_a", [topic("Mini GPS", .working, at: "2026-11-21T10:00:00Z")])
        XCTAssertTrue(WorkspacesListRules.preview(busy).working, "working… while the helper is busy and nothing is unread")
        let unread = summary("ws_a", [topic("Mini GPS", .working, at: "2026-11-21T10:00:00Z", unread: 1)])
        XCTAssertFalse(WorkspacesListRules.preview(unread).working, "an unread reply wins over working…")
        XCTAssertEqual(WorkspacesListRules.preview(summary("ws_p", [])).text, "No chats yet")
        XCTAssertEqual(WorkspacesListRules.preview(summary("ws_g", [], general: "Hello", generalAt: "2026-11-21T10:00:00Z")),
                       .init(title: nil, text: "Hello", working: false))
    }

    func testComputerNotReachableAfterTwoHours() {
        let now = Date(timeIntervalSince1970: 1_800_000_000)
        XCTAssertFalse(WorkspacesListRules.unreachable(.online, now: now))
        XCTAssertFalse(WorkspacesListRules.unreachable(.unknown, now: now))
        XCTAssertFalse(WorkspacesListRules.unreachable(.lastSeen(now.addingTimeInterval(-3600)), now: now))
        XCTAssertTrue(WorkspacesListRules.unreachable(.lastSeen(now.addingTimeInterval(-3 * 3600)), now: now))
    }

    func testWorkspaceChatsNewestFirstWithKeyAndStatus() {
        let rows = WorkspaceChatsRules.ordered([topic("t_old", .backlog, at: "2026-11-20T09:00:00Z"), topic("t_new", .waitingOnYou, at: "2026-11-21T10:00:00Z")])
        XCTAssertEqual(rows.map(\.title), ["t_new", "t_old"])
        XCTAssertEqual(WorkspaceChatsRules.status(rows[0]), .init(key: "MKT-1", words: "Needs your OK", tone: .needsYou))
        XCTAssertEqual(WorkspaceChatsRules.status(topic("w", .working, at: "x")), .init(key: "MKT-1", words: "Helper is working", tone: .working))
        XCTAssertEqual(WorkspaceChatsRules.status(rows[1]).words, "Not started")
        XCTAssertEqual(WorkspaceChatsRules.status(topic("s", .working, at: "x", starting: true)), .init(key: nil, words: "Getting started…", tone: .muted))
    }
}
