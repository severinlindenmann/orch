import Foundation

// A person's Mac (ORCH-4451): the person's rules, checked on the Mac (proposal B3, design note §3.2 and §6).
// The Mac decides, not the relay and not the workspace. Pure parts are tested by --mac-selftest.

/// One setting per feature (proposal B3).
enum MacRule: String, CaseIterable, Codable {
    case off, ask, allowed
}

/// The features a person sets, each covering one or more actions (message-standard.md §13.3).
struct MacFeature: Equatable {
    let id: String
    let title: String
    let note: String
    let actions: [String]
    let defaultRule: MacRule
}

let macFeatures: [MacFeature] = [
    MacFeature(id: "status", title: "Am I there", note: "Only “at the Mac” or “away”.", actions: ["mac.status"], defaultRule: .allowed),
    MacFeature(id: "tell", title: "Tell me", note: "A message from a helper, answered here.", actions: ["mac.tell"], defaultRule: .allowed),
    MacFeature(id: "screenshot", title: "Screenshot", note: "You see the picture before it is sent.", actions: ["mac.screenshot"], defaultRule: .ask),
    MacFeature(id: "whats_open", title: "What is open", note: "Open apps, window titles, the front tab.", actions: ["mac.whats_open"], defaultRule: .ask),
    MacFeature(id: "open_url", title: "Open a link", note: "Web addresses only (https).", actions: ["mac.open_url"], defaultRule: .ask),
    MacFeature(id: "open_file", title: "Open a file or app", note: "Documents only, never programs.", actions: ["mac.open_file"], defaultRule: .ask),
    MacFeature(id: "files_read", title: "Read files", note: "Only in the folders below.", actions: ["mac.files_list", "mac.files_find", "mac.files_read"], defaultRule: .ask),
    MacFeature(id: "files_get", title: "Get a file", note: "Copy one file onto the ticket.", actions: ["mac.files_get"], defaultRule: .ask),
    MacFeature(id: "files_put", title: "Put a file", note: "Always into Downloads › From orch.", actions: ["mac.files_put"], defaultRule: .ask),
    MacFeature(id: "clipboard", title: "Clipboard", note: "Put text on it or read it.", actions: ["mac.clipboard_set", "mac.clipboard_get"], defaultRule: .ask),
    // wave 2 (ORCH-4580): only Off or Ask (every session is allowed on its own card or started by the person)
    MacFeature(id: "control", title: "Mouse and keyboard", note: "Only in a session you allow, at most 15 minutes.", actions: ["mac.session"], defaultRule: .off),
]

/// Actions that act inside a running session (design note ORCH-4660 §3): no rule or card of their own, the session
/// decides; not counted in the Mac's day limit (the session has its own).
let macSessionActions: Set<String> = ["mac.control", "mac.screen_read", "mac.session_end"]

/// Features with no "Allowed" choice.
let macAskOnlyFeatures: Set<String> = ["control"]

/// Every action a workspace may send (message-standard.md §13.3).
let macActions: Set<String> = Set(macFeatures.flatMap(\.actions) + ["mac.cancel", "mac.check"]).union(macSessionActions)

func macFeature(for action: String) -> MacFeature? { macFeatures.first { $0.actions.contains(action) } }

/// Actions whose result tells the helper something from the Mac: after one of them, the same run asks again
/// (proposal, challenge point 5; design note §3.2).
let macReadingActions: Set<String> = ["mac.files_read", "mac.files_get", "mac.clipboard_get", "mac.whats_open", "mac.screenshot", "mac.files_list", "mac.files_find"]

/// Never "Always": the person sees each picture, file name and text itself.
let macNoAlways: Set<String> = ["mac.screenshot", "mac.files_put", "mac.clipboard_set"]

/// "Always for this ticket": bound to the workspace's sign key, the ticket, the action and the exact folder and
/// path or web host; 7 days.
struct MacGrant: Codable, Equatable {
    var id: String
    var ws: String
    var wsName: String
    var wsKey: String  // fingerprint of the workspace's sign key
    var ticket: String
    var ticketTitle: String
    var action: String
    var target: String  // folder id + path, a web host, or "" when the action has none
    var made: Double  // unix seconds
    static let life: Double = 7 * 24 * 3600
    func valid(at now: Double) -> Bool { now >= made && now < made + MacGrant.life }
    func daysLeft(at now: Double) -> Int { max(0, Int(((made + MacGrant.life - now) / 86400).rounded(.up))) }
}

/// The person's settings for this Mac (one file, 0600).
struct MacSettings: Codable, Equatable {
    var on: Bool = true  // "Let my workspaces use this Mac"
    var rules: [String: MacRule] = [:]  // feature id -> rule; missing = default
    var hosts: [String] = []  // web hosts "Open a link" may open without asking
    var folders: [MacFolder] = []
    func rule(_ feature: MacFeature) -> MacRule { rules[feature.id] ?? feature.defaultRule }
}

/// A folder the person picked with the Mac's folder picker (never typed by a helper).
struct MacFolder: Codable, Equatable {
    var id: String  // f_…
    var path: String
    var name: String { (path as NSString).lastPathComponent }
}

/// What the Mac does with one request.
enum MacDecision: Equatable {
    case allow(decided: String)  // "rule" or "always"
    case ask
    case refuse(decided: String, reason: String)  // decided "off" or "rule"
}

/// The decision for one request (pure). `target` is what a grant is bound to (folder id + path, or a web host).
func macDecide(action: String, settings: MacSettings, grants: [MacGrant], ws: String, wsKey: String, ticket: String,
               target: String, host: String?, runRead: Bool, now: Double) -> MacDecision {
    if action == "mac.cancel" || action == "mac.check" { return .allow(decided: "rule") }
    guard settings.on else { return .refuse(decided: "off", reason: "off") }
    guard let f = macFeature(for: action) else { return .refuse(decided: "rule", reason: "unknown_action") }
    var rule = settings.rule(f)
    if rule == .off { return .refuse(decided: "off", reason: "off") }
    if action == "mac.open_url", rule == .ask, let host, settings.hosts.contains(host.lowercased()) { rule = .allowed }
    // a run that read something from this Mac asks again, even under Allowed or a grant (status and tell tell it nothing)
    if runRead, action != "mac.status", action != "mac.tell" { return .ask }
    if rule == .allowed { return .allow(decided: "rule") }
    if !macNoAlways.contains(action), grants.contains(where: { $0.ws == ws && $0.wsKey == wsKey && $0.ticket == ticket && $0.action == action && $0.target == target && $0.valid(at: now) }) {
        return .allow(decided: "always")
    }
    return .ask
}

/// Which runs read something from this Mac (they ask again): kept in a file, so a restart of Companion does not forget
/// it (ORCH-5174); a run is dropped 7 days after its last read, as long as an "Always" lasts.
struct MacRunReads: Codable, Equatable {
    var items: [String: Double] = [:]  // "ws run" -> last read
    static let life = MacGrant.life
    mutating func note(_ ws: String, _ run: String, now: Double) {
        items = items.filter { now - $0.value < MacRunReads.life }
        items[ws + " " + run] = now
    }
    func has(_ ws: String, _ run: String, now: Double) -> Bool {
        items[ws + " " + run].map { now - $0 < MacRunReads.life } ?? false
    }
}

/// The Mac's own limits (design note §6; a Mac can only lower the relay's): 600 a day and 300 of them for one workspace
/// (the relay's own two numbers, so one workspace cannot use up the day of the others), 3 ask cards at once,
/// 5 "No" to one workspace in 10 minutes pause it for 15 minutes.
struct MacLimits: Codable, Equatable {
    var day: String = ""
    var today: Int = 0
    var todayWs: [String: Int]? = [:]  // ws -> its share of `today` (nil in a file from before ORCH-5174)
    var noes: [String: [Double]] = [:]  // ws -> times of the person's No
    var paused: [String: Double] = [:]  // ws -> until
    static let perDay = 600
    static let perDayWs = 300
    static let cards = 3

    /// Count one request (not cancel or check). Returns a refusal reason or nil.
    mutating func take(ws: String, now: Double, openCards: Int, wantsCard: Bool) -> String? {
        let d = MacLimits.dayKey(now)
        if d != day { day = d; today = 0; todayWs = [:] }
        let mine = todayWs?[ws] ?? 0
        if let until = paused[ws], now < until { return "paused" }
        if today >= MacLimits.perDay || mine >= MacLimits.perDayWs { return "rate_limited" }
        if wantsCard && openCards >= MacLimits.cards { return "busy" }
        today += 1
        todayWs = (todayWs ?? [:]).merging([ws: mine + 1]) { $1 }
        return nil
    }

    /// The person said No on a card. True when this pauses the workspace.
    mutating func said(no ws: String, now: Double) -> Bool {
        var t = (noes[ws] ?? []).filter { now - $0 < 600 }
        t.append(now)
        noes[ws] = t
        if t.count >= 5 {
            paused[ws] = now + 900
            noes[ws] = []
            return true
        }
        return false
    }

    func pausedUntil(_ ws: String, now: Double) -> Double? {
        if let u = paused[ws], now < u { return u }
        return nil
    }

    static func dayKey(_ t: Double) -> String {
        let f = DateFormatter()
        f.locale = Locale(identifier: "en_US_POSIX")
        f.dateFormat = "yyyy-MM-dd"
        return f.string(from: Date(timeIntervalSince1970: t))
    }
}

/// Seen (from, id) pairs for 24 h: a request id is acted on once (message-standard.md §13.4).
struct MacSeen: Codable, Equatable {
    var items: [String: Double] = [:]  // "from id" -> first seen
    mutating func seen(_ from: String, _ id: String, now: Double) -> Bool {
        items = items.filter { now - $0.value < 86400 }
        let k = from + " " + id
        if items[k] != nil { return true }
        items[k] = now
        return false
    }
}

/// One line of the Activity window; the workspace writes the same line in the ticket's history.
struct MacActivity: Codable, Equatable {
    var at: Double
    var ws: String
    var wsName: String
    var ticket: String
    var ticketTitle: String
    var action: String
    var what: String  // the exact folder and path, host, or "" (plain words)
    var outcome: String  // done, refused, failed, expired, cancelled, ran_out
    var decided: String  // rule, once, always, off, person (a No), limit
    var reason: String = ""
}

/// Plain words for one Activity line's outcome.
func macOutcomeWords(_ a: MacActivity) -> String {
    switch (a.outcome, a.decided) {
    case ("done", "rule"): return "Allowed by your rule"
    case ("done", "once"): return "Allowed once"
    case ("done", "always"): return "Allowed: always for this ticket"
    case ("failed", _):
        switch a.reason {
        case "upload_failed": return "Allowed, but the file did not reach the relay"
        case "no_screen_permission": return "Not done: Companion may not record the screen"
        case "no_card", "not_available": return "Not done: this Companion cannot do that yet"
        default: return "Allowed, but it did not work"
        }
    case ("refused", "off"): return "Refused: turned off"
    case ("refused", "person"): return "You said No"
    case ("refused", _):
        switch a.reason {
        case "busy": return "Refused: too many questions at once"
        case "paused": return "Refused: workspace paused"
        case "rate_limited": return "Refused: too many requests today"
        case "locked": return "Refused: Mac locked"
        case "needs_permission": return "Refused: needs Accessibility"
        case "session_busy": return "Refused: a session is already running"
        case "front_never_listed": return "Refused: an app that is never allowed was in front"
        case "no_listener": return "Refused: Companion could not watch your input"
        case "never_listed": return "Refused: that app is never allowed"
        case "app_not_allowed": return "Refused: app or site outside the session"
        case "unknown_browser": return "Refused: a browser orch cannot check"
        case "no_ticket": return "Refused: no ticket"
        case "app_not_in_list": return "Refused: helpers cannot open apps yet"
        case "unknown_folder": return "Refused: not a folder you picked"
        case "blocked_path", "alias": return "Refused: outside your folders or private"
        case "not_a_plain_document", "not_readable_kind": return "Refused: that kind of file"
        case "concealed": return "Refused: a password was on the clipboard"
        case "not_https": return "Refused: not a web address (https)"
        case "no_sign": return "Refused: this Companion cannot show the sign yet"
        default: return a.reason.hasPrefix("stopped_") ? "Refused: the session had ended" : "Refused"
        }
    case ("expired", _): return "No answer in 5 minutes"
    case ("cancelled", _): return "Taken back by the helper"
    case ("ended", _): return macStopWords(a.reason)
    case ("ran_out", _): return "Ran out before this Mac took it"
    default: return a.outcome
    }
}

/// The plain name of an action, for cards and Activity ("a screenshot").
func macActionWords(_ action: String) -> String {
    switch action {
    case "mac.status": return "whether you are at the Mac"
    case "mac.screenshot": return "a screenshot"
    case "mac.whats_open": return "what is open"
    case "mac.open_url": return "to open a link"
    case "mac.open_file": return "to open a file"
    case "mac.files_list": return "to list files"
    case "mac.files_find": return "to find files"
    case "mac.files_read": return "to read a file"
    case "mac.files_get": return "a copy of a file"
    case "mac.files_put": return "to put a file on this Mac"
    case "mac.clipboard_set": return "to put text on the clipboard"
    case "mac.clipboard_get": return "what is on the clipboard"
    case "mac.tell": return "to show you a message"
    case "mac.session": return "to use your mouse and keyboard"
    case "mac.control": return "mouse and keyboard steps"
    case "mac.screen_read": return "to read the front window"
    case "mac.session_end": return "to end its session"
    default: return action
    }
}

/// A text from a request that a card or Activity shows: nil when it holds control, direction-changing or zero-width
/// characters, or is longer than 1024 characters (it is refused, never shown in another form).
func macCleanArg(_ s: String) -> String? {
    guard s.count <= 1024 else { return nil }
    for u in s.unicodeScalars {
        if CharacterSet.controlCharacters.contains(u) || CharacterSet.newlines.contains(u) { return nil }
        if (0x200B...0x200F).contains(u.value) || (0x202A...0x202E).contains(u.value) || (0x2066...0x2069).contains(u.value)
            || u.value == 0x061C || u.value == 0xFEFF { return nil }
    }
    return s
}

/// Every string inside a request's args (nested too) is plain; anything but strings, whole numbers, true/false,
/// lists and objects is refused.
func macArgsPlain(_ v: MS.JSON, depth: Int = 0) -> Bool {
    guard depth < 8 else { return false }
    switch v {
    case let .string(s): return macCleanArg(s) != nil
    case .int, .bool: return true
    case .null: return false
    case let .array(a): return a.count <= 50 && a.allSatisfy { macArgsPlain($0, depth: depth + 1) }
    case let .object(o): return o.count <= 50 && o.allSatisfy { macCleanArg($0.key) != nil && macArgsPlain($0.value, depth: depth + 1) }
    }
}

/// Files kept by the Mac part, in Companion's folder (0700) under mac/ (each file 0600).
final class MacFiles {
    let dir: URL
    init(home: URL) { dir = home.appendingPathComponent("mac", isDirectory: true) }

    func read<T: Decodable>(_ name: String, _ t: T.Type) -> T? {
        guard let d = try? Data(contentsOf: dir.appendingPathComponent(name)) else { return nil }
        return try? JSONDecoder().decode(t, from: d)
    }

    func write<T: Encodable>(_ name: String, _ v: T) {
        try? FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true, attributes: [.posixPermissions: 0o700])
        let enc = JSONEncoder()
        enc.outputFormatting = [.sortedKeys]
        guard let d = try? enc.encode(v) else { return }
        let f = dir.appendingPathComponent(name)
        try? d.write(to: f, options: .atomic)
        chmod(f.path, 0o600)
    }

    func remove(_ name: String) { try? FileManager.default.removeItem(at: dir.appendingPathComponent(name)) }

    /// Activity: one JSON line per request, newest last; kept 90 days, at most 5000 lines.
    func log(_ a: MacActivity) {
        var all = activity()
        all.append(a)
        let cut = a.at - 90 * 86400
        all = Array(all.filter { $0.at >= cut }.suffix(5000))
        try? FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true, attributes: [.posixPermissions: 0o700])
        let enc = JSONEncoder()
        enc.outputFormatting = [.sortedKeys]
        let text = all.compactMap { try? enc.encode($0) }.map { String(decoding: $0, as: UTF8.self) }.joined(separator: "\n") + "\n"
        let f = dir.appendingPathComponent("activity.jsonl")
        try? text.write(to: f, atomically: true, encoding: .utf8)
        chmod(f.path, 0o600)
    }

    func activity() -> [MacActivity] {
        guard let t = try? String(contentsOf: dir.appendingPathComponent("activity.jsonl"), encoding: .utf8) else { return [] }
        return t.split(separator: "\n").compactMap { try? JSONDecoder().decode(MacActivity.self, from: Data($0.utf8)) }
    }
}

/// The folder rules every folder pick goes through: never the home folder or /, never inside the block list.
func macFolderRefusal(_ path: String, home: String = NSHomeDirectory()) -> String? {
    let real = (path as NSString).resolvingSymlinksInPath
    let h = (home as NSString).resolvingSymlinksInPath
    if real == "/" || real == h { return "Pick a folder inside your home folder, not the whole home folder." }
    if !real.hasPrefix(h + "/") && !real.hasPrefix("/Volumes/") { return "Pick a folder in your home folder or on a drive." }
    let parts = real.dropFirst(h.count + 1).split(separator: "/").map { String($0).precomposedStringWithCanonicalMapping.lowercased() }
    let blocked: Set<String> = ["library", "keychains", ".orch-tool", ".ssh", ".gnupg", ".aws", ".config", ".kube"]
    if parts.contains(where: { $0.hasPrefix(".") || blocked.contains($0) }) {
        return "This folder holds private settings or keys. It cannot be picked."
    }
    return nil
}

func macLogicSelftest() -> Int {
    var failed = 0
    func check(_ ok: Bool, _ what: String) { if !ok { failed += 1; print("FAIL \(what)") } }
    let s = MacSettings()
    let now = 1_766_236_800.0
    func d(_ a: String, _ st: MacSettings = s, grants: [MacGrant] = [], target: String = "", host: String? = nil, read: Bool = false) -> MacDecision {
        macDecide(action: a, settings: st, grants: grants, ws: "ws_aaaaaaaaaa", wsKey: "7KQ2", ticket: "t_1", target: target, host: host, runRead: read, now: now)
    }
    // the defaults of the proposal (B3)
    check(d("mac.status") == .allow(decided: "rule"), "status allowed")
    check(d("mac.tell") == .allow(decided: "rule"), "tell allowed")
    for a in ["mac.screenshot", "mac.whats_open", "mac.open_url", "mac.open_file", "mac.files_list", "mac.files_find", "mac.files_read",
              "mac.files_get", "mac.files_put", "mac.clipboard_set", "mac.clipboard_get"] {
        check(d(a) == .ask, "\(a) asks by default")
    }
    check(Set(macFeatures.flatMap(\.actions)).count == 14, "14 actions with a rule (wave 2: mac.session)")
    check(d("mac.session") == .refuse(decided: "off", reason: "off"), "mouse and keyboard is off by default")
    check(d("mac.cancel") == .allow(decided: "rule") && d("mac.check") == .allow(decided: "rule"), "cancel and check always")
    var off = s; off.on = false
    check(d("mac.status", off) == .refuse(decided: "off", reason: "off"), "master switch off")
    var r = s; r.rules["screenshot"] = .off
    check(d("mac.screenshot", r) == .refuse(decided: "off", reason: "off"), "feature off")
    r.rules["screenshot"] = .allowed
    check(d("mac.screenshot", r) == .allow(decided: "rule"), "feature allowed")
    check(d("mac.screenshot", r, read: true) == .ask, "a run that read asks again")
    check(d("mac.status", s, read: true) == .allow(decided: "rule"), "status after a read")
    check(d("mac.files_read", grants: [MacGrant(id: "g0", ws: "ws_aaaaaaaaaa", wsName: "", wsKey: "7KQ2", ticket: "t_1", ticketTitle: "",
                                                 action: "mac.files_read", target: "f_1/a", made: now)], target: "f_1/a", read: true) == .ask,
          "a run that read asks again despite a grant")
    check(macCleanArg("Clients/Helvetia/Offer 2027.pdf") != nil, "plain path")
    check(macCleanArg("a\u{202E}fdp.exe") == nil && macCleanArg("a\nb") == nil && macCleanArg(String(repeating: "a", count: 1100)) == nil,
          "control, direction and long text refused")
    check(macCleanArg("a\u{2028}b") == nil, "line separator refused")
    var h = s; h.hosts = ["github.com"]
    check(d("mac.open_url", h, host: "github.com") == .allow(decided: "rule"), "allowed host")
    check(d("mac.open_url", h, host: "evil.example") == .ask, "other host asks")
    check(d("mac.open_url", h, host: "GitHub.com") == .allow(decided: "rule"), "host case")
    let g = MacGrant(id: "g1", ws: "ws_aaaaaaaaaa", wsName: "Pilatus", wsKey: "7KQ2", ticket: "t_1", ticketTitle: "Offer", action: "mac.files_read",
                     target: "f_1/Offer.pdf", made: now - 3600)
    check(d("mac.files_read", grants: [g], target: "f_1/Offer.pdf") == .allow(decided: "always"), "grant")
    check(d("mac.files_read", grants: [g], target: "f_1/Other.pdf") == .ask, "grant other path")
    check(d("mac.files_get", grants: [g], target: "f_1/Offer.pdf") == .ask, "grant other action")
    for a in macNoAlways {
        var any = g; any.action = a; any.target = ""
        check(d(a, grants: [any]) == .ask, "\(a) asks each time, whatever was allowed before")
    }
    var old = g; old.made = now - 8 * 86400
    check(d("mac.files_read", grants: [old], target: "f_1/Offer.pdf") == .ask, "grant after 7 days")
    var other = g; other.wsKey = "ZZZZ"
    check(d("mac.files_read", grants: [other], target: "f_1/Offer.pdf") == .ask, "grant of another key")
    var r2 = s; r2.rules["files_read"] = .off
    check(d("mac.files_read", r2, grants: [g], target: "f_1/Offer.pdf") == .refuse(decided: "off", reason: "off"), "off beats a grant")
    check(g.daysLeft(at: now) == 7, "days left")
    // limits
    var l = MacLimits()
    check(l.take(ws: "a", now: now, openCards: 3, wantsCard: true) == "busy", "3 cards")
    check(l.take(ws: "a", now: now, openCards: 2, wantsCard: true) == nil, "a card")
    for i in 0..<4 { check(!l.said(no: "a", now: now + Double(i)), "no \(i)") }
    check(l.said(no: "a", now: now + 5), "5 No pause")
    check(l.take(ws: "a", now: now + 60, openCards: 0, wantsCard: false) == "paused", "paused")
    check(l.take(ws: "b", now: now + 60, openCards: 0, wantsCard: false) == nil, "other ws not paused")
    check(l.take(ws: "a", now: now + 1000, openCards: 0, wantsCard: false) == nil, "pause ends")
    var l2 = MacLimits()
    for _ in 0..<MacLimits.perDay { _ = l2.take(ws: "a", now: now, openCards: 0, wantsCard: false) }
    check(l2.take(ws: "a", now: now, openCards: 0, wantsCard: false) == "rate_limited", "300 a day for one workspace")
    check(l2.take(ws: "b", now: now, openCards: 0, wantsCard: false) == nil, "one workspace does not use up the day of another")
    for _ in 0..<MacLimits.perDay { _ = l2.take(ws: "b", now: now, openCards: 0, wantsCard: false) }
    check(l2.today == 600 && l2.take(ws: "c", now: now, openCards: 0, wantsCard: false) == "rate_limited", "600 a day")
    check(l2.take(ws: "a", now: now + 86400, openCards: 0, wantsCard: false) == nil, "next day")
    let before = try? JSONDecoder().decode(MacLimits.self, from: Data("{\"day\":\"2026-12-22\",\"today\":7,\"noes\":{},\"paused\":{\"a\":5}}".utf8))
    check(before?.today == 7 && before?.paused["a"] == 5, "a limits file from before the count per workspace is read")
    var reads = MacRunReads()
    reads.note("ws_a", "r_1", now: now)
    check(reads.has("ws_a", "r_1", now: now + 60) && !reads.has("ws_a", "r_2", now: now) && !reads.has("ws_b", "r_1", now: now), "reads per run")
    check(!reads.has("ws_a", "r_1", now: now + MacRunReads.life), "reads are kept 7 days")
    var seen = MacSeen()
    check(!seen.seen("ws_a", "mq_1", now: now) && seen.seen("ws_a", "mq_1", now: now + 10), "seen")
    check(!seen.seen("ws_b", "mq_1", now: now + 10), "seen per sender")
    check(!seen.seen("ws_a", "mq_1", now: now + 86401), "seen 24 h")
    // folders
    let home = "/Users/someone"
    check(macFolderRefusal(home, home: home) != nil, "home refused")
    check(macFolderRefusal("/", home: home) != nil, "/ refused")
    check(macFolderRefusal(home + "/Library/Keychains", home: home) != nil, "Library refused")
    check(macFolderRefusal(home + "/.SSH", home: home) != nil, ".SSH refused")
    check(macFolderRefusal(home + "/Clients/Helvetia", home: home) == nil, "a client folder")
    check(macFolderRefusal(home + "/Clients/.secret/x", home: home) != nil, "hidden inside refused")
    check(macOutcomeWords(MacActivity(at: now, ws: "", wsName: "", ticket: "", ticketTitle: "", action: "", what: "", outcome: "done", decided: "once")) == "Allowed once", "words")
    return failed
}
