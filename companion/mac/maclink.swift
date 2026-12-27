import AppKit
import Foundation

// A person's Mac (ORCH-4451): sign-in, the workspaces the person ticks after the key check, the stream, the rules,
// the ask card and Activity. The relay only passes sealed messages on; the Mac decides. Design note ORCH-4449 §1-§6.
// The actions themselves (screenshot, files, …) plug in through MacActionHandler (macconnect.swift); this file answers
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
    var text: String = ""  // shown whole on the card: mac.clipboard_set's text (plain, at most 1024 characters), mac.open_url's link
    var session: MacSessionAsk? = nil  // mac.session (ORCH-4580): minutes, apps, sites, why
    var opens = ""  // mac.open_file: "app", "file" or "reveal" (the card's question and row)
}

/// Runs the steps and reads of a running session (ORCH-4580 step 3).
protocol MacControlHandler: AnyObject {
    func run(_ r: MacRequest, _ s: MacSession, core: MacSessionCore) async -> MacActionResult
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
    /// Why this Mac cannot do it whatever the person says (nil: it can). Said before a card comes, so it holds
    /// nothing about the Mac's files, apps or windows.
    func refusal(_ r: MacRequest) async -> MacActionResult?
    /// A screenshot under Ask is taken first and shown on the card; Send sends exactly this picture.
    func preview(_ r: MacRequest) async -> MacActionResult
    /// `still` says why it may no longer run (nil: it may); asked again when the work really starts, not when it is queued.
    func run(_ r: MacRequest, still: @escaping @MainActor () -> String?) async -> MacActionResult
}

/// `mac.open_file` opens an app, a file put earlier, or shows a file in Finder (in the order `MacActions.openFile` looks).
func macOpens(_ args: [String: MS.JSON]) -> String {
    args["put_id"]?.string != nil ? "file" : args["app"]?.string != nil ? "app" : args["reveal"]?.object != nil ? "reveal" : ""
}

/// What the person sees about a request on the card and in Activity, and what an Always grant binds to. `putPath`
/// gives the path of a file put earlier (by its put id).
func macTarget(action: String, args: [String: MS.JSON], folders: [MacFolder],
               putPath: (String) -> String? = { _ in nil }) -> (target: String, what: String, host: String?) {
    let inFolder = { (f: String, p: String) in
        (folders.first { $0.id == f }.map { ($0.path as NSString).abbreviatingWithTildeInPath } ?? "an unknown folder") + (p.isEmpty ? "" : " › " + p)
    }
    switch action {
    case "mac.open_file":
        switch macOpens(args) {
        case "file":
            let id = args["put_id"]?.string ?? ""
            let name = putPath(id).map { ($0 as NSString).lastPathComponent }
            return ("put/" + id, name.map { "Downloads › From orch › " + $0 } ?? "a file that is no longer known here", nil)
        case "app":
            // the name and place Launch Services knows, never the helper's words
            let raw = args["app"]?.string ?? ""
            guard let b = macCleanBundle(raw), let u = NSWorkspace.shared.urlForApplication(withBundleIdentifier: b) else {
                return ("app/" + raw.lowercased(), "\(raw) (not on this Mac)", nil)
            }
            return ("app/" + b, "\(macAppName(b)) (\((u.path as NSString).deletingLastPathComponent))", nil)
        case "reveal":
            let r = args["reveal"]?.object ?? [:]
            let f = r["folder"]?.string ?? "", p = r["path"]?.string ?? ""
            return ("reveal/" + f + "/" + p, inFolder(f, p), nil)
        default: return ("", "", nil)
        }
    case "mac.open_url":
        let u = args["url"]?.string ?? ""
        let host = URL(string: u)?.host?.lowercased()
        return (host ?? "", host ?? u, host)
    case "mac.files_list" where args["folder"] == nil:
        return ("", "the folders you picked", nil)
    case "mac.files_list", "mac.files_find", "mac.files_read", "mac.files_get":
        let f = args["folder"]?.string ?? ""
        let p = action == "mac.files_find" ? "“\(args["words"]?.string ?? "")”" : args["path"]?.string ?? ""
        return (f + "/" + p, inFolder(f, p), nil)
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
    var actions: MacActionHandler?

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
    private var asking: Set<String> = []  // requests that show a card or are about to (the "3 cards at once" limit)
    private var sessionWork: Task<Void, Never>?  // steps and reads of a session run one after another
    private var sentTicks: Set<String>?  // the ticks the relay was last sent
    private var unticks: [String: Int] = [:]  // workspace -> how often it was unticked (a tick under way sees it)
    private var signOuts = 0
    private(set) var runRead: MacRunReads
    private var sessionCards: Set<String> = []  // open mac.session cards (closed when the rule goes Off)

    // wave 2: a watched session (ORCH-4580, design note ORCH-4660 §2)
    let session = MacSessionCore()
    private(set) lazy var watch = MacSessionWatch(core: session)
    let clipboard = MacClipboardAside()
    weak var control: MacControlHandler?
    /// What the session asks of this Mac (the real one; `--mac-agent` tests put in a test Mac)
    var sys = MacSystem.real
    /// UI: the frame and bar of a running session (nil = none), and the Resume offer after the owner's own stop
    var showSession: (MacSession?) -> Void = { _ in }
    var showStopped: (MacSession, MacStop) -> Void = { _, _ in }
    /// True only once the frame and bar are wired (`showSession` shows the sign): no session starts without it
    var signReady = false

    /// UI hooks
    var onChange: () -> Void = {}
    var showCard: (MacAsk, @escaping (MacAnswer) -> Void) -> Void = { _, done in done(.no) }
    var closeCard: (String) -> Void = { _ in }
    var notify: (String) -> Void = { _ in }
    var now: () -> Double = { Date().timeIntervalSince1970 }
    /// The path of a file put on this Mac earlier (for the card of `mac.open_file`)
    var putPath: (String) -> String? = { _ in nil }

    init(home: URL, keys: MacKeyStore, tokens: MacTokenStore) {
        files = MacFiles(home: home)
        settings = files.read("settings.json", MacSettings.self) ?? MacSettings()
        grants = files.read("grants.json", [MacGrant].self) ?? []
        checked = files.read("checked.json", [String: MacChecked].self) ?? [:]
        ticked = files.read("ticked.json", [String].self) ?? []
        limits = files.read("limits.json", MacLimits.self) ?? MacLimits()
        seen = files.read("seen.json", MacSeen.self) ?? MacSeen()
        runRead = files.read("runread.json", MacRunReads.self) ?? MacRunReads()
        let dev = files.read("device.json", MacDevice.self)
        relay = MacRelay(keys: keys, tokens: tokens, device: dev)
        let puts = MacPuts(home: home)
        putPath = { puts.path($0) }
        if let dev {
            if let last = files.read("lastdevice.json", [String].self), last != [dev.device] { newDevice(dev.device) }
            files.write("lastdevice.json", [dev.device])
        }
        session.onStop = { [weak self] s, reason in self?.sessionStopped(s, reason) }
    }

    var device: MacDevice? { relay.device }
    var signedIn: Bool { relay.device != nil }

    // MARK: settings

    func setRule(_ feature: String, _ r: MacRule) {
        settings.rules[feature] = macAskOnlyFeatures.contains(feature) && r == .allowed ? .ask : r
        save()
        if feature == "control", r == .off {
            endSession(.gone)
            for id in sessionCards { closeCard(id); cards[id]?(.cancelled) }
        }
    }

    func setOn(_ on: Bool) {
        settings.on = on
        save()
        if !on {
            endSession(.gone)
            endCards()
        }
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
        grants.removeAll { $0.target.hasPrefix(id + "/") || $0.target.hasPrefix("reveal/" + id + "/") }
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
            _ = try await relay.finishSignIn(s, callback: back, name: name) { self.newDevice($0) }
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

    /// The same person keeps the device id, so the ticks and checks stay. Another id means another person (or another
    /// relay): nothing the last one ticked, checked or allowed for a ticket counts (ORCH-4851).
    private func newDevice(_ id: String) {
        guard files.read("lastdevice.json", [String].self) != [id] else { return }
        signOuts += 1
        ticked = []
        checked = [:]
        grants = []
        rounds = [:]
        places = []
        sentTicks = nil
        lastEventId = nil
        files.write("ticked.json", ticked)
        files.write("checked.json", checked)
        files.write("grants.json", grants)
        files.write("lastdevice.json", [id])
    }

    /// End the open cards (of one workspace): what they ask for can no longer be allowed.
    private func endCards(of ws: String? = nil) {
        for id in Array(cards.keys) where ws == nil || cardWs[id] == ws { closeCard(id); cards[id]?(.cancelled) }
    }

    func signOut() async {
        signOuts += 1
        endSession(.gone)
        endCards()
        streamTask?.cancel()
        streamTask = nil
        await relay.signOut()
        online = false
        places = []
        sentTicks = nil
        save()
    }

    /// The relay no longer knows this Mac. A running session ends too: the "Helper is using your Mac" sign and the input
    /// listener must not stay on for a helper that can do nothing any more (ORCH-5174).
    func signedOutByRelay() {
        endSession(.gone)
        for id in sessionCards { closeCard(id); cards[id]?(.cancelled) }
        online = false
        problem = "Signed out by the relay. Sign in again."
        relay.tokens.write(nil)
        relay.device = nil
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
                    self.signedOutByRelay()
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
                if session.sessionWs == place.id { endSession(.gone) }
                endCards(of: place.id)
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
        // a ticked workspace that is in reach again: the relay lost its tick while it was away, so tell it once
        let want = Set(ticked).intersection(p.map(\.id))
        if want != sentTicks, p.contains(where: { !$0.ticked && usable($0.id) }) {
            Task { [weak self] in
                guard let self else { return }
                _ = await self.sendTicks(self.ticked)
            }
        }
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
            return await addTick(ws)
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

    /// Counts here at once, also when the relay does not answer (it gets the list with the next tick or untick).
    func untick(_ ws: String) async {
        if session.sessionWs == ws { endSession(.gone) }
        unticks[ws, default: 0] += 1
        ticked.removeAll { $0 == ws }
        save()
        endCards(of: ws)
        if places.isEmpty { await refreshPlaces() }
        _ = await sendTicks(ticked)
    }

    private func addTick(_ ws: String) async -> String? {
        let before = ticked
        let (gen, all) = (unticks[ws, default: 0], signOuts)
        if let why = await sendTicks(before.filter { $0 != ws } + [ws]) { return why }
        // the last word of the person counts: an untick or a sign-out while the relay answered is never undone
        guard all == signOuts else { return "Sign in first." }
        guard gen == unticks[ws, default: 0] else {
            _ = await sendTicks(ticked)
            return "This workspace was unticked in the meantime."
        }
        let changed = ticked != before
        if !ticked.contains(ws) { ticked.append(ws) }
        save()
        if changed { _ = await sendTicks(ticked) }
        return nil
    }

    /// Tell the relay the ticked workspaces that are in reach now: it refuses the whole list when one is not
    /// (ORCH-4851). The others stay ticked here and go with the list when they are back.
    private func sendTicks(_ list: [String]) async -> String? {
        let reach = Set(places.map(\.id))
        let l = list.filter(reach.contains)
        sentTicks = Set(l)
        do {
            try await relay.tick(l)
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
        // ticked first: code B would let the workspace count this Mac as checked although nothing is ticked
        if await addTick(ws) != nil {
            guard rounds[ws]?.id == r.id else { return false }
            r.state = .failed("relay")
            rounds[ws] = r
            onChange()
            return false
        }
        guard rounds[ws]?.id == r.id else {  // the check was ended or started anew while the relay answered
            if checked[ws] == nil { await untick(ws) }
            return false
        }
        // another key: what was always allowed was allowed to the old one (a grant holds only its first characters)
        if checked[ws]?.key != c.key { grants.removeAll { $0.ws == ws } }
        checked[ws] = c
        r.state = .showB
        rounds[ws] = r
        save()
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
        // on its own, so the stream is read on while a card is open: a cancel, another workspace's request and a
        // session's end come through (ORCH-4851)
        if inOrder.contains(action) {
            let before = sessionWork
            sessionWork = Task { [weak self] in
                await before?.value
                await self?.take(req)
            }
        } else {
            Task { [weak self] in await self?.take(req) }
        }
    }

    /// Steps and reads of a session run in the order they came; its end never waits for them.
    private let inOrder: Set<String> = ["mac.control", "mac.screen_read"]

    private func take(_ r: MacRequest) async {
        // every text a card or Activity shows must be plain: refused otherwise, never shown in another form
        let idOK = { (s: String, p: String) in s.isEmpty || (s.hasPrefix(p) && s.count <= 40 && s.dropFirst(p.count).allSatisfy { $0.isASCII && ($0.isLetter || $0.isNumber) }) }
        if macCleanArg(r.ticketTitle) == nil || !idOK(r.ticket, "t_") || !idOK(r.run, "r_") || !macArgsPlain(.object(r.args)) {
            let line = MacActivity(at: now(), ws: r.ws, wsName: r.wsName, ticket: r.ticket, ticketTitle: "", action: r.action,
                                   what: "", outcome: "refused", decided: "rule", reason: "bad_args")
            await answer(r, status: "refused", decided: "rule", reason: "bad_args", line: line)
            return
        }
        let t = macTarget(action: r.action, args: r.args, folders: settings.folders, putPath: putPath)
        var line = MacActivity(at: now(), ws: r.ws, wsName: r.wsName, ticket: r.ticket, ticketTitle: r.ticketTitle, action: r.action,
                               what: t.what, outcome: "", decided: "")
        let link = r.action == "mac.open_url" ? (r.args["url"]?.string ?? "") : ""
        if !macLinkWhole(link).isEmpty { line.what = macLinkLine(link) }  // the host alone hides what left with it
        if cancelled.removeValue(forKey: r.ws + " " + r.id) != nil {
            line.outcome = "cancelled"; line.decided = "rule"
            await answer(r, status: "cancelled", decided: "rule", reason: "cancelled", line: line)
            return
        }
        if r.action == "mac.session" { await takeSession(r, line: line); return }
        if macSessionActions.contains(r.action) { await takeInSession(r, line: line); return }
        guard let c = checked[r.ws] else { return }  // signed out since it came
        if !signedIn || !usable(r.ws) {  // unticked since it came
            await answer(r, status: "refused", decided: "off", reason: "off", line: line)
            return
        }
        let decision = macDecide(action: r.action, settings: settings, grants: grants, ws: r.ws, wsKey: c.short, ticket: r.ticket,
                                 target: t.target, host: t.host, runRead: runRead.has(r.ws, r.run, now: now()), now: now())
        if case let .refuse(decided, reason) = decision {
            await answer(r, status: "refused", decided: decided, reason: reason, line: line)
            return
        }
        if let why = limits.take(ws: r.ws, now: now(), openCards: asking.count, wantsCard: decision == .ask) {
            files.write("limits.json", limits)
            line.reason = why
            await answer(r, status: "refused", decided: "rule", reason: why, line: line)
            return
        }
        files.write("limits.json", limits)
        if decision == .ask { asking.insert(r.id) }  // counted from here on: nothing below may let a fourth card in
        if let no = await actions?.refusal(r) {
            asking.remove(r.id)
            await answer(r, status: no.status, decided: "rule", reason: no.reason, line: line, result: no)
            return
        }
        var decided = "rule"
        if case let .allow(d) = decision { decided = d }
        var taken: MacActionResult?  // the screenshot on the card (or why there is none)
        if decision == .ask {
            if let why = noLonger(r, key: c.key) {
                asking.remove(r.id)
                await answer(r, status: "refused", decided: "off", reason: why, line: line)
                return
            }
            if r.action == "mac.screenshot" { taken = await actions?.preview(r) }
            let preview = taken?.status == "done" ? taken?.file : nil
            let ask = MacAsk(request: r.id, ws: r.ws, wsName: c.name, wsShort: c.short, nameChanged: !c.nameNow.isEmpty, ticket: r.ticket,
                             ticketTitle: r.ticketTitle, action: r.action, what: t.what,
                             canAlways: !r.ticket.isEmpty && !macNoAlways.contains(r.action) && !(r.action == "mac.open_file" && t.target.isEmpty),
                             preview: preview, text: r.action == "mac.clipboard_set" ? (r.args["text"]?.string ?? "") : macLinkWhole(link),
                             opens: r.action == "mac.open_file" ? macOpens(r.args) : "")
            let a = await askCard(ask, ws: r.ws)
            asking.remove(r.id)
            // the card may have waited minutes: what the person turned off meanwhile stays off
            if a == .once || a == .always, let why = noLonger(r, key: c.key) {
                await answer(r, status: "refused", decided: "off", reason: why, line: line)
                return
            }
            switch a {
            case .once: decided = "once"
            case .always where !ask.canAlways: decided = "once"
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
        // allowed: run it (what the person turned off since it was decided stays off)
        if let why = noLonger(r, key: c.key) {
            await answer(r, status: "refused", decided: "off", reason: why, line: line)
            return
        }
        let reads = macReadingActions.contains(r.action)
        if reads { noteRead(r.ws, r.run) }
        let result: MacActionResult
        if r.action == "mac.status" {
            result = MacActionResult(status: "done", json: Array("{\"present\":\(MacCrypto.jstr(macPresence()))}".utf8))
        } else if let taken {
            result = taken  // the picture the person saw, never a new one
        } else if let h = actions {
            result = await h.run(r) { [weak self] in self.map { $0.noLonger(r, key: c.key) } ?? "off" }
        } else {
            result = .failed("not_available")
        }
        // turned off or unticked while it read: what it read stays here
        if reads, let why = noLonger(r, key: c.key) {
            await answer(r, status: "refused", decided: "off", reason: why, line: line)
            return
        }
        if result.status == "refused" { decided = result.reason == "off" ? "off" : "rule" }  // the person said yes, a guard of the action said no
        await answer(r, status: result.status, decided: decided, reason: result.reason, line: line, result: result)
    }

    /// This run read something from the Mac: written down before the action runs, so a restart does not forget it.
    func noteRead(_ ws: String, _ run: String) {
        runRead.note(ws, run, now: now())
        files.write("runread.json", runRead)
    }

    /// Why a request may not run any more after its card was answered (nil: it may).
    private func noLonger(_ r: MacRequest, key: String) -> String? {
        guard signedIn, settings.on, usable(r.ws), checked[r.ws]?.key == key,
              let f = macFeature(for: r.action), settings.rule(f) != .off else { return "off" }
        return nil
    }

    /// Show a card and wait for the person (at most 5 minutes, then expired).
    private func askCard(_ ask: MacAsk, ws: String) async -> MacAnswer {
        // the cancel came while the card was made ready (a screenshot is taken first)
        if cancelled.removeValue(forKey: ws + " " + ask.request) != nil { return .cancelled }
        guard signedIn else { return .cancelled }
        return await withCheckedContinuation { (k: CheckedContinuation<MacAnswer, Never>) in
            var finished = false
            let id = ask.request
            let done: (MacAnswer) -> Void = { [weak self] a in
                guard !finished else { return }
                finished = true
                self?.cards[id] = nil
                self?.cardWs[id] = nil
                k.resume(returning: a)
            }
            cards[id] = done
            cardWs[id] = ws
            showCard(ask, done)
            Task { @MainActor [weak self] in
                try? await Task.sleep(nanoseconds: 300 * 1_000_000_000)
                if self?.cards[id] != nil { self?.closeCard(id); done(.expired) }
            }
        }
    }

    // MARK: wave 2: the session (ORCH-4580)

    /// `mac.session`: the person's rule (Off / Ask), the checks, the owner's slot or the card, then the session starts.
    private func takeSession(_ r: MacRequest, line: MacActivity) async {
        var line = line
        guard let c = checked[r.ws] else { return }
        let refuse = { (decided: String, why: String, l: MacActivity) async in
            await self.answer(r, status: "refused", decided: decided, reason: why, line: l)
        }
        guard settings.on, let f = macFeature(for: "mac.session"), settings.rule(f) != .off else {
            await refuse("off", "off", line); return
        }
        let ask: MacSessionAsk
        switch macSessionAsk(r.args) {
        case let .success(a): ask = a
        case let .failure(e): line.reason = e.rawValue; await refuse("rule", e.rawValue, line); return
        }
        line.what = macSessionWhat(ask)
        // the "Helper is using your Mac" sign must be there before a session may start (fail closed)
        if !signReady { line.reason = "no_sign"; await refuse("rule", "no_sign", line); return }
        if r.ticket.isEmpty { line.reason = MacSessionRefusal.noTicket.rawValue; await refuse("rule", MacSessionRefusal.noTicket.rawValue, line); return }
        if let b = ask.apps.first(where: { !macBrowsers.contains($0) && sys.opensWeb($0) }) {
            line.reason = MacSessionRefusal.unknownBrowser.rawValue
            line.what += " · " + b
            await refuse("rule", MacSessionRefusal.unknownBrowser.rawValue, line)
            return
        }
        if sys.screenClosed() { await refuse("rule", MacSessionRefusal.locked.rawValue, line); return }
        if !sys.trusted() { await refuse("rule", MacSessionRefusal.needsPermission.rawValue, line); return }
        let (busy, fits) = await MainActor.run { (session.busy, session.slot?.fits(ws: r.ws, ask, now: macMono()) ?? false) }
        if busy { await refuse("rule", "session_busy", line); return }
        if let why = limits.take(ws: r.ws, now: now(), openCards: asking.count, wantsCard: !fits) {
            files.write("limits.json", limits)
            line.reason = why
            await refuse("rule", why, line)
            return
        }
        files.write("limits.json", limits)
        var decided = "rule"  // the person started it in the menu
        if !fits {
            let card = MacAsk(request: r.id, ws: r.ws, wsName: c.name, wsShort: c.short, nameChanged: !c.nameNow.isEmpty, ticket: r.ticket,
                              ticketTitle: r.ticketTitle, action: r.action, what: line.what, canAlways: false, preview: nil, session: ask)
            asking.insert(r.id)
            sessionCards.insert(r.id)
            let said = await askCard(card, ws: r.ws)
            sessionCards.remove(r.id)
            asking.remove(r.id)
            switch said {
            case .once, .always: decided = "once"
            case .no:
                if limits.said(no: r.ws, now: now()) { notify("\(c.name) asked too often. It is paused for 15 minutes.") }
                files.write("limits.json", limits)
                line.decided = "person"
                await answer(r, status: "refused", decided: "once", reason: "no", line: line)
                return
            case .expired: await answer(r, status: "expired", decided: "rule", reason: "no_answer", line: line); return
            case .cancelled: await answer(r, status: "cancelled", decided: "rule", reason: "cancelled", line: line); return
            }
        }
        // the Mac may have changed while the card waited: check again, then start
        var why = "session_busy"
        let started: MacSession? = await MainActor.run {
            guard !self.session.busy, !self.sys.screenClosed(), self.sys.trusted(), self.settings.on, self.signedIn, self.usable(r.ws),
                  let f = macFeature(for: "mac.session"), self.settings.rule(f) != .off else { return nil }
            let s = MacSession(sid: MacCrypto.newId("ms_"), ws: r.ws, wsName: c.name, ticket: r.ticket, ticketTitle: r.ticketTitle,
                               run: r.run, apps: ask.apps, sites: ask.sites, marker: macNewMarker(),
                               ends: macMono() + Double(ask.minutes * 60))
            // Finder, a terminal, … in front: it would end the session at once, so say that instead (ORCH-4851)
            guard !macIsNeverListed(self.sys.frontBundle()) else { why = "front_never_listed"; return nil }
            guard self.sys.beginWatch(self) else { why = "no_listener"; return nil }
            self.sys.keepClipboard(self)
            self.session.start(s, now: macMono())
            self.session.front(bundle: self.sys.frontBundle(), now: macMono())
            guard self.session.running != nil else { why = "front_never_listed"; return nil }  // it came just now
            self.showSession(s)
            return s
        }
        guard let s = started else { line.reason = why; await refuse("rule", why, line); return }
        let endsMs = Int64((now() + Double(ask.minutes * 60)) * 1000)
        let json = "{\"sid\":\(MacCrypto.jstr(s.sid)),\"ends_ms\":\(endsMs),\"apps\":[\(s.apps.map(MacCrypto.jstr).joined(separator: ","))],"
            + "\"sites\":[\(s.sites.map(MacCrypto.jstr).joined(separator: ","))]}"
        await answer(r, status: "done", decided: decided, reason: "", line: line, result: MacActionResult(status: "done", json: Array(json.utf8)))
    }

    /// `mac.control`, `mac.screen_read`, `mac.session_end`: only in the running session of this workspace and ticket.
    private func takeInSession(_ r: MacRequest, line: MacActivity) async {
        let sid = r.args["sid"]?.string ?? ""
        let auth = await MainActor.run { session.authorize(sid: sid, ws: r.ws, ticket: r.ticket) }
        switch auth {
        case let .failure(d):
            var l = line
            l.reason = d.word
            await answer(r, status: "refused", decided: "rule", reason: d.word, line: l)
        case let .success(s):
            if r.action == "mac.session_end" {
                await MainActor.run { session.stop(.helperEnded, now: macMono()) }
                await answer(r, status: "done", decided: "rule", reason: "", line: line,
                             result: MacActionResult(status: "done", json: Array("{\"ended\":true}".utf8)))
                return
            }
            let result = await control?.run(r, s, core: session) ?? .failed("not_available")
            await answer(r, status: result.status, decided: "rule", reason: result.reason, line: line, result: result)
        }
    }

    /// The core ended a session (main thread): stop listening, the owner's clipboard back, the bar away, Activity.
    private func sessionStopped(_ s: MacSession, _ reason: MacStop) {
        // after the owner's own stop the watch keeps going for the Resume time (a lock then ends the chance to
        // resume); the heartbeat ends it when that time is over
        if !reason.resumable { sys.endWatch(self) }
        sys.putBackClipboard(self)
        showSession(nil)
        if reason.resumable { showStopped(s, reason) }
        files.log(MacActivity(at: now(), ws: s.ws, wsName: s.wsName, ticket: s.ticket, ticketTitle: s.ticketTitle,
                              action: "mac.session", what: "", outcome: "ended", decided: "rule", reason: reason.rawValue))
        onChange()
    }

    /// End the running session (Stop helper in the menu, sign out, untick, rule Off).
    func endSession(_ reason: MacStop) {
        let stop = { [weak self] in
            self?.session.stop(reason, now: macMono())
            if reason == .gone { self?.session.dropResume() }
        }
        if Thread.isMainThread { stop() } else { DispatchQueue.main.async(execute: stop) }
    }

    /// Read before every posted event (main thread): the switch, the rule and the workspace as when the session started.
    /// A running batch sees a rule Off, untick, key change or sign out at its next event even when the main queue waits.
    @MainActor func sessionStillAllowed(_ s: MacSession) -> String? {
        guard settings.on, signedIn else { return "off" }
        guard let f = macFeature(for: "mac.session"), settings.rule(f) != .off else { return "off" }
        guard usable(s.ws) else { return "workspace_gone" }
        return nil
    }

    /// The owner's Resume on the bar (main thread): within 30 s of the owner's own stop, the Mac still open.
    @MainActor func resumeSession() -> Bool {
        guard let ws = session.stopped?.session.ws, !sys.screenClosed(), sys.trusted(), settings.on, usable(ws),
              let f = macFeature(for: "mac.session"), settings.rule(f) != .off else { session.dropResume(); return false }
        guard session.resume(now: macMono()) else { return false }
        guard sys.beginWatch(self) else { session.stop(.listener, now: macMono()); return false }
        sys.keepClipboard(self)
        session.front(bundle: sys.frontBundle(), now: macMono())
        guard session.running != nil else { return false }
        showSession(session.running)
        onChange()
        return true
    }

    /// The owner's start in the menu: a slot for 5 minutes the first fitting `mac.session` of that workspace takes.
    @MainActor func offerSession(ws: String, minutes: Int, apps: [String], sites: [String]) {
        session.slot = MacSlot(ws: ws, minutes: max(1, min(15, minutes)), apps: apps.compactMap(macCleanBundle),
                               sites: sites.compactMap(macCleanSite), until: macMono() + MacSlot.life)
        onChange()
    }

    /// Sign (and seal) the answer, send it, write the Activity line.
    private func answer(_ r: MacRequest, status: String, decided: String, reason: String, line: MacActivity, result: MacActionResult? = nil) async {
        var l = line
        if l.decided.isEmpty { l.decided = decided }
        if l.reason.isEmpty { l.reason = reason }
        // a file is uploaded before Activity says how it ended: without it the workspace gets nothing (ORCH-4851)
        var status = status, reason = reason, result = result
        let id = MacCrypto.newId("ma_")
        var uploaded: String?
        if let big = result, status == "done" || status == "failed", big.json.count + big.file.count + 4 > MacCrypto.inlineMax {
            switch await upload(r, id: id, big) {
            case .sent(let part): uploaded = part
            case .noKey: break
            case .failed:
                status = "failed"
                reason = "upload_failed"
                l.reason = reason
                result = .failed(reason)
            }
        }
        l.outcome = status
        files.log(l)
        onChange()
        guard let d = relay.device, let c = checked[r.ws] else { return }
        var sealedJSON = uploaded ?? ""
        if sealedJSON.isEmpty, let result, status == "done" || status == "failed" {
            guard let seal = MS.b64urlDecodeStrict(c.seal), MacCrypto.isUncompressedOnCurve(seal) else { return }
            let plain = MacCrypto.frame(json: result.json, file: result.file)
            guard let sealed = try? MacCrypto.seal(plain, to: seal, info: MacCrypto.info(direction: "res", id: id, from: d.device, to: r.ws, action: r.action)) else { return }
            guard plain.count <= MacCrypto.inlineMax else { return }
            sealedJSON = "{\"inline\":\(MacCrypto.jstr(MS.b64urlEncode(sealed)))}"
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

    private enum Uploaded { case sent(String), failed, noKey }

    /// Seal a result with a file and hand it to the relay (tried a few times): the `sealed` part of the answer.
    private func upload(_ r: MacRequest, id: String, _ result: MacActionResult) async -> Uploaded {
        guard let d = relay.device, let c = checked[r.ws], let seal = MS.b64urlDecodeStrict(c.seal), MacCrypto.isUncompressedOnCurve(seal),
              let sealed = try? MacCrypto.seal(MacCrypto.frame(json: result.json, file: result.file), to: seal,
                                               info: MacCrypto.info(direction: "res", id: id, from: d.device, to: r.ws, action: r.action)) else { return .noKey }
        guard let up = try? await relay.upload(sealed), let b = up["blob_id"] as? String else { return .failed }
        return .sent("{\"blob_id\":\(MacCrypto.jstr(b)),\"size\":\(sealed.count),\"sha256\":\(MacCrypto.jstr(MacCrypto.hex(MacCrypto.sha256(sealed))))}")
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


/// What a session needs from the Mac itself. `.real` is this Mac; tests (`--mac-agent`) replace it so no event is
/// listened to or posted on the computer running the tests.
struct MacSystem {
    var screenClosed: @MainActor () -> Bool
    var trusted: @MainActor () -> Bool
    var frontBundle: @MainActor () -> String
    var beginWatch: @MainActor (MacLink) -> Bool
    var endWatch: @MainActor (MacLink) -> Void
    var keepClipboard: @MainActor (MacLink) -> Void
    var putBackClipboard: @MainActor (MacLink) -> Void
    /// The app opens web addresses (a browser that is not on the list, whose tab cannot be read: refused)
    var opensWeb: @MainActor (String) -> Bool

    @MainActor static let real = MacSystem(
        screenClosed: { macScreenClosed() },
        trusted: { macTrusted() },
        frontBundle: { NSWorkspace.shared.frontmostApplication?.bundleIdentifier ?? "" },
        beginWatch: { $0.watch.begin() },
        endWatch: { $0.watch.end() },
        keepClipboard: { $0.clipboard.keep() },
        putBackClipboard: { $0.clipboard.putBack() },
        opensWeb: { macOpensWeb($0) })

}

/// Apps Launch Services lists as openers of https addresses (bundle ids, lowercased).
@MainActor func macOpensWeb(_ bundle: String) -> Bool {
    guard let u = URL(string: "https://example.com") else { return true }
    let ids = NSWorkspace.shared.urlsForApplications(toOpen: u).compactMap { Bundle(url: $0)?.bundleIdentifier?.lowercased() }
    return ids.contains(bundle.lowercased())
}
