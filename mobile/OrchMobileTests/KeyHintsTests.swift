import XCTest
@testable import OrchMobile

/// Replays contracts/vectors/key-hints-v1.json (ORCH-3550) against KeyHints.swift. The workspace side checks that every
/// value found here is also hidden by its scanner (workspace/tests/test_key_hints_vectors.py).
final class KeyHintsTests: XCTestCase {
    private var vector: [String: Any] {
        let url = Bundle(for: BundleToken.self).url(forResource: "key-hints-v1", withExtension: "json")!
        return try! JSONSerialization.jsonObject(with: Data(contentsOf: url)) as! [String: Any]
    }
    private func value(_ v: [String: Any]) -> String {
        (v["prefix"] as! String) + String(repeating: v["fill"] as! String, count: v["n"] as! Int)
    }

    func testCases() {
        for c in vector["cases"] as! [[String: Any]] {
            let name = c["name"] as! String
            let v = value(c["value"] as! [String: Any])
            var text = (c["text"] as! String).replacingOccurrences(of: "{V}", with: v)
            var values = [v]
            if let other = c["other"] as? [String: Any] {
                let w = value(other)
                text = text.replacingOccurrences(of: "{W}", with: w)
                values.append(w)
            }
            switch c["want"] as! String {
            case "one":
                XCTAssertEqual(KeyHints.find(text), .one(value: v, name: c["suggest"] as! String), name)
                let kept = KeyHints.keeping(v, as: "shop-key", in: text)
                XCTAssertFalse(kept.contains(v), name)
                XCTAssertTrue(kept.contains("[key shop-key]"), name)
            default:
                guard case .removeOnly(let found) = KeyHints.find(text) else { return XCTFail(name) }
                XCTAssertEqual(Set(found), Set(values), name)
            }
            let removed = KeyHints.removing(values, from: text)
            XCTAssertTrue(values.allSatisfy { !removed.contains($0) }, name)
            XCTAssertEqual(KeyHints.find(removed), .none, name)
        }
    }

    func testMisses() {
        for text in vector["misses"] as! [String] {
            XCTAssertEqual(KeyHints.find(text), .none, text)
        }
    }

    func testComposerAsksBeforeSend() {
        let token = "ghp_" + String(repeating: "Zq9x", count: 9)
        let ask = ComposerRules.keyAsk("use \(token)", target: .topic(workspace: "ws_a", ticket: "t_1"), answering: false)
        XCTAssertEqual(ask?.found, .one(value: token, name: "github-token"))
        XCTAssertEqual(ask?.canKeep, false)   // until the workspace says it keeps keys: Remove only
        XCTAssertEqual(ask?.forTicket, true)
        XCTAssertNil(ComposerRules.keyAsk("use \(token)", target: .general(workspace: "ws_a"), answering: true))
        XCTAssertNil(ComposerRules.keyAsk("nothing secret here", target: .general(workspace: "ws_a"), answering: false))
        XCTAssertEqual(ComposerRules.keyAsk(token, target: .general(workspace: "ws_a"), answering: false)?.forTicket, false)
    }

    func testKeepIsOfferedOnlyWhenTheWorkspaceKeepsKeys() {
        let token = "ghp_" + String(repeating: "Zq9x", count: 9)
        XCTAssertEqual(ComposerRules.keyAsk(token, target: .general(workspace: "ws_a"), answering: false, workspaceKeepsKeys: true)?.canKeep, true)
        let snap = try? JSONCoding.decoder.decode(TicketSnapshot.self, from: Data(#"{"title":"T","keeps_keys":true}"#.utf8))
        XCTAssertEqual(snap?.keepsKeys, true)
        let old = try? JSONCoding.decoder.decode(TicketSnapshot.self, from: Data(#"{"title":"T"}"#.utf8))
        XCTAssertNil(old?.keepsKeys)
    }

    func testTheOutboxNeverSavesAKeptValue() throws {
        let item = OutboxItem(clientId: "c1", phone: "ph_a", kind: .send, workspace: "ws_a", createdAt: "2026-12-17T10:00:00Z", text: "[key shop-key]", keyName: "shop-key")
        let saved = String(decoding: try JSONEncoder().encode(item), as: UTF8.self)
        XCTAssertTrue(saved.contains("shop-key"))
        KeyCarry.shared.put("c1", KeptKey(name: "shop-key", value: "value-of-the-key"))
        XCTAssertFalse(saved.contains("value-of-the-key"))
        XCTAssertEqual(KeyCarry.shared.get("c1")?.value, "value-of-the-key")
        KeyCarry.shared.drop("c1")
        XCTAssertNil(KeyCarry.shared.get("c1"))
    }

    func testNames() {
        XCTAssertTrue(KeyHints.nameOK("shop-api-key"))
        XCTAssertFalse(KeyHints.nameOK("Shop key"))
        XCTAssertFalse(KeyHints.nameOK("1key"))
        XCTAssertFalse(KeyHints.nameOK(String(repeating: "a", count: 25)))
        XCTAssertEqual(KeyHints.cleanName("Shop API key!"), "shop-api-key")
        XCTAssertEqual(KeyHints.cleanName("  my  key "), "my-key")
    }
}
