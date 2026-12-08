// orch Companion: the Settings window (ORCH-3045, draft A picked by the owner on 4 Dec 2026: "a tiny menu and a
// place for everything"). What used to fill the menu (start with the Mac, permissions, the connection check, the
// update line, the workspaces on another computer) lives here; the menu keeps only what a person does during a
// call and the newest recordings.

import AppKit
import Foundation

/// One Settings section: a small bold heading over its rows.
func settingsSection(_ title: String, _ rows: [NSView]) -> NSStackView {
    let h = NSTextField(labelWithString: title)
    h.font = .boldSystemFont(ofSize: 13)
    let s = NSStackView(views: [h] + rows)
    s.orientation = .vertical
    s.alignment = .leading
    s.spacing = 6
    return s
}

/// A grey note under a row, wrapping at the window's width.
func settingsNote(_ text: String) -> NSTextField {
    let t = NSTextField(wrappingLabelWithString: text)
    t.font = .systemFont(ofSize: 11)
    t.textColor = .secondaryLabelColor
    t.preferredMaxLayoutWidth = 380
    return t
}

/// What the Settings window says about where transcripts are made (pure, checked by --selftest).
func transcriptionWords(own: String?, serviceFrom: String?, problem: String?) -> String {
    var out: String
    if let o = own, let h = URL(string: o)?.host { out = "Recordings are sent encrypted to \(h) for their transcript." }
    else if let w = serviceFrom { out = "Transcripts are made by the transcription service \(w) set up." }
    else { out = "Not set up yet. Recordings stay on this Mac until it is." }
    if let w = serviceFrom, own != nil { out += " Calls for \(w) use the service \(w) set up." }
    if let p = problem { out += "\n" + p }
    return out
}

/// The note under "Name meetings from my calendar" (pure, checked by --selftest).
func calendarWords(on: Bool, refused: Bool) -> String {
    if on && refused {
        return "The Mac does not let orch Companion read your calendar. Turn it on in System Settings, Privacy & Security, Calendars."
    }
    return "A recording gets the title of the event at its time in your Mac's calendars and the names of the people invited, never their addresses."
}

/// The workspaces line: which workspaces on this Mac and on other computers get calls.
func workspacesWords(here: [String], remote: [String]) -> String {
    if here.isEmpty && remote.isEmpty {
        return "No workspace takes calls. orch Companion works on its own: recordings and transcripts stay on this Mac."
    }
    var out: [String] = []
    if !here.isEmpty { out.append("On this Mac: " + here.joined(separator: ", ")) }
    if !remote.isEmpty { out.append("On another computer: " + remote.joined(separator: ", ")) }
    return out.joined(separator: "\n")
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
    var calendar: CalendarNames?
    var onCalendar: (() -> Void)?

    private let askBox = NSButton(checkboxWithTitle: "Ask when a call starts", target: nil, action: nil)
    private let startBox = NSButton(checkboxWithTitle: "Start orch Companion with my Mac", target: nil, action: nil)
    private let calendarBox = NSButton(checkboxWithTitle: "Name meetings from my calendar", target: nil, action: nil)
    private var calendarNote = settingsNote("")
    private var transcription = settingsNote("")
    private let addressField = NSTextField(string: "")
    private let keyField = NSSecureTextField(string: "")
    private let serviceProblem = settingsNote("")
    private let removeButton = NSButton(title: "Remove", target: nil, action: nil)
    private var workspaces = settingsNote("")
    private let goesTo = NSPopUpButton(frame: .zero, pullsDown: false)
    private var goesToIds: [String] = []
    private var updates = settingsNote("")

    func show() {
        if window == nil { window = make() }
        refresh()
        NSApp.activate(ignoringOtherApps: true)
        window?.makeKeyAndOrderFront(nil)
    }

    func refresh() {
        askBox.state = offerCalls() ? .on : .off
        startBox.state = companionStartsWithMac() ? .on : .off
        calendarBox.state = calendarNamesOn() && calendar?.allowed == true ? .on : .off
        calendarNote.stringValue = calendarWords(on: calendarNamesOn(), refused: calendar?.refused == true)
        calendarNote.textColor = calendarNamesOn() && calendar?.refused == true ? .systemRed : .secondaryLabelColor
        transcription.stringValue = transcriptionWords(own: own?.address, serviceFrom: serviceFrom(),
                                                       problem: transcriptProblem())
        if window?.firstResponder != addressField.currentEditor() { addressField.stringValue = own?.address ?? "" }
        keyField.placeholderString = own?.address != nil ? "Kept in the Keychain (enter a new one to change it)" : "ort_…"
        removeButton.isHidden = own?.address == nil
        workspaces.stringValue = workspacesWords(here: workspacesHere(), remote: workspacesRemote())
        let t = targets()
        goesTo.removeAllItems()
        goesTo.addItem(withTitle: "Ask on each call")
        goesTo.addItems(withTitles: t.map(\.name))
        goesToIds = [""] + t.map(\.id)
        let saved = UserDefaults.standard.string(forKey: defaultWorkspaceKey) ?? ""
        goesTo.selectItem(at: goesToIds.firstIndex(of: saved) ?? 0)
        goesTo.isEnabled = !t.isEmpty
        updates.stringValue = updateStatus()
    }

    func make() -> NSWindow {
        let w = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 440, height: 420), styleMask: [.titled, .closable],
                         backing: .buffered, defer: false)
        w.title = "orch Companion Settings"
        w.isReleasedWhenClosed = false
        askBox.target = self; askBox.action = #selector(toggleAsk)
        startBox.target = self; startBox.action = #selector(toggleStart)
        calendarBox.target = self; calendarBox.action = #selector(toggleCalendar)
        let perm = NSButton(title: "Permissions…", target: self, action: #selector(permissions))
        let check = NSButton(title: "Check connection", target: self, action: #selector(checkNow))
        let buttons = NSStackView(views: [perm, check])
        let sections = [
            settingsSection("Calls", [askBox, settingsNote("Nothing is recorded until you say everyone agreed."), startBox,
                                      calendarBox, calendarNote]),
            settingsSection("Transcription", [transcription, serviceForm()]),
            settingsSection("Workspaces", [workspaces, goesToRow(),
                settingsNote("The card still shows where a call goes before anything is recorded; you can choose Only this Mac there.")]),
            settingsSection("This Mac", [buttons, updates]),
        ]
        let all = NSStackView(views: sections)
        all.orientation = .vertical
        all.alignment = .leading
        all.spacing = 18
        all.edgeInsets = NSEdgeInsets(top: 20, left: 24, bottom: 20, right: 24)
        w.contentView = all
        w.center()
        return w
    }

    /// Address and key of the transcription service, entered once (owner 4 Dec 2026).
    func serviceForm() -> NSView {
        addressField.placeholderString = "https://transcription.example.org"
        for f in [addressField, keyField as NSTextField] {
            f.translatesAutoresizingMaskIntoConstraints = false
            f.widthAnchor.constraint(equalToConstant: 280).isActive = true
        }
        let grid = NSGridView(views: [[NSTextField(labelWithString: "Address"), addressField],
                                      [NSTextField(labelWithString: "Key"), keyField]])
        grid.rowSpacing = 6
        grid.column(at: 0).xPlacement = .trailing
        let save = NSButton(title: "Save", target: self, action: #selector(saveService))
        save.keyEquivalent = "\r"
        removeButton.target = self
        removeButton.action = #selector(removeService)
        serviceProblem.textColor = .systemRed
        serviceProblem.isHidden = true
        let buttons = NSStackView(views: [save, removeButton])
        let s = NSStackView(views: [grid, buttons, serviceProblem])
        s.orientation = .vertical
        s.alignment = .leading
        s.spacing = 6
        return s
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

    func goesToRow() -> NSView {
        goesTo.target = self
        goesTo.action = #selector(pickGoesTo)
        return NSStackView(views: [NSTextField(labelWithString: "Send new calls to"), goesTo])
    }

    @objc func pickGoesTo() {
        let i = goesTo.indexOfSelectedItem
        guard i >= 0, i < goesToIds.count else { return }
        UserDefaults.standard.set(goesToIds[i], forKey: defaultWorkspaceKey)
    }

    @objc func toggleAsk() { onAsk?(askBox.state == .on) }
    @objc func toggleStart() { setStartWithMac(startBox.state == .on); refresh() }
    @objc func toggleCalendar() {
        let on = calendarBox.state == .on
        UserDefaults.standard.set(on, forKey: calendarNamesKey)
        guard on, let calendar, !calendar.allowed else { refresh(); onCalendar?(); return }
        calendar.ask { [weak self] _ in self?.refresh(); self?.onCalendar?() }
    }
    @objc func permissions() { onPermissions?() }
    @objc func checkNow() { onCheck?() }

    /// Draws the window into a picture without showing it (--render-settings).
    func render(_ out: String) -> Bool {
        let w = make()
        refresh()
        guard let v = w.contentView else { return false }
        v.appearance = NSAppearance(named: .aqua)
        v.layoutSubtreeIfNeeded()
        w.setContentSize(v.fittingSize)
        v.layoutSubtreeIfNeeded()
        guard let rep = v.bitmapImageRepForCachingDisplay(in: v.bounds) else { return false }
        v.cacheDisplay(in: v.bounds, to: rep)
        // the window's own background, under the controls (cacheDisplay draws only the views)
        let img = NSImage(size: v.bounds.size)
        img.lockFocus()
        NSColor(white: 0.93, alpha: 1).setFill()
        NSRect(origin: .zero, size: v.bounds.size).fill()
        rep.draw(in: NSRect(origin: .zero, size: v.bounds.size))
        img.unlockFocus()
        guard let tiff = img.tiffRepresentation, let full = NSBitmapImageRep(data: tiff),
              let png = full.representation(using: .png, properties: [:]) else { return false }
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
    func check(_ ok: Bool, _ what: String) { if !ok { failed += 1; print("FAIL \(what)") } }
    check(transcriptionWords(own: nil, serviceFrom: "Pilatus", problem: nil).contains("Pilatus"), "service named by workspace")
    check(transcriptionWords(own: nil, serviceFrom: nil, problem: nil).contains("stay on this Mac"), "no service: kept")
    check(transcriptionWords(own: "https://t.example.org", serviceFrom: nil, problem: nil).contains("t.example.org"),
          "own service named by its host")
    check(workspacesWords(here: [], remote: []).contains("works on its own"), "no workspace: on its own")
    check(workspacesWords(here: ["Pilatus"], remote: ["Kistler"]) == "On this Mac: Pilatus\nOn another computer: Kistler",
          "workspaces line")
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
