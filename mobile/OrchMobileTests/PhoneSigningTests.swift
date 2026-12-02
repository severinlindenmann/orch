@testable import OrchMobile
import CryptoKit
import XCTest

/// ORCH-1204: the phone's own key and what it signs, checked with the same receiver rules a workspace uses.
final class PhoneSigningTests: XCTestCase {
    private var saved: PhoneKey.Store!

    override func setUp() {
        saved = PhoneKey.store
        PhoneKey.store = .memory()
    }

    override func tearDown() { PhoneKey.store = saved }

    private let ws = "ws_abcdefghij"
    private let ph = "ph_abcdefghij"

    func testNoKeyBeforePairingThenOneKeyKept() throws {
        XCTAssertNil(PhoneKey.current())
        XCTAssertNil(PhoneKey.fingerprint())
        let k = try PhoneKey.makeNew()
        XCTAssertEqual(PhoneKey.current()?.rawRepresentation, k.rawRepresentation)
        let fp = try XCTUnwrap(PhoneKey.fingerprint())
        XCTAssertEqual(fp.split(separator: " ").count, 8)
        XCTAssertEqual(fp, MessageSignature.fingerprint([UInt8](k.publicKey.rawRepresentation)))
        XCTAssertEqual(PhoneKey.publicKeyText(k).count, 43)
        XCTAssertTrue(MessageSignature.publicKeyOK([UInt8](k.publicKey.rawRepresentation)))
    }

    func testANewPairingMakesANewKeyAndSignOutDeletesIt() throws {
        let a = try PhoneKey.makeNew()
        let b = try PhoneKey.makeNew()
        XCTAssertNotEqual(a.publicKey.rawRepresentation, b.publicKey.rawRepresentation)
        XCTAssertEqual(PhoneKey.current()?.rawRepresentation, b.rawRepresentation)
        PhoneKey.delete()
        XCTAssertNil(PhoneKey.current())
    }

    func testKeyThatCannotBeSavedIsAnError() {
        PhoneKey.store = PhoneKey.Store(load: { nil }, save: { _ in false }, delete: {})
        XCTAssertThrowsError(try PhoneKey.makeNew()) { XCTAssertEqual($0 as? PhoneKey.Problem, .notSaved) }
    }

    private func draft(_ body: [String: Any] = ["client_id": "c", "text": "Hallo 👋 \"quoted\" / slash"]) -> MessageSigner.Draft {
        MessageSigner.Draft(from: ph, to: ws, body: body, ticket: "t_abc123", replyTo: "m_aaaaaaaaaaaaaaaa")
    }

    func testWhatThePhoneSignsPassesTheWorkspaceCheck() throws {
        let k = try PhoneKey.makeNew()
        let d = draft()
        let env = try MessageSigner.envelope(d)
        let m = try MessageSignature.receiverCheck(env, me: ws, accepted: [ph: [[UInt8](k.publicKey.rawRepresentation)]],
                                                   nowMs: d.createdMs)
        XCTAssertEqual(m["from"]?.string, ph)
        XCTAssertEqual(m["to"]?.string, ws)
        XCTAssertEqual(m["origin"]?.string, "person")
        XCTAssertEqual(m["type"]?.string, "text")
        XCTAssertEqual(m["id"]?.string, d.id)
        XCTAssertEqual(m["body"]?.object?["text"]?.string, "Hallo 👋 \"quoted\" / slash")
        XCTAssertEqual(m["ticket"]?.string, "t_abc123")
    }

    func testAChangedByteIsRefused() throws {
        let k = try PhoneKey.makeNew()
        var env = try MessageSigner.envelope(draft())
        var signed = MessageSignature.b64urlDecodeStrict(env["signed"] as! String)!
        let i = signed.firstIndex(of: UInt8(ascii: "H"))!
        signed[i] = UInt8(ascii: "J")
        env["signed"] = MessageSignature.b64urlEncode(signed)
        let keys = [ph: [[UInt8](k.publicKey.rawRepresentation)]]
        XCTAssertThrowsError(try MessageSignature.receiverCheck(env, me: ws, accepted: keys, nowMs: MessageSigner.nowMs())) {
            XCTAssertEqual(($0 as? MessageSignature.Refused)?.code, "bad_signature")
        }
    }

    func testAnotherKeyOrAMissingSignatureIsRefused() throws {
        _ = try PhoneKey.makeNew()
        var env = try MessageSigner.envelope(draft())
        let other = Curve25519.Signing.PrivateKey()
        let keys = [ph: [[UInt8](other.publicKey.rawRepresentation)]]
        XCTAssertThrowsError(try MessageSignature.receiverCheck(env, me: ws, accepted: keys, nowMs: MessageSigner.nowMs())) {
            XCTAssertEqual(($0 as? MessageSignature.Refused)?.code, "unknown_key")
        }
        env["sig"] = ""
        XCTAssertThrowsError(try MessageSignature.readEnvelope(env)) {
            XCTAssertEqual(($0 as? MessageSignature.Refused)?.code, "missing_signature")
        }
    }

    func testSigningWithoutAKeyIsAnError() {
        XCTAssertThrowsError(try MessageSigner.envelope(draft())) { XCTAssertEqual($0 as? MessageSigner.Problem, .noKey) }
    }

    func testThePhoneNeverSignsToPhonesOrAGroup() throws {
        _ = try PhoneKey.makeNew()
        let d = MessageSigner.Draft(from: ph, to: "phones", body: ["text": "x"])
        XCTAssertThrowsError(try MessageSigner.envelope(d))
    }

    func testFractionsCannotBeSigned() throws {
        _ = try PhoneKey.makeNew()
        XCTAssertThrowsError(try MessageSigner.envelope(draft(["location": ["lat": 47.1, "lon": 8.5]])))
    }

    func testAnswerNamesTheQuestionHash() throws {
        let wsKey = Curve25519.Signing.PrivateKey()
        let q = MessageSigner.Draft(from: ws, to: ph, type: "question", body: ["text": "OK?"])
        let qEnv = try MessageSigner.envelope(q, key: wsKey)
        let sha = try XCTUnwrap(MessageSigner.questionSha256(envelope: qEnv))
        XCTAssertEqual(sha.count, 64)
        let k = try PhoneKey.makeNew()
        let a = MessageSigner.Draft(from: ph, to: ws, type: "answer", body: ["answer": "yes"], replyTo: q.id,
                                    questionId: q.id, questionSha256: sha)
        let m = try MessageSignature.receiverCheck(try MessageSigner.envelope(a), me: ws,
                                                   accepted: [ph: [[UInt8](k.publicKey.rawRepresentation)]],
                                                   nowMs: a.createdMs)
        XCTAssertEqual(m["question_sha256"]?.string, sha)
    }

}

/// ORCH-1204: a send request is signed with exactly the body the relay builds from it.
final class SendSigningTests: XCTestCase {
    private let ws = "ws_abcdefghij"
    private let ph = "ph_abcdefghij"
    private let cid = "0b0c3f5e-6f3a-4d2b-9c41-2f0a8e7d6c5b"

    private func check(_ e: SignedEnvelope, key: Curve25519.Signing.PrivateKey) throws -> [String: MessageSignature.JSON] {
        let env: [String: Any] = ["sig_v": e.sigV, "key_id": e.keyId, "signed": e.signed, "sig": e.sig]
        return try MessageSignature.receiverCheck(env, me: ws, accepted: [ph: [[UInt8](key.publicKey.rawRepresentation)]],
                                                  nowMs: MessageSigner.nowMs())
    }

    func testATextIsSignedWithTheRelaysBody() throws {
        let k = Curve25519.Signing.PrivateKey()
        let r = SendRequest(to: ws, clientId: cid, text: "Bitte prüfen", ticket: "t_abc123", general: nil, replyTo: "m_aaaaaaaaaaaaaaaa")
        let e = try XCTUnwrap(MessageSigner.sign(r, phoneId: ph, key: k) { _ in nil })
        let m = try check(e, key: k)
        XCTAssertEqual(m["body"], .object(["client_id": .string(cid), "text": .string("Bitte prüfen")]))
        XCTAssertEqual(m["ticket"]?.string, "t_abc123")
        XCTAssertEqual(m["reply_to"]?.string, "m_aaaaaaaaaaaaaaaa")
        XCTAssertNil(m["files"])
        // On the wire the envelope sits next to today's fields.
        var wire = r
        wire.envelope = e
        let json = try XCTUnwrap(JSONSerialization.jsonObject(with: JSONCoding.encoder.encode(wire)) as? [String: Any])
        let env = try XCTUnwrap(json["envelope"] as? [String: Any])
        XCTAssertEqual(Set(env.keys), ["sig_v", "key_id", "signed", "sig"])
    }

    /// ORCH-2530: a new topic carries the person's "I review the result" choice; the relay puts it in the body
    /// it stores (only with no ticket and not General), so the signed body must say the same or the send is refused.
    func testANewTopicIsSignedWithItsReviewChoiceAsTheRelayBuildsIt() throws {
        let k = Curve25519.Signing.PrivateKey()
        let topic = SendRequest(to: ws, clientId: cid, text: "Get the plant list", humanReview: true)
        var m = try check(try XCTUnwrap(MessageSigner.sign(topic, phoneId: ph, key: k) { _ in nil }), key: k)
        XCTAssertEqual(m["body"], .object(["client_id": .string(cid), "text": .string("Get the plant list"), "human_review": .bool(true)]))
        let inTicket = SendRequest(to: ws, clientId: cid, text: "More", ticket: "t_abc123", humanReview: false)
        m = try check(try XCTUnwrap(MessageSigner.sign(inTicket, phoneId: ph, key: k) { _ in nil }), key: k)
        XCTAssertEqual(m["body"], .object(["client_id": .string(cid), "text": .string("More")]), "the relay drops it on a text into a ticket")
        let general = SendRequest(to: ws, clientId: cid, text: "Hi", general: true, humanReview: true)
        m = try check(try XCTUnwrap(MessageSigner.sign(general, phoneId: ph, key: k) { _ in nil }), key: k)
        XCTAssertEqual(m["body"], .object(["client_id": .string(cid), "general": .bool(true), "text": .string("Hi")]), "and on a text to General")
    }

    func testFilesAreSignedBySizeAndHash() throws {
        let k = Curve25519.Signing.PrivateKey()
        var r = SendRequest(to: ws, clientId: cid, text: "Photo")
        r.attachments = [MessageAttachment(blobId: "b_0123456789abcdef", kind: .image, name: "a.jpg", size: 3, mime: "image/jpeg")]
        let sha = String(repeating: "a", count: 64)
        let e = try XCTUnwrap(MessageSigner.sign(r, phoneId: ph, key: k) { $0 == "b_0123456789abcdef" ? (3, sha) : nil })
        let m = try check(e, key: k)
        XCTAssertEqual(m["files"], .array([.object(["blob_id": .string("b_0123456789abcdef"), "size": .int(3), "sha256": .string(sha)])]))
        XCTAssertNil(MessageSigner.sign(r, phoneId: ph, key: k) { _ in nil }, "a file without its local copy is not signed")
    }

    // MARK: ORCH-2517: numbers that are not whole are signed as whole numbers (contracts/msgsig.md)

    /// The request as it goes on the wire, without its envelope: what the relay copies into the body it stores.
    private func wire(_ r: SendRequest) throws -> [String: Any] {
        try XCTUnwrap(JSONSerialization.jsonObject(with: JSONCoding.encoder.encode(r)) as? [String: Any])
    }

    func testALocationIsSignedInWholeMillionths() throws {
        let k = Curve25519.Signing.PrivateKey()
        var r = SendRequest(to: ws, clientId: cid)
        r.location = LocationShare(lat: 47.0502, lon: -8.3093, label: "Luzern Bahnhof", accuracyM: 11.6)
        let e = try XCTUnwrap(MessageSigner.sign(r, phoneId: ph, key: k) { _ in nil }, "a location is signed")
        let m = try check(e, key: k)
        let want: MessageSignature.JSON = .object(["lat_e6": .int(47050200), "lon_e6": .int(-8309300),
                                                   "label": .string("Luzern Bahnhof"), "accuracy_m": .int(12)])
        XCTAssertEqual(m["body"], .object(["client_id": .string(cid), "location": want]))
        // The request says the same as the signed body, or the relay refuses it (signed_mismatch).
        let sent = try XCTUnwrap(try wire(r)["location"] as? NSDictionary)
        XCTAssertEqual(sent, ["lat_e6": 47050200, "lon_e6": -8309300, "label": "Luzern Bahnhof", "accuracy_m": 12] as NSDictionary)
    }

    func testARecordingLengthIsSignedInWholeSeconds() throws {
        let k = Curve25519.Signing.PrivateKey()
        var r = SendRequest(to: ws, clientId: cid, ticket: "t_abc123")
        r.attachments = [MessageAttachment(blobId: "b_0123456789abcdef", kind: .voice, name: "voice.m4a", size: 3, mime: "audio/m4a", duration: 7.4),
                         MessageAttachment(blobId: "b_0123456789abcdeg", kind: .file, name: "clip.mov", size: 5, mime: "video/quicktime", duration: 0.3)]
        let sha = String(repeating: "a", count: 64)
        let e = try XCTUnwrap(MessageSigner.sign(r, phoneId: ph, key: k) { $0.hasSuffix("f") ? (3, sha) : (5, sha) }, "a timed recording is signed")
        let m = try check(e, key: k)
        let atts = try XCTUnwrap(m["body"]?.object?["attachments"]?.array)
        XCTAssertEqual(atts.map { $0.object?["duration"] }, [.int(7), .int(1)], "whole seconds; a short clip still has a length")
        let sent = try XCTUnwrap(try wire(r)["attachments"] as? [[String: Any]])
        XCTAssertEqual(sent.map { $0["duration"] as? Int }, [7, 1])
    }

    func testAPinnedCommentIsSignedInWholeMillionths() throws {
        let k = Curve25519.Signing.PrivateKey()
        var r = SendRequest(to: ws, clientId: cid, ticket: "t_abc123")
        r.feedback = Feedback(artifactId: "a_74db4d487faf", artifactRev: "f_0123456789abcdef", verdict: .changes, pins: [
            Pin(n: 1, anchor: AnchorMaker.pdf(page: 2, x: 0.42, y: 0.18), text: "Wrong total here."),
            Pin(n: 2, anchor: AnchorMaker.image(x: 1.0 / 3.0, y: 1), text: "Here."),
            Pin(n: 3, anchor: try XCTUnwrap(AnchorMaker.html(selector: "#chart", quote: nil, offset: 640, viewportW: 390)), text: "Bigger."),
        ])
        XCTAssertNoThrow(try r.validate())
        let e = try XCTUnwrap(MessageSigner.sign(r, phoneId: ph, key: k) { _ in nil }, "pinned comments are signed")
        let m = try check(e, key: k)
        let pins = try XCTUnwrap(m["body"]?.object?["feedback"]?.object?["pins"]?.array)
        XCTAssertEqual(pins[0].object?["anchor"], .object(["type": .string("pdf"), "page": .int(2), "x_e6": .int(420000), "y_e6": .int(180000)]))
        XCTAssertEqual(pins[1].object?["anchor"], .object(["type": .string("image"), "x_e6": .int(333333), "y_e6": .int(1000000)]))
        XCTAssertEqual(pins[2].object?["anchor"], .object(["type": .string("html"), "selector": .string("#chart"), "offset": .int(640), "viewport_w": .int(390)]))
    }

    func testAReviewAnswerWithPinsAndRecordingsIsSigned() throws {
        let wsKey = Curve25519.Signing.PrivateKey()
        let q = MessageSigner.Draft(from: ws, to: "phones", type: "question", body: ["question_id": "q1", "text": "OK?"], ticket: "t_abc123")
        let qEnv = try MessageSigner.envelope(q, key: wsKey)
        let k = Curve25519.Signing.PrivateKey()
        let digest = String(repeating: "d", count: 64)
        var note = ReviewVerdict.Note()
        note.words = ReviewVerdict.Words(text: nil, voice: [ReviewVerdict.Voice(blobId: "b_0123456789abcdef", transcript: "Move it up", lang: "en", duration: 6.6)])
        note.files = [ReviewVerdict.File(blobId: "b_0123456789abcdeg", kind: .voice, name: "more.m4a", size: 5, mime: "audio/m4a", duration: 12.2)]
        note.pins = [ReviewVerdict.Pin(n: 1, on: "preview", x: 0.42, y: 0.18, text: "Here")]
        var r = AnswerRequest(questionMessageId: q.id, answer: "talk", clientId: cid)
        r.verdict = ReviewVerdict(verdict: .talk, digest: digest, note: note)
        let sha = String(repeating: "a", count: 64)
        let e = try XCTUnwrap(MessageSigner.signAnswer(r, to: ws, ticket: "t_abc123", questionId: "q1", questionEnvelope: qEnv,
                                                       phoneId: ph, key: k) { _ in (5, sha) }, "an answer with pins and recordings is signed")
        let m = try check(e, key: k)
        let n = try XCTUnwrap(m["body"]?.object?["verdict"]?.object?["note"]?.object)
        XCTAssertEqual(n["pins"], .array([.object(["n": .int(1), "on": .string("preview"), "x_e6": .int(420000), "y_e6": .int(180000), "text": .string("Here")])]))
        XCTAssertEqual(n["words"]?.object?["voice"]?.array?.first?.object?["duration"], .int(7))
        XCTAssertEqual(n["files"]?.array?.first?.object?["duration"], .int(12))
    }

    /// The shared examples (msgsig-v1.json `whole_numbers`): the phone writes the same whole number as every other side reads.
    func testWholeNumbersMatchTheSharedExamples() throws {
        final class Token {}
        let url = try XCTUnwrap(Bundle(for: Token.self).url(forResource: "msgsig-v1", withExtension: "json"))
        let v = try XCTUnwrap(JSONSerialization.jsonObject(with: Data(contentsOf: url)) as? [String: Any])
        let w = try XCTUnwrap(v["whole_numbers"] as? [String: [[String: Any]]])
        let e6 = try XCTUnwrap(w["e6"]), whole = try XCTUnwrap(w["whole"])
        XCTAssertGreaterThan(e6.count, 10); XCTAssertGreaterThan(whole.count, 5)
        for c in e6 {
            let text = c["value"] as! String, want = c["e6"] as! Int
            XCTAssertEqual(WireNumber.e6(try XCTUnwrap(Double(text))), want, text)
            XCTAssertEqual(WireNumber.e6(WireNumber.fromE6(want)), want, "read and written again: \(text)")
        }
        for c in whole {
            let text = c["value"] as! String
            XCTAssertEqual(WireNumber.whole(try XCTUnwrap(Double(text))), c["whole"] as? Int, text)
        }
        // Never a crash on a number that is none.
        XCTAssertEqual(WireNumber.e6(.nan), 0); XCTAssertEqual(WireNumber.e6(.infinity), 0); XCTAssertEqual(WireNumber.whole(-.infinity), 0)
        XCTAssertEqual(WireNumber.e6(1e300), 1_000_000_000_000_000); XCTAssertEqual(WireNumber.whole(-3), 0)
    }

    func testBothFormsAreReadAndAMixIsRefused() throws {
        func decode<T: Decodable>(_ json: String) throws -> T { try JSONCoding.decoder.decode(T.self, from: Data(json.utf8)) }
        let new: LocationShare = try decode(#"{"lat_e6":47050200,"lon_e6":8309300,"accuracy_m":12}"#)
        let old: LocationShare = try decode(#"{"lat":47.0502,"lon":8.3093,"accuracy_m":12}"#)
        XCTAssertEqual(new, old); XCTAssertEqual(new.lat, 47.0502, accuracy: 1e-9); XCTAssertEqual(new.lon, 8.3093, accuracy: 1e-9)
        XCTAssertEqual(new, LocationShare(lat: 47.0502, lon: 8.3093, accuracyM: 12), "what is built equals what is read back (Outbox)")
        for bad in [#"{"lat_e6":47050200,"lon_e6":8309300,"lat":47.0502,"lon":8.3093}"#, #"{"lat_e6":47050200,"lon":8.3093}"#,
                    #"{"lat_e6":47050200}"#, #"{"lat_e6":47050200.5,"lon_e6":8309300}"#, #"{"lat_e6":"47050200","lon_e6":"8309300"}"#] {
            XCTAssertThrowsError(try decode(bad) as LocationShare, bad)
        }
        let a: Anchor = try decode(#"{"type":"image","x_e6":420000,"y_e6":180000}"#)
        XCTAssertEqual(a, try decode(#"{"type":"image","x":0.42,"y":0.18}"#) as Anchor)
        XCTAssertEqual(a, AnchorMaker.image(x: 0.42, y: 0.18))
        for bad in [#"{"type":"image","x_e6":420000,"y_e6":180000,"x":0.42,"y":0.18}"#, #"{"type":"image","x_e6":420000,"y":0.18}"#,
                    #"{"type":"image","x_e6":420000}"#] {
            XCTAssertThrowsError(try decode(bad) as Anchor, bad)
        }
        let p: ReviewVerdict.Pin = try decode(#"{"n":1,"x_e6":420000,"y_e6":180000}"#)
        XCTAssertEqual(p, try decode(#"{"n":1,"x":0.42,"y":0.18}"#) as ReviewVerdict.Pin)
        XCTAssertThrowsError(try decode(#"{"n":1,"x_e6":420000,"y_e6":180000,"x":0.42,"y":0.18}"#) as ReviewVerdict.Pin)
        XCTAssertThrowsError(try decode(#"{"n":1}"#) as ReviewVerdict.Pin, "a pin needs its spot")
        // A kept outbox item (plain coder, and one written before this change) still opens.
        let kept = try JSONDecoder().decode(LocationShare.self, from: JSONEncoder().encode(new))
        XCTAssertEqual(kept, new)
        XCTAssertEqual(try JSONDecoder().decode(LocationShare.self, from: Data(#"{"lat":47.0502,"lon":8.3093,"accuracyM":12}"#.utf8)), new)
    }

    /// ORCH-1204 c9: an answer to a signed question is signed with the body the relay builds and names the question.
    func testAnAnswerIsSignedWithTheRelaysBodyAndTheQuestionHash() throws {
        let wsKey = Curve25519.Signing.PrivateKey()
        let q = MessageSigner.Draft(from: ws, to: "phones", type: "question", body: ["question_id": "q1", "text": "OK?"], ticket: "t_abc123")
        let qEnv = try MessageSigner.envelope(q, key: wsKey)
        let sha = try XCTUnwrap(MessageSigner.questionSha256(envelope: qEnv))
        let k = Curve25519.Signing.PrivateKey()
        let r = AnswerRequest(questionMessageId: q.id, answer: "yes", clientId: cid)
        let e = try XCTUnwrap(MessageSigner.signAnswer(r, to: ws, ticket: "t_abc123", questionId: "q1", questionEnvelope: qEnv,
                                                       phoneId: ph, key: k) { _ in nil })
        let m = try check(e, key: k)
        XCTAssertEqual(m["type"]?.string, "answer")
        XCTAssertEqual(m["body"], .object(["question_id": .string("q1"), "answer": .string("yes"),
                                           "answered_by": .string("human:\(ph)"), "client_id": .string(cid)]))
        XCTAssertEqual(m["reply_to"]?.string, q.id)
        XCTAssertEqual(m["ticket"]?.string, "t_abc123")
        XCTAssertEqual(m["question_id"]?.string, "q1")
        XCTAssertEqual(m["question_sha256"]?.string, sha)
        // On the wire the envelope sits next to today's answer fields.
        var wire = r
        wire.envelope = e
        let json = try XCTUnwrap(JSONSerialization.jsonObject(with: JSONCoding.encoder.encode(wire)) as? [String: Any])
        XCTAssertEqual(Set(json.keys), ["question_message_id", "answer", "client_id", "envelope"])
    }

    func testAnAnswerToAnUnreadableQuestionEnvelopeGoesUnsigned() {
        let r = AnswerRequest(questionMessageId: "m_aaaaaaaaaaaaaaaa", answer: "yes", clientId: cid)
        XCTAssertNil(MessageSigner.signAnswer(r, to: ws, ticket: nil, questionId: "q1", questionEnvelope: ["sig_v": 1],
                                              phoneId: ph, key: Curve25519.Signing.PrivateKey()) { _ in nil })
    }

    func testAnOutboxAnswerKeepsWhatItsSignatureNeeds() throws {
        let env = SignedEnvelope(sigV: 1, keyId: "0123456789abcdef", signed: "e30", sig: String(repeating: "A", count: 86))
        var msg = QuestionMessage(schema: "orch.msg/1", id: "m_aaaaaaaaaaaaaaaa", from: ws, to: "phones", type: "question",
                                  createdAt: "2026-11-26T10:00:00Z", ticket: "t_abc123",
                                  body: QuestionBody(questionId: "q1", title: "T", text: "OK?", options: ["yes", "no"], recommended: nil))
        msg.envelope = env
        var item = OutboxItem(clientId: cid, phone: ph, kind: .answer, workspace: ws, createdAt: "2026-11-26T10:00:00Z")
        Outbox.remember(Question(message: msg, workspaceName: "Dev"), in: &item)
        XCTAssertEqual(item.questionEnvelope, env)
        XCTAssertEqual(item.questionId, "q1")
        XCTAssertEqual(item.questionTicket, "t_abc123")
        let back = try JSONCoding.decoder.decode(OutboxItem.self, from: JSONCoding.encoder.encode(item))
        XCTAssertEqual(back, item, "kept across a restart, so a retry signs the same")
    }

    func testLocalFileFacts() throws {
        let url = FileManager.default.temporaryDirectory.appendingPathComponent("facts-\(UUID().uuidString)")
        try Data("abc".utf8).write(to: url)
        defer { try? FileManager.default.removeItem(at: url) }
        let f = try XCTUnwrap(MessageSigner.facts(of: url))
        XCTAssertEqual(f.size, 3)
        XCTAssertEqual(f.sha256, "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad")
    }
}

/// Pairing sends the phone's own public key; signing out deletes the key (real keychain of the simulator).
@MainActor
final class PhonePairingKeyTests: XCTestCase {
    override func setUp() async throws { Keychain.delete(); PhoneKey.delete() }
    override func tearDown() async throws { Keychain.delete(); PhoneKey.delete() }

    func testPairingRegistersThisPhonesKeyAndSignOutDeletesIt() async throws {
        let model = AppModel(useMock: true)
        model.openSampleInvite()
        await model.connect(phoneName: "Test phone")
        let sent = await model.mock?.pairedPublicKey
        let key = try XCTUnwrap(PhoneKey.current(), "the key is in the keychain after pairing")
        XCTAssertEqual(sent, PhoneKey.publicKeyText(key))
        XCTAssertNotNil(PhoneKey.fingerprint())
        await model.signOut()
        XCTAssertNil(PhoneKey.current())
    }
}

/// Choice G: Face ID (or the phone's code) before an allow answer; other answers never ask.
@MainActor
final class AllowNeedsThePersonTests: XCTestCase {
    override func setUp() async throws { Keychain.delete(); PhoneKey.delete(); UserDefaults.standard.removeObject(forKey: "chatOutbox"); UserDefaults.standard.set(true, forKey: "mockFail") }
    override func tearDown() async throws { Keychain.delete(); PhoneKey.delete(); UserDefaults.standard.removeObject(forKey: "chatOutbox"); UserDefaults.standard.removeObject(forKey: "mockFail") }

    private final class Count: @unchecked Sendable { var n = 0 }

    private func paired(_ check: PersonCheck) async -> AppModel {
        let model = AppModel(useMock: true)
        model.openSampleInvite(); await model.connect(phoneName: "Test phone"); await model.finishSetup(allowNotifications: false)
        model.personCheck = check
        return model
    }

    func testARefusedCheckSendsNothing() async {
        let model = await paired(.never)
        let q = MockRelay.allowQuestion
        await model.answer(q, with: q.message.body.options[0])
        XCTAssertFalse(model.outbox.items.contains { $0.kind == .answer })
        XCTAssertEqual(model.announcement, "Not sent. Confirm it is you to allow this.")
    }

    func testAPassedCheckSendsTheAllow() async {
        let asked = Count()
        let model = await paired(PersonCheck { _ in asked.n += 1; return true })
        let q = MockRelay.allowQuestion
        await model.answer(q, with: q.message.body.options[0])
        XCTAssertEqual(asked.n, 1)
        XCTAssertTrue(model.outbox.items.contains { $0.kind == .answer && $0.questionMessageId == q.id })
    }

    func testANormalAnswerNeverAsks() async {
        let asked = Count()
        let model = await paired(PersonCheck { _ in asked.n += 1; return false })
        let q = MockRelayTestsFixtures.question
        await model.answer(q, with: q.message.body.options[0])
        XCTAssertEqual(asked.n, 0)
        XCTAssertTrue(model.outbox.items.contains { $0.kind == .answer })
    }
}
