import CryptoKit
import XCTest
@testable import OrchMobile

/// ORCH-6756: a group between workspaces whose lines come on the one feed (orch.msg/2 to `person`), as every workspace
/// sends them since 2 December. Before, no such group showed on the phone.
final class GroupFeedTests: XCTestCase {
    private let finance = "ws_fin0000001", home = "ws_hom0000001"
    private var dir: URL!
    private var savedKeyStore = PhoneKey.store
    override func setUp() async throws {
        Keychain.delete(); dir = FileManager.default.temporaryDirectory.appendingPathComponent("group-feed-" + UUID().uuidString)
        savedKeyStore = PhoneKey.store; PhoneKey.store = .memory()
    }
    override func tearDown() async throws {
        Keychain.delete(); try? FileManager.default.removeItem(at: dir); PhoneKey.store = savedKeyStore
        for k in ["mockGroups", "mockGroupFeed", "mockGroupAskOld", "mockTeamRefuse", "v2ClientIds", "chatRead"] { UserDefaults.standard.removeObject(forKey: k) }
    }

    private struct Example: Decodable {
        struct Expect: Decodable { let sender: String, text: String, files: [String], reply: Bool; var event: String? }
        let name: String, item: JSONValue
        var expect: Expect?
    }
    private struct Examples: Decodable {
        struct Ask: Decodable { let name: String, item: JSONValue, expect: String }
        let workspaces: [String: String], ownDevices: [String], names: [String: String], cases: [Example]
        let host: String, group: String, members: [String], questions: [Ask]
        enum CodingKeys: String, CodingKey { case workspaces, ownDevices = "own_devices", names, cases, host, group, members, questions }
    }
    /// contracts/vectors/group-feed-v1.json: the workspace's sender and the web app replay the same file.
    private func examples() throws -> Examples {
        let root = URL(fileURLWithPath: #filePath).deletingLastPathComponent().deletingLastPathComponent().deletingLastPathComponent()
        return try JSONDecoder().decode(Examples.self, from: Data(contentsOf: root.appendingPathComponent("contracts/vectors/group-feed-v1.json")))
    }
    private func note(_ raw: JSONValue) throws -> V2Message { try XCTUnwrap(V2Message(PhoneItem(message: raw, workspaceName: "Finance"))) }
    private func read(_ notes: [V2Message]) -> GroupLines {
        var lines = GroupLines()
        _ = lines.read(Dictionary(uniqueKeysWithValues: notes.map { ($0.id, $0) }))
        return lines
    }
    private func snapshot(_ lines: GroupLines, _ workspaces: [String: String], messages: [PhoneMessage] = [], own: Set<String> = [], now: Date = Date()) -> GroupSnapshot {
        var seen: [String: Date] = Dictionary(uniqueKeysWithValues: lines.lines.map { ($0.id, now) }), arrival: [String: Int] = [:]
        GroupLines.place(lines.lines, after: 0, seen: &seen, arrival: &arrival)
        return GroupStore.build(messages: GroupLines.merged(messages, lines.lines), workspaces: workspaces, ownPhoneId: "ph_own0000001",
                                ownMessageIds: own, receivedAt: seen, arrival: arrival, now: now)
    }
    private func word(_ s: GroupSender) -> String {
        switch s {
        case .you: "you"
        case .otherPhone: "other"
        case .host: "host"
        case .member(let ws), .person(let ws): "member:" + ws
        }
    }

    func testTheContractsExamplesReadAsTheWebAppReadsThem() throws {
        let vec = try examples()
        XCTAssertGreaterThan(vec.cases.count, 8)
        for c in vec.cases {
            let groups = snapshot(read([try note(c.item)]), vec.workspaces).groups
            guard let want = c.expect else { XCTAssertTrue(groups.isEmpty, c.name); continue }
            let group = try XCTUnwrap(groups.first, c.name), line = try XCTUnwrap(group.messages.first, c.name)
            XCTAssertEqual(word(line.sender), want.sender, c.name)
            XCTAssertEqual(line.text, want.text, c.name)
            XCTAssertEqual(line.files.compactMap(\.name), want.files, c.name)
            XCTAssertEqual(line.event?.kind, want.event, c.name)
            XCTAssertEqual(GroupStore.replyTarget(in: group) == line.id, want.reply, c.name)
            XCTAssertEqual(group.names, vec.names, c.name)
            XCTAssertEqual(group.title, "Pay car tax 2027")
        }
    }

    /// All lines of one group, read at once by a fresh app: every line shows, in order, and what the person wrote stays.
    func testAWholeGroupAndWhatItsRoomShows() throws {
        let vec = try examples(), notes = try vec.cases.filter { $0.expect != nil }.map { try note($0.item) }
        let open = notes.filter { $0.raw["body"]?["group_event"]?["kind"]?.string != "closed" }
        let group = try XCTUnwrap(snapshot(read(open), vec.workspaces).groups.first)
        XCTAssertEqual(group.messages.map(\.seq), Array(1...8))
        XCTAssertTrue(group.startedHere); XCTAssertFalse(group.closed)
        XCTAssertEqual(group.messages.filter(\.showsText).map(\.seq), [2, 3, 4, 6, 7, 8], "a person's words show also when the host marked them quiet")
        XCTAssertEqual(group.messages.filter(\.showsLine).map(\.seq), [2, 3, 4, 5, 6, 7, 8], "the file has a writer's name above it")
        XCTAssertEqual(group.lastLine, "You: I will pay on Friday.")
        XCTAssertEqual(GroupStore.replyTarget(in: group), open.last?.id)
        // the phone's own text is the row it sent, not the host's copy next to it
        let own = try XCTUnwrap(snapshot(read(open), vec.workspaces, own: ["m_groupfeedorig060"]).groups.first)
        XCTAssertEqual(own.messages.map(\.seq), [1, 2, 3, 4, 5, 7, 8])
        XCTAssertEqual(snapshot(read(notes), vec.workspaces).groups.first?.closed, true)
    }

    /// The name of a file a person sent is no text they wrote; the file itself shows.
    func testAFileOfAnotherDeviceShowsWithoutItsNameAsWords() throws {
        let vec = try examples()
        var raw = try XCTUnwrap(vec.cases.first { $0.name == "a file of a member" }?.item.object), body = try XCTUnwrap(raw["body"]?.object)
        body["by"] = .string("you"); body["via"] = .string("phone"); body["phone"] = .string("ph_other000001"); body["echo_of"] = .string("m_othertext000001")
        body["origin"] = .object(["id": .string("m_otherfile000001"), "from": .string("ph_other000001"), "at": .string("2026-12-28T10:05:00Z")])
        raw["body"] = .object(body)
        let line = try XCTUnwrap(snapshot(read([try note(.object(raw))]), vec.workspaces).groups.first?.messages.first)
        XCTAssertEqual(line.sender, .otherPhone); XCTAssertFalse(line.showsText); XCTAssertTrue(line.showsLine)
    }

    func testOldAndNewLinesAreOneListAndALineStandsOnce() throws {
        let vec = try examples(), lines = read(try vec.cases[1...3].map { try note($0.item) })
        XCTAssertEqual(lines.lines.count, 3)
        let old = PhoneMessage(message: TextMessage(id: "m_old", from: finance, to: "phones", type: "text", createdAt: "2026-12-28T10:02:30Z", ticket: nil, body: TextBody(text: "Hi")), workspaceName: "Finance")
        let both = lines.lines[1]
        let list = GroupLines.merged([both, old], lines.lines)
        XCTAssertEqual(list.map(\.id), [lines.lines[0].id, both.id, "m_old", lines.lines[2].id])
        XCTAssertEqual(GroupLines.merged([old], []), [old])
    }

    /// A start reads weeks of lines in one go: a hole among old lines holds nothing back, and old groups do not count as
    /// made this hour (at most five are taken in one hour). A line written just now still waits for the one before it.
    func testAHoleAmongOldLinesHidesNothing() throws {
        let vec = try examples(), base = try XCTUnwrap(vec.cases[1].item.object)
        func line(_ ticket: String, _ seq: Int, _ at: Date) throws -> V2Message {
            var raw = base, body = try XCTUnwrap(raw["body"]?.object), group = try XCTUnwrap(body["group"]?.object)
            group["id"] = .string("grp_" + ticket); group["seq"] = .int(seq); body["group"] = .object(group)
            body["origin"] = .object(["id": .string("o_\(ticket)_\(seq)"), "from": .string(finance), "at": .string(V2.now(at))])
            raw["id"] = .string("m_\(ticket)_\(seq)"); raw["created_at"] = .string(V2.now(at)); raw["body"] = .object(body)
            raw["ticket"] = .object(["id": .string(ticket), "owner": .string(finance)])
            return try note(.object(raw))
        }
        let now = Date(), old = now.addingTimeInterval(-86_400 * 9)
        let many = try (0..<8).map { try line("t_many\($0)", 1, old.addingTimeInterval(Double($0) * 86_400)) }
        XCTAssertEqual(snapshot(read(many), vec.workspaces, now: now).groups.count, 8)
        let hole = [try line("t_hole", 1, old), try line("t_hole", 4, old.addingTimeInterval(60)), try line("t_hole", 5, old.addingTimeInterval(120))]
        XCTAssertEqual(snapshot(read(hole), vec.workspaces, now: now).groups.first?.messages.map(\.seq), [1, 4, 5])
        let fresh = [try line("t_hole", 1, now.addingTimeInterval(-60)), try line("t_hole", 3, now.addingTimeInterval(-30))]
        XCTAssertEqual(snapshot(read(fresh), vec.workspaces, now: now).groups.first?.messages.map(\.seq), [1])
        // a time ahead of the clock never counts as waited long enough
        let ahead = [try line("t_hole", 1, now), try line("t_hole", 3, now.addingTimeInterval(7_200))]
        XCTAssertEqual(snapshot(read(ahead), vec.workspaces, now: now).groups.first?.messages.map(\.seq), [1])
    }

    // MARK: The ticket's own chat

    func testTheTicketChatNamesWhoWroteEachLine() throws {
        let vec = try examples(), all = read(try vec.cases.filter { $0.expect != nil }.map { try note($0.item) })
        let known = [Workspace(id: finance, name: "Finance", description: nil, tags: [], online: true, lastSeen: nil, openQuestions: 0)]
        let items = ConversationBuilder.items(.topic(workspace: finance, ticket: "t_fin14a"),
                                              ConversationInputs(workspaces: known, messages: all.lines, notes: all.plain))
        func item(_ text: String) throws -> ConvItem { try XCTUnwrap(items.first { $0.text.hasPrefix(text) }, text) }
        XCTAssertNil(try item("Is the 2025 letter").senderWs)
        XCTAssertEqual(try item("Found it.").senderWs, home)
        XCTAssertEqual(try item("Car tax letter").senderWs, home)
        XCTAssertEqual(try item("Car tax letter").artifacts.compactMap(\.name), ["car-tax-letter.pdf"])
        XCTAssertEqual(try item("I will pay on Friday.").side, .me, "typed by the person on the dashboard: never the workspace's words")
    }

    /// "The group was created" comes without words: it never names the ticket or replaces what stood there.
    func testAGroupLineWithoutWordsDoesNotNameTheTicket() throws {
        let lines = GroupMock.feed(GroupMock.messages(now: Date(), feed: true)).compactMap { V2Message($0) }.filter { $0.ticketKey == "FIN-8" }
        XCTAssertEqual(lines.map(\.summary), ["(no text)", "The car tax is paid.", "(no text)"])
        func ticket(_ lines: [V2Message]) throws -> Ticket {
            try XCTUnwrap(TicketBuilder.build(updates: V2Fold.fold(lines).ticketUpdates, questions: [], answers: [:]).first)
        }
        XCTAssertEqual(try ticket(lines).displayTitle, "FIN-8")
        XCTAssertEqual(try ticket(Array(lines.dropFirst())).text, "The car tax is paid.")
    }

    /// An older workspace, or a group in a form this app does not know: no group, no crash, and never a wrong name.
    func testALineWhoseGroupCannotBeReadKeepsItsWriter() throws {
        let vec = try examples()
        let newer = try note(try XCTUnwrap(vec.cases.first { $0.name.contains("nobody here knows") }).item)
        let older = try note(try XCTUnwrap(vec.cases.first { $0.name.contains("older workspace") }).item)
        XCTAssertTrue(read([newer]).lines.isEmpty); XCTAssertEqual(read([newer]).plain, [newer])
        let known = [Workspace(id: finance, name: "Finance", description: nil, tags: [], online: true, lastSeen: nil, openQuestions: 0)]
        func shown(_ n: V2Message) -> ConvItem? {
            ConversationBuilder.items(.topic(workspace: finance, ticket: "t_fin14a"), ConversationInputs(workspaces: known, notes: [n])).first
        }
        let item = try XCTUnwrap(shown(newer))
        XCTAssertEqual(item.senderWs, home)
        XCTAssertEqual(ChatNames.caption(item, workspaceName: "Finance"), "Helper · Workspace", "somebody else, not named: never Finance")
        XCTAssertNil(shown(older)?.senderWs)
    }

    // MARK: The app

    @MainActor private func paired() async throws -> (AppModel, MockRelay) {
        UserDefaults.standard.set(true, forKey: "mockGroups"); UserDefaults.standard.set(true, forKey: "mockGroupFeed")
        let m = AppModel(useMock: true, voiceMode: .scripted, outboxDirectory: dir, speechCache: dir.appendingPathComponent("sp"), systemAudioControls: false)
        await m.signIn(address: AppModel.demoAddress, phoneName: "T"); await m.finishSetup(allowNotifications: false)
        await m.refresh()
        return (m, try XCTUnwrap(m.mock))
    }

    @MainActor func testTheAppShowsTheGroupAndAnAnswerGoesToIt() async throws {
        let (m, mock) = try await paired()
        let key = GroupKey(host: GroupMock.finance, id: "grp_" + GroupMock.ticket)
        let group = try XCTUnwrap(m.groups.groups.first { $0.key == key }, "the group is on the phone")
        XCTAssertEqual(GroupRoomRules.rows(m.groups).map(\.key), [key]); XCTAssertEqual(GroupRoomRules.rows(m.groups, closed: true).count, 1)
        XCTAssertEqual(group.lastLine, "You: I will pay it on Friday.")
        XCTAssertEqual(group.messages.filter { $0.sender == .member(GroupMock.home) && $0.showsText }.map(\.text).last,
                       "Found it. It is from March.\nThe letter says CHF 412, to pay by the end of January.")
        let newest = try XCTUnwrap(group.messages.last)
        XCTAssertEqual(newest.message.message.to, "person")
        _ = try await m.sendGroup(MessageDraft(text: "Thanks, both."), key: key)
        let asked = await mock.requests
        let sent = try XCTUnwrap(asked.last { $0.text == "Thanks, both." })
        XCTAssertEqual(sent.replyTo, newest.id, "the relay passes it to the whole group only when it answers a group line")
        XCTAssertEqual(sent.ticket, GroupMock.ticket)
        let after = try XCTUnwrap(m.groups.groups.first { $0.key == key })
        let rows = GroupTranscript.rows(messages: after.messages, outgoing: m.conversationItems(.topic(workspace: key.host, ticket: GroupMock.ticket)))
        XCTAssertTrue(rows.contains { if case .outgoing(let i) = $0 { i.text == "Thanks, both." } else { false } })
        // a quote of a group line in the ticket's own chat is a text for that ticket alone, never one to everybody
        XCTAssertTrue(m.isGroupCopy(newest.id))
        _ = try await m.send(MessageDraft(text: "Only for Finance", replyTo: newest.id), to: .topic(workspace: key.host, ticket: GroupMock.ticket))
        let askedThen = await mock.requests
        let alone = try XCTUnwrap(askedThen.last { $0.text == "Only for Finance" })
        XCTAssertNil(alone.replyTo)
    }

    @MainActor func testALineThatComesLaterJoinsTheGroup() async throws {
        let (m, mock) = try await paired()
        let key = GroupKey(host: GroupMock.finance, id: "grp_" + GroupMock.ticket)
        let last = try XCTUnwrap(m.groups.groups.first { $0.key == key }?.messages.last)
        var body = last.message.message.body
        body.text = "One more question."; body.group?.seq = (last.seq ?? 0) + 1; body.by = GroupMock.home; body.via = "helper"; body.update = nil
        body.origin = GroupOrigin(id: "m_laterorigin0001", from: GroupMock.home, at: V2.now())
        let later = PhoneMessage(message: TextMessage(id: "m_groupcopylater1", from: GroupMock.finance, to: "person", type: "text", createdAt: V2.now(),
                                                      ticket: GroupMock.ticket, body: body, key: "FIN-14"), workspaceName: "Finance")
        for item in GroupMock.feed([later]) { await mock.appendV2(item) }
        await m.refresh()
        XCTAssertEqual(m.groups.groups.first { $0.key == key }?.lastLine, "Home: One more question.")
    }

    /// A quote in the ticket's own chat never turns into an answer to the whole group, also when the quoted line is in no
    /// group on this phone: one behind a gap, one whose group breaks a rule, one in a form this app cannot read.
    @MainActor func testAQuoteOfALineNoGroupShowsStaysPrivate() async throws {
        let (m, mock) = try await paired()
        let items = GroupMock.feed(GroupMock.messages(feed: true).filter { $0.message.ticket == GroupMock.ticket })
        let base = try XCTUnwrap(items.last?.message.object), body = try XCTUnwrap(base["body"]?.object), group = try XCTUnwrap(body["group"]?.object)
        func add(_ id: String, _ change: [String: JSONValue]) async {
            var raw = base, b = body
            raw["id"] = .string(id); raw["created_at"] = .string(V2.now()); b["origin"] = nil; b["by"] = .string(GroupMock.finance); b["via"] = .string("helper")
            b["group"] = .object(group.merging(change) { $1 }); raw["body"] = .object(b)
            await mock.appendV2(PhoneItem(message: .object(raw), workspaceName: "Finance"))
        }
        let ids = ["m_behindagap00001", "m_breaksarule0001", "m_unknownform0001"]
        await add(ids[0], ["seq": .int(40)]); await add(ids[1], ["id": .string("grp_t_other00001")]); await add(ids[2], ["members": .string("new form")])
        await m.refresh()
        for id in ids {
            XCTAssertNotNil(m.v2.notes[id], id)
            XCTAssertFalse(m.groups.groups.contains { $0.messages.contains { $0.id == id } }, id)
            _ = try await m.send(MessageDraft(text: "About " + id, replyTo: id), to: .topic(workspace: GroupMock.finance, ticket: GroupMock.ticket))
            let asked = await mock.requests
            let sent = try XCTUnwrap(asked.last { $0.text == "About " + id }, id)
            XCTAssertNil(sent.replyTo, id)
        }
    }

    // MARK: The permission card of a group (ORCH-6785)

    /// The same examples the workspace's sender replays: buttons only for a member's own question of this very group.
    func testWhichQuestionsAreAnsweredOnTheGroupsCard() throws {
        let vec = try examples()
        XCTAssertEqual(Set(vec.questions.map(\.expect)), ["buttons", "answer_in_bank"])
        let asks = try XCTUnwrap(GroupMock.messages().map(\.message.body).first { $0.groupEvent?.questionMessage != nil })
        let kind = try XCTUnwrap(asks.groupEvent?.kind), status = try XCTUnwrap(asks.task?.status)
        for c in vec.questions {
            let card = RequestCard(message: try note(c.item))
            let task = GroupTask(delegate: "d_bank", ws: card.owner, ticket: card.message.ticketId, status: status, questionMessage: card.id)
            let group = PhoneGroup(key: GroupKey(host: vec.host, id: vec.group), title: "Pay car tax 2027", members: vec.members.map { GroupMember(ws: $0, name: "Bank") },
                                   hostName: "Finance", names: [:], externals: [], ticketKey: nil, ticket: "t_fin14a", messages: [], closed: false, startedHere: true, gaps: [], tasks: ["d_bank": task])
            let event = GroupEvent(kind: kind, ws: card.owner, delegate: "d_bank", questionMessage: card.id)
            let shown = GroupStore.approvalCard(for: event, in: group, questions: [card.groupQuestion].compactMap { $0 })
            if c.expect == "buttons" { XCTAssertEqual(shown, .buttons(try XCTUnwrap(card.groupQuestion)), c.name) }
            else { XCTAssertEqual(shown, .answerInWorkspace("Workspace"), c.name) }
        }
    }

    private let ask = "m_groupallow00001", cartax = GroupKey(host: GroupMock.finance, id: "grp_" + GroupMock.ticket)
    @MainActor private func permission(_ m: AppModel) throws -> (PhoneGroup, GroupEvent, ApprovalCard) {
        let group = try XCTUnwrap(m.groups.groups.first { $0.key == cartax })
        let event = try XCTUnwrap(group.messages.compactMap(\.event).first { $0.questionMessage != nil })
        return (group, event, GroupStore.approvalCard(for: event, in: group, questions: m.groupQuestions(group)))
    }
    private func answers(_ sent: [JSONValue]) -> [JSONValue] { sent.filter { $0["reply_to"]?.string == ask || $0["message"]?["reply_to"]?.string == ask } }

    @MainActor func testThePermissionIsAnsweredInTheGroupOnce() async throws {
        let (m, mock) = try await paired()
        m.undoDelay = .seconds(60)
        let (group, event, card) = try permission(m)
        guard case .buttons(let q) = card else { return XCTFail("no buttons: \(card)") }
        XCTAssertEqual(q.message.body.text, "Bank: let Finance give tasks?")
        XCTAssertNotNil(GroupRoomRules.openRowID(group, questions: m.groupQuestions(group), answered: m.groupQuestionsDone), "the room opens at it")
        let request = try XCTUnwrap(m.v2.requests[ask]), once = try XCTUnwrap(request.options.first { $0.label == "once" }), always = try XCTUnwrap(request.options.first { $0.label == "always" })
        m.chooseRequest(request, option: always)
        m.undoRequest(ask)
        XCTAssertNil(m.ownGroupAnswer(for: event, in: group), "taken back in time: nothing was answered")
        m.chooseRequest(request, option: once)
        m.chooseRequest(request, option: always)   // a second tap changes nothing
        XCTAssertNil(GroupRoomRules.openRowID(group, questions: m.groupQuestions(group), answered: m.groupQuestionsDone))
        await m.sendChosenRequest(ask)
        await m.sendChosenRequest(ask)
        await m.answerRequest(try XCTUnwrap(m.v2.requests[ask]), option: always)
        let sent = answers(await mock.feedSent)
        XCTAssertEqual(sent.count, 1, "one answer, to Bank's own question")
        XCTAssertEqual(m.ownGroupAnswer(for: event, in: group), "once")
        XCTAssertEqual(m.v2.requests[ask]?.isOpen, false)
        // Bank did not take it: the card never says "You allowed"
        await mock.ownerState(of: ask, from: GroupMock.bank, value: "expired", where_: "orch")
        await m.refresh()
        XCTAssertNil(m.ownGroupAnswer(for: event, in: group))
    }

    @MainActor func testAPermissionAnsweredElsewhereHasNoAnswerHere() async throws {
        let (m, mock) = try await paired()
        await mock.settledElsewhere(of: ask, from: GroupMock.bank, value: "answered", where_: "browser")
        await m.refresh()
        let (group, event, _) = try permission(m)
        XCTAssertTrue(m.groupQuestionsDone.contains(ask)); XCTAssertNil(m.ownGroupAnswer(for: event, in: group))
        XCTAssertEqual(V2Words.label(try XCTUnwrap(m.v2.requests[ask])), "Answered in the browser · sent")
        let request = try XCTUnwrap(m.v2.requests[ask])
        m.chooseRequest(request, option: request.options[0])
        XCTAssertNil(m.v2Chosen[ask])
    }

    /// Bank from before this change does not name the group; a server without the feed takes no answer for it.
    @MainActor func testOlderSidesSayWhereToAnswer() async throws {
        UserDefaults.standard.set(true, forKey: "mockGroupAskOld")
        let (m, _) = try await paired()
        XCTAssertNotNil(m.v2.requests[ask])
        XCTAssertEqual(try permission(m).2, .answerInWorkspace("Bank"))
    }
    @MainActor func testAServerWithoutTheFeedGetsNoButtons() async throws {
        let (m, _) = try await paired()
        guard case .buttons = try permission(m).2 else { return XCTFail("no buttons") }
        m.feedState = false
        XCTAssertEqual(try permission(m).2, .answerInWorkspace("Bank"))
    }

    /// The group closed while the answer waited for Undo: it is not sent any more.
    @MainActor func testAClosedGroupDropsAWaitingAnswer() async throws {
        let (m, mock) = try await paired()
        m.undoDelay = .seconds(60)
        let request = try XCTUnwrap(m.v2.requests[ask])
        m.chooseRequest(request, option: request.options[0])
        XCTAssertNotNil(m.v2Chosen[ask])
        let last = try XCTUnwrap(m.groups.groups.first { $0.key == cartax }?.messages.last)
        var body = last.message.message.body
        body.text = ""; body.group?.seq = (last.seq ?? 0) + 1; body.by = GroupMock.finance; body.via = "helper"; body.groupEvent = GroupEvent(kind: "closed")
        body.origin = GroupOrigin(id: "m_closedorigin001", from: GroupMock.finance, at: V2.now())
        for item in GroupMock.feed([PhoneMessage(message: TextMessage(id: "m_groupcopyclosed", from: GroupMock.finance, to: "person", type: "text", createdAt: V2.now(),
                                                                      ticket: GroupMock.ticket, body: body, key: "FIN-14"), workspaceName: "Finance")]) { await mock.appendV2(item) }
        await m.refresh()
        XCTAssertEqual(m.groups.groups.first { $0.key == cartax }?.closed, true)
        XCTAssertNil(m.v2Chosen[ask])
        await m.sendChosenRequest(ask)
        let sent = answers(await mock.feedSent)
        XCTAssertTrue(sent.isEmpty)
    }

    /// An Add the ticket's workspace cannot do: its reason comes on the feed too and the sheet says it, uncut.
    @MainActor func testAnAddThatFailsSaysWhy() async throws {
        let (m, _) = try await paired()
        UserDefaults.standard.set(true, forKey: "mockTeamRefuse")
        let reports = try XCTUnwrap(m.workspace(MockRelay.reports))
        let outcome = await m.addToTicketChat(workspace: MockRelay.pilatus, ticket: "t_7k3f9q", add: reports, waitTries: 2)
        guard case .refused(let why)? = outcome else { return XCTFail("\(String(describing: outcome))") }
        XCTAssertTrue(why.hasPrefix("Could not add Reports")); XCTAssertTrue(why.hasSuffix("send texts to each other."), why)
        XCTAssertNil(m.teamNote(replyingTo: "m_another", from: MockRelay.pilatus))
    }

    // MARK: An older server

    func testAnOlderServersRefusalSaysWhatToDo() {
        let relay = "`reply_to` must be a text of your conversation with this workspace."
        XCTAssertEqual(Outbox.refusal(422, relay, answers: true), "Your server does not know the message you answer. Ask its admin to update it, then try again.")
        XCTAssertEqual(Outbox.refusal(422, "Too long.", answers: true), "Too long.")
        XCTAssertEqual(Outbox.refusal(403, relay, answers: true), relay)
        XCTAssertEqual(Outbox.refusal(422, relay, answers: false), relay)
    }
}
