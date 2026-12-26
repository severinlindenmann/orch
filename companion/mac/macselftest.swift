import AppKit
import CryptoKit
import Foundation

// `orch-companion --mac-selftest <contracts/vectors>`: the Mac's crypto against the contract's test examples
// (msgsig-v2-p256.json, mac-seal-v1.json, mac-check-v1.json) plus the pure rules of maclink.swift. Exit 0 when all pass.
func macSelftest(vectors: String) -> Int32 {
    var failed = 0
    var count = 0
    func check(_ ok: Bool, _ what: String) {
        count += 1
        if !ok { failed += 1; print("FAIL \(what)") }
    }
    func load(_ name: String) -> [String: Any] {
        let url = URL(fileURLWithPath: vectors).appendingPathComponent(name)
        guard let d = try? Data(contentsOf: url), let o = try? JSONSerialization.jsonObject(with: d) as? [String: Any] else {
            print("FAIL cannot read \(url.path)"); failed += 1; return [:]
        }
        return o
    }
    let hx = MS.hexBytes
    let sig = load("msgsig-v2-p256.json")
    let parties = sig["parties"] as? [String: [String: String]] ?? [:]
    let edParties = sig["ed25519_parties"] as? [String: [String: String]] ?? [:]

    // parties: key ids and fingerprints
    for (name, p) in parties {
        let pub = hx(p["pub"] ?? "")
        check(MacCrypto.p256KeyId(pub) == p["key_id"], "key_id \(name)")
        check(MacCrypto.fingerprint(hash: MacCrypto.p256KeyHash(pub)) == p["fingerprint"], "fingerprint \(name)")
        if let d = p["d"], let k = try? P256.Signing.PrivateKey(rawRepresentation: Data(hx(d))) {
            check([UInt8](k.publicKey.compressedRepresentation) == pub, "pub from d \(name)")
        }
    }
    // raw signatures
    for c in sig["raw"] as? [[String: Any]] ?? [] {
        let ok = MacCrypto.verifyP256(pub: hx(c["pub"] as! String), data: hx(c["msg_hex"] as! String), sig: hx(c["sig_hex"] as! String))
        check(ok == (c["ok"] as! Bool), "raw \(c["name"]!)")
    }
    // envelopes
    for c in sig["envelopes"] as? [[String: Any]] ?? [] {
        let party = c["party"] as? String ?? "mac"
        let pub = hx(parties[party]?["pub"] ?? "")
        var got = "ok"
        do { _ = try MacCrypto.verifyV2(c["envelope"], purpose: c["purpose"] as? String ?? "msg", pub: pub) } catch let r as MacRefused {
            got = r.code
        } catch { got = "error" }
        check(got == (c["expect"] as! String), "envelope \(c["name"]!): got \(got)")
    }
    // signed calls
    for c in sig["mac_req"] as? [[String: Any]] ?? [] {
        let party = c["party"] as! String
        let pub = hx(parties[party]?["pub"] ?? "")
        let text = MacCrypto.callText(origin: c["origin"] as! String, method: c["method"] as! String,
                                      pathAndQuery: c["path"] as! String, body: hx(c["body_hex"] as! String),
                                      time: (c["time"] as! NSNumber).int64Value)
        let header = c["header"] as! String
        let sigPart = header.components(separatedBy: ",sig=").last ?? ""
        let ok = header.hasPrefix("t=\((c["time"] as! NSNumber).int64Value),")
            && MacCrypto.verifyP256(pub: pub, data: text, sig: MS.b64urlDecodeStrict(sigPart) ?? [])
        check(ok == (c["ok"] as! Bool), "mac_req \(c["name"]!)")
        if c["ok"] as! Bool { check(text == hx(c["text_hex"] as! String), "mac_req text \(c["name"]!)") }
    }
    // sign-in proofs
    for c in sig["signin_proof"] as? [[String: Any]] ?? [] {
        let pub = hx(parties[c["party"] as! String]?["pub"] ?? "")
        let text = MacCrypto.signinText(origin: c["origin"] as! String, challenge: c["code_challenge"] as! String, state: c["state"] as! String)
        let ok = MacCrypto.verifyP256(pub: pub, data: text, sig: MS.b64urlDecodeStrict(c["proof"] as! String) ?? [])
        check(ok == (c["ok"] as! Bool), "signin_proof \(c["name"]!)")
    }
    // seal-key statements
    for c in sig["seal_statements"] as? [[String: Any]] ?? [] {
        let name = c["name"] as! String
        var ok = true
        if (c["signer"] as? String) == "workspace" {
            let pub = hx(edParties["ws_pilatus"]?["pub"] ?? "")
            let m = try? MS.readStrictJSON(Array((c["signed"] as! String).utf8))
            let ws = m?["ws"]?.string ?? "ws_aaaaaaaaaa"
            ok = (try? MacCrypto.readWorkspaceSeal(c["envelope"], ws: ws, signKey: pub)) != nil
        } else {
            let pub = hx(parties["mac"]?["pub"] ?? "")
            ok = macStatementOK(c["envelope"], device: "ph_macdevice01", pub: pub)
        }
        check(ok == (c["ok"] as! Bool), "seal_statement \(name)")
    }
    // our own signatures verify and are low S; our statement reads back
    if let d = parties["mac"]?["d"], let k = try? P256.Signing.PrivateKey(rawRepresentation: Data(hx(d))) {
        let key = SoftSignKey(key: k)
        for i in 0..<40 {
            let s = (try? key.sign(Array("m\(i)".utf8))) ?? []
            check(MacCrypto.cmp(s[32...], MacCrypto.halfN) <= 0 && MacCrypto.verifyP256(pub: key.publicKey, data: Array("m\(i)".utf8), sig: s), "own low-S \(i)")
        }
        let seal = SoftSealKey(key: P256.KeyAgreement.PrivateKey())
        let st = try? MacCrypto.macSealStatement(device: "ph_macdevice01", seal: seal.publicKey, createdMs: 1766236800000, key: key)
        check(macStatementOK(st, device: "ph_macdevice01", pub: key.publicKey), "own seal statement")
        let h = (try? MacCrypto.callHeader(origin: "https://relay.example", method: "GET", pathAndQuery: "/v1/computer/places", body: [], time: 1766236800, key: key)) ?? ""
        let text = MacCrypto.callText(origin: "https://relay.example", method: "GET", pathAndQuery: "/v1/computer/places", body: [], time: 1766236800)
        check(MacCrypto.verifyP256(pub: key.publicKey, data: text, sig: MS.b64urlDecodeStrict(String(h.split(separator: "=").last ?? "")) ?? []), "own call header")
    }
    // n - s
    check(MacCrypto.lowS(hx(String(repeating: "11", count: 32) + "ffffffff00000000ffffffffffffffffbce6faada7179e84f3b9cac2fc632550"))
        == hx(String(repeating: "11", count: 32) + "0000000000000000000000000000000000000000000000000000000000000001"), "n - s")

    // sealing
    let sealV = load("mac-seal-v1.json")
    // The CFRG vector (`rfc9180`) gives only ikmR, and CryptoKit has no DeriveKeyPair; the generator proves its HPKE
    // against it, and the cases below (opened with CryptoKit) prove CryptoKit against the generator.
    check(sealV["rfc9180"] != nil, "rfc9180 vector present")
    for c in sealV["cases"] as? [[String: Any]] ?? [] {
        let name = c["name"] as! String
        guard let skHex = c["recipient_sk"] as? String, let k = try? P256.KeyAgreement.PrivateKey(rawRepresentation: Data(hx(skHex))) else {
            check(false, "seal \(name) key"); continue
        }
        let key = SoftSealKey(key: k)
        let info = hx((c["info_hex"] as? String) ?? "")
        let sealed = MS.b64urlDecodeStrict(c["sealed"] as? String ?? "") ?? hx(c["sealed_hex"] as? String ?? "")
        let opened = try? MacCrypto.open(sealed, key: key, info: info)
        let shouldOpen = c["opens"] as? Bool ?? false
        check((opened != nil) == shouldOpen, "seal \(name) opens=\(opened != nil)")
        if shouldOpen, let p = c["plaintext_hex"] as? String { check(opened == hx(p), "seal \(name) plaintext") }
        if shouldOpen, let opened, let fr = try? MacCrypto.unframe(opened) {
            check(MacCrypto.frame(json: fr.json, file: fr.file) == opened, "seal \(name) frame")
        }
        // our own seal opens with the same key and info, and not with another info
        if shouldOpen {
            let pt = Array("{\"v\":1}".utf8)
            let mine = try? MacCrypto.seal(MacCrypto.frame(json: pt), to: key.publicKey, info: info)
            check(mine.flatMap { try? MacCrypto.open($0, key: key, info: info) } == MacCrypto.frame(json: pt), "own seal \(name)")
            check(mine.flatMap { try? MacCrypto.open($0, key: key, info: info + [0x78]) } == nil, "own seal \(name) other info")
        }
    }

    // the key check
    let chk = load("mac-check-v1.json")
    for c in chk["cases"] as? [[String: Any]] ?? [] {
        let name = c["name"] as! String
        let round = c["round_id"] as! String
        let mac = hx(c["mac_sign_key"] as! String), ws = hx(c["ws_sign_key"] as! String)
        let nm = hx(c["nm"] as! String), nw = hx(c["nw"] as! String)
        check(MacCrypto.hex(MacCrypto.commit(round: round, macKey: mac, wsKey: ws, nm: nm)) == c["commit"] as? String, "check \(name) commit")
        let t = MacCrypto.transcript(round: round, wsKey: ws, macKey: mac, nm: nm, nw: nw)
        check(MacCrypto.hex(t) == c["transcript"] as? String, "check \(name) transcript")
        check(MacCrypto.code("A", transcript: t) == c["code_a"] as? String, "check \(name) code A")
        check(MacCrypto.code("B", transcript: t) == c["code_b"] as? String, "check \(name) code B")
    }

    // ids
    for _ in 0..<50 {
        let id = MacCrypto.newId("mq_")
        check(MacCrypto.isId(id, "mq_") && "0123456789ABCDEFGHJKMNPQRSTVWXYZ".contains(id.dropFirst(3).first!), "new id \(id)")
        check(("01234567").contains(id.dropFirst(3).first!), "new id holds 128 bits \(id)")
    }
    check(MacCrypto.jstr("a\"b\\c\n\u{1}é") == "\"a\\\"b\\\\c\\n\\u0001é\"", "json string")

    for bad in ["", "b_", "b_../../../admin/x", "b_0123456789abcde", "b_0123456789abcdef0", "b_0123456789ABCDEF", "x_0123456789abcdef", "b_0123456789abcd/f"] {
        check(!macIsBlobId(bad), "blob id refused: \(bad)")
    }
    check(macIsBlobId("b_0123456789abcdez"), "a relay blob id")

    failed += macLogicSelftest()
    macLinkStateSelftest(check)
    macClipboardSelftest(check)
    macSessionSelftest(check)
    macControlSelftest(check)
    macSignSelftest(check)
    macLinkSelftest(check)
    print(failed == 0 ? "mac selftest passed (\(count) checks)" : "mac selftest FAILED: \(failed)")
    return failed == 0 ? 0 : 1
}

/// A Mac part in a folder of its own: what a restart keeps, and what a sign-out by the relay ends (ORCH-5174). No network.
func macLinkStateSelftest(_ check: (Bool, String) -> Void) {
    let home = FileManager.default.temporaryDirectory.appendingPathComponent("mac-selftest-" + UUID().uuidString, isDirectory: true)
    defer { try? FileManager.default.removeItem(at: home) }
    MainActor.assumeIsolated {
        let keys = home.appendingPathComponent("keys", isDirectory: true)
        let make = { MacLink(home: home, keys: FileMacKeyStore(dir: keys), tokens: FileTokenStore(file: home.appendingPathComponent("token"))) }
        let link = make()
        link.noteRead("ws_a", "r_1")
        check(make().runRead.has("ws_a", "r_1", now: link.now()), "a run that read is still known after a restart")

        var watching = true, shown = true
        link.sys = MacSystem(screenClosed: { false }, trusted: { true }, frontBundle: { "com.apple.iwork.numbers" }, beginWatch: { _ in true },
                             endWatch: { _ in watching = false }, keepClipboard: { _ in }, putBackClipboard: { _ in }, opensWeb: { _ in false })
        link.showSession = { shown = $0 != nil }
        link.relay.device = MacDevice(origin: "https://relay.selftest", device: "ph_selftest01", personId: "", personName: "", name: "", signedIn: 0)
        link.session.start(MacSession(sid: "ms_1", ws: "ws_a", wsName: "Pilatus", ticket: "t_1", ticketTitle: "Offer", run: "r_1",
                                      apps: ["com.apple.iwork.numbers"], sites: [], marker: 42, ends: macMono() + 600), now: macMono())
        check(link.session.running != nil, "a session runs")
        link.signedOutByRelay()
        check(link.session.running == nil && !watching && !shown, "a sign-out by the relay ends the session, the listener and the sign")
        check(!link.signedIn, "signed out")
    }
}

/// A clipboard a password manager marked is not read; a plain one is (on a pasteboard of the test's own).
func macClipboardSelftest(_ check: (Bool, String) -> Void) {
    let pb = NSPasteboard(name: NSPasteboard.Name("orch-selftest-" + UUID().uuidString))
    defer { pb.releaseGlobally() }
    let read = { () -> MacResult in MacActions.readClipboard(pb) }
    for mark in macConcealedTypes.sorted() {
        pb.clearContents()
        let i = NSPasteboardItem()
        i.setString("hunter2", forType: .string)
        i.setString("", forType: NSPasteboard.PasteboardType(mark))
        pb.writeObjects([i])
        check(read().status == "refused" && read().reason == "concealed", "clipboard with \(mark) is refused")
    }
    pb.clearContents()
    pb.setString("Offer 2027", forType: .string)
    check(read().status == "done" && read().json["text"] as? String == "Offer 2027", "a plain clipboard is read")
}

/// A Mac's seal-key statement: v2, purpose seal-key, exactly v, device, seal, created_ms, seal on the curve.
func macStatementOK(_ env: Any?, device: String, pub: [UInt8]) -> Bool {
    guard let m = try? MacCrypto.verifyV2(env, purpose: "seal-key", pub: pub),
          Set(m.keys) == ["v", "device", "seal", "created_ms"], m["v"]?.int == 1, m["device"]?.string == device,
          let s = m["seal"]?.string, let seal = MS.b64urlDecodeStrict(s), MacCrypto.isUncompressedOnCurve(seal),
          let c = m["created_ms"]?.int, c > 0 else { return false }
    return true
}
