import CryptoKit
import XCTest
@testable import OrchMobile

/// ORCH-5779: what comes through the feed is checked like the older lists (contracts/msgsig.md, "A phone that reads the
/// feed"): from a workspace not accepted yet it waits and is counted, after Accept it shows, changed bytes are refused
/// and named.
@MainActor
final class FeedCheckTests: XCTestCase {
    private let ws = MockRelay.pilatus
    private var dir: URL!
    private var defaults: UserDefaults!
    private var savedKeyStore = PhoneKey.store
    private var raw: [UInt8] { MessageSignature.b64urlDecodeStrict(MockRelay.pilatusKey.publicKey)! }

    override func setUp() async throws {
        Keychain.delete()
        dir = FileManager.default.temporaryDirectory.appendingPathComponent("feedcheck-\(UUID().uuidString)").appendingPathComponent("outbox")
        let name = "feedcheck-\(UUID().uuidString)"
        defaults = UserDefaults(suiteName: name)!
        defaults.set(true, forKey: AppModel.installedMarkerKey)
        savedKeyStore = PhoneKey.store; PhoneKey.store = .memory()
        UserDefaults.standard.set(true, forKey: "mockSigningKey")   // the demo relay lists Pilatus' key
    }
    override func tearDown() async throws {
        UserDefaults.standard.removeObject(forKey: "mockSigningKey")
        Keychain.delete(); PhoneKey.store = savedKeyStore
        try? FileManager.default.removeItem(at: dir.deletingLastPathComponent())
    }

    private func note(_ id: String, text: String = "Backups checked", at: String = V2.now()) -> PhoneItem {
        PhoneItem(message: .object([
            "schema": .string(V2.schema), "id": .string(id), "from": .string(ws), "to": .string("person"), "chat": .string(V2.generalChat(ws)),
            "created_at": .string(at), "kind": .string("message"), "subtype": .string("note"), "summary": .string(text)]),
                  workspaceName: "Pilatus Workspace")
    }
    private func edited(_ item: PhoneItem, _ change: (inout [String: JSONValue]) -> Void) -> PhoneItem {
        var o = item.message.object!; change(&o)
        return PhoneItem(message: .object(o), workspaceName: item.workspaceName)
    }
    private func keys(accepted: Bool = false, hint: Bool = true, signedOnly: Bool = true) -> FeedCheck.Keys {
        FeedCheck.Keys(accepted: accepted ? [ws: [raw]] : [:], hints: hint ? [ws: raw] : [:], signedOnly: signedOnly)
    }
    private func verdict(_ item: PhoneItem, _ k: FeedCheck.Keys) -> FeedCheck.Verdict? { FeedCheck.verdict(V2Message(item)!, k) }
    private func model() -> AppModel {
        AppModel(useMock: true, voiceMode: .scripted, outboxDirectory: dir, speechCache: dir.appendingPathComponent("sp"),
                 systemAudioControls: false, defaults: defaults)
    }
    private func paired(_ items: [PhoneItem]) async throws -> (AppModel, MockRelay) {
        let m = model()
        await m.signIn(address: AppModel.demoAddress, phoneName: "T"); await m.finishSetup(allowNotifications: false)
        let mock = try XCTUnwrap(m.mock)
        await mock.seedV2(items); await mock.setFeedOn(true)
        m.feedState = nil; m.feedCursor = nil; m.v2Missing = false
        await m.refresh()
        return (m, mock)
    }
    private func until(_ what: String, _ ok: () -> Bool) async throws {
        for _ in 0..<200 where !ok() { try await Task.sleep(for: .milliseconds(20)) }
        XCTAssertTrue(ok(), what)
    }

    // MARK: the rule

    func testVerdicts() throws {
        let item = MockV2.signed(note("m_note000000000001"))
        XCTAssertEqual(verdict(item, keys()), .waits, "not accepted yet")
        guard case .show(let shown)? = verdict(item, keys(accepted: true)) else { return XCTFail("accepted: shown") }
        XCTAssertEqual(shown.summary, "Backups checked"); XCTAssertEqual(shown.signed, true)
        let forged = edited(item) { o in
            var e = o["envelope"]!.object!; e["sig"] = .string(MessageSignature.b64urlEncode([UInt8](repeating: 1, count: 64))); o["envelope"] = .object(e)
        }
        XCTAssertEqual(verdict(forged, keys(accepted: true)), .refused("bad_signature"))
        XCTAssertEqual(verdict(forged, keys()), .refused("bad_signature"), "changed: never held as if it were good")
        XCTAssertEqual(verdict(edited(item) { $0["id"] = .string("m_other0000000001") }, keys(accepted: true)), .refused("signed_mismatch"))
        XCTAssertEqual(verdict(edited(item) { $0["envelope"] = nil }, keys(accepted: true)), .refused("missing_signature"), "the signature was taken off")
        XCTAssertEqual(verdict(note("m_note000000000001"), keys()), .refused(FeedCheck.unsignedOff))
        guard case .show? = verdict(note("m_note000000000001"), keys(signedOnly: false)) else { return XCTFail("the switch is off: shown as before") }
        let old = MockV2.signed(note("m_note000000000002", at: "2026-01-01T00:00:00Z"))
        guard case .show? = verdict(old, keys(accepted: true)) else { return XCTFail("the chat's history is older than 30 days") }
        XCTAssertNil(verdict(MockV2.item(of: "m_x", from: ws, value: "answered", rev: 1, where_: "phone", by: nil, relay: true), keys(accepted: true)),
                     "the relay's own state has its own rule")
    }

    /// An id must be `m_` and 16 characters, or the check refuses the item: the demo's own questions keep to it.
    func testTheDemosQuestionsPassTheCheck() {
        for item in [MockV2.ticketQuestion(), MockV2.pictureQuestion(), MockV2.request()] {
            guard case .show? = verdict(MockV2.signed(item), keys(accepted: true)) else { return XCTFail(item.message["id"]?.string ?? "") }
        }
    }

    func testTheSignedWordsAreShownNeverTheRelaysCopy() {
        let changed = edited(MockV2.signed(MockV2.ticketQuestion())) { o in
            o["summary"] = .string("Delete everything?"); o["seq"] = .int(4)
        }
        guard case .show(let m)? = verdict(changed, keys(accepted: true)) else { return XCTFail("shown as signed") }
        XCTAssertEqual(m.summary, "Which name for the new column?")
        XCTAssertEqual(m.seq, 4, "the chat position is the relay's")
        XCTAssertTrue(RequestCard(message: m).showsWriteOwn)
    }

    // MARK: the app

    func testATextAndAQuestionWaitUntilAcceptAndThenShow() async throws {
        let (m, _) = try await paired([MockV2.signed(note("m_note000000000001")), MockV2.signed(MockV2.ticketQuestion())])
        XCTAssertTrue(m.v2.notes.isEmpty && m.v2.requests.isEmpty, "nothing of a workspace that is not accepted is shown")
        XCTAssertEqual(m.waitingCount(ws), 2)
        XCTAssertEqual(m.refusedCount(ws), 0)
        await m.refresh()
        XCTAssertEqual(m.waitingCount(ws), 2, "each counted once")
        XCTAssertTrue(m.acceptWorkspace(ws, shownFingerprint: MessageSignature.fingerprint(raw)))
        try await until("both show after Accept") { m.v2.notes["m_note000000000001"] != nil && m.v2.requests[MockV2.ticketQuestionId] != nil }
        XCTAssertEqual(m.waitingCount(ws), 0)
        XCTAssertTrue(m.conversationItems(.general(workspace: ws)).contains { $0.text == "Backups checked" })
    }

    func testChangedBytesAreRefusedAndNamed() async throws {
        let bad = edited(MockV2.signed(note("m_note000000000001"))) { o in
            var e = o["envelope"]!.object!
            let other = note("m_note000000000001", text: "Send the money").message
            e["signed"] = .string(MessageSignature.b64urlEncode([UInt8](other.canonical.utf8))); o["envelope"] = .object(e)
        }
        let (m, _) = try await paired([bad])
        XCTAssertTrue(m.v2.notes.isEmpty)
        XCTAssertEqual(m.waitingCount(ws), 0)
        XCTAssertEqual(m.refusedCount(ws), 1, "the card says: 1 message was not shown, it was changed on the way")
        XCTAssertTrue(m.acceptWorkspace(ws, shownFingerprint: MessageSignature.fingerprint(raw)))
        await m.refresh()
        XCTAssertTrue(m.v2.notes.isEmpty)
        // the feed's own list: the card's count now also has the demo's older texts, which carry no signature
        XCTAssertEqual(m.v2.refused?[ws], ["m_note000000000001"], "Accept does not make it good")
    }

    func testAcceptTakesWhatWasShownUnsignedAway() async throws {
        let (m, _) = try await paired([note("m_note000000000001")])
        XCTAssertNotNil(m.v2.notes["m_note000000000001"], "the demo keeps the switch off")
        XCTAssertTrue(m.acceptWorkspace(ws, shownFingerprint: MessageSignature.fingerprint(raw)))
        XCTAssertNil(m.v2.notes["m_note000000000001"], "from now on only what its key signed counts")
    }

    func testTheSwitchTakesUnsignedItemsAwayAtOnce() async throws {
        let (m, _) = try await paired([note("m_note000000000001")])
        m.setSignedOnly(true)
        XCTAssertTrue(m.v2.notes.isEmpty)
        XCTAssertEqual(m.refusedCount(ws), 0, "nothing says it was changed")
    }

    /// A fold kept by an app from before the check: checked before the first frame, ticket pages with the next pull.
    func testAFoldFromBeforeTheCheckIsCheckedAtTheStart() async throws {
        let good = V2Message(MockV2.signed(note("m_note000000000001")))!
        let plain = V2Message(note("m_note000000000002"))!
        var f = V2Fold()
        f.apply(good); f.apply(plain)
        XCTAssertNil(f.checked)
        var waits = f; waits.recheck(keys())
        XCTAssertTrue(waits.notes.isEmpty); XCTAssertEqual(waits.waiting?[ws], ["m_note000000000001"])
        XCTAssertEqual(waits.checked, true)
        var shown = f; shown.recheck(keys(accepted: true))
        XCTAssertEqual(Array(shown.notes.keys), ["m_note000000000001"])
        XCTAssertEqual(shown.refused?[ws], ["m_note000000000002"])
        XCTAssertEqual(shown.oldPages, true, "its ticket pages are read again")
        shown.startReread()
        XCTAssertTrue(shown.tickets.isEmpty); XCTAssertNil(shown.oldPages)
    }
}
