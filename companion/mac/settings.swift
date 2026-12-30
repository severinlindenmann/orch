// orch Companion: the Settings window (ORCH-3045, draft A picked by the owner on 4 Dec 2026: "a tiny menu and a
// place for everything"). What used to fill the menu (start with the Mac, permissions, the connection check, the
// update line, the workspaces on another computer) lives here; the menu keeps only what a person does during a
// call and the newest recordings.

import AppKit
import Foundation

/// Settings draft A "One page, grouped" (owner's pick on 8 Dec 2026, ORCH-3432): one fixed-width page like the Mac's
/// own settings; a small heading per group, a rounded box of rows, one row per setting and per workspace.
let settingsWidth: CGFloat = 560
/// The app's version (NSObject has a `version` of its own, so the window names it this way).
let companionVersion = version

/// One row: the setting's name, an optional grey note under it (wrapping), the control on the right.
func settingsRow(_ title: String, note: NSTextField? = nil, lead: NSView? = nil, control: NSView? = nil) -> NSView {
    let t = NSTextField(labelWithString: title)
    t.font = .systemFont(ofSize: 13)
    t.lineBreakMode = .byTruncatingMiddle
    t.toolTip = title
    t.setContentCompressionResistancePriority(.defaultLow, for: .horizontal)
    let words = NSStackView(views: [t] + (note.map { [$0] } ?? []))
    words.orientation = .vertical
    words.alignment = .leading
    words.spacing = 2
    words.setContentHuggingPriority(.defaultLow, for: .horizontal)
    words.setContentCompressionResistancePriority(.defaultLow, for: .horizontal)
    let row = NSStackView(views: (lead.map { [$0] } ?? []) + [words] + (control.map { [$0] } ?? []))
    row.spacing = 12
    row.alignment = .centerY
    row.distribution = .fill
    row.edgeInsets = NSEdgeInsets(top: 9, left: 14, bottom: 9, right: 14)
    control?.setContentCompressionResistancePriority(.required, for: .horizontal)
    control?.setContentHuggingPriority(.required, for: .horizontal)
    lead?.setContentHuggingPriority(.required, for: .horizontal)
    return row
}

/// Two or more controls of one row, held together at its right edge. A stack keeps a hugging priority of its own:
/// without it a short name left the buttons in the middle of the row (ORCH-6558).
func settingsControls(_ views: [NSView]) -> NSStackView {
    let s = NSStackView(views: views)
    s.spacing = 8
    s.setHuggingPriority(.required, for: .horizontal)
    return s
}

/// A field row: a fixed label on the left, the field filling the rest (Address, Key).
func settingsFieldRow(_ label: String, _ field: NSView, _ extra: NSView? = nil) -> NSView {
    let l = NSTextField(labelWithString: label)
    l.font = .systemFont(ofSize: 13)
    l.widthAnchor.constraint(equalToConstant: 64).isActive = true
    field.setContentHuggingPriority(.defaultLow, for: .horizontal)
    let row = NSStackView(views: [l, field] + (extra.map { [$0] } ?? []))
    row.spacing = 12
    row.edgeInsets = NSEdgeInsets(top: 8, left: 14, bottom: 8, right: 14)
    return row
}

/// The rounded box around a group's rows, with a thin line between rows.
final class SettingsBox: NSBox {
    let stack = NSStackView()
    init(_ rows: [NSView] = []) {
        super.init(frame: .zero)
        boxType = .custom
        cornerRadius = 8
        borderWidth = 1
        borderColor = .separatorColor
        fillColor = .quaternarySystemFill
        titlePosition = .noTitle
        contentViewMargins = .zero
        stack.orientation = .vertical
        stack.alignment = .leading
        stack.spacing = 0
        contentView = stack
        set(rows)
    }
    required init?(coder: NSCoder) { nil }
    func set(_ rows: [NSView]) {
        stack.arrangedSubviews.forEach { $0.removeFromSuperview() }
        for (i, r) in rows.enumerated() {
            if i > 0 {
                let line = NSBox(); line.boxType = .separator
                stack.addArrangedSubview(line)
                line.widthAnchor.constraint(equalTo: stack.widthAnchor, constant: -28).isActive = true
            }
            stack.addArrangedSubview(r)
            r.widthAnchor.constraint(equalTo: stack.widthAnchor).isActive = true
        }
    }
}

/// One group: a small bold heading, the box, an optional grey note under it.
func settingsSection(_ title: String, _ box: NSView, note: String? = nil) -> NSStackView {
    let h = NSTextField(labelWithString: title)
    h.font = .boldSystemFont(ofSize: 13)
    let s = NSStackView(views: [h, box] + (note.map { [settingsNote($0, width: settingsWidth - 48)] } ?? []))
    s.orientation = .vertical
    s.alignment = .leading
    s.spacing = 6
    box.widthAnchor.constraint(equalTo: s.widthAnchor).isActive = true
    return s
}

/// A grey note, wrapping at the given width.
func settingsNote(_ text: String, width: CGFloat = settingsWidth - 160) -> NSTextField {
    let t = NSTextField(wrappingLabelWithString: text)
    t.font = .systemFont(ofSize: 11)
    t.textColor = .secondaryLabelColor
    t.preferredMaxLayoutWidth = width
    return t
}

/// The transcription row of Settings (draft A): a red or green dot, the service named by its address, and the one
/// thing to know about it (the problem, named, when it fails). Pure, checked by --selftest.
func serviceLine(own: String?, serviceFrom: String?, problem: String?) -> (ok: Bool?, title: String, detail: String) {
    if let o = own, let h = URL(string: o)?.host {
        let also = serviceFrom.map { " Calls for \($0) use the service \($0) set up." } ?? ""
        return (problem == nil, h, (problem ?? "Recordings are sent encrypted to it for their transcript.") + also)
    }
    if let w = serviceFrom { return (problem == nil, "The service of \(w)", problem ?? "Transcripts are made by the transcription service \(w) set up.") }
    return (nil, "Not set up yet", "Recordings stay on this Mac until a transcription service is set up.")
}

/// The note under "Name meetings from my calendar" (pure, checked by --selftest).
func calendarWords(on: Bool, refused: Bool) -> String {
    if on && refused {
        return "The Mac does not let orch Companion read your calendar. Turn it on in System Settings, Privacy & Security, Calendars."
    }
    return "Names a recording after the calendar event at its time, with the names of the people invited."
}

/// The note under "Summary and to-dos on the ticket" (feature 5).
let summaryWords = "After a transcript is on a ticket, the workspace's own helper writes a short summary and the to-dos on it, on its small model. Off: nothing is asked, no cost."
let rulesEmptyWords = "When a meeting from your calendar starts, tick “Always for this meeting” on the card and it goes to the same workspace and ticket next time."

/// The workspace rows: one per workspace, where it is (pure, checked by --selftest).
func workspaceRows(here: [String], remote: [String]) -> [(name: String, place: String)] {
    here.map { ($0, "On this Mac") } + remote.map { ($0, "On another computer") }
}

/// The note under the shortcut switch: what it does, or that another app holds the keys.
func hotkeyWords(on: Bool, registered: Bool) -> String {
    on && !registered ? "Another app uses \(recordHotkeyWords). Turn it off there to use it here."
        : "Starts or stops a recording from any app."
}

final class SettingsWindow: NSObject {
    var window: NSWindow?
    /// Filled by the menu app each time the window opens.
    var serviceFrom: () -> String? = { nil }
    var own: OwnService?
    var onServiceChanged: (() -> Void)?
    var transcriptProblem: () -> String? = { nil }
    var workspacesHere: () -> [String] = { [] }
    var workspacesRemote: () -> [String] = { [] }
    /// Every workspace a call can go to: (id, name), on this Mac and on another computer.
    var targets: () -> [(id: String, name: String)] = { [] }
    var updateStatus: () -> String = { "" }
    var onAsk: ((Bool) -> Void)?
    var onPermissions: (() -> Void)?
    var onCheck: (() -> Void)?
    var onCheckUpdate: (() -> Void)?
    var calendar: CalendarNames?
    var onCalendar: (() -> Void)?
    var onHotkey: ((Bool) -> Void)?
    /// Where rules.json lives (feature 6); nil: no rules group.
    var rulesHome: URL?
    var hotkeyRegistered: () -> Bool = { true }

    private let askSwitch = NSSwitch()
    private let startSwitch = NSSwitch()
    private let calendarSwitch = NSSwitch()
    private let hotkeySwitch = NSSwitch()
    private let summarySwitch = NSSwitch()
    private let rulesBox = SettingsBox()
    private var shownRules: [MeetingRule] = []
    private var ruleTargets: [(id: String, name: String)] = []
    private let calendarNote = settingsNote("")
    private let hotkeyNote = settingsNote("")
    private let serviceDot = NSImageView()
    private let serviceTitle = NSTextField(labelWithString: "")
    private let serviceDetail = settingsNote("", width: settingsWidth - 250)
    private let addressField = NSTextField(string: "")
    private let keyField = NSSecureTextField(string: "")
    private let serviceProblem = settingsNote("", width: settingsWidth - 80)
    private let removeButton = NSButton(title: "Remove", target: nil, action: nil)
    private let workspaceBox = SettingsBox()
    private let goesTo = NSPopUpButton(frame: .zero, pullsDown: false)
    private var goesToIds: [String] = []
    private let permissionNote = settingsNote("")
    private let versionTitle = NSTextField(labelWithString: "")
    private let updates = settingsNote("")

    func show() {
        if window == nil { window = make() }
        refresh()
        NSApp.activate(ignoringOtherApps: true)
        window?.makeKeyAndOrderFront(nil)
    }

    func refresh() {
        askSwitch.state = offerCalls() ? .on : .off
        startSwitch.state = companionStartsWithMac() ? .on : .off
        calendarSwitch.state = calendarNamesOn() && calendar?.allowed == true ? .on : .off
        calendarNote.stringValue = calendarWords(on: calendarNamesOn(), refused: calendar?.refused == true)
        calendarNote.textColor = calendarNamesOn() && calendar?.refused == true ? .systemRed : .secondaryLabelColor
        hotkeySwitch.state = recordHotkeyOn() ? .on : .off
        summarySwitch.state = summaryOn() ? .on : .off
        refreshRules()
        hotkeyNote.stringValue = hotkeyWords(on: recordHotkeyOn(), registered: hotkeyRegistered())
        hotkeyNote.textColor = recordHotkeyOn() && !hotkeyRegistered() ? .systemRed : .secondaryLabelColor
        let line = serviceLine(own: own?.address, serviceFrom: serviceFrom(), problem: transcriptProblem())
        serviceTitle.stringValue = line.title
        serviceTitle.toolTip = own?.address
        serviceDetail.stringValue = line.detail
        serviceDetail.textColor = line.ok == false ? .labelColor : .secondaryLabelColor
        serviceDot.image = NSImage(systemSymbolName: "circle.fill", accessibilityDescription: line.ok == false ? "Problem" : line.ok == true ? "Working" : "Not set up")?
            .withSymbolConfiguration(.init(pointSize: 9, weight: .regular))
        serviceDot.contentTintColor = line.ok == false ? .systemRed : line.ok == true ? .systemGreen : .tertiaryLabelColor
        if addressField.currentEditor() == nil { addressField.stringValue = own?.address ?? "" }
        keyField.placeholderString = own?.address != nil ? "Saved in the Keychain" : "ort_…"
        removeButton.isHidden = own?.address == nil
        let rows = workspaceRows(here: workspacesHere(), remote: workspacesRemote())
        var views: [NSView] = rows.map { settingsRow($0.name, note: settingsNote($0.place)) }
        if rows.isEmpty {
            views = [settingsRow("No workspace takes calls", note: settingsNote("orch Companion works on its own: recordings and transcripts stay on this Mac."))]
        }
        let t = targets()
        goesTo.target = self
        goesTo.action = #selector(pickGoesTo)
        setPopUpTitles(goesTo, ["Ask on Each Call"] + t.map { shortTitle($0.name, 34) })  // equal titles stay apart
        goesToIds = [""] + t.map(\.id)
        let saved = UserDefaults.standard.string(forKey: defaultWorkspaceKey) ?? ""
        goesTo.selectItem(at: goesToIds.firstIndex(of: saved) ?? 0)
        goesTo.isEnabled = !t.isEmpty
        views.append(settingsRow("Send new calls to", control: goesTo))
        workspaceBox.set(views)
        permissionNote.stringValue = microphoneAllowed() ? "✓ Microphone" : "Microphone not allowed yet"
        versionTitle.stringValue = "Version \(companionVersion)"
        updates.stringValue = updateStatus()
    }

    func make() -> NSWindow {
        let w = NSWindow(contentRect: NSRect(x: 0, y: 0, width: settingsWidth, height: 600), styleMask: [.titled, .closable],
                         backing: .buffered, defer: false)
        w.title = "orch Companion Settings"
        w.isReleasedWhenClosed = false
        for (s, a) in [(askSwitch, #selector(toggleAsk)), (startSwitch, #selector(toggleStart)),
                       (calendarSwitch, #selector(toggleCalendar)), (hotkeySwitch, #selector(toggleHotkey)),
                       (summarySwitch, #selector(toggleSummary))] {
            s.target = self; s.action = a
        }
        askSwitch.setAccessibilityLabel("Ask when a call starts")
        startSwitch.setAccessibilityLabel("Start orch Companion with my Mac")
        calendarSwitch.setAccessibilityLabel("Name meetings from my calendar")
        hotkeySwitch.setAccessibilityLabel("Record Now shortcut")
        summarySwitch.setAccessibilityLabel("Summary and to-dos on the ticket")
        let calls = SettingsBox([
            settingsRow("Ask when a call starts", note: settingsNote("Nothing is recorded until you say everyone agreed."), control: askSwitch),
            settingsRow("Start orch Companion with my Mac", control: startSwitch),
            settingsRow("Name meetings from my calendar", note: calendarNote, control: calendarSwitch),
            settingsRow("Record Now shortcut  \(recordHotkeyWords)", note: hotkeyNote, control: hotkeySwitch),
            settingsRow("Summary and to-dos on the ticket", note: settingsNote(summaryWords), control: summarySwitch),
        ])
        serviceTitle.font = .systemFont(ofSize: 13)
        serviceTitle.lineBreakMode = .byTruncatingMiddle
        let check = NSButton(title: "Check Connection", target: self, action: #selector(checkNow))
        let serviceRow = settingsRow("", note: serviceDetail, lead: serviceDot, control: check)
        // the row's own title is the service: swap the empty title for serviceTitle
        if let words = (serviceRow as? NSStackView)?.arrangedSubviews.dropFirst().first as? NSStackView,
           let empty = words.arrangedSubviews.first {
            words.removeArrangedSubview(empty); empty.removeFromSuperview(); words.insertArrangedSubview(serviceTitle, at: 0)
            serviceTitle.setContentCompressionResistancePriority(.defaultLow, for: .horizontal)
        }
        addressField.placeholderString = "https://transcription.example.org"
        addressField.lineBreakMode = .byTruncatingMiddle
        let save = NSButton(title: "Save", target: self, action: #selector(saveService))
        save.keyEquivalent = "\r"
        removeButton.target = self
        removeButton.action = #selector(removeService)
        serviceProblem.textColor = .systemRed
        serviceProblem.isHidden = true
        let keyRow = settingsFieldRow("Key", keyField, NSStackView(views: [save, removeButton]))
        let transcription = SettingsBox([serviceRow, settingsFieldRow("Address", addressField), keyRow])
        let perm = NSButton(title: "Open…", target: self, action: #selector(permissions))
        let checkUpdate = NSButton(title: "Check Now", target: self, action: #selector(checkUpdate))
        let versionRow = settingsRow("", note: updates, control: checkUpdate)
        if let words = (versionRow as? NSStackView)?.arrangedSubviews.first as? NSStackView, let empty = words.arrangedSubviews.first {
            words.removeArrangedSubview(empty); empty.removeFromSuperview(); words.insertArrangedSubview(versionTitle, at: 0)
        }
        let mac = SettingsBox([settingsRow("Permissions", note: permissionNote, control: perm), versionRow])
        let sections = [
            settingsSection("Calls", calls),
            settingsSection("Transcription", transcription,
                            note: "Recordings are sent encrypted to this address. A workspace with its own service uses that one for its calls."),
            settingsSection("Workspaces", workspaceBox,
                            note: "The card still shows where a call goes before anything is recorded; you can choose Only This Mac there."),
            settingsSection("About", mac),
            settingsSection("Meetings That Always Go to One Place", rulesBox,
                            note: "Everyone still has to agree each time. Change the ticket on the card the next time the meeting starts."),
        ]
        let problemLine = serviceProblem
        let all = NSStackView(views: [sections[0], sections[1], problemLine, sections[2], sections[4], sections[3]])
        all.orientation = .vertical
        all.alignment = .leading
        all.spacing = 20
        all.edgeInsets = NSEdgeInsets(top: 20, left: 24, bottom: 24, right: 24)
        for s in sections { s.widthAnchor.constraint(equalTo: all.widthAnchor, constant: -48).isActive = true }
        // fixed width like the Mac's own settings: a long name is cut in its row, never widens the window
        all.widthAnchor.constraint(equalToConstant: settingsWidth).isActive = true
        w.contentView = all
        w.center()
        return w
    }

    @objc func saveService() {
        guard let own else { return }
        let problem = own.save(address: addressField.stringValue, key: keyField.stringValue)
        serviceProblem.stringValue = problem ?? ""
        serviceProblem.isHidden = problem == nil
        if problem == nil { keyField.stringValue = ""; onServiceChanged?() }
        refresh()
    }

    @objc func removeService() {
        own?.remove()
        addressField.stringValue = ""
        keyField.stringValue = ""
        serviceProblem.stringValue = ""
        onServiceChanged?()
        refresh()
    }

    @objc func pickGoesTo() {
        let i = goesTo.indexOfSelectedItem
        guard i >= 0, i < goesToIds.count else { return }
        UserDefaults.standard.set(goesToIds[i], forKey: defaultWorkspaceKey)
    }

    @objc func toggleAsk() { onAsk?(askSwitch.state == .on) }
    @objc func toggleStart() { setStartWithMac(startSwitch.state == .on); refresh() }
    @objc func toggleHotkey() {
        UserDefaults.standard.set(hotkeySwitch.state == .on, forKey: recordHotkeyKey)
        onHotkey?(hotkeySwitch.state == .on)
        refresh()
    }
    @objc func toggleCalendar() {
        let on = calendarSwitch.state == .on
        UserDefaults.standard.set(on, forKey: calendarNamesKey)
        guard on, let calendar, !calendar.allowed else { refresh(); onCalendar?(); return }
        calendar.ask { [weak self] _ in self?.refresh(); self?.onCalendar?() }
    }
    @objc func toggleSummary() { UserDefaults.standard.set(summarySwitch.state == .on, forKey: summaryKey); refresh() }

    /// One row per rule (feature 6): the meeting, where it goes, a menu to send it to another workspace, Remove.
    func refreshRules() {
        shownRules = rulesHome.map(readRules) ?? []
        ruleTargets = targets()
        var rows: [NSView] = []
        for (i, r) in shownRules.enumerated() {
            let pop = NSPopUpButton(frame: .zero, pullsDown: false)
            // items one by one, each with its id: two workspaces with the same short name stay two items
            var items = ruleTargets.map { ($0.id, shortTitle($0.name, 18)) }
            if !items.contains(where: { $0.0 == r.workspace }) { items.append((r.workspace, shortTitle(r.workspaceName, 18) + " (not running)")) }
            for (id, name) in items {
                let it = NSMenuItem(title: name, action: nil, keyEquivalent: ""); it.representedObject = id
                pop.menu?.addItem(it)
            }
            pop.selectItem(at: items.firstIndex { $0.0 == r.workspace } ?? 0)
            pop.tag = i; pop.target = self; pop.action = #selector(ruleMoved(_:))
            pop.widthAnchor.constraint(equalToConstant: 170).isActive = true
            pop.setAccessibilityLabel("Where “\(r.title)” goes")
            let remove = NSButton(title: "Remove", target: self, action: #selector(ruleRemoved(_:)))
            remove.tag = i
            remove.setAccessibilityLabel("Remove the rule for “\(r.title)”")
            let controls = settingsControls([pop, remove])
            // the menu names the workspace; the note says which ticket
            let ticket = r.ticket.map { "On \($0)" } ?? (r.newTicket ? "A new ticket each time" : "No ticket")
            rows.append(settingsRow(r.title, note: settingsNote(ticket, width: settingsWidth - 330), control: controls))
        }
        if rows.isEmpty {
            rows = [settingsRow("None yet", note: settingsNote(rulesEmptyWords, width: settingsWidth - 80))]
        }
        rulesBox.set(rows)
    }

    @objc func ruleMoved(_ p: NSPopUpButton) {
        guard let home = rulesHome, shownRules.indices.contains(p.tag), let id = p.selectedItem?.representedObject as? String,
              let t = ruleTargets.first(where: { $0.id == id }) else { return }
        var r = shownRules[p.tag]
        guard t.id != r.workspace else { return }
        // a ticket belongs to its workspace: in another workspace it goes on no ticket until one is chosen on the card
        r.workspace = t.id; r.workspaceName = String(oneLine(t.name).prefix(120)); r.ticket = nil
        writeRules(home, rulesWith(shownRules, r))
        refresh()
    }

    @objc func ruleRemoved(_ b: NSButton) {
        guard let home = rulesHome, shownRules.indices.contains(b.tag) else { return }
        writeRules(home, rulesWithout(shownRules, shownRules[b.tag]))
        refresh()
    }

    @objc func permissions() { onPermissions?() }
    @objc func checkNow() { onCheck?() }
    @objc func checkUpdate() { onCheckUpdate?() }

    /// Draws the window into a picture without showing it (--render-settings).
    func render(_ out: String, dark: Bool = false) -> Bool {
        let w = make()
        goesTo.target = self
        goesTo.action = #selector(pickGoesTo)
        refresh()
        guard let v = w.contentView, let frame = v.superview else { return false }
        frame.appearance = NSAppearance(named: dark ? .darkAqua : .aqua)
        v.layoutSubtreeIfNeeded()
        w.setContentSize(v.fittingSize)
        frame.layoutSubtreeIfNeeded()
        guard let rep = frame.bitmapImageRepForCachingDisplay(in: frame.bounds) else { return false }
        frame.cacheDisplay(in: frame.bounds, to: rep)
        guard let png = rep.representation(using: .png, properties: [:]) else { return false }
        return (try? png.write(to: URL(fileURLWithPath: out))) != nil
    }
}

/// Settings "Send new calls to": a workspace id, or "" = ask on each call.
let defaultWorkspaceKey = "defaultWorkspace"

/// The workspace the record card offers first (ORCH-3045, owner: "if we connect to workspace it just means the
/// workspace gets them automatically"): the one named in Settings; else the only workspace that takes calls;
/// else none (the card starts on Only this Mac and the person chooses). Pure, checked by --selftest.
func cardDefault(saved: String?, offered: [String]) -> String {
    if let s = saved, !s.isEmpty, offered.contains(s) { return s }
    return offered.count == 1 ? offered[0] : ""
}

func settingsSelftest() -> Int {
    var failed = 0
    let menu = NSPopUpButton(frame: .zero, pullsDown: false), last = NSButton(title: "Remove", target: nil, action: nil)
    menu.addItem(withTitle: "Kundenprojekte Zü…")
    menu.widthAnchor.constraint(equalToConstant: 170).isActive = true
    let short = settingsRow("Weekly sync", note: settingsNote("A new ticket each time", width: settingsWidth - 330), control: settingsControls([menu, last]))
    let box = SettingsBox()
    box.set([short])
    box.widthAnchor.constraint(equalToConstant: settingsWidth - 48).isActive = true
    box.layoutSubtreeIfNeeded()
    let gap = short.bounds.maxX - last.convert(last.bounds, to: short).maxX
    if gap > 24 { failed += 1; print("FAIL a row's buttons end \(gap) before its right edge") }
    func check(_ ok: Bool, _ what: String) { if !ok { failed += 1; print("FAIL \(what)") } }
    check(serviceLine(own: nil, serviceFrom: "Pilatus", problem: nil).detail.contains("Pilatus"), "service named by workspace")
    check(serviceLine(own: nil, serviceFrom: nil, problem: nil) == (nil, "Not set up yet", "Recordings stay on this Mac until a transcription service is set up."), "no service: kept")
    check(serviceLine(own: "https://t.example.org/x", serviceFrom: nil, problem: nil).title == "t.example.org", "own service named by its host")
    let bad = serviceLine(own: "https://t.example.org", serviceFrom: nil, problem: "The service did not answer.")
    check(bad.ok == false && bad.detail.hasPrefix("The service did not answer."), "a failing service is named with its problem")
    check(workspaceRows(here: [], remote: []).isEmpty, "no workspace: no rows")
    check(workspaceRows(here: ["Pilatus"], remote: ["Kistler"]).map { "\($0.name)|\($0.place)" }
          == ["Pilatus|On this Mac", "Kistler|On another computer"], "one row per workspace")
    check(hotkeyWords(on: true, registered: false).contains("Another app"), "a taken shortcut says so")
    check(cardDefault(saved: nil, offered: ["a"]) == "a", "one workspace: it gets new calls")
    check(cardDefault(saved: nil, offered: ["a", "b"]) == "", "several, none named: Only this Mac first")
    check(cardDefault(saved: "b", offered: ["a", "b"]) == "b", "the named workspace")
    check(cardDefault(saved: "gone", offered: ["a", "b"]) == "", "a named workspace that is gone: none")
    check(cardDefault(saved: nil, offered: []) == "", "no workspace: Only this Mac")
    check(calendarWords(on: true, refused: true).contains("System Settings"), "calendar refused: where to turn it on")
    check(!calendarWords(on: false, refused: true).contains("System Settings"), "calendar off: no alarm")
    print(failed == 0 ? "ok   Settings words" : "FAIL settings")
    return failed
}
