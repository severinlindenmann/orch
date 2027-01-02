@testable import OrchMobile
import CryptoKit
import XCTest

/// ORCH-1204: the phone checks what a workspace sends and refuses a changed message; Accept once per workspace.
final class IncomingCheckTests: XCTestCase {
    private let ws = "ws_abcdefghij"
    private let ph = "ph_abcdefghij"
    private let wsKey = Curve25519.Signing.PrivateKey()
    private var raw: [UInt8] { [UInt8](wsKey.publicKey.rawRepresentation) }
    private var keyText: String { MessageSignature.b64urlEncode(raw) }

    /// A text the workspace signed, as the relay hands it to the phone; `relayText` lets the relay change its copy.
    private func message(_ text: String = "Build is green", relayText: String? = nil, key: Curve25519.Signing.PrivateKey? = nil) throws -> TextMessage {
        let d = MessageSigner.Draft(from: ws, to: ph, body: ["text": text], ticket: "t_abc123")
        let e = try MessageSigner.envelope(d, key: key ?? wsKey)
        let outer: [String: Any] = ["id": d.id, "from": ws, "to": ph, "type": "text", "created_at": "2026-11-21T10:00:00Z",
                                    "ticket": "t_abc123", "body": ["text": relayText ?? text], "envelope": e]
        return try JSONCoding.decoder.decode(TextMessage.self, from: JSONSerialization.data(withJSONObject: outer))
    }

    func testAcceptedAndUnchangedIsShown() throws {
        let m = try message()
        XCTAssertNotNil(m.envelope)
        XCTAssertEqual(IncomingCheck.check(m, me: ph, accepted: [ws: [raw]], hints: [ws: raw]), .ok)
    }

    func testTextTheRelayChangedShowsWhatTheWorkspaceSigned() throws {
        let m = try message("Do not deploy", relayText: "Deploy now")
        let (v, shown) = IncomingCheck.shown(m, me: ph, accepted: [ws: [raw]], hints: [:])
        XCTAssertEqual(v, .ok)
        XCTAssertEqual(shown?.body.text, "Do not deploy", "rebuilt from the signed bytes, not the relay's JSON (ORCH-1296)")
        XCTAssertEqual(shown?.ticket, "t_abc123")
    }

    func testChangedSignedBytesAreRefused() throws {
        var m = try message()
        let e = try XCTUnwrap(m.envelope)
        var signed = try XCTUnwrap(MessageSignature.b64urlDecodeStrict(e.signed))
        signed[signed.firstIndex(of: UInt8(ascii: "B"))!] = UInt8(ascii: "G")
        m.envelope = SignedEnvelope(sigV: 1, keyId: e.keyId, signed: MessageSignature.b64urlEncode(signed), sig: e.sig)
        XCTAssertEqual(IncomingCheck.check(m, me: ph, accepted: [ws: [raw]], hints: [ws: raw]), .refused("bad_signature"))
    }

    func testNotAcceptedYetIsHeldAndAForgeryIsRefused() throws {
        let m = try message()
        XCTAssertEqual(IncomingCheck.check(m, me: ph, accepted: [:], hints: [ws: raw]), .held)
        let forged = try message(key: Curve25519.Signing.PrivateKey())
        XCTAssertEqual(IncomingCheck.check(forged, me: ph, accepted: [:], hints: [ws: raw]), .refused("unknown_key"))
        XCTAssertEqual(IncomingCheck.check(forged, me: ph, accepted: [ws: [raw]], hints: [ws: raw]), .refused("unknown_key"))
    }

    func testUnsignedStaysUnsigned() throws {
        var m = try message()
        m.envelope = nil
        XCTAssertEqual(IncomingCheck.check(m, me: ph, accepted: [:], hints: [ws: raw]), .unsigned, "until the hard cut")
        XCTAssertEqual(IncomingCheck.check(m, me: ph, accepted: [ws: [raw]], hints: [:]), .refused("missing_signature"),
                       "an accepted workspace's message without its signature is refused")
    }

    /// ORCH-2517: the phone's own "Accepted workspaces only" switch.
    func testSignedOnlyRefusesEveryUnsignedMessage() throws {
        var m = try message()
        m.envelope = nil
        XCTAssertEqual(IncomingCheck.check(m, me: ph, accepted: [:], hints: [ws: raw], signedOnly: true), .refused("missing_signature"),
                       "also from a workspace that is not accepted yet")
        XCTAssertEqual(IncomingCheck.check(m, me: ph, accepted: [:], hints: [:], signedOnly: true), .refused("missing_signature"),
                       "and from one that lists no key at all")
        let (v, shown) = IncomingCheck.shown(m, me: ph, accepted: [:], hints: [:], signedOnly: true)
        XCTAssertEqual(v, .refused("missing_signature")); XCTAssertNil(shown, "nothing of it is shown")
    }

    func testSignedOnlyChangesNothingForSignedMessages() throws {
        let m = try message()
        XCTAssertEqual(IncomingCheck.check(m, me: ph, accepted: [ws: [raw]], hints: [ws: raw], signedOnly: true), .ok)
        XCTAssertEqual(IncomingCheck.check(m, me: ph, accepted: [:], hints: [ws: raw], signedOnly: true), .held, "still held until Accept")
        let changed = try message("Do not deploy", relayText: "Deploy now")
        XCTAssertEqual(IncomingCheck.shown(changed, me: ph, accepted: [ws: [raw]], hints: [:], signedOnly: true).1?.body.text, "Do not deploy")
        var broken = try message()
        let e = try XCTUnwrap(broken.envelope)
        broken.envelope = SignedEnvelope(sigV: 1, keyId: e.keyId, signed: e.signed, sig: MessageSignature.b64urlEncode([UInt8](repeating: 1, count: 64)))
        XCTAssertEqual(IncomingCheck.check(broken, me: ph, accepted: [ws: [raw]], hints: [ws: raw], signedOnly: true), .refused("bad_signature"))
    }

    func testSignedOnlyRefusesAnUnsignedQuestion() throws {
        let q = QuestionMessage(schema: "orch.msg/1", id: "m_aaaaaaaaaaaaaaaa", from: ws, to: "phones", type: "question",
                                createdAt: "2026-11-26T10:00:00Z", ticket: "t_abc123",
                                body: QuestionBody(questionId: "q1", title: "T", text: "Delete the backups?", options: ["yes", "no"], recommended: nil))
        XCTAssertEqual(IncomingCheck.shown(q, me: ph, accepted: [:], hints: [:]).0, .unsigned)
        let (v, shown) = IncomingCheck.shown(q, me: ph, accepted: [:], hints: [:], signedOnly: true)
        XCTAssertEqual(v, .refused("missing_signature")); XCTAssertNil(shown)
    }

    func testAcceptOnceThenAcceptedAndAChangedKeyAsksAgain() throws {
        let store = TrustStore.memory()
        let w = Workspace(id: ws, name: "W", description: nil, tags: [], online: true, lastSeen: nil, openQuestions: 0,
                          signingKey: WorkspaceKey(alg: "ed25519", publicKey: keyText, keyId: MessageSignature.keyId(raw)))
        XCTAssertEqual(IncomingCheck.senderState(w, accepted: store.accepted()), .notAcceptedYet)
        XCTAssertTrue(store.accept(ws, key: keyText))
        XCTAssertEqual(IncomingCheck.senderState(w, accepted: store.accepted()), .accepted)
        XCTAssertEqual(IncomingCheck.check(try message(), me: ph, accepted: store.accepted(), hints: [:]), .ok)
        var moved = w
        let newRaw = [UInt8](Curve25519.Signing.PrivateKey().publicKey.rawRepresentation)
        moved.signingKey = WorkspaceKey(alg: "ed25519", publicKey: MessageSignature.b64urlEncode(newRaw), keyId: MessageSignature.keyId(newRaw))
        XCTAssertEqual(IncomingCheck.senderState(moved, accepted: store.accepted()), .changed)
        store.withdraw(ws)
        XCTAssertEqual(IncomingCheck.senderState(w, accepted: store.accepted()), .notAcceptedYet)
    }

    func testAWeakKeyIsNeverAccepted() {
        let store = TrustStore.memory()
        XCTAssertFalse(store.accept(ws, key: MessageSignature.b64urlEncode([UInt8](repeating: 0, count: 32))))
        XCTAssertTrue(store.accepted().isEmpty)
    }

    func testTheKeychainStoreKeepsWhatWasAccepted() {
        let store = TrustStore.keychain
        store.clear()
        defer { store.clear() }
        XCTAssertTrue(store.accept(ws, key: keyText))
        XCTAssertEqual(TrustStore.keychain.accepted()[ws], [raw])
    }

    // MARK: live words (ORCH-7021)

    /// Live words as the workspace signed them; the relay's copy around the envelope says something else.
    private func liveWords(_ text: String, n: Int = 5, end: Bool = false, to: String? = nil, by: Curve25519.Signing.PrivateKey? = nil) throws -> JSONValue {
        var live: [String: Any] = ["n": n]
        if end { live["end"] = true }
        var d = MessageSigner.Draft(from: ws, to: to ?? ph, body: ["text": text, "general": true, "live": live])
        d.replyTo = "m_abcdefgh12345678"
        let outer: [String: Any] = ["id": d.id, "from": ws, "to": ph, "type": "text", "reply_to": "m_other", "body": ["text": "the relay's words", "live": ["n": 99]],
                                    "envelope": try MessageSigner.envelope(d, key: by ?? wsKey)]
        return try JSONDecoder().decode(JSONValue.self, from: JSONSerialization.data(withJSONObject: outer))
    }

    func testOnlyLiveWordsTheAcceptedWorkspaceSignedForThisPhone() throws {
        let yes = FeedCheck.Keys(accepted: [ws: [raw]], hints: [:], signedOnly: true)
        let got = try XCTUnwrap(LiveWords.checked(try liveWords("Two are open."), me: ph, keys: yes))
        XCTAssertEqual([got.workspace, got.replyTo, got.text], [ws, "m_abcdefgh12345678", "Two are open."], "from the signed bytes")
        XCTAssertEqual(got.n, 5)
        XCTAssertEqual(LiveWords.checked(try liveWords("-", end: true), me: ph, keys: yes)?.text, "")
        XCTAssertNil(LiveWords.checked(try liveWords("Two", to: "ph_zzzzzzzzzz"), me: ph, keys: yes), "for another phone")
        XCTAssertNil(LiveWords.checked(try liveWords("Two", by: Curve25519.Signing.PrivateKey()), me: ph, keys: yes), "another key")
        let notYet = FeedCheck.Keys(accepted: [:], hints: [ws: raw], signedOnly: true)
        XCTAssertNil(LiveWords.checked(try liveWords("Two"), me: ph, keys: notYet), "not accepted yet")
        var bare = try XCTUnwrap(liveWords("Two").object)
        bare["envelope"] = nil
        XCTAssertNil(LiveWords.checked(.object(bare), me: ph, keys: yes), "the signature was taken off")
    }
}

/// The phone holds a workspace's messages until the person accepts it, then shows them; a changed one never shows.
@MainActor
final class AcceptOnPhoneTests: XCTestCase {
    /// ORCH-6332: the question of a workspace not accepted yet is not on the phone, so a tap on its notification opens
    /// that workspace, where the Accept card is.
    func testQuestionTapBeforeAcceptOpensTheWorkspace() {
        let model = AppModel(useMock: true)
        let ws = "ws_abcdefghij"
        model.testSetWorkspaces([Workspace(id: ws, name: "Dev", description: nil, tags: [], online: true, lastSeen: nil, openQuestions: 1)])
        AppDelegate.model = model
        defer { AppDelegate.model = nil }
        AppDelegate.handleTap(messageId: "m_notonthephone001", workspace: ws)
        XCTAssertEqual(model.path, [.workspace(ws)])
        model.path = []
        AppDelegate.handleTap(messageId: "m_notonthephone001", workspace: "ws_unknown000")
        XCTAssertEqual(model.path, [], "a workspace the phone does not have opens nothing")
    }

    func testHeldUntilAcceptThenShownAndChangedNeverShown() async throws {
        let model = AppModel(useMock: true)
        let wsKey = Curve25519.Signing.PrivateKey()
        let raw = [UInt8](wsKey.publicKey.rawRepresentation)
        let ws = "ws_abcdefghij"
        model.testSetWorkspaces([Workspace(id: ws, name: "Dev", description: nil, tags: [], online: true, lastSeen: nil, openQuestions: 0,
                                           signingKey: WorkspaceKey(alg: "ed25519", publicKey: MessageSignature.b64urlEncode(raw), keyId: MessageSignature.keyId(raw)))])
        func incoming(_ text: String, relayText: String? = nil) throws -> PhoneMessage {
            let d = MessageSigner.Draft(from: ws, to: "phones", body: ["text": text])
            let e = try MessageSigner.envelope(d, key: wsKey)
            let outer: [String: Any] = ["message": ["id": d.id, "from": ws, "to": "phones", "type": "text", "created_at": "2026-11-21T10:00:00Z",
                                                    "body": ["text": relayText ?? text], "envelope": e], "workspace_name": "Dev"]
            return try JSONCoding.decoder.decode(PhoneMessage.self, from: JSONSerialization.data(withJSONObject: outer))
        }
        XCTAssertEqual(model.senderState(ws), .notAcceptedYet)
        XCTAssertEqual(model.fingerprint(of: ws), MessageSignature.fingerprint(raw))
        let good = try incoming("Hello")
        let changed = try incoming("Stop", relayText: "Go")
        var forged = try incoming("Pay now")
        forged = PhoneMessage(message: { var m = forged.message; m.envelope = SignedEnvelope(sigV: 1, keyId: m.envelope!.keyId, signed: m.envelope!.signed,
                                                                                            sig: MessageSignature.b64urlEncode([UInt8](repeating: 1, count: 64))); return m }(),
                              workspaceName: "Dev")
        model.testMerge([good, changed, forged])
        XCTAssertFalse(model.messages.contains { $0.id == good.id }, "held before Accept")
        XCTAssertEqual(model.held[ws]?.map(\.id), [good.id, changed.id])
        XCTAssertEqual(model.notValid[ws], [forged.id])
        XCTAssertFalse(model.acceptWorkspace(ws, shownFingerprint: "0000 0000 0000 0000 0000 0000 0000 0000"),
                       "a fingerprint other than the listed key accepts nothing")
        XCTAssertEqual(model.senderState(ws), .notAcceptedYet)
        XCTAssertTrue(model.acceptWorkspace(ws, shownFingerprint: MessageSignature.fingerprint(raw)))
        XCTAssertEqual(model.senderState(ws), .accepted)
        XCTAssertTrue(model.messages.contains { $0.id == good.id }, "shown after Accept")
        XCTAssertEqual(model.messages.first { $0.id == changed.id }?.message.body.text, "Stop",
                       "the chat shows what the workspace signed, not the relay's changed copy (ORCH-1296)")
        XCTAssertFalse(model.messages.contains { $0.id == forged.id })
        model.testMerge([good])
        XCTAssertNil(model.held[ws], "accepted once: not held again")
        // A message that claims to come from another phone is never shown.
        let other: [String: Any] = ["message": ["id": "m_otherphone000001", "from": "ph_zzzzzzzzzz", "to": ws, "type": "text",
                                                "created_at": "2026-11-21T10:00:00Z", "body": ["text": "hi"]], "workspace_name": "Dev"]
        let fake = try JSONCoding.decoder.decode(PhoneMessage.self, from: JSONSerialization.data(withJSONObject: other))
        model.testMerge([fake])
        XCTAssertFalse(model.messages.contains { $0.id == fake.id })
    }

    /// ORCH-2764: on by default on a real phone; the person's own choice is kept; the demo keeps it off.
    func testSignedOnlyIsOnByDefaultAndAPersonsChoiceIsKept() throws {
        let suite = "accepted-only-default-\(UUID().uuidString)"
        let defaults = try XCTUnwrap(UserDefaults(suiteName: suite))
        defer { defaults.removePersistentDomain(forName: suite) }
        XCTAssertTrue(AppModel.signedOnlyAtStart(defaults, useMock: false), "on until a person turns it off")
        XCTAssertFalse(AppModel.signedOnlyAtStart(defaults, useMock: true), "the demo's sample messages are unsigned")
        defaults.set(false, forKey: AppModel.signedOnlyKey)
        XCTAssertFalse(AppModel.signedOnlyAtStart(defaults, useMock: false), "a person's Off is kept")
        defaults.set(true, forKey: AppModel.signedOnlyKey)
        XCTAssertTrue(AppModel.signedOnlyAtStart(defaults, useMock: true))
    }

    /// ORCH-2517: "Accepted workspaces only" is this phone's own switch: kept on the phone (off in the demo until a person turns it on).
    func testSignedOnlySwitchHidesUnsignedMessagesAndIsKept() async throws {
        let suite = "accepted-only-\(UUID().uuidString)"
        let defaults = try XCTUnwrap(UserDefaults(suiteName: suite))
        defer { defaults.removePersistentDomain(forName: suite) }
        let dir = FileManager.default.temporaryDirectory.appendingPathComponent(suite)
        defer { try? FileManager.default.removeItem(at: dir) }
        defaults.set(true, forKey: AppModel.installedMarkerKey)   // not a fresh install: nothing in the keychain is touched
        func start() -> AppModel {
            AppModel(useMock: true, voiceMode: .scripted, outboxDirectory: dir, speechCache: dir.appendingPathComponent("sp"),
                     systemAudioControls: false, defaults: defaults)
        }
        let model = start()
        XCTAssertFalse(model.signedOnly, "off in the demo until a person turns it on")
        let ws = "ws_abcdefghij"
        model.testSetWorkspaces([Workspace(id: ws, name: "Dev", description: nil, tags: [], online: true, lastSeen: nil, openQuestions: 0)])
        func unsigned(_ id: String) throws -> PhoneMessage {
            let outer: [String: Any] = ["message": ["id": id, "from": ws, "to": "phones", "type": "text", "created_at": "2026-11-21T10:00:00Z",
                                                    "body": ["text": "No signature"]], "workspace_name": "Dev"]
            return try JSONCoding.decoder.decode(PhoneMessage.self, from: JSONSerialization.data(withJSONObject: outer))
        }
        let first = try unsigned("m_unsigned00000001")
        model.testMerge([first])
        XCTAssertTrue(model.messages.contains { $0.id == first.id }, "shown while the switch is off")
        model.setSignedOnly(true)
        XCTAssertTrue(model.signedOnly)
        XCTAssertFalse(model.messages.contains { $0.id == first.id }, "gone at once")
        let second = try unsigned("m_unsigned00000002")
        model.testMerge([first, second])
        XCTAssertFalse(model.messages.contains { $0.message.from == ws }, "never shown while the switch is on")
        XCTAssertEqual(model.needsUpdate[ws], [first.id, second.id], "counted as not shown")
        XCTAssertNil(model.notValid[ws], "held back by the switch only: nothing was changed (ORCH-5621)")
        XCTAssertTrue(defaults.bool(forKey: AppModel.signedOnlyKey))
        let next = start()
        XCTAssertTrue(next.signedOnly, "kept on this phone across a restart")
    }

    /// ORCH-5621: a message only the switch holds back (no envelope, workspace not accepted) is counted apart from a
    /// changed one and its line never says "changed"; turning the switch off empties that count without a restart.
    func testHeldBackBySwitchIsNotCalledChangedAndClearsWhenTheSwitchGoesOff() async throws {
        let suite = "held-back-\(UUID().uuidString)"
        let defaults = try XCTUnwrap(UserDefaults(suiteName: suite))
        defer { defaults.removePersistentDomain(forName: suite) }
        let dir = FileManager.default.temporaryDirectory.appendingPathComponent(suite)
        defer { try? FileManager.default.removeItem(at: dir) }
        defaults.set(true, forKey: AppModel.installedMarkerKey)
        defaults.set(true, forKey: AppModel.signedOnlyKey)
        let model = AppModel(useMock: true, voiceMode: .scripted, outboxDirectory: dir, speechCache: dir.appendingPathComponent("sp"),
                             systemAudioControls: false, defaults: defaults)
        XCTAssertTrue(model.signedOnly)
        let wsKey = Curve25519.Signing.PrivateKey()
        let raw = [UInt8](wsKey.publicKey.rawRepresentation)
        let ws = "ws_abcdefghij"
        model.testSetWorkspaces([Workspace(id: ws, name: "Dev", description: nil, tags: [], online: true, lastSeen: nil, openQuestions: 0,
                                           signingKey: WorkspaceKey(alg: "ed25519", publicKey: MessageSignature.b64urlEncode(raw), keyId: MessageSignature.keyId(raw)))])
        func incoming(_ id: String, envelope: [String: Any]? = nil) throws -> PhoneMessage {
            var message: [String: Any] = ["id": id, "from": ws, "to": "phones", "type": "text", "created_at": "2026-11-21T10:00:00Z",
                                          "body": ["text": "Hello"]]
            if let envelope { message["envelope"] = envelope }
            return try JSONCoding.decoder.decode(PhoneMessage.self, from: JSONSerialization.data(withJSONObject: ["message": message, "workspace_name": "Dev"]))
        }
        let old = try incoming("m_unsigned00000001")
        let d = MessageSigner.Draft(from: ws, to: "phones", body: ["text": "Pay now"])
        var e = try MessageSigner.envelope(d, key: wsKey)
        e["sig"] = MessageSignature.b64urlEncode([UInt8](repeating: 1, count: 64))
        let forged = try incoming(d.id, envelope: e)
        model.testMerge([old, forged])
        XCTAssertFalse(model.messages.contains { $0.message.from == ws }, "neither is shown while the switch is on")
        XCTAssertEqual(model.needsUpdate[ws], [old.id], "held back by the switch only")
        XCTAssertEqual(model.notValid[ws], [forged.id], "a really changed message is still not valid")
        XCTAssertFalse(AcceptWorkspaceCard.needsUpdateLine(1, name: "Dev").contains("changed"))
        XCTAssertFalse(AcceptWorkspaceCard.needsUpdateLine(2, name: "Dev").contains("changed"))
        XCTAssertTrue(AcceptWorkspaceCard.changedLine(1, name: "Dev").contains("changed on the way"))
        XCTAssertTrue(AcceptWorkspaceCard.changedLine(2, name: "Dev").contains("changed on the way"))
        model.setSignedOnly(false)
        XCTAssertNil(model.needsUpdate[ws], "zero at once, without a restart")
        XCTAssertEqual(model.notValid[ws], [forged.id], "the changed one stays counted")
        model.testMerge([old, forged])
        XCTAssertTrue(model.messages.contains { $0.id == old.id }, "shown now that the switch is off")
        XCTAssertNil(model.needsUpdate[ws])
        XCTAssertEqual(model.notValid[ws], [forged.id])
    }
}
