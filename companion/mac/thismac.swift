import AppKit
import AuthenticationServices
import Foundation

// orch Companion: the "This Mac" window (ORCH-4451, draft B "One window: This Mac", picked by the owner on 20 Dec 2026).
//
// One window with three tabs (Workspaces, Rules, Activity) and a bottom bar with the person's name, Sign Out and the
// one switch "Let my workspaces use this Mac". Before sign-in it shows the welcome page with the relay address.
// The window draws from a snapshot (ThisMacState) and calls back through ThisMacActions, so the review pictures
// (--render-thismac) use the same code with sample data and no relay.

/// Everything the window shows, read from MacLink (or sample data for the pictures).
struct ThisMacState {
    struct Place {
        var id: String
        var name: String
        var online: Bool
        var ticked: Bool
        var checked: MacChecked?
        var paused: Double?
    }

    var signedIn = false
    var personName = ""
    var origin = ""
    var on = true
    var problem: String?
    var places: [Place] = []
    var rounds: [String: MacRound] = [:]
    var settings = MacSettings()
    var activity: [MacActivity] = []  // newest last
    var grants: [MacGrant] = []
    var now = Date().timeIntervalSince1970
    var trusted = true  // Accessibility (wave 2, only asked for when Mouse and keyboard is not Off)

    var host: String { URL(string: origin)?.host ?? origin }
    var usable: [Place] { places.filter { $0.ticked && $0.checked != nil && !($0.checked?.keyChanged ?? false) } }

    @MainActor static func from(_ link: MacLink) -> ThisMacState {
        var s = ThisMacState()
        s.signedIn = link.signedIn
        s.personName = link.device?.personName ?? ""
        s.origin = link.device?.origin ?? ""
        s.on = link.settings.on
        s.problem = link.problem
        s.places = link.places.map { p in
            Place(id: p.id, name: p.name, online: p.online, ticked: link.ticked.contains(p.id), checked: link.checked[p.id],
                  paused: link.pausedUntil(p.id))
        }
        // a ticked workspace the relay no longer lists stays visible, so it can be unticked
        for ws in link.ticked where !s.places.contains(where: { $0.id == ws }) {
            s.places.append(Place(id: ws, name: link.checked[ws]?.name ?? ws, online: false, ticked: true, checked: link.checked[ws],
                                  paused: link.pausedUntil(ws)))
        }
        s.rounds = link.rounds
        s.settings = link.settings
        s.activity = link.files.activity()
        s.grants = link.validGrants()
        s.now = link.now()
        s.trusted = macTrusted()
        return s
    }
}

/// What the window's buttons do.
struct ThisMacActions {
    var signIn: (String, @escaping (String?) -> Void) -> Void = { _, d in d(nil) }
    var signOut: () -> Void = {}
    var setOn: (Bool) -> Void = { _ in }
    var tick: (String, @escaping (String?) -> Void) -> Void = { _, d in d(nil) }
    var untick: (String) -> Void = { _ in }
    var recheck: (String, @escaping (String?) -> Void) -> Void = { _, d in d(nil) }
    var enterCode: (String, String, @escaping (Bool) -> Void) -> Void = { _, _, d in d(false) }
    var endRound: (String) -> Void = { _ in }
    var setRule: (String, MacRule) -> Void = { _, _ in }
    var setHosts: ([String]) -> Void = { _ in }
    var addFolder: (URL) -> String? = { _ in nil }
    var removeFolder: (String) -> Void = { _ in }
    var takeBack: (String) -> Void = { _ in }
    var openAccessibility: () -> Void = {}
}

// MARK: - words (plain, R4.2; picked with draft B)

let thisMacTitle = "This Mac"
let thisMacSwitch = "Let my workspaces use this Mac"
let thisMacMenuSignedOut = "Let a Workspace Use This Mac…"
let thisMacMenu = "This Mac…"

/// "Pilatus · 7KQ2": the workspace name and the four characters of the workspace that was checked.
func macWorkspaceLabel(_ name: String, _ short: String) -> String { short.isEmpty ? name : "\(name) · \(short)" }

/// The state line under a workspace row.
func macPlaceWords(_ p: ThisMacState.Place, round: MacRound?) -> String {
    let net = p.online ? "Online" : "Cannot be reached"
    if let c = p.checked, c.keyChanged { return "\(net) · changed since its check: check it again" }
    if round != nil { return "\(net) · ticked · waiting for its check" }
    if p.ticked, let c = p.checked { return "\(net) · checked · \(c.short)" }
    if p.checked != nil { return "\(net) · checked before, not ticked" }
    return net
}

/// Time of an Activity line: "09:41" today, "Fri 16:20" before.
func macTimeWords(_ t: Double, now: Double) -> String {
    let d = Date(timeIntervalSince1970: t)
    let f = DateFormatter()
    f.locale = Locale(identifier: "en_GB")
    f.dateFormat = Calendar.current.isDate(d, inSameDayAs: Date(timeIntervalSince1970: now)) ? "HH:mm" : "EEE HH:mm"
    return f.string(from: d)
}

/// What one Activity line asked for, in a few words ("Screenshot of the Safari window").
func macActivityWhat(_ a: MacActivity) -> String {
    let base = macFeature(for: a.action)?.title ?? macActionWords(a.action)
    return a.what.isEmpty ? base : "\(base): \(a.what)"
}

/// The menu line under "This Mac…": how many workspaces may use it and the last request.
func macMenuDetail(_ s: ThisMacState) -> String {
    if !s.on { return "Turned off" }
    let n = s.usable.count
    var t = n == 1 ? "1 workspace" : "\(n) workspaces"
    if let last = s.activity.last {
        t += " · last request \(macTimeWords(last.at, now: s.now)) · \(macFeature(for: last.action)?.title ?? "") · \(lowerFirst(macOutcomeWords(last)))"
    }
    return t
}

// MARK: - small views

private func mLabel(_ t: String, size: CGFloat = 13, weight: NSFont.Weight = .regular, color: NSColor = .labelColor,
                    width: CGFloat? = nil, mono: Bool = false) -> NSTextField {
    let l = width == nil ? NSTextField(labelWithString: t) : NSTextField(wrappingLabelWithString: t)
    l.font = mono ? .monospacedDigitSystemFont(ofSize: size, weight: weight) : .systemFont(ofSize: size, weight: weight)
    l.textColor = color
    l.isSelectable = false
    if let width {
        l.preferredMaxLayoutWidth = width
        l.translatesAutoresizingMaskIntoConstraints = false
        l.widthAnchor.constraint(equalToConstant: width).isActive = true
    } else {
        l.lineBreakMode = .byTruncatingTail
    }
    return l
}

private func mStack(_ views: [NSView], _ o: NSUserInterfaceLayoutOrientation = .vertical, spacing: CGFloat = 8,
                    align: NSLayoutConstraint.Attribute? = nil) -> NSStackView {
    let s = NSStackView(views: views)
    s.orientation = o
    s.spacing = spacing
    s.alignment = align ?? (o == .vertical ? .leading : .centerY)
    return s
}

private func mSpacer() -> NSView {
    let v = NSView()
    v.setContentHuggingPriority(.init(1), for: .horizontal)
    v.setContentCompressionResistancePriority(.init(1), for: .horizontal)
    v.translatesAutoresizingMaskIntoConstraints = false
    v.heightAnchor.constraint(equalToConstant: 1).isActive = true  // a spacer never makes a row taller
    return v
}

@discardableResult
private func mWidth(_ v: NSView, _ w: CGFloat) -> NSView {
    v.translatesAutoresizingMaskIntoConstraints = false
    v.widthAnchor.constraint(equalToConstant: w).isActive = true
    return v
}

/// A rounded group like the Settings groups.
final class GroupBox: NSView {
    override var wantsUpdateLayer: Bool { true }
    override func updateLayer() {
        layer?.cornerRadius = 8
        layer?.borderWidth = 1
        layer?.borderColor = NSColor.separatorColor.cgColor
        layer?.backgroundColor = NSColor.controlBackgroundColor.cgColor
    }
}

private func mBox(_ rows: [NSView], width: CGFloat) -> NSView {
    let box = GroupBox()
    box.wantsLayer = true
    box.translatesAutoresizingMaskIntoConstraints = false
    let s = NSStackView()
    s.orientation = .vertical
    s.alignment = .leading
    s.spacing = 0
    s.translatesAutoresizingMaskIntoConstraints = false
    for (i, r) in rows.enumerated() {
        if i > 0 {
            let line = NSBox()
            line.boxType = .separator
            s.addArrangedSubview(line)
            line.widthAnchor.constraint(equalTo: s.widthAnchor, constant: -20).isActive = true
        }
        s.addArrangedSubview(r)
        r.widthAnchor.constraint(equalTo: s.widthAnchor).isActive = true
    }
    box.addSubview(s)
    s.setContentHuggingPriority(.required, for: .vertical)
    box.setContentHuggingPriority(.required, for: .vertical)
    let tight = box.heightAnchor.constraint(equalTo: s.heightAnchor)
    tight.priority = .required
    NSLayoutConstraint.activate([tight,
        box.widthAnchor.constraint(equalToConstant: width),
        s.leadingAnchor.constraint(equalTo: box.leadingAnchor), s.trailingAnchor.constraint(equalTo: box.trailingAnchor),
        s.topAnchor.constraint(equalTo: box.topAnchor), s.bottomAnchor.constraint(equalTo: box.bottomAnchor),
    ])
    return box
}

/// A row with one button at the right (Add…, Add Folder…).
private func trailingRow(_ b: NSView) -> NSView {
    let row = NSStackView()
    row.orientation = .horizontal
    row.setViews([b], in: .trailing)
    row.edgeInsets = NSEdgeInsets(top: 5, left: 10, bottom: 5, right: 10)
    row.translatesAutoresizingMaskIntoConstraints = false
    row.heightAnchor.constraint(equalToConstant: 32).isActive = true
    return row
}

/// One row inside a box: words on the left, a control on the right.
private func mRow(_ title: String, _ note: String?, control: NSView?, titleWeight: NSFont.Weight = .regular, wrap: CGFloat? = nil) -> NSView {
    var words: [NSView] = [mLabel(title, weight: titleWeight, width: wrap)]
    if let note, !note.isEmpty { words.append(mLabel(note, size: 11, color: .secondaryLabelColor, width: wrap)) }
    let left = mStack(words, spacing: 1)
    left.setContentCompressionResistancePriority(.defaultLow, for: .horizontal)
    var parts: [NSView] = [left, mSpacer()]
    if let control { parts.append(control) }
    let row = mStack(parts, .horizontal, spacing: 8)
    row.edgeInsets = NSEdgeInsets(top: 7, left: 10, bottom: 7, right: 10)
    return row
}

final class ClosureButton: NSButton {
    var onClick: (() -> Void)?
    convenience init(_ title: String, _ click: @escaping () -> Void) {
        self.init(title: title, target: nil, action: nil)
        bezelStyle = .rounded
        onClick = click
        target = self
        action = #selector(fire)
    }
    @objc func fire() { onClick?() }
}

final class ClosureSwitch: NSSwitch {
    var onFlip: ((Bool) -> Void)?
    convenience init(on: Bool, _ flip: @escaping (Bool) -> Void) {
        self.init()
        state = on ? .on : .off
        onFlip = flip
        target = self
        action = #selector(fire)
    }
    @objc func fire() { onFlip?(state == .on) }
}

final class ClosureSegments: NSSegmentedControl {
    var onPick: ((Int) -> Void)?
    convenience init(_ labels: [String], selected: Int, _ pick: @escaping (Int) -> Void) {
        self.init(labels: labels, trackingMode: .selectOne, target: nil, action: nil)
        selectedSegment = selected
        onPick = pick
        target = self
        action = #selector(fire)
    }
    @objc func fire() { onPick?(selectedSegment) }
}

/// A plain link-looking button ("Show them", "Change the rule…").
private func mLink(_ t: String, _ click: @escaping () -> Void) -> NSButton {
    let b = ClosureButton(t, click)
    b.isBordered = false
    b.attributedTitle = NSAttributedString(string: t, attributes: [.foregroundColor: NSColor.linkColor, .font: NSFont.systemFont(ofSize: 11)])
    return b
}

// MARK: - the window

final class ThisMacWindow: NSObject, NSWindowDelegate, NSTextFieldDelegate, ASWebAuthenticationPresentationContextProviding {
    enum Tab: Int { case workspaces = 0, rules, activity }

    var state: () -> ThisMacState = { ThisMacState() }
    var actions = ThisMacActions()
    private(set) var window: NSWindow?
    private var tab: Tab = .workspaces
    private var selected: String?  // the workspace shown on the right
    private var tabs: NSSegmentedControl?
    private var body: NSView?
    private var bar: NSView?
    private var signInError: String?
    private var signingIn = false
    private var codeError: [String: String] = [:]
    private var tickError: String?
    private var addressField: NSTextField?
    private var codeField: NSTextField?
    private var activityFilter = 0  // 0 all, 1 asked you, 2 refused
    private var activityWs = ""  // "" = all workspaces
    static let size = NSSize(width: 860, height: 560)

    func show(_ t: Tab? = nil) {
        if let t { tab = t }
        let w = window ?? make()
        window = w
        refresh()
        NSApp.activate(ignoringOtherApps: true)
        w.makeKeyAndOrderFront(nil)
    }

    func make() -> NSWindow {
        let w = NSWindow(contentRect: NSRect(origin: .zero, size: Self.size), styleMask: [.titled, .closable, .miniaturizable, .fullSizeContentView],
                         backing: .buffered, defer: false)
        w.title = thisMacTitle
        w.titleVisibility = .hidden
        w.titlebarAppearsTransparent = true
        w.isReleasedWhenClosed = false
        w.delegate = self
        w.center()
        let root = NSView(frame: NSRect(origin: .zero, size: Self.size))
        w.contentView = root
        return w
    }

    func windowWillClose(_ n: Notification) { window = nil; tabs = nil; body = nil; bar = nil }

    func presentationAnchor(for session: ASWebAuthenticationSession) -> ASPresentationAnchor { window ?? NSWindow() }

    /// Builds the whole content again from the state (cheap: a few dozen views).
    func refresh() {
        guard let w = window, let root = w.contentView else { return }
        let keepCodeFor = codeField?.identifier?.rawValue
        let keepCode = codeField?.stringValue ?? ""
        let keepAddress = addressField?.stringValue
        // the field being typed in, so a refresh while typing keeps the cursor there
        let focused = ((w.firstResponder as? NSText)?.delegate as? NSTextField)?.identifier?.rawValue
            ?? (w.firstResponder === addressField?.currentEditor() ? "address" : nil)
        codeField = nil
        addressField = nil
        root.subviews.forEach { $0.removeFromSuperview() }
        let s = state()
        if let sel = selected, !s.places.contains(where: { $0.id == sel }) { selected = nil }
        if selected == nil { selected = s.places.first(where: { $0.ticked })?.id ?? s.places.first?.id }

        let title = mLabel(thisMacTitle, size: 13, weight: .semibold)
        let seg = ClosureSegments(["Workspaces", "Rules", "Activity"], selected: tab.rawValue) { [weak self] i in
            self?.tab = Tab(rawValue: i) ?? .workspaces
            self?.refresh()
        }
        seg.segmentStyle = .rounded
        seg.isEnabled = s.signedIn
        if !s.signedIn { seg.selectedSegment = -1 }
        tabs = seg
        let content: NSView
        if !s.signedIn {
            content = welcomePage(s, address: keepAddress)
        } else if s.places.isEmpty, tab == .workspaces {
            content = emptyPage(s)
        } else {
            switch tab {
            case .workspaces: content = workspacesPage(s, code: keepCode)
            case .rules: content = rulesPage(s)
            case .activity: content = activityPage(s)
            }
        }
        body = content
        for v in [title, seg, content] as [NSView] { v.translatesAutoresizingMaskIntoConstraints = false; root.addSubview(v) }
        var cons = [
            title.leadingAnchor.constraint(equalTo: root.leadingAnchor, constant: 84),
            title.centerYAnchor.constraint(equalTo: root.topAnchor, constant: 14),
            seg.centerXAnchor.constraint(equalTo: root.centerXAnchor),
            seg.centerYAnchor.constraint(equalTo: root.topAnchor, constant: 14),
            content.leadingAnchor.constraint(equalTo: root.leadingAnchor),
            content.trailingAnchor.constraint(equalTo: root.trailingAnchor),
            content.topAnchor.constraint(equalTo: root.topAnchor, constant: 30),
        ]
        let line = NSBox()
        line.boxType = .separator
        line.translatesAutoresizingMaskIntoConstraints = false
        root.addSubview(line)
        cons += [line.leadingAnchor.constraint(equalTo: root.leadingAnchor), line.trailingAnchor.constraint(equalTo: root.trailingAnchor),
                 line.topAnchor.constraint(equalTo: root.topAnchor, constant: 29)]
        if s.signedIn {
            let b = bottomBar(s)
            bar = b
            b.translatesAutoresizingMaskIntoConstraints = false
            root.addSubview(b)
            cons += [b.leadingAnchor.constraint(equalTo: root.leadingAnchor), b.trailingAnchor.constraint(equalTo: root.trailingAnchor),
                     b.bottomAnchor.constraint(equalTo: root.bottomAnchor), b.heightAnchor.constraint(equalToConstant: 40),
                     content.bottomAnchor.constraint(equalTo: b.topAnchor)]
        } else {
            cons.append(content.bottomAnchor.constraint(equalTo: root.bottomAnchor))
        }
        NSLayoutConstraint.activate(cons)
        if let f = codeField, !keepCode.isEmpty, f.identifier?.rawValue == keepCodeFor { f.stringValue = keepCode }
        if focused == "address", let f = addressField { w.makeFirstResponder(f) }
        if let id = focused, let f = codeField, f.identifier?.rawValue == id { w.makeFirstResponder(f) }
    }

    // MARK: bottom bar

    private func bottomBar(_ s: ThisMacState) -> NSView {
        let who = NSMutableAttributedString(string: s.personName, attributes: [.font: NSFont.systemFont(ofSize: 11, weight: .semibold)])
        who.append(NSAttributedString(string: " · your orch account at \(s.host)", attributes: [
            .font: NSFont.systemFont(ofSize: 11), .foregroundColor: NSColor.secondaryLabelColor]))
        let name = NSTextField(labelWithAttributedString: who)
        name.lineBreakMode = .byTruncatingTail
        name.setContentCompressionResistancePriority(.defaultLow, for: .horizontal)
        let out = ClosureButton("Sign Out") { [weak self] in self?.confirmSignOut() }
        out.controlSize = .small
        let sw = ClosureSwitch(on: s.on) { [weak self] on in self?.actions.setOn(on); self?.refresh() }
        sw.controlSize = .small
        var parts: [NSView] = [name]
        if let p = s.problem { parts.append(mLabel(p, size: 11, color: .systemOrange)) }
        parts += [mSpacer(), out, mLabel(thisMacSwitch, size: 11), sw]
        let row = mStack(parts, .horizontal, spacing: 10)
        row.edgeInsets = NSEdgeInsets(top: 0, left: 16, bottom: 0, right: 16)
        let top = NSBox()
        top.boxType = .separator
        let v = mStack([top, row], spacing: 0)
        v.alignment = .width
        row.heightAnchor.constraint(equalToConstant: 39).isActive = true
        return v
    }

    private func confirmSignOut() {
        let a = NSAlert()
        a.messageText = "Sign out this Mac?"
        a.informativeText = "Your workspaces can no longer use this Mac until you sign in again. Your rules stay."
        a.addButton(withTitle: "Sign Out")
        a.addButton(withTitle: "Cancel")
        if a.runModal() == .alertFirstButtonReturn { actions.signOut() }
    }

    // MARK: before sign-in

    private func welcomePage(_ s: ThisMacState, address: String?) -> NSView {
        let icon = NSImageView(image: companionLogo(size: 44))
        let steps = mLabel("1. Sign in with your orch account.\n2. Tick the workspaces that may ask this Mac for things.\n3. You decide what they may do. Most things ask you first.",
                           size: 12, width: 380)
        let field = NSTextField(string: address ?? s.origin)
        field.placeholderString = "https://relay.example.com"
        field.delegate = self
        field.identifier = NSUserInterfaceItemIdentifier("address")
        addressField = field
        mWidth(field, 300).heightAnchor.constraint(equalToConstant: 22).isActive = true
        let go = ClosureButton(signingIn ? "Signing In…" : "Sign In…") { [weak self] in self?.startSignIn() }
        go.keyEquivalent = "\r"
        go.isEnabled = !signingIn
        let row = mStack([mLabel("Address", size: 12), field, go], .horizontal, spacing: 8)
        var parts: [NSView] = [icon, mLabel("Let your workspaces use this Mac", size: 15, weight: .semibold), steps, row,
                               mLabel("The address of your orch relay, the same one you use for orch on the web.", size: 11, color: .secondaryLabelColor)]
        if let e = signInError ?? s.problem { parts.append(mLabel(e, size: 12, color: .systemRed, width: 420)) }
        let v = mStack(parts, spacing: 12, align: .centerX)
        v.setCustomSpacing(18, after: steps)
        return center(v)
    }

    private func center(_ v: NSView) -> NSView {
        let holder = NSView()
        v.translatesAutoresizingMaskIntoConstraints = false
        holder.addSubview(v)
        NSLayoutConstraint.activate([v.centerXAnchor.constraint(equalTo: holder.centerXAnchor), v.centerYAnchor.constraint(equalTo: holder.centerYAnchor)])
        return holder
    }

    private func startSignIn() {
        let addr = addressField?.stringValue.trimmingCharacters(in: .whitespaces) ?? ""
        signInError = nil
        signingIn = true
        refresh()
        actions.signIn(addr) { [weak self] err in
            self?.signingIn = false
            self?.signInError = err
            self?.tab = .workspaces
            self?.refresh()
        }
    }

    private func emptyPage(_ s: ThisMacState) -> NSView {
        let v = mStack([mLabel("Signed in. Now tick a workspace.", size: 14, weight: .semibold),
                        mLabel("None of your workspaces offers this Mac yet. Turn on This Mac in a workspace's Personal page.",
                               size: 12, color: .secondaryLabelColor, width: 420)], spacing: 6, align: .centerX)
        return center(v)
    }

    // MARK: Workspaces tab

    private func workspacesPage(_ s: ThisMacState, code: String) -> NSView {
        // left: one tick row per workspace
        var rows: [NSView] = []
        for p in s.places {
            let tick = NSButton(checkboxWithTitle: "", target: nil, action: nil)
            tick.state = p.ticked ? .on : .off
            let pid = p.id
            tick.target = self
            tick.action = #selector(tickClicked(_:))
            tick.identifier = NSUserInterfaceItemIdentifier(pid)
            let name = mLabel(p.name, size: 12, width: 180)
            name.maximumNumberOfLines = 2
            let dot = NSView()
            dot.wantsLayer = true
            dot.layer?.backgroundColor = (p.online ? NSColor.systemGreen : NSColor.tertiaryLabelColor).cgColor
            dot.layer?.cornerRadius = 3
            dot.widthAnchor.constraint(equalToConstant: 6).isActive = true
            dot.heightAnchor.constraint(equalToConstant: 6).isActive = true
            let sub = mStack([dot, mLabel(macPlaceWords(p, round: s.rounds[p.id]), size: 10, color: .secondaryLabelColor, width: 170)], .horizontal, spacing: 4, align: .firstBaseline)
            let words = mStack([name, sub], spacing: 2)
            let row = mStack([tick, words], .horizontal, spacing: 6, align: .top)
            row.edgeInsets = NSEdgeInsets(top: 6, left: 8, bottom: 6, right: 8)
            let hit = SelectRow(id: pid, selected: pid == selected) { [weak self] in self?.selected = pid; self?.refresh() }
            hit.embed(row)
            rows.append(hit)
        }
        rows.append(mLabel("The workspaces you own that turned on This Mac in Personal.", size: 10, color: .secondaryLabelColor, width: 200))
        let left = mStack(rows, spacing: 4)
        left.edgeInsets = NSEdgeInsets(top: 12, left: 10, bottom: 12, right: 10)
        let leftScroll = scroll(left)
        leftScroll.widthAnchor.constraint(equalToConstant: 240).isActive = true
        let side = NSVisualEffectView()
        side.material = .sidebar
        side.blendingMode = .behindWindow
        leftScroll.drawsBackground = false
        embed(leftScroll, in: side)

        let right: NSView
        if let id = selected, let p = s.places.first(where: { $0.id == id }) {
            right = placePage(p, s: s)
        } else {
            right = center(mLabel("Tick a workspace on the left.", color: .secondaryLabelColor))
        }
        let rs = scroll(right)
        let split = mStack([side, rs], .horizontal, spacing: 0, align: .top)
        split.distribution = .fill
        side.heightAnchor.constraint(equalTo: split.heightAnchor).isActive = true
        rs.heightAnchor.constraint(equalTo: split.heightAnchor).isActive = true
        return split
    }

    @objc private func tickClicked(_ b: NSButton) {
        guard let id = b.identifier?.rawValue else { return }
        selected = id
        tickError = nil
        if b.state == .on {
            actions.tick(id) { [weak self] err in self?.tickError = err; self?.refresh() }
        } else {
            actions.untick(id)
            actions.endRound(id)
        }
        refresh()
    }

    private func placePage(_ p: ThisMacState.Place, s: ThisMacState) -> NSView {
        let w: CGFloat = 560
        var parts: [NSView] = [mLabel(p.name, size: 15, weight: .semibold, width: w)]
        if let c = p.checked {
            parts.append(mLabel("On cards as “\(macWorkspaceLabel(c.name, c.short))”. The four characters are the workspace you checked.",
                                size: 11, color: .secondaryLabelColor, width: w))
        } else {
            parts.append(mLabel(macPlaceWords(p, round: s.rounds[p.id]), size: 11, color: .secondaryLabelColor, width: w))
        }
        if let e = tickError { parts.append(mLabel(e, size: 12, color: .systemRed, width: w)) }
        if let r = s.rounds[p.id] {
            parts.append(codeCheck(r, p: p))
        } else {
            let sw = ClosureSwitch(on: p.ticked) { [weak self] on in
                guard let self else { return }
                self.tickError = nil
                if on {
                    self.actions.tick(p.id) { [weak self] err in self?.tickError = err; self?.refresh() }
                } else {
                    self.actions.endRound(p.id)
                    self.actions.untick(p.id)
                }
                self.refresh()
            }
            sw.controlSize = .small
            var rows: [NSView] = [mRow("May use this Mac", nil, control: sw)]
            if let c = p.checked {
                let f = DateFormatter()
                f.locale = Locale(identifier: "en_GB")
                f.dateFormat = "d MMM yyyy"
                let again = ClosureButton("Check Again…") { [weak self] in
                    self?.tickError = nil
                    self?.actions.recheck(p.id) { [weak self] err in self?.tickError = err; self?.refresh() }
                }
                again.controlSize = .small
                let note = c.keyChanged ? "Changed since the check. Nothing is taken from it until you check it again."
                    : "\(f.string(from: Date(timeIntervalSince1970: c.checked))), with its code"
                rows.append(mRow(c.keyChanged ? "Needs a new check" : "Checked", note, control: again))
                if !c.nameNow.isEmpty {
                    rows.append(mRow("Now called “\(c.nameNow)”", "Cards keep the name from the check: “\(c.name)”.", control: nil))
                }
            } else if p.ticked {
                let check = ClosureButton("Type Its Code…") { [weak self] in
                    self?.actions.tick(p.id) { [weak self] err in self?.tickError = err; self?.refresh() }
                }
                check.controlSize = .small
                rows.append(mRow("Waiting for its check", "Nothing is taken from it until the codes match.", control: check))
            }
            if let paused = p.paused {
                rows.append(mRow("Paused until \(macTimeWords(paused, now: s.now))", "After you said No 5 times. It asks again after that.", control: nil))
            }
            if let last = s.activity.last(where: { $0.ws == p.id }) {
                let show = ClosureButton("Show Activity") { [weak self] in self?.activityWs = p.id; self?.tab = .activity; self?.refresh() }
                show.controlSize = .small
                rows.append(mRow("Last request", "\(macTimeWords(last.at, now: s.now)) · \(macActivityWhat(last)) · \(lowerFirst(macOutcomeWords(last)))", control: show))
            }
            let g = s.grants.filter { $0.ws == p.id }
            if !g.isEmpty {
                let show = ClosureButton("Show") { [weak self] in self?.activityWs = p.id; self?.tab = .activity; self?.refresh() }
                show.controlSize = .small
                let tickets = Set(g.map(\.ticket)).count
                rows.append(mRow("Always allowed", "\(g.count) \(g.count == 1 ? "thing" : "things") on \(tickets) \(tickets == 1 ? "ticket" : "tickets")", control: show))
            }
            parts.append(mBox(rows, width: w))
        }
        let v = mStack(parts, spacing: 8)
        v.edgeInsets = NSEdgeInsets(top: 16, left: 20, bottom: 16, right: 20)
        return v
    }

    /// The key check on the workspace's own page: 1 type the workspace's code here, 2 type this Mac's code there.
    private func codeCheck(_ r: MacRound, p: ThisMacState.Place) -> NSView {
        let w: CGFloat = 520
        func step(_ t: String, _ on: Bool, done: Bool = false) -> NSView {
            let l = mLabel((done ? "✓ " : "") + t, size: 11, weight: on ? .semibold : .regular, color: on ? .white : .secondaryLabelColor)
            let b = NSView()
            b.wantsLayer = true
            b.layer?.cornerRadius = 9
            b.layer?.backgroundColor = (on ? NSColor.controlAccentColor : NSColor.quaternaryLabelColor).cgColor
            l.translatesAutoresizingMaskIntoConstraints = false
            b.addSubview(l)
            NSLayoutConstraint.activate([l.leadingAnchor.constraint(equalTo: b.leadingAnchor, constant: 9), l.trailingAnchor.constraint(equalTo: b.trailingAnchor, constant: -9),
                                         l.topAnchor.constraint(equalTo: b.topAnchor, constant: 2), l.bottomAnchor.constraint(equalTo: b.bottomAnchor, constant: -2)])
            return b
        }
        var parts: [NSView] = []
        switch r.state {
        case .waiting, .typeA:
            parts.append(mStack([step("1 · Type the workspace's code here", true), step("2 · Type this Mac's code there", false)], .horizontal, spacing: 6))
            parts.append(mLabel("Open Personal in that workspace. It shows a code of 6 digits. Type it here.", size: 12, width: w))
            let f = NSTextField(string: "")
            f.font = .monospacedDigitSystemFont(ofSize: 20, weight: .medium)
            f.placeholderString = "000000"
            f.delegate = self
            f.isEnabled = r.state == .typeA
            f.identifier = NSUserInterfaceItemIdentifier("code:" + p.id)
            codeField = f
            mWidth(f, 130)
            let go = ClosureButton("Check") { [weak self] in self?.checkCode(p.id) }
            go.keyEquivalent = "\r"
            go.isEnabled = r.state == .typeA
            parts.append(mStack([f, go], .horizontal, spacing: 8))
            if r.state == .waiting {
                parts.append(mLabel("Waiting for the workspace to answer…", size: 11, color: .secondaryLabelColor, width: w))
            }
            parts.append(mLabel("This makes sure your Mac talks to the right workspace.", size: 11, color: .secondaryLabelColor, width: w))
        case .showB:
            parts.append(mStack([step("1 · The code matches", false, done: true), step("2 · Type this Mac's code there", true)], .horizontal, spacing: 6))
            parts.append(mLabel("The Personal page of that workspace asks for this code:", size: 12, width: w))
            let b = r.codeB
            let shown = b.count == 6 ? b.prefix(3) + " " + b.suffix(3) : Substring(b)
            parts.append(mLabel(String(shown), size: 30, weight: .semibold, mono: true))
            parts.append(mLabel("It works for 10 minutes. After that the workspace is on cards as “\(macWorkspaceLabel(p.checked?.name ?? p.name, p.checked?.short ?? ""))”.",
                                size: 11, color: .secondaryLabelColor, width: w))
            let done = ClosureButton("Done") { [weak self] in self?.actions.endRound(p.id); self?.refresh() }
            done.keyEquivalent = "\r"
            parts.append(done)
        case let .failed(why):
            parts.append(mStack([step("1 · Type the workspace's code here", true), step("2 · Type this Mac's code there", false)], .horizontal, spacing: 6))
            parts.append(mLabel(why == "no_match" ? "The code does not match. Nothing was changed."
                                : why == "ran_out" ? "The check ran out after 10 minutes. Nothing was changed."
                                : "The relay did not answer. Nothing was changed.", size: 12, weight: .semibold, color: .systemRed, width: w))
            parts.append(mLabel("Start again to get a new code. If it happens twice, tell your relay admin.", size: 11, color: .secondaryLabelColor, width: w))
            let again = ClosureButton("Start Again") { [weak self] in
                self?.actions.recheck(p.id) { [weak self] err in self?.tickError = err; self?.refresh() }
            }
            parts.append(again)
        }
        if let e = codeError[p.id] { parts.append(mLabel(e, size: 11, color: .systemRed, width: w)) }
        let v = mStack(parts, spacing: 10)
        v.edgeInsets = NSEdgeInsets(top: 8, left: 0, bottom: 0, right: 0)
        return v
    }

    private func checkCode(_ ws: String) {
        let typed = codeField?.stringValue ?? ""
        codeError[ws] = nil
        actions.enterCode(ws, typed) { [weak self] _ in
            self?.codeField?.stringValue = ""
            self?.refresh()
        }
    }

    func controlTextDidChange(_ obj: Notification) {
        // the code field keeps only digits, at most 6
        guard let f = obj.object as? NSTextField, f.identifier?.rawValue.hasPrefix("code:") == true else { return }
        let d = String(f.stringValue.filter(\.isNumber).prefix(6))
        if d != f.stringValue { f.stringValue = d }
    }

    // MARK: Rules tab

    private func rulesPage(_ s: ThisMacState) -> NSView {
        let labels = ["Off", "Ask me each time", "Allowed"]
        var rows: [NSView] = []
        for f in macFeatures {
            let cur = s.settings.rule(f)
            // Mouse and keyboard (ORCH-4580): Off or Ask only; each session is allowed on its own card
            let choices: [MacRule] = macAskOnlyFeatures.contains(f.id) ? [.off, .ask] : MacRule.allCases
            let seg = ClosureSegments(choices.map { labels[MacRule.allCases.firstIndex(of: $0)!] },
                                      selected: choices.firstIndex(of: cur) ?? 0) { [weak self] i in
                self?.actions.setRule(f.id, choices[i])
                self?.refresh()
            }
            seg.controlSize = .small
            seg.isEnabled = s.on
            rows.append(mRow(f.title, f.note, control: seg))
            if f.id == "control", cur != .off, !s.trusted {
                let open = ClosureButton("Open Privacy & Security") { [weak self] in self?.actions.openAccessibility() }
                open.controlSize = .small
                rows.append(mRow("Needs Accessibility", "macOS asks once; Companion uses it only during a session.", control: open))
            }
        }
        let left = mStack([mLabel("What Helpers May Do", size: 12, weight: .semibold), mBox(rows, width: 500),
                           mLabel("“Ask me each time” shows a card on this Mac. After a helper has read something from this Mac, its next requests ask again, even where it says Allowed.",
                                  size: 10, color: .secondaryLabelColor, width: 500)], spacing: 6)

        var hostRows: [NSView] = s.settings.hosts.map { h in
            let rm = ClosureButton("Remove") { [weak self] in self?.actions.setHosts(s.settings.hosts.filter { $0 != h }); self?.refresh() }
            rm.controlSize = .small
            return mRow(h, nil, control: rm)
        }
        let addHost = ClosureButton("Add…") { [weak self] in self?.askHost(s.settings.hosts) }
        addHost.controlSize = .small
        hostRows.append(trailingRow(addHost))

        var folderRows: [NSView] = s.settings.folders.map { f in
            let rm = ClosureButton("Remove") { [weak self] in self?.actions.removeFolder(f.id); self?.refresh() }
            rm.controlSize = .small
            return mRow((f.path as NSString).abbreviatingWithTildeInPath, nil, control: rm)
        }
        let addFolder = ClosureButton("Add Folder…") { [weak self] in self?.pickFolder() }
        addFolder.controlSize = .small
        folderRows.append(trailingRow(addFolder))

        let rw: CGFloat = 280
        let right = mStack([
            mLabel("Allowed Web Hosts", size: 12, weight: .semibold), mBox(hostRows, width: rw),
            mLabel("Links to these open without asking.", size: 10, color: .secondaryLabelColor, width: rw),
            mLabel("Folders Helpers May Read", size: 12, weight: .semibold), mBox(folderRows, width: rw),
            mLabel("Only folders you add here, with the Mac's folder window. Hidden files, password files and your Library are always left out.",
                   size: 10, color: .secondaryLabelColor, width: rw),
        ], spacing: 6)
        right.setCustomSpacing(16, after: right.arrangedSubviews[2])
        right.setContentHuggingPriority(.required, for: .vertical)
        var top: [NSView] = []
        if !s.on {
            top.append(mLabel("“\(thisMacSwitch)” is off: every request is refused until you turn it on below.", size: 12, color: .systemOrange, width: 800))
        }
        let both = sideBySide(left, right)
        let v = mStack(top + [both], spacing: 10)
        v.edgeInsets = NSEdgeInsets(top: 14, left: 16, bottom: 14, right: 16)
        return scroll(v)
    }

    /// Two columns, each as tall as its own content (a stack would stretch the shorter one).
    private func sideBySide(_ a: NSView, _ b: NSView) -> NSView {
        let v = NSView()
        v.translatesAutoresizingMaskIntoConstraints = false
        for x in [a, b] { x.translatesAutoresizingMaskIntoConstraints = false; v.addSubview(x) }
        NSLayoutConstraint.activate([
            a.leadingAnchor.constraint(equalTo: v.leadingAnchor), a.topAnchor.constraint(equalTo: v.topAnchor),
            b.leadingAnchor.constraint(equalTo: a.trailingAnchor, constant: 20), b.topAnchor.constraint(equalTo: v.topAnchor),
            b.trailingAnchor.constraint(equalTo: v.trailingAnchor),
            v.bottomAnchor.constraint(greaterThanOrEqualTo: a.bottomAnchor), v.bottomAnchor.constraint(greaterThanOrEqualTo: b.bottomAnchor),
        ])
        let fitA = v.bottomAnchor.constraint(equalTo: a.bottomAnchor)
        fitA.priority = .defaultLow
        let fitB = v.bottomAnchor.constraint(equalTo: b.bottomAnchor)
        fitB.priority = .defaultLow
        NSLayoutConstraint.activate([fitA, fitB])
        // a stack's height can grow (its spacing is flexible): hold each column at its fitting height
        for x in [a, b] { x.heightAnchor.constraint(equalToConstant: x.fittingSize.height).isActive = true }
        return v
    }

    private func askHost(_ hosts: [String]) {
        let a = NSAlert()
        a.messageText = "Add a web host"
        a.informativeText = "Links to this host open without asking, for example github.com."
        let f = NSTextField(frame: NSRect(x: 0, y: 0, width: 260, height: 22))
        f.placeholderString = "github.com"
        a.accessoryView = f
        a.addButton(withTitle: "Add")
        a.addButton(withTitle: "Cancel")
        a.window.initialFirstResponder = f
        guard a.runModal() == .alertFirstButtonReturn else { return }
        var h = f.stringValue.trimmingCharacters(in: .whitespaces).lowercased()
        if let u = URL(string: h), let host = u.host { h = host }
        guard !h.isEmpty, h.allSatisfy({ $0.isLetter || $0.isNumber || $0 == "." || $0 == "-" }), h.contains(".") else { return }
        actions.setHosts(hosts + [h])
        refresh()
    }

    private func pickFolder() {
        let p = NSOpenPanel()
        p.canChooseFiles = false
        p.canChooseDirectories = true
        p.allowsMultipleSelection = false
        p.prompt = "Add Folder"
        p.message = "Helpers may read files in this folder, after asking you unless you allow it."
        guard p.runModal() == .OK, let u = p.url else { return }
        if let why = actions.addFolder(u) {
            let a = NSAlert()
            a.messageText = "This folder cannot be added"
            a.informativeText = why
            a.runModal()
        }
        refresh()
    }

    // MARK: Activity tab

    private func activityPage(_ s: ThisMacState) -> NSView {
        let filter = NSPopUpButton(frame: .zero, pullsDown: false)
        filter.addItems(withTitles: ["All requests", "Asked you", "Refused"])
        filter.selectItem(at: activityFilter)
        filter.controlSize = .small
        filter.target = self
        filter.action = #selector(filterPicked(_:))
        let wsPop = NSPopUpButton(frame: .zero, pullsDown: false)
        wsPop.controlSize = .small
        wsPop.addItem(withTitle: "All workspaces")
        wsPop.lastItem?.representedObject = ""
        var names: [String: String] = [:]
        for a in s.activity { names[a.ws] = a.wsName }
        for p in s.places { names[p.id] = p.name }
        for (id, n) in names.sorted(by: { $0.value < $1.value }) {
            wsPop.addItem(withTitle: n)
            wsPop.lastItem?.representedObject = id
            if id == activityWs { wsPop.select(wsPop.lastItem) }
        }
        wsPop.target = self
        wsPop.action = #selector(wsPicked(_:))
        let lines = s.activity.reversed().filter { a in
            (activityWs.isEmpty || a.ws == activityWs)
                && (activityFilter == 0 || (activityFilter == 1 && ["once", "always", "person"].contains(a.decided))
                    || (activityFilter == 2 && a.outcome == "refused"))
        }
        let shown = Array(lines.prefix(300))
        let count = mLabel(lines.count == 1 ? "1 request" : "\(lines.count) requests", size: 11, color: .secondaryLabelColor)
        let head = mStack([filter, wsPop, mSpacer(), count], .horizontal, spacing: 8)
        mWidth(head, 574)

        let cols: [CGFloat] = [62, 80, 96, 196, 130]
        func line(_ cells: [String], header: Bool = false, refused: Bool = false) -> NSView {
            var views: [NSView] = []
            for (i, c) in cells.enumerated() {
                let l = mLabel(c, size: 11, weight: header ? .medium : (refused && i == 4 ? .semibold : .regular),
                               color: header ? .secondaryLabelColor : .labelColor, width: cols[i])
                l.maximumNumberOfLines = 2
                l.cell?.truncatesLastVisibleLine = true
                views.append(l)
            }
            let r = mStack(views, .horizontal, spacing: 0, align: .top)
            r.edgeInsets = NSEdgeInsets(top: 4, left: 10, bottom: 4, right: 0)
            return r
        }
        var rows: [NSView] = [line(["Time", "Workspace", "Ticket", "What", "Decision"], header: true)]
        for a in shown {
            let ticket = a.ticketTitle.isEmpty ? a.ticket : a.ticketTitle
            rows.append(line([macTimeWords(a.at, now: s.now), a.wsName, ticket, macActivityWhat(a), macOutcomeWords(a)], refused: a.outcome == "refused"))
        }
        if shown.isEmpty { rows.append(mRow("Nothing yet", "Every request from a workspace shows here, allowed or not.", control: nil)) }
        let table = mBox(rows, width: 574)
        let left = mStack([head, table], spacing: 8)

        let rw: CGFloat = 230
        var grantRows: [NSView] = s.grants.sorted(by: { $0.made > $1.made }).map { g in
            let back = ClosureButton("Take Back") { [weak self] in self?.actions.takeBack(g.id); self?.refresh() }
            back.controlSize = .small
            let what = macFeature(for: g.action)?.title ?? macActionWords(g.action)
            let target = g.target.isEmpty ? "" : " " + grantTargetWords(g, folders: s.settings.folders)
            let left = g.daysLeft(at: s.now)
            return mRow(what + target, "\(macWorkspaceLabel(g.wsName, g.wsKey)) · \(g.ticketTitle.isEmpty ? g.ticket : "“\(g.ticketTitle)”") · \(left) \(left == 1 ? "day" : "days") left",
                        control: back, wrap: rw - 110)
        }
        if grantRows.isEmpty { grantRows.append(mRow("Nothing", "“Always for this ticket” answers show here.", control: nil, wrap: rw - 20)) }
        let right = mStack([mLabel("Always Allowed", size: 12, weight: .semibold), mBox(grantRows, width: rw),
                            mLabel("An “Always for this ticket” ends by itself after 7 days. Take Back ends it now.", size: 10, color: .secondaryLabelColor, width: rw)],
                           spacing: 6)
        let both = mStack([sideBySide(left, right)], spacing: 0)
        both.edgeInsets = NSEdgeInsets(top: 14, left: 16, bottom: 14, right: 16)
        return scroll(both)
    }

    @objc private func filterPicked(_ p: NSPopUpButton) { activityFilter = p.indexOfSelectedItem; refresh() }
    @objc private func wsPicked(_ p: NSPopUpButton) { activityWs = p.selectedItem?.representedObject as? String ?? ""; refresh() }

    // MARK: layout helpers

    private func scroll(_ v: NSView) -> NSScrollView {
        let sc = NSScrollView()
        sc.hasVerticalScroller = true
        sc.autohidesScrollers = true
        sc.drawsBackground = false
        sc.borderType = .noBorder
        let doc = FlippedView()
        v.translatesAutoresizingMaskIntoConstraints = false
        doc.translatesAutoresizingMaskIntoConstraints = false
        doc.addSubview(v)
        sc.documentView = doc
        // the page keeps its own height at the top; the document is as tall as the page or the window, whichever is more
        let fill = doc.heightAnchor.constraint(equalTo: sc.contentView.heightAnchor)
        fill.priority = .defaultLow
        NSLayoutConstraint.activate([
            v.leadingAnchor.constraint(equalTo: doc.leadingAnchor), v.topAnchor.constraint(equalTo: doc.topAnchor),
            v.trailingAnchor.constraint(lessThanOrEqualTo: doc.trailingAnchor),
            doc.heightAnchor.constraint(greaterThanOrEqualTo: v.heightAnchor),
            doc.heightAnchor.constraint(greaterThanOrEqualTo: sc.contentView.heightAnchor),
            doc.widthAnchor.constraint(equalTo: sc.contentView.widthAnchor), fill,
        ])
        if v is NSStackView == false { v.widthAnchor.constraint(equalTo: doc.widthAnchor).isActive = true }
        v.setContentHuggingPriority(.required, for: .vertical)
        return sc
    }

    private func embed(_ v: NSView, in host: NSView) {
        v.translatesAutoresizingMaskIntoConstraints = false
        host.addSubview(v)
        NSLayoutConstraint.activate([v.leadingAnchor.constraint(equalTo: host.leadingAnchor), v.trailingAnchor.constraint(equalTo: host.trailingAnchor),
                                     v.topAnchor.constraint(equalTo: host.topAnchor), v.bottomAnchor.constraint(equalTo: host.bottomAnchor)])
    }

    // MARK: pictures

    /// Draws the window into a picture without showing it (--render-thismac).
    func render(_ out: String, tab: Tab?, select: String? = nil, dark: Bool = false) -> Bool {
        if let tab { self.tab = tab }
        selected = select
        let w = make()
        window = w
        refresh()
        guard let v = w.contentView, let frame = v.superview else { return false }
        frame.appearance = NSAppearance(named: dark ? .darkAqua : .aqua)
        frame.layoutSubtreeIfNeeded()
        guard let rep = frame.bitmapImageRepForCachingDisplay(in: frame.bounds) else { return false }
        frame.cacheDisplay(in: frame.bounds, to: rep)
        guard let png = rep.representation(using: .png, properties: [:]) else { return false }
        return (try? png.write(to: URL(fileURLWithPath: out))) != nil
    }
}

/// What an Always grant covers, in words ("in ~/Clients/Helvetia", "on github.com").
func grantTargetWords(_ g: MacGrant, folders: [MacFolder]) -> String {
    switch g.action {
    case "mac.open_url": return "on " + g.target
    case "mac.files_list", "mac.files_find", "mac.files_read", "mac.files_get":
        let parts = g.target.split(separator: "/", maxSplits: 1).map(String.init)
        let folder = folders.first { $0.id == parts.first }.map { ($0.path as NSString).abbreviatingWithTildeInPath } ?? "a folder"
        return "in " + folder + (parts.count > 1 && !parts[1].isEmpty ? " › " + parts[1] : "")
    case "mac.open_file":
        let parts = g.target.split(separator: "/", maxSplits: 1).map(String.init)
        guard parts.count == 2 else { return "" }
        if parts[0] == "app" { return "· " + macAppName(parts[1]) }
        if parts[0] == "put" { return "· one file in From orch" }
        var inside = g
        inside.action = "mac.files_read"
        inside.target = parts[1]
        return grantTargetWords(inside, folders: folders)
    case "mac.screenshot":
        let app = g.target.split(separator: "/", maxSplits: 1, omittingEmptySubsequences: false).last.map(String.init) ?? ""
        return app.isEmpty ? "" : "of " + app
    default: return ""
    }
}

final class FlippedView: NSView { override var isFlipped: Bool { true } }

/// A workspace row on the left that can be selected by a click.
final class SelectRow: NSView {
    let id: String
    let onSelect: () -> Void
    init(id: String, selected: Bool, onSelect: @escaping () -> Void) {
        self.id = id
        self.onSelect = onSelect
        super.init(frame: .zero)
        wantsLayer = true
        layer?.cornerRadius = 6
        layer?.backgroundColor = selected ? NSColor.labelColor.withAlphaComponent(0.09).cgColor : NSColor.clear.cgColor
    }
    required init?(coder: NSCoder) { nil }
    func embed(_ v: NSView) {
        v.translatesAutoresizingMaskIntoConstraints = false
        addSubview(v)
        NSLayoutConstraint.activate([v.leadingAnchor.constraint(equalTo: leadingAnchor), v.trailingAnchor.constraint(equalTo: trailingAnchor),
                                     v.topAnchor.constraint(equalTo: topAnchor), v.bottomAnchor.constraint(equalTo: bottomAnchor),
                                     widthAnchor.constraint(equalToConstant: 220)])
    }
    override func mouseDown(with event: NSEvent) { onSelect() }
}

/// The Companion logo for the welcome page: the app icon.
func companionLogo(size: CGFloat) -> NSImage {
    let img = NSApp?.applicationIconImage ?? NSImage(systemSymbolName: "circle.circle", accessibilityDescription: nil) ?? NSImage()
    let copy = img.copy() as? NSImage ?? img
    copy.size = NSSize(width: size, height: size)
    return copy
}

// MARK: - checks (--selftest)

/// The words of the window and the ask card, and what they show for each kind of request.
func thisMacSelftest() -> Int {
    var failed = 0
    func check(_ ok: Bool, _ what: String) { if !ok { failed += 1; print("FAIL \(what)") } }
    let now = 1_800_000_000.0
    check(macWorkspaceLabel("Pilatus", "7KQ2") == "Pilatus · 7KQ2", "workspace label with its four characters")
    check(macWorkspaceLabel("Pilatus", "") == "Pilatus", "workspace label before the check")
    let c = MacChecked(ws: "w1", key: "k", short: "7KQ2", name: "Pilatus", checked: now)
    var p = ThisMacState.Place(id: "w1", name: "Pilatus", online: true, ticked: true, checked: c, paused: nil)
    check(macPlaceWords(p, round: nil) == "Online · checked · 7KQ2", "a checked workspace")
    p.checked?.keyChanged = true
    check(macPlaceWords(p, round: nil).contains("check it again"), "a workspace whose key changed asks for a new check")
    p.checked = nil
    let r = MacRound(id: "kr_1", ws: "w1", name: "Pilatus", wsKey: [], nm: [], started: now)
    check(macPlaceWords(p, round: r) == "Online · ticked · waiting for its check", "a workspace in its check")
    p.online = false
    check(macPlaceWords(p, round: nil).hasPrefix("Cannot be reached"), "an offline workspace")

    func ask(_ action: String, _ what: String, ticket: String = "t_1", preview: [UInt8]? = nil) -> MacAsk {
        MacAsk(request: "mq", ws: "w1", wsName: "Pilatus", wsShort: "7KQ2", nameChanged: false, ticket: ticket, ticketTitle: "Offer Helvetia",
               action: action, what: what, canAlways: true, preview: preview)
    }
    // the card names the workspace with its four characters, the ticket and the exact folder and file
    let file = macCardRows(ask("mac.files_read", "~/Clients/Helvetia › Offer 2027.pdf"))
    check(file.map(\.0) == ["From", "Ticket", "Folder", "File"], "file card rows")
    check(file[0].1 == "Pilatus · 7KQ2" && file[2].1 == "~/Clients/Helvetia" && file[3].1 == "Offer 2027.pdf", "file card values")
    check(macCardRows(ask("mac.open_url", "github.com")).last! == ("Link", "github.com"), "link card shows the host")
    check(macCardRows(ask("mac.clipboard_set", "3 lines, 120 characters")).last! == ("Text", "3 lines, 120 characters"),
          "clipboard card shows how much text")
    check(macCardRows(ask("mac.status", "", ticket: "")).map(\.0) == ["From", "Ticket"], "a card with a ticket title only")
    let shot = ask("mac.screenshot", "the Safari window", preview: [1])
    check(macCardQuestion(shot) == "Send this picture?" && macCardRows(shot).first!.0 == "To", "a screenshot is shown before it is sent")
    check(macCardQuestion(ask("mac.screenshot", "the Safari window")) == "Take a screenshot of the Safari window?", "screenshot question")
    for a in macActions where a != "mac.cancel" && a != "mac.check" && !macSessionActions.contains(a) {
        check(macCardQuestion(ask(a, "")) != "Use this Mac?", "a question for \(a)")
    }
    // the clipboard text is counted, never shown in part (challenge point 11)
    let t = macTarget(action: "mac.clipboard_set", args: ["text": .string("echo hi")], folders: [])
    check(t.what == "1 line, 7 characters", "clipboard text counted: \(t.what)")

    // the menu line under This Mac…
    var s = ThisMacState()
    s.now = now
    s.places = [.init(id: "w1", name: "Pilatus", online: true, ticked: true, checked: c, paused: nil),
                .init(id: "w2", name: "Kistler", online: true, ticked: true, checked: nil, paused: nil)]
    check(macMenuDetail(s) == "1 workspace", "only checked workspaces count: \(macMenuDetail(s))")
    s.activity = [MacActivity(at: now - 60, ws: "w1", wsName: "Pilatus", ticket: "t_1", ticketTitle: "", action: "mac.clipboard_set",
                              what: "", outcome: "refused", decided: "person")]
    check(macMenuDetail(s).hasSuffix("Clipboard · you said No"), "menu line names the last request: \(macMenuDetail(s))")
    s.on = false
    check(macMenuDetail(s) == "Turned off", "menu line when turned off")

    // what an Always grant covers, in words
    let f = [MacFolder(id: "f_a", path: "/Users/x/Clients")]
    check(grantTargetWords(MacGrant(id: "g", ws: "w1", wsName: "P", wsKey: "7KQ2", ticket: "t", ticketTitle: "", action: "mac.files_read",
                                    target: "f_a/", made: now), folders: f).hasPrefix("in "), "folder grant words")
    check(grantTargetWords(MacGrant(id: "g", ws: "w1", wsName: "P", wsKey: "7KQ2", ticket: "t", ticketTitle: "", action: "mac.open_url",
                                    target: "github.com", made: now), folders: f) == "on github.com", "host grant words")
    print(failed == 0 ? "ok   This Mac window and ask card words" : "FAIL This Mac window and ask card")
    return failed
}
