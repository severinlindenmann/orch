// orch Companion (ORCH-1195): a menu bar app that "records your calls for Meetings".
// Step 2 job: notice when a call app (Teams) uses the microphone and tell orch on this computer, through files in
// its own folder only (no network, no port). orch reads now.json; a workspace that wants calls renews a file in
// wanted/ (with its name and the transcription service). It watches for calls while "Offer to record calls" is on
// (on by default, ORCH-1722); off, it does nothing ("inactive"). Design: ORCH-1265 companion-design.md.
//
//   orch-companion                      menu bar app
//   orch-companion --headless           same job, no menu bar (tests)
//   orch-companion --selftest           check the call state machine, exit 0 when all pass
//   orch-companion --diagnose [secs]    print every Core Audio process (pid, bundle id, mic input) each second
//   orch-companion --fake-input FILE    lines "<seconds> <bundle-id> on|off" instead of Core Audio (tests)
//   orch-companion --fake-mic           with --headless: a fake microphone that "<seconds> mic <hz>" lines in
//                                       FILE switch to another device (0: gone) during a recording (tests)
// ORCH_COMPANION_HOME overrides ~/Library/Application Support/orch Companion.

import AppKit
import AuthenticationServices
import CoreAudio
import Foundation


/// The short state under a recording in the menu (draft A): the one thing a person wants to know about it.
func menuStateWords(_ m: Meeting) -> String {
    if let r = m.sentTo { return "Sent to \(r)" }
    // never "goes to" for one that did not go: Recordings says why (ORCH-5635)
    if let r = m.remote, m.transcript == "done", m.sendProblem != nil { return "Not sent to \(r) yet" }
    if let t = m.delivered { return "On \(t)" }
    switch m.transcript {
    case "done": return m.remote.map { "Transcript ready · goes to \($0)" } ?? "Transcript ready"
    case "waiting": return "Transcript in progress"
    case "failed": return "No transcript could be made"
    default: return "Saved · no transcript yet"
    }
}
/// Call apps by bundle id. A helper process counts for its app ("us.zoom.xos.helper" is Zoom): appFor() matches the
/// bundle id itself or anything below it. List as in FrigadeHQ/yogurt (MIT), read 30 Nov 2026 (ORCH-1722).
let callApps: [String: String] = [
    "com.microsoft.teams2": "Teams",
    "com.microsoft.teams": "Teams",
    "us.zoom.xos": "Zoom",
    "us.zoom.CptHost": "Zoom",
    "com.cisco.webexmeetingsapp": "Webex",
    "Cisco-Systems.Spark": "Webex",
    "com.apple.FaceTime": "FaceTime",
    "com.tinyspeck.slackmacgap": "Slack",
    "com.hnc.Discord": "Discord",
    "net.whatsapp.WhatsApp": "WhatsApp",
]
/// Browsers: one on the microphone is a call only when its front tab is a call page (callPageIn), else it is asked
/// about in plain words ("Chrome is using your microphone") unless the person said "Not today" for it.
let browserApps: [String: String] = [
    "com.google.Chrome": "Chrome",
    "company.thebrowser.Browser": "Arc",
    "com.apple.Safari": "Safari",
    "com.microsoft.edgemac": "Edge",
    "org.mozilla.firefox": "Firefox",
    "com.brave.Browser": "Brave",
]

/// The app a Core Audio process belongs to: its bundle id or a parent of it ("com.google.Chrome.helper").
func appFor(_ bundle: String, in table: [String: String]) -> (bundle: String, name: String)? {
    var b = bundle
    while !b.isEmpty {
        if let n = table[b] { return (b, n) }
        guard let dot = b.lastIndex(of: ".") else { break }
        b = String(b[..<dot])
    }
    return nil
}

/// The call service a browser tab title names (Meet, Teams, Zoom, Webex), or nil.
func callPageIn(title: String) -> String? {
    let t = title.lowercased()
    for (word, name) in [("google meet", "Google Meet"), ("meet.google.com", "Google Meet"), ("meet -", "Google Meet"),
                         ("microsoft teams", "Teams"), ("zoom", "Zoom"), ("webex", "Webex")] where t.contains(word) {
        return name
    }
    return nil
}

let startAfter = 3.0  // seconds a call app must hold the microphone before it counts as a call
/// Seconds without any call app on the microphone before the call ends: long enough for mute, a device switch or a
/// short reconnect (yogurt uses 30 s). Tests with --fake-input use 8 s.
var endAfter = 30.0
let heartbeat = 15.0
let leftOpenEvery = 60.0  // seconds between looks for recordings nobody makes any more

/// The menu's "Offer to record calls" (on by default). Off: Companion watches for nothing and asks nothing.
/// The app name of an in-person recording ("Record now", ORCH-3045, owner 4 Dec 2026: "i can click just record now
/// and then it records just audio without teams call or anything, e.g. if i have an in person meeting").
let inPersonApp = "In person"

/// How a recording is named everywhere (menu, Recordings, transcript): "Teams call", or "In-person meeting".
func recordingTitle(_ app: String) -> String { app == inPersonApp ? "In-person meeting" : "\(app) call" }

/// A title cut for the menu (a long calendar title would stretch the whole menu), with an ellipsis.
func shortTitle(_ s: String, _ n: Int = 40) -> String { s.count <= n ? s : String(s.prefix(n - 1)).trimmingCharacters(in: .whitespaces) + "…" }

func offerCalls() -> Bool { UserDefaults.standard.object(forKey: "offerCalls") as? Bool ?? true }
let wantedFresh = 120.0
let wantedForget = 86400.0

// MARK: - call state machine (pure, tested by --selftest)

struct Detector {
    enum State: Equatable { case idle, call(app: String, since: Double) }
    var state: State = .idle
    var candidate: (app: String, since: Double)? = nil
    var lastActive: Double = 0

    /// One sample: which call app holds the microphone now (nil = none). Returns true when the state changed.
    mutating func step(now: Double, active: String?) -> Bool {
        switch state {
        case .idle:
            guard let app = active else { candidate = nil; return false }
            if candidate == nil || candidate!.app != app { candidate = (app, now) }
            if now - candidate!.since >= startAfter {
                state = .call(app: app, since: candidate!.since)
                lastActive = now
                candidate = nil
                return true
            }
            return false
        case .call:
            if active != nil { lastActive = now; return false }
            if now - lastActive >= endAfter { state = .idle; return true }
            return false
        }
    }
}

// MARK: - everyone agrees (Swiss law): nothing is recorded without "agreed" for the running call

enum Consent: String { case asked, agreed, declined }

/// The only gate for recording (step 4 records only while this is true).
func mayRecord(call: Bool, consent: Consent?) -> Bool { call && consent == .agreed }

/// Someone joined a running call (ORCH-1501): they have not agreed yet, so an agreed call is asked again and the
/// recording pauses until the answer. A call still waiting for its answer or declined stays as it is.
func consentAfterJoin(_ c: Consent?) -> Consent? { c == .agreed ? .asked : c }

let askTitle = "Record this call in %@?"
let askText = "By law everyone on the call must agree before you record; telling them is not enough. "
    + "Teams does not tell the others that you record, so your answer here is the only consent there is."
let askJoinTitle = "Someone joined: record this call in %@?"
let askJoinText = "The recording is paused until you answer. The new person must agree too. "
    + "\"Don't record\" or no answer records nothing more of this call."
let askYes = "Yes, everyone agreed"
let askNo = "Don't record"
/// Return presses this one: doing nothing, or pressing Return without reading, records nothing.
let askDefault = askNo  // checked on the real panel in selftest()

/// The words next to the icon in the menu bar (menu draft A, ORCH-3432): while a recording runs, its running time
/// beside the red dot; paused, the word Paused. Nothing when no recording runs.
func barTitle(recording: Bool, paused: Bool = false, elapsed: Double = 0) -> String {
    recording ? (paused ? "Paused" : barClock(elapsed)) : ""
}

/// The menu's top line (menu draft A): what Companion does right now, in two short lines. Pure, --selftest.
func menuHeader(recording: Bool, paused: Bool, what: String?, words: String, inCall: Bool, offer: Bool,
                problem: String?) -> (title: String, detail: String) {
    if recording && paused { return ("Recording Paused", "Someone joined · answer to go on") }
    if recording { return ("Recording", what ?? "") }
    if inCall { return ("orch Companion", words) }
    if let p = problem { return ("orch Companion", p) }
    return ("orch Companion", offer ? "Ready · asks when a call starts" : "Not watching for calls")
}

/// A two-line menu row: the name, and a grey line under it; both cut at the menu's fixed width (draft A).
func menuRow(_ title: String, _ detail: String?, width: Int = 44) -> NSAttributedString {
    let t = NSMutableAttributedString(string: shortTitle(title, width), attributes: [.font: NSFont.menuFont(ofSize: 13)])
    if let d = detail, !d.isEmpty {
        t.append(NSAttributedString(string: "\n" + shortTitle(d, width + 6), attributes: [
            .font: NSFont.menuFont(ofSize: 11), .foregroundColor: NSColor.secondaryLabelColor]))
    }
    return t
}

func lowerFirst(_ s: String) -> String { s.prefix(1).lowercased() + String(s.dropFirst()) }

/// How long a recording is, in words ("32 min", "3 h 7 min").
func minutesWords(_ m: Int) -> String { m >= 60 ? (m % 60 == 0 ? "\(m / 60) h" : "\(m / 60) h \(m % 60) min") : "\(m) min" }

/// How long a waiting transcript has waited, put in its Needs you line so a stuck one shows (ORCH-3816 F). `since`
/// is when the recording ended. Under 2 minutes the line stays as it is.
func waitedLine(_ reason: String, since: Date, now: Date = Date()) -> String {
    let m = Int(now.timeIntervalSince(since) / 60)
    guard m >= 2 else { return reason }
    let w = m < 60 ? "\(m) min" : m < 48 * 60 ? "\(m / 60) h" : "\(m / (24 * 60)) days"
    let head = "Transcript waits: "
    return reason.hasPrefix(head) ? "Transcript has waited \(w): " + reason.dropFirst(head.count) : "Waiting \(w) · " + reason
}

func selftest() -> Int32 {
    var failed = 0
    let ended = Date(timeIntervalSince1970: 1_800_000_000)
    for (after, want) in [(60.0, "Transcript waits: the service is busy."),
                          (12 * 60.0, "Transcript has waited 12 min: the service is busy."),
                          (3 * 3600.0 + 59, "Transcript has waited 3 h: the service is busy."),
                          (3 * 86400.0, "Transcript has waited 3 days: the service is busy.")] {
        let got = waitedLine("Transcript waits: the service is busy.", since: ended, now: ended.addingTimeInterval(after))
        if got != want { failed += 1; print("FAIL waited line: \(got)") }
    }
    if waitedLine("Busy", since: ended, now: ended.addingTimeInterval(600)) != "Waiting 10 min · Busy" {
        failed += 1; print("FAIL waited line without the usual start")
    }
    for (call, c, want) in [(true, Consent.agreed, true), (true, .asked, false), (true, .declined, false),
                            (false, .agreed, false)] as [(Bool, Consent, Bool)] {
        if mayRecord(call: call, consent: c) != want { failed += 1; print("FAIL mayRecord(\(call), \(c))") }
    }
    if mayRecord(call: true, consent: nil) { failed += 1; print("FAIL mayRecord without an answer") }
    for (c, want) in [(Consent.agreed, Consent.asked), (.asked, .asked), (.declined, .declined)] {
        if consentAfterJoin(c) != want { failed += 1; print("FAIL someone joined with \(c): \(String(describing: consentAfterJoin(c)))") }
    }
    if consentAfterJoin(nil) != nil || mayRecord(call: true, consent: consentAfterJoin(.agreed)) {
        failed += 1; print("FAIL someone joined must close the gate until the answer")
    }
    print(failed == 0 ? "ok   nothing is recorded without everyone's agreement" : "FAIL consent gate")
    // Record now (ORCH-3045): an in-person recording is named as one and its transcript speaks of the room
    let roomMd = transcriptMarkdown(["state": "done", "app": inPersonApp, "minutes": 1,
                                     "lines": [["start": 1.0, "end": 2.0, "who": "me", "text": "Hello all."]]]) ?? ""
    if recordingTitle(inPersonApp) != "In-person meeting" || recordingTitle("Teams") != "Teams call"
        || !roomMd.hasPrefix("# In-person meeting") || !roomMd.contains("**00:01 Room:** Hello all.") {
        failed += 1; print("FAIL in-person recording words")
    }
    _ = NSApplication.shared
    func buttons(_ v: NSView) -> [NSButton] { (v as? NSButton).map { [$0] } ?? v.subviews.flatMap(buttons) }
    for joined in [false, true] {
        let shown = AskPanel(onAnswer: { _ in }).make(app: "Teams", joined: joined).contentView.map(buttons) ?? []
        let onReturn = shown.filter { $0.keyEquivalent == "\r" }.map(\.title)
        if onReturn != [cardNo] { failed += 1; print("FAIL Return must press \(cardNo), presses \(onReturn)") }
    }
    // two workspaces with one name: both stay in the list, so "Only this Mac" is still the last entry (a pop-up
    // filled by titles drops the first of two equal ones, and the last entry then gave the call to a workspace)
    func pops(_ v: NSView) -> [NSPopUpButton] { (v as? NSPopUpButton).map { [$0] } ?? v.subviews.flatMap(pops) }
    let twins = AskPanel(onAnswer: { _ in })
    twins.workspaces = [MeetingWorkspace(id: "a", name: "Work"), MeetingWorkspace(id: "b", name: "Work")]
    twins.lastWorkspace = "a"
    let twinPop = twins.make(app: "Teams").contentView.map(pops)?.first
    if twinPop?.numberOfItems != 3 || twinPop?.indexOfSelectedItem != 0 || twinPop?.itemTitle(at: 2) != onlyThisMac {
        failed += 1; print("FAIL the card lists two workspaces with one name: \(twinPop?.itemTitles ?? [])")
    }
    // a workspace hands Companion at most 40 characters of its name; orch's list gives the whole name
    let longName = "Kundenprojekte Zentralschweiz und Tessin 2027"
    let spaced = "Müller  +  Söhne"
    let known = Workspaces()
    let cutOnSpace = "Marketing und Verkauf der Region Zürich Nord"  // its 40th character is a space
    let spacedLong = "Kunden  projekte Zentralschweiz und Tessin 2027"
    known.list = .ok([longName, spaced, "Short", cutOnSpace, spacedLong].enumerated().map {
        WorkspaceRow(id: "w\($0.offset)", name: $0.element, state: "running", dashboard: nil, startWithMac: false, protectedFolder: false)
    }, at: Date())
    if known.id(named: String(longName.prefix(40))) != "w0" || known.id(named: "Müller + Söhne") != "w1"
        || known.id(named: "Short") != "w2" || known.id(named: "Other") != nil
        || known.id(named: "Marketing und Verkauf der Region Zürich ") != "w3"
        || known.id(named: "Kunden projekte Zentralschweiz und Tessi") != "w4"
        // an orch from before ORCH-5635 cut first and lost the space the cut ended on: still found
        || known.id(named: "Marketing und Verkauf der Region Zürich") != "w3" {
        failed += 1; print("FAIL a workspace is found by the name its wanted file carries (cut at 40, single spaces)")
    }
    // a workspace with those 39 characters as its whole name next to it: either could be meant, so neither is
    let short = "Marketing und Verkauf der Region Zürich"
    known.list = .ok([cutOnSpace, short].enumerated().map {
        WorkspaceRow(id: "n\($0.offset)", name: $0.element, state: "running", dashboard: nil, startWithMac: false, protectedFolder: false)
    }, at: Date())
    if known.id(named: short) != nil || known.id(named: short + " ") != "n0" {
        failed += 1; print("FAIL a name two workspaces could have handed over finds neither")
    }
    if barTitle(recording: true, elapsed: 761) != "12:41" || !barTitle(recording: false).isEmpty
        || barTitle(recording: true, paused: true) != "Paused" {
        failed += 1; print("FAIL the menu bar must show the running time only while recording")
    }
    if menuHeader(recording: false, paused: false, what: nil, words: "", inCall: false, offer: true, problem: nil).detail
        != "Ready · asks when a call starts"
        || menuHeader(recording: false, paused: false, what: nil, words: "", inCall: false, offer: false, problem: nil).detail
        != "Not watching for calls"
        || menuHeader(recording: true, paused: false, what: "Teams call", words: "", inCall: true, offer: true, problem: nil)
        != ("Recording", "Teams call") {
        failed += 1; print("FAIL the menu's top line")
    }
    if menuRow(String(repeating: "Quartalsplanung ", count: 8), String(repeating: "x", count: 200)).string
        .split(separator: "\n").map(\.count) != [44, 50] {
        failed += 1; print("FAIL menu rows are cut at a fixed width")
    }
    if minutesWords(187) != "3 h 7 min" || minutesWords(32) != "32 min" || minutesWords(120) != "2 h" {
        failed += 1; print("FAIL minutes in words")
    }
    let card = AskPanel(onAnswer: { _ in })
    card.workspaces = [MeetingWorkspace(id: "a", name: "Pilatus")]
    card.hit = CallHit(name: "Chrome", bundle: "com.google.Chrome", browser: true, page: nil)
    let all = card.make(app: "Chrome").contentView.map(buttons) ?? []
    for want in [cardYes, cardNo, "Not today for Chrome", "none"] where !all.contains(where: { $0.title == want }) {
        failed += 1; print("FAIL the card has no \(want) button")
    }
    if card.make(app: "Chrome").sharingType != .none { failed += 1; print("FAIL the card must stay out of screen sharing") }
    let solo = AskPanel(onAnswer: { _ in })
    if !(solo.make(app: "Teams").contentView.map(buttons) ?? []).contains(where: { $0.title == cardKeepYes }) {
        failed += 1; print("FAIL with no workspace the card offers to keep the recording on this Mac")
    }
    let rw = remoteWorkspace(via: "abc", viaName: "Pilatus", name: "develop Mac")
    if rw.remote != "develop Mac" || rw.via != "abc" || rw.name != "develop Mac (via Pilatus)"
        || MeetingWorkspace(id: "abc", name: "P").remote != nil { failed += 1; print("FAIL remote workspace id") }
    if askTitleFor(CallHit(name: "Chrome", bundle: "x", browser: true, page: "Google Meet"))
        != "Record this Google Meet call in Chrome?" { failed += 1; print("FAIL browser title") }
    if !askText.contains("does not tell the others") {
        failed += 1; print("FAIL the question must say Teams does not tell the others")
    }
    func run(_ name: String, _ samples: [(Double, String?)], _ want: [Bool], _ end: Detector.State) {
        var d = Detector()
        var got: [Bool] = []
        for (t, a) in samples { got.append(d.step(now: t, active: a)) }
        if got != want || d.state != end {
            failed += 1
            print("FAIL \(name): changes \(got) want \(want), state \(d.state) want \(end)")
        } else {
            print("ok   \(name)")
        }
    }
    let T = "Teams"
    run("starts after 3 s", [(0, T), (1, T), (2, T), (3, T)], [false, false, false, true], .call(app: T, since: 0))
    run("short blip is no call", [(0, T), (1, T), (2, nil), (3, nil)], [false, false, false, false], .idle)
    run("blip restarts the count", [(0, T), (2, nil), (3, T), (5, T), (6, T)], [false, false, false, false, true],
        .call(app: T, since: 3))
    run("short gap keeps the call", [(0, T), (3, T), (5, nil), (10, nil), (11, T), (18, nil)],
        [false, true, false, false, false, false], .call(app: T, since: 0))
    let saved = endAfter
    endAfter = 8
    run("ends 8 s after the mic was last on (test timing)", [(0, T), (3, T), (4, nil), (10, nil), (11, nil)],
        [false, true, false, false, true], .idle)
    endAfter = saved
    run("ends 30 s after the mic was last on", [(0, T), (3, T), (4, nil), (20, nil), (32, nil), (33, nil)],
        [false, true, false, false, false, true], .idle)
    for (b, want) in [("us.zoom.xos", "Zoom"), ("us.zoom.xos.helper", "Zoom"), ("com.microsoft.teams2", "Teams"),
                      ("com.apple.Music", nil), ("us.zoomx", nil), ("", nil)] as [(String, String?)] {
        if appFor(b, in: callApps)?.name != want { failed += 1; print("FAIL appFor(\(b))") }
    }
    if appFor("com.google.Chrome.helper.Renderer", in: browserApps)?.name != "Chrome" { failed += 1; print("FAIL browser") }
    for (t, want) in [("Meet - abc-defg-hij - Google Chrome", "Google Meet"), ("Weekly | Microsoft Teams", "Teams"),
                      ("Zoom Meeting", "Zoom"), ("Inbox (3) - Gmail", nil), ("Meeting notes - Google Docs", nil)]
        as [(String, String?)] {
        if callPageIn(title: t) != want { failed += 1; print("FAIL callPageIn(\(t))") }
    }
    run("idle stays idle", [(0, nil), (100, nil)], [false, false], .idle)
    failed += updaterSelftest()
    failed += meetingsSelftest()
    failed += calendarSelftest()
    failed += rulesSelftest()
    failed += recordingsSelftest()
    failed += settingsSelftest()
    failed += thisMacSelftest()
    failed += ownServiceSelftest()
    failed += iconSelftest()
    for (u, want) in [("https://t.example/", "https://t.example/v1/health"), ("https://t.example/api", "https://t.example/api/v1/health"),
                      ("http://t.example", nil), ("https://user@t.example", nil), ("nonsense", nil)] as [(String, String?)] {
        if healthURL(u)?.absoluteString != want { failed += 1; print("FAIL healthURL(\(u))") }
    }
    failed += transcribeSelftest()
    failed += recordSelftest()
    failed += macActionsSelftest()
    print(failed == 0 ? "selftest passed" : "selftest FAILED: \(failed)")
    return failed == 0 ? 0 : 1
}

// MARK: - who holds the microphone

struct ProcessInfo2 { let object: AudioObjectID; let pid: Int32; let bundle: String; let input: Bool }

func readProp<T>(_ obj: AudioObjectID, _ sel: AudioObjectPropertySelector, _ initial: T) -> T? {
    var addr = AudioObjectPropertyAddress(mSelector: sel, mScope: kAudioObjectPropertyScopeGlobal,
                                          mElement: kAudioObjectPropertyElementMain)
    var value = initial
    var size = UInt32(MemoryLayout<T>.size)
    let st = withUnsafeMutablePointer(to: &value) { AudioObjectGetPropertyData(obj, &addr, 0, nil, &size, $0) }
    return st == noErr ? value : nil
}

func audioProcesses() -> [ProcessInfo2] {
    var addr = AudioObjectPropertyAddress(mSelector: kAudioHardwarePropertyProcessObjectList,
                                          mScope: kAudioObjectPropertyScopeGlobal,
                                          mElement: kAudioObjectPropertyElementMain)
    var size: UInt32 = 0
    let sys = AudioObjectID(kAudioObjectSystemObject)
    guard AudioObjectGetPropertyDataSize(sys, &addr, 0, nil, &size) == noErr, size > 0 else { return [] }
    var ids = [AudioObjectID](repeating: 0, count: Int(size) / MemoryLayout<AudioObjectID>.size)
    guard AudioObjectGetPropertyData(sys, &addr, 0, nil, &size, &ids) == noErr else { return [] }
    return ids.map { id in
        let pid: Int32 = readProp(id, kAudioProcessPropertyPID, Int32(-1)) ?? -1
        let input: UInt32 = readProp(id, kAudioProcessPropertyIsRunningInput, UInt32(0)) ?? 0
        var bundle = ""
        if let cf: CFString = readProp(id, kAudioProcessPropertyBundleID, "" as CFString) { bundle = cf as String }
        return ProcessInfo2(object: id, pid: pid, bundle: bundle, input: input != 0)
    }
}

/// What holds the microphone now: a call app, or a browser (with the call page its front tab names, when known).
struct CallHit: Equatable {
    let name: String  // "Teams", "Chrome"
    let bundle: String  // the app's own bundle id (helpers below it count for it)
    let browser: Bool
    let page: String?  // "Google Meet" when the browser's front tab is a call page
    /// The detector's name for the call: one call per app and page.
    var key: String { page.map { "\($0) in \(name)" } ?? name }
}

/// The question's title for this call (card C, picked by the owner on 30 Nov 2026).
func askTitleFor(_ h: CallHit) -> String {
    if !h.browser { return String(format: askTitle, h.name) }
    if let p = h.page { return "Record this \(p) call in \(h.name)?" }
    return "\(h.name) is using your microphone. Record this call?"
}

func hit(bundle: String) -> CallHit? {
    if let a = appFor(bundle, in: callApps) { return CallHit(name: a.name, bundle: a.bundle, browser: false, page: nil) }
    if let b = appFor(bundle, in: browserApps) { return CallHit(name: b.name, bundle: b.bundle, browser: true, page: nil) }
    return nil
}

protocol Source {
    func activeCall() -> CallHit?
    /// True once when someone joined the running call since the last look.
    func someoneJoined() -> Bool
}
/// Core Audio cannot tell who is on a call: the person says it in the menu ("Someone joined").
extension Source { func someoneJoined() -> Bool { false } }

final class CoreAudioSource: Source {
    /// Front tab titles by browser bundle id, read at most every 10 s (AppleScript; the Mac asks once for the
    /// Automation permission; without it there is no title and the plain "is using your microphone" question).
    var titles: [String: (at: Date, page: String?)] = [:]  // main queue only
    private var asking: Set<String> = []
    private let scriptQ = DispatchQueue(label: "orch.companion.tab-title")  // never the main queue: a hung
    // browser or the Mac's permission question must not hold up the consent question or Stop recording

    func activeCall() -> CallHit? {
        var browser: CallHit?
        for p in audioProcesses() where p.input {
            guard let h = hit(bundle: p.bundle) else { continue }
            if !h.browser { return h }  // a call app wins over a browser
            browser = browser ?? h
        }
        guard let b = browser else { return nil }
        return CallHit(name: b.name, bundle: b.bundle, browser: true, page: page(of: b.bundle))
    }

    /// The last page read for this browser (nil until the first answer); a new read starts when it is 10 s old.
    func page(of bundle: String) -> String? {
        let c = titles[bundle]
        if (c == nil || Date().timeIntervalSince(c!.at) >= 10), !asking.contains(bundle) {
            asking.insert(bundle)
            scriptQ.async { [weak self] in
                let page = frontTabTitle(bundle).flatMap(callPageIn(title:))
                DispatchQueue.main.async { self?.titles[bundle] = (Date(), page); self?.asking.remove(bundle) }
            }
        }
        return c?.page
    }
}

/// The title of the browser's front tab, or nil (not running, no permission, Firefox: no AppleScript for tabs).
/// Only the title is read, never the address or the page, and it is never written anywhere.
func frontTabTitle(_ bundle: String) -> String? {
    let what: String
    switch bundle {
    case "com.apple.Safari": what = "name of current tab of front window"
    case "org.mozilla.firefox": return nil
    default: what = "title of active tab of front window"
    }
    guard NSRunningApplication.runningApplications(withBundleIdentifier: bundle).isEmpty == false else { return nil }
    let src = "tell application id \"\(bundle)\" to if (count of windows) > 0 then get \(what)"
    var err: NSDictionary?
    return NSAppleScript(source: src)?.executeAndReturnError(&err).stringValue
}

/// Test source: "<seconds> <bundle-id> on|off" lines, applied by time since start; "<seconds> answer yes|no"
/// stands for the person's click on the question; "<seconds> join" for someone joining the running call.
final class FakeSource: Source {
    let lines: [(Double, String, Bool)]
    var answers: [(Double, Bool)]
    var joins: [Double]
    var clicks: [(Double, Bool)] = []  // "Record now" (true) and "Stop recording" (false) in the menu
    var mics: [(Double, Double)] = []  // "<seconds> mic <hz>": the microphone is switched to one at hz (0: gone)
    let start = Date()
    init(path: String) {
        let text = (try? String(contentsOfFile: path, encoding: .utf8)) ?? ""
        let rows = text.split(separator: "\n").compactMap { l -> (Double, String, String)? in
            let f = l.split(separator: " ")
            guard let t = f.first.flatMap({ Double($0) }) else { return nil }
            if f.count == 2, f[1] == "join" { return (t, "join", "") }
            if f.count == 2, f[1] == "record" || f[1] == "stop" { return (t, String(f[1]), "") }  // Record now, Stop
            guard f.count == 3 else { return nil }
            return (t, String(f[1]), String(f[2]))
        }
        lines = rows.filter { !["answer", "join", "record", "stop", "mic"].contains($0.1) }.map { ($0.0, $0.1, $0.2 == "on") }
        mics = rows.filter { $0.1 == "mic" }.compactMap { r in Double(r.2).map { (r.0, $0) } }
        clicks = rows.filter { $0.1 == "record" || $0.1 == "stop" }.map { ($0.0, $0.1 == "record") }
        answers = rows.filter { $0.1 == "answer" }.map { ($0.0, $0.2 == "yes") }
        joins = rows.filter { $0.1 == "join" }.map { $0.0 }
    }
    func someoneJoined() -> Bool {
        let now = Date().timeIntervalSince(start)
        guard let i = joins.firstIndex(where: { $0 <= now }) else { return false }
        joins.remove(at: i)
        return true
    }
    /// The next "Record now" / "Stop recording" click that is due, once.
    func dueClick() -> Bool? {
        let now = Date().timeIntervalSince(start)
        guard let i = clicks.firstIndex(where: { $0.0 <= now }) else { return nil }
        return clicks.remove(at: i).1
    }
    /// The next microphone switch that is due, once (used with --fake-mic).
    func dueMic() -> Double? {
        let now = Date().timeIntervalSince(start)
        guard let i = mics.firstIndex(where: { $0.0 <= now }) else { return nil }
        return mics.remove(at: i).1
    }
    /// The next click that is due, once.
    func dueAnswer() -> Bool? {
        let now = Date().timeIntervalSince(start)
        guard let i = answers.firstIndex(where: { $0.0 <= now }) else { return nil }
        return answers.remove(at: i).1
    }
    func activeCall() -> CallHit? {
        let now = Date().timeIntervalSince(start)
        var on: [String: Bool] = [:]
        for (t, b, v) in lines where t <= now { on[b] = v }
        for (b, v) in on.sorted(by: { $0.key < $1.key }) where v { if let h = hit(bundle: b) { return h } }
        return nil
    }
}

// MARK: - the folder orch reads

let iso: ISO8601DateFormatter = { let f = ISO8601DateFormatter(); f.formatOptions = [.withInternetDateTime]; return f }()

final class Home {
    let url: URL
    let wanted: URL
    /// orch Companion's own transcription service (ORCH-3045); tests keep its key as a file.
    lazy var own: OwnService = {
        let env = ProcessInfo.processInfo.environment["ORCH_COMPANION_TEST_KEYS"] ?? ""
        let test = CommandLine.arguments.contains("--headless") && !env.isEmpty
        return OwnService(home: url, testKeys: test ? URL(fileURLWithPath: env) : nil)
    }()
    init() {
        if let h = ProcessInfo.processInfo.environment["ORCH_COMPANION_HOME"], !h.isEmpty {
            url = URL(fileURLWithPath: h)
        } else {
            url = FileManager.default.homeDirectoryForCurrentUser
                .appendingPathComponent("Library/Application Support/orch Companion")
        }
        wanted = url.appendingPathComponent("wanted")
        for d in [url, wanted] {
            try? FileManager.default.createDirectory(at: d, withIntermediateDirectories: true,
                                                     attributes: [.posixPermissions: 0o700])
            chmod(d.path, 0o700)
        }
    }

    /// A workspace wants calls while one wanted file is fresh; files older than a day are removed.
    func isWanted() -> Bool {
        let fm = FileManager.default
        let now = Date()
        var fresh = false
        for name in (try? fm.contentsOfDirectory(atPath: wanted.path)) ?? [] where name.hasSuffix(".json") {
            let p = wanted.appendingPathComponent(name).path
            guard let a = try? fm.attributesOfItem(atPath: p), (a[.type] as? FileAttributeType) == .typeRegular,
                  let m = a[.modificationDate] as? Date else { continue }
            let age = now.timeIntervalSince(m)
            if age < wantedFresh { fresh = true } else if age > wantedForget { try? fm.removeItem(atPath: p) }
        }
        return fresh
    }

    /// The workspaces that want calls now (their wanted file is fresh), by name.
    func wantedIds() -> [String] {
        let fm = FileManager.default
        let now = Date()
        return ((try? fm.contentsOfDirectory(atPath: wanted.path)) ?? []).sorted().compactMap { name in
            guard name.hasSuffix(".json"), !name.hasPrefix("."),
                  let a = try? fm.attributesOfItem(atPath: wanted.appendingPathComponent(name).path),
                  (a[.type] as? FileAttributeType) == .typeRegular, let m = a[.modificationDate] as? Date,
                  now.timeIntervalSince(m) < wantedFresh else { return nil }
            return String(name.dropLast(5))
        }
    }

    /// Each workspace's name as it handed it over in its wanted file (also older ones, for the question after a call).
    func names() -> [String: String] {
        var out: [String: String] = [:]
        for name in (try? FileManager.default.contentsOfDirectory(atPath: wanted.path)) ?? []
        where name.hasSuffix(".json") && !name.hasPrefix(".") {
            guard let d = try? Data(contentsOf: wanted.appendingPathComponent(name)), d.count < 8192,
                  let o = try? JSONSerialization.jsonObject(with: d) as? [String: Any],
                  let n = o["name"] as? String, !n.isEmpty else { continue }
            out[String(name.dropLast(5))] = String(n.prefix(40))
        }
        return out
    }

    /// Finished calls made while several workspaces used Companion that wait for the person's pick, oldest first.
    func unpicked() -> [Unpicked] {
        let rec = url.appendingPathComponent("recordings")
        var out: [Unpicked] = []
        for name in (try? FileManager.default.contentsOfDirectory(atPath: rec.path)) ?? [] {
            let dir = rec.appendingPathComponent(name)
            guard let d = try? Data(contentsOf: dir.appendingPathComponent("info.json")), d.count < 65536,
                  let o = try? JSONSerialization.jsonObject(with: d) as? [String: Any],
                  (o["id"] as? String) == name, ["done", "stopped"].contains(o["state"] as? String ?? ""),
                  let ws = o["for"] as? [String], ws.count > 1, readPick(dir) == nil,
                  let s = o["started"] as? String, let started = iso.date(from: s) else { continue }
            out.append(Unpicked(id: name, dir: dir, app: o["app"] as? String ?? "call", started: started, workspaces: ws))
        }
        return out.sorted { $0.started < $1.started }
    }

    /// Workspaces whose wanted file (any age, at most a day) holds a service but is not fresh: not running now.
    func asleep() -> Set<String> {
        let fresh = Set(wantedIds())
        var out: Set<String> = []
        for name in (try? FileManager.default.contentsOfDirectory(atPath: wanted.path)) ?? []
        where name.hasSuffix(".json") && !name.hasPrefix(".") {
            let id = String(name.dropLast(5))
            if !fresh.contains(id), serviceIn(wanted.appendingPathComponent(name)) != nil { out.insert(id) }
        }
        return out
    }

    /// The services of the workspaces only (no Keychain read: safe on the main thread).
    func workspaceServices() -> [String: Service] {
        var out: [String: Service] = [:]
        for id in wantedIds() { out[id] = serviceIn(wanted.appendingPathComponent(id + ".json")) }
        return out
    }

    /// The transcription service each wanting workspace handed over (only fresh wanted files count), and orch
    /// Companion's own one under `ownServiceId` (ORCH-3045).
    func services() -> [String: Service] {
        var out: [String: Service] = [:]
        for id in wantedIds() { out[id] = serviceIn(wanted.appendingPathComponent(id + ".json")) }
        if let s = own.load() { out[ownServiceId] = s }
        return out
    }

    func write(_ obj: [String: Any]) {
        guard let data = try? JSONSerialization.data(withJSONObject: obj, options: [.sortedKeys]) else { return }
        let tmp = url.appendingPathComponent(".now.json.part")
        let dst = url.appendingPathComponent("now.json")
        FileManager.default.createFile(atPath: tmp.path, contents: data, attributes: [.posixPermissions: 0o600])
        _ = rename(tmp.path, dst.path)
    }
}

struct Unpicked {
    let id: String
    let dir: URL
    let app: String
    let started: Date
    let workspaces: [String]
}

// MARK: - the job

/// The ticket chosen on the card, next to the recording (ticket.json, 0600): {"v":1,"ticket"?,"new_ticket"}.
/// orch puts the transcript on it once it is done (orch workspace companion deliver / new-ticket).
@discardableResult
func writeTicketChoice(_ folder: URL, _ c: CardChoice) -> Bool {
    guard c.ticket != nil || c.newTicket || c.remote != nil || c.byRule else { return false }
    var o: [String: Any] = ["v": 1, "new_ticket": c.newTicket]
    if c.byRule { o["rule"] = true }  // "Always for this meeting" sent it (feature 6)
    if let t = c.ticket { o["ticket"] = t }
    if let r = c.remote { o["remote"] = String(r.prefix(80)) }
    guard let d = try? JSONSerialization.data(withJSONObject: o, options: [.sortedKeys]) else { return false }
    let tmp = folder.appendingPathComponent(".ticket.json.part")
    guard FileManager.default.createFile(atPath: tmp.path, contents: d, attributes: [.posixPermissions: 0o600])
    else { return false }
    return rename(tmp.path, folder.appendingPathComponent("ticket.json").path) == 0
}

func readTicketChoice(_ folder: URL) -> CardChoice? {
    guard let d = try? Data(contentsOf: folder.appendingPathComponent("ticket.json")), d.count < 4096,
          let o = try? JSONSerialization.jsonObject(with: d) as? [String: Any], o["v"] as? Int == 1 else { return nil }
    return CardChoice(workspace: nil, remote: o["remote"] as? String, ticket: o["ticket"] as? String,
                      newTicket: o["new_ticket"] as? Bool ?? false, byRule: o["rule"] as? Bool ?? false)
}

final class Watcher {
    let home = Home()
    let source: Source
    var detector = Detector()
    /// Watching for calls: on while "Offer to record calls" is on (the menu; on by default). Before ORCH-1722's
    /// overhaul only a workspace's fresh wanted file turned it on, so with no workspace set up a call did nothing.
    var wanted = false
    /// The call running now, as the source saw it when it started.
    var hit: CallHit?
    var lastHit: CallHit?
    /// Browsers the person said "Not today" for: no question from them until this time (the next midnight).
    var quietUntil: [String: Date] = [:]
    /// What the person chose on the card for this call (workspace, ticket); nil = the old way (every wanting one).
    var choice: CardChoice?
    var lastWrite = Date.distantPast
    let instance = UUID().uuidString.prefix(8).lowercased()
    var onChange: ((String) -> Void)?
    var consent: Consent? = nil
    var consentAt: Date? = nil
    var onAsk: ((String, Bool) -> Void)?  // the call app; true when asked again because someone joined
    var onCallEnd: (() -> Void)?
    var onPick: (() -> Void)?
    /// The rule of the calendar meeting running now, if it has one (feature 6): Record Now sends it there too.
    var ruleNow: (() -> CardChoice?)?

    /// The person ticked the workspaces that get this call.
    func picked(_ u: Unpicked, _ ids: [String]) {
        let ok = ids.filter { u.workspaces.contains($0) }
        guard writePick(u.dir, ok) else { return }
        transcriber.tryNow()
        lastWrite = .distantPast
        onChange?(menuWords)
    }
    var recording: Recording?
    var recordProblem: String?
    var stoppedThisCall = false
    var fakeAudio = false
    /// Tests (--fake-mic): the real microphone path on a fake device that "<seconds> mic <hz>" lines switch.
    var fakeMicOn = false
    var fakeMic: FakeMicEngine?
    func newFakeMic() -> FakeMicEngine? {
        fakeMic = fakeMicOn ? FakeMicEngine([FakeMicEngine.device(48000)], feeds: true) : nil
        return fakeMic
    }
    var keys: KeyStore = KeychainStore()
    lazy var transcriber: Transcriber = {
        let t = Transcriber(home: home.url, keys: keys)
        t.currentId = { [weak self] in self?.currentRecordingId }
        t.asleep = { [home] in home.asleep() }
        t.onChange = { [weak self] in guard let self else { return }; self.lastWrite = .distantPast; self.onChange?(self.menuWords) }
        return t
    }()
    var lastPoke = Date.distantPast
    var lastLeftOpenLook = Date()  // start() looks first; tests that only call tick() never look
    var closingLeftOpen = false
    let lockId = NSLock()
    var recordingIdNow: String?
    var currentRecordingId: String? { lockId.lock(); defer { lockId.unlock() }; return recordingIdNow }

    var isRecording: Bool { recording != nil }
    /// A recording runs but takes no audio: someone joined and the person has not answered yet.
    var isPaused: Bool { recording?.isPaused ?? false }

    /// An in-person recording runs ("Record now"): it is not tied to a call and only the person stops it.
    var isInPerson: Bool { recording?.inPerson ?? false }

    /// "Record now" (ORCH-3045): record this Mac's microphone now, with no call, e.g. for a meeting in a room.
    /// The click is the person's word that everyone there agreed. Not while another recording runs.
    func recordNow() {
        guard recording == nil else { return }
        var (forWs, remote) = forInPerson()
        let rule = ruleNow?().flatMap { c -> CardChoice? in
            guard let w = c.workspace else { return nil }
            let via = MeetingWorkspace(id: w, name: "").via ?? w
            return home.wantedIds().contains(via) ? c : nil
        }
        if let c = rule, let w = c.workspace { forWs = [MeetingWorkspace(id: w, name: "").via ?? w]; remote = c.remote }
        do {
            recording = try Recording(home: home.url, keys: keys, app: inPersonApp, bundles: [], consentAt: Date(),
                                      fake: fakeAudio, forWorkspaces: forWs, inPerson: true, fakeMic: newFakeMic()) { [weak self] why in
                DispatchQueue.main.async { self?.recordingStopped(why) }
            }
            recordProblem = nil
            // a workspace on another computer named in Settings gets it through the one on this Mac, as from the card
            if let r = recording, let c = rule { writeTicketChoice(r.folder, c) }
            else if let r = recording, let rm = remote { writeTicketChoice(r.folder, CardChoice(workspace: forWs.first, remote: rm, ticket: nil)) }
        } catch CaptureError.key {
            recordProblem = "Not recording: the key could not be kept in the Keychain"
        } catch {
            recordProblem = "Not recording: allow Microphone for orch Companion"
        }
        lastWrite = .distantPast
        onChange?(menuWords)
    }

    /// Who gets an in-person recording: the workspace named in Settings (one on another computer through the
    /// workspace on this Mac it is paired with), else the only one, else (several) the person picks after it, as
    /// after a call; with none it stays on this Mac.
    func forInPerson() -> ([String], remote: String?) {
        let wanted = home.wantedIds()
        let saved = UserDefaults.standard.string(forKey: defaultWorkspaceKey) ?? ""
        let w = MeetingWorkspace(id: saved, name: "")
        if let via = w.via, let rm = w.remote, wanted.contains(via) { return ([via], rm) }
        let d = cardDefault(saved: saved, offered: wanted)
        return (d.isEmpty ? wanted : [d], nil)
    }

    /// Step 4: record while the gate is open; never without it. Called on the main queue after every change.
    func keepRecordingInStep() {
        if isInPerson { return }  // "Record now" runs until the person stops it, call or no call
        let open = mayRecord(call: inCall, consent: consent)
        if open, recording == nil, !stoppedThisCall, case .call(let app, _) = detector.state, let at = consentAt {
            let bundles: Set<String> = hit.map { [$0.bundle] } ?? Set(callApps.filter { $0.value == app }.map { $0.key })
            do {
                recording = try Recording(home: home.url, keys: keys, app: app, bundles: bundles, consentAt: at,
                                          fake: fakeAudio, forWorkspaces: forNow(), fakeMic: newFakeMic()) { [weak self] why in
                    DispatchQueue.main.async { self?.recordingStopped(why) }
                }
                recordProblem = nil
                if let r = recording, let c = choice { writeTicketChoice(r.folder, c) }
            } catch CaptureError.key {
                recordProblem = "Not recording: the key could not be kept in the Keychain"
                stoppedThisCall = true
            } catch {
                recordProblem = "Not recording: allow Microphone and Screen & System Audio Recording for orch Companion"
                stoppedThisCall = true
            }
            lastWrite = .distantPast
        } else if open, let r = recording, r.isPaused {
            r.resume()
            lastWrite = .distantPast
        } else if !open, let r = recording {
            if inCall && consent == .asked {
                if !r.isPaused { r.pause(); lastWrite = .distantPast }
            } else {
                r.stop(why: !inCall ? "the call ended" : r.isPaused ? "not everyone agreed" : "the answer changed")
            }
        }
    }

    /// Someone joined the running call (the menu, or a source that can tell): ask again; until the answer the
    /// recording takes nothing, and "Don't record" or no answer records nothing of this new part.
    func someoneJoined() {
        guard inCall, consent == .agreed, case .call(let app, _) = detector.state else { return }
        consent = consentAfterJoin(consent)
        consentAt = nil
        keepRecordingInStep()
        onAsk?(app, true)
        onChange?(menuWords)
    }

    func recordingStopped(_ why: String) {
        let done = recording
        recording = nil
        if let r = done {
            // Which workspace gets it: a call made for one workspace goes to it; with several the person picks.
            if r.forWs.count == 1 { writePick(r.folder, r.forWs); transcriber.tryNow() }
            else if r.forWs.count > 1 { onPick?() }
        }
        if !["the call ended", "you stopped it", "the answer changed", "not everyone agreed"].contains(why) {
            recordProblem = "Recording stopped: \(why)"
            stoppedThisCall = true  // a failure is not retried in this call (no new folder and key every second)
        }
        lastWrite = .distantPast
        onChange?(menuWords)
    }

    /// The person chose Stop recording: it stays off for the rest of this call.
    func stopRecording() {
        if isInPerson { recording?.stop(why: "you stopped it"); if inCall { stoppedThisCall = true }; return }
        stoppedThisCall = true
        recording?.stop(why: "you stopped it")
    }

    var inCall: Bool { if case .call = detector.state { return wanted } else { return false } }

    /// The person's answer to "Record this call?"; only for the call that runs now and only once asked.
    func answer(_ yes: Bool) {
        guard inCall, consent == .asked else { return }
        consent = yes ? .agreed : .declined
        consentAt = Date()
        lastWrite = .distantPast  // write at the next tick
        onChange?(menuWords)
    }

    init(source: Source) { self.source = source }

    /// The workspaces this recording is for: the one chosen on the card (none = only this Mac), else every one
    /// that wants calls now (then the person picks after the call).
    func forNow() -> [String] {
        guard let c = choice else { return home.wantedIds() }
        guard let w0 = c.workspace else { return [] }
        let w = MeetingWorkspace(id: w0, name: "").via ?? w0  // a remote one goes through the one on this Mac
        guard home.wantedIds().contains(w) else { return [] }
        return [w]
    }

    /// "Not today for Chrome": that browser asks nothing more until midnight; a running question for it is a no.
    func notToday() {
        guard let h = hit, h.browser else { return }
        quietUntil[h.bundle] = Calendar.current.startOfDay(for: Date().addingTimeInterval(86400))
        answer(false)
    }

    /// The question's title for the running call.
    var askTitleNow: String {
        if let h = hit { return askTitleFor(h) }
        if case .call(let app, _) = detector.state { return String(format: askTitle, app) }
        return ""
    }

    var stateWord: String {
        if !wanted { return "inactive" }
        if case .call = detector.state { return "call" }
        return "idle"
    }

    var menuWords: String {
        if let r = recording, r.inPerson {
            let f = DateFormatter(); f.dateFormat = "HH:mm"
            return "In-person meeting since \(f.string(from: r.startedAt)): recording"
        }
        switch detector.state {
        case .call(let app, let since) where wanted:
            let f = DateFormatter(); f.dateFormat = "HH:mm"
            let what = isPaused ? "paused, waiting for your answer" : isRecording ? "recording"
                : recordProblem ?? (consent == .agreed ? "everyone agreed"
                : consent == .declined ? "not recorded" : "waiting for your answer")
            return "Call in \(app) since \(f.string(from: Date(timeIntervalSince1970: since))): \(what)"
        default:
            if let p = recordProblem { return p }  // Record now could not start
            return wanted ? "Watching for calls: Teams, Zoom, Meet in your browser" : "Not asking about calls (turned off)"
        }
    }

    func tick() {
        let now = Date()
        var changed = false
        let w = offerCalls()
        _ = home.isWanted()  // still tidies old wanted files
        let before = inCall
        if w != wanted { wanted = w; changed = true; if !w { detector = Detector() } }
        if wanted {
            var h = source.activeCall()
            if let b = h, b.browser, let q = quietUntil[b.bundle], now < q { h = nil }
            if h != nil { lastHit = h }
            changed = detector.step(now: now.timeIntervalSince1970, active: h?.key) || changed
        }
        if inCall != before {
            if inCall, case .call(let app, _) = detector.state {
                hit = lastHit?.key == app ? lastHit : nil
                consentAt = nil
                if isInPerson {
                    // Record now runs: this call is not asked about and not recorded on its own (Stop ends both)
                    consent = nil
                    stoppedThisCall = true
                } else {
                    consent = .asked
                    onAsk?(app, false)
                }
            } else {
                hit = nil
                choice = nil
                consent = nil
                consentAt = nil
                stoppedThisCall = false
                recordProblem = nil
                onCallEnd?()
            }
        }
        if inCall, source.someoneJoined(), consent == .agreed { someoneJoined(); changed = true }
        if let fake = source as? FakeSource, let yes = fake.dueAnswer() { answer(yes); changed = true }
        if let fake = source as? FakeSource, let hz = fake.dueMic() { fakeMic?.switchTo(hz) }
        if let fake = source as? FakeSource, let on = fake.dueClick() { if on { recordNow() } else { stopRecording() }; changed = true }
        let wasRecording = isRecording
        keepRecordingInStep()
        if isRecording != wasRecording { changed = true }
        lockId.lock(); recordingIdNow = recording?.id; lockId.unlock()
        if now.timeIntervalSince(lastLeftOpenLook) >= leftOpenEvery { closeLeftOpenSoon(now: now, quietFor: 2 * leftOpenEvery) }
        if now.timeIntervalSince(lastPoke) >= 5 {
            lastPoke = now
            transcriber.poke(current: recording?.id, services: { [home] in home.services() })
        }
        if changed || now.timeIntervalSince(lastWrite) >= heartbeat {
            var obj: [String: Any] = ["v": 1, "state": stateWord, "updated": iso.string(from: now),
                                      "instance": String(instance), "pid": Int(getpid())]
            if wanted, case .call(let app, let since) = detector.state {
                obj["app"] = app
                obj["observed_since"] = iso.string(from: Date(timeIntervalSince1970: since))
                obj["consent"] = consent?.rawValue ?? "asked"
                if let at = consentAt { obj["consent_at"] = iso.string(from: at) }
            }
            obj["may_record"] = mayRecord(call: inCall, consent: consent)
            obj["recording"] = isRecording && !isPaused
            if let r = recording {
                obj["recording_id"] = r.id
                obj["recording_since"] = iso.string(from: r.startedAt)
                if r.isPaused { obj["paused"] = true }
            }
            if let p = recordProblem { obj["problem"] = p }
            if let p = transcriber.problem { obj["transcript_problem"] = p }
            home.write(obj)
            lastWrite = now
            if changed { onChange?(menuWords) }
        }
    }

    /// A recording nobody makes any more still says "recording": a crash, a forced quit, or another orch Companion
    /// that ended in the meantime (ORCH-3028, ORCH-3047). It becomes "stopped", so it is listed, picked and
    /// transcribed with what was recorded. Looked for on start and then once a minute; closed off the main
    /// thread, as reading a long track takes a moment. One look at a time.
    func closeLeftOpenSoon(now: Date = Date(), quietFor: Double = 0) {
        lastLeftOpenLook = now
        if closingLeftOpen { return }
        let open = leftOpenRecordings(home: home.url, current: recording?.id, quietFor: quietFor)
        if open.isEmpty { return }
        closingLeftOpen = true
        DispatchQueue.global(qos: .utility).async { [weak self, home, keys] in
            closeLeftOpen(home: home.url, keys: keys, ids: open)
            DispatchQueue.main.async { self?.closingLeftOpen = false }
        }
    }

    func start() {
        closeLeftOpenSoon()  // found now, before a new recording can start
        tick()
        Timer.scheduledTimer(withTimeInterval: 1.0, repeats: true) { [weak self] _ in self?.tick() }
    }
}

let pickTitle = "Which workspace gets this call?"
let pickText = "Only the workspaces you tick get the %@ call of %@ and its transcript."
let pickOk = "Give it to them"
let pickLater = "Later"

/// After a call made while several workspaces used Companion: which of them get it. Closing it keeps it waiting.
final class PickPanel: NSObject {
    var panel: NSPanel?
    var boxes: [(String, NSButton)] = []
    var ok: NSButton?
    var current: Unpicked?
    let onPick: (Unpicked, [String]) -> Void
    init(onPick: @escaping (Unpicked, [String]) -> Void) { self.onPick = onPick }

    static func when(_ d: Date) -> String {
        let f = DateFormatter(); f.dateFormat = "HH:mm"; return f.string(from: d)
    }

    func show(_ u: Unpicked, names: [String: String]) {
        close()
        current = u
        let p = make(u, names: names)
        if let screen = NSScreen.main {
            let f = screen.visibleFrame
            p.setFrameTopLeftPoint(NSPoint(x: f.maxX - 400, y: f.maxY - 12))
        }
        p.orderFrontRegardless()
        panel = p
    }

    /// The question as a picture, never shown on screen (for the review card): --render-pick out.png
    func render(to path: String) -> Bool {
        let u = Unpicked(id: "x", dir: URL(fileURLWithPath: "/nonexistent"), app: "Teams",
                         started: Calendar.current.date(bySettingHour: 11, minute: 21, second: 0, of: Date()) ?? Date(),
                         workspaces: ["a", "b"])
        let p = make(u, names: ["a": "Personal", "b": "Work"])
        guard let view = p.contentView else { return false }
        view.appearance = NSAppearance(named: .aqua)
        view.wantsLayer = true
        view.layer?.backgroundColor = NSColor(white: 0.93, alpha: 1).cgColor
        view.layoutSubtreeIfNeeded()
        view.setFrameSize(NSSize(width: 380, height: max(view.fittingSize.height, 150)))
        view.layoutSubtreeIfNeeded()
        guard let rep = view.bitmapImageRepForCachingDisplay(in: view.bounds) else { return false }
        view.cacheDisplay(in: view.bounds, to: rep)
        guard let png = rep.representation(using: .png, properties: [:]) else { return false }
        return FileManager.default.createFile(atPath: path, contents: png)
    }

    func make(_ u: Unpicked, names: [String: String]) -> NSPanel {
        let p = NSPanel(contentRect: NSRect(x: 0, y: 0, width: 380, height: 150),
                        styleMask: [.titled, .closable, .nonactivatingPanel, .utilityWindow],
                        backing: .buffered, defer: false)
        p.title = "orch Companion"
        p.level = .floating
        p.isFloatingPanel = true
        p.hidesOnDeactivate = false
        let title = NSTextField(labelWithString: pickTitle)
        title.font = .boldSystemFont(ofSize: 14)
        let text = NSTextField(wrappingLabelWithString: String(format: pickText, u.app, PickPanel.when(u.started)))
        let shown = u.workspaces.enumerated().map { i, id in names[id] ?? "Workspace \(i + 1)" }
        boxes = u.workspaces.enumerated().map { i, id in
            // Two workspaces with the same name are told apart by the start of their id (never two equal boxes).
            let title = shown.filter { $0 == shown[i] }.count > 1 ? "\(shown[i]) (\(id.prefix(6)))" : shown[i]
            let b = NSButton(checkboxWithTitle: title, target: self, action: #selector(ticked))
            b.state = .off  // nothing is ticked for the person: nothing goes anywhere unless picked
            return (id, b)
        }
        let okB = NSButton(title: pickOk, target: self, action: #selector(give))
        okB.keyEquivalent = "\r"
        okB.isEnabled = false
        ok = okB
        let later = NSButton(title: pickLater, target: self, action: #selector(laterPressed))
        let stack = NSStackView(views: [title, text] + boxes.map { $0.1 } + [NSStackView(views: [later, okB])])
        stack.orientation = .vertical
        stack.alignment = .leading
        stack.spacing = 10
        stack.edgeInsets = NSEdgeInsets(top: 16, left: 16, bottom: 16, right: 16)
        p.contentView = stack
        return p
    }

    func close() { panel?.close(); panel = nil; current = nil }
    @objc func ticked() { ok?.isEnabled = boxes.contains { $0.1.state == .on } }
    @objc func laterPressed() { close() }
    @objc func give() {
        guard let u = current else { return }
        let ids = boxes.filter { $0.1.state == .on }.map { $0.0 }
        guard !ids.isEmpty else { return }
        close()
        onPick(u, ids)
    }
}

final class MenuApp: NSObject, NSApplicationDelegate {
    let watcher: Watcher
    var item: NSStatusItem!
    /// The top line (menu draft A, ORCH-3432): the icon, "orch Companion" and what it does right now.
    let status = NSMenuItem(title: "", action: nil, keyEquivalent: "")
    let stopItem = NSMenuItem(title: "Stop Recording", action: #selector(menuStop), keyEquivalent: "")
    let recordNowItem = NSMenuItem(title: "Record Now", action: #selector(menuRecordNow), keyEquivalent: "")
    let yesItem = NSMenuItem(title: askYes, action: #selector(menuYes), keyEquivalent: "")
    let noItem = NSMenuItem(title: askNo, action: #selector(menuNo), keyEquivalent: "")
    let joinedItem = NSMenuItem(title: "Ask Everyone Again", action: #selector(menuJoined), keyEquivalent: "")
    /// "Needs you" (draft A): a transcript to try again, a recording that waits for its workspace.
    let needsHeader = NSMenuItem.sectionHeader(title: "Needs you")
    let recentHeader = NSMenuItem.sectionHeader(title: "Recent")
    let hotkey = RecordHotkey()
    var clock: Timer?
    lazy var ask: AskPanel = {
        let a = AskPanel { [weak self] yes in self?.watcher.answer(yes) }
        a.onChoice = { [weak self] c0 in
            var c = c0
            c.remote = c.workspace.flatMap { MeetingWorkspace(id: $0, name: "").remote }
            self?.watcher.choice = c
        }
        a.onNotToday = { [weak self] in self?.watcher.notToday() }
        a.onAlways = { [weak self] m, c, keep in
            guard let self else { return }
            let name = self.ask.workspaces.first { $0.id == c.workspace }?.name ?? "Workspace"
            applyAlways(self.watcher.home.url, meeting: m, choice: c, always: keep, workspaceName: name)
            self.settings.refresh()
        }
        a.onTurnOn = { [weak self] in self?.workspaces.openAny() }
        a.tickets = { [weak self] name, words, done in self?.lookUpTickets(name, words, done) }
        return a
    }()
    lazy var ready: ReadyCard = {
        let r = ReadyCard()
        r.tickets = { [weak self] name, words, done in self?.lookUpTickets(name, words, done) }
        r.onOpen = { [weak self] m in self?.transcriptWindow.show(m) }
        r.onTicket = { [weak self] m, c in writeTicketChoice(m.dir, c); self?.meetings.refresh() }
        return r
    }()
    /// Paired workspaces on other computers, per workspace on this Mac that takes meetings (orch: remotes).
    var remotes: [MeetingWorkspace] = []

    func refreshRemotes() {
        guard let orch = findOrch() else { return }
        let names = watcher.home.names()
        let local = watcher.home.wantedIds().compactMap { w -> (String, String, String)? in
            guard let n = names[w], let id = workspaces.id(named: n) else { return nil }
            return (w, n, id)
        }
        DispatchQueue.global().async { [weak self] in
            var out: [MeetingWorkspace] = []
            for (w, n, id) in local {
                let rows = (runOrch(orch, ["remotes", id], timeout: 10).json?["remotes"] as? [[String: Any]]) ?? []
                for r in rows.prefix(20) {
                    if let name = r["name"] as? String, !name.isEmpty, !name.contains(":") {
                        out.append(remoteWorkspace(via: w, viaName: n, name: String(name.prefix(60))))
                    }
                }
            }
            DispatchQueue.main.async { if self?.remotes != out { self?.remotes = out; self?.refreshMeetings() } }
        }
    }

    /// Meetings whose "Transcript ready" card was shown (or that were done before this start).
    var readySeen: Set<String>? = nil

    /// Open tickets of a workspace (by its name) from orch: key and title only.
    func lookUpTickets(_ name: String, _ words: String, _ done: @escaping ([TicketRow]?) -> Void) {
        guard let id = workspaces.id(named: name), let orch = findOrch() else { done(nil); return }
        DispatchQueue.global().async {
            var argv = ["tickets", id]
            if !words.isEmpty { argv += ["--q", String(words.prefix(60))] }
            let rows = parseTickets(runOrch(orch, argv, timeout: 5).json)
            DispatchQueue.main.async { done(rows) }
        }
    }

    /// A transcript that became ready since the last look gets the "Transcript ready" card (the newest one).
    func showReadyCards() {
        let done = Set(meetings.list.filter { $0.transcript == "done" }.map(\.id))
        guard let seen = readySeen else { readySeen = done; return }  // the first look shows nothing
        if let m = meetings.list.first(where: { done.contains($0.id) && !seen.contains($0.id) }) {
            let names = watcher.home.names()
            ready.show(m, workspace: m.workspaces.first.flatMap { names[$0] })
        }
        readySeen = seen.union(done)
    }
    let offerItem = NSMenuItem(title: "Ask When a Call Starts", action: #selector(menuOffer), keyEquivalent: "")
    lazy var meetings: Meetings = {
        let m = Meetings(home: watcher.home.url)
        m.names = { [weak self] in self?.watcher.home.names() ?? [:] }
        m.orchId = { [weak self] n in self?.workspaces.id(named: n) }
        m.onChange = { [weak self] in
            self?.refreshMeetings(); self?.showReadyCards(); if let self { self.refresh(self.watcher.menuWords) }
        }
        m.calendar = CalendarNames()
        return m
    }()
    let transcriptWindow = TranscriptWindow()
    lazy var check: CheckCard = {
        let c = CheckCard()
        c.run = { [weak self] done in guard let self else { return }; runChecks(home: self.watcher.home, done: done) }
        c.onFix = { [weak self] id in
            if id == "permissions" { self?.setup.show() } else if id == "settings" { self?.settings.show() }
        }
        return c
    }()
    let meetingsAnchor = NSMenuItem.separator()
    var meetingItems: [NSMenuItem] = []

    /// The newest recordings (3) under "Recent" (menu draft A, ORCH-3432): the name on one line, when, how long
    /// and where it went under it, both cut at the menu's width; a mark only for a problem or work in progress.
    /// A click opens it in the Recordings window. "All Recordings…" opens the window.
    func refreshMeetings() {
        guard let menu = item.menu else { return }
        meetingItems.forEach { menu.removeItem($0) }
        meetingItems = []
        var rows: [NSMenuItem] = [recentHeader]
        recentHeader.isHidden = meetings.list.isEmpty
        for (i, m) in meetings.list.prefix(3).enumerated() {
            let it = NSMenuItem(title: meetingTitle(m), action: #selector(menuOpenMeeting(_:)), keyEquivalent: "")
            it.attributedTitle = menuRow(meetingTitle(m), "\(meetingWhen(m.started)) · \(minutesWords(m.minutes)) · \(lowerFirst(menuStateWords(m)))")
            it.toolTip = meetingTitle(m)
            if let mark = recordingMark(m) { it.image = NSImage(systemSymbolName: mark, accessibilityDescription: nil) }
            it.tag = i
            it.target = self
            rows.append(it)
        }
        let all = NSMenuItem(title: "All Recordings…", action: #selector(menuAllMeetings), keyEquivalent: "r")
        all.target = self
        rows.append(all)
        let at = menu.index(of: meetingsAnchor)
        for (k, r) in rows.enumerated() { menu.insertItem(r, at: at + 1 + k) }
        meetingItems = rows
        recordings.reload()
    }

    @objc func menuOpenMeeting(_ m: NSMenuItem) {
        guard m.tag < meetings.list.count else { return }
        recordings.show(select: meetings.list[m.tag].id)
    }
    @objc func menuAllMeetings() { recordings.show() }
    @objc func menuSettings() { settings.show() }
    lazy var recordings: RecordingsWindow = {
        let r = RecordingsWindow()
        r.list = { [weak self] in self?.meetings.list ?? [] }
        r.names = { [weak self] in self?.watcher.home.names() ?? [:] }
        r.keys = watcher.keys
        r.onDelete = { [weak self] m in guard let self else { return }; self.meetings.delete(m, keys: self.watcher.keys) }
        r.onTryAgain = { [weak self] in self?.menuTryAgain() }
        r.onCheckConnection = { [weak self] in self?.check.show() }
        r.onAddTodos = { [weak self] m, done in self?.meetings.addTodos(m, done: done) }
        return r
    }()
    lazy var settings: SettingsWindow = {
        let s = SettingsWindow()
        s.serviceFrom = { [weak self] in
            guard let self else { return nil }
            let names = self.watcher.home.names()
            return self.watcher.home.workspaceServices().keys.sorted().compactMap { names[$0] }.first
        }
        s.transcriptProblem = { [weak self] in self?.watcher.transcriber.problem }
        s.own = watcher.home.own
        s.onServiceChanged = { [weak self] in self?.menuTryAgain() }
        s.workspacesHere = { [weak self] in
            guard let self else { return [] }
            let names = self.watcher.home.names()
            return self.watcher.home.wantedIds().compactMap { names[$0] }
        }
        s.workspacesRemote = { [weak self] in self?.remotes.map(\.name) ?? [] }
        s.targets = { [weak self] in
            guard let self else { return [] }
            let names = self.watcher.home.names()
            return self.watcher.home.wantedIds().map { ($0, names[$0] ?? "Workspace") } + self.remotes.map { ($0.id, $0.name) }
        }
        s.updateStatus = { [weak self] in self?.updater.status ?? "" }
        s.onAsk = { [weak self] on in
            UserDefaults.standard.set(on, forKey: "offerCalls")
            self?.offerItem.state = on ? .on : .off
            self?.watcher.tick()
        }
        s.onPermissions = { [weak self] in self?.setup.show() }
        s.onCheckUpdate = { [weak self] in self?.updater.check() }
        s.onHotkey = { [weak self] on in self?.hotkey.apply(on: on); if let self { self.refresh(self.watcher.menuWords) } }
        s.hotkeyRegistered = { [weak self] in self?.hotkey.registered ?? false }
        s.onCheck = { [weak self] in self?.check.show() }
        s.calendar = meetings.calendar
        s.onCalendar = { [weak self] in self?.meetings.refresh() }
        s.rulesHome = watcher.home.url
        return s
    }()
    let setup = SetupWindow()
    let updater = Updater()
    let transcriptItem = NSMenuItem(title: "", action: nil, keyEquivalent: "")
    let pickItem = NSMenuItem(title: "", action: #selector(menuPick), keyEquivalent: "")
    lazy var pick = PickPanel { [weak self] u, ids in self?.watcher.picked(u, ids) }
    let workspaces = Workspaces()  // ORCH-1722: the workspaces on this Mac (workspaces.swift)
    lazy var wsBuilder = WorkspaceMenuBuilder(ws: workspaces)
    let wsAnchor = NSMenuItem.separator()
    init(watcher: Watcher) { self.watcher = watcher }

    /// The workspaces on this Mac (ORCH-1722) sit in one "Workspaces" submenu, shown only when orch is on this Mac:
    /// orch Companion works on its own without them (ORCH-3045).
    let wsItem = NSMenuItem(title: "Workspaces", action: nil, keyEquivalent: "")
    let wsMenu = NSMenu(title: "Workspaces")
    // MARK: This Mac (ORCH-4451, draft B)

    let thisMacItem = NSMenuItem(title: thisMacMenuSignedOut, action: #selector(menuThisMac), keyEquivalent: "")
    let activityItem = NSMenuItem(title: "Activity…", action: #selector(menuActivity), keyEquivalent: "")
    let pauseItem = NSMenuItem(title: "", action: #selector(menuThisMac), keyEquivalent: "")
    var signInSession: ASWebAuthenticationSession?
    @MainActor lazy var mac: MacLink = {
        let l = MacLink.withActions(home: watcher.home.url, keys: EnclaveKeyStore(), tokens: KeychainTokenStore())
        l.onChange = { [weak self] in DispatchQueue.main.async { self?.refreshMac() } }
        l.showCard = { [weak self] a, done in DispatchQueue.main.async { self?.macCards.show(a, answer: done) } }
        l.closeCard = { [weak self] id in DispatchQueue.main.async { self?.macCards.close(id) } }
        // the pause after 5 No answers shows under Needs you in the menu (no notification: Companion asks for none)
        l.notify = { [weak self] _ in DispatchQueue.main.async { self?.refreshMac() } }
        // wave 2 (ORCH-4580): the steps of a watched session; one Activity line per batch
        macControl.activity = { [weak l, weak self] a in
            l?.files.log(a); l?.onChange()
            DispatchQueue.main.async { if let sid = l?.session.running?.sid { self?.macSign.noteStep(sid: sid, line: a.what) } }
        }
        l.control = macControl
        macControl.stillAllowed = { [weak l] s in l?.sessionStillAllowed(s) ?? "off" }
        // the "Helper is using your Mac" sign (ORCH-4661, draft B): frame and corner panel; no session starts without it
        l.showSession = { [weak self] s in self?.macSign.show(s) }
        l.showStopped = { [weak self] s, _ in self?.macSign.showStopped(s) }
        l.signReady = true
        return l
    }()
    @MainActor lazy var macSign: MacSign = {
        let g = MacSign()
        g.running = { [weak self] in self.flatMap { m in m.mac.session.running.map { ($0, m.mac.session.outside) } } }
        g.stoppedNow = { [weak self] in self?.mac.session.stopped }
        g.lastStop = { [weak self] in self?.mac.session.lastStop }
        g.frontApp = {
            let a = NSWorkspace.shared.frontmostApplication
            return (a?.localizedName ?? "", a?.bundleIdentifier ?? "")
        }
        g.onStop = { [weak self] in self?.mac.endSession(.stopButton) }
        g.onResume = { [weak self] in self?.mac.resumeSession() ?? false }
        g.onActivity = { [weak self] in self?.menuActivity() }
        g.onChange = { [weak self] in self?.refreshHelperItems() }
        return g
    }()
    let helperItem = NSMenuItem(title: "", action: nil, keyEquivalent: "")
    let stopHelperItem = NSMenuItem(title: "Stop helper", action: #selector(menuStopHelper), keyEquivalent: "")
    @MainActor @objc func menuStopHelper() { mac.endSession(.stopButton) }
    /// The menu while a session runs or may be resumed: its state line and Stop helper on top.
    @MainActor func refreshHelperItems() {
        let line = macSign.menuLine()
        helperItem.title = line ?? ""
        helperItem.isHidden = line == nil
        stopHelperItem.isHidden = mac.session.running == nil
    }
    let macControl = MacControl()
    @MainActor lazy var macCards: MacCards = {
        let c = MacCards()
        c.onChangeRule = { [weak self] in self?.thisMac.show(.rules) }
        return c
    }()
    @MainActor lazy var thisMac: ThisMacWindow = {
        let w = ThisMacWindow()
        w.state = { [weak self] in self.map { ThisMacState.from($0.mac) } ?? ThisMacState() }
        var a = ThisMacActions()
        a.signIn = { [weak self] addr, done in self?.macSignIn(addr, done: done) }
        a.signOut = { [weak self] in Task { await self?.mac.signOut() } }
        a.setOn = { [weak self] on in self?.mac.setOn(on) }
        a.tick = { [weak self] ws, done in
            guard let self else { return }
            Task { let e = await self.mac.tick(ws); await MainActor.run { done(e) } }
        }
        a.untick = { [weak self] ws in guard let self else { return }; Task { await self.mac.untick(ws) } }
        a.recheck = { [weak self] ws, done in
            guard let self else { return }
            Task { let e = await self.mac.recheck(ws); await MainActor.run { done(e) } }
        }
        a.enterCode = { [weak self] ws, typed, done in
            guard let self else { return }
            Task { let ok = await self.mac.enterCodeA(ws, typed); await MainActor.run { done(ok) } }
        }
        a.endRound = { [weak self] ws in self?.mac.endRound(ws) }
        a.setRule = { [weak self] f, r in self?.mac.setRule(f, r) }
        a.openAccessibility = {
            // macOS's own question once, then its settings page (Companion never changes the setting itself)
            if !macTrusted(prompt: true),
               let u = URL(string: "x-apple.systempreferences:com.apple.preference.security?Privacy_Accessibility") {
                NSWorkspace.shared.open(u)
            }
        }
        a.setHosts = { [weak self] h in self?.mac.setHosts(h) }
        a.addFolder = { [weak self] u in self?.mac.addFolder(u) }
        a.removeFolder = { [weak self] id in self?.mac.removeFolder(id) }
        a.takeBack = { [weak self] id in self?.mac.takeBack(grant: id) }
        w.actions = a
        return w
    }()

    @MainActor @objc func menuThisMac() {
        thisMac.show()
        if mac.signedIn { Task { await mac.refreshPlaces() } }
    }
    @MainActor @objc func menuActivity() { thisMac.show(.activity) }

    /// The relay's sign-in page in the Mac's own sign-in window; it comes back to orch-companion://signin/back.
    @MainActor func macSignIn(_ address: String, done: @escaping (String?) -> Void) {
        let name = Host.current().localizedName ?? "Mac"
        Task {
            let err = await mac.signIn(origin: address, name: name) { url in
                try await withCheckedThrowingContinuation { (k: CheckedContinuation<URL, Error>) in
                    DispatchQueue.main.async {
                        let s = ASWebAuthenticationSession(url: url, callbackURLScheme: "orch-companion") { back, error in
                            if let back { k.resume(returning: back) } else { k.resume(throwing: error ?? URLError(.cancelled)) }
                        }
                        s.presentationContextProvider = self.thisMac
                        s.prefersEphemeralWebBrowserSession = false
                        self.signInSession = s
                        if !s.start() { k.resume(throwing: URLError(.cancelled)) }
                    }
                }
            }
            if err == nil { await mac.refreshPlaces() }
            await MainActor.run { self.signInSession = nil; done(err) }
        }
    }

    /// The menu lines of This Mac: the way in, the status line, Activity… and a pause under Needs you.
    @MainActor func startMac() {
        refreshMac()
        if mac.signedIn {
            mac.startStream()
            Task { await mac.refreshPlaces() }
        }
    }

    @MainActor func refreshMac(window: Bool = true) {
        let s = ThisMacState.from(mac)
        if s.signedIn {
            thisMacItem.attributedTitle = menuRow(thisMacMenu, macMenuDetail(s))
        } else {
            thisMacItem.attributedTitle = nil
            thisMacItem.title = thisMacMenuSignedOut
        }
        activityItem.isHidden = !s.signedIn
        if let p = s.places.first(where: { $0.paused != nil && $0.ticked }), let until = p.paused {
            pauseItem.attributedTitle = menuRow("\(p.checked?.name ?? p.name) Is Paused Until \(macTimeWords(until, now: s.now))",
                                                "15 min, after you said No 5 times")
            pauseItem.isHidden = false
        } else {
            pauseItem.isHidden = true
        }
        needsHeader.isHidden = transcriptItem.isHidden && pickItem.isHidden && pauseItem.isHidden
        if window { thisMac.refresh() }
    }

    func refreshWorkspaces() {
        wsBuilder.install(into: wsMenu, before: wsAnchor, loginItemOn: companionStartsWithMac())
        wsItem.isHidden = findOrch() == nil
    }

    @objc func menuYes() { ask.close(); watcher.answer(true) }
    @objc func menuNo() { ask.close(); watcher.answer(false) }
    @objc func menuStop() { watcher.stopRecording() }
    @objc func menuRecordNow() { watcher.recordNow() }
    @objc func menuOffer() {
        UserDefaults.standard.set(!offerCalls(), forKey: "offerCalls")
        offerItem.state = offerCalls() ? .on : .off
        watcher.tick()
    }

    /// The card for a new call (or again when someone joined): the call, the workspaces that take meetings.
    func showAsk(_ app: String, joined: Bool) {
        ask.hit = watcher.hit
        let names = watcher.home.names()
        ask.workspaces = watcher.home.wantedIds().map { MeetingWorkspace(id: $0, name: names[$0] ?? "Workspace") } + remotes
        ask.lastWorkspace = cardDefault(saved: UserDefaults.standard.string(forKey: defaultWorkspaceKey),
                                        offered: ask.workspaces.map(\.id))
        var title = watcher.askTitleNow
        ask.meetingNow = nil; ask.rule = nil  // "someone joined" asks only yes or no
        if !joined {
            // the calendar meeting running now and its rule (feature 6): the card names it and starts on the rule
            ask.meetingNow = meetings.calendar?.eventNow()
            ask.rule = ask.meetingNow.flatMap { ruleFor(readRules(watcher.home.url), title: $0.title, series: $0.series) }
            if let m = ask.meetingNow { title = "Record “\(shortTitle(oneLine(m.title), 60))”?" }
            // the menu's "Yes, everyone agreed" (no card answer) goes where the rule says too
            if let r = ask.rule, ask.workspaces.contains(where: { $0.id == r.workspace }) { watcher.choice = r.choice }
        }
        ask.show(app: app, joined: joined, title: joined ? nil : title)
    }
    @objc func menuJoined() { watcher.someoneJoined() }
    @objc func menuSetup() { setup.show() }
    @objc func menuCheck() { check.show() }
    @objc func menuPick() { showPick() }
    func showPick() {
        guard let u = watcher.home.unpicked().first else { return }
        pick.show(u, names: watcher.home.names())
    }
    @objc func menuTryAgain() { watcher.transcriber.tryNow(); watcher.lastPoke = .distantPast }
    /// "Needs you · Try Again": tries again at once and shows that recording, with its reason, in Recordings.
    @objc func menuTryAgainShow(_ m: NSMenuItem) {
        menuTryAgain()
        if m.tag >= 0, m.tag < meetings.list.count { recordings.show(select: meetings.list[m.tag].id) } else { recordings.show() }
    }
    /// The Record Now shortcut: Record Now, or Stop Recording while one runs (the same as the menu).
    func hotkeyPressed() { if watcher.isRecording { watcher.stopRecording() } else { watcher.recordNow() } }

    /// Quit (menu, logout, update): end a running recording properly first.
    func applicationShouldTerminate(_ sender: NSApplication) -> NSApplication.TerminateReply {
        guard let r = watcher.recording else { return .terminateNow }
        DispatchQueue.global().async {
            r.stopAndWait(why: "orch Companion was quit")
            DispatchQueue.main.async { sender.reply(toApplicationShouldTerminate: true) }
        }
        return .terminateLater
    }

    func refresh(_ words: String) {
        let rec = watcher.recording
        let what = rec.map { r -> String in
            r.inPerson ? recordingTitle(inPersonApp) : watcher.hit.map { recordingTitle($0.name) } ?? "Call"
        }
        let head = menuHeader(recording: watcher.isRecording, paused: watcher.isPaused, what: what, words: words,
                              inCall: watcher.inCall, offer: offerCalls(), problem: watcher.recordProblem)
        let ht = NSMutableAttributedString(string: head.title, attributes: [.font: NSFont.boldSystemFont(ofSize: 13)])
        ht.append(NSAttributedString(string: "\n" + shortTitle(head.detail, 50), attributes: [
            .font: NSFont.menuFont(ofSize: 11), .foregroundColor: NSColor.secondaryLabelColor]))
        status.attributedTitle = ht
        status.toolTip = head.detail.count > 50 ? head.detail : nil
        status.image = companionBarIcon(recording: watcher.isRecording && !watcher.isPaused, paused: watcher.isPaused, size: 24)
        recordNowItem.isHidden = watcher.isRecording
        let open = watcher.inCall && watcher.consent == .asked
        yesItem.isHidden = !open
        noItem.isHidden = !open
        stopItem.isHidden = !watcher.isRecording
        // the shortcut is shown on the row it presses (Record Now, or Stop Recording while one runs)
        for it in [recordNowItem, stopItem] {
            it.keyEquivalent = recordHotkeyOn() && hotkey.registered ? "r" : ""
            it.keyEquivalentModifierMask = [.control, .option]
        }
        joinedItem.isHidden = !(watcher.inCall && watcher.consent == .agreed)
        // Needs you: the newest recording whose transcript failed or waits with a reason, then one to pick for
        let tp = watcher.transcriber.problem
        let stuck = meetings.list.first { $0.transcript == "failed" } ?? (tp == nil ? nil : meetings.list.first { $0.transcript == "waiting" })
        var reason = stuck?.transcript == "failed" ? "The transcript could not be made · the recording is kept" : tp
        // how long it has waited (since the recording ended), so a stuck one is seen (ORCH-3816 F)
        if let m = stuck, m.transcript == "waiting", let r = reason {
            reason = waitedLine(r, since: m.started.addingTimeInterval(Double(m.minutes * 60)))
        }
        if let reason {
            let name = stuck.map { "\(meetingTitle($0)), \(meetingWhen($0.started))" }
            transcriptItem.attributedTitle = menuRow(name.map { "Try Again: \($0)" } ?? "Try Again", reason)
            transcriptItem.toolTip = reason
            transcriptItem.tag = stuck.flatMap { m in meetings.list.firstIndex { $0.id == m.id } } ?? -1
        }
        transcriptItem.isHidden = reason == nil
        let waiting = watcher.home.unpicked().first
        if let u = waiting {
            pickItem.attributedTitle = menuRow("Choose a Workspace: \(recordingTitle(u.app))",
                                               "\(PickPanel.when(u.started)) · stays on this Mac until you choose")
        }
        pickItem.isHidden = waiting == nil
        needsHeader.isHidden = transcriptItem.isHidden && pickItem.isHidden && pauseItem.isHidden
        // the menu bar: the icon alone; while recording the red dot and the running time (draft A)
        let live = watcher.isRecording && !watcher.isPaused
        item.button?.image = companionBarIcon(recording: live, paused: watcher.isPaused)
        item.button?.imagePosition = watcher.isRecording ? .imageLeading : .imageOnly
        tickClock()
        if watcher.isRecording, clock == nil {
            clock = Timer.scheduledTimer(withTimeInterval: 1, repeats: true) { [weak self] _ in self?.tickClock() }
        } else if !watcher.isRecording {
            clock?.invalidate(); clock = nil
        }
    }

    /// The running time next to the red dot, once a second while a recording runs (one timer at most).
    func tickClock() {
        let elapsed = watcher.recording.map { Date().timeIntervalSince($0.startedAt) } ?? 0
        let t = barTitle(recording: watcher.isRecording, paused: watcher.isPaused, elapsed: elapsed)
        item.button?.attributedTitle = NSAttributedString(string: t.isEmpty ? "" : " " + t, attributes: [
            .font: NSFont.monospacedDigitSystemFont(ofSize: NSFont.systemFontSize, weight: .regular)])
    }

    func applicationDidFinishLaunching(_ n: Notification) {
        item = NSStatusBar.system.statusItem(withLength: NSStatusItem.variableLength)
        item.button?.image = companionBarIcon(recording: false)
        // Menu draft A "Tidy menu" (ORCH-3432): the top line, what a person does during a call, Needs you, Recent,
        // then the switches, Settings and Quit. Rows are cut at a fixed width so a long name never widens it.
        let menu = NSMenu()
        menu.minimumWidth = 320
        status.isEnabled = false
        menu.addItem(status)
        helperItem.isEnabled = false
        helperItem.isHidden = true
        stopHelperItem.target = self
        stopHelperItem.isHidden = true
        stopHelperItem.image = NSImage(systemSymbolName: "stop.fill", accessibilityDescription: nil)?
            .withSymbolConfiguration(.init(paletteColors: [.systemRed]))
        menu.addItem(helperItem)
        menu.addItem(stopHelperItem)
        menu.addItem(.separator())
        recordNowItem.attributedTitle = menuRow("Record Now", "In-person meeting · this Mac's microphone")
        recordNowItem.image = NSImage(systemSymbolName: "circle.fill", accessibilityDescription: nil)?
            .withSymbolConfiguration(.init(paletteColors: [.systemRed]))
        stopItem.image = NSImage(systemSymbolName: "stop.fill", accessibilityDescription: nil)?
            .withSymbolConfiguration(.init(paletteColors: [.systemRed]))
        for m in [yesItem, noItem, stopItem, joinedItem, recordNowItem] { m.target = self; menu.addItem(m) }
        menu.addItem(needsHeader)
        transcriptItem.target = self
        transcriptItem.action = #selector(menuTryAgainShow(_:))
        transcriptItem.image = NSImage(systemSymbolName: "exclamationmark.triangle", accessibilityDescription: "Problem")
        pickItem.target = self
        pickItem.image = NSImage(systemSymbolName: "questionmark", accessibilityDescription: "Choose")
        menu.addItem(transcriptItem)
        menu.addItem(pickItem)
        pauseItem.target = self
        pauseItem.isHidden = true
        pauseItem.image = NSImage(systemSymbolName: "pause.fill", accessibilityDescription: "Paused")
        menu.addItem(pauseItem)
        meetingsAnchor.isHidden = true  // no line between Needs you and Recent (draft A)
        menu.addItem(meetingsAnchor)  // "Recent", the newest recordings and "All Recordings…" go right below it
        menu.addItem(.separator())
        offerItem.target = self
        offerItem.state = offerCalls() ? .on : .off
        menu.addItem(offerItem)
        wsMenu.autoenablesItems = false
        wsMenu.addItem(wsAnchor)
        wsMenu.delegate = workspaces
        wsItem.submenu = wsMenu
        menu.addItem(wsItem)
        thisMacItem.target = self
        activityItem.target = self
        menu.addItem(thisMacItem)
        menu.addItem(activityItem)
        let settingsItem = NSMenuItem(title: "Settings…", action: #selector(menuSettings), keyEquivalent: ",")
        settingsItem.target = self
        menu.addItem(settingsItem)
        menu.addItem(.separator())
        menu.addItem(NSMenuItem(title: "Quit orch Companion", action: #selector(NSApplication.terminate(_:)),
                                keyEquivalent: "q"))
        item.menu = menu
        menu.autoenablesItems = false  // the workspace rows keep their own enabled state
        menu.delegate = workspaces  // opening the menu looks at the workspaces again
        workspaces.onChange = { [weak self] in self?.refreshWorkspaces() }
        refreshWorkspaces()
        workspaces.start()
        watcher.onChange = { [weak self] w in self?.refresh(w) }
        watcher.onAsk = { [weak self] app, joined in self?.showAsk(app, joined: joined) }
        watcher.onCallEnd = { [weak self] in self?.ask.close() }
        watcher.ruleNow = { [weak self] in
            guard let self, let m = self.meetings.calendar?.eventNow(early: 0) else { return nil }
            return ruleFor(readRules(self.watcher.home.url), title: m.title, series: m.series)?.choice
        }
        watcher.onPick = { [weak self] in self?.showPick() }
        watcher.start()
        hotkey.onPress = { [weak self] in self?.hotkeyPressed() }
        hotkey.apply(on: recordHotkeyOn())
        refresh(watcher.menuWords)
        transcriptWindow.onDelete = { [weak self] m in guard let self else { return }; self.meetings.delete(m, keys: self.watcher.keys) }
        meetings.refresh()
        Timer.scheduledTimer(withTimeInterval: 30, repeats: true) { [weak self] _ in
            guard let self else { return }
            self.meetings.refresh()
            // a waiting transcript's "has waited" time stays current (ORCH-3816 F)
            if !self.transcriptItem.isHidden { self.refresh(self.watcher.menuWords) }
        }
        DispatchQueue.main.asyncAfter(deadline: .now() + 5) { [weak self] in self?.refreshRemotes() }
        Timer.scheduledTimer(withTimeInterval: 300, repeats: true) { [weak self] _ in self?.refreshRemotes() }
        // This Mac: the stream when signed in, the workspaces list every 5 minutes (ORCH-4451)
        MainActor.assumeIsolated { self.startMac() }
        Timer.scheduledTimer(withTimeInterval: 300, repeats: true) { [weak self] _ in
            MainActor.assumeIsolated {
                guard let self, self.mac.signedIn else { return }
                Task { await self.mac.refreshPlaces() }
            }
        }
        Timer.scheduledTimer(withTimeInterval: 60, repeats: true) { [weak self] _ in MainActor.assumeIsolated { self?.refreshMac(window: false) } }  // a pause ends
        updater.onStatus = { [weak self] _ in self?.settings.refresh() }
        updater.busy = { [weak self] in guard let w = self?.watcher else { return false }; return w.inCall || w.isRecording }
        updater.start()
        if !UserDefaults.standard.bool(forKey: "setupSeen") {
            setStartWithMac(true)  // first start: start with the Mac, the window lets the person turn it off
            setup.show()
        }
    }
}

// MARK: - start

let args = CommandLine.arguments
if args.contains("--selftest") { exit(selftest()) }
if let i = args.firstIndex(of: "--mac-selftest"), i + 1 < args.count { exit(macSelftest(vectors: args[i + 1])) }
if let i = args.firstIndex(of: "--mac-sign-shots"), i + 1 < args.count { exit(MainActor.assumeIsolated { macSignShots(args[i + 1]) }) }
if let i = args.firstIndex(of: "--mac-agent"), i + 1 < args.count { runMacAgent(home: args[i + 1]) }
if let i = args.firstIndex(of: "--print-workspace-menu") { exit(printWorkspaceMenu(Array(args[(i + 1)...]))) }
if let i = args.firstIndex(of: "--diagnose") {
    let secs = (i + 1 < args.count ? Int(args[i + 1]) : nil) ?? 30
    for _ in 0..<secs {
        let rows = audioProcesses()
        print("\(iso.string(from: Date())) \(rows.count) audio processes")
        for p in rows { print("  pid \(p.pid) \(p.bundle.isEmpty ? "-" : p.bundle) mic \(p.input ? "ON" : "off")") }
        fflush(stdout)
        Thread.sleep(forTimeInterval: 1)
    }
    exit(0)
}
// Would this app be installed as an update? (release.sh runs it on the stapled build; the test runs it on others.)
//   --check-update <app>                           our team and bundle id
//   --check-update-as <identifier> <team> <app>    the same rule for another app (test of the rule itself)
if let i = args.firstIndex(of: "--check-update"), i + 1 < args.count {
    let ok = signedByUs(URL(fileURLWithPath: args[i + 1]))
    print(ok ? "accepted" : "refused")
    exit(ok ? 0 : 1)
}
if let i = args.firstIndex(of: "--check-update-as"), i + 3 < args.count {
    let ok = signedByUs(URL(fileURLWithPath: args[i + 3]), identifier: args[i + 1], team: args[i + 2])
    print(ok ? "accepted" : "refused")
    exit(ok ? 0 : 1)
}
if let i = args.firstIndex(of: "--render-setup"), i + 1 < args.count {
    _ = NSApplication.shared
    exit(SetupWindow().render(to: args[i + 1]) ? 0 : 1)
}
if let i = args.firstIndex(of: "--render-menu"), i + 1 < args.count {
    exit(renderMenu(args[i + 1], recording: args.contains("--recording"), dark: args.contains("--dark")) ? 0 : 1)
}
if let i = args.firstIndex(of: "--render-icon"), i + 1 < args.count {
    exit(renderBarIcon(args[i + 1], recording: args.contains("--recording"), dark: args.contains("--dark")) ? 0 : 1)
}
if let i = args.firstIndex(of: "--render-pick"), i + 1 < args.count {
    _ = NSApplication.shared
    exit(PickPanel(onPick: { _, _ in }).render(to: args[i + 1]) ? 0 : 1)
}
if let i = args.firstIndex(of: "--render-ask"), i + 1 < args.count {
    _ = NSApplication.shared
    let card = AskPanel(onAnswer: { _ in })
    card.hit = args.contains("--browser")
        ? CallHit(name: "Chrome", bundle: "com.google.Chrome", browser: true, page: "Google Meet")
        : CallHit(name: "Teams", bundle: "com.microsoft.teams2", browser: false, page: nil)
    if args.contains("--with-workspace") {
        card.workspaces = [MeetingWorkspace(id: "a", name: "Pilatus"), MeetingWorkspace(id: "b", name: "workspace-internal")]
    }
    var title = askTitleFor(card.hit!)
    if args.contains("--meeting") {  // feature 6: a calendar meeting, with "Always for this meeting"
        card.workspaces = [MeetingWorkspace(id: "a", name: "Kistler Instrumente AG – Qualitätssicherung"), MeetingWorkspace(id: "b", name: "Pilatus")]
        card.meetingNow = CalendarEvent(title: "Jour fixe Qualitätssicherung", start: Date(), end: Date().addingTimeInterval(1800),
                                        allDay: false, people: [], series: "s1")
        if args.contains("--rule") {
            card.rule = MeetingRule(title: "Jour fixe Qualitätssicherung", series: "s1", workspace: "a",
                                    workspaceName: "Kistler Instrumente AG – Qualitätssicherung", ticket: "ALTY-60", newTicket: false, made: "")
        }
        title = "Record “Jour fixe Qualitätssicherung”?"
    }
    let ok = card.render(app: card.hit!.name, joined: args.contains("--joined"), title: title, to: args[i + 1])
    exit(ok ? 0 : 1)
}
// MARK: This Mac pictures with sample data (ORCH-4451 review): --render-thismac out.png --page <page> [--dark]
func thisMacSample(_ page: String) -> ThisMacState {
    let now = Date().timeIntervalSince1970
    let day = 86400.0
    var s = ThisMacState()
    s.now = now
    s.signedIn = page != "welcome"
    s.personName = "Anna Keller"
    s.origin = "https://relay.keller-partner.ch"
    let pil = MacChecked(ws: "w1", key: "k", short: "7KQ2", name: "Pilatus", checked: now - 7 * day)
    s.places = page == "empty" ? [] : [
        .init(id: "w1", name: "Pilatus", online: true, ticked: true, checked: pil, paused: nil),
        .init(id: "w2", name: "Kistler Instrumente AG – Qualitätssicherung Übersee", online: true, ticked: page.hasPrefix("code"), checked: nil, paused: nil),
        .init(id: "w3", name: "workspace-internal", online: false, ticked: false, checked: nil, paused: nil),
    ]
    if page.hasPrefix("code") {
        var r = MacRound(id: "kr_1", ws: "w2", name: "Kistler Instrumente AG – Qualitätssicherung Übersee", wsKey: [], nm: [], started: now)
        r.state = page == "code-b" ? .showB : page == "code-wrong" ? .failed("no_match") : .typeA
        r.codeB = "057264"
        s.rounds["w2"] = r
        if page == "code-b" { s.places[1].checked = MacChecked(ws: "w2", key: "k", short: "M4TX", name: s.places[1].name, checked: now) }
    }
    s.settings.hosts = ["github.com", "helvetia.com"]
    s.settings.folders = [MacFolder(id: "f_a", path: NSHomeDirectory() + "/Clients/Helvetia"), MacFolder(id: "f_b", path: NSHomeDirectory() + "/Documents/Offers")]
    func act(_ ago: Double, _ t: String, _ tt: String, _ a: String, _ what: String, _ o: String, _ d: String, _ reason: String = "") -> MacActivity {
        MacActivity(at: now - ago, ws: "w1", wsName: "Pilatus", ticket: t, ticketTitle: tt, action: a, what: what, outcome: o, decided: d, reason: reason)
    }
    s.activity = [
        act(3 * day, "t_745", "Q4 export", "mac.files_put", "Downloads › From orch › Export Q4.csv", "done", "once"),
        act(3 * day - 900, "t_745", "Q4 export", "mac.whats_open", "", "refused", "person"),
        act(3600, "t_790", "Price list 2027", "mac.tell", "", "done", "rule"),
        act(2700, "t_790", "Price list 2027", "mac.files_get", "~/Documents/Offers › Preisliste 2027.xlsx", "expired", "rule"),
        act(1800, "t_790", "Price list 2027", "mac.clipboard_set", "1 line, 12 characters", "refused", "person"),
        act(600, "t_812", "Offer Helvetia", "mac.open_url", "github.com", "done", "always"),
        act(300, "t_812", "Offer Helvetia", "mac.status", "", "done", "rule"),
        act(180, "t_812", "Offer Helvetia", "mac.files_read", "~/Clients/Helvetia › Offer 2027.pdf", "done", "once"),
        act(60, "t_812", "Offer Helvetia", "mac.screenshot", "the Safari window", "done", "once"),
    ]
    s.grants = [
        MacGrant(id: "g1", ws: "w1", wsName: "Pilatus", wsKey: "7KQ2", ticket: "t_812", ticketTitle: "Offer Helvetia", action: "mac.open_url", target: "github.com", made: now - day),
        MacGrant(id: "g2", ws: "w1", wsName: "Pilatus", wsKey: "7KQ2", ticket: "t_812", ticketTitle: "Offer Helvetia", action: "mac.files_read", target: "f_a/", made: now - 3 * day),
    ]
    if page == "off" { s.on = false }
    return s
}

if let i = args.firstIndex(of: "--render-thismac"), i + 1 < args.count {
    _ = NSApplication.shared
    let page = args.firstIndex(of: "--page").flatMap { $0 + 1 < args.count ? args[$0 + 1] : nil } ?? "workspaces"
    let w = ThisMacWindow()
    let st = thisMacSample(page)
    w.state = { st }
    let tab: ThisMacWindow.Tab = page == "rules" || page == "off" ? .rules : page == "activity" ? .activity : .workspaces
    exit(w.render(args[i + 1], tab: tab, select: page.hasPrefix("code") ? "w2" : "w1", dark: args.contains("--dark")) ? 0 : 1)
}
// The ask card with sample data: --render-mac-card out.png --kind screenshot|preview|file|link|clipboard|put|openapp|openfile [--first-second]
if let i = args.firstIndex(of: "--render-mac-card"), i + 1 < args.count {
    _ = NSApplication.shared
    let kind = args.firstIndex(of: "--kind").flatMap { $0 + 1 < args.count ? args[$0 + 1] : nil } ?? "screenshot"
    let action = ["screenshot": "mac.screenshot", "preview": "mac.screenshot", "file": "mac.files_read", "link": "mac.open_url",
                  "clipboard": "mac.clipboard_set", "put": "mac.files_put", "openapp": "mac.open_file", "openfile": "mac.open_file"][kind] ?? "mac.screenshot"
    let what = ["screenshot": "the Safari window", "preview": "the Safari window", "file": "~/Clients/Helvetia › Offer 2027.pdf",
                "link": "github.com", "clipboard": "1 line, 53 characters", "put": "Downloads › From orch › Export Q4.csv",
                "openapp": "Numbers (/Applications)", "openfile": "Downloads › From orch › Offer 2027.pdf"][kind] ?? ""
    var preview: [UInt8]? = nil
    if kind == "preview" {
        let img = NSImage(size: NSSize(width: 640, height: 400), flipped: false) { r in
            NSColor(white: 0.93, alpha: 1).setFill(); r.fill()
            NSColor(white: 0.75, alpha: 1).setFill()
            for (y, w) in [(330.0, 420.0), (290.0, 520.0), (260.0, 480.0), (230.0, 300.0)] { NSRect(x: 30, y: y, width: w, height: 14).fill() }
            NSColor(white: 0.6, alpha: 1).setFill(); NSRect(x: 30, y: 150, width: 160, height: 34).fill()
            return true
        }
        if let t = img.tiffRepresentation, let rep = NSBitmapImageRep(data: t), let png = rep.representation(using: .png, properties: [:]) { preview = [UInt8](png) }
    }
    let a = MacAsk(request: "mq_1", ws: "w1", wsName: "Pilatus", wsShort: "7KQ2", nameChanged: false, ticket: "t_812", ticketTitle: "Offer Helvetia",
                   action: action, what: what, canAlways: action != "mac.clipboard_set", preview: preview,
                   text: kind == "clipboard" ? "Offer 2027 for Helvetia: 214 rows, 3 without a price" : "",
                   opens: ["openapp": "app", "openfile": "file"][kind] ?? "")
    exit(MacCards().render(a, armed: !args.contains("--first-second"), to: args[i + 1]) ? 0 : 1)
}
if let i = args.firstIndex(of: "--read-recording"), i + 1 < args.count {
    var keys: KeyStore = KeychainStore()
    if let dir = ProcessInfo.processInfo.environment["ORCH_COMPANION_TEST_KEYS"], !dir.isEmpty {
        keys = FileKeyStore(dir: URL(fileURLWithPath: dir))
    }
    let r = readRecording(URL(fileURLWithPath: args[i + 1]), keys: keys)
    if let d = try? JSONSerialization.data(withJSONObject: r, options: [.sortedKeys]) {
        FileHandle.standardOutput.write(d)
    }
    exit(0)
}
var source: Source = CoreAudioSource()
if let i = args.firstIndex(of: "--fake-input"), i + 1 < args.count {
    source = FakeSource(path: args[i + 1])
    endAfter = 8  // the tests' timing
}
let watcher = Watcher(source: source)
watcher.fakeAudio = args.contains("--fake-audio")
watcher.fakeMicOn = args.contains("--fake-mic") && args.contains("--headless")
if args.contains("--headless"), let dir = ProcessInfo.processInfo.environment["ORCH_COMPANION_TEST_KEYS"], !dir.isEmpty {
    watcher.keys = FileKeyStore(dir: URL(fileURLWithPath: dir))
}
if let i = args.firstIndex(of: "--render-settings"), i + 1 < args.count {
    _ = NSApplication.shared
    let w = SettingsWindow()
    // long names and a failing service, as in the owner's check of long texts (ORCH-3432)
    w.serviceFrom = { nil }
    w.workspacesHere = { ["Kundenprojekte Zürich – Vertrieb & Marketing Süd (geteilt mit Müller + Söhne AG)", "workspace-internal-engineering-platform-team"] }
    w.workspacesRemote = { ["Kistler Instrumente AG – Qualitätssicherung Übersee"] }
    w.targets = { [("a", "Kundenprojekte Zürich – Vertrieb & Marketing Süd (geteilt mit Müller + Söhne AG)"), ("b", "Kistler")] }
    w.updateStatus = { "Up to date (\(version))" }
    if args.contains("--failing") {
        let tmp = FileManager.default.temporaryDirectory.appendingPathComponent("orch-companion-render-\(getpid())")
        try? FileManager.default.createDirectory(at: tmp, withIntermediateDirectories: true)
        try? #"{"v":1,"url":"https://transcription.eu-central-1.internal.example.org/whisper/v1"}"#
            .write(to: tmp.appendingPathComponent("service.json"), atomically: true, encoding: .utf8)
        w.own = OwnService(home: tmp, testKeys: tmp)
        w.transcriptProblem = { "The transcription service did not answer. It tries again in a few minutes; recordings stay on this Mac until then." }
    }
    // two meetings that always go to one place (feature 6), one with a long name
    let rulesTmp = FileManager.default.temporaryDirectory.appendingPathComponent("orch-companion-rules-\(getpid())")
    if !args.contains("--no-rules") {
        writeRules(rulesTmp, [
            MeetingRule(title: "Wöchentlicher Jour fixe Qualitätssicherung Übersee mit Kistler Instrumente AG", series: "s1",
                        workspace: "b", workspaceName: "Kistler", ticket: "ALTY-60", newTicket: false, made: ""),
            MeetingRule(title: "Weekly sync", series: nil, workspace: "a",
                        workspaceName: "Kundenprojekte Zürich – Vertrieb & Marketing Süd (geteilt mit Müller + Söhne AG)",
                        ticket: nil, newTicket: true, made: ""),
        ])
    }
    w.rulesHome = rulesTmp
    let ok = w.render(args[i + 1], dark: args.contains("--dark"))
    try? FileManager.default.removeItem(at: rulesTmp)
    if let h = w.own?.home { try? FileManager.default.removeItem(at: h) }
    exit(ok ? 0 : 1)
}
if let i = args.firstIndex(of: "--render-recordings"), i + 1 < args.count {
    let sel = args.firstIndex(of: "--select").flatMap { $0 + 1 < args.count ? Int(args[$0 + 1]) : nil } ?? 0
    let q = args.firstIndex(of: "--search").flatMap { $0 + 1 < args.count ? args[$0 + 1] : nil } ?? ""
    exit(renderRecordings(args[i + 1], select: sel, query: q, dark: args.contains("--dark")) ? 0 : 1)
}
if let i = args.firstIndex(of: "--render-ready"), i + 1 < args.count {
    _ = NSApplication.shared
    let m = Meeting(id: "x", dir: URL(fileURLWithPath: "/nonexistent"), app: "Teams",
                    started: Date(timeIntervalSinceNow: -2700), minutes: 42, transcript: "done", workspaces: ["a"],
                    ticket: nil, newTicket: false, delivered: nil, problem: nil)
    let r = ReadyCard()
    r.tickets = { _, _, done in done([]) }
    exit(r.render(m, workspace: "Pilatus", to: args[i + 1]) ? 0 : 1)
}
// Support and review: the connection check as text (and as a picture with a path): --check-connection [out.png]
if let i = args.firstIndex(of: "--check-connection") {
    _ = NSApplication.shared
    var lines: [CheckLine]?
    runChecks(home: Home()) { lines = $0 }
    while lines == nil { RunLoop.main.run(until: Date().addingTimeInterval(0.1)) }
    for l in lines! { print("\(l.ok ? "ok  " : "FIX ") \(l.title): \(l.detail)") }
    if i + 1 < args.count {
        let c = CheckCard()
        c.run = { done in done(lines!) }
        c.show()
        if let p = c.panel, let v = p.contentView {
            p.orderOut(nil)
            v.appearance = NSAppearance(named: .darkAqua)
            v.layoutSubtreeIfNeeded()
            if let rep = v.bitmapImageRepForCachingDisplay(in: v.bounds) {
                v.cacheDisplay(in: v.bounds, to: rep)
                _ = rep.representation(using: .png, properties: [:]).map { FileManager.default.createFile(atPath: args[i + 1], contents: $0) }
            }
        }
    }
    exit(0)
}
// Tests and support: one round of meetings (transcript.md, delivery to the chosen ticket), then the list as text.
if args.contains("--deliver-once") {
    let m = Meetings(home: Home().url)
    var rows: [WorkspaceRow] = []
    if let orch = findOrch(), let j = runOrch(orch, ["list"], timeout: 20).json,
       let d = try? JSONSerialization.data(withJSONObject: j) { rows = parseWorkspaceList(d) ?? [] }
    let home = Home()
    m.names = { home.names() }
    m.orchId = { n in let r = rows.filter { $0.name == n }; return r.count == 1 ? r[0].id : nil }
    m.refresh()
    for _ in 0..<200 {  // up to 20 s: refresh, deliver, refresh again
        RunLoop.main.run(until: Date().addingTimeInterval(0.1))
        if !m.list.isEmpty, m.list.allSatisfy({ ($0.delivered != nil || $0.transcript != "done" || ($0.ticket == nil && !$0.newTicket))
            && ($0.remote == nil || $0.sentTo != nil || $0.transcript != "done") }) { break }
    }
    for x in m.list { print("\(x.id) \(x.transcript) \(x.delivered ?? "-") \(x.sentTo ?? "-")") }
    exit(0)
}
if args.contains("--headless") {
    // Tests only: shorter pieces, retries and polls.
    let env = ProcessInfo.processInfo.environment
    if let v = env["ORCH_COMPANION_PIECE_SECONDS"].flatMap(Double.init), v >= 1 { watcher.transcriber.pieceSeconds = v }
    if let v = env["ORCH_COMPANION_RETRY_SECONDS"].flatMap(Double.init), v >= 0.1 { watcher.transcriber.testRetry = v }
    if let v = env["ORCH_COMPANION_POLL_SECONDS"].flatMap(Double.init), v >= 0.05 { watcher.transcriber.poll = (v, v) }
    if let v = env["ORCH_COMPANION_PIECE_WAIT_SECONDS"].flatMap(Double.init), v >= 1 { watcher.transcriber.pieceWait = v }
    signal(SIGTERM, SIG_IGN)
    let term = DispatchSource.makeSignalSource(signal: SIGTERM, queue: .main)
    term.setEventHandler {
        watcher.recording?.stopAndWait(why: "orch Companion was quit")
        exit(0)
    }
    term.resume()
    watcher.start()
    RunLoop.main.run()
} else {
    let app = NSApplication.shared
    app.setActivationPolicy(.accessory)
    let delegate = MenuApp(watcher: watcher)
    app.delegate = delegate
    app.run()
}
