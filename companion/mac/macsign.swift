import AppKit

// The "Helper is using your Mac" sign of a watched session (ORCH-4661, the owner's pick: draft B, 20 Dec 2026):
// a strong purple frame with a glow around every display and one dark panel in the bottom right corner with a big
// Stop. The same panel shows the wait (front app or site outside the session), the 30 s Resume after the owner's own
// stop and how the session ended. Frame and panel never take the focus, are click-through (the frame) and are left
// out of screenshots and screen reads (sharingType .none; Companion's own windows are filtered out of captures).
// The words are a pure function (`macSignModel`) checked by --mac-selftest; the windows only draw it.

// MARK: - what the sign says (pure)

enum MacSignKind: Equatable { case running, waits, stopped, ended }
enum MacSignButton: Equatable { case none, stop, resume }

struct MacSignModel: Equatable {
    var kind: MacSignKind
    var title: String
    var lines: [String]
    var clock: String = ""  // "9:41"
    var clockNote: String = ""  // "left of 10 minutes"
    var button: MacSignButton = .none
    var buttonTitle: String = ""
    var buttonLive = true  // false: the Resume button ignores clicks for its first second
    var drain: Double = 0  // the Resume time left, 1 ... 0
    var closable = false
    var activityLink = false
}

/// What the sign knows about the session it shows.
struct MacSignFacts: Equatable {
    var wsName: String
    var ticket: String
    var ticketTitle: String
    var minutes: Int  // the session's whole length
    var apps: [String]  // names, not bundle ids
    var sites: [String]
    var last = ""  // the last Activity line of the session ("2 of 2 steps: clicked, typed 42 characters · Numbers")
}

/// The state the sign shows.
enum MacSignState: Equatable {
    case running(left: Double, waiting: Bool, front: String, frontInSession: Bool)
    case stopped(reason: String, left: Double, resumeLeft: Double, shownFor: Double)
    case ended(reason: String, used: Double)
}

func macClock(_ secs: Double) -> String {
    let s = max(0, Int(secs.rounded(.up)))
    return "\(s / 60):" + String(format: "%02d", s % 60)
}

/// "a", "a or b", "a, b or c"
func macOrList(_ xs: [String]) -> String {
    guard xs.count > 1 else { return xs.first ?? "" }
    return xs.dropLast().joined(separator: ", ") + " or " + xs.last!
}

/// The short reason after "Stopped: " (only the owner's own stops can be resumed).
func macStoppedWords(_ reason: String) -> String {
    reason == "stop_button" ? "you pressed Stop" : "you used the mouse or keyboard"
}

/// "Now: clicked, typed 42 characters · Numbers" from a batch line "2 of 2 steps: clicked, typed 42 characters · Numbers".
func macSignNow(_ last: String) -> String {
    guard !last.isEmpty else { return "" }
    if let r = last.range(of: " steps: ") { return String(last[r.upperBound...]) }
    if let r = last.range(of: " steps") { return String(last[r.upperBound...]).trimmingCharacters(in: CharacterSet(charactersIn: " ·")) }
    return last
}

func macSignModel(_ f: MacSignFacts, _ st: MacSignState) -> MacSignModel {
    let who = "\(f.wsName) · \(f.ticket)"
    let mins = "\(f.minutes) minute" + (f.minutes == 1 ? "" : "s")
    switch st {
    case let .running(left, waiting, front, inSession):
        let now = macSignNow(f.last)
        if waiting {
            let title: String
            let line: String
            if front.isEmpty {
                title = "The helper waits"
                line = "It goes on when \(macOrList(f.apps)) is in front."
            } else if inSession, !f.sites.isEmpty {
                title = "\(front) is not on \(macOrList(f.sites)): the helper waits"
                line = "It goes on when \(front) is back on \(macOrList(f.sites))."
            } else {
                title = "\(front) is not in the session: the helper waits"
                line = "It goes on when \(macOrList(f.apps)) is in front."
            }
            return MacSignModel(kind: .waits, title: title, lines: [line], clock: macClock(left), clockNote: "left of \(mins)",
                                button: .stop, buttonTitle: "Stop")
        }
        var lines = ["\(who) “\(f.ticketTitle)”"]
        if !now.isEmpty { lines.append("Now: " + now) }
        return MacSignModel(kind: .running, title: "Helper is using your Mac", lines: lines, clock: macClock(left),
                            clockNote: "left of \(mins)", button: .stop, buttonTitle: "Stop")
    case let .stopped(reason, left, resumeLeft, shownFor):
        return MacSignModel(kind: .stopped, title: "Stopped: " + macStoppedWords(reason),
                            lines: ["\(who) · \(macClock(left)) of \(mins) left"], button: .resume,
                            buttonTitle: "Resume (\(max(0, Int(resumeLeft.rounded(.up)))) s)", buttonLive: shownFor >= 1,
                            drain: max(0, min(1, resumeLeft / MacSessionCore.resumeFor)))
    case let .ended(reason, used):
        let u = max(0, min(f.minutes, Int((used / 60).rounded(.up))))
        let usedWords = u >= f.minutes ? mins : "\(u) of \(mins) used"
        let now = macSignNow(f.last)
        return MacSignModel(kind: .ended, title: macStopWords(reason), lines: ["\(who) · \(usedWords)",
                                                                              now.isEmpty ? "Nothing was clicked or typed." : "Last: " + now],
                            closable: true, activityLink: true)
    }
}

/// An ended panel after the owner's own stop goes by itself after 10 s; after time-up, a lock or any other end it
/// stays until the owner closes it, so it is seen on coming back.
func macSignEndedCloses(_ reason: String) -> Double? { (reason == "stop_button" || reason == "owner_input") ? 10 : nil }

func macSignSelftest(_ check: (Bool, String) -> Void) {
    let f = MacSignFacts(wsName: "Pilatus", ticket: "ORCH-812", ticketTitle: "Offer Helvetia", minutes: 10,
                         apps: ["Numbers", "Safari"], sites: ["github.com", "helvetia.ch"],
                         last: "2 of 2 steps: clicked, typed 42 characters · Numbers")
    let r = macSignModel(f, .running(left: 581, waiting: false, front: "Numbers", frontInSession: true))
    check(r.kind == .running && r.title == "Helper is using your Mac" && r.clock == "9:41" && r.clockNote == "left of 10 minutes"
          && r.button == .stop && r.buttonTitle == "Stop", "sign: running says who, the clock and Stop")
    check(r.lines == ["Pilatus · ORCH-812 “Offer Helvetia”", "Now: clicked, typed 42 characters · Numbers"], "sign: running names the ticket and what was done last")
    var fresh = f; fresh.last = ""
    check(macSignModel(fresh, .running(left: 600, waiting: false, front: "", frontInSession: false)).lines.count == 1, "sign: no Now line before the first step")
    let w = macSignModel(f, .running(left: 537, waiting: true, front: "Safari", frontInSession: true))
    check(w.kind == .waits && w.title == "Safari is not on github.com or helvetia.ch: the helper waits"
          && w.lines == ["It goes on when Safari is back on github.com or helvetia.ch."] && w.button == .stop, "sign: a site outside the session makes it wait")
    let w2 = macSignModel(f, .running(left: 537, waiting: true, front: "Mail", frontInSession: false))
    check(w2.title == "Mail is not in the session: the helper waits" && w2.lines == ["It goes on when Numbers or Safari is in front."], "sign: an app outside the session makes it wait")
    let s = macSignModel(f, .stopped(reason: "owner_input", left: 372, resumeLeft: 27.2, shownFor: 0.4))
    check(s.kind == .stopped && s.title == "Stopped: you used the mouse or keyboard" && s.buttonTitle == "Resume (28 s)"
          && s.lines == ["Pilatus · ORCH-812 · 6:12 of 10 minutes left"], "sign: stopped offers Resume with the seconds")
    check(!s.buttonLive, "sign: Resume ignores clicks for its first second (a late click meant for Stop)")
    check(macSignModel(f, .stopped(reason: "stop_button", left: 372, resumeLeft: 20, shownFor: 1.2)).buttonLive, "sign: Resume works after a second")
    check(macSignModel(f, .stopped(reason: "stop_button", left: 1, resumeLeft: 15, shownFor: 2)).title == "Stopped: you pressed Stop", "sign: Stop's own words")
    let e = macSignModel(f, .ended(reason: "time_up", used: 600))
    check(e.kind == .ended && e.title == "Session ended: time was up" && e.lines == ["Pilatus · ORCH-812 · 10 minutes", "Last: clicked, typed 42 characters · Numbers"]
          && e.closable && e.activityLink && e.button == .none, "sign: ended says why and what was done last")
    let e2 = macSignModel(fresh, .ended(reason: "locked", used: 95))
    check(e2.lines == ["Pilatus · ORCH-812 · 2 of 10 minutes used", "Nothing was clicked or typed."], "sign: ended with no steps")
    check(macSignEndedCloses("owner_input") == 10 && macSignEndedCloses("stop_button") == 10 && macSignEndedCloses("time_up") == nil
          && macSignEndedCloses("locked") == nil, "sign: ended goes by itself only after the owner's own stop")
    check(macClock(0) == "0:00" && macClock(59.2) == "1:00" && macClock(900) == "15:00", "sign: clock")
    check(macOrList(["a"]) == "a" && macOrList(["a", "b", "c"]) == "a, b or c", "sign: or-list")
}

// MARK: - the windows

let macSignPurple = NSColor(srgbRed: 0xbf / 255, green: 0x5a / 255, blue: 0xf2 / 255, alpha: 1)  // the Mac's shared-screen colour
let macSignGrey = NSColor(srgbRed: 0x98 / 255, green: 0x98 / 255, blue: 0x9d / 255, alpha: 1)

/// A window of the sign: never key or main, on every Space and over full-screen apps, left out of screen capture.
private func macSignWindow(_ rect: NSRect, panel: Bool) -> NSWindow {
    let w: NSWindow = panel ? MacSignPanel(contentRect: rect, styleMask: [.borderless, .nonactivatingPanel], backing: .buffered, defer: false)
        : NSWindow(contentRect: rect, styleMask: .borderless, backing: .buffered, defer: false)
    w.isOpaque = false
    w.backgroundColor = .clear
    w.hasShadow = panel
    w.level = .screenSaver
    w.collectionBehavior = [.canJoinAllSpaces, .fullScreenAuxiliary, .stationary, .ignoresCycle]
    w.sharingType = .none
    w.isReleasedWhenClosed = false
    w.animationBehavior = .none
    if !panel { w.ignoresMouseEvents = true }
    return w
}

final class MacSignPanel: NSPanel {
    override var canBecomeKey: Bool { false }
    override var canBecomeMain: Bool { false }
}

/// The frame of one display: 6 points with a glow (running), without glow (waits), grey (stopped).
final class MacFrameView: NSView {
    var kind: MacSignKind = .running { didSet { needsDisplay = true } }
    override func draw(_ dirty: NSRect) {
        let colour: NSColor = kind == .stopped ? macSignGrey.withAlphaComponent(0.75)
            : kind == .waits ? macSignPurple.withAlphaComponent(0.55) : macSignPurple
        if kind == .running {
            // the glow: soft lines fading inwards (no animation: nothing moves, Reduce Motion is respected)
            for i in 0..<10 {
                let inset = 6 + CGFloat(i) * 2.4
                colour.withAlphaComponent(0.42 * (1 - CGFloat(i) / 10)).setStroke()
                let p = NSBezierPath(rect: bounds.insetBy(dx: inset, dy: inset))
                p.lineWidth = 2.4
                p.stroke()
            }
        }
        colour.setStroke()
        let p = NSBezierPath(rect: bounds.insetBy(dx: 3, dy: 3))
        p.lineWidth = 6
        p.stroke()
    }
}

/// A big round button of the panel (red Stop, blue Resume).
final class MacSignButtonView: NSButton {
    var fill: NSColor = .systemRed { didSet { needsDisplay = true } }
    var square = false
    override func draw(_ dirty: NSRect) {
        let r = bounds
        (isEnabled ? fill : fill.withAlphaComponent(0.45)).setFill()
        NSBezierPath(roundedRect: r, xRadius: r.height / 2, yRadius: r.height / 2).fill()
        let a: [NSAttributedString.Key: Any] = [.font: NSFont.systemFont(ofSize: 15, weight: .bold),
                                                .foregroundColor: NSColor.white.withAlphaComponent(isEnabled ? 1 : 0.7)]
        let t = NSAttributedString(string: title, attributes: a)
        let ts = t.size()
        let sq: CGFloat = square ? 12 : 0
        let gap: CGFloat = square ? 9 : 0
        var x = r.midX - (ts.width + sq + gap) / 2
        if square {
            NSColor.white.setFill()
            NSBezierPath(roundedRect: NSRect(x: x, y: r.midY - 6, width: 12, height: 12), xRadius: 3, yRadius: 3).fill()
            x += sq + gap
        }
        t.draw(at: NSPoint(x: x, y: r.midY - ts.height / 2))
    }
    override func resetCursorRects() { addCursorRect(bounds, cursor: .pointingHand) }
}

/// A filled or ring dot, or a thin bar (drawn, so a picture of the view shows it too).
final class MacSignShape: NSView {
    var fill: NSColor = .clear { didSet { needsDisplay = true } }
    var ring: NSColor? { didSet { needsDisplay = true } }
    var radius: CGFloat = 5
    override func draw(_ dirty: NSRect) {
        let r = ring == nil ? bounds : bounds.insetBy(dx: 1, dy: 1)
        let p = NSBezierPath(roundedRect: r, xRadius: min(radius, r.height / 2), yRadius: min(radius, r.height / 2))
        fill.setFill()
        p.fill()
        if let ring { ring.setStroke(); p.lineWidth = 2; p.stroke() }
    }
}

/// The dark corner panel.
final class MacSignPanelView: NSView {
    let dot = MacSignShape()
    let title = NSTextField(wrappingLabelWithString: "")
    let close = NSButton(title: "✕", target: nil, action: nil)
    let lines = NSTextField(wrappingLabelWithString: "")
    let clock = NSTextField(labelWithString: "")
    let clockNote = NSTextField(labelWithString: "")
    let button = MacSignButtonView(title: "", target: nil, action: nil)
    let drain = MacSignShape()
    let drainFill = MacSignShape()
    let link = NSButton(title: "Show Activity", target: nil, action: nil)
    private(set) var model: MacSignModel?
    static let width: CGFloat = 300

    override var isFlipped: Bool { true }

    override init(frame: NSRect) {
        super.init(frame: frame)
        appearance = NSAppearance(named: .darkAqua)
        title.font = .systemFont(ofSize: 13.5, weight: .semibold)
        title.textColor = .white
        lines.font = .systemFont(ofSize: 12.5)
        lines.textColor = NSColor.white.withAlphaComponent(0.78)
        clock.font = .monospacedDigitSystemFont(ofSize: 28, weight: .semibold)
        clock.textColor = .white
        clockNote.font = .systemFont(ofSize: 12.5)
        clockNote.textColor = NSColor.white.withAlphaComponent(0.7)
        close.isBordered = false
        close.font = .systemFont(ofSize: 13)
        close.contentTintColor = NSColor.white.withAlphaComponent(0.6)
        close.setAccessibilityLabel("Close")
        link.isBordered = false
        link.attributedTitle = NSAttributedString(string: "Show Activity", attributes: [
            .foregroundColor: NSColor(srgbRed: 0x8e / 255, green: 0xc2 / 255, blue: 1, alpha: 1), .font: NSFont.systemFont(ofSize: 12.5)])
        drain.fill = NSColor.white.withAlphaComponent(0.18)
        drain.radius = 1.5
        drainFill.fill = NSColor(srgbRed: 0x0a / 255, green: 0x7a / 255, blue: 1, alpha: 1)
        drainFill.radius = 1.5
        drain.addSubview(drainFill)
        for v in [dot, title, close, lines, clock, clockNote, button, drain, link] as [NSView] { addSubview(v) }
    }
    required init?(coder: NSCoder) { nil }

    /// Show a model; returns the height the panel needs.
    @discardableResult
    func show(_ m: MacSignModel) -> CGFloat {
        let changed = model?.kind != m.kind || model?.title != m.title
        model = m
        let active = m.kind == .running || m.kind == .waits
        needsDisplay = true
        // the dot: filled purple (running), a ring (waits), grey (stopped), none (ended); each state has its words too
        dot.isHidden = m.kind == .ended
        dot.fill = m.kind == .running ? macSignPurple : m.kind == .stopped ? macSignGrey : .clear
        dot.ring = m.kind == .waits ? macSignPurple : nil
        title.stringValue = m.title
        lines.stringValue = m.lines.joined(separator: "\n")
        clock.stringValue = m.clock
        clockNote.stringValue = m.clockNote
        clock.isHidden = m.clock.isEmpty
        clockNote.isHidden = m.clock.isEmpty
        close.isHidden = !m.closable
        link.isHidden = !m.activityLink
        button.isHidden = m.button == .none
        button.title = m.buttonTitle
        button.square = m.button == .stop
        button.fill = m.button == .stop ? NSColor(srgbRed: 1, green: 0x45 / 255, blue: 0x3a / 255, alpha: 1)
            : NSColor(srgbRed: 0x0a / 255, green: 0x7a / 255, blue: 1, alpha: 1)
        button.isEnabled = m.buttonLive
        button.setAccessibilityLabel(m.button == .stop ? "Stop helper" : m.buttonTitle)
        drain.isHidden = m.button != .resume
        let h = layoutAll()
        button.needsDisplay = true
        if changed {
            NSAccessibility.post(element: self, notification: .announcementRequested, userInfo: [
                .announcement: m.title, .priority: NSAccessibilityPriorityLevel.high.rawValue])
        }
        return h
    }

    /// The panel itself: dark, round, a purple edge while a helper is in control.
    override func draw(_ dirty: NSRect) {
        let active = model?.kind == .running || model?.kind == .waits
        let p = NSBezierPath(roundedRect: bounds.insetBy(dx: 1, dy: 1), xRadius: 18, yRadius: 18)
        NSColor(srgbRed: 0x3c / 255, green: 0x3c / 255, blue: 0x3e / 255, alpha: 1).setFill()
        p.fill()
        (active ? macSignPurple : NSColor.white.withAlphaComponent(0.12)).setStroke()
        p.lineWidth = active ? 2 : 1
        p.stroke()
    }

    private func fit(_ f: NSTextField, _ w: CGFloat) -> CGFloat {
        f.preferredMaxLayoutWidth = w
        return ceil(f.cell?.cellSize(forBounds: NSRect(x: 0, y: 0, width: w, height: 1000)).height ?? 16)
    }

    private func layoutAll() -> CGFloat {
        let pad: CGFloat = 14
        let w = MacSignPanelView.width - pad * 2
        var y: CGFloat = 13
        let dotW: CGFloat = dot.isHidden ? 0 : 18
        let closeW: CGFloat = close.isHidden ? 0 : 22
        let th = fit(title, w - dotW - closeW)
        title.frame = NSRect(x: pad + dotW, y: y, width: w - dotW - closeW, height: th)
        dot.frame = NSRect(x: pad, y: y + 4, width: 10, height: 10)
        close.frame = NSRect(x: pad + w - 18, y: y - 1, width: 20, height: 20)
        y += th + 5
        if !lines.stringValue.isEmpty {
            let lh = fit(lines, w)
            lines.frame = NSRect(x: pad, y: y, width: w, height: lh)
            y += lh
        }
        if !clock.isHidden {
            y += 6
            clock.sizeToFit()
            clockNote.sizeToFit()
            clock.frame.origin = NSPoint(x: pad, y: y)
            clockNote.frame.origin = NSPoint(x: pad + clock.frame.width + 8, y: y + clock.frame.height - clockNote.frame.height - 4)
            y += clock.frame.height
        }
        if !button.isHidden {
            y += 10
            button.frame = NSRect(x: pad, y: y, width: w, height: 42)
            y += 42
        }
        if !drain.isHidden, let m = model {
            y += 8
            drain.frame = NSRect(x: pad, y: y, width: w, height: 3)
            drainFill.frame = NSRect(x: 0, y: 0, width: w * m.drain, height: 3)
            y += 3
        }
        if !link.isHidden {
            y += 6
            link.sizeToFit()
            link.frame.origin = NSPoint(x: pad - 2, y: y)
            y += link.frame.height
        }
        return y + 14
    }
}

/// The sign: shows a session while it runs, the Resume offer after the owner's own stop and how it ended.
@MainActor final class MacSign: NSObject {
    /// read live from the session core every half second
    var running: () -> (session: MacSession, waiting: Bool)? = { nil }
    var stoppedNow: () -> (session: MacSession, reason: MacStop, until: Double, left: Double)? = { nil }
    var lastStop: () -> (sid: String, ws: String, reason: MacStop)? = { nil }
    var frontApp: () -> (name: String, bundle: String) = { ("", "") }
    var onStop: () -> Void = {}
    var onResume: () -> Bool = { false }
    var onActivity: () -> Void = {}
    var onChange: () -> Void = {}  // the menu's lines
    /// The first draw of the sign for a session: true once its windows are up (the session starts only after it).
    private(set) var shownSid: String?

    private var frames: [NSWindow] = []
    private var panel: NSWindow?
    private let view = MacSignPanelView(frame: NSRect(x: 0, y: 0, width: MacSignPanelView.width, height: 100))
    private var timer: Timer?
    private var facts: [String: MacSignFacts] = [:]  // by sid
    private var started: [String: Double] = [:]  // by sid, monotonic
    private var ended: (sid: String, reason: String, used: Double, closesAt: Double?)?
    private var stoppedShownAt: Double = 0
    private var stoppedSid: String?

    override init() {
        super.init()
        view.button.target = self
        view.button.action = #selector(pressed)
        view.close.target = self
        view.close.action = #selector(closeEnded)
        view.link.target = self
        view.link.action = #selector(activity)
        NotificationCenter.default.addObserver(self, selector: #selector(screensChanged),
                                               name: NSApplication.didChangeScreenParametersNotification, object: nil)
    }

    /// The last Activity line of a running session (from the batch line).
    func noteStep(sid: String, line: String) {
        facts[sid]?.last = line
        tick()
    }

    /// A session started or resumed (s) or is no longer running (nil).
    func show(_ s: MacSession?) {
        guard let s else {
            // the core already holds the stop: the owner's own stop is resumable (showStopped follows at once),
            // any other stop ends the sign here (no gap in which a tick could hide it)
            settle()
            return
        }
        let now = macMono()
        if facts[s.sid] == nil {
            facts[s.sid] = MacSignFacts(wsName: s.wsName, ticket: s.ticket, ticketTitle: s.ticketTitle,
                                        minutes: max(1, Int(((s.ends - now) / 60).rounded())), apps: s.apps.map(macAppName), sites: s.sites)
            started[s.sid] = now
        }
        ended = nil
        stoppedSid = nil
        shownSid = s.sid
        tick()
        startTimer()
    }

    /// The owner's own stop: Resume for 30 s.
    func showStopped(_ s: MacSession) {
        stoppedSid = s.sid
        stoppedShownAt = macMono()
        ended = nil
        tick()
        startTimer()
    }

    private func settle() {
        guard running() == nil, stoppedNow() == nil, ended == nil else { return }
        guard let l = lastStop(), facts[l.sid] != nil else { hideAll(); return }
        end(sid: l.sid, reason: l.reason.rawValue)
    }

    private func end(sid: String, reason: String) {
        let now = macMono()
        let used = now - (started[sid] ?? now)
        ended = (sid, reason, used, macSignEndedCloses(reason).map { now + $0 })
        stoppedSid = nil
        tick()
        startTimer()  // the 10 s close of an ended panel needs the clock
    }

    private func startTimer() {
        guard timer == nil else { return }
        let t = Timer(timeInterval: 0.5, repeats: true) { [weak self] _ in MainActor.assumeIsolated { self?.tick() } }
        RunLoop.main.add(t, forMode: .common)
        timer = t
    }

    /// Redraw from the live state of the session core.
    func tick() {
        defer { onChange() }
        let now = macMono()
        if let (s, waiting) = running() {
            // a running session always has its sign, even if it reached the core without show(_:) (fail visible)
            if facts[s.sid] == nil { show(s); return }
            let f = facts[s.sid]!
            let front = frontApp()
            let inSession = s.apps.contains(front.bundle.lowercased())
            draw(f, .running(left: s.ends - now, waiting: waiting, front: front.name, frontInSession: inSession))
            return
        }
        if let sid = stoppedSid, let f = facts[sid] {
            if let st = stoppedNow(), st.session.sid == sid, now < st.until {
                draw(f, .stopped(reason: st.reason.rawValue, left: st.left, resumeLeft: st.until - now, shownFor: now - stoppedShownAt))
                return
            }
            // the 30 s are over, or a lock ended the chance to resume
            end(sid: sid, reason: lastStop().map { $0.sid == sid ? $0.reason.rawValue : "owner_input" } ?? "owner_input")
            return
        }
        if let e = ended, let f = facts[e.sid] {
            if let c = e.closesAt, now >= c { closeEnded(); return }
            draw(f, .ended(reason: e.reason, used: e.used))
            return
        }
        hideAll()
    }

    private func draw(_ f: MacSignFacts, _ st: MacSignState) {
        let m = macSignModel(f, st)
        let h = view.show(m)
        placeFrames(m.kind == .ended ? nil : m.kind)
        let p = panel ?? {
            let w = macSignWindow(NSRect(x: 0, y: 0, width: MacSignPanelView.width, height: h), panel: true)
            w.contentView = view
            panel = w
            return w
        }()
        if let scr = NSScreen.main ?? NSScreen.screens.first {
            let v = scr.visibleFrame
            p.setFrame(NSRect(x: v.maxX - MacSignPanelView.width - 20, y: v.minY + 20, width: MacSignPanelView.width, height: h), display: true)
        }
        view.frame = NSRect(x: 0, y: 0, width: MacSignPanelView.width, height: h)
        p.orderFrontRegardless()
    }

    /// One frame window per display; none once the session ended.
    private func placeFrames(_ kind: MacSignKind?) {
        guard let kind else { frames.forEach { $0.orderOut(nil) }; frames = []; return }
        let screens = NSScreen.screens
        if frames.count != screens.count {
            frames.forEach { $0.orderOut(nil) }
            frames = screens.map { s in
                let w = macSignWindow(s.frame, panel: false)
                w.contentView = MacFrameView(frame: NSRect(origin: .zero, size: s.frame.size))
                return w
            }
        }
        for (w, s) in zip(frames, screens) {
            if w.frame != s.frame { w.setFrame(s.frame, display: false); w.contentView?.frame = NSRect(origin: .zero, size: s.frame.size) }
            if let v = w.contentView as? MacFrameView, v.kind != kind { v.kind = kind }
            w.orderFrontRegardless()
        }
    }

    @objc private func screensChanged() { frames.forEach { $0.orderOut(nil) }; frames = []; tick() }

    private func hideAll() {
        placeFrames(nil)
        panel?.orderOut(nil)
        timer?.invalidate()
        timer = nil
        shownSid = nil
    }

    @objc private func pressed() {
        guard let m = view.model else { return }
        switch m.button {
        case .stop: onStop()
        case .resume: if m.buttonLive { _ = onResume() }
        case .none: break
        }
        tick()
    }

    @objc private func closeEnded() {
        if let e = ended { facts[e.sid] = nil; started[e.sid] = nil }
        ended = nil
        hideAll()
    }

    @objc private func activity() { onActivity() }

    /// The menu's line while a session runs or may be resumed ("Helper is using your Mac · 9:41 left").
    func menuLine() -> String? {
        let now = macMono()
        if let (s, _) = running() { return "Helper is using your Mac · \(macClock(s.ends - now)) left" }
        if let st = stoppedNow(), now < st.until { return "Stopped: " + macStoppedWords(st.reason.rawValue) }
        return nil
    }
}

// MARK: - pictures of the sign (`orch-companion --mac-sign-shots <dir>`, for the review; no permission needed)

@MainActor func macSignShots(_ dir: String) -> Int32 {
    _ = NSApplication.shared
    let f = MacSignFacts(wsName: "Pilatus", ticket: "ORCH-812", ticketTitle: "Offer Helvetia", minutes: 10,
                         apps: ["Numbers", "Safari"], sites: ["github.com", "helvetia.ch"],
                         last: "2 of 2 steps: clicked, typed 42 characters · Numbers")
    var none = f; none.last = ""
    let shots: [(String, MacSignFacts, MacSignState)] = [
        ("1-running", f, .running(left: 581, waiting: false, front: "Numbers", frontInSession: true)),
        ("2-waits", f, .running(left: 537, waiting: true, front: "Safari", frontInSession: true)),
        ("3-stopped-first-second", f, .stopped(reason: "owner_input", left: 372, resumeLeft: 29.6, shownFor: 0.4)),
        ("4-stopped", f, .stopped(reason: "owner_input", left: 372, resumeLeft: 27.2, shownFor: 2.8)),
        ("5-ended-time-up", f, .ended(reason: "time_up", used: 600)),
        ("6-ended-locked", none, .ended(reason: "locked", used: 95)),
    ]
    let size = NSSize(width: 1440, height: 900)
    for (name, facts, st) in shots {
        let m = macSignModel(facts, st)
        let panel = MacSignPanelView(frame: NSRect(x: 0, y: 0, width: MacSignPanelView.width, height: 100))
        let h = panel.show(m)
        panel.frame = NSRect(x: 0, y: 0, width: MacSignPanelView.width, height: h)
        let frame = MacFrameView(frame: NSRect(origin: .zero, size: size))
        frame.kind = m.kind
        let rep = NSBitmapImageRep(bitmapDataPlanes: nil, pixelsWide: Int(size.width) * 2, pixelsHigh: Int(size.height) * 2,
                                   bitsPerSample: 8, samplesPerPixel: 4, hasAlpha: true, isPlanar: false,
                                   colorSpaceName: .deviceRGB, bytesPerRow: 0, bitsPerPixel: 0)!
        rep.size = size
        NSGraphicsContext.saveGraphicsState()
        NSGraphicsContext.current = NSGraphicsContext(bitmapImageRep: rep)
        // a stand-in desktop with a light window, so the frame and panel are judged on a busy, light background
        NSGradient(starting: NSColor(srgbRed: 0.62, green: 0.66, blue: 0.71, alpha: 1), ending: NSColor(srgbRed: 0.30, green: 0.34, blue: 0.40, alpha: 1))!
            .draw(in: NSRect(origin: .zero, size: size), angle: -60)
        NSColor(white: 0.97, alpha: 1).setFill()
        NSBezierPath(roundedRect: NSRect(x: 90, y: 140, width: 960, height: 660), xRadius: 10, yRadius: 10).fill()
        if m.kind != .ended { frame.displayIgnoringOpacity(frame.bounds, in: NSGraphicsContext.current!) }
        let ctx = NSGraphicsContext.current!
        ctx.saveGraphicsState()
        let t = NSAffineTransform()
        t.translateX(by: size.width - MacSignPanelView.width - 20, yBy: 20)
        t.concat()
        panel.displayIgnoringOpacity(panel.bounds, in: ctx)
        ctx.restoreGraphicsState()
        NSGraphicsContext.restoreGraphicsState()
        guard let png = rep.representation(using: .png, properties: [:]) else { return 1 }
        do { try png.write(to: URL(fileURLWithPath: dir).appendingPathComponent("sign-\(name).png")) } catch { print(error); return 1 }
    }
    print("sign pictures in \(dir)")
    return 0
}
