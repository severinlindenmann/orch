import AppKit
import Foundation

// A person's Mac (ORCH-4451): sign-in, the workspaces the person ticks after the key check, the stream, the rules,
// the ask card and Activity. The relay only passes sealed messages on; the Mac decides. Design note ORCH-4449 §1-§6.
// The actions themselves (screenshot, files, …) plug in through MacActionHandler (ORCH-4452); this file answers
// mac.status itself and refuses an action no handler takes.

/// A workspace the person checked (by the two codes) on this Mac: its sign key is trusted from then on.
struct MacChecked: Codable, Equatable {
    var ws: String
    var key: String  // the workspace's Ed25519 sign key, base64url
    var short: String  // first 4 characters of its fingerprint ("7KQ2")
    var name: String  // pinned at the check
    var checked: Double
    var sealCreated: Int64 = 0
    var seal: String = ""  // newest seal key (65 bytes, base64url), checked against `key`
    var nameNow: String = ""  // the signed name in the newest statement, when it differs from `name`
    var keyChanged: Bool = false  // the relay now hands another key: everything stops until checked again
}

/// One round of the key check (crypto.md §4.2), Mac side.
struct MacRound: Equatable {
    enum State: Equatable { case waiting, typeA, showB, failed(String) }
    var id: String
    var ws: String
    var name: String
    var wsKey: [UInt8]
    var nm: [UInt8]
    var codeA = ""
    var codeB = ""
    var state: State = .waiting
    var started: Double
}

/// What a card asks the person (the UI draws it).
struct MacAsk {
    let request: String
    let ws: String
    let wsName: String
    let wsShort: String
    let nameChanged: Bool
    let ticket: String
    let ticketTitle: String
    let action: String
    let what: String  // exact folder and path, or web host, or ""
    let canAlways: Bool
    let preview: [UInt8]?  // a screenshot to look at before it is sent (ORCH-4452 fills it)
    var text: String = ""  // mac.clipboard_set: the whole text, shown on the card (plain, at most 1024 characters)
}

enum MacAnswer: Equatable { case once, always, no, expired, cancelled }

/// The context an action handler gets (filled from the sealed request, never from the helper's words).
struct MacRequest {
    let id: String
    let ws: String
    let wsName: String
    let action: String
    let ticket: String
    let ticketTitle: String
    let run: String
    let args: [String: MS.JSON]
    let file: [UInt8]
}

struct MacActionResult {
    var status: String  // done or failed
    var json: [UInt8]  // the result JSON (sealed)
    var file: [UInt8] = []
    var reason: String = ""
    static func failed(_ reason: String) -> MacActionResult {
        MacActionResult(status: "failed", json: Array("{\"error\":\(MacCrypto.jstr(reason))}".utf8), reason: reason)
    }
}

protocol MacActionHandler: AnyObject {
    /// Ask before it runs? (e.g. a screenshot under Ask is taken first and shown on the card)
    func preview(_ r: MacRequest) async -> [UInt8]?
    func run(_ r: MacRequest) async -> MacActionResult
}

/// What the person sees about a request on the card and in Activity, and what an Always grant binds to.
func macTarget(action: String, args: [String: MS.JSON], folders: [MacFolder]) -> (target: String, what: String, host: String?) {
    switch action {
    case "mac.open_url":
        let u = args["url"]?.string ?? ""
        let host = URL(string: u)?.host?.lowercased()
        return (host ?? "", host ?? u, host)
    case "mac.files_list", "mac.files_find", "mac.files_read", "mac.files_get":
        let f = args["folder"]?.string ?? ""
        let p = args["path"]?.string ?? (args["words"]?.string.map { "“\($0)”" } ?? "")
        let folder = folders.first { $0.id == f }
        let shown = (folder.map { ($0.path as NSString).abbreviatingWithTildeInPath } ?? "an unknown folder") + (p.isEmpty ? "" : " › " + p)
        return (f + "/" + p, shown, nil)
    case "mac.files_put":
        return ("", "Downloads › From orch › " + (args["name"]?.string ?? ""), nil)
    case "mac.clipboard_set":
        // challenge point 11: the card shows how much text, never only its first lines
        let t = args["text"]?.string ?? ""
        let lines = t.isEmpty ? 0 : t.split(omittingEmptySubsequences: false, whereSeparator: \.isNewline).count
        let n = t.unicodeScalars.count
        return ("", "\(lines) \(lines == 1 ? "line" : "lines"), \(n) characters", nil)
    case "mac.screenshot":
        let t = args["target"]?.string ?? "window"
        let app = args["app"]?.string
        return (t + "/" + (app ?? ""), t == "display" ? "the whole screen" : (app.map { "the \($0) window" } ?? "the front window"), nil)
    default:
        return ("", "", nil)
    }
}

/// Plain presence for mac.status: locked, away (no input for 5 minutes) or at the Mac.
func macPresence() -> String {
    if let d = CGSessionCopyCurrentDictionary() as? [String: Any], (d["CGSSessionScreenIsLocked"] as? Bool) == true { return "locked" }
    let idle = CGEventSource.secondsSinceLastEventType(.combinedSessionState, eventType: CGEventType(rawValue: ~0)!)
    return idle > 300 ? "away" : "at_mac"
}

@MainActor
final class MacLink {
    let files: MacFiles
    let relay: MacRelay
    weak var actions: MacActionHandler?

    private(set) var settings: MacSettings
    private(set) var grants: [MacGrant]
    private(set) var checked: [String: MacChecked]
    private(set) var ticked: [String]
    private(set) var places: [MacPlace] = []
    private(set) var rounds: [String: MacRound] = [:]  // ws -> round
    private(set) var online = false
    private(set) var problem: String?
    private var limits: MacLimits
    private var seen: MacSeen
    private var lastEventId: String?
    private var streamTask: Task<Void, Never>?
    private var cancelled: [String: Double] = [:]  // "ws mq" cancelled before the request came -> when (24 h, 50 per workspace)
    private var cards: [String: (MacAnswer) -> Void] = [:]  // request id -> answer
    private var cardWs: [String: String] = [:]  // request id -> the workspace that asked
    private var runRead: Set<String> = []

    /// UI hooks
    var onChange: () -> Void = {}
    var showCard: (MacAsk, @escaping (MacAnswer) -> Void) -> Void = { _, done in done(.no) }
    var closeCard: (String) -> Void = { _ in }
    var notify: (String) -> Void = { _ in }
    var now: () -> Double = { Date().timeIntervalSince1970 }

    init(home: URL, keys: MacKeyStore, tokens: MacTokenStore) {
        files = MacFiles(home: home)
        settings = files.read("settings.json", MacSettings.self) ?? MacSettings()
        grants = files.read("grants.json", [MacGrant].self) ?? []
        checked = files.read("checked.json", [String: MacChecked].self) ?? [:]
        ticked = files.read("ticked.json", [String].self) ?? []
        limits = files.read("limits.json", MacLimits.self) ?? MacLimits()
        seen = files.read("seen.json", MacSeen.self) ?? MacSeen()
        let dev = files.read("device.json", MacDevice.self)
        relay = MacRelay(keys: keys, tokens: tokens, device: dev)
    }

    var device: MacDevice? { relay.device }
    var signedIn: Bool { relay.device != nil }

    // MARK: settings

    func setRule(_ feature: String, _ r: MacRule) {
        settings.rules[feature] = r
        save()
    }

    func setOn(_ on: Bool) {
        settings.on = on
        save()
    }

    func setHosts(_ hosts: [String]) {
        settings.hosts = Array(Set(hosts.map { $0.lowercased() })).sorted()
        save()
    }

    /// A folder from the Mac's folder picker. Returns a refusal in plain words, or nil.
    func addFolder(_ url: URL) -> String? {
        if let why = macFolderRefusal(url.path) { return why }
        let real = (url.path as NSString).resolvingSymlinksInPath
        if settings.folders.contains(where: { $0.path == real }) { return nil }
        settings.folders.append(MacFolder(id: "f_" + String(MacCrypto.newId("").prefix(10)).lowercased(), path: real))
        save()
        return nil
    }

    func removeFolder(_ id: String) {
        settings.folders.removeAll { $0.id == id }
        grants.removeAll { $0.target.hasPrefix(id + "/") }
        save()
    }

    func takeBack(grant id: String) {
        grants.removeAll { $0.id == id }
        save()
    }

    func validGrants() -> [MacGrant] { grants.filter { $0.valid(at: now()) } }

    func pausedUntil(_ ws: String) -> Double? { limits.pausedUntil(ws, now: now()) }

    private func save() {
        files.write("settings.json", settings)
        files.write("grants.json", grants)
        files.write("checked.json", checked)
        files.write("ticked.json", ticked)
        files.write("limits.json", limits)
        files.write("seen.json", seen)
        if let d = relay.device { files.write("device.json", d) } else { files.remove("device.json") }
        onChange()
    }

    // MARK: sign-in

    /// Starts the sign-in; `open` shows the relay's page and hands back the callback (ASWebAuthenticationSession).
    func signIn(origin raw: String, name: String, base: String? = nil, open: @escaping (URL) async throws -> URL) async -> String? {
        guard let origin = MacRelay.origin(raw) else { return "This is not a relay address (it starts with https://)." }
        do {
            let s = try await relay.startSignIn(origin: origin, name: name, base: base)
            let back = try await open(s.url)
            _ = try await relay.finishSignIn(s, callback: back, name: name)
            problem = nil
            save()
            startStream()
            return nil
        } catch let e as MacHTTPError {
            return macSignInWords(e)
        } catch {
            return "The sign-in did not finish. Try again."
        }
    }

    func signOut() async {
        streamTask?.cancel()
        streamTask = nil
        await relay.signOut()
        online = false
        places = []
        save()
    }

    // MARK: the stream

    func startStream() {
        guard relay.device != nil, streamTask == nil else { return }
        streamTask = Task { [weak self] in
            var wait: UInt64 = 1
            while !Task.isCancelled {
                guard let self else { return }
                do {
                    try await self.relay.live(lastEventId: self.lastEventId) { ev in await self.handle(ev) }
                    wait = 1
                } catch let e as MacHTTPError where e.status == 401 && e.code == "unauthorized" {
                    self.online = false
                    self.problem = "Signed out by the relay. Sign in again."
                    self.relay.tokens.write(nil)
                    self.relay.device = nil
                    self.save()
                    self.streamTask = nil
                    return
                } catch {
                    self.problem = nil
                }
                self.online = false
                self.onChange()
                try? await Task.sleep(nanoseconds: wait * 1_000_000_000)
                wait = min(wait * 2, 60)
            }
        }
    }

    func handle(_ ev: MacRelay.Event) async {
        if !online { online = true; onChange() }
        if let id = ev.id { lastEventId = id }
        guard let o = try? JSONSerialization.jsonObject(with: Data(ev.data.utf8)) else { return }
        switch ev.event {
        case "places": takePlaces(MacPlace.parse(o))
        case "mac": if let d = o as? [String: Any] { await request(d) }
        default: break
        }
    }

    func refreshPlaces() async {
        if let p = try? await relay.places() { takePlaces(p) }
    }

    func takePlaces(_ p: [MacPlace]) {
        places = p
        for place in p {
            guard var c = checked[place.id] else { continue }
            if let k = place.signKey, MS.b64urlEncode(k) != c.key {
                c.keyChanged = true
            } else if place.signKey != nil {
                c.keyChanged = false
            }
            if let env = place.seal, let key = MS.b64urlDecodeStrict(c.key),
               let st = try? MacCrypto.readWorkspaceSeal(env, ws: place.id, signKey: key), st.createdMs > c.sealCreated {
                c.sealCreated = st.createdMs
                c.seal = MS.b64urlEncode(st.seal)
                c.nameNow = st.name == c.name ? "" : st.name
            }
            checked[place.id] = c
        }
        save()
    }

    /// Ticked and checked with the same key: requests from it are taken.
    func usable(_ ws: String) -> Bool {
        guard ticked.contains(ws), let c = checked[ws], !c.keyChanged else { return false }
        return true
    }

    // MARK: ticking and the key check

    /// The person ticked a workspace. A workspace checked before with the same key is ticked at once; otherwise the
    /// key check starts (code A is then typed here).
    func tick(_ ws: String) async -> String? {
        guard let place = places.first(where: { $0.id == ws }) else { return "This workspace is not offered now." }
        guard let key = place.signKey else { return "This workspace has no key yet. Open orch there once and try again." }
        if let c = checked[ws], c.key == MS.b64urlEncode(key), !c.keyChanged {
            return await setTicked(ticked + [ws])
        }
        return await startCheck(place, key: key)
    }

    /// A new key check for a workspace (Check Again, Start Again). The old check and the tick stay until the new
    /// code A matches, so a typo changes nothing.
    func recheck(_ ws: String) async -> String? {
        rounds[ws] = nil
        guard let place = places.first(where: { $0.id == ws }) else { return "This workspace is not offered now." }
        guard let key = place.signKey else { return "This workspace has no key yet. Open orch there once and try again." }
        return await startCheck(place, key: key)
    }

    func untick(_ ws: String) async {
        _ = await setTicked(ticked.filter { $0 != ws })
    }

    private func setTicked(_ list: [String]) async -> String? {
        let l = Array(NSOrderedSet(array: list)) as? [String] ?? list
        do {
            try await relay.tick(l)
            ticked = l
            save()
            return nil
        } catch let e as MacHTTPError where e.code == "not_reachable" {
            return "This workspace cannot use this Mac now (the relay admin or the workspace turned it off)."
        } catch {
            return "The relay did not answer. Try again."
        }
    }

    private func startCheck(_ place: MacPlace, key: [UInt8]) async -> String? {
        guard let d = relay.device, let mine = try? relay.keys.signKey() else { return "Sign in first." }
        let round = "kr_" + String(MacCrypto.newId("").suffix(26))
        let nm = MacCrypto.random32()
        let commit = MacCrypto.commit(round: round, macKey: mine.publicKey, wsKey: key, nm: nm)
        do {
            try await relay.post(envelope: try checkEnvelope(d: d, ws: place.id, round: round, step: "commit", value: commit))
        } catch {
            return "The relay did not take the check. Try again."
        }
        rounds[place.id] = MacRound(id: round, ws: place.id, name: place.name, wsKey: key, nm: nm, started: now())
        onChange()
        return nil
    }

    private func checkEnvelope(d: MacDevice, ws: String, round: String, step: String, value: [UInt8]) throws -> [String: Any] {
        let id = MacCrypto.newId("mk_")
        let signed = "{\"v\":1,\"id\":\(MacCrypto.jstr(id)),\"from\":\(MacCrypto.jstr(d.device)),\"to\":\(MacCrypto.jstr(ws)),"
            + "\"type\":\"mac_check\",\"round\":\(MacCrypto.jstr(round)),\"step\":\(MacCrypto.jstr(step)),"
            + "\"value\":\(MacCrypto.jstr(MS.b64urlEncode(value))),\"created_ms\":\(Int64(now() * 1000))}"
        return try MacCrypto.envelopeV2(signed: Array(signed.utf8), purpose: "msg", key: try relay.keys.signKey())
    }

    /// The workspace's nonce came (a mac.check request): reveal ours, work out both codes, wait for code A.
    private func checkNonce(_ ws: String, round: String, nw: [UInt8]) async {
        guard var r = rounds[ws], r.id == round, r.state == .waiting, nw.count == 32, let d = relay.device,
              let mine = try? relay.keys.signKey() else { return }
        guard now() - r.started < 600 else { r.state = .failed("ran_out"); rounds[ws] = r; onChange(); return }
        do {
            try await relay.post(envelope: try checkEnvelope(d: d, ws: ws, round: round, step: "reveal", value: r.nm))
        } catch {
            r.state = .failed("relay")
            rounds[ws] = r
            onChange()
            return
        }
        let t = MacCrypto.transcript(round: round, wsKey: r.wsKey, macKey: mine.publicKey, nm: r.nm, nw: nw)
        r.codeA = MacCrypto.code("A", transcript: t)
        r.codeB = MacCrypto.code("B", transcript: t)
        r.state = .typeA
        rounds[ws] = r
        onChange()
    }

    /// The person typed code A. True when it matches: the workspace is checked and ticked, code B is shown.
    func enterCodeA(_ ws: String, _ typed: String) async -> Bool {
        guard var r = rounds[ws], r.state == .typeA else { return false }
        let digits = typed.filter(\.isNumber)
        guard digits == r.codeA else {
            r.state = .failed("no_match")  // the round is spent; a new tick starts a new one
            rounds[ws] = r
            onChange()
            return false
        }
        var c = MacChecked(ws: ws, key: MS.b64urlEncode(r.wsKey), short: MacCrypto.shortFingerprint(ed25519: r.wsKey), name: r.name, checked: now())
        if let env = places.first(where: { $0.id == ws })?.seal, let st = try? MacCrypto.readWorkspaceSeal(env, ws: ws, signKey: r.wsKey) {
            c.name = st.name
            c.seal = MS.b64urlEncode(st.seal)
            c.sealCreated = st.createdMs
        }
        checked[ws] = c
        r.state = .showB
        rounds[ws] = r
        save()
        _ = await setTicked(ticked + [ws])
        return true
    }

    func endRound(_ ws: String) {
        rounds[ws] = nil
        onChange()
    }

    // MARK: requests

    private func request(_ ev: [String: Any]) async {
        guard let d = relay.device, let id = ev["id"] as? String, let from = ev["from"] as? String, let action = ev["action"] as? String else { return }
        let env = ev["envelope"]
        // whose key: a running key check for mac.check, else the checked key of a ticked workspace
        let key: [UInt8]
        if action == "mac.check" {
            guard let r = rounds[from], r.state == .waiting else { return }
            key = r.wsKey
        } else {
            guard usable(from), let c = checked[from], let k = MS.b64urlDecodeStrict(c.key) else { return }  // never taken: it runs out
            key = k
        }
        let m: [String: MS.JSON]
        do {
            (_, m) = try MacCrypto.verifyV1(env, purpose: "msg", pub: key)
        } catch {
            return
        }
        guard Set(m.keys) == ["v", "id", "from", "to", "type", "action", "created_ms", "expires_ms", "sealed"], m["v"]?.int == 1,
              m["id"]?.string == id, MacCrypto.isId(id, "mq_"), m["from"]?.string == from, m["to"]?.string == d.device,
              m["type"]?.string == "mac", m["action"]?.string == action, macActions.contains(action),
              let created = m["created_ms"]?.int, let expires = m["expires_ms"]?.int, let sealed = m["sealed"]?.object else { return }
        let nowMs = Int64(now() * 1000)
        guard nowMs <= expires + 30_000, created <= nowMs + 300_000, expires > created, expires <= created + 120_000 else { return }
        if seen.seen(from, id, now: now()) { return }
        files.write("seen.json", seen)
        // the sealed body: inline, or a file fetched before the ack
        var bytes: [UInt8]
        if let inline = sealed["inline"]?.string, sealed.count == 1, let b = MS.b64urlDecodeStrict(inline) {
            bytes = b
        } else if let blob = sealed["blob_id"]?.string, let size = sealed["size"]?.int, let sha = sealed["sha256"]?.string, sealed.count == 3 {
            guard let b = try? await relay.blob(blob), b.count == Int(size), MacCrypto.hex(MacCrypto.sha256(b)) == sha else { return }
            bytes = b
        } else {
            return
        }
        let plain: [UInt8]
        do {
            plain = try MacCrypto.open(bytes, key: try relay.keys.sealKey(),
                                       info: MacCrypto.info(direction: "req", id: id, from: from, to: d.device, action: action))
        } catch {
            return  // locked (the seal key works only while unlocked) or not for us: not taken, it runs out
        }
        bytes = []
        guard let (json, file) = try? MacCrypto.unframe(plain), let inner = try? MS.readStrictJSON(json), inner["v"]?.int == 1 else { return }
        guard (try? await relay.ack(id)) == true else { return }
        let args = inner["args"]?.object ?? [:]
        if action == "mac.check" {
            if let round = args["round"]?.string, let nw = args["nw"]?.string.flatMap(MS.b64urlDecodeStrict) {
                await checkNonce(from, round: round, nw: nw)
            }
            return
        }
        let wsName = checked[from]?.name ?? from
        let ticket = inner["ticket"]?.object
        let req = MacRequest(id: id, ws: from, wsName: wsName, action: action, ticket: ticket?["id"]?.string ?? "",
                             ticketTitle: ticket?["title"]?.string ?? "", run: inner["run"]?.string ?? "", args: args, file: file)
        if action == "mac.cancel" {
            // only the workspace that sent a request may end it
            if let target = args["request"]?.string, MacCrypto.isId(target, "mq_") {
                if let done = cards[target] {
                    if cardWs[target] == from { closeCard(target); done(.cancelled) }
                } else {
                    let t = now()
                    cancelled = cancelled.filter { t - $0.value < 86400 }
                    if cancelled.keys.filter({ $0.hasPrefix(from + " ") }).count < 50 { cancelled[from + " " + target] = t }
                }
            }
            return
        }
        await take(req)
    }

    private func take(_ r: MacRequest) async {
        // every text a card or Activity shows must be plain: refused otherwise, never shown in another form
        let idOK = { (s: String, p: String) in s.isEmpty || (s.hasPrefix(p) && s.count <= 40 && s.dropFirst(p.count).allSatisfy { $0.isASCII && ($0.isLetter || $0.isNumber) }) }
        if macCleanArg(r.ticketTitle) == nil || !idOK(r.ticket, "t_") || !idOK(r.run, "r_") || !macArgsPlain(.object(r.args)) {
            let line = MacActivity(at: now(), ws: r.ws, wsName: r.wsName, ticket: r.ticket, ticketTitle: "", action: r.action,
                                   what: "", outcome: "refused", decided: "rule", reason: "bad_args")
            await answer(r, status: "refused", decided: "rule", reason: "bad_args", line: line)
            return
        }
        let t = macTarget(action: r.action, args: r.args, folders: settings.folders)
        var line = MacActivity(at: now(), ws: r.ws, wsName: r.wsName, ticket: r.ticket, ticketTitle: r.ticketTitle, action: r.action,
                               what: t.what, outcome: "", decided: "")
        if cancelled.removeValue(forKey: r.ws + " " + r.id) != nil {
            line.outcome = "cancelled"; line.decided = "rule"
            await answer(r, status: "cancelled", decided: "rule", reason: "cancelled", line: line)
            return
        }
        let c = checked[r.ws]!
        let runKey = r.ws + " " + r.run
        let decision = macDecide(action: r.action, settings: settings, grants: grants, ws: r.ws, wsKey: c.short, ticket: r.ticket,
                                 target: t.target, host: t.host, runRead: runRead.contains(runKey), now: now())
        if case let .refuse(decided, reason) = decision {
            await answer(r, status: "refused", decided: decided, reason: reason, line: line)
            return
        }
        if let why = limits.take(ws: r.ws, now: now(), openCards: cards.count, wantsCard: decision == .ask) {
            files.write("limits.json", limits)
            line.reason = why
            await answer(r, status: "refused", decided: "rule", reason: why, line: line)
            return
        }
        files.write("limits.json", limits)
        var decided = "rule"
        if case let .allow(d) = decision { decided = d }
        if decision == .ask {
            let preview = r.action == "mac.screenshot" ? await actions?.preview(r) : nil
            let ask = MacAsk(request: r.id, ws: r.ws, wsName: c.name, wsShort: c.short, nameChanged: !c.nameNow.isEmpty, ticket: r.ticket,
                             ticketTitle: r.ticketTitle, action: r.action, what: t.what,
                             canAlways: !r.ticket.isEmpty && r.action != "mac.clipboard_set", preview: preview,
                             text: r.action == "mac.clipboard_set" ? (r.args["text"]?.string ?? "") : "")
            let a = await withCheckedContinuation { (k: CheckedContinuation<MacAnswer, Never>) in
                var finished = false
                let done: (MacAnswer) -> Void = { [weak self] a in
                    guard !finished else { return }
                    finished = true
                    self?.cards[r.id] = nil
                    self?.cardWs[r.id] = nil
                    k.resume(returning: a)
                }
                cards[r.id] = done
                cardWs[r.id] = r.ws
                showCard(ask, done)
                Task { @MainActor [weak self] in
                    try? await Task.sleep(nanoseconds: 300 * 1_000_000_000)
                    if self?.cards[r.id] != nil { self?.closeCard(r.id); done(.expired) }
                }
            }
            switch a {
            case .once: decided = "once"
            case .always:
                decided = "always"
                grants.append(MacGrant(id: MacCrypto.newId("g_"), ws: r.ws, wsName: c.name, wsKey: c.short, ticket: r.ticket,
                                       ticketTitle: r.ticketTitle, action: r.action, target: t.target, made: now()))
                save()
            case .no:
                if limits.said(no: r.ws, now: now()) {
                    notify("\(c.name) asked too often. It is paused for 15 minutes.")
                }
                files.write("limits.json", limits)
                line.decided = "person"
                await answer(r, status: "refused", decided: "once", reason: "no", line: line)
                return
            case .expired:
                await answer(r, status: "expired", decided: "rule", reason: "no_answer", line: line)
                return
            case .cancelled:
                await answer(r, status: "cancelled", decided: "rule", reason: "cancelled", line: line)
                return
            }
        }
        // allowed: run it
        if macReadingActions.contains(r.action) { runRead.insert(r.ws + " " + r.run) }
        let result: MacActionResult
        if r.action == "mac.status" {
            result = MacActionResult(status: "done", json: Array("{\"present\":\(MacCrypto.jstr(macPresence()))}".utf8))
        } else if let h = actions {
            result = await h.run(r)
        } else {
            result = .failed("not_available")
        }
        await answer(r, status: result.status, decided: decided, reason: result.reason, line: line, result: result)
    }

    /// Sign (and seal) the answer, send it, write the Activity line.
    private func answer(_ r: MacRequest, status: String, decided: String, reason: String, line: MacActivity, result: MacActionResult? = nil) async {
        var l = line
        l.outcome = status
        if l.decided.isEmpty { l.decided = decided }
        if l.reason.isEmpty { l.reason = reason }
        files.log(l)
        onChange()
        guard let d = relay.device, let c = checked[r.ws] else { return }
        let id = MacCrypto.newId("ma_")
        var sealedJSON = ""
        if let result, status == "done" || status == "failed" {
            guard let seal = MS.b64urlDecodeStrict(c.seal), MacCrypto.isUncompressedOnCurve(seal) else { return }
            let plain = MacCrypto.frame(json: result.json, file: result.file)
            guard let sealed = try? MacCrypto.seal(plain, to: seal, info: MacCrypto.info(direction: "res", id: id, from: d.device, to: r.ws, action: r.action)) else { return }
            if plain.count <= MacCrypto.inlineMax {
                sealedJSON = "{\"inline\":\(MacCrypto.jstr(MS.b64urlEncode(sealed)))}"
            } else {
                guard let up = try? await relay.upload(sealed), let b = up["blob_id"] as? String else { return }
                sealedJSON = "{\"blob_id\":\(MacCrypto.jstr(b)),\"size\":\(sealed.count),\"sha256\":\(MacCrypto.jstr(MacCrypto.hex(MacCrypto.sha256(sealed))))}"
            }
        }
        let word = reason.lowercased().filter { ($0 >= "a" && $0 <= "z") || $0 == "_" }.prefix(40)
        var signed = "{\"v\":1,\"id\":\(MacCrypto.jstr(id)),\"from\":\(MacCrypto.jstr(d.device)),\"to\":\(MacCrypto.jstr(r.ws)),"
            + "\"type\":\"mac_result\",\"reply_to\":\(MacCrypto.jstr(r.id)),\"status\":\(MacCrypto.jstr(status)),"
            + "\"created_ms\":\(Int64(now() * 1000)),\"decided\":\(MacCrypto.jstr(decided))"
        if !word.isEmpty { signed += ",\"reason\":\(MacCrypto.jstr(String(word)))" }
        if !sealedJSON.isEmpty { signed += ",\"sealed\":\(sealedJSON)" }
        signed += "}"
        guard let env = try? MacCrypto.envelopeV2(signed: Array(signed.utf8), purpose: "msg", key: try relay.keys.signKey()) else { return }
        try? await relay.post(envelope: env)
    }

    /// The UI's card buttons call this (or the card's own timer).
    func answerCard(_ request: String, _ a: MacAnswer) {
        cards[request]?(a)
    }

    var openCards: Int { cards.count }
}

/// Plain words for a sign-in that did not work.
func macSignInWords(_ e: MacHTTPError) -> String {
    switch e.code {
    case "devices_off": return "Your relay admin turned off new devices for your account."
    case "blocked": return "Your relay admin blocked this Mac. Ask them to unblock it."
    case "other_person": return "This Mac is signed in for another person. Sign that person out first."
    case "rate_limited": return "Too many sign-ins from here. Try again in an hour."
    case "invalid_grant": return "The sign-in did not finish. Try again."
    default: return "The relay did not answer (\(e.status)). Check the address and try again."
    }
}
