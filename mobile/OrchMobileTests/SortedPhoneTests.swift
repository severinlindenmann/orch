import XCTest
@testable import OrchMobile

/// "Sorted for you" on the phone (ORCH-3430, contracts/vectors/sorted-phone-v1.json): the line, Move and the card under
/// this phone's General texts; a Move is never a bubble and its request is general with nothing else.
final class SortedPhoneTests: XCTestCase {
    private func vector() throws -> [String: Any] {
        let root = URL(fileURLWithPath: #filePath).deletingLastPathComponent().deletingLastPathComponent().deletingLastPathComponent()
        let data = try Data(contentsOf: root.appendingPathComponent("contracts/vectors/sorted-phone-v1.json"))
        return try XCTUnwrap(JSONSerialization.jsonObject(with: data) as? [String: Any])
    }

    private func line(_ json: Any) throws -> SortedLine {
        try JSONCoding.decoder.decode(SortedLine.self, from: JSONSerialization.data(withJSONObject: json))
    }

    private func text(_ message: [String: Any]) throws -> PhoneMessage {
        let m = try JSONCoding.decoder.decode(TextMessage.self, from: JSONSerialization.data(withJSONObject: message))
        return PhoneMessage(message: m, workspaceName: "Pilatus")
    }

    func testEveryPhoneVector() throws {
        let entries = try XCTUnwrap(vector()["phone"] as? [[String: Any]])
        XCTAssertFalse(entries.isEmpty)
        for e in entries {
            let name = e["name"] as? String ?? "?"
            let s = try line(XCTUnwrap(e["sorted"]))
            XCTAssertEqual(SortedRules.line(s), e["line"] as? String, name)
            XCTAssertEqual(s.bestGuess ?? false, e["best_guess"] as? Bool, name)
            XCTAssertEqual(SortedRules.showsMove(s), e["move"] as? Bool, name)
            if let card = e["card"] as? [String: Any] {
                let got = try XCTUnwrap(SortedRules.card(s), name)
                XCTAssertEqual(got.note, card["note"] as? String, name)
                XCTAssertEqual(got.options.map(SortedRules.name), card["options"] as? [String], name)
            } else {
                XCTAssertNil(SortedRules.card(s), name)
            }
        }
    }

    /// Every valid note and move decodes, is never a bubble, and survives the local copy (encode, decode).
    func testValidMessagesAreSilentAndRoundTrip() throws {
        let entries = try XCTUnwrap(vector()["valid"] as? [[String: Any]])
        for e in entries {
            let pm = try text(XCTUnwrap(e["message"] as? [String: Any]))
            let b = pm.message.body
            XCTAssertTrue(b.isSilentResult, e["name"] as? String ?? "")
            XCTAssertTrue(b.sorted != nil || b.move != nil, e["name"] as? String ?? "")
            let encoder = JSONEncoder(); encoder.keyEncodingStrategy = .convertToSnakeCase
            let back = try JSONCoding.decoder.decode(TextBody.self, from: encoder.encode(b))   // the local copy
            XCTAssertEqual(back.sorted, b.sorted); XCTAssertEqual(back.move, b.move); XCTAssertTrue(back.isSilentResult)
        }
    }

    /// The newest line about a phone text lands on that text's bubble in General; the note itself is no bubble.
    func testTheNewestLineIsOnTheBubble() throws {
        let v = try vector()
        let valid = try XCTUnwrap(v["valid"] as? [[String: Any]])
        func msg(_ name: String) throws -> [String: Any] { try XCTUnwrap(valid.first { $0["name"] as? String == name }?["message"] as? [String: Any]) }
        var older = try msg("on-a-ticket"); older["created_at"] = "2026-12-09T10:00:00Z"
        var newer = try msg("kept-in-chat"); newer["created_at"] = "2026-12-09T10:05:00Z"
        let own: [String: Any] = ["schema": "orch.msg/1", "id": "m_so00000000000001", "from": "ph_iphone0001", "to": "ws_pilatus001",
                                  "type": "text", "created_at": "2026-12-09T09:59:00Z", "body": ["text": "Book the Linde", "general": true]]
        var d = ConversationInputs()
        d.messages = [try text(own), try text(newer), try text(older)]
        let items = ConversationBuilder.items(.general(workspace: "ws_pilatus001"), d)
        XCTAssertEqual(items.count, 1)
        XCTAssertEqual(items.first?.sorted?.where.kind, "chat")
        XCTAssertEqual(items.first?.sortedAt, "2026-12-09T10:05:00Z")
    }

    func testMoveRequestIsGeneralWithNothingElse() throws {
        var r = SendRequest(to: "ws_pilatus001", clientId: "3f2b8c1e-4a5d-4e6f-8a9b-0c1d2e3f4a5b", general: true)
        r.move = ItemMove(item: "m_so00000000000001", to: "t_9m2x4b")
        XCTAssertNoThrow(try r.validate())
        let json = try XCTUnwrap(JSONSerialization.jsonObject(with: JSONCoding.encoder.encode(r)) as? [String: Any])
        XCTAssertEqual(json["move"] as? [String: String], ["item": "m_so00000000000001", "to": "t_9m2x4b"])
        XCTAssertNil(json["text"])
        var withText = r; withText.text = "hi"
        XCTAssertThrowsError(try withText.validate())
        var notGeneral = r; notGeneral.general = nil
        XCTAssertThrowsError(try notGeneral.validate())
        var badTarget = r; badTarget.move = ItemMove(item: "m_so00000000000001", to: "General")
        XCTAssertThrowsError(try badTarget.validate())
        XCTAssertTrue(MessageSigner.sendBodyKeys.contains("move"))   // the envelope covers the move, as the relay stores it
    }

    func testMoveTargetsPutOrchsOptionsFirstAndNeverWhereItIs() throws {
        let s = try line(["where": ["kind": "ticket", "ticket": "t_7k3f9q", "key": "DM1-12", "title": "Quarterly numbers"],
                          "options": [["kind": "ticket", "ticket": "t_9m2x4b", "key": "DM1-14", "title": "Website launch"]]])
        let topics: [(ticket: String, key: String?, title: String)] = [("t_7k3f9q", "DM1-12", "Quarterly numbers"), ("t_4p8r2s", nil, "Offsite planning"),
                                                                       ("t_9m2x4b", "DM1-14", "Website launch")]
        XCTAssertEqual(SortedRules.moveTargets(s, topics: topics).map(\.ticket), ["t_9m2x4b", "t_4p8r2s"])
        XCTAssertEqual(SortedRules.moveTargets(s, topics: topics, query: "offs").map(\.ticket), ["t_4p8r2s"])
        XCTAssertEqual(SortedRules.moveTargets(s, topics: topics, query: "quarterly"), [])
        XCTAssertEqual(SortedRules.movedText(to: "chat", label: "Keep in General chat"), "Kept in General chat")
        XCTAssertEqual(SortedRules.movedText(to: "t_9m2x4b", label: "Website launch"), "Moved to Website launch")
    }
}
