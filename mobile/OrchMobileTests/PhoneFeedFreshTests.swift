@testable import OrchMobile
import CryptoKit
import XCTest

/// ORCH-3183 (owner, 5 Dec: "notifications without messages, opening them goes to no chat, no fresh data for some
/// workspaces"). Since the relay's one feed, a current workspace sends its person `orch.msg/2` items: the push shows
/// the signed summary, a tap opens the chat that shows the item, the workspace's tickets come from its feed snapshots
/// and updates, and a workspace still on the old path is named.
final class PhoneFeedFreshTests: XCTestCase {
    private let ws = "ws_personal01"
    private let wsKey = Curve25519.Signing.PrivateKey()
    private var raw: [UInt8] { [UInt8](wsKey.publicKey.rawRepresentation) }
    private let ticket = "t_3yzx68"

    private func item(_ o: [String: Any], key: Curve25519.Signing.PrivateKey? = nil) throws -> (id: String, env: [String: Any]) {
        let signed = [UInt8](try JSONSerialization.data(withJSONObject: o, options: [.sortedKeys, .withoutEscapingSlashes]))
        let sig = try (key ?? wsKey).signature(for: MessageSignature.signatureInput(purpose: "msg", signed: signed))
        let env: [String: Any] = ["sig_v": 1, "key_id": MessageSignature.keyId(raw), "signed": MessageSignature.b64urlEncode(signed),
                                  "sig": MessageSignature.b64urlEncode([UInt8](sig))]
        return (o["id"] as! String, env)
    }

    private func toPerson(_ kind: String, id: String = "m_abcdefgh01234567", summary: String = "Booked the train for Monday.",
                          at: String = V2.now(), body: [String: Any]? = nil) -> [String: Any] {
        var o: [String: Any] = ["schema": "orch.msg/2", "id": id, "from": ws, "to": "person", "chat": V2.chatId(workspace: ws, ticket: ticket),
                                "created_at": at, "kind": kind, "subtype": kind == "request" ? "question" : "note", "summary": summary,
                                "ticket": ["id": ticket, "key": "PER-8", "owner": ws]]
        if let body { o["body"] = body }
        return o
    }

    private func decide(_ env: [String: Any], id: String, question: Bool = false, accepted: [String: [[UInt8]]]? = nil) -> PushCheck.Shown {
        var info: [AnyHashable: Any] = ["aps": ["alert": ["title": "Personal", "body": "relay words"], "mutable-content": 1],
                                        "workspace": ws, "key": "PER-8", "ticket": ticket, "envelope": env]
        if question { info["message_id"] = id } else { info["type"] = "text"; info["text_id"] = id; info["msg_type"] = "text" }
        return PushCheck.decide(info, title: "Personal", body: "relay words", me: "ph_abcdefghij", accepted: accepted ?? [ws: [raw]],
                                nowMs: Int64(Date().timeIntervalSince1970 * 1000))
    }

    // MARK: the push shows the signed words

    func testAFeedPushShowsTheSignedSummary() throws {
        let note = try item(toPerson("message"))
        XCTAssertEqual(decide(note.env, id: note.id), PushCheck.Shown(title: "Personal", body: "PER-8 · Booked the train for Monday.", verified: true))
        let upd = try item(toPerson("message", body: ["update": ["kind": "result", "title": "Done"]]))
        XCTAssertEqual(decide(upd.env, id: upd.id).body, "PER-8 · Done: Booked the train for Monday.")
        let q = try item(toPerson("request", summary: "Which hotel?"))
        XCTAssertEqual(decide(q.env, id: q.id, question: true).body, "PER-8 · Which hotel?")
    }

    func testAFeedPushThatDoesNotCheckOutShowsOnlyThePlainNotice() throws {
        let plain = PushCheck.Shown(title: "Personal", body: "New message from Personal", verified: false)
        let note = try item(toPerson("message"))
        XCTAssertEqual(decide(note.env, id: note.id, accepted: [:]), plain, "not accepted on this phone")
        XCTAssertEqual(decide(note.env, id: "m_otherother000000"), plain, "the relay filed it under another id")
        XCTAssertEqual(decide(note.env, id: note.id, question: true), plain, "a text pushed as a question")
        let forged = try item(toPerson("message"), key: Curve25519.Signing.PrivateKey())
        XCTAssertEqual(decide(forged.env, id: forged.id), plain, "another key")
        let old = try item(toPerson("message", at: "2026-01-01T00:00:00Z"))
        XCTAssertEqual(decide(old.env, id: old.id), plain, "older than 30 days")
        var toWs = toPerson("message"); toWs["to"] = "ws_otherother"
        let moved = try item(toWs)
        XCTAssertEqual(decide(moved.env, id: moved.id), plain, "not an item to the person")
    }

    // MARK: the workspace's tickets come from its feed

    private func msg(_ o: [String: Any], name: String = "Personal") throws -> V2Message {
        let v = try JSONDecoder().decode(JSONValue.self, from: JSONSerialization.data(withJSONObject: o))
        return try XCTUnwrap(V2Message(PhoneItem(message: v, workspaceName: name)))
    }

    private func snapshot(_ view: [String: Any], id: String, at: String) -> [String: Any] {
        ["schema": "orch.msg/2", "id": id, "from": ws, "to": "person", "chat": V2.chatId(workspace: ws, ticket: ticket),
         "created_at": at, "kind": "state", "subtype": "ticket", "ticket": ["id": ticket, "key": "PER-8", "owner": ws],
         "state": ["ticket_view": view, "rev": 1, "at": at]]
    }

    func testFeedSnapshotsAndUpdatesMakeAFreshTopic() throws {
        var f = V2Fold()
        f.apply(try msg(snapshot(["title": "Travel app", "status": "active", "running": true,
                                  "history_tail": [["id": "h1", "at": "2026-12-05T17:00:00Z", "text": "Plan the trip", "role": "person", "chat": true]]],
                                 id: "m_snap000000000001", at: "2026-12-05T17:00:00Z")))
        var tickets = TicketBuilder.build(updates: f.ticketUpdates, questions: [], answers: [:])
        XCTAssertEqual(tickets.count, 1)
        XCTAssertEqual(tickets.first?.title, "Travel app")
        XCTAssertEqual(tickets.first?.key, "PER-8")
        XCTAssertEqual(tickets.first?.workspaceName, "Personal")
        XCTAssertEqual(tickets.first?.status, .working)
        XCTAssertEqual(tickets.first?.view?.historyTail.map(\.text), ["Plan the trip"])
        var done = toPerson("message", id: "m_result0000000001", summary: "Booked the train.", at: "2026-12-05T17:10:00Z",
                            body: ["update": ["kind": "result", "title": "Done"], "ticket_view": ["status": "review", "light": true]])
        done["subtype"] = "update"
        f.apply(try msg(done))
        tickets = TicketBuilder.build(updates: f.ticketUpdates, questions: [], answers: [:])
        XCTAssertEqual(tickets.first?.status, .review, "the result's page moves the ticket on")
        XCTAssertEqual(tickets.first?.title, "Travel app", "a light page keeps the title")
        XCTAssertEqual(tickets.first?.view?.historyTail.map(\.text), ["Plan the trip"], "and the chat lines")
        XCTAssertEqual(tickets.first?.text, "Booked the train.")
        XCTAssertEqual(tickets.first?.at, "2026-12-05T17:10:00Z")
    }

    func testAFirstNoteMakesAnUnknownTicketAppearAndANoteOnAnotherWorkspacesTicketDoesNot() throws {
        var f = V2Fold()
        f.apply(try msg(toPerson("message", id: "m_note000000000001", summary: "Here is the plan.", at: "2026-12-05T17:00:00Z")))
        XCTAssertEqual(f.ticketUpdates.map(\.ticket), [ticket])
        XCTAssertEqual(f.ticketUpdates.first?.text, "Here is the plan.")
        var foreign = toPerson("message", id: "m_note000000000002", at: "2026-12-05T17:01:00Z")
        foreign["ticket"] = ["id": "t_other1", "owner": "ws_otherother"]
        f.apply(try msg(foreign))
        XCTAssertEqual(f.ticketUpdates.count, 1, "only the ticket's own workspace makes its topic")
    }

    // MARK: a tap opens the chat that shows the item

    @MainActor
    func testATapOnAFeedPushOpensTheChatThatShowsIt() throws {
        let model = AppModel(useMock: true)
        model.testSetWorkspaces([Workspace(id: ws, name: "Personal", description: nil, tags: [], online: true, lastSeen: nil, openQuestions: 0)])
        var f = V2Fold()
        let note = toPerson("message", id: "m_note000000000001")
        var general = toPerson("message", id: "m_note000000000002")
        general["ticket"] = nil; general["chat"] = V2.generalChat(ws)
        let request = toPerson("request", id: "m_req0000000000001", summary: "Which hotel?")
        for o in [note, general, request] { f.apply(try msg(o)) }
        model.setV2(f)
        model.openMessages(workspaceId: ws, ticket: "t_wrong1", textId: "m_note000000000001")
        XCTAssertEqual(model.path, [.workspace(ws), .ticket(workspace: ws, ticket: ticket)])
        model.openMessages(workspaceId: ws, ticket: nil, textId: "m_note000000000002")
        XCTAssertEqual(model.path, [.workspace(ws), .general(ws)])
        model.openQuestion(messageId: "m_req0000000000001")
        XCTAssertEqual(model.path, [.workspace(ws), .ticket(workspace: ws, ticket: ticket)], "a question of the feed opens its chat")
        model.openMessages(workspaceId: ws, ticket: nil, textId: "m_unknown000000001")
        XCTAssertEqual(model.path, [.workspace(ws)], "an item the phone does not have yet: the workspace, as before")
    }

    func testTheTextIdOfAPush() {
        XCTAssertEqual(PushPayload.textId(["type": "text", "text_id": "m_abcdefgh01234567"]), "m_abcdefgh01234567")
        XCTAssertNil(PushPayload.textId(["type": "text", "text_id": "../../x"]))
        XCTAssertNil(PushPayload.textId(["type": "text"]))
    }

    // MARK: an outdated workspace is named

    func testTheRelaysOutdatedFlagIsRead() throws {
        let json = #"{"id":"ws_personal01","name":"Personal","description":"","tags":[],"online":true,"last_seen":null,"open_questions":0,"outdated":true}"#
        let w = try JSONCoding.decoder.decode(Workspace.self, from: Data(json.utf8))
        XCTAssertEqual(w.outdated, true)
        let older = try JSONCoding.decoder.decode(Workspace.self, from: Data(json.replacingOccurrences(of: #","outdated":true"#, with: "").utf8))
        XCTAssertNil(older.outdated, "an older relay does not say")
        XCTAssertTrue(ToolAlertBanner.outdatedText.contains("orch update"))
    }
}
