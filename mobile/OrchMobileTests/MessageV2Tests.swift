import XCTest
@testable import OrchMobile

/// The new message format on the phone (ORCH-2600): the hash and canonical form match the contract, the fold keeps
/// one state everywhere, and the messages the phone writes have the shape the relay checks.
final class MessageV2Tests: XCTestCase {
    private var dir: URL!
    override func setUp() async throws {
        Keychain.delete(); dir = FileManager.default.temporaryDirectory.appendingPathComponent("v2-" + UUID().uuidString)
        UserDefaults.standard.removeObject(forKey: "chatRead"); UserDefaults.standard.removeObject(forKey: "v2ReadSent")
    }
    override func tearDown() async throws {
        Keychain.delete(); try? FileManager.default.removeItem(at: dir)
        UserDefaults.standard.removeObject(forKey: "chatRead"); UserDefaults.standard.removeObject(forKey: "v2ReadSent")
    }
    @MainActor private func paired() async -> AppModel {
        let m = AppModel(useMock: true, voiceMode: .scripted, outboxDirectory: dir, speechCache: dir.appendingPathComponent("sp"), systemAudioControls: false)
        await m.signIn(address: AppModel.demoAddress, phoneName: "T"); await m.finishSetup(allowNotifications: false); return m
    }
    private func vectors() throws -> [String: Any] {
        let root = URL(fileURLWithPath: #filePath).deletingLastPathComponent().deletingLastPathComponent().deletingLastPathComponent()
        let data = try Data(contentsOf: root.appendingPathComponent("contracts/vectors/message-standard-v1.json"))
        return try XCTUnwrap(JSONSerialization.jsonObject(with: data) as? [String: Any])
    }
    private func value(_ any: Any) throws -> JSONValue {
        try JSONDecoder().decode(JSONValue.self, from: JSONSerialization.data(withJSONObject: any))
    }
    private func message(_ m: JSONValue, name: String? = nil) -> V2Message { V2Message(PhoneItem(message: m, workspaceName: name))! }

    // MARK: canonical form, hash, chat ids

    func testParamsHashOfEveryValidCommandVector() throws {
        let valid = try XCTUnwrap(vectors()["valid"] as? [[String: Any]])
        var n = 0
        for case let entry in valid {
            let m = try value(XCTUnwrap(entry["message"]))
            guard m["kind"]?.string == "command", var cmd = m["command"]?.object, let given = cmd["params_sha256"]?.string else { continue }
            cmd["params_sha256"] = nil
            XCTAssertEqual(V2.paramsSha(subtype: m["subtype"]!.string!, chat: m["chat"]!.string!, command: cmd), given, "\(entry["name"] ?? "")")
            n += 1
        }
        XCTAssertGreaterThan(n, 0)
    }

    func testCanonicalMatchesPythonAndTheRelay() {
        let v: JSONValue = .object(["b": .string("Grüezi \"x\" / \n\u{01}"), "a": .array([.int(1), .bool(true), .null])])
        XCTAssertEqual(v.canonical, #"{"a":[1,true,null],"b":"Grüezi \"x\" / \n\u0001"}"#)
    }

    func testChatIdsAreTheSameEverywhere() {
        XCTAssertEqual(V2.chatId(workspace: "ws_orchdev001", ticket: "t_nm391q"), "c_b1218685f724c9c5")
        XCTAssertEqual(V2.generalChat("ws_pilatus001"), "c_263cee090abd8e80")
        XCTAssertNotNil(V2.newId().range(of: "^m_[a-z0-9]{16}$", options: .regularExpression))
        XCTAssertEqual(V2.stableId("a|b"), V2.stableId("a|b"))
        XCTAssertNotEqual(V2.stableId("a|b"), V2.stableId("a|c"))
    }

    // MARK: the fold

    func testCommandCardOpensThenSettlesOnlyForward() {
        let cmd = MockV2.command().message
        var f = V2Fold.fold([message(cmd)])
        XCTAssertFalse(f.commands[MockV2.commandId]!.isOpen, "nothing said yet: no buttons")
        XCTAssertEqual(V2Words.label(f.commands[MockV2.commandId]!), nil)
        f.apply(message(MockV2.item(of: MockV2.commandId, from: MockRelay.pilatus, value: "open", rev: 1, where_: nil, by: nil).message))
        XCTAssertTrue(f.commands[MockV2.commandId]!.isOpen)
        // only the target settles it
        f.apply(message(MockV2.item(of: MockV2.commandId, from: MockRelay.reports, value: "allowed", rev: 5, where_: "phone", by: nil).message))
        XCTAssertTrue(f.commands[MockV2.commandId]!.isOpen)
        f.apply(message(MockV2.item(of: MockV2.commandId, from: MockRelay.pilatus, value: "allowed", rev: 2, where_: "workspace", by: "human:Severin").message))
        XCTAssertEqual(V2Words.label(f.commands[MockV2.commandId]!), "Allowed in the workspace")
        // an older rev never moves it back
        f.apply(message(MockV2.item(of: MockV2.commandId, from: MockRelay.pilatus, value: "open", rev: 1, where_: nil, by: nil).message))
        XCTAssertEqual(f.commands[MockV2.commandId]!.value, "allowed")
        f.apply(message(MockV2.item(of: MockV2.commandId, from: MockRelay.pilatus, value: "started", rev: 3, where_: nil, by: "orch").message))
        XCTAssertEqual(V2Words.label(f.commands[MockV2.commandId]!), "Started")
    }

    /// ORCH-2854: the feed names who sent a command (`from_name`), so a card from a workspace that is not on this
    /// phone's list says who asks; an older relay without the field still shows "Another workspace".
    @MainActor func testCommandFromAWorkspaceNotOnTheListNamesItsSender() async throws {
        let m = await paired()
        let raw = """
        {"cursor": "c1", "workspace_name": "Pilatus Workspace", "from_name": "Management",
         "message": {"schema": "orch.msg/2", "id": "m_cmdfromelsewhere", "from": "ws_notonthislist01", "to": "\(MockRelay.pilatus)",
                     "kind": "command", "subtype": "start_ticket", "summary": "Management asks to start: Test",
                     "command": {"target": "\(MockRelay.pilatus)", "title": "Test", "task": "Run it"}}}
        """
        let item = try JSONDecoder().decode(PhoneItem.self, from: Data(raw.utf8))
        XCTAssertEqual(item.fromName, "Management")
        let card = V2Fold.fold([try XCTUnwrap(V2Message(item))]).commands["m_cmdfromelsewhere"]!
        XCTAssertEqual(card.message.fromName, "Management")
        let who = m.senderName(card.sender, named: card.message.fromName)
        XCTAssertEqual(who, "Management")
        XCTAssertEqual(V2Words.headline(card, senderName: who, targetName: "Pilatus", here: true), "Management wants to start a ticket here")
        // an older relay: no name, the generic words
        var old = item; old.fromName = nil
        let oldCard = CommandCard(message: try XCTUnwrap(V2Message(old)))
        XCTAssertEqual(m.senderName(oldCard.sender, named: oldCard.message.fromName), "Another workspace")
        // a workspace on the list keeps the name the phone shows for it
        XCTAssertEqual(m.senderName(MockRelay.pilatus, named: "Something else"), m.senderName(MockRelay.pilatus))
    }

    func testLabelsOfEveryState() {
        var c = CommandCard(message: message(MockV2.command().message))
        let cases: [(String, String?, String)] = [
            ("allowed", "phone", "Allowed on the phone"), ("refused", "workspace", "Not allowed in the workspace"),
            ("expired", nil, "No longer needed"), ("taken_back", nil, "No longer needed"), ("finished", nil, "Finished"),
            ("failed", nil, "Failed"), ("allowed", "orch", "Allowed by your Always")]
        for (value, w, want) in cases {
            c.value = value; c.where_ = w
            XCTAssertEqual(V2Words.label(c), want, value)
        }
    }

    func testGrantsTakenBackStayTakenBackAndScopesMatch() throws {
        let ws = MockRelay.pilatus
        let whole = MockV2.grant(id: "g_aaaaaaaaaaaa", sender: MockRelay.reports, receiver: ws, action: "make_ticket", scope: .object(["of": .string("workspace")]))
        let chat = MockV2.grant(id: "g_bbbbbbbbbbbb", sender: MockV2.management, receiver: ws, action: "start_ticket",
                                scope: .object(["of": .string("chat"), "chat": .string(V2.chatId(workspace: ws, ticket: "t_7k3f9q"))]))
        let ticket = MockV2.grant(id: "g_cccccccccccc", sender: MockV2.management, receiver: ws, action: "start_ticket",
                                  scope: .object(["of": .string("ticket"), "ticket": .string("t_other1")]))
        var f = V2Fold.fold([whole, chat, ticket].map { message($0.message) })
        XCTAssertEqual(f.grants(for: ws, ticket: nil).map(\.id), ["g_aaaaaaaaaaaa"])
        XCTAssertEqual(Set(f.grants(for: ws, ticket: "t_7k3f9q").map(\.id)), ["g_aaaaaaaaaaaa", "g_bbbbbbbbbbbb"])
        XCTAssertEqual(Set(f.grants(for: ws, ticket: "t_other1").map(\.id)), ["g_aaaaaaaaaaaa", "g_cccccccccccc"])
        XCTAssertTrue(f.grants(for: MockRelay.reports, ticket: nil).isEmpty, "another workspace's list is its own")
        // taken back
        var g = try XCTUnwrap(whole.message["state"]?["grant"]?.object)
        g["taken_back_at"] = .string("2026-12-01T10:00:00Z")
        f.apply(message(MockV2.state(from: ws, chat: nil, subtype: "grant", state: ["grant": .object(g), "at": .string("2026-12-01T10:00:00Z")])))
        XCTAssertEqual(f.grants(for: ws, ticket: nil).map(\.id), [])
        // an older copy without the Take back never brings it back
        f.apply(message(whole.message))
        XCTAssertNotNil(f.grants["g_aaaaaaaaaaaa"]?.takenBackAt)
        // a grant only counts from its receiver
        let forged = MockV2.grant(id: "g_dddddddddddd", sender: MockRelay.reports, receiver: ws, action: "start_ticket", scope: .object(["of": .string("workspace")]))
        var raw = try XCTUnwrap(forged.message.object); raw["from"] = .string(MockRelay.reports)
        f.apply(message(.object(raw)))
        XCTAssertNil(f.grants["g_dddddddddddd"])
    }

    func testReadMarksOnlyGrow() {
        func mark(_ n: Int, at: String) -> V2Message {
            message(MockV2.state(from: MockRelay.pilatus, chat: V2.chatId(workspace: MockRelay.pilatus, ticket: "t_7k3f9q"), subtype: "read",
                                 state: ["reader": .string("human:workspace"), "read_up_to": .int(n), "at": .string(at)],
                                 ticket: .object(["id": .string("t_7k3f9q"), "owner": .string(MockRelay.pilatus)])))
        }
        let chat = V2.chatId(workspace: MockRelay.pilatus, ticket: "t_7k3f9q")
        let f = V2Fold.fold([mark(5, at: "2026-12-01T10:00:00Z"), mark(3, at: "2026-12-01T11:00:00Z"), mark(7, at: "2026-12-01T09:00:00Z")])
        XCTAssertEqual(f.reads[chat]?.upTo, 7)
        XCTAssertEqual(f.reads[chat]?.ticket, "t_7k3f9q")
        XCTAssertEqual(f.reads[chat]?.workspace, MockRelay.pilatus)
    }

    func testOnlyTheTicketsWorkspaceMovesItsReadMark() {
        let t: JSONValue = .object(["id": .string("t_7k3f9q"), "owner": .string(MockRelay.pilatus)])
        let chat = V2.chatId(workspace: MockRelay.pilatus, ticket: "t_7k3f9q")
        let st: [String: JSONValue] = ["reader": .string("human:workspace"), "read_up_to": .int(9), "at": .string("2026-12-01T10:00:00Z")]
        let fromOther = message(MockV2.state(from: MockRelay.reports, chat: chat, subtype: "read", state: st, ticket: t))
        let otherChat = message(MockV2.state(from: MockRelay.pilatus, chat: V2.generalChat(MockRelay.pilatus), subtype: "read", state: st, ticket: t))
        XCTAssertTrue(V2Fold.fold([fromOther, otherChat]).reads.isEmpty)
    }

    func testAGrantIdOfAnotherWorkspaceReplacesNothing() throws {
        let mine = MockV2.grant(id: "g_aaaaaaaaaaaa", sender: MockRelay.reports, receiver: MockRelay.pilatus, action: "make_ticket", scope: .object(["of": .string("workspace")]))
        let same = MockV2.grant(id: "g_aaaaaaaaaaaa", sender: MockV2.management, receiver: MockRelay.reports, action: "start_ticket", scope: .object(["of": .string("workspace")]))
        let f = V2Fold.fold([message(mine.message), message(same.message)])
        XCTAssertEqual(f.grants["g_aaaaaaaaaaaa"]?.receiver, MockRelay.pilatus)
        XCTAssertEqual(f.grants["g_aaaaaaaaaaaa"]?.sender, MockRelay.reports)
    }

    @MainActor
    func testAReadMarkReadsOnlyItsLines() {
        let lines = (1...5).map { TicketSnapshot.Line(at: "2026-12-01T10:0\($0):00Z", by: "Claude", role: "agent", text: "line \($0)", chat: true) }
        XCTAssertEqual(AppModel.readUpTo(lines: lines, upTo: 2, markAt: "2026-12-01T11:00:00Z"), "2026-12-01T10:02:00Z")
        XCTAssertEqual(AppModel.readUpTo(lines: lines, upTo: 50, markAt: "2026-12-01T11:00:00Z"), "2026-12-01T10:05:00Z")
        XCTAssertEqual(AppModel.readUpTo(lines: lines, upTo: 5, markAt: "2026-12-01T10:03:00Z"), "2026-12-01T10:03:00Z", "never past the mark")
        XCTAssertNil(AppModel.readUpTo(lines: lines, upTo: 0, markAt: "2026-12-01T11:00:00Z"))
    }

    // MARK: what the phone writes

    func testDecisionShapes() throws {
        var card = CommandCard(message: message(MockV2.command().message)); card.value = "open"
        let once = V2Build.decision(card, choice: "allow_once", scope: nil, phone: "ph_iphone0001", clientId: "4f0c8e5e-2a51-4f5c-9a43-111111111111")
        XCTAssertEqual(once["kind"]?.string, "message"); XCTAssertEqual(once["subtype"]?.string, "decision")
        XCTAssertEqual(once["reply_to"]?.string, MockV2.commandId); XCTAssertEqual(once["to"]?.string, MockRelay.pilatus)
        XCTAssertEqual(once["decision"]?["params_sha256"]?.string, card.paramsSha)
        XCTAssertNil(once["decision"]?["grant"], "Allow once gives no Always")
        XCTAssertNil(once["decision"]?["by"], "the relay names the person, never the phone")
        XCTAssertFalse(once["summary"]?.string?.isEmpty ?? true)
        let chat = V2Build.decision(card, choice: "always", scope: .chat, phone: "ph_iphone0001", clientId: "4f0c8e5e-2a51-4f5c-9a43-111111111112")
        XCTAssertNil(chat["decision"]?["grant"], "this chat is the default scope: nothing to name")
        let whole = V2Build.decision(card, choice: "always", scope: .workspace, phone: "ph_iphone0001", clientId: "4f0c8e5e-2a51-4f5c-9a43-111111111113")
        let g = try XCTUnwrap(whole["decision"]?["grant"])
        XCTAssertEqual(g["scope"]?["of"]?.string, "workspace")
        XCTAssertEqual(g["sender"]?.string, MockV2.management); XCTAssertEqual(g["receiver"]?.string, MockRelay.pilatus)
        XCTAssertEqual(g["action"]?.string, "start_ticket")
        XCTAssertNotNil(g["id"]?.string?.range(of: "^g_[a-z0-9]{12,16}$", options: .regularExpression))
        // the bytes sent are the canonical form, keys as the contract names them
        XCTAssertTrue(whole.canonical.contains(#""params_sha256":"#))
    }

    func testReadMarkAndTakeBackShapes() throws {
        let read = V2Build.read(workspace: MockRelay.pilatus, ticket: "t_7k3f9q", key: "PIL-13", upTo: 4, phone: "ph_iphone0001")
        XCTAssertEqual(read["chat"]?.string, V2.chatId(workspace: MockRelay.pilatus, ticket: "t_7k3f9q"))
        XCTAssertEqual(read["state"]?["read_up_to"]?.int, 4)
        XCTAssertEqual(read["ticket"]?["owner"]?.string, MockRelay.pilatus)
        XCTAssertNil(read["summary"], "state has no summary")
        let grant = GrantItem(raw: try XCTUnwrap(MockV2.seed()[2].message["state"]?["grant"]))
        let back = V2Build.takeBack(grant, phone: "ph_iphone0001")
        XCTAssertEqual(back["to"]?.string, MockRelay.pilatus)
        XCTAssertEqual(back["state"]?["grant"]?["id"]?.string, MockV2.grantId)
        XCTAssertNotNil(back["state"]?["grant"]?["taken_back_at"]?.string)
        XCTAssertEqual(back["state"]?["grant"]?["sender"]?.string, MockRelay.reports, "the grant as it was told, only the Take back added")
    }

    func testTaskCommandKeepsItsIdAndHash() throws {
        let a = V2Build.taskCommand(to: MockRelay.reports, text: "@Reports please send the Q3 numbers", title: "please send the Q3 numbers",
                                    host: MockRelay.pilatus, ticket: "t_7k3f9q", ticketKey: "PIL-13", phone: "ph_iphone0001", seed: "client-1")
        let b = V2Build.taskCommand(to: MockRelay.reports, text: "@Reports please send the Q3 numbers", title: "please send the Q3 numbers",
                                    host: MockRelay.pilatus, ticket: "t_7k3f9q", ticketKey: "PIL-13", phone: "ph_iphone0001", seed: "client-1")
        XCTAssertEqual(a["id"], b["id"], "a retry never makes a second command")
        var cmd = try XCTUnwrap(a["command"]?.object); let given = cmd.removeValue(forKey: "params_sha256")?.string
        XCTAssertEqual(V2.paramsSha(subtype: "start_ticket", chat: a["chat"]!.string!, command: cmd), given)
        XCTAssertEqual(a["chat"]?.string, V2.chatId(workspace: MockRelay.pilatus, ticket: "t_7k3f9q"))
        XCTAssertEqual(a["command"]?["target"]?.string, a["to"]?.string)
        XCTAssertEqual(V2Build.taskTitle("@Reports  please send\nthe numbers", names: ["Reports"]), "please send")
        XCTAssertEqual(V2Build.taskTitle("@Reports", names: ["Reports"]), "A task from the phone")
        XCTAssertEqual(V2Build.taskTitle(String(repeating: "a", count: 300), names: []).count, 120)
    }

    func testCardsSitInTheirChat() {
        let c = CommandCard(message: message(MockV2.command().message))
        XCTAssertEqual(V2Place.conversation(c, workspaces: [MockRelay.pilatus]), .general(workspace: MockRelay.pilatus))
        let own = message(V2Build.taskCommand(to: MockRelay.reports, text: "@Reports go", title: "go", host: MockRelay.pilatus, ticket: "t_7k3f9q",
                                              ticketKey: nil, phone: "ph_iphone0001", seed: "s"))
        XCTAssertEqual(V2Place.conversation(CommandCard(message: own), workspaces: [MockRelay.pilatus, MockRelay.reports]),
                       .topic(workspace: MockRelay.pilatus, ticket: "t_7k3f9q"), "an @ task shows in the chat it was written in")
    }

    // MARK: the app against the mock relay

    @MainActor
    func testAppDecidesTakesBackAndSaysWhatItReads() async throws {
        let m = await paired()
        let mock = try XCTUnwrap(m.mock)
        await mock.seedV2(MockV2.seed())
        await mock.setSettingsMsg(V2Caps(versions: [1]))
        await m.refresh()
        XCTAssertEqual(m.settings.msg, V2Caps.phone, "the app told the relay it reads v2")
        let card = try XCTUnwrap(m.v2.commands[MockV2.commandId])
        XCTAssertTrue(card.isOpen)
        let items = m.conversationItems(.general(workspace: MockRelay.pilatus))
        XCTAssertTrue(items.contains { $0.command?.id == MockV2.commandId }, "the card sits in Pilatus's General")
        await m.decide(card, choice: "always", scope: .workspace)
        XCTAssertEqual(V2Words.label(try XCTUnwrap(m.v2.commands[MockV2.commandId])), "Allowed on the phone")
        XCTAssertEqual(m.v2.grants(for: MockRelay.pilatus, ticket: nil).count, 2, "Reports' Always and the new one")
        XCTAssertNil(m.v2Pending[MockV2.commandId])
        let grant = try XCTUnwrap(m.v2.grants[MockV2.grantId])
        await m.takeBack(grant)
        XCTAssertNotNil(m.v2.grants[MockV2.grantId]?.takenBackAt)
        XCTAssertEqual(m.v2.grants(for: MockRelay.pilatus, ticket: nil).count, 1)
        let sent = await mock.v2Sent
        XCTAssertEqual(sent.map { $0["subtype"]?.string }, ["decision", "grant"])
    }

    @MainActor
    func testAPhoneWithoutTheNewRelayStaysAsItWas() async throws {
        let m = await paired()
        await m.refresh()   // the mock's settings carry no `msg`: an older relay
        XCTAssertNil(m.settings.msg)
        XCTAssertTrue(m.v2.commands.isEmpty)
        XCTAssertFalse(m.readsV2)
    }
}
