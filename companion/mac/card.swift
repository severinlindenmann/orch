// orch Companion: the record question as a card (ORCH-1722, draft C "Card first", picked by the owner on 30 Nov 2026).
//
// A floating card at the top right that never takes the focus from the call (non-activating panel) and is left out
// of screen sharing where macOS allows it (sharingType none). It asks "Record this call?", says that the call app
// does not tell the others, and lets the person choose the workspace (For) and, only after a click, a ticket of it.
// Return and Esc mean "Not this time"; closing it or no answer records nothing (the consent gate in main.swift).
// Ticket titles are shown only after the person clicks "Ticket": the card can be seen when the screen is shared.

import AppKit
import Foundation

let cardFootnote = "You can also choose the workspace and ticket after the call."
let cardNoWorkspace = "No workspace takes meetings yet. The recording stays on this Mac."
let cardTurnOn = "Turn on Meetings in a workspace"
let cardKeepYes = "Record and keep it on this Mac"
let cardYes = "Record - everyone agreed"
let cardNo = "Not this time"
let onlyThisMac = "Only this Mac"
let cardAlways = "Always for this meeting"

/// A workspace that takes meetings (its wanted file is fresh): the wanted id and its name. A workspace on another
/// computer, paired over the relay with one on this Mac (owner, q7 on ORCH-1722), has the id
/// "remote:<wanted id of the one on this Mac>:<its name>": the call is transcribed through the one on this Mac and
/// the transcript goes on to it through the relay.
/// Fill a pop-up with these entries, one per title. `addItems(withTitles:)` drops an earlier entry with the same
/// title, so the positions no longer fit the list behind it: two workspaces with one name became one entry and
/// "Only this Mac" picked the second workspace.
func setPopUpTitles(_ pop: NSPopUpButton, _ titles: [String]) {
    pop.removeAllItems()
    for t in titles { pop.menu?.addItem(NSMenuItem(title: t, action: nil, keyEquivalent: "")) }
}

struct MeetingWorkspace: Equatable {
    let id: String
    let name: String
    var remote: String? { id.hasPrefix("remote:") ? String(id.split(separator: ":", maxSplits: 2).last ?? "") : nil }
    var via: String? { id.hasPrefix("remote:") ? id.split(separator: ":", maxSplits: 2).dropFirst().first.map(String.init) : nil }
}

func remoteWorkspace(via: String, viaName: String, name: String) -> MeetingWorkspace {
    MeetingWorkspace(id: "remote:\(via):\(name)", name: "\(name) (via \(viaName))")
}

/// What the person chose on the card besides yes or no.
struct CardChoice: Equatable {
    var workspace: String?  // a wanted id (or remote:<via>:<name>); nil = only this Mac
    var remote: String? = nil  // the paired workspace on another computer that gets the transcript
    var ticket: String?  // "ORCH-1688"
    var newTicket = false  // "Make a new ticket after the call"
    var byRule = false  // it goes there because of "Always for this meeting" (feature 6)
}

/// One row of the ticket search: only the key and the title (orch decides what leaves it, companion_ws.tickets).
struct TicketRow: Equatable { let key: String; let title: String }

func parseTickets(_ json: [String: Any]?) -> [TicketRow]? {
    guard let j = json, j["ok"] as? Bool == true, let rows = j["tickets"] as? [[String: Any]] else { return nil }
    return rows.prefix(30).compactMap { r in
        guard let k = r["key"] as? String, let t = r["title"] as? String, !k.isEmpty, k.count <= 24 else { return nil }
        return TicketRow(key: k, title: String(t.prefix(80)))
    }
}

/// The card can be the key window (for typing in the ticket search) without making Companion the active app.
final class CardWindow: NSPanel {
    var onEscape: (() -> Void)?
    override var canBecomeKey: Bool { true }
    override func cancelOperation(_ sender: Any?) { onEscape?() }
}

final class AskPanel: NSObject, NSSearchFieldDelegate {
    var panel: CardWindow?
    let onAnswer: (Bool) -> Void
    /// Set before show(): the call as the source saw it, the workspaces that take meetings, the last one chosen.
    var hit: CallHit?
    var workspaces: [MeetingWorkspace] = []
    var lastWorkspace: String?
    /// Looks up open tickets of a workspace (its name, the search words) and answers on the main queue.
    var tickets: ((String, String, @escaping ([TicketRow]?) -> Void) -> Void)?
    var onChoice: ((CardChoice) -> Void)?
    /// The calendar meeting running now and its rule, if any (feature 6); set before show().
    var meetingNow: CalendarEvent?
    var rule: MeetingRule?
    /// Yes was said with "Always for this meeting" ticked (true) or not (false): keep or drop the rule.
    var onAlways: ((CalendarEvent, CardChoice, Bool) -> Void)?
    private(set) var always = false
    private var ruleShown = false  // the card started on the rule: only then may unticking drop it
    var onNotToday: (() -> Void)?
    var onTurnOn: (() -> Void)?
    private(set) var choice = CardChoice()
    private var titleText = ""
    private var joined = false
    private var page: NSView?
    private var search: NSTextField?
    private var results: NSStackView?
    private var shownRows: [TicketRow] = []
    private var gen = 0  // a late answer of an earlier search, workspace or card is dropped

    init(onAnswer: @escaping (Bool) -> Void) { self.onAnswer = onAnswer }

    func show(app: String, joined: Bool = false, title: String? = nil) {
        close()
        let p = make(app: app, joined: joined, title: title)
        if let screen = NSScreen.main {
            let f = screen.visibleFrame
            p.setFrameTopLeftPoint(NSPoint(x: f.maxX - p.frame.width - 12, y: f.maxY - 8))
        }
        p.orderFrontRegardless()
        panel = p
    }

    /// The card as a picture, never shown on screen (for the review card): --render-ask out.png
    func render(app: String, joined: Bool = false, title: String? = nil, to path: String) -> Bool {
        let p = make(app: app, joined: joined, title: title)
        guard let view = p.contentView else { return false }
        view.appearance = NSAppearance(named: .darkAqua)
        view.layoutSubtreeIfNeeded()
        guard let rep = view.bitmapImageRepForCachingDisplay(in: view.bounds) else { return false }
        view.cacheDisplay(in: view.bounds, to: rep)
        guard let png = rep.representation(using: .png, properties: [:]) else { return false }
        return FileManager.default.createFile(atPath: path, contents: png)
    }

    func make(app: String, joined: Bool = false, title: String? = nil) -> CardWindow {
        self.joined = joined
        titleText = joined ? String(format: askJoinTitle, app) : (title ?? String(format: askTitle, app))
        if !joined {  // a new call starts with no ticket; only the workspace is remembered
            let pick: String? = lastWorkspace == "" ? nil
                : workspaces.first(where: { $0.id == lastWorkspace })?.id ?? workspaces.first?.id
            choice = CardChoice(workspace: pick)
            always = false
            ruleShown = false
            // a rule for this meeting whose workspace takes meetings now: its workspace and ticket, ticked
            if let r = rule, meetingNow != nil, workspaces.contains(where: { $0.id == r.workspace }) {
                choice = r.choice
                always = true
                ruleShown = true
            }
        }
        let p = CardWindow(contentRect: NSRect(x: 0, y: 0, width: 380, height: 200),
                           styleMask: [.borderless, .nonactivatingPanel], backing: .buffered, defer: false)
        p.level = .floating
        p.isFloatingPanel = true
        p.hidesOnDeactivate = false
        p.isOpaque = false
        p.backgroundColor = .clear
        p.hasShadow = true
        p.sharingType = .none  // left out of screen sharing where macOS allows it
        p.collectionBehavior = [.canJoinAllSpaces, .fullScreenAuxiliary]
        p.onEscape = { [weak self] in self?.saidNo() }
        let bg = NSVisualEffectView()
        bg.material = .hudWindow
        bg.state = .active
        bg.blendingMode = .behindWindow
        bg.wantsLayer = true
        bg.layer?.cornerRadius = 16
        bg.layer?.masksToBounds = true
        p.contentView = bg
        showQuestion(in: p)
        return p
    }

    // MARK: pages

    private func host(_ content: NSView, in p: NSPanel) {
        guard let bg = p.contentView else { return }
        page?.removeFromSuperview()
        page = content
        content.translatesAutoresizingMaskIntoConstraints = false
        bg.addSubview(content)
        NSLayoutConstraint.activate([
            content.leadingAnchor.constraint(equalTo: bg.leadingAnchor),
            content.trailingAnchor.constraint(equalTo: bg.trailingAnchor),
            content.topAnchor.constraint(equalTo: bg.topAnchor),
            content.widthAnchor.constraint(equalToConstant: 380),
        ])
        bg.layoutSubtreeIfNeeded()
        let h = content.fittingSize.height
        let top = p.frame.maxY
        p.setFrame(NSRect(x: p.frame.minX, y: top - h, width: 380, height: h), display: true)
    }

    private func header() -> NSView {
        let l = NSTextField(labelWithString: "ORCH COMPANION")
        l.font = .systemFont(ofSize: 10, weight: .semibold)
        l.textColor = .secondaryLabelColor
        return l
    }

    private func appIcon() -> NSImageView {
        var img: NSImage?
        if let b = hit?.bundle, let u = NSWorkspace.shared.urlForApplication(withBundleIdentifier: b) {
            img = NSWorkspace.shared.icon(forFile: u.path)
        }
        let v = NSImageView(image: img ?? NSImage(systemSymbolName: "phone.fill", accessibilityDescription: nil)!)
        v.translatesAutoresizingMaskIntoConstraints = false
        v.widthAnchor.constraint(equalToConstant: 36).isActive = true
        v.heightAnchor.constraint(equalToConstant: 36).isActive = true
        return v
    }

    private func button(_ t: String, _ sel: Selector, primary: Bool = false) -> NSButton {
        let b = NSButton(title: t, target: self, action: sel)
        b.bezelStyle = .rounded
        b.controlSize = .large
        if primary { b.keyEquivalent = "\r"; b.bezelColor = .controlAccentColor }
        return b
    }

    private func link(_ t: String, _ sel: Selector) -> NSButton {
        let b = NSButton(title: t, target: self, action: sel)
        b.isBordered = false
        b.contentTintColor = .linkColor
        b.font = .systemFont(ofSize: 12)
        return b
    }

    private func vstack(_ v: [NSView], spacing: CGFloat = 10) -> NSStackView {
        let s = NSStackView(views: v)
        s.orientation = .vertical
        s.alignment = .leading
        s.spacing = spacing
        return s
    }

    private func full(_ v: NSView, in s: NSStackView) {
        v.translatesAutoresizingMaskIntoConstraints = false
        v.widthAnchor.constraint(equalTo: s.widthAnchor, constant: -(s.edgeInsets.left + s.edgeInsets.right))
            .isActive = true
    }

    private func showQuestion(in p: NSPanel) {
        let title = NSTextField(wrappingLabelWithString: titleText)
        title.font = .boldSystemFont(ofSize: 14)
        let app = hit?.name ?? "The call app"
        let said = joined ? askJoinText : "\(app) does not tell the others that you record. Ask everyone first."
        let text = NSTextField(wrappingLabelWithString: said)
        text.textColor = .secondaryLabelColor
        let words = vstack([title, text], spacing: 4)
        let top = NSStackView(views: [appIcon(), words])
        top.alignment = .top
        top.spacing = 10

        var rows: [NSView] = [header(), top]
        let none = workspaces.isEmpty
        if none {
            let t = NSTextField(wrappingLabelWithString: cardNoWorkspace)
            t.textColor = .secondaryLabelColor
            rows.append(vstack([t, link(cardTurnOn, #selector(turnOn))], spacing: 2))
        } else if !joined {
            rows.append(choiceBox())
        }
        let yes = button(none ? cardKeepYes : cardYes, #selector(saidYes))
        let no = button(cardNo, #selector(saidNo), primary: true)  // Return: records nothing
        let buttons = NSStackView(views: [yes, no])
        buttons.distribution = .fillEqually
        rows.append(buttons)
        if let h = hit, h.browser { rows.append(link("Not today for \(h.name)", #selector(notToday))) }
        if !none && !joined {
            let f = NSTextField(wrappingLabelWithString: cardFootnote)
            f.font = .systemFont(ofSize: 11)
            f.textColor = .tertiaryLabelColor
            rows.append(f)
        }
        let s = vstack(rows, spacing: 12)
        s.edgeInsets = NSEdgeInsets(top: 14, left: 16, bottom: 14, right: 16)
        for v in rows.dropFirst() { full(v, in: s) }
        host(s, in: p)
        p.initialFirstResponder = no
    }

    private func choiceBox() -> NSView {
        let forPop = NSPopUpButton(frame: .zero, pullsDown: false)
        setPopUpTitles(forPop, workspaces.map(\.name) + [onlyThisMac])
        let i = workspaces.firstIndex { $0.id == choice.workspace } ?? workspaces.count
        forPop.selectItem(at: i)
        forPop.target = self
        forPop.action = #selector(forChanged(_:))
        let ticket = NSButton(title: ticketWord(), target: self, action: #selector(openTickets))
        ticket.bezelStyle = .rounded
        let isRemote = workspaces.first { $0.id == choice.workspace }?.remote != nil
        ticket.isEnabled = choice.workspace != nil && tickets != nil && !isRemote
        if isRemote { ticket.title = "chosen there" }
        func row(_ label: String, _ control: NSView) -> NSView {
            let l = NSTextField(labelWithString: label)
            l.textColor = .secondaryLabelColor
            l.setContentCompressionResistancePriority(.required, for: .horizontal)  // a long name never hides "For"
            control.setContentCompressionResistancePriority(.defaultLow, for: .horizontal)
            let spacer = NSView()
            spacer.setContentHuggingPriority(.defaultLow, for: .horizontal)
            let r = NSStackView(views: [l, spacer, control])
            r.distribution = .fill
            return r
        }
        var rows = [row("For", forPop), row("Ticket", ticket)]
        if meetingNow != nil {  // only a meeting from the calendar can be told apart next time
            let box = NSButton(checkboxWithTitle: cardAlways, target: self, action: #selector(alwaysChanged(_:)))
            box.state = always && choice.workspace != nil ? .on : .off
            box.isEnabled = choice.workspace != nil
            box.toolTip = "The next time this meeting starts, it goes here without asking where. Everyone still has to agree."
            rows.append(box)
        }
        let box = vstack(rows, spacing: 6)
        box.edgeInsets = NSEdgeInsets(top: 8, left: 10, bottom: 8, right: 10)
        box.wantsLayer = true
        box.layer?.cornerRadius = 10
        box.layer?.backgroundColor = NSColor.white.withAlphaComponent(0.06).cgColor
        for v in box.arrangedSubviews { full(v, in: box) }
        return box
    }

    private func ticketWord() -> String {
        if choice.newTicket { return "New after the call" }
        return choice.ticket ?? "none"
    }

    private func showTickets(in p: NSPanel) {
        let back = link("‹ Back", #selector(backToQuestion))
        let ws = workspaces.first { $0.id == choice.workspace }?.name ?? ""
        let head = NSTextField(labelWithString: "Ticket in \(ws)")
        head.font = .boldSystemFont(ofSize: 13)
        let bar = NSStackView(views: [back, head])
        let field = NSSearchField()
        field.placeholderString = "Search open tickets"
        field.delegate = self
        field.sendsSearchStringImmediately = false
        search = field
        let list = vstack([], spacing: 2)
        results = list
        let none = link("No ticket", #selector(pickNone))
        let fresh = link("+ Make a new ticket after the call", #selector(pickNew))
        let s = vstack([header(), bar, field, list, none, fresh], spacing: 10)
        s.edgeInsets = NSEdgeInsets(top: 14, left: 16, bottom: 14, right: 16)
        for v in [field, list] { full(v, in: s) }
        host(s, in: p)
        p.makeKey()
        p.makeFirstResponder(field)
        load("")
    }

    private func load(_ words: String) {
        guard let name = workspaces.first(where: { $0.id == choice.workspace })?.name, let t = tickets else { return }
        gen += 1
        let mine = gen
        fill(nil, loading: true)
        t(name, words) { [weak self] rows in
            guard let self, self.gen == mine, self.search != nil else { return }
            self.fill(rows, loading: false)
        }
    }

    private func fill(_ rows: [TicketRow]?, loading: Bool) {
        guard let list = results else { return }
        list.arrangedSubviews.forEach { $0.removeFromSuperview() }
        shownRows = Array((rows ?? []).prefix(5))
        if loading || rows == nil || shownRows.isEmpty {
            let l = NSTextField(labelWithString: loading ? "Looking…" : rows == nil ? "orch did not answer" : "No open ticket fits")
            l.textColor = .secondaryLabelColor
            list.addArrangedSubview(l)
        }
        for (i, r) in shownRows.enumerated() {
            let b = NSButton(title: "\(r.key)  \(r.title)", target: self, action: #selector(pickRow(_:)))
            b.tag = i
            b.isBordered = false
            b.alignment = .left
            b.lineBreakMode = .byTruncatingTail
            list.addArrangedSubview(b)
            full(b, in: list)
        }
        if let p = panel, let content = page { host(content, in: p) }
    }

    func controlTextDidChange(_ obj: Notification) {
        guard let f = search else { return }
        NSObject.cancelPreviousPerformRequests(withTarget: self, selector: #selector(searchNow), object: nil)
        _ = f
        perform(#selector(searchNow), with: nil, afterDelay: 0.3)
    }

    @objc private func searchNow() { load(search?.stringValue ?? "") }

    // MARK: actions

    @objc private func alwaysChanged(_ b: NSButton) { always = b.state == .on }

    @objc private func forChanged(_ s: NSPopUpButton) {
        let i = s.indexOfSelectedItem
        choice = CardChoice(workspace: i < workspaces.count ? workspaces[i].id : nil)
        if let p = panel { showQuestion(in: p) }
    }

    @objc private func openTickets() { if let p = panel { showTickets(in: p) } }
    @objc private func backToQuestion() {
        gen += 1
        NSObject.cancelPreviousPerformRequests(withTarget: self, selector: #selector(searchNow), object: nil)
        search = nil
        results = nil
        if let p = panel { showQuestion(in: p) }
    }
    @objc private func pickRow(_ b: NSButton) {
        guard b.tag < shownRows.count else { return }
        choice.ticket = shownRows[b.tag].key
        choice.newTicket = false
        backToQuestion()
    }
    @objc private func pickNone() { choice.ticket = nil; choice.newTicket = false; backToQuestion() }
    @objc private func pickNew() { choice.ticket = nil; choice.newTicket = true; backToQuestion() }
    @objc private func turnOn() { onTurnOn?() }
    @objc private func notToday() { close(); onNotToday?() }

    func close() {
        gen += 1
        NSObject.cancelPreviousPerformRequests(withTarget: self, selector: #selector(searchNow), object: nil)
        panel?.close(); panel = nil; page = nil; search = nil; results = nil
    }
    @objc func saidYes() {
        var c = choice
        if let m = meetingNow, !joined, !workspaces.isEmpty {
            let keep = always && c.workspace != nil
            c.byRule = keep
            // a rule not shown on this card (its workspace is not running now) is never dropped by this answer
            if keep || ruleShown { onAlways?(m, c, keep) }
        }
        close(); onChoice?(c); onAnswer(true)
    }
    @objc func saidNo() { close(); onAnswer(false) }
}

// MARK: - after the call (draft C screen 6)

/// "Transcript ready" at the top right once a meeting's transcript is done: Recorded / Delivered / Ticket tiles,
/// Open, and, while it has no ticket, Put on a ticket… (the same search as the question) and Make a ticket.
final class ReadyCard: NSObject, NSSearchFieldDelegate {
    var panel: CardWindow?
    var onOpen: ((Meeting) -> Void)?
    var onTicket: ((Meeting, CardChoice) -> Void)?
    var tickets: ((String, String, @escaping ([TicketRow]?) -> Void) -> Void)?
    private var meeting: Meeting?
    private var workspace: String?
    private var page: NSView?
    private var search: NSSearchField?
    private var results: NSStackView?
    private var shown: [TicketRow] = []
    private var gen = 0

    func show(_ m: Meeting, workspace: String?) {
        close()
        meeting = m
        self.workspace = workspace
        let p = CardWindow(contentRect: NSRect(x: 0, y: 0, width: 380, height: 180),
                           styleMask: [.borderless, .nonactivatingPanel], backing: .buffered, defer: false)
        p.level = .floating
        p.isFloatingPanel = true
        p.hidesOnDeactivate = false
        p.isOpaque = false
        p.backgroundColor = .clear
        p.hasShadow = true
        p.sharingType = .none
        p.collectionBehavior = [.canJoinAllSpaces, .fullScreenAuxiliary]
        p.onEscape = { [weak self] in self?.close() }
        let bg = NSVisualEffectView()
        bg.material = .hudWindow
        bg.state = .active
        bg.blendingMode = .behindWindow
        bg.wantsLayer = true
        bg.layer?.cornerRadius = 16
        bg.layer?.masksToBounds = true
        p.contentView = bg
        panel = p
        main()
        if let screen = NSScreen.main {
            let f = screen.visibleFrame
            p.setFrameTopLeftPoint(NSPoint(x: f.maxX - 392, y: f.maxY - 8))
        }
        p.orderFrontRegardless()
        // it goes away by itself after a minute unless the person is in the ticket search
        DispatchQueue.main.asyncAfter(deadline: .now() + 60) { [weak self] in
            if self?.search == nil, self?.meeting?.id == m.id { self?.close() }
        }
    }

    private func host(_ content: NSView) {
        guard let p = panel, let bg = p.contentView else { return }
        page?.removeFromSuperview()
        page = content
        content.translatesAutoresizingMaskIntoConstraints = false
        bg.addSubview(content)
        NSLayoutConstraint.activate([
            content.leadingAnchor.constraint(equalTo: bg.leadingAnchor),
            content.topAnchor.constraint(equalTo: bg.topAnchor),
            content.widthAnchor.constraint(equalToConstant: 380),
        ])
        bg.layoutSubtreeIfNeeded()
        let h = content.fittingSize.height
        p.setFrame(NSRect(x: p.frame.minX, y: p.frame.maxY - h, width: 380, height: h), display: true)
    }

    private func stack(_ v: [NSView], _ spacing: CGFloat = 10) -> NSStackView {
        let s = NSStackView(views: v)
        s.orientation = .vertical
        s.alignment = .leading
        s.spacing = spacing
        return s
    }

    private func tile(_ head: String, _ sub: String, ok: Bool) -> NSView {
        let h = NSTextField(labelWithString: (ok ? "✓ " : "○ ") + head)
        h.font = .systemFont(ofSize: 12, weight: .semibold)
        h.textColor = ok ? .systemGreen : .secondaryLabelColor
        let s = NSTextField(labelWithString: sub)
        s.font = .systemFont(ofSize: 11)
        s.textColor = .secondaryLabelColor
        let v = stack([h, s], 2)
        v.edgeInsets = NSEdgeInsets(top: 6, left: 8, bottom: 6, right: 8)
        v.wantsLayer = true
        v.layer?.cornerRadius = 8
        v.layer?.backgroundColor = NSColor.white.withAlphaComponent(0.06).cgColor
        return v
    }

    private func main() {
        guard let m = meeting else { return }
        let head = NSTextField(labelWithString: "ORCH COMPANION")
        head.font = .systemFont(ofSize: 10, weight: .semibold)
        head.textColor = .secondaryLabelColor
        let title = NSTextField(wrappingLabelWithString: "Transcript ready: \(meetingTitle(m)), \(m.minutes) min")
        title.font = .boldSystemFont(ofSize: 14)
        let whereWords = workspace.map { "Kept on this Mac and in \($0)." } ?? "Kept on this Mac only."
        let more = m.ticket == nil && !m.newTicket && workspace != nil ? " No ticket yet." : ""
        let sub = NSTextField(wrappingLabelWithString: whereWords + more)
        sub.textColor = .secondaryLabelColor
        let f = DateFormatter()
        f.dateFormat = "HH:mm"
        let tiles = NSStackView(views: [
            tile("Recorded", "\(f.string(from: m.started)), \(m.minutes) min", ok: true),
            tile("Delivered", workspace.map { "to \($0)" } ?? "this Mac only", ok: workspace != nil),
            tile("Ticket", m.ticket ?? (m.newTicket ? "being made" : "none yet"), ok: m.ticket != nil),
        ])
        tiles.distribution = .fillEqually
        let open = NSButton(title: "Open", target: self, action: #selector(openIt))
        open.bezelColor = .controlAccentColor
        open.keyEquivalent = "\r"
        var buttons: [NSView] = [open]
        if workspace != nil, m.ticket == nil, !m.newTicket, tickets != nil {
            buttons.append(NSButton(title: "Put on a ticket…", target: self, action: #selector(pickTicket)))
            buttons.append(NSButton(title: "Make a ticket", target: self, action: #selector(makeTicket)))
        }
        let row = NSStackView(views: buttons)
        row.distribution = .fillEqually
        let s = stack([head, title, sub, tiles, row])
        s.edgeInsets = NSEdgeInsets(top: 14, left: 16, bottom: 14, right: 16)
        for v in [tiles, row] {
            v.translatesAutoresizingMaskIntoConstraints = false
            v.widthAnchor.constraint(equalToConstant: 348).isActive = true
        }
        search = nil
        host(s)
    }

    @objc private func openIt() { if let m = meeting { close(); onOpen?(m) } }
    @objc private func makeTicket() {
        guard let m = meeting else { return }
        close()
        onTicket?(m, CardChoice(workspace: nil, ticket: nil, newTicket: true))
    }

    @objc private func pickTicket() {
        let back = NSButton(title: "‹ Back", target: self, action: #selector(backToMain))
        back.isBordered = false
        back.contentTintColor = .linkColor
        let head = NSTextField(labelWithString: "Ticket in \(workspace ?? "")")
        head.font = .boldSystemFont(ofSize: 13)
        let field = NSSearchField()
        field.placeholderString = "Search open tickets"
        field.delegate = self
        search = field
        let list = stack([], 2)
        results = list
        let s = stack([NSStackView(views: [back, head]), field, list])
        s.edgeInsets = NSEdgeInsets(top: 14, left: 16, bottom: 14, right: 16)
        for v in [field, list] {
            v.translatesAutoresizingMaskIntoConstraints = false
            v.widthAnchor.constraint(equalToConstant: 348).isActive = true
        }
        host(s)
        panel?.makeKey()
        panel?.makeFirstResponder(field)
        load("")
    }

    @objc private func backToMain() { gen += 1; results = nil; main() }

    private func load(_ words: String) {
        guard let w = workspace, let t = tickets else { return }
        gen += 1
        let mine = gen
        t(w, words) { [weak self] rows in
            guard let self, self.gen == mine, let list = self.results else { return }
            list.arrangedSubviews.forEach { $0.removeFromSuperview() }
            self.shown = Array((rows ?? []).prefix(5))
            if self.shown.isEmpty {
                list.addArrangedSubview(NSTextField(labelWithString: rows == nil ? "orch did not answer" : "No open ticket fits"))
            }
            for (i, r) in self.shown.enumerated() {
                let b = NSButton(title: "\(r.key)  \(r.title)", target: self, action: #selector(self.choose(_:)))
                b.tag = i
                b.isBordered = false
                b.alignment = .left
                b.lineBreakMode = .byTruncatingTail
                list.addArrangedSubview(b)
            }
            if let p = self.page { self.host(p) }
        }
    }

    func controlTextDidChange(_ obj: Notification) {
        NSObject.cancelPreviousPerformRequests(withTarget: self, selector: #selector(searchNow), object: nil)
        perform(#selector(searchNow), with: nil, afterDelay: 0.3)
    }

    @objc private func searchNow() { load(search?.stringValue ?? "") }

    @objc private func choose(_ b: NSButton) {
        guard let m = meeting, b.tag < shown.count else { return }
        let key = shown[b.tag].key
        close()
        onTicket?(m, CardChoice(workspace: nil, ticket: key, newTicket: false))
    }

    /// The card as a picture, never shown (tests and review): --render-ready out.png
    func render(_ m: Meeting, workspace: String?, to path: String) -> Bool {
        show(m, workspace: workspace)
        guard let p = panel, let view = p.contentView else { return false }
        p.orderOut(nil)
        view.appearance = NSAppearance(named: .darkAqua)
        view.layoutSubtreeIfNeeded()
        guard let rep = view.bitmapImageRepForCachingDisplay(in: view.bounds) else { return false }
        view.cacheDisplay(in: view.bounds, to: rep)
        close()
        guard let png = rep.representation(using: .png, properties: [:]) else { return false }
        return FileManager.default.createFile(atPath: path, contents: png)
    }

    func close() { panel?.close(); panel = nil; page = nil; search = nil; results = nil }
}

// MARK: - Check connection (draft C screen 7)

/// One line of the check: a mark, the words, and a fix the person can click.
struct CheckLine: Equatable {
    let ok: Bool
    let title: String
    let detail: String
    var fix: String? = nil  // a button title
    var fixId: String? = nil  // permissions | open-orch | retry
}

/// Health address of a transcription service (no key is sent: contracts/transcription-api.md `/v1/health`).
func healthURL(_ service: String) -> URL? {
    guard var c = URLComponents(string: service), let h = c.host, c.user == nil,
          c.scheme == "https" || (c.scheme == "http" && ["localhost", "127.0.0.1", "::1"].contains(h)) else { return nil }
    c.path = (c.path.hasSuffix("/") ? String(c.path.dropLast()) : c.path) + "/v1/health"
    c.query = nil
    c.fragment = nil
    return c.url
}

/// Runs the four looks: orch on this Mac, the two Mac permissions, the transcription service, each workspace that
/// takes meetings. Nothing is recorded or started; the service gets one GET of its health address, no key, no audio.
func runChecks(home: Home, done: @escaping ([CheckLine]) -> Void) {
    let names = home.names()
    let taking = home.wantedIds().compactMap { names[$0] }
    DispatchQueue.global().async {
        let services = home.services()  // reads the Keychain: off the main thread
        var out: [CheckLine] = []
        var listed: [WorkspaceRow] = []
        if let orch = findOrch() {
            let a = runOrch(orch, ["list"], timeout: 10)
            if let j = a.json, let d = try? JSONSerialization.data(withJSONObject: j), let rows = parseWorkspaceList(d) {
                listed = rows
                out.append(CheckLine(ok: true, title: "orch on this Mac", detail: "answers · \(rows.count) \(rows.count == 1 ? "workspace" : "workspaces")"))
            } else {
                out.append(CheckLine(ok: false, title: "orch on this Mac",
                                     detail: a.unknownCommand ? "too old for orch Companion: update orch" : "did not answer"))
            }
        } else {
            // orch Companion works on its own (ORCH-3045): no orch is not a fault
            out.append(CheckLine(ok: true, title: "orch on this Mac", detail: "not installed (not needed)"))
        }
        let mic = microphoneAllowed()
        let sound = UserDefaults.standard.bool(forKey: "askedCallSound")
        out.append(CheckLine(ok: mic && sound, title: "Microphone and call sound",
                             detail: mic && sound ? "allowed" : !mic ? "the microphone is not allowed" : "call sound not asked yet",
                             fix: mic && sound ? nil : "Permissions…", fixId: "permissions"))
        if let s = services[ownServiceId] ?? services.values.first, let u = healthURL(s.url) {
            var req = URLRequest(url: u, timeoutInterval: 6)
            req.setValue("orch-companion/\(version)", forHTTPHeaderField: "User-Agent")
            let sem = DispatchSemaphore(value: 0)
            var ok = false
            URLSession(configuration: .ephemeral).dataTask(with: req) { _, r, _ in
                ok = (r as? HTTPURLResponse)?.statusCode == 200
                sem.signal()
            }.resume()
            _ = sem.wait(timeout: .now() + 8)
            out.append(CheckLine(ok: ok, title: "Transcription service", detail: ok ? "reachable" : "not reachable now"))
        } else {
            out.append(CheckLine(ok: false, title: "Transcription service", detail: "not set up yet",
                                 fix: "Settings…", fixId: "settings"))
        }
        // paired workspaces on other computers: orch answers from its saved list (no relay ask here)
        var remoteWords: [String] = []
        if let orch = findOrch() {
            for n in taking {
                guard let id = listed.first(where: { $0.name == n })?.id else { continue }
                let rows = (runOrch(orch, ["remotes", id], timeout: 10).json?["remotes"] as? [[String: Any]]) ?? []
                remoteWords += rows.compactMap { $0["name"] as? String }.map { "\($0) (remote, via \(n)): paired" }
            }
        }
        if taking.isEmpty {
            out.append(CheckLine(ok: true, title: "Workspaces", detail: "none: recordings stay on this Mac"))
        } else {
            let words = taking.map { n -> String in
                let r = listed.filter { $0.name == n }
                return r.count == 1 ? "\(n): answers" : "\(n): not found in orch"
            }
            let all = taking.allSatisfy { n in listed.filter { $0.name == n }.count == 1 }
            out.append(CheckLine(ok: all, title: "Workspaces", detail: (words + remoteWords).joined(separator: " · ")))
        }
        DispatchQueue.main.async { done(out) }
    }
}

final class CheckCard: NSObject {
    var panel: CardWindow?
    var onFix: ((String) -> Void)?
    var run: ((@escaping ([CheckLine]) -> Void) -> Void)?

    func show() {
        close()
        let p = CardWindow(contentRect: NSRect(x: 0, y: 0, width: 380, height: 160),
                           styleMask: [.borderless, .nonactivatingPanel], backing: .buffered, defer: false)
        p.level = .floating
        p.isOpaque = false
        p.backgroundColor = .clear
        p.hasShadow = true
        p.hidesOnDeactivate = false
        p.collectionBehavior = [.canJoinAllSpaces, .fullScreenAuxiliary]
        p.onEscape = { [weak self] in self?.close() }
        let bg = NSVisualEffectView()
        bg.material = .hudWindow
        bg.state = .active
        bg.blendingMode = .behindWindow
        bg.wantsLayer = true
        bg.layer?.cornerRadius = 16
        bg.layer?.masksToBounds = true
        p.contentView = bg
        panel = p
        fill(nil)
        if let screen = NSScreen.main {
            let f = screen.visibleFrame
            p.setFrameTopLeftPoint(NSPoint(x: f.maxX - 392, y: f.maxY - 8))
        }
        p.orderFrontRegardless()
        again()
    }

    @objc func again() { fill(nil); run? { [weak self] lines in self?.fill(lines) } }

    func fill(_ lines: [CheckLine]?) {
        guard let p = panel, let bg = p.contentView else { return }
        bg.subviews.forEach { $0.removeFromSuperview() }
        let head = NSTextField(labelWithString: "ORCH COMPANION")
        head.font = .systemFont(ofSize: 10, weight: .semibold)
        head.textColor = .secondaryLabelColor
        let title = NSTextField(labelWithString: "Check connection")
        title.font = .boldSystemFont(ofSize: 14)
        let good = lines?.filter(\.ok).count ?? 0
        let sub = NSTextField(labelWithString: lines.map { "\(good) of \($0.count) are fine. Nothing was recorded or started." }
                              ?? "Looking…")
        sub.textColor = .secondaryLabelColor
        var rows: [NSView] = [head, title, sub]
        for (i, l) in (lines ?? []).enumerated() {
            let mark = NSImageView(image: NSImage(systemSymbolName: l.ok ? "checkmark.circle.fill" : "exclamationmark.circle.fill",
                                                  accessibilityDescription: l.ok ? "fine" : "needs a look")!)
            mark.contentTintColor = l.ok ? .systemGreen : .systemRed
            let t = NSTextField(labelWithString: l.title)
            t.font = .systemFont(ofSize: 13, weight: .semibold)
            let d = NSTextField(wrappingLabelWithString: l.detail)
            d.font = .systemFont(ofSize: 11)
            d.textColor = .secondaryLabelColor
            var col: [NSView] = [t, d]
            if let f = l.fix {
                let b = NSButton(title: f, target: self, action: #selector(fix(_:)))
                b.tag = i
                b.controlSize = .small
                col.append(b)
            }
            let c = NSStackView(views: col)
            c.orientation = .vertical
            c.alignment = .leading
            c.spacing = 2
            let r = NSStackView(views: [mark, c])
            r.alignment = .top
            rows.append(r)
        }
        let again = NSButton(title: "Check again", target: self, action: #selector(again))
        let done = NSButton(title: "Done", target: self, action: #selector(closeIt))
        done.keyEquivalent = "\r"
        done.bezelColor = .controlAccentColor
        let bar = NSStackView(views: [again, done])
        bar.distribution = .fillEqually
        rows.append(bar)
        current = lines ?? []
        let s = NSStackView(views: rows)
        s.orientation = .vertical
        s.alignment = .leading
        s.spacing = 10
        s.edgeInsets = NSEdgeInsets(top: 14, left: 16, bottom: 14, right: 16)
        s.translatesAutoresizingMaskIntoConstraints = false
        bg.addSubview(s)
        bar.translatesAutoresizingMaskIntoConstraints = false
        bar.widthAnchor.constraint(equalToConstant: 348).isActive = true
        NSLayoutConstraint.activate([s.leadingAnchor.constraint(equalTo: bg.leadingAnchor),
                                     s.topAnchor.constraint(equalTo: bg.topAnchor),
                                     s.widthAnchor.constraint(equalToConstant: 380)])
        bg.layoutSubtreeIfNeeded()
        let h = s.fittingSize.height
        p.setFrame(NSRect(x: p.frame.minX, y: p.frame.maxY - h, width: 380, height: h), display: true)
    }

    private var current: [CheckLine] = []
    @objc private func fix(_ b: NSButton) {
        guard b.tag < current.count, let id = current[b.tag].fixId else { return }
        onFix?(id)
    }
    @objc private func closeIt() { close() }
    func close() { panel?.close(); panel = nil }
}
