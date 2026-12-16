import CryptoKit
import XCTest
@testable import OrchMobile

/// ORCH-4235 (step 1a of the smoothness plan): each signature is checked once, the verdict is reused only while the
/// key that signed it holds, the time rules still apply, and the list poll rests while the live stream is up.
final class SignatureVerdictsTests: XCTestCase {
    private let me = "ph_verdict01"
    private let ws = "ws_verdict01"

    private func sealed(_ key: Curve25519.Signing.PrivateKey, text: String = "Hello", createdMs: Int64 = MessageSigner.nowMs(),
                        relayKey: String? = "VD-1") throws -> TextMessage {
        let d = MessageSigner.Draft(from: ws, to: "phones", createdMs: createdMs, body: ["text": text], ticket: "t_verdict1")
        let e = try MessageSigner.envelope(d, key: key)
        var outer: [String: Any] = ["id": d.id, "from": ws, "to": "phones", "type": "text", "created_at": SignedCheck.iso(createdMs),
                                    "ticket": "t_verdict1", "body": ["text": "what the relay says"], "envelope": e]
        if let relayKey { outer["key"] = relayKey }
        return try JSONCoding.decoder.decode(TextMessage.self, from: JSONSerialization.data(withJSONObject: outer))
    }

    private func raw(_ k: Curve25519.Signing.PrivateKey) -> [UInt8] { [UInt8](k.publicKey.rawRepresentation) }

    override func setUp() { PerfCount.reset() }

    func testASignatureIsCheckedOnceAndTheSignedCopyIsShown() throws {
        let k = Curve25519.Signing.PrivateKey(), store = SignatureVerdicts()
        let m = try sealed(k), accepted = [ws: [raw(k)]]
        let (v1, s1) = store.shown(m, me: me, accepted: accepted, hints: [:], signedOnly: true)
        XCTAssertEqual(v1, .ok)
        XCTAssertEqual(s1?.body.text, "Hello", "rebuilt from the signed bytes, not the relay's fields")
        XCTAssertEqual(PerfCount.value(.envelopeCheck), 1)
        var relayCopy = m; relayCopy.key = "VD-2"
        let (v2, s2) = store.shown(relayCopy, me: me, accepted: accepted, hints: [:], signedOnly: true)
        XCTAssertEqual(v2, .ok)
        XCTAssertEqual(s2?.body.text, "Hello")
        XCTAssertEqual(s2?.key, "VD-2", "the display key is the relay's, also on a reuse")
        XCTAssertEqual(PerfCount.value(.envelopeCheck), 1, "the second look reuses the verdict")
    }

    func testAReplacedOrRemovedKeyDropsTheVerdict() throws {
        let k = Curve25519.Signing.PrivateKey(), other = Curve25519.Signing.PrivateKey(), store = SignatureVerdicts()
        let m = try sealed(k)
        XCTAssertEqual(store.shown(m, me: me, accepted: [ws: [raw(k)]], hints: [:], signedOnly: true).0, .ok)
        // the person now trusts another key for that workspace: the old verdict is not used, the full check refuses it
        let (v, s) = store.shown(m, me: me, accepted: [ws: [raw(other)]], hints: [:], signedOnly: true)
        XCTAssertEqual(v, .refused("unknown_key"))
        XCTAssertNil(s)
        XCTAssertEqual(PerfCount.value(.envelopeCheck), 2)
        // removed, but the workspace still lists that key: held until Accept, not shown
        XCTAssertEqual(store.shown(m, me: me, accepted: [:], hints: [ws: raw(k)], signedOnly: true).0, .held)
        XCTAssertEqual(PerfCount.value(.envelopeCheck), 3)
        // accepted again: checked again, then shown
        XCTAssertEqual(store.shown(m, me: me, accepted: [ws: [raw(k)]], hints: [ws: raw(k)], signedOnly: true).0, .ok)
        XCTAssertEqual(PerfCount.value(.envelopeCheck), 4)
    }

    func testARefusalIsKeptOnlyUnderTheSameKeys() throws {
        let k = Curve25519.Signing.PrivateKey(), other = Curve25519.Signing.PrivateKey(), store = SignatureVerdicts()
        let m = try sealed(k)
        XCTAssertEqual(store.shown(m, me: me, accepted: [ws: [raw(other)]], hints: [:], signedOnly: true).0, .refused("unknown_key"))
        XCTAssertEqual(store.shown(m, me: me, accepted: [ws: [raw(other)]], hints: [:], signedOnly: true).0, .refused("unknown_key"))
        XCTAssertEqual(PerfCount.value(.envelopeCheck), 1, "same keys: the refusal is reused")
        XCTAssertEqual(store.shown(m, me: me, accepted: [ws: [raw(k)]], hints: [:], signedOnly: true).0, .ok, "the right key now: checked again")
        XCTAssertEqual(PerfCount.value(.envelopeCheck), 2)
    }

    func testTheTimeRulesRunAgainOnAReuse() throws {
        let k = Curve25519.Signing.PrivateKey(), store = SignatureVerdicts()
        let now = MessageSigner.nowMs()
        let m = try sealed(k, createdMs: now - 1000)
        XCTAssertEqual(store.shown(m, me: me, accepted: [ws: [raw(k)]], hints: [:], nowMs: now, signedOnly: true).0, .ok)
        let later = now + MessageSignature.maxAgeMs
        XCTAssertEqual(store.shown(m, me: me, accepted: [ws: [raw(k)]], hints: [:], nowMs: later, signedOnly: true).0, .refused("too_old"))
        XCTAssertEqual(PerfCount.value(.envelopeCheck), 1)
    }

    func testANotYetValidMessageIsCheckedAgainLater() throws {
        let k = Curve25519.Signing.PrivateKey(), store = SignatureVerdicts()
        let now = MessageSigner.nowMs()
        let m = try sealed(k, createdMs: now + 60 * 60 * 1000)
        XCTAssertEqual(store.shown(m, me: me, accepted: [ws: [raw(k)]], hints: [:], nowMs: now, signedOnly: true).0, .refused("future"))
        XCTAssertEqual(store.shown(m, me: me, accepted: [ws: [raw(k)]], hints: [:], nowMs: now + 2 * 60 * 60 * 1000, signedOnly: true).0, .ok)
        XCTAssertEqual(PerfCount.value(.envelopeCheck), 2)
    }

    func testAnotherSignatureOrOtherBytesAreNeverTakenForTheSame() throws {
        let k = Curve25519.Signing.PrivateKey(), store = SignatureVerdicts()
        let m = try sealed(k)
        XCTAssertEqual(store.shown(m, me: me, accepted: [ws: [raw(k)]], hints: [:], signedOnly: true).0, .ok)
        var forged = m
        let e = try XCTUnwrap(m.envelope)
        forged.envelope = SignedEnvelope(sigV: e.sigV, keyId: e.keyId, signed: e.signed,
                                         sig: MessageSignature.b64urlEncode([UInt8](repeating: 7, count: 64)))
        XCTAssertEqual(store.shown(forged, me: me, accepted: [ws: [raw(k)]], hints: [:], signedOnly: true).0, .refused("bad_signature"))
        XCTAssertEqual(PerfCount.value(.envelopeCheck), 2, "a changed signature is a new check")
    }

    func testSavedVerdictsLetACopyBeShownWithoutACheck() throws {
        let k = Curve25519.Signing.PrivateKey(), store = SignatureVerdicts()
        let m = try sealed(k), accepted = [ws: [raw(k)]]
        let shown = try XCTUnwrap(store.shown(m, me: me, accepted: accepted, hints: [:], signedOnly: true).1)
        let row = PhoneMessage(message: shown, workspaceName: "W", deliveredAt: nil, clientId: nil)
        let saved = store.saved(messages: [row], questions: [])
        XCTAssertEqual(saved.count, 1)
        // a new start: the saved row comes back as checked while its key is still accepted
        let fresh = SignatureVerdicts()
        fresh.restore(saved, messages: [row], questions: [])
        PerfCount.reset()
        XCTAssertEqual(fresh.shown(row.message, me: me, accepted: accepted, hints: [:], signedOnly: true).0, .ok)
        XCTAssertEqual(PerfCount.value(.envelopeCheck), 0)
        // the key was removed meanwhile: checked again (and not shown)
        XCTAssertNotEqual(fresh.shown(row.message, me: me, accepted: [:], hints: [:], signedOnly: true).0, .ok)
        XCTAssertEqual(PerfCount.value(.envelopeCheck), 1)
        // the saved form survives a round trip through the snapshot's coding
        let back = try JSONDecoder().decode([String: SignatureVerdicts.Saved].self, from: JSONEncoder().encode(saved))
        XCTAssertEqual(back, saved)
    }

    func testWarmChecksOffTheMainThreadSoTheMergeOnlyLooksUp() async throws {
        let k = Curve25519.Signing.PrivateKey(), store = SignatureVerdicts()
        let m = try sealed(k), accepted = [ws: [raw(k)]], phone = self.me
        let row = PhoneMessage(message: m, workspaceName: "W", deliveredAt: nil, clientId: nil)
        let onMain = await Task.detached { () -> Bool in
            store.warm(messages: [row], questions: [], me: phone, accepted: accepted, hints: [:], signedOnly: true)
            return Thread.isMainThread
        }.value
        XCTAssertFalse(onMain)
        XCTAssertEqual(PerfCount.value(.envelopeCheck), 1)
        XCTAssertEqual(store.shown(m, me: me, accepted: accepted, hints: [:], signedOnly: true).0, .ok)
        XCTAssertEqual(PerfCount.value(.envelopeCheck), 1, "the merge found the verdict")
    }

    func testTheListPollRestsWhileTheLiveStreamIsUp() {
        XCTAssertTrue(AppModel.pollsOnTick(liveUp: false, quietTicks: 1), "stream down: every tick polls")
        for t in 1..<AppModel.ticksPerPollWhileLive { XCTAssertFalse(AppModel.pollsOnTick(liveUp: true, quietTicks: t)) }
        XCTAssertTrue(AppModel.pollsOnTick(liveUp: true, quietTicks: AppModel.ticksPerPollWhileLive), "once a minute for what the feed does not carry")
    }

    func testTheByteCacheHasALimit() {
        let c = BlobBytes(limit: 1000)
        c.put(Data(count: 600), "a"); c.put(Data(count: 600), "b")
        XCTAssertFalse(c.get("a") != nil && c.get("b") != nil, "1200 bytes never stay under a 1000 byte limit")
        c.empty()
        XCTAssertNil(c.get("b"))
    }

    func testTheBlobCacheCountsDiskWorkOnTheMainThread() async throws {
        let dir = FileManager.default.temporaryDirectory.appendingPathComponent("verdict-blobs-\(UUID().uuidString)")
        defer { BlobDiskCache.delete(dir) }
        await Task.detached { BlobDiskCache.write(Data("x".utf8), id: "b_offmain01", in: dir) }.value
        XCTAssertEqual(PerfCount.value(.mainThreadDisk), 0)
        await MainActor.run { _ = BlobDiskCache.read("b_offmain01", in: dir) }
        XCTAssertEqual(PerfCount.value(.mainThreadDisk), 1)
    }
}
