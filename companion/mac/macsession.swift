import AppKit
import ApplicationServices
import Carbon
import CoreGraphics
import Foundation

// A watched session (ORCH-4580 wave 2, design note ORCH-4660 §2): a helper may use the mouse and keyboard only while
// one runs. The owner starts it in the menu or allows it on the card; at most 15 minutes; it ends at once on Stop,
// on any input of the owner, on lock, sleep or screen saver, on a never-listed app, when the listener stops working,
// after 60 s of secure input, or when the minutes are over. Everything fails closed: when in doubt it ends.
// Pure parts (policy, the state machine, event sorting) are checked by --mac-selftest (macSessionSelftest).

// MARK: - policy (pure)

/// Apps a session may never name or act in (§2.2): terminals, editors with a terminal or script runner, system
/// settings and tools, password managers, Companion itself and the system's sign-in windows. Bundle ids, lowercased.
let macNeverListed: Set<String> = [
    "com.apple.terminal", "com.googlecode.iterm2", "dev.warp.warp-stable", "com.mitchellh.ghostty", "org.alacritty",
    "net.kovidgoyal.kitty", "com.github.wez.wezterm", "co.zeit.hyper",
    "com.microsoft.vscode", "com.microsoft.vscodeinsiders", "com.todesktop.230313mzl4w4u92", "dev.zed.zed",
    "com.apple.dt.xcode", "com.panic.nova", "com.sublimetext.4", "com.sublimetext.3", "com.barebones.bbedit",
    "org.python.idle", "com.vscodium",
    "com.apple.scripteditor2", "com.apple.automator", "com.apple.shortcuts", "com.apple.systempreferences",
    "com.apple.keychainaccess", "com.apple.activitymonitor", "com.apple.console", "com.apple.installer",
    "com.apple.diskutility", "com.apple.migrateassistant", "com.apple.directoryutility",
    "com.1password.1password", "com.agilebits.onepassword7", "com.bitwarden.desktop", "org.keepassxc.keepassxc",
    "com.dashlane.dashlanephonefinal", "com.lastpass.lastpassmacdesktop", "com.apple.passwords",
    "io.severin.orch.companion",
    // Finder opens and runs what it is pointed at; launchers, other code editors, remote desktops and VMs reach
    // everything (security review ORCH-4663)
    "com.apple.finder", "com.raycast.macos", "com.runningwithcrayons.alfred", "com.runningwithcrayons.alfred-preferences",
    "com.google.android.studio", "com.exafunction.windsurf", "com.macromates.textmate", "org.python.pythonlauncher",
    "com.apple.scriptmenuapp", "com.apple.screensharing", "com.microsoft.rdc.macos", "com.teamviewer.teamviewer",
    "com.anydesk.anydeskapp", "com.vmware.fusion", "com.parallels.desktop.console", "com.utmapp.utm",
    "com.docker.docker", "com.apple.dt.instruments", "com.apple.applescript.utility",
    // more editors and terminals, macro tools, a remote desktop, and AI apps that act for the person (ORCH-5174)
    "org.gnu.emacs", "org.vim.macvim", "org.tabby", "com.termius-dmg.mac", "com.hammerspoon.hammerspoon",
    "com.stairways.keyboardmaestro.editor", "com.apple.remotedesktop", "com.anthropic.claudefordesktop", "com.openai.chat",
    "com.apple.securityagent", "com.apple.coreautha", "com.apple.loginwindow",
]
/// Whole families by prefix (JetBrains IDEs).
let macNeverListedPrefixes = ["com.jetbrains.", "com.parallels.", "com.vmware."]

/// Browsers reach everything the owner is signed in to: a session that names one needs sites (§2.2).
let macBrowsers: Set<String> = [
    "com.apple.safari", "com.apple.safaritechnologypreview", "com.google.chrome", "com.google.chrome.canary",
    "com.microsoft.edgemac", "org.mozilla.firefox", "company.thebrowser.browser", "com.brave.browser",
    "org.chromium.chromium", "com.vivaldi.vivaldi", "com.operasoftware.opera",
]
/// Windows of apps in a session that run code (a macro editor in Excel or Word): no step while one is in front.
let macCodeWindowWords = ["visual basic", "macro", "script editor", "vba"]
func macIsCodeWindow(_ title: String) -> Bool {
    let t = title.lowercased()
    return macCodeWindowWords.contains { t.contains($0) }
}
/// Apps that can run macros: allowed, with a line on the card.
let macMacroApps: Set<String> = ["com.microsoft.excel", "com.microsoft.word", "com.microsoft.powerpoint"]

func macIsNeverListed(_ bundle: String) -> Bool {
    let b = bundle.lowercased()
    return macNeverListed.contains(b) || macHides(macHiddenApps)(b) || macNeverListedPrefixes.contains { b.hasPrefix($0) }
}

/// A bundle id as a session may name it: reverse-DNS letters, digits, dots, dashes; lowercased.
func macCleanBundle(_ s: String) -> String? {
    let b = s.lowercased()
    guard (3...155).contains(b.count), b.contains("."), !b.hasPrefix("."), !b.hasSuffix("."), !b.contains(".."),
          b.allSatisfy({ ($0.isASCII && ($0.isLetter || $0.isNumber)) || $0 == "." || $0 == "-" || $0 == "_" }) else { return nil }
    return b
}

/// A web host a session may name: lowercased letters, digits, dashes and dots, at least one dot, no port or path.
func macCleanHost(_ s: String) -> String? {
    var h = s.lowercased()
    if h.hasPrefix("www.") { h.removeFirst(4) }
    guard (3...253).contains(h.count), h.contains("."), !h.hasPrefix("."), !h.hasSuffix("."), !h.contains(".."),
          h.allSatisfy({ ($0.isASCII && ($0.isLetter || $0.isNumber)) || $0 == "." || $0 == "-" }) else { return nil }
    return h
}

/// Endings under which anybody can have a site of their own: allowing one would allow every site under it.
/// The well-known ones, not the whole public suffix list (about 10,000 lines that change every week).
let macSharedEndings: Set<String> = [
    "github.io", "gitlab.io", "pages.dev", "workers.dev", "vercel.app", "netlify.app", "herokuapp.com", "web.app",
    "firebaseapp.com", "appspot.com", "run.app", "blogspot.com", "wordpress.com", "azurewebsites.net", "azurestaticapps.net",
    "cloudapp.net", "core.windows.net", "web.core.windows.net", "blob.core.windows.net", "cloudfront.net", "amazonaws.com",
    "s3.amazonaws.com", "amplifyapp.com", "fly.dev", "onrender.com", "railway.app", "up.railway.app", "surge.sh", "glitch.me",
    "repl.co", "replit.app", "replit.dev", "ngrok.io", "ngrok.app", "ngrok.dev", "ngrok-free.app", "ngrok-free.dev",
    "trycloudflare.com", "wixsite.com", "myshopify.com", "webflow.io", "framer.app", "framer.website", "notion.site",
    "lovable.app", "streamlit.app", "hf.space", "deno.dev", "me.uk", "ltd.uk", "plc.uk", "sch.uk", "nhs.uk",
]
/// The second part of a country's shared ending ("co.uk", "com.au", "or.at").
let macSharedSecond: Set<String> = ["ac", "co", "com", "edu", "go", "gob", "gouv", "gov", "gv", "mil", "ne", "net", "nom", "or", "org"]
func macIsSharedEnding(_ host: String) -> Bool {
    if macSharedEndings.contains(host) { return true }
    let p = host.split(separator: ".")
    return p.count == 2 && p[1].count == 2 && macSharedSecond.contains(String(p[0]))
}

/// A site a session may be allowed on: a clean host that is no shared ending.
func macCleanSite(_ s: String) -> String? { macCleanHost(s).flatMap { macIsSharedEnding($0) ? nil : $0 } }

/// True when `host` is one of `sites` or below one (docs.github.com is on github.com).
func macHostAllowed(_ host: String, _ sites: [String]) -> Bool {
    guard let h = macCleanHost(host) else { return false }
    return sites.contains { h == $0 || h.hasSuffix("." + $0) }
}

/// What a helper asked for in `mac.session` (sealed args), checked.
struct MacSessionAsk: Equatable {
    var minutes: Int
    var apps: [String]
    var sites: [String]
    var why: String
}

/// Check the args of `mac.session` (pure). The refusal word goes back to the helper.
func macSessionAsk(_ args: [String: MS.JSON]) -> Result<MacSessionAsk, MacSessionRefusal> {
    guard Set(args.keys).isSubset(of: ["minutes", "apps", "sites", "why"]) else { return .failure(.badArgs) }
    guard let m = args["minutes"]?.int, (1...15).contains(m) else { return .failure(.badMinutes) }
    guard let rawApps = args["apps"]?.array, (1...5).contains(rawApps.count) else { return .failure(.badApps) }
    var apps: [String] = []
    for a in rawApps {
        guard let s = a.string, let b = macCleanBundle(s) else { return .failure(.badApps) }
        if macIsNeverListed(b) { return .failure(.neverListed) }
        if !apps.contains(b) { apps.append(b) }
    }
    var sites: [String] = []
    for s in args["sites"]?.array ?? [] {
        guard let str = s.string, let h = macCleanSite(str) else { return .failure(.badSites) }
        if !sites.contains(h) { sites.append(h) }
    }
    if sites.count > 5 { return .failure(.badSites) }
    if apps.contains(where: macBrowsers.contains), sites.isEmpty { return .failure(.needsSites) }
    let why = args["why"]?.string ?? ""
    guard why.count <= 200, macCleanArg(why) != nil else { return .failure(.badArgs) }
    return .success(MacSessionAsk(minutes: Int(m), apps: apps, sites: sites, why: why))
}

enum MacSessionRefusal: String, Error {
    case badArgs = "bad_args", badMinutes = "bad_minutes", badApps = "bad_apps", neverListed = "never_listed"
    case badSites = "bad_sites", needsSites = "needs_sites", busy, locked, needsPermission = "needs_permission"
    case noSession = "no_session", stopped
    case unknownBrowser = "unknown_browser", noTicket = "no_ticket"
}

/// The owner's start in the menu: a waiting slot for 5 minutes (§2.1).
struct MacSlot: Equatable {
    var ws: String
    var minutes: Int
    var apps: [String]
    var sites: [String]
    var until: Double  // monotonic seconds
    static let life: Double = 300

    /// The first `mac.session` of that workspace within the slot takes it without a card only when it asks for no
    /// more than the owner picked.
    func fits(ws w: String, _ a: MacSessionAsk, now: Double) -> Bool {
        w == ws && now < until && a.minutes <= minutes && Set(a.apps).isSubset(of: Set(apps)) && Set(a.sites).isSubset(of: Set(sites))
    }
}

/// Plain words for how a session ended (Activity, the menu).
func macStopWords(_ reason: String) -> String {
    switch reason {
    case "stop_button": return "Session ended: you pressed Stop"
    case "owner_input": return "Session ended: you used the mouse or keyboard"
    case "locked": return "Session ended: the Mac locked or slept"
    case "time_up": return "Session ended: time was up"
    case "listener": return "Session ended: Companion could no longer watch your input"
    case "secure_input": return "Session ended: a password field had the keyboard"
    case "never_listed": return "Session ended: an app that is never allowed came to the front"
    case "helper_ended": return "Session ended by the helper"
    default: return "Session ended"
    }
}

/// The card and Activity words for a session ask: "10 minutes: Numbers, Safari on github.com, helvetia.ch".
func macSessionWhat(_ a: MacSessionAsk) -> String {
    let apps = a.apps.map(macAppName).joined(separator: ", ")
    return "\(a.minutes) minutes: \(apps)" + (a.sites.isEmpty ? "" : " on \(a.sites.joined(separator: ", "))")
}

/// An app's name as Launch Services knows it (never the name a helper sent), else the bundle id.
func macAppName(_ bundle: String) -> String {
    guard let u = NSWorkspace.shared.urlForApplication(withBundleIdentifier: bundle) else { return bundle }
    return FileManager.default.displayName(atPath: u.path).replacingOccurrences(of: ".app", with: "")
}

// MARK: - the session (pure state machine, clock passed in)

enum MacStop: String {
    case stopButton = "stop_button"  // Stop on the bar or Stop helper in the menu
    case ownerInput = "owner_input"  // a key, click, scroll or move of the owner
    case locked  // lock, sleep, screen saver, user switch, login window
    case timeUp = "time_up"
    case listener  // the event tap stopped, its heartbeat is late, Accessibility was taken away
    case secureInput = "secure_input"  // a password field had the keyboard for 60 s
    case neverListed = "never_listed"  // a never-listed app came to the front
    case helperEnded = "helper_ended"  // mac.session_end
    case gone  // sign out, untick, changed workspace key, Block
    /// Only a stop of the owner's own hand may be resumed (by the owner, on the Mac, within 30 s).
    var resumable: Bool { self == .stopButton || self == .ownerInput }
}

struct MacSession: Equatable {
    var sid: String  // ms_…
    var ws: String
    var wsName: String
    var ticket: String
    var ticketTitle: String
    var run: String
    var apps: [String]
    var sites: [String]
    var marker: Int64  // stamped on every event the helper's steps post
    var ends: Double  // monotonic seconds
    var steps = 0
    var reads = 0
    static let maxSteps = 600
    static let maxReads = 200
}

/// The owner's input as the event tap sorts it.
enum MacOwnerInput: Equatable {
    case key, click, scroll
    case move(dx: Double, dy: Double)
}

final class MacSessionCore {
    static let moveLimit: Double = 4  // points within `moveWindow` (sensor noise, a resting hand)
    static let moveWindow: Double = 0.25
    static let calm: Double = 0.1  // no owner input this long before each posted event
    static let resumeFor: Double = 30
    static let secureFor: Double = 60

    private(set) var running: MacSession?
    /// The last session stopped by the owner's hand, resumable until `until` with `left` seconds.
    private(set) var stopped: (session: MacSession, reason: MacStop, until: Double, left: Double)?
    private(set) var lastStop: (sid: String, ws: String, reason: MacStop)?
    var slot: MacSlot?
    private var moves: [(t: Double, d: Double)] = []
    private(set) var lastOwnerInput: Double = -.infinity
    private(set) var secureSince: Double?
    private(set) var outside = false  // the front app or tab is outside the session (the bar says the helper waits)
    var onStop: (MacSession, MacStop) -> Void = { _, _ in }

    var busy: Bool { running != nil || (stopped.map { _ in true } ?? false) }
    /// The workspace of the running session or of the one that may be resumed.
    var sessionWs: String? { running?.ws ?? stopped?.session.ws }

    /// Forget the chance to resume (untick, key change, rule Off, sign out).
    func dropResume() { stopped = nil }

    func start(_ s: MacSession, now: Double) {
        stopped = nil
        slot = nil
        moves = []
        secureSince = nil
        outside = true  // until the front app was checked (fail closed)
        lastOwnerInput = -.infinity
        running = s
    }

    /// End the running session; the owner's own stops stay resumable for 30 s.
    func stop(_ reason: MacStop, now: Double) {
        guard let s = running else {
            // a stop while stopped (e.g. lock during the Resume time) ends the chance to resume
            if stopped != nil, !reason.resumable { stopped = nil }
            return
        }
        running = nil
        lastStop = (s.sid, s.ws, reason)
        stopped = reason.resumable ? (s, reason, now + MacSessionCore.resumeFor, max(0, s.ends - now)) : nil
        onStop(s, reason)
    }

    /// The owner's Resume: only within 30 s, only after the owner's own stop, with the time that was left.
    func resume(now: Double) -> Bool {
        guard running == nil, let st = stopped, now < st.until, st.left >= 1 else { stopped = nil; return false }
        var s = st.session
        s.ends = now + st.left
        stopped = nil
        moves = []
        outside = true  // until the front app was checked again
        lastOwnerInput = now  // the Resume click itself: the calm check waits 100 ms
        running = s
        return true
    }

    /// One input event of the owner (the tap decided it is not the helper's). Returns the stop when it ended the session.
    @discardableResult
    func owner(_ input: MacOwnerInput, now: Double) -> MacStop? {
        lastOwnerInput = now
        guard running != nil else { return nil }
        switch input {
        case .key, .click, .scroll:
            stop(.ownerInput, now: now)
            return .ownerInput
        case let .move(dx, dy):
            moves.append((now, (dx * dx + dy * dy).squareRoot()))
            moves.removeAll { now - $0.t > MacSessionCore.moveWindow }
            if moves.reduce(0, { $0 + $1.d }) >= MacSessionCore.moveLimit {
                stop(.ownerInput, now: now)
                return .ownerInput
            }
            return nil
        }
    }

    /// The heartbeat (every 500 ms) and before every batch: the state of the Mac as it is now.
    @discardableResult
    func tick(now: Double, locked: Bool, tapAlive: Bool, trusted: Bool, secureInput: Bool) -> MacStop? {
        if let st = stopped, now >= st.until { stopped = nil }
        guard let s = running else {
            if locked { stopped = nil }
            return nil
        }
        var reason: MacStop?
        if locked { reason = .locked }
        else if !tapAlive || !trusted { reason = .listener }
        else if now >= s.ends { reason = .timeUp }
        else if secureInput {
            if secureSince == nil { secureSince = now }
            if now - secureSince! >= MacSessionCore.secureFor { reason = .secureInput }
        } else { secureSince = nil }
        if let reason { stop(reason, now: now) }
        return reason
    }

    /// A front app changed (NSWorkspace). A never-listed app ends the session; another app outside it makes the
    /// helper wait (its next step is refused).
    @discardableResult
    func front(bundle: String, now: Double) -> MacStop? {
        guard let s = running else { return nil }
        if macIsNeverListed(bundle) {
            stop(.neverListed, now: now)
            return .neverListed
        }
        outside = !s.apps.contains(bundle.lowercased())
        return nil
    }

    func setOutside(_ o: Bool) { if running != nil { outside = o } }

    /// The request may act in this session: same sid, workspace and ticket. A stopped session tells the helper why.
    func authorize(sid: String, ws: String, ticket: String) -> Result<MacSession, MacDenied> {
        if let s = running {
            if s.sid == sid, s.ws == ws, s.ticket == ticket { return .success(s) }
            return .failure(MacDenied(MacSessionRefusal.noSession.rawValue))
        }
        if let st = stopped, st.session.sid == sid, st.session.ws == ws { return .failure(MacDenied("stopped_" + st.reason.rawValue)) }
        if let l = lastStop, l.sid == sid, l.ws == ws { return .failure(MacDenied("stopped_" + l.reason.rawValue)) }
        return .failure(MacDenied(MacSessionRefusal.noSession.rawValue))
    }

    /// Before every posted event: the session runs, no owner input in the last 100 ms, no secure input.
    func calm(now: Double) -> Bool {
        running != nil && now - lastOwnerInput >= MacSessionCore.calm && secureSince == nil
    }

    /// Count steps and reads against the session's own limits.
    func take(steps n: Int, reads r: Int) -> Bool {
        guard var s = running, s.steps + n <= MacSession.maxSteps, s.reads + r <= MacSession.maxReads else { return false }
        s.steps += n
        s.reads += r
        running = s
        return true
    }
}

/// An event is the helper's only when it carries this session's marker AND came from Companion's own process
/// (§2.5). Both fields can be set by any poster, so this only sorts: a wrong answer can only end a session.
/// Why a request may not act in a session (the word goes back to the helper).
struct MacDenied: Error, Equatable {
    let word: String
    init(_ w: String) { word = w }
}

func macEventIsHelper(userData: Int64, marker: Int64, sourcePid: Int64, ownPid: Int64) -> Bool {
    marker != 0 && userData == marker && sourcePid == ownPid
}

/// A new random session marker (never 0).
func macNewMarker() -> Int64 {
    var m: Int64 = 0
    while m == 0 { m = Int64.random(in: Int64.min...Int64.max) }
    return m
}

/// Seconds on a clock that also runs while the Mac sleeps (Darwin's CLOCK_MONOTONIC is continuous).
func macMono() -> Double { Double(clock_gettime_nsec_np(CLOCK_MONOTONIC)) / 1e9 }

// MARK: - the owner's clipboard, set aside for a session (§2.6)

final class MacClipboardAside {
    private let board: NSPasteboard
    private var kept: [[NSPasteboard.PasteboardType: Data]]?
    init(_ board: NSPasteboard = .general) { self.board = board }

    /// Keep every item of the owner's clipboard (every type) and empty it.
    func keep() {
        guard kept == nil else { return }
        kept = (board.pasteboardItems ?? []).map { item in
            var d: [NSPasteboard.PasteboardType: Data] = [:]
            for t in item.types { if let v = item.data(forType: t) { d[t] = v } }
            return d
        }
        board.clearContents()
    }

    /// Put the owner's clipboard back (whatever the helper copied is dropped).
    func putBack() {
        guard let k = kept else { return }
        kept = nil
        board.clearContents()
        let items = k.map { d -> NSPasteboardItem in
            let i = NSPasteboardItem()
            for (t, v) in d { i.setData(v, forType: t) }
            return i
        }
        if !items.isEmpty { board.writeObjects(items) }
    }

    var holding: Bool { kept != nil }
}

// MARK: - the Mac as it is (glue around the pure core)

/// True when the screen is locked, the login window or another user is in front, or the screen saver runs.
func macScreenClosed() -> Bool {
    guard let d = CGSessionCopyCurrentDictionary() as? [String: Any] else { return true }
    if (d["CGSSessionScreenIsLocked"] as? Bool) == true { return true }
    if let on = d[kCGSessionOnConsoleKey as String] as? Bool, !on { return true }
    if let front = NSWorkspace.shared.frontmostApplication?.bundleIdentifier?.lowercased(),
       front == "com.apple.screensaver.engine" || front == "com.apple.loginwindow" { return true }
    return false
}

/// The system's secure keyboard input is on (a password field anywhere has the keyboard).
func macSecureInput() -> Bool { IsSecureEventInputEnabled() }

/// Companion may post events and listen (Accessibility). `prompt` shows macOS's own question once.
func macTrusted(prompt: Bool = false) -> Bool {
    if prompt {
        let k = kAXTrustedCheckOptionPrompt.takeUnretainedValue() as String
        return AXIsProcessTrustedWithOptions([k: true] as CFDictionary)
    }
    return AXIsProcessTrusted()
}

/// Watches the Mac while a session runs: an active event tap that passes every event through (Accessibility
/// only), the heartbeat, lock, sleep, screen saver and front-app notifications. Nothing listens while no session runs.
final class MacSessionWatch {
    let core: MacSessionCore
    private var tap: CFMachPort?
    private var source: CFRunLoopSource?
    private var timer: Timer?
    private var observers: [(NotificationCenter, NSObjectProtocol)] = []
    private var lastBeat: Double = 0
    private let ownPid = Int64(getpid())

    init(core: MacSessionCore) { self.core = core }

    var watching: Bool { tap != nil }

    /// Start listening (call on the main thread when a session starts). False when the tap cannot be made: the
    /// session must not start then.
    func begin() -> Bool {
        guard tap == nil else { return true }
        let types: [CGEventType] = [.keyDown, .keyUp, .flagsChanged, .leftMouseDown, .rightMouseDown, .otherMouseDown,
                                    .mouseMoved, .leftMouseDragged, .rightMouseDragged, .otherMouseDragged, .scrollWheel,
                                    .tabletPointer, .tabletProximity]
        var mask: CGEventMask = 0
        for t in types { mask |= CGEventMask(1) << CGEventMask(t.rawValue) }
        // system-defined (media and brightness keys, 14) and gestures (29: swipes, Mission Control, pinch)
        for raw in [14, 29] as [UInt64] { mask |= CGEventMask(1) << raw }
        let me = Unmanaged.passUnretained(self).toOpaque()
        guard let t = CGEvent.tapCreate(tap: .cgSessionEventTap, place: .headInsertEventTap, options: .defaultTap,
                                        eventsOfInterest: mask, callback: macTapCallback, userInfo: me) else { return false }
        tap = t
        source = CFMachPortCreateRunLoopSource(nil, t, 0)
        CFRunLoopAddSource(CFRunLoopGetMain(), source, .commonModes)
        CGEvent.tapEnable(tap: t, enable: true)
        lastBeat = macMono()
        let ws = NSWorkspace.shared.notificationCenter
        let dist = DistributedNotificationCenter.default()
        let closed: (Notification) -> Void = { [weak self] _ in self?.core.stop(.locked, now: macMono()) }
        for n in [NSWorkspace.willSleepNotification, NSWorkspace.screensDidSleepNotification,
                  NSWorkspace.sessionDidResignActiveNotification] {
            observers.append((ws, ws.addObserver(forName: n, object: nil, queue: .main, using: closed)))
        }
        for n in ["com.apple.screenIsLocked", "com.apple.screensaver.didstart"] {
            observers.append((dist, dist.addObserver(forName: Notification.Name(n), object: nil, queue: .main, using: closed)))
        }
        let front: (Notification) -> Void = { [weak self] note in
            let app = note.userInfo?[NSWorkspace.applicationUserInfoKey] as? NSRunningApplication
            self?.core.front(bundle: app?.bundleIdentifier ?? "", now: macMono())
        }
        for n in [NSWorkspace.didActivateApplicationNotification, NSWorkspace.didLaunchApplicationNotification] {
            observers.append((ws, ws.addObserver(forName: n, object: nil, queue: .main, using: front)))
        }
        timer = Timer.scheduledTimer(withTimeInterval: 0.5, repeats: true) { [weak self] _ in self?.beat() }
        return true
    }

    /// Stop listening (when the session ended and the Resume time is over).
    func end() {
        timer?.invalidate()
        timer = nil
        for (c, o) in observers { c.removeObserver(o) }
        observers = []
        if let t = tap { CGEvent.tapEnable(tap: t, enable: false) }
        if let s = source { CFRunLoopRemoveSource(CFRunLoopGetMain(), s, .commonModes) }
        tap = nil
        source = nil
    }

    /// The heartbeat: the tap still on, its callback not stalled, the Mac open, the minutes, secure input.
    func beat() {
        let now = macMono()
        let alive = tap.map { CGEvent.tapIsEnabled(tap: $0) } ?? false
        core.tick(now: now, locked: macScreenClosed(), tapAlive: alive, trusted: macTrusted(), secureInput: macSecureInput())
        if core.running == nil && core.stopped == nil { end() }
    }

    fileprivate func event(_ type: CGEventType, _ e: CGEvent) {
        let now = macMono()
        if type == .tapDisabledByTimeout || type == .tapDisabledByUserInput {
            core.stop(.listener, now: now)
            if let t = tap { CGEvent.tapEnable(tap: t, enable: true) }  // keep listening for the Resume time
            return
        }
        if let s = core.running,
           macEventIsHelper(userData: e.getIntegerValueField(.eventSourceUserData), marker: s.marker,
                            sourcePid: e.getIntegerValueField(.eventSourceUnixProcessID), ownPid: ownPid) {
            return
        }
        switch type {
        case .keyDown, .keyUp, .flagsChanged: core.owner(.key, now: now)
        case .leftMouseDown, .rightMouseDown, .otherMouseDown: core.owner(.click, now: now)
        case .scrollWheel: core.owner(.scroll, now: now)
        case .mouseMoved, .leftMouseDragged, .rightMouseDragged, .otherMouseDragged:
            core.owner(.move(dx: e.getDoubleValueField(.mouseEventDeltaX), dy: e.getDoubleValueField(.mouseEventDeltaY)), now: now)
        default:
            // gestures, media keys, a tablet: the owner's hand (fail closed)
            core.owner(.key, now: now)
        }
    }
}

private func macTapCallback(proxy: CGEventTapProxy, type: CGEventType, event: CGEvent, info: UnsafeMutableRawPointer?) -> Unmanaged<CGEvent>? {
    if let info {
        let w = Unmanaged<MacSessionWatch>.fromOpaque(info).takeUnretainedValue()
        w.event(type, event)
    }
    return Unmanaged.passUnretained(event)  // never changes or drops an event
}

// MARK: - selftest

/// The pure parts: policy, the state machine, event sorting, the clipboard on a private pasteboard.
func macSessionSelftest(_ check: (Bool, String) -> Void) {
    func ask(_ o: [String: MS.JSON]) -> Result<MacSessionAsk, MacSessionRefusal> { macSessionAsk(o) }
    let ok: [String: MS.JSON] = ["minutes": .int(10), "apps": .array([.string("com.apple.iWork.Numbers"), .string("com.apple.Safari")]),
                                 "sites": .array([.string("GitHub.com"), .string("www.helvetia.ch")]), "why": .string("Fill the 2027 prices")]
    if case let .success(a) = ask(ok) {
        check(a.apps == ["com.apple.iwork.numbers", "com.apple.safari"] && a.sites == ["github.com", "helvetia.ch"] && a.minutes == 10,
              "session: apps and sites cleaned")
    } else { check(false, "session: a good ask is taken") }
    var o = ok; o["minutes"] = .int(16)
    check(ask(o) == .failure(.badMinutes), "session: more than 15 minutes refused")
    o = ok; o["minutes"] = .int(0)
    check(ask(o) == .failure(.badMinutes), "session: 0 minutes refused")
    o = ok; o["apps"] = .array([.string("com.apple.Terminal")])
    check(ask(o) == .failure(.neverListed), "session: Terminal can never be named")
    o = ok; o["apps"] = .array([.string("com.jetbrains.pycharm")])
    check(ask(o) == .failure(.neverListed), "session: JetBrains IDEs can never be named")
    o = ok; o["apps"] = .array([.string("COM.1PASSWORD.1PASSWORD")])
    check(ask(o) == .failure(.neverListed), "session: never-list is case-folded")
    check(macIsNeverListed("com.apple.finder") && macIsNeverListed("com.raycast.macos") && macIsNeverListed("com.parallels.desktop.appstore"),
          "never-list: Finder, launchers and VMs")
    // no way to a Shortcut (contracts/mac.md "Shortcuts are not offered", ORCH-4667)
    check(["com.apple.shortcuts", "com.apple.automator", "com.apple.scripteditor2"].allSatisfy(macIsNeverListed),
          "never-list: Shortcuts, Automator and Script Editor")
    check(macIsCodeWindow("Microsoft Visual Basic - Offer.xlsm") && !macIsCodeWindow("Offer 2027.xlsx"), "code windows: the macro editor")
    o = ok; o["apps"] = .array([.string(Bundle.main.bundleIdentifier ?? "io.severin.orch.companion")])
    check(ask(o) == .failure(.neverListed) || Bundle.main.bundleIdentifier == nil, "session: Companion itself can never be named")
    o = ok; o["sites"] = .array([])
    check(ask(o) == .failure(.needsSites), "session: a browser needs sites")
    o = ok; o["sites"] = .array([.string("github.com/evil")])
    check(ask(o) == .failure(.badSites), "session: a site is a host only")
    o = ok; o["apps"] = .array((1...6).map { .string("com.example.app\($0)") })
    check(ask(o) == .failure(.badApps), "session: at most 5 apps")
    o = ok; o["extra"] = .string("x")
    check(ask(o) == .failure(.badArgs), "session: unknown args refused")
    for shared in ["co.uk", "github.io", "Vercel.app", "www.com.au"] {
        o = ok; o["sites"] = .array([.string(shared)])
        check(ask(o) == .failure(.badSites), "session: \(shared) is no site of its own")
    }
    o = ok; o["sites"] = .array(["orch.github.io", "bbc.co.uk", "t.co", "sbb.ch", "x.com"].map { .string($0) })
    if case let .success(s) = ask(o) { check(s.sites.count == 5, "session: sites under a shared ending stay allowed") }
    else { check(false, "session: sites under a shared ending stay allowed") }
    check(["org.gnu.Emacs", "org.vim.MacVim", "org.tabby", "com.termius-dmg.mac", "com.hammerspoon.Hammerspoon",
           "com.stairways.keyboardmaestro.editor", "com.apple.RemoteDesktop", "com.anthropic.claudefordesktop", "com.openai.chat"]
          .allSatisfy(macIsNeverListed), "never-list: more editors, macro tools, a remote desktop, AI apps")
    check(macHostAllowed("docs.github.com", ["github.com"]) && !macHostAllowed("github.com.evil.io", ["github.com"])
          && !macHostAllowed("notgithub.com", ["github.com"]) && !macHostAllowed("", ["github.com"]), "session: site matching")

    // the owner's slot
    let a = MacSessionAsk(minutes: 10, apps: ["com.apple.iwork.numbers"], sites: [], why: "")
    let slot = MacSlot(ws: "ws_a", minutes: 10, apps: ["com.apple.iwork.numbers", "com.apple.safari"], sites: ["github.com"], until: 100)
    check(slot.fits(ws: "ws_a", a, now: 50), "slot: a smaller ask takes it")
    check(!slot.fits(ws: "ws_b", a, now: 50), "slot: only its workspace")
    check(!slot.fits(ws: "ws_a", a, now: 100), "slot: runs out after 5 minutes")
    var more = a; more.apps.append("com.microsoft.excel")
    check(!slot.fits(ws: "ws_a", more, now: 50), "slot: no app beyond the owner's pick")
    var longer = a; longer.minutes = 15
    check(!slot.fits(ws: "ws_a", longer, now: 50), "slot: no more minutes than the owner's pick")

    // the state machine
    func session(_ ends: Double = 600) -> MacSession {
        MacSession(sid: "ms_1", ws: "ws_a", wsName: "Pilatus", ticket: "t_1", ticketTitle: "Offer", run: "r_1",
                   apps: ["com.apple.iwork.numbers"], sites: [], marker: 42, ends: ends)
    }
    var stops: [MacStop] = []
    let c = MacSessionCore()
    c.onStop = { _, r in stops.append(r) }
    func fresh(_ ends: Double = 600) { c.start(session(ends), now: 0) }
    fresh()
    check(c.calm(now: 1), "core: calm with no owner input")
    check(c.owner(.move(dx: 1, dy: 1), now: 1) == nil && c.running != nil, "core: a 1.4 pt jitter is not a move")
    check(!c.calm(now: 1.05), "core: not calm 50 ms after owner input")
    check(c.calm(now: 1.2), "core: calm again after 100 ms")
    check(c.owner(.move(dx: 2, dy: 2), now: 1.1) == .ownerInput && c.running == nil, "core: moves adding to 4 pt in 250 ms stop it")
    fresh()
    c.owner(.move(dx: 2, dy: 0), now: 1)
    check(c.owner(.move(dx: 2.5, dy: 0), now: 1.3) == nil && c.running != nil, "core: moves far apart do not add up")
    check(c.owner(.key, now: 2) == .ownerInput && c.running == nil, "core: any key of the owner stops it")
    fresh()
    check(c.owner(.click, now: 1) == .ownerInput, "core: a click of the owner stops it")
    fresh()
    check(c.owner(.scroll, now: 1) == .ownerInput, "core: a scroll of the owner stops it")
    // resume
    check(c.resume(now: 20) && c.running?.ends == 619, "core: Resume within 30 s keeps the time left")
    check(!c.calm(now: 20.05), "core: the Resume click is owner input")
    c.stop(.stopButton, now: 30)
    check(!c.resume(now: 61), "core: no Resume after 30 s")
    fresh()
    c.stop(.locked, now: 5)
    check(!c.resume(now: 6), "core: no Resume after a lock")
    fresh()
    c.owner(.key, now: 5)
    c.tick(now: 6, locked: true, tapAlive: true, trusted: true, secureInput: false)
    check(!c.resume(now: 7), "core: a lock during the Resume time ends the chance")
    // ticks
    fresh()
    check(c.tick(now: 1, locked: true, tapAlive: true, trusted: true, secureInput: false) == .locked, "core: lock stops it")
    fresh()
    check(c.tick(now: 1, locked: false, tapAlive: false, trusted: true, secureInput: false) == .listener, "core: a dead tap stops it")
    fresh()
    check(c.tick(now: 1, locked: false, tapAlive: true, trusted: false, secureInput: false) == .listener, "core: Accessibility taken away stops it")
    fresh(600)
    check(c.tick(now: 600, locked: false, tapAlive: true, trusted: true, secureInput: false) == .timeUp, "core: the minutes end it")
    fresh()
    check(c.tick(now: 1, locked: false, tapAlive: true, trusted: true, secureInput: true) == nil && !c.calm(now: 2), "core: secure input pauses the steps")
    check(c.tick(now: 30, locked: false, tapAlive: true, trusted: true, secureInput: false) == nil && c.calm(now: 31), "core: steps go on when it ends")
    c.tick(now: 40, locked: false, tapAlive: true, trusted: true, secureInput: true)
    check(c.tick(now: 100, locked: false, tapAlive: true, trusted: true, secureInput: true) == .secureInput, "core: 60 s of secure input end it")
    fresh()
    check(c.front(bundle: "com.apple.Terminal", now: 1) == .neverListed && c.running == nil, "core: a never-listed app ends it")
    fresh()
    check(c.outside, "core: a new session waits until the front app was checked")
    c.front(bundle: "com.apple.iWork.Numbers", now: 0.5)
    check(!c.outside, "core: a session app in front lets the steps run")
    c.front(bundle: "com.apple.Safari", now: 1)
    check(c.outside && c.running != nil, "core: another app makes the helper wait")
    c.front(bundle: "com.apple.iWork.Numbers", now: 2)
    check(!c.outside, "core: back in a session app")
    // authorize
    fresh()
    if case .success = c.authorize(sid: "ms_1", ws: "ws_a", ticket: "t_1") {} else { check(false, "core: its own sid is authorized") }
    check(c.authorize(sid: "ms_1", ws: "ws_b", ticket: "t_1") == .failure(MacDenied("no_session")), "core: another workspace is refused")
    check(c.authorize(sid: "ms_1", ws: "ws_a", ticket: "t_2") == .failure(MacDenied("no_session")), "core: another ticket is refused")
    c.owner(.key, now: 3)
    check(c.authorize(sid: "ms_1", ws: "ws_a", ticket: "t_1") == .failure(MacDenied("stopped_owner_input")), "core: the helper learns why it stopped")
    // limits
    fresh()
    check(c.take(steps: 600, reads: 200) && !c.take(steps: 1, reads: 0) && !c.take(steps: 0, reads: 1), "core: 600 steps and 200 reads a session")
    check(stops.contains(.ownerInput) && stops.contains(.timeUp), "core: every stop is reported")

    // sorting events
    check(macEventIsHelper(userData: 42, marker: 42, sourcePid: 7, ownPid: 7), "sort: marker and own pid = the helper")
    check(!macEventIsHelper(userData: 42, marker: 42, sourcePid: 0, ownPid: 7), "sort: a hardware event with a copied marker = the owner")
    check(!macEventIsHelper(userData: 41, marker: 42, sourcePid: 7, ownPid: 7), "sort: wrong marker = the owner")
    check(!macEventIsHelper(userData: 0, marker: 0, sourcePid: 7, ownPid: 7), "sort: no session marker = the owner")

    // the clipboard on a private pasteboard
    let board = NSPasteboard(name: NSPasteboard.Name("orch-selftest-\(getpid())"))
    board.clearContents()
    board.setString("owner's secret", forType: .string)
    let aside = MacClipboardAside(board)
    aside.keep()
    check(board.string(forType: .string) == nil && aside.holding, "clipboard: emptied at the start")
    board.clearContents()
    board.setString("helper text", forType: .string)
    aside.putBack()
    check(board.string(forType: .string) == "owner's secret" && !aside.holding, "clipboard: the owner's put back at the end")
    board.releaseGlobally()
}
