import CryptoKit
import XCTest
@testable import OrchMobile

/// The one device feed on the phone (message-standard.md §12, ORCH-2834): `/v1/feed` with its cursor, the live
/// stream's events, relay-written state ("· from the relay" until the owner's word), answered elsewhere, read marks
/// of other devices, and every write signed with the phone's own key. An older relay (404) keeps the older routes.
final class FeedTests: XCTestCase {
    private var dir: URL!
    private var savedKeyStore = PhoneKey.store
    override func setUp() async throws {
        Keychain.delete(); dir = FileManager.default.temporaryDirectory.appendingPathComponent("feed-" + UUID().uuidString)
        savedKeyStore = PhoneKey.store; PhoneKey.store = .memory()
        for k in ["chatRead", "v2ReadSent", "v2ClientIds", "v2Choices", "v2KeptCommands"] { UserDefaults.standard.removeObject(forKey: k) }
    }
    override func tearDown() async throws {
        Keychain.delete(); try? FileManager.default.removeItem(at: dir); PhoneKey.store = savedKeyStore
        for k in ["chatRead", "v2ReadSent", "v2ClientIds", "v2Choices", "v2KeptCommands"] { UserDefaults.standard.removeObject(forKey: k) }
    }
    @MainActor private func paired(feed: Bool) async throws -> (AppModel, MockRelay) {
        let m = AppModel(useMock: true, voiceMode: .scripted, outboxDirectory: dir, speechCache: dir.appendingPathComponent("sp"), systemAudioControls: false)
        m.openSampleInvite(); await m.connect(phoneName: "T"); await m.finishSetup(allowNotifications: false)
        let mock = try XCTUnwrap(m.mock)
        await mock.seedV2(MockV2.seed() + [MockV2.request()])
        await mock.setFeedOn(feed)
        m.feedState = nil; m.feedCursor = nil; m.v2Missing = false   // pairing's first refresh asked before the switch: ask again
        return (m, mock)
    }
    private func state(_ value: String, rev: Int, where_: String?, relay: Bool = false) -> V2ItemState {
        V2ItemState(value: value, rev: rev, where_: where_, fromRelay: relay)
    }

    // MARK: relay and owner state together (§12.4, ms_fold_relay)

    func testFoldRelayRules() {
        let relay = state("allowed", rev: 1, where_: "browser", relay: true)
        XCTAssertEqual(V2Words.label(relay), "Allowed in the browser · from the relay")
        var r = V2Words.foldRelay([relay, state("allowed", rev: 2, where_: "browser")])
        XCTAssertEqual(r.state.flatMap(V2Words.label), "Allowed in the browser", "the owner confirms with a higher rev")
        XCTAssertEqual(r.ignored, 0)
        r = V2Words.foldRelay([state("refused", rev: 2, where_: "orch"), relay])
        XCTAssertEqual(r.state.flatMap(V2Words.label), "Not allowed by orch", "the owner overrides in any order")
        r = V2Words.foldRelay([state("answered", rev: 1, where_: "workspace"), state("answered", rev: 2, where_: "phone", relay: true)])
        XCTAssertEqual(r.state?.where_, "workspace", "the relay never moves an owner-settled item")
        XCTAssertEqual(r.ignored, 1)
        r = V2Words.foldRelay([state("expired", rev: 2, where_: "orch"), state("answered", rev: 2, where_: "browser", relay: true)])
        XCTAssertEqual(r.state.flatMap(V2Words.label), "No longer needed", "same rev: the owner counts after the relay")
        r = V2Words.foldRelay([state("allowed", rev: 1, where_: "phone", relay: true), state("open", rev: 2, where_: "workspace"),
                               state("started", rev: 3, where_: "workspace")])
        XCTAssertEqual(r.state?.value, "started"); XCTAssertEqual(r.ignored, 1, "never back to open")
        XCTAssertTrue(V2Words.foldRelay([relay, state("finished", rev: 3, where_: "workspace")]).gap)
    }

    /// The contract's own cases (`vectors/message-standard-fanout-v1.json` `fold`, ORCH-2828). They land with the
    /// contract PR; until then this test says so and the inline cases above carry the rules.
    func testFoldVectorsOfTheContract() throws {
        let root = URL(fileURLWithPath: #filePath).deletingLastPathComponent().deletingLastPathComponent().deletingLastPathComponent()
        guard let data = try? Data(contentsOf: root.appendingPathComponent("contracts/vectors/message-standard-fanout-v1.json")) else {
            throw XCTSkip("contracts/vectors/message-standard-fanout-v1.json is not on this branch yet (ORCH-2828)")
        }
        let all = try XCTUnwrap(JSONSerialization.jsonObject(with: data) as? [String: Any])
        let cases = try XCTUnwrap(all["fold"] as? [[String: Any]])
        XCTAssertFalse(cases.isEmpty)
        for c in cases {
            let name = c["name"] as? String ?? "?"
            let events = (c["events"] as? [[String: Any]] ?? []).map {
                V2ItemState(value: $0["value"] as! String, rev: $0["rev"] as? Int ?? 0, where_: $0["where"] as? String,
                            fromRelay: ($0["relay"] as? [String: Any])?["settled"] as? Bool == true)
            }
            let want = try XCTUnwrap(c["result"] as? [String: Any])
            let got = V2Words.foldRelay(events)
            if want["gap"] as? Bool == true { XCTAssertTrue(got.gap, name); continue }
            XCTAssertFalse(got.gap, name)
            XCTAssertEqual(got.state?.value, want["value"] as? String, name)
            XCTAssertEqual(got.state?.fromRelay, want["from_relay"] as? Bool, name)
            if let l = want["label"] as? String { XCTAssertEqual(got.state.flatMap(V2Words.label), l, name) }
            if let w = want["where"] as? String { XCTAssertEqual(got.state?.where_, w, name) }
            if let i = want["ignored"] as? Int { XCTAssertEqual(got.ignored, i, name) }
        }
    }

    // MARK: what the fold takes from the feed

    private func msg(_ o: [String: JSONValue]) -> V2Message {
        var b: [String: JSONValue] = ["schema": .string(V2.schema), "created_at": .string("2026-12-03T09:00:00Z")]
        for (k, v) in o { b[k] = v }
        return V2Message(PhoneItem(message: .object(b)))!
    }

    func testRequestsAndNotesOnlyFromWhatWentToThePerson() {
        var f = V2Fold()
        let req = MockV2.request().message
        f.apply(V2Message(PhoneItem(message: req))!)
        XCTAssertNotNil(f.requests[MockV2.requestId])
        // the same request to `phones` reaches the phone as a v1 question too: never shown twice
        guard case .object(var toPhones) = req else { return XCTFail() }
        toPhones["id"] = .string("m_toephones000001"); toPhones["to"] = .string("phones")
        f.apply(V2Message(PhoneItem(message: .object(toPhones)))!)
        XCTAssertNil(f.requests["m_toephones000001"])
        f.apply(msg(["id": .string("m_note000000000001"), "from": .string(MockRelay.pilatus), "to": .string("person"),
                     "kind": .string("message"), "subtype": .string("update"), "summary": .string("Backups checked")]))
        XCTAssertEqual(f.notes["m_note000000000001"]?.summary, "Backups checked")
        f.apply(msg(["id": .string("m_answer0000000001"), "from": .string("ph_browser0001"), "to": .string(MockRelay.pilatus),
                     "kind": .string("message"), "subtype": .string("answer"), "summary": .string("Start work")]))
        XCTAssertNil(f.notes["m_answer0000000001"], "a device's answer is no note")
    }

    func testAnsweredElsewhereAndTheOwnersWord() {
        var f = V2Fold()
        f.apply(V2Message(MockV2.request())!)
        let browser = MockV2.item(of: MockV2.requestId, from: MockRelay.pilatus, value: "answered", rev: 1, where_: "browser", by: "human:ph_b", relay: true)
        f.apply(V2Message(browser)!)
        var card = f.requests[MockV2.requestId]!
        XCTAssertFalse(card.isOpen)
        XCTAssertEqual(V2Words.label(card), "Answered in the browser · from the relay")
        f.apply(V2Message(MockV2.item(of: MockV2.requestId, from: MockRelay.pilatus, value: "answered", rev: 2, where_: "browser", by: nil))!)
        card = f.requests[MockV2.requestId]!
        XCTAssertEqual(V2Words.label(card), "Answered in the browser")
        // a forged state from another workspace changes nothing
        f.apply(V2Message(MockV2.item(of: MockV2.requestId, from: MockRelay.reports, value: "expired", rev: 9, where_: "orch", by: nil))!)
        XCTAssertEqual(f.requests[MockV2.requestId]?.state?.value, "answered")
        // a state before its item is kept for it
        var g = V2Fold()
        g.apply(V2Message(MockV2.item(of: MockV2.requestId, from: MockRelay.reports, value: "expired", rev: 7, where_: "orch", by: nil))!)
        g.apply(V2Message(MockV2.item(of: MockV2.requestId, from: MockRelay.pilatus, value: "answered", rev: 1, where_: "workspace", by: nil))!)
        g.apply(V2Message(MockV2.request())!)
        XCTAssertEqual(V2Words.label(g.requests[MockV2.requestId]!), "Answered in the workspace", "only the owner's early state counts")
        var h = V2Fold()
        h.apply(V2Message(MockV2.item(of: MockV2.requestId, from: MockRelay.reports, value: "expired", rev: 7, where_: "orch", by: nil))!)
        h.apply(V2Message(MockV2.request())!)
        XCTAssertTrue(h.requests[MockV2.requestId]!.isOpen, "another workspace's early state is dropped")
    }

    func testANoteNamingAnotherWorkspacesTicketStaysInItsSendersGeneral() {
        let known: Set<String> = [MockRelay.pilatus, MockRelay.reports]
        let own: JSONValue = .object(["id": .string("t_7k3f9q"), "owner": .string(MockRelay.pilatus)])
        let n = msg(["id": .string("m_note000000000002"), "from": .string(MockRelay.reports), "to": .string("person"),
                     "ticket": own, "kind": .string("message"), "subtype": .string("update"), "summary": .string("Hi")])
        XCTAssertEqual(V2Place.conversation(n, workspaces: known), .general(workspace: MockRelay.reports))
        let mine = msg(["id": .string("m_note000000000003"), "from": .string(MockRelay.pilatus), "to": .string("person"),
                        "chat": .string(V2.chatId(workspace: MockRelay.pilatus, ticket: "t_7k3f9q")),
                        "ticket": own, "kind": .string("message"), "subtype": .string("update"), "summary": .string("Hi")])
        XCTAssertEqual(V2Place.conversation(mine, workspaces: known), .topic(workspace: MockRelay.pilatus, ticket: "t_7k3f9q"))
    }

    private func generalNote(_ id: String, seq: JSONValue? = nil) -> V2Message {
        var fields: [String: JSONValue] = [
            "id": .string(id), "from": .string(MockRelay.pilatus), "to": .string("person"),
            "chat": .string(V2.generalChat(MockRelay.pilatus)), "kind": .string("message"),
            "subtype": .string("note"), "summary": .string("Backups checked"),
        ]
        fields["seq"] = seq
        return msg(fields)
    }

    /// ORCH-3999 (owner 11 Dec): "Got it" and "Working on it" from the feed are ticks under the person's text and the
    /// "is working…" line, never a bubble; a real note still shows.
    func testFeedReceiptsAreTicksNotBubbles() {
        let ws = MockRelay.pilatus, id = ConversationID.general(workspace: ws)
        let mine = PhoneMessage(message: TextMessage(id: "m_phonetext000001", from: "ph_1", to: ws, type: "text", createdAt: "2026-12-03T08:59:00Z",
                                                     ticket: nil, body: TextBody(text: "any update?", general: true)),
                                workspaceName: "Pilatus", deliveredAt: "2026-12-03T08:59:01Z")
        func receipt(_ mid: String, _ sub: String, kind: String?, text: String) -> V2Message {
            var f: [String: JSONValue] = ["id": .string(mid), "from": .string(ws), "to": .string("person"), "kind": .string("message"),
                                          "subtype": .string(sub), "summary": .string(text), "reply_to": .string("m_phonetext000001")]
            if let kind { f["body"] = .object(["update": .object(["kind": .string(kind)])]) }
            return msg(f)
        }
        let notes = [receipt("m_gotit0000000001", "update", kind: "ack", text: "Got it"),
                     receipt("m_working00000001", "update", kind: "working", text: "Working on it"),
                     receipt("m_receipt00000001", "receipt", kind: nil, text: "Got it"),
                     generalNote("m_general00000001", seq: .int(1))]
        XCTAssertTrue(notes[0].isQuietUpdate && notes[1].isQuietUpdate && notes[2].isQuietUpdate)
        XCTAssertFalse(notes[3].isQuietUpdate, "a real note is no receipt")
        let items = ConversationBuilder.items(id, ConversationInputs(messages: [mine], notes: notes))
        XCTAssertEqual(items.map(\.id), ["m_phonetext000001", "m_general00000001"])
        XCTAssertFalse(items.contains { $0.text == "Got it" || $0.text == "Working on it" })
        XCTAssertEqual(items.first?.receipt?.ticks, 2, "the workspace has it: two ticks")
        // without any receipt: the relay has it (one tick) until the workspace takes it
        var sent = mine; sent.deliveredAt = nil
        XCTAssertEqual(ConversationBuilder.items(id, ConversationInputs(messages: [sent])).first?.receipt, .sent)
        XCTAssertEqual(ConversationBuilder.items(id, ConversationInputs(messages: [sent], notes: [notes[0]])).first?.receipt?.ticks, 2,
                       "a feed receipt alone says the workspace has it")
    }

    /// ORCH-3999 (owner 11 Dec): "Yes, draft them" did nothing visible. The tapped answer shows at once: a clock while it
    /// goes, one tick when the relay has it, two when the workspace said its word, Not sent when it did not go.
    func testRequestAnswerTicks() {
        func r(pending: Bool = false, accepted: Bool = false, failed: Bool = false, _ s: V2ItemState? = nil) -> Receipt? {
            RequestAnswerRules.receipt(pending: pending, accepted: accepted, failed: failed, state: s)
        }
        XCTAssertNil(r(), "nothing tapped")
        XCTAssertEqual(r(pending: true), .queued)
        XCTAssertEqual(r(pending: true, accepted: true), .sent)
        XCTAssertEqual(r(pending: true, accepted: true, V2ItemState(value: "answered", rev: 1, fromRelay: true)), .sent, "settled by the relay")
        XCTAssertEqual(r(pending: true, accepted: true, V2ItemState(value: "answered", rev: 2)), .delivered, "the workspace has it")
        XCTAssertEqual(r(pending: true, V2ItemState(value: "started", rev: 3)), .delivered)
        XCTAssertEqual(r(pending: true, V2ItemState(value: "read", rev: 1)), .queued, "read is no answer yet")
        XCTAssertEqual(r(failed: true), .failed(NotSentNote.generic))
        XCTAssertNil(r(pending: true, V2ItemState(value: "expired", rev: 2)), "the card's own words say it")
        XCTAssertNil(r(accepted: true, V2ItemState(value: "answered", rev: 2, where_: "workspace", reason: "The answer that counts: Blue")),
                     "ORCH-5371: the computer's answer counts, not the one tapped here")
        // the relay settles the card at once and the fold clears the pending choice: the taken answer stays in sight
        XCTAssertEqual(RequestAnswerRules.chosen(pending: nil, accepted: "start", failed: nil, isOpen: false), "start")
        XCTAssertEqual(RequestAnswerRules.chosen(pending: "wait", accepted: nil, failed: nil, isOpen: true), "wait")
        XCTAssertEqual(RequestAnswerRules.chosen(pending: nil, accepted: nil, failed: "wait", isOpen: true), "wait")
        XCTAssertNil(RequestAnswerRules.chosen(pending: nil, accepted: nil, failed: "wait", isOpen: false), "answered elsewhere")
        XCTAssertNil(RequestAnswerRules.chosen(pending: nil, accepted: nil, failed: nil, isOpen: false))
    }

    func testGeneralNotesNeedAHostSequenceToCountAsUnread() {
        let id = ConversationID.general(workspace: MockRelay.pilatus)
        let notes = [generalNote("m_general00000001", seq: .int(7)), generalNote("m_general00000002"),
                     generalNote("m_general00000003", seq: .int(0)), generalNote("m_general00000004", seq: .double(1.5))]
        let items = ConversationBuilder.items(id, ConversationInputs(notes: notes))
        XCTAssertEqual(items.count, 4, "old and unnumbered notes remain visible")
        XCTAssertEqual(ReadState().unread(ReadState.key(id), in: items), 1)
        var read = ReadState()
        read.markSequenceRead(ReadState.key(id), upTo: 6)
        read.markRead(ReadState.key(id), upTo: notes[0].createdAt)
        XCTAssertEqual(read.unread(ReadState.key(id), in: items), 1, "same timestamp does not read a later sequence")
        read.markSequenceRead(ReadState.key(id), upTo: 7)
        XCTAssertEqual(read.unread(ReadState.key(id), in: items), 0)
        read.markSequenceRead(ReadState.key(id), upTo: 3)
        XCTAssertEqual(read.sequenceRead(ReadState.key(id)), 7)
        XCTAssertEqual(notes[0].seq, 7)
        XCTAssertNil(generalNote("m_general00000005", seq: .int(9_007_199_254_740_992)).seq)
    }

    @MainActor
    func testGeneralNoteSendsItsHostSequenceAsASignedReadMark() async throws {
        let (m, mock) = try await paired(feed: true)
        let note = generalNote("m_general00000001", seq: .int(7))
        await mock.seedV2([PhoneItem(message: note.raw)])
        await m.refresh()
        let id = ConversationID.general(workspace: MockRelay.pilatus)
        XCTAssertGreaterThan(m.unread(id), 0)
        m.markRead(id, atBottom: false)
        let before = await mock.feedSent
        XCTAssertTrue(before.isEmpty, "scrolling above the bottom sends no read mark")
        m.markRead(id)
        for _ in 0..<100 {
            if await mock.feedSent.contains(where: { $0["subtype"]?.string == "read" }) { break }
            try await Task.sleep(for: .milliseconds(10))
        }
        let sent = await mock.feedSent
        let mark = try XCTUnwrap(sent.first { $0["subtype"]?.string == "read" })
        XCTAssertEqual(mark["chat"]?.string, V2.generalChat(MockRelay.pilatus))
        XCTAssertEqual(mark["state"]?["read_up_to"]?.int, 7, "host sequence, not the number of loaded notes")
        XCTAssertNil(mark["ticket"])
        XCTAssertNotNil(mark["envelope"])
        XCTAssertEqual(m.unread(id), 0)
        await m.refresh()
        XCTAssertEqual(m.v2.reads[V2.generalChat(MockRelay.pilatus)]?.upTo, 7, "the relay accepted and echoed the mark")
    }

    func testGeneralReadMarksAreScopedToTheirHostAndOnlyGrow() {
        let ws = MockRelay.pilatus, chat = V2.generalChat(MockRelay.pilatus)
        var f = V2Fold()
        var fields = V2Build.read(workspace: ws, ticket: nil, key: nil, upTo: 7, phone: "ph_browser0001").object!
        fields["via"] = .object(["verified": .bool(true)])
        f.apply(msg(fields))
        XCTAssertEqual(f.reads[chat]?.upTo, 7)
        fields["state"] = .object(["read_up_to": .int(3)])
        f.apply(msg(fields))
        XCTAssertEqual(f.reads[chat]?.upTo, 7)
        fields["to"] = .string(MockRelay.reports)
        fields["state"] = .object(["read_up_to": .int(9)])
        f.apply(msg(fields))
        XCTAssertEqual(f.reads[chat]?.upTo, 7)
        fields["to"] = .string(ws); fields["via"] = nil
        f.apply(msg(fields))
        XCTAssertEqual(f.reads[chat]?.upTo, 7, "an unverified device cannot mark General read")
    }

    func testReadMarkOfAnotherDeviceOfThePerson() {
        let ws = MockRelay.pilatus, t = "t_7k3f9q", chat = V2.chatId(workspace: ws, ticket: t)
        let ticket: JSONValue = .object(["id": .string(t), "owner": .string(ws)])
        var f = V2Fold()
        let verified: JSONValue = .object(["by": .string("browser"), "person": .string("human:ph_b"), "verified": .bool(true)])
        f.apply(msg(["id": .string("m_read000000000001"), "from": .string("ph_browser0001"), "to": .string(ws), "chat": .string(chat),
                     "ticket": ticket, "kind": .string("state"), "subtype": .string("read"), "via": verified,
                     "state": .object(["reader": .string("human:ph_browser0001"), "read_up_to": .int(4), "at": .string("2026-12-03T09:00:00Z")])]))
        XCTAssertEqual(f.reads[chat]?.upTo, 4, "the browser of the same person read 4 lines")
        // a device mark to another workspace than the ticket's, or without the relay's verified line, counts for nothing
        f.apply(msg(["id": .string("m_read000000000002"), "from": .string("ph_browser0001"), "to": .string(MockRelay.reports), "chat": .string(chat),
                     "ticket": ticket, "kind": .string("state"), "subtype": .string("read"), "via": verified,
                     "state": .object(["read_up_to": .int(9), "at": .string("2026-12-03T09:00:00Z")])]))
        f.apply(msg(["id": .string("m_read000000000003"), "from": .string("ph_browser0001"), "to": .string(ws), "chat": .string(chat),
                     "ticket": ticket, "kind": .string("state"), "subtype": .string("read"),
                     "state": .object(["read_up_to": .int(9), "at": .string("2026-12-03T09:00:00Z")])]))
        XCTAssertEqual(f.reads[chat]?.upTo, 4)
    }

    // MARK: signature and live stream

    func testAReviewRoundSaysAcceptAndAskForChangesAndSendsTheWireWords() {
        // ORCH-4159 (e2e r12 #10): the round showed lowercase "accept" / "changes" with no main button
        let from = MockRelay.pilatus
        let m: JSONValue = .object([
            "schema": .string(V2.schema), "id": .string("m_review0000000001"), "from": .string(from), "to": .string("person"),
            "chat": .string(V2.generalChat(from)), "created_at": .string(V2.now()), "kind": .string("request"),
            "subtype": .string("review"), "summary": .string("Is this done?"),
            "request": .object(["options": .array([
                .object(["id": .string("accept"), "label": .string("accept")]),
                .object(["id": .string("changes"), "label": .string("changes")])]),
                "respondents": .array([.string("human:owner")])])])
        let card = RequestCard(message: V2Message(PhoneItem(message: m, workspaceName: "Pilatus Workspace"))!)
        XCTAssertEqual(card.options.map(\.text), ["Accept", "Ask for changes"])
        XCTAssertEqual(card.options.filter(\.recommended).map(\.label), ["accept"], "Accept is the one main button")
        let msg = V2Build.answer(card, option: card.options[1], phone: "ph_iphone0001", clientId: "0b7c1f6e-1d2a-4c3b-9a8e-111111111112")
        XCTAssertEqual(msg["answer"]?["label"]?.string, "changes", "the workspace still gets its wire word")
        // ORCH-5666: Ask for changes goes with the person's words, beside the choice
        XCTAssertEqual(card.changesOption?.id, "changes")
        let words = V2Build.answer(card, option: .own("Use the new price."), phone: "ph_iphone0001", clientId: "c1")
        XCTAssertEqual(words["answer"], .object(["option": .string("changes"), "label": .string("changes"),
                                                 "text": .string("Use the new price."), "client_id": .string("c1")]))
        let plain = RequestCard(message: V2Message(MockV2.request())!)
        XCTAssertEqual(plain.options.map(\.text), ["Start work", "Wait"])
        XCTAssertNil(plain.changesOption)
    }

    func testSignedBodySaysExactlyTheMessage() throws {
        let key = Curve25519.Signing.PrivateKey()
        let card = RequestCard(message: V2Message(MockV2.request())!)
        let msg = V2Build.answer(card, option: card.options[0], phone: "ph_iphone0001", clientId: "0b7c1f6e-1d2a-4c3b-9a8e-111111111111")
        let body = try FeedSign.body(msg, key: key)
        guard case .object(var o) = body, let env = o.removeValue(forKey: "envelope") else { return XCTFail("no envelope") }
        XCTAssertEqual(JSONValue.object(o), msg)
        let any = try JSONSerialization.jsonObject(with: Data(env.canonical.utf8))
        let e = try MessageSignature.readEnvelope(any)
        let pub = [UInt8](key.publicKey.rawRepresentation)
        XCTAssertEqual(e.keyId, MessageSignature.keyId(pub))
        XCTAssertTrue(MessageSignature.verifyRaw(pub: pub, data: MessageSignature.signatureInput(purpose: "msg", signed: e.signed), sig: e.sig))
        XCTAssertEqual(try JSONDecoder().decode(JSONValue.self, from: Data(e.signed)), msg, "the signed bytes are the message")
        XCTAssertNoThrow(try MessageSignature.readStrictJSON(e.signed))
        XCTAssertEqual(msg["answer"]?["option"]?.string, "start")
        XCTAssertNil(msg["answer"]?["by"], "the relay sets who answered from the sign-in")
    }

    func testLiveStreamEvents() {
        var p = FeedEvents()
        let item = #"{"cursor":"c7","workspace_name":"Pilatus","message":{"schema":"orch.msg/2","id":"m_1234567890abcdef"}}"#
        var got: [PhoneItem] = []
        for l in [": ping", "id: c7", "event: msg", "data: " + item, "", ": ping", "", "event: other", "data: {}", ""] {
            if let i = p.line(l) { got.append(i) }
        }
        XCTAssertEqual(got.count, 1)
        XCTAssertEqual(got.first?.cursor, "c7")
        XCTAssertEqual(got.first?.message["id"]?.string, "m_1234567890abcdef")
    }

    // MARK: ticket snapshots by revision (ORCH-3535)

    private func ticketSnap(rev: Int, title: String, light: Bool = false) -> V2Message {
        let ws = MockRelay.pilatus, t = "t_rev001"
        var view: [String: JSONValue] = ["title": .string(title), "status": .string("active"), "running": .bool(true)]
        if light { view["light"] = .bool(true) } else {
            view["checklist"] = .array([]); view["done"] = .int(0); view["total"] = .int(0)
            view["history_tail"] = .array([]); view["attachments"] = .array([])
        }
        let m: [String: JSONValue] = ["schema": .string("orch.msg/2"), "id": .string(String(format: "m_rev%013d", rev * 10 + (light ? 1 : 0))),
            "from": .string(ws), "to": .string("person"), "chat": .string(V2.chatId(workspace: ws, ticket: t)),
            "created_at": .string("2026-12-09T09:00:00Z"), "kind": .string("state"), "subtype": .string("ticket"),
            "ticket": .object(["id": .string(t), "owner": .string(ws)]),
            "state": .object(["ticket_view": .object(view), "rev": .int(rev), "at": .string("2026-12-09T09:00:00Z")])]
        return V2Message(PhoneItem(message: .object(m)))!
    }

    func testAnOlderTicketRevisionNeverReplacesANewerOne() {
        var f = V2Fold()
        let key = "\(MockRelay.pilatus)|t_rev001"
        f.apply(ticketSnap(rev: 5, title: "Five"))
        f.apply(ticketSnap(rev: 4, title: "Four"))
        XCTAssertEqual(f.tickets[key]?.ticketView?.title, "Five", "a late older page is old news")
        f.apply(ticketSnap(rev: 3, title: "Three light", light: true))
        XCTAssertEqual(f.tickets[key]?.ticketView?.title, "Five", "an older light view never overlays a newer page")
        f.apply(ticketSnap(rev: 6, title: "Six light", light: true))
        XCTAssertEqual(f.tickets[key]?.ticketView?.title, "Six light")
        f.apply(ticketSnap(rev: 7, title: "Seven"))
        XCTAssertEqual(f.tickets[key]?.ticketView?.title, "Seven")
    }

    // MARK: the app against the mock relay

    @MainActor
    func testAppReadsTheFeedAndSignsEveryWrite() async throws {
        let (m, mock) = try await paired(feed: true)
        await m.refresh()
        XCTAssertEqual(m.feedOn, true)
        XCTAssertNotNil(m.feedCursor)
        let req = try XCTUnwrap(m.v2.requests[MockV2.requestId])
        XCTAssertTrue(req.isOpen)
        XCTAssertTrue(m.conversationItems(.general(workspace: MockRelay.pilatus)).contains { $0.request?.id == MockV2.requestId })
        await m.answerRequest(req, option: req.options[0])
        XCTAssertEqual(V2Words.label(try XCTUnwrap(m.v2.requests[MockV2.requestId])), "Answered on the phone · from the relay")
        await mock.ownerState(of: MockV2.requestId, from: MockRelay.pilatus, value: "answered", where_: "phone")
        await m.refresh()
        XCTAssertEqual(V2Words.label(try XCTUnwrap(m.v2.requests[MockV2.requestId])), "Answered on the phone", "the workspace checked it")

        let card = try XCTUnwrap(m.v2.commands[MockV2.commandId])
        await m.decide(card, choice: "allow_once")
        XCTAssertEqual(V2Words.label(try XCTUnwrap(m.v2.commands[MockV2.commandId])), "Allowed on the phone · from the relay")
        await m.takeBack(try XCTUnwrap(m.v2.grants[MockV2.grantId]))
        let sent = await mock.feedSent
        XCTAssertEqual(sent.map { $0["subtype"]?.string }, ["answer", "decision", "grant"])
        XCTAssertTrue(sent.allSatisfy { $0["envelope"]?["sig"] != nil }, "every write signed with the phone's key")
        let old = await mock.v2Sent
        XCTAssertEqual(old.map { $0["subtype"]?.string }, ["grant"], "only the Take back went on to the workspace by the older path in the mock")
    }

    @MainActor
    func testAnsweredInTheBrowserFirst() async throws {
        let (m, mock) = try await paired(feed: true)
        await m.refresh()
        let req = try XCTUnwrap(m.v2.requests[MockV2.requestId])
        await mock.settledElsewhere(of: MockV2.requestId, from: MockRelay.pilatus, value: "answered", where_: "browser")
        await m.answerRequest(req, option: req.options[1])   // the card was still open on this phone
        XCTAssertEqual(m.announcement, "This was already answered somewhere else.")
        XCTAssertEqual(V2Words.label(try XCTUnwrap(m.v2.requests[MockV2.requestId])), "Answered in the browser · from the relay")
        XCTAssertNil(m.v2Pending[MockV2.requestId])
        await mock.ownerState(of: MockV2.requestId, from: MockRelay.pilatus, value: "answered", where_: "workspace")
        await m.refresh()
        XCTAssertEqual(V2Words.label(try XCTUnwrap(m.v2.requests[MockV2.requestId])), "Answered in the workspace")
    }

    /// ORCH-5612: the relay took the first tap but its reply was lost. The second tap of the same choice sends the very
    /// same message (id, time, grant, client_id), so the relay gives the first result again (§3.1) and the phone says
    /// it is done, never "somewhere else".
    @MainActor
    func testARetryAfterALostReplyIsTheSameMessage() async throws {
        let (m, mock) = try await paired(feed: true)
        await m.refresh()
        func bare(_ body: JSONValue) -> JSONValue { var o = body.object ?? [:]; o["envelope"] = nil; return .object(o) }

        let req = try XCTUnwrap(m.v2.requests[MockV2.requestId])
        await mock.loseNextFeedReply()
        await m.answerRequest(req, option: req.options[0])
        XCTAssertEqual(m.announcement, "No connection. Try again in a moment.")
        XCTAssertEqual(m.v2Failed[MockV2.requestId], req.options[0].id, "Not sent, with Try again")
        await m.answerRequest(req, option: req.options[0])
        XCTAssertEqual(m.announcement, "Answered. \(m.senderName(req.owner)) is told.")
        XCTAssertEqual(V2Words.label(try XCTUnwrap(m.v2.requests[MockV2.requestId])), "Answered on the phone · from the relay")

        let card = try XCTUnwrap(m.v2.commands[MockV2.commandId])
        await mock.loseNextFeedReply()
        await m.decide(card, choice: "always", scope: .workspace)
        XCTAssertEqual(m.announcement, "No connection. Try again in a moment.")
        XCTAssertEqual(m.v2Choices.count, 1, "the message is kept for the retry")
        let saved = try JSONDecoder().decode([String: JSONValue].self, from: try XCTUnwrap(UserDefaults.standard.data(forKey: "v2Choices")))
        XCTAssertEqual(saved, m.v2Choices, "also after a restart")
        await m.decide(card, choice: "always", scope: .workspace)
        XCTAssertEqual(m.announcement, "Allowed. \(m.senderName(card.target)) is told.")
        XCTAssertEqual(V2Words.label(try XCTUnwrap(m.v2.commands[MockV2.commandId])), "Allowed on the phone · from the relay")

        let sent = await mock.feedSent.map(bare)
        XCTAssertEqual(sent.map { $0["subtype"]?.string }, ["answer", "answer", "decision", "decision"])
        XCTAssertEqual(sent[0].canonical, sent[1].canonical, "the answer again, byte for byte")
        XCTAssertEqual(sent[2].canonical, sent[3].canonical, "the decision again, byte for byte")
        XCTAssertNotNil(sent[2]["decision"]?["grant"]?["id"]?.string, "with the same grant")
        XCTAssertTrue(m.v2Choices.isEmpty, "nothing kept once the relay gave its word")
    }

    @MainActor
    func testAnOlderRelayKeepsTheOlderRoutes() async throws {
        let (m, mock) = try await paired(feed: false)
        await mock.setSettingsMsg(V2Caps(versions: [1]))
        await m.refresh()
        XCTAssertEqual(m.feedOn, false, "404 on /v1/feed: the relay has no feed yet")
        XCTAssertNotNil(m.v2.commands[MockV2.commandId], "the cards came from /v1/phone/items")
        let card = try XCTUnwrap(m.v2.commands[MockV2.commandId])
        await m.decide(card, choice: "no")
        let feedSent = await mock.feedSent, old = await mock.v2Sent
        XCTAssertTrue(feedSent.isEmpty)
        XCTAssertEqual(old.map { $0["subtype"]?.string }, ["decision"])
        XCTAssertNil(old.first?["envelope"], "the older route takes the message as before")
        XCTAssertEqual(V2Words.label(try XCTUnwrap(m.v2.commands[MockV2.commandId])), "Not allowed on the phone")
    }

    @MainActor
    func testWithoutAKeyThePhoneReadsButDoesNotAnswer() async throws {
        let (m, mock) = try await paired(feed: true)
        await m.refresh()
        PhoneKey.delete()   // paired before keys
        let req = try XCTUnwrap(m.v2.requests[MockV2.requestId])
        await m.answerRequest(req, option: req.options[0])
        XCTAssertEqual(m.announcement, "Pair this phone again to answer here.")
        let sent = await mock.feedSent
        XCTAssertTrue(sent.isEmpty)
        XCTAssertTrue(m.v2.requests[MockV2.requestId]?.isOpen == true)
    }
}
