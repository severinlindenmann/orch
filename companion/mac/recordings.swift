// ORCH-3045: one place to read and listen to recordings. Decrypted audio stays in memory.
import AppKit
import AVFoundation

private let recordingSampleLimit = 3 * 60 * 60 * 16000

/// Starts are sample offsets on the original recording timeline, including pauses.
func mixTracks(_ parts: [(start: UInt64, pcm: [Int16])], into output: inout [Int16]) {
    for part in parts {
        guard part.start < UInt64(recordingSampleLimit) else { continue }
        let start = Int(part.start)
        let count = min(part.pcm.count, recordingSampleLimit - start)
        guard count > 0 else { continue }
        if output.count < start + count { output.append(contentsOf: repeatElement(0, count: start + count - output.count)) }
        for i in 0..<count { output[start + i] = Int16(clamping: Int(output[start + i]) + Int(part.pcm[i])) }
    }
}

func recordingStateLines(_ m: Meeting, names: [String: String], problem: String? = nil) -> [String] {
    let transcript: String
    switch m.transcript {
    case "done": transcript = "Transcript ready"
    case "failed": transcript = "No transcript could be made"
    case "none": transcript = "No transcript yet"
    default:
        let reason = (problem ?? "").split(whereSeparator: { $0.isWhitespace }).joined(separator: " ")
        transcript = reason.isEmpty ? "Transcript in progress" : "Transcript waits: " + String(reason.prefix(90)) + (reason.count > 90 ? "…" : "")
    }
    var sharing: String
    if let remote = m.sentTo { sharing = "Sent to \(remote)" }
    else if let to = m.remote, m.transcript == "done", let p = m.sendProblem, !p.isEmpty {
        // a transcript that could not be sent to another computer says why until a later try goes through (ORCH-5635)
        sharing = "Not sent to \(to) yet: " + String(p.prefix(70)) + (p.count > 70 ? "…" : "")
    }
    else if let ticket = m.delivered { sharing = "On \(ticket)" }
    else if let id = m.workspaces.first, m.transcript == "done", let p = m.problem, !p.isEmpty {
        // a failed delivery says why until a later try goes through (ORCH-3432)
        sharing = "Not on \(names[id] ?? m.remote ?? "the workspace") yet: " + String(p.prefix(70)) + (p.count > 70 ? "…" : "")
    }
    else if let id = m.workspaces.first { sharing = "Goes to \(names[id] ?? m.remote ?? "workspace")" }
    else { sharing = "Only on this Mac" }
    // feature 6: it went there by itself, because of "Always for this meeting"
    if m.byRule && sharing != "Only on this Mac" { sharing += " · always for this meeting" }
    return ["Saved · \(m.minutes) min", transcript, sharing]
}

/// The mark a recording gets in the menu and the list (draft A): only for a problem or work in progress.
func recordingMark(_ m: Meeting) -> String? {
    switch m.transcript {
    case "failed": return "exclamationmark.triangle"
    case "waiting": return "clock"
    default: return nil
    }
}

/// The day group a recording sits in (Recordings draft A): Today, Yesterday, the weekday and date within a week,
/// else Earlier. Pure, checked by --selftest.
func recordingDay(_ d: Date, now: Date = Date()) -> String {
    let cal = Calendar.current
    if cal.isDate(d, inSameDayAs: now) { return "Today" }
    if let y = cal.date(byAdding: .day, value: -1, to: now), cal.isDate(d, inSameDayAs: y) { return "Yesterday" }
    let days = cal.dateComponents([.day], from: cal.startOfDay(for: d), to: cal.startOfDay(for: now)).day ?? 99
    if days >= 0 && days < 7 { let f = DateFormatter(); f.dateFormat = "EEEE d MMMM"; return f.string(from: d) }
    return "Earlier"
}

/// The one grey line under a recording's name in the list: time, length, and the one thing to know (a problem,
/// work in progress, only on this Mac) or else the app. Pure, checked by --selftest.
func recordingRowLine(_ m: Meeting, day: String) -> String {
    let f = DateFormatter(); f.dateFormat = day == "Earlier" ? "EEE d MMM HH:mm" : "HH:mm"
    let state: String
    switch m.transcript {
    case "failed": state = "no transcript"
    case "waiting": state = "transcript in progress"
    default: state = m.workspaces.isEmpty && m.sentTo == nil && m.delivered == nil ? "only on this Mac" : m.app == inPersonApp ? "in person" : m.app
    }
    return "\(f.string(from: m.started)) · \(minutesWords(m.minutes)) · \(state)"
}

/// Search in every transcript (feature 4): the words around the first match, with the line's time ("00:18 … the
/// longer version for Müller + Söhne follows …"); nil when the text does not contain it. Pure, --selftest.
func searchSnippet(_ markdown: String, _ query: String, around: Int = 28) -> String? {
    let q = query.trimmingCharacters(in: .whitespaces)
    guard !q.isEmpty else { return nil }
    for line in markdown.components(separatedBy: "\n")
    where !line.hasPrefix("# ") && line != recordedOnCall && line != recordedInPerson {
        guard let r = line.range(of: q, options: [.caseInsensitive, .diacriticInsensitive]) else { continue }
        var stamp = ""
        var text = line
        if line.hasPrefix("**"), let end = line.range(of: ":**") {
            stamp = String(line[line.index(line.startIndex, offsetBy: 2)..<end.lowerBound]).split(separator: " ").first.map(String.init) ?? ""
            text = String(line[end.upperBound...]).trimmingCharacters(in: .whitespaces)
        }
        guard let m = text.range(of: q, options: [.caseInsensitive, .diacriticInsensitive]) else { _ = r; continue }
        let before = text[..<m.lowerBound], after = text[m.upperBound...]
        // from the first whole word in reach; what stands right before the match stays joined to it (the match can
        // be inside a word), and a word longer than the reach is kept as far as it goes
        let near = before.suffix(around)
        let words = near.firstIndex(of: " ").map { near[$0...].drop(while: { $0 == " " }) } ?? near
        let head = before.count > around ? "… " + words : String(before)
        let tail = after.count > around ? String(after.prefix(around)) + " …" : String(after)
        return (stamp.isEmpty ? "" : stamp + " ") + head + text[m] + tail
    }
    return nil
}

/// The seconds a transcript line starts at, from its head ("00:18 Others", "1:02:03 You"); nil for other lines.
func lineSeconds(_ head: String) -> Double? {
    guard let stamp = head.split(separator: " ").first else { return nil }
    let parts = stamp.split(separator: ":").map { Int($0) }
    guard parts.count >= 2, parts.count <= 3, parts.allSatisfy({ $0 != nil }) else { return nil }
    return Double(parts.reduce(0) { $0 * 60 + $1! })
}

/// The playback speeds (feature 3) and how they read.
let playbackSpeeds: [Float] = [1, 1.25, 1.5, 2]
func speedWords(_ s: Float) -> String { s == Float(Int(s)) ? "\(Int(s))×" : "\(s)×" }
let playbackSpeedKey = "playbackSpeed"

/// The selected row: the accent colour while the window is in front, else grey (drawn here so it also shows in
/// --render-recordings pictures).
private final class RecordingRow: NSTableRowView {
    override func drawSelection(in dirtyRect: NSRect) {
        (isEmphasized ? NSColor.selectedContentBackgroundColor : NSColor.unemphasizedSelectedContentBackgroundColor).setFill()
        NSBezierPath(roundedRect: bounds.insetBy(dx: 8, dy: 1), xRadius: 6, yRadius: 6).fill()
    }
}

/// A recording's cell: on the accent colour its words turn white.
private final class RecordingCell: NSTableCellView {
    var labels: [NSTextField] = []
    override var backgroundStyle: NSView.BackgroundStyle {
        didSet {
            let on = backgroundStyle == .emphasized
            for (i, l) in labels.enumerated() where l.attributedStringValue.length > 0 {
                l.textColor = on ? (i == 0 ? .white : NSColor.white.withAlphaComponent(0.85)) : (i == 0 ? .labelColor : .secondaryLabelColor)
            }
        }
    }
}

/// The box of a transcript that failed or waits: a light red, rounded background (follows light and dark).
private final class ProblemBox: NSView {
    override func draw(_ dirtyRect: NSRect) {
        NSColor.systemRed.withAlphaComponent(0.12).setFill()
        NSBezierPath(roundedRect: bounds, xRadius: 8, yRadius: 8).fill()
    }
}

private final class RecordingsBackground: NSView {
    override func draw(_ dirtyRect: NSRect) {
        NSColor.windowBackgroundColor.setFill()
        dirtyRect.fill()
    }
}

/// The text view of a transcript: a click on a line plays the recording from there (feature 3).
private final class TranscriptText: NSTextView {
    var onLine: ((Double) -> Void)?
    override func mouseDown(with event: NSEvent) {
        let p = convert(event.locationInWindow, from: nil)
        super.mouseDown(with: event)  // returns on mouse up; a drag selects text and plays nothing
        guard event.clickCount == 1, selectedRange().length == 0,
              let lm = layoutManager, let tc = textContainer, let ts = textStorage, ts.length > 0 else { return }
        let at = NSPoint(x: p.x - textContainerOrigin.x, y: p.y - textContainerOrigin.y)
        var fraction: CGFloat = 0
        let i = lm.characterIndex(for: at, in: tc, fractionOfDistanceBetweenInsertionPoints: &fraction)
        if i < ts.length, let secs = ts.attribute(.orchLineStart, at: i, effectiveRange: nil) as? Double { onLine?(secs) }
    }
}

extension NSAttributedString.Key {
    /// The start (in seconds) of the transcript line this text belongs to.
    static let orchLineStart = NSAttributedString.Key("orchLineStart")
}

private enum RecordingsEntry { case day(String), meeting(Meeting, snippet: String?) }

final class RecordingsWindow: NSObject, NSTableViewDataSource, NSTableViewDelegate, NSWindowDelegate, NSSearchFieldDelegate,
    NSToolbarDelegate {
    var list: () -> [Meeting] = { [] }
    var names: () -> [String: String] = { [:] }
    var keys: KeyStore = KeychainStore()
    var onDelete: ((Meeting) -> Void)?
    var onTryAgain: (() -> Void)?
    var onCheckConnection: (() -> Void)?
    private(set) var window: NSWindow?
    private var meetings: [Meeting] = []
    private var entries: [RecordingsEntry] = []
    private var selected: String?
    private var problems: [String: String] = [:]
    /// Every transcript's text for the search, kept while its file does not change.
    private var texts: [String: (Date, String)] = [:]
    private var markdown: String?
    private let table = NSTableView()
    private let detail = NSView()
    private let empty = NSTextField(wrappingLabelWithString: "No recordings yet. When a call starts, orch Companion asks whether to record it.")
    private let title = NSTextField(wrappingLabelWithString: "")
    private let facts = NSTextField(labelWithString: "")
    private let whereTo = NSTextField(labelWithString: "")
    private let text = TranscriptText()
    private let search = NSSearchField()
    private let play = NSButton()
    private let slider = NSSlider(value: 0, minValue: 0, maxValue: 1, target: nil, action: nil)
    private let time = NSTextField(labelWithString: "0:00 / 0:00")
    private let speed = NSPopUpButton(frame: .zero, pullsDown: false)
    private let status = NSTextField(labelWithString: "")
    /// Feature 5: Summary | Transcript, shown when the workspace wrote a summary; "Add to KEY" for its to-dos.
    private let tabs = NSSegmentedControl(labels: ["Summary", "Transcript"], trackingMode: .selectOne, target: nil, action: nil)
    private let summaryBar = NSStackView()
    private let addTodos = NSButton(title: "", target: nil, action: nil)
    private var showSummary = true
    private var shownSummary: MeetingSummary?
    var onAddTodos: ((Meeting, @escaping (String?) -> Void) -> Void)?
    private let problemBox = ProblemBox()
    private let problemTitle = NSTextField(labelWithString: "")
    private let problemText = NSTextField(wrappingLabelWithString: "")
    private let retry = NSButton(title: "Try Again", target: nil, action: nil)
    private let copy = NSButton(title: "Copy Transcript", target: nil, action: nil)
    private let save = NSButton(title: "Save a Copy…", target: nil, action: nil)
    private let more = NSPopUpButton(frame: .zero, pullsDown: true)
    private var player: AVAudioPlayer?
    private var timer: Timer?
    private var generation = UUID()
    private var loading = false
    private let audioQueue = DispatchQueue(label: "orch.companion.playback", qos: .userInitiated)
    fileprivate var preview = false
    fileprivate var previewTexts: [String: String] = [:]
    private var meeting: Meeting? { meetings.first { $0.id == selected } }
    private var query: String { search.stringValue.trimmingCharacters(in: .whitespaces) }

    func show(select id: String? = nil) {
        build()
        if let id, id != selected { stop(); selected = id; search.stringValue = ""; status.stringValue = "" }
        reload()
        updateText()
        NSApp.activate(ignoringOtherApps: true)
        window?.makeKeyAndOrderFront(nil)
    }

    func reload() {
        guard window != nil else { return }
        let old = selected
        meetings = list().sorted { $0.started > $1.started }
        // read with the list on the background queue (a transcript.json can be 20 MB): nothing parsed here
        problems = [:]
        for m in meetings { problems[m.id] = m.transcriptProblem }
        rebuildEntries()
        let shown = entries.compactMap { e -> String? in if case .meeting(let m, _) = e { return m.id }; return nil }
        if !shown.contains(where: { $0 == selected }) { selected = shown.first ?? (query.isEmpty ? nil : selected) }
        if old != selected { stop() }
        table.reloadData()
        selectRow()
        detail.isHidden = meetings.isEmpty
        table.enclosingScrollView?.isHidden = meetings.isEmpty
        empty.isHidden = !meetings.isEmpty
        displaySelection(reset: old != selected)
    }

    /// The text of a recording's transcript, for the search (feature 4): read once, again only when it changed.
    private func transcriptText(_ m: Meeting) -> String {
        if preview { return previewTexts[m.id] ?? "" }
        let url = m.dir.appendingPathComponent("transcript.md")
        let mod = (try? url.resourceValues(forKeys: [.contentModificationDateKey]).contentModificationDate) ?? .distantPast
        if let (at, t) = texts[m.id], at == mod { return t }
        let t = (try? String(contentsOf: url, encoding: .utf8)) ?? ""
        texts[m.id] = (mod, t)
        return t
    }

    /// The list: grouped by day; with a search, only the recordings whose name, people or transcript contain it.
    private func rebuildEntries() {
        entries = []
        let q = query
        var hits = 0
        var lastDay: String?
        var rows: [RecordingsEntry] = []
        for m in meetings {
            var snippet: String?
            if !q.isEmpty {
                let inName = (meetingTitle(m) + " " + m.people.joined(separator: " "))
                    .range(of: q, options: [.caseInsensitive, .diacriticInsensitive]) != nil
                snippet = searchSnippet(transcriptText(m), q)
                guard inName || snippet != nil else { continue }
                hits += 1
            }
            let day = recordingDay(m.started)
            if q.isEmpty && day != lastDay { rows.append(.day(day)); lastDay = day }
            rows.append(.meeting(m, snippet: snippet))
        }
        if !q.isEmpty {
            entries.append(.day(hits == 0 ? "No recording mentions “\(q)”"
                                : hits == 1 ? "1 recording mentions “\(q)”" : "\(hits) recordings mention “\(q)”"))
        }
        entries += rows
    }

    private func selectRow() {
        if let i = entries.firstIndex(where: { if case .meeting(let m, _) = $0 { return m.id == selected }; return false }) {
            table.selectRowIndexes(IndexSet(integer: i), byExtendingSelection: false)
            table.scrollRowToVisible(i)
        } else {
            table.deselectAll(nil)
        }
    }

    fileprivate func build() {
        guard window == nil else { return }
        let w = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 900, height: 600),
                         styleMask: [.titled, .closable, .miniaturizable, .resizable, .fullSizeContentView],
                         backing: .buffered, defer: false)
        w.title = "Recordings"; w.sharingType = .none; w.isReleasedWhenClosed = false; w.delegate = self
        w.contentMinSize = NSSize(width: 760, height: 460)
        // the window's size never follows a long name: the name wraps instead (draft A)
        w.contentMaxSize = NSSize(width: 4000, height: 4000)
        let bar = NSToolbar(identifier: "orchRecordings")
        bar.delegate = self; bar.displayMode = .iconOnly; bar.allowsUserCustomization = false
        w.toolbar = bar; w.toolbarStyle = .unified
        w.center()
        if !preview { w.setFrameAutosaveName("orchRecordings") }
        let root = RecordingsBackground(); w.contentView = root; window = w
        let column = NSTableColumn(identifier: NSUserInterfaceItemIdentifier("recording"))
        column.width = 260; table.addTableColumn(column); table.headerView = nil
        table.style = .plain
        table.backgroundColor = .clear
        table.selectionHighlightStyle = .regular
        table.intercellSpacing = NSSize(width: 0, height: 2)
        table.delegate = self; table.dataSource = self; table.allowsEmptySelection = true
        table.setAccessibilityLabel("Recordings")
        let left = NSScrollView(); left.documentView = table; left.hasVerticalScroller = true; left.drawsBackground = false
        let divider = NSBox(); divider.boxType = .separator
        for v in [left, divider, detail, empty] { v.translatesAutoresizingMaskIntoConstraints = false; root.addSubview(v) }
        empty.alignment = .center
        let top = root.safeAreaLayoutGuide.topAnchor
        NSLayoutConstraint.activate([
            left.leadingAnchor.constraint(equalTo: root.leadingAnchor), left.topAnchor.constraint(equalTo: top), left.bottomAnchor.constraint(equalTo: root.bottomAnchor), left.widthAnchor.constraint(equalToConstant: 290),
            divider.leadingAnchor.constraint(equalTo: left.trailingAnchor), divider.widthAnchor.constraint(equalToConstant: 1), divider.topAnchor.constraint(equalTo: top), divider.bottomAnchor.constraint(equalTo: root.bottomAnchor),
            detail.leadingAnchor.constraint(equalTo: divider.trailingAnchor), detail.trailingAnchor.constraint(equalTo: root.trailingAnchor), detail.topAnchor.constraint(equalTo: top), detail.bottomAnchor.constraint(equalTo: root.bottomAnchor),
            empty.centerXAnchor.constraint(equalTo: root.centerXAnchor), empty.centerYAnchor.constraint(equalTo: root.centerYAnchor), empty.widthAnchor.constraint(lessThanOrEqualToConstant: 560)
        ])
        // the name wraps (up to three lines), never widens the window
        title.font = .boldSystemFont(ofSize: 20); title.maximumNumberOfLines = 3; title.lineBreakMode = .byWordWrapping
        title.cell?.truncatesLastVisibleLine = true
        title.setContentCompressionResistancePriority(.defaultLow, for: .horizontal)
        facts.font = .systemFont(ofSize: 12); facts.textColor = .secondaryLabelColor; facts.lineBreakMode = .byTruncatingTail
        whereTo.font = .systemFont(ofSize: 12); whereTo.textColor = .secondaryLabelColor; whereTo.lineBreakMode = .byTruncatingTail
        for l in [facts, whereTo] { l.setContentCompressionResistancePriority(.defaultLow, for: .horizontal) }
        time.font = .monospacedDigitSystemFont(ofSize: 11, weight: .regular)
        time.textColor = .secondaryLabelColor
        time.setContentCompressionResistancePriority(.required, for: .horizontal)
        play.bezelStyle = .circular; play.imagePosition = .imageOnly; play.target = self; play.action = #selector(togglePlayback)
        setPlayImage(playing: false)
        slider.target = self; slider.action = #selector(seek); slider.isContinuous = true; slider.setAccessibilityLabel("Recording position")
        speed.addItems(withTitles: playbackSpeeds.map(speedWords))
        speed.target = self; speed.action = #selector(pickSpeed); speed.setAccessibilityLabel("Playback speed")
        speed.selectItem(at: playbackSpeeds.firstIndex(of: UserDefaults.standard.float(forKey: playbackSpeedKey)) ?? 0)
        speed.toolTip = "Playback speed"
        let audio = NSStackView(views: [play, slider, time, speed]); audio.spacing = 12
        // a transcript that could not be made: one clear box with the reason and Try Again (draft A)
        problemTitle.font = .boldSystemFont(ofSize: 13)
        problemText.font = .systemFont(ofSize: 12); problemText.textColor = .secondaryLabelColor
        let warn = NSImageView(image: NSImage(systemSymbolName: "exclamationmark.triangle", accessibilityDescription: "Problem") ?? NSImage())
        warn.contentTintColor = .systemRed
        retry.target = self; retry.action = #selector(tryAgain); retry.keyEquivalent = "\r"
        let checkButton = NSButton(title: "Check Connection", target: self, action: #selector(checkConnection))
        let words = NSStackView(views: [problemTitle, problemText]); words.orientation = .vertical; words.alignment = .leading; words.spacing = 2
        problemText.preferredMaxLayoutWidth = 320
        for v in [problemText, problemTitle, words] as [NSView] { v.setContentCompressionResistancePriority(.defaultLow, for: .horizontal) }
        for v in [retry, checkButton, warn] as [NSView] { v.setContentHuggingPriority(.required, for: .horizontal); v.setContentCompressionResistancePriority(.required, for: .horizontal) }
        let row = NSStackView(views: [warn, words, retry, checkButton]); row.spacing = 12; row.alignment = .centerY
        row.edgeInsets = NSEdgeInsets(top: 12, left: 14, bottom: 12, right: 14)
        row.translatesAutoresizingMaskIntoConstraints = false; problemBox.addSubview(row)
        NSLayoutConstraint.activate([row.leadingAnchor.constraint(equalTo: problemBox.leadingAnchor), row.trailingAnchor.constraint(equalTo: problemBox.trailingAnchor),
                                     row.topAnchor.constraint(equalTo: problemBox.topAnchor), row.bottomAnchor.constraint(equalTo: problemBox.bottomAnchor)])
        text.isEditable = false; text.isVerticallyResizable = true; text.isHorizontallyResizable = false
        text.autoresizingMask = [.width]; text.textContainer?.widthTracksTextView = true
        text.maxSize = NSSize(width: CGFloat.greatestFiniteMagnitude, height: CGFloat.greatestFiniteMagnitude)
        text.textContainerInset = NSSize(width: 0, height: 12); text.drawsBackground = false
        text.onLine = { [weak self] secs in self?.playFrom(secs) }
        text.setAccessibilityHelp("Click a line to hear it")
        let scroll = NSScrollView(); scroll.documentView = text; scroll.hasVerticalScroller = true; scroll.drawsBackground = false
        let line = NSBox(); line.boxType = .separator
        status.font = .systemFont(ofSize: 11); status.textColor = .secondaryLabelColor
        tabs.target = self; tabs.action = #selector(pickTab); tabs.selectedSegment = 0
        tabs.setAccessibilityLabel("Summary or transcript")
        addTodos.target = self; addTodos.action = #selector(addTodosPressed); addTodos.bezelStyle = .rounded
        addTodos.keyEquivalent = ""
        let foot = NSTextField(wrappingLabelWithString: "Written by the workspace's own helper, never by orch Companion. The to-dos become checks only when you add them.")
        foot.font = .systemFont(ofSize: 11); foot.textColor = .secondaryLabelColor
        foot.setContentCompressionResistancePriority(.defaultLow, for: .horizontal)
        addTodos.setContentHuggingPriority(.required, for: .horizontal)
        addTodos.setContentCompressionResistancePriority(.required, for: .horizontal)
        summaryBar.setViews([addTodos, foot], in: .leading); summaryBar.spacing = 12; summaryBar.alignment = .centerY
        let stack = NSStackView(views: [title, facts, whereTo, audio, problemBox, tabs, line, scroll, summaryBar, status])
        stack.orientation = .vertical; stack.alignment = .leading; stack.spacing = 8
        stack.setCustomSpacing(16, after: whereTo); stack.setCustomSpacing(16, after: audio); stack.setCustomSpacing(12, after: problemBox)
        stack.translatesAutoresizingMaskIntoConstraints = false; detail.addSubview(stack)
        NSLayoutConstraint.activate([stack.leadingAnchor.constraint(equalTo: detail.leadingAnchor, constant: 28), stack.trailingAnchor.constraint(equalTo: detail.trailingAnchor, constant: -28), stack.topAnchor.constraint(equalTo: detail.topAnchor, constant: 20), stack.bottomAnchor.constraint(equalTo: detail.bottomAnchor, constant: -16)])
        for v in [title, facts, whereTo, audio, problemBox, line, scroll, summaryBar, status] { v.widthAnchor.constraint(equalTo: stack.widthAnchor).isActive = true }
        scroll.heightAnchor.constraint(greaterThanOrEqualToConstant: 100).isActive = true
        search.placeholderString = "Search"; search.delegate = self
        search.setAccessibilityLabel("Search names and every transcript")
        search.toolTip = "Search names and every transcript"
        copy.target = self; copy.action = #selector(copyTranscript); copy.bezelStyle = .texturedRounded
        save.target = self; save.action = #selector(saveCopy); save.bezelStyle = .texturedRounded
        more.bezelStyle = .texturedRounded; more.setAccessibilityLabel("More")
        more.addItem(withTitle: "")
        more.item(at: 0)?.image = NSImage(systemSymbolName: "ellipsis", accessibilityDescription: "More")
        more.addItem(withTitle: "Show in Finder"); more.lastItem?.target = self; more.lastItem?.action = #selector(showInFinder)
        more.addItem(withTitle: "Delete…"); more.lastItem?.target = self; more.lastItem?.action = #selector(askDelete)
    }

    // MARK: toolbar: Copy Transcript, Save a Copy…, "…" (Show in Finder, Delete…), Search (draft A)

    private static let ids: [NSToolbarItem.Identifier] = [.init("copy"), .init("save"), .init("more"), .init("search")]
    func toolbarDefaultItemIdentifiers(_ toolbar: NSToolbar) -> [NSToolbarItem.Identifier] { [.flexibleSpace] + Self.ids }
    func toolbarAllowedItemIdentifiers(_ toolbar: NSToolbar) -> [NSToolbarItem.Identifier] { [.flexibleSpace] + Self.ids }
    func toolbar(_ toolbar: NSToolbar, itemForItemIdentifier id: NSToolbarItem.Identifier, willBeInsertedIntoToolbar flag: Bool) -> NSToolbarItem? {
        if id.rawValue == "search" {
            let s = NSSearchToolbarItem(itemIdentifier: id); s.searchField = search; s.preferredWidthForSearchField = 240
            return s
        }
        let item = NSToolbarItem(itemIdentifier: id)
        item.view = id.rawValue == "copy" ? copy : id.rawValue == "save" ? save : more
        item.label = id.rawValue == "copy" ? "Copy Transcript" : id.rawValue == "save" ? "Save a Copy…" : "More"
        return item
    }

    // MARK: list

    func numberOfRows(in tableView: NSTableView) -> Int { entries.count }
    func tableView(_ tableView: NSTableView, rowViewForRow row: Int) -> NSTableRowView? {
        let r = RecordingRow(); r.selectionHighlightStyle = .regular; return r
    }
    func tableView(_ tableView: NSTableView, isGroupRow row: Int) -> Bool { if case .day = entries[row] { return true }; return false }
    func tableView(_ tableView: NSTableView, shouldSelectRow row: Int) -> Bool { if case .meeting = entries[row] { return true }; return false }
    func tableView(_ tableView: NSTableView, heightOfRow row: Int) -> CGFloat {
        guard case .meeting(let m, let snippet) = entries[row] else { return 28 }
        let name = NSAttributedString(string: meetingTitle(m), attributes: [.font: NSFont.boldSystemFont(ofSize: 13)])
        let h = name.boundingRect(with: NSSize(width: 222, height: 1000), options: [.usesLineFragmentOrigin]).height
        return (h > 20 ? 36 : 18) + 18 + (snippet == nil ? 0 : 18) + 16
    }
    func tableView(_ tableView: NSTableView, viewFor tableColumn: NSTableColumn?, row: Int) -> NSView? {
        switch entries[row] {
        case .day(let d):
            let l = NSTextField(labelWithString: d)
            l.font = .systemFont(ofSize: 11, weight: .semibold); l.textColor = .secondaryLabelColor
            let cell = NSTableCellView(); cell.addSubview(l); l.translatesAutoresizingMaskIntoConstraints = false
            NSLayoutConstraint.activate([l.leadingAnchor.constraint(equalTo: cell.leadingAnchor, constant: 14), l.centerYAnchor.constraint(equalTo: cell.centerYAnchor)])
            return cell
        case .meeting(let m, let snippet):
            let name = NSTextField(wrappingLabelWithString: meetingTitle(m))
            name.font = .boldSystemFont(ofSize: 13); name.maximumNumberOfLines = 2; name.lineBreakMode = .byWordWrapping
            name.preferredMaxLayoutWidth = 222
            name.toolTip = meetingTitle(m)
            name.cell?.truncatesLastVisibleLine = true
            let line = NSTextField(labelWithString: recordingRowLine(m, day: recordingDay(m.started)))
            line.font = .systemFont(ofSize: 12); line.textColor = .secondaryLabelColor; line.lineBreakMode = .byTruncatingTail
            var views: [NSView] = [name, line]
            if let snippet {
                let s = NSMutableAttributedString(string: snippet, attributes: [.font: NSFont.systemFont(ofSize: 11), .foregroundColor: NSColor.secondaryLabelColor])
                let r = (snippet as NSString).range(of: query, options: [.caseInsensitive, .diacriticInsensitive])
                if r.location != NSNotFound { s.addAttributes([.font: NSFont.boldSystemFont(ofSize: 11), .foregroundColor: NSColor.labelColor], range: r) }
                let one = NSMutableParagraphStyle(); one.lineBreakMode = .byTruncatingTail
                s.addAttribute(.paragraphStyle, value: one, range: NSRange(location: 0, length: s.length))
                let l = NSTextField(labelWithAttributedString: s); l.lineBreakMode = .byTruncatingTail; l.usesSingleLineMode = true
                l.maximumNumberOfLines = 1
                views.append(l)
            }
            let stack = NSStackView(views: views); stack.orientation = .vertical; stack.alignment = .leading; stack.spacing = 2
            let mark = NSImageView()
            if let symbol = recordingMark(m) {
                mark.image = NSImage(systemSymbolName: symbol, accessibilityDescription: m.transcript == "failed" ? "No transcript" : "In progress")
                mark.contentTintColor = m.transcript == "failed" ? .systemRed : .secondaryLabelColor
            }
            let cell = RecordingCell()
            cell.labels = views.compactMap { $0 as? NSTextField }
            for v in [mark, stack] as [NSView] { v.translatesAutoresizingMaskIntoConstraints = false; cell.addSubview(v) }
            NSLayoutConstraint.activate([
                mark.leadingAnchor.constraint(equalTo: cell.leadingAnchor, constant: 14), mark.widthAnchor.constraint(equalToConstant: 16),
                mark.topAnchor.constraint(equalTo: cell.topAnchor, constant: 9),
                stack.leadingAnchor.constraint(equalTo: mark.trailingAnchor, constant: 8), stack.trailingAnchor.constraint(equalTo: cell.trailingAnchor, constant: -8),
                stack.topAnchor.constraint(equalTo: cell.topAnchor, constant: 8)])
            for v in views { v.widthAnchor.constraint(equalTo: stack.widthAnchor).isActive = true }
            return cell
        }
    }
    func tableViewSelectionDidChange(_ notification: Notification) {
        guard entries.indices.contains(table.selectedRow), case .meeting(let m, _) = entries[table.selectedRow] else { return }
        guard m.id != selected else { return }
        selected = m.id; stop(); displaySelection(reset: false)
    }

    // MARK: detail

    private func displaySelection(reset: Bool) {
        guard let m = meeting else { stop(); return }
        if reset { showSummary = true }
        title.stringValue = meetingTitle(m)
        title.toolTip = meetingTitle(m)
        let app = m.app == inPersonApp ? "In person" : m.app
        facts.stringValue = "\(app) · \(meetingWhen(m.started)) · \(minutesWords(m.minutes))"
            + (peopleWords(m.people).map { " · with \($0)" } ?? "")
        facts.toolTip = m.people.isEmpty ? nil : "People invited: " + m.people.joined(separator: ", ")
        let lines = recordingStateLines(m, names: names(), problem: problems[m.id])
        whereTo.stringValue = lines[2]
        whereTo.toolTip = lines[2]
        let previous = markdown
        markdown = try? String(contentsOf: m.dir.appendingPathComponent("transcript.md"), encoding: .utf8)
        if markdown == nil, let object = readObject(m.dir.appendingPathComponent("transcript.json")) { markdown = transcriptMarkdown(object) }
        if preview && markdown == nil && m.transcript == "done" { markdown = previewTexts[m.id] }
        if reset { status.stringValue = "" }
        // a summary that just came, or its to-dos just added, is shown at once
        let summaryChanged = m.summary != shownSummary
        shownSummary = m.summary
        if reset || previous != markdown || markdown == nil || summaryChanged { updateText() }
        copy.isEnabled = markdown != nil; save.isEnabled = markdown != nil
        tabs.isHidden = m.summary == nil
        tabs.selectedSegment = showsSummary ? 0 : 1
        if let s = m.summary {
            addTodos.title = s.added ? "Added to \(s.ticket)" : "Add to \(s.ticket)"
            addTodos.isEnabled = !s.added && onAddTodos != nil
            addTodos.toolTip = s.added ? "The to-dos are checks on \(s.ticket)." : "Makes each to-do a check on \(s.ticket)."
        }
        summaryBar.isHidden = !showsSummary || (m.summary?.todos.isEmpty ?? true)
        // one clear box when the transcript failed or waits for a reason (draft A); never as plain red text
        let failed = m.transcript == "failed"
        let waits = m.transcript == "waiting" && problems[m.id] != nil
        problemBox.isHidden = !(failed || waits)
        problemTitle.stringValue = failed ? "The transcript could not be made." : "The transcript waits."
        problemText.stringValue = (failed ? problems[m.id] ?? "The transcription service did not finish it." : problems[m.id] ?? "")
            + " Your recording is safe on this Mac."
        if player == nil && !loading { slider.doubleValue = 0; slider.isEnabled = false; time.stringValue = "0:00 / \(duration(Double(m.minutes * 60)))" }
    }

    private func updateText() {
        guard let m = meeting else { return }
        // a failed or waiting transcript says so once, in its box; nothing repeats it below
        let boxed = m.transcript == "failed" || (m.transcript == "waiting" && problems[m.id] != nil)
        let fallback = boxed ? "" : recordingStateLines(m, names: names(), problem: problems[m.id])[1] + ". The recording is kept on this Mac."
        if showsSummary, let s = m.summary {
            text.textStorage?.setAttributedString(renderSummary(s))
            return
        }
        let rendered = NSMutableAttributedString(attributedString: renderTranscript(markdown ?? fallback, title: false))
        let q = query
        var first: NSRange?
        if !q.isEmpty {
            let source = rendered.string as NSString
            var range = NSRange(location: 0, length: source.length)
            while range.length > 0 {
                let match = source.range(of: q, options: [.caseInsensitive, .diacriticInsensitive], range: range)
                if match.location == NSNotFound { break }
                rendered.addAttribute(.backgroundColor, value: NSColor.findHighlightColor, range: match)
                if first == nil { first = match }
                range = NSRange(location: NSMaxRange(match), length: source.length - NSMaxRange(match))
            }
        }
        text.textStorage?.setAttributedString(rendered)
        if let first { text.scrollRangeToVisible(first) }
    }
    /// Typing in Search filters the list from what is already read (transcript texts are kept while unchanged).
    func controlTextDidChange(_ obj: Notification) {
        let old = selected
        rebuildEntries()
        let shown = entries.compactMap { e -> String? in if case .meeting(let m, _) = e { return m.id }; return nil }
        if !shown.contains(where: { $0 == selected }), let first = shown.first { selected = first }
        if old != selected { stop() }
        table.reloadData()
        selectRow()
        displaySelection(reset: false)
        updateText()
    }

    // MARK: playback: play, click a line to hear it, speed (feature 3)

    private func duration(_ seconds: Double) -> String { let s = max(0, Int(seconds)); return s >= 3600 ? String(format: "%d:%02d:%02d", s / 3600, s / 60 % 60, s % 60) : String(format: "%d:%02d", s / 60, s % 60) }
    private func setPlayImage(playing: Bool) {
        play.image = NSImage(systemSymbolName: playing ? "pause.fill" : "play.fill", accessibilityDescription: playing ? "Pause" : "Play")
        play.setAccessibilityLabel(playing ? "Pause" : "Play")
    }
    private func stop() {
        generation = UUID(); loading = false; player?.stop(); player = nil; timer?.invalidate(); timer = nil
        setPlayImage(playing: false); play.isEnabled = true; slider.isEnabled = false
    }
    func windowWillClose(_ notification: Notification) { stop() }
    private var currentSpeed: Float { let i = speed.indexOfSelectedItem; return playbackSpeeds.indices.contains(i) ? playbackSpeeds[i] : 1 }
    @objc private func pickSpeed() {
        UserDefaults.standard.set(currentSpeed, forKey: playbackSpeedKey)
        player?.rate = currentSpeed
    }
    @objc private func togglePlayback() {
        if let player {
            if player.isPlaying { player.pause() } else { if player.currentTime >= player.duration { player.currentTime = 0 }; player.rate = currentSpeed; player.play() }
            tick(); return
        }
        open { $0.play() }
    }
    /// A click on a transcript line: plays the recording from that line's time.
    private func playFrom(_ secs: Double) {
        if let player {
            player.currentTime = min(secs, max(0, player.duration - 0.1)); player.rate = currentSpeed
            if !player.isPlaying { player.play() }
            tick(); return
        }
        open { p in p.currentTime = min(secs, max(0, p.duration - 0.1)); p.play() }
    }
    /// Reads both tracks (decrypted in memory only), mixes them and hands the player to `then`.
    private func open(then: @escaping (AVAudioPlayer) -> Void) {
        guard !loading, let m = meeting else { return }
        loading = true; play.isEnabled = false; status.stringValue = "Opening recording…"
        let token = generation; let keys = self.keys
        audioQueue.async { [weak self] in
            var pcm: [Int16] = []
            var good = true
            if let key = keys.get(m.id) {
                for track in [Track.me, .others] {
                    let result = readTrack(m.dir.appendingPathComponent(track.file), key: key, expect: track) { start, samples in
                        mixTracks([(start, samples)], into: &pcm)
                    }
                    if !["complete", "cut off"].contains(result["state"] as? String ?? "") { good = false }
                }
            } else { good = false }
            let audio = good && !pcm.isEmpty ? try? AVAudioPlayer(data: wav(pcm)) : nil
            DispatchQueue.main.async {
                guard let self, self.generation == token else { return }
                self.loading = false; self.play.isEnabled = true
                guard let audio else { self.status.stringValue = "Could not open the recording. Press Play to try again."; return }
                audio.enableRate = true; audio.rate = self.currentSpeed
                self.player = audio; self.slider.maxValue = audio.duration; self.slider.isEnabled = true
                self.status.stringValue = audio.duration >= 10800 ? "Playback is limited to the first 3 hours." : "Click a line to hear it."
                then(audio); self.tick()
                self.timer = Timer.scheduledTimer(withTimeInterval: 0.25, repeats: true) { [weak self] _ in self?.tick() }
            }
        }
    }
    private func tick() {
        guard let player else { return }
        setPlayImage(playing: player.isPlaying)
        slider.doubleValue = player.currentTime
        time.stringValue = "\(duration(player.currentTime)) / \(duration(player.duration))"
    }
    @objc private func seek() { player?.currentTime = slider.doubleValue; tick() }

    // MARK: actions

    @objc private func copyTranscript() {
        guard let markdown else { return }; NSPasteboard.general.clearContents(); NSPasteboard.general.setString(markdown, forType: .string)
        status.stringValue = "Transcript copied."
    }
    @objc private func saveCopy() {
        guard let m = meeting, let markdown, let window else { return }
        let panel = NSSavePanel(); panel.nameFieldStringValue = "\(meetingTitle(m)).md".replacingOccurrences(of: "/", with: "-")
        panel.beginSheetModal(for: window) { [weak self] result in
            guard result == .OK, let url = panel.url else { return }
            do { try markdown.write(to: url, atomically: true, encoding: .utf8); self?.status.stringValue = "Transcript saved." }
            catch { self?.status.stringValue = "Could not save the transcript. Choose another folder." }
        }
    }
    @objc private func showInFinder() {
        guard let m = meeting else { return }; let md = m.dir.appendingPathComponent("transcript.md")
        NSWorkspace.shared.activateFileViewerSelecting([FileManager.default.fileExists(atPath: md.path) ? md : m.dir])
    }
    @objc private func tryAgain() { onTryAgain?(); status.stringValue = "Trying again…"; reload() }
    /// The summary shows unless the person picked Transcript, or searches (the hits are in the transcript).
    private var showsSummary: Bool { showSummary && meeting?.summary != nil && query.isEmpty }
    @objc private func pickTab() { showSummary = tabs.selectedSegment == 0; displaySelection(reset: false); updateText() }
    @objc private func addTodosPressed() {
        guard let m = meeting, let add = onAddTodos else { return }
        addTodos.isEnabled = false
        status.stringValue = "Adding the to-dos…"
        add(m) { [weak self] problem in
            self?.status.stringValue = problem ?? "The to-dos are checks on \(m.summary?.ticket ?? "the ticket") now."
            self?.reload()
        }
    }
    @objc private func checkConnection() { onCheckConnection?() }
    @objc private func askDelete() {
        guard let m = meeting, let window else { return }
        let alert = NSAlert(); alert.messageText = "Delete this recording and its transcript from this Mac?"
        alert.informativeText = "Copies already on a ticket or in a workspace stay there."
        alert.addButton(withTitle: "Keep It"); alert.addButton(withTitle: "Delete")
        alert.buttons.last?.hasDestructiveAction = true
        alert.beginSheetModal(for: window) { [weak self] result in
            guard result == .alertSecondButtonReturn, let self else { return }
            self.stop(); self.onDelete?(m); self.reload()
        }
    }

    fileprivate func searchFor(_ q: String) { search.stringValue = q; controlTextDidChange(Notification(name: NSControl.textDidChangeNotification)) }

    /// Draws the window into a picture without showing it (--render-recordings): `select` picks a row, `query`
    /// fills the search.
    fileprivate func picture(_ out: String, dark: Bool) -> Bool {
        guard let w = window, let frame = w.contentView?.superview else { return false }
        frame.appearance = NSAppearance(named: dark ? .darkAqua : .aqua)
        w.setFrame(NSRect(x: 0, y: 0, width: 960, height: 620), display: false)
        frame.layoutSubtreeIfNeeded()
        guard let rep = frame.bitmapImageRepForCachingDisplay(in: frame.bounds) else { return false }
        frame.cacheDisplay(in: frame.bounds, to: rep)
        guard let data = rep.representation(using: .png, properties: [:]) else { return false }
        return FileManager.default.createFile(atPath: out, contents: data)
    }
}

func recordingsSelftest() -> Int {
    var failed = 0
    func check(_ ok: Bool, _ name: String) { print("\(ok ? "ok  " : "FAIL") \(name)"); if !ok { failed += 1 } }
    var mixed: [Int16] = []
    mixTracks([(2, [100, 32000, -32000]), (3, [1000, -1000])], into: &mixed)
    check(mixed == [0, 0, 100, 32767, -32768], "recordings mixing: offset, overlap, both clamps")
    mixTracks([(UInt64.max, [1]), (UInt64(recordingSampleLimit), [1])], into: &mixed)
    check(mixed.count == 5, "recordings mixing: offsets past 3 hours ignored")
    let m = Meeting(id: "test", dir: URL(fileURLWithPath: "/nonexistent"), app: "Teams", started: Date(), minutes: 24, transcript: "done", workspaces: [], ticket: nil, newTicket: false, delivered: nil, problem: nil)
    check(recordingStateLines(m, names: [:]) == ["Saved · 24 min", "Transcript ready", "Only on this Mac"], "recordings: saved, ready, local")
    let waiting = Meeting(id: "wait", dir: m.dir, app: "Zoom", started: m.started, minutes: 32, transcript: "waiting", workspaces: ["a"], ticket: nil, newTicket: false, delivered: nil, problem: "delivery error")
    check(recordingStateLines(waiting, names: ["a": "Pilatus"], problem: "No internet")[1...] == ["Transcript waits: No internet", "Goes to Pilatus"], "recordings: transcript problem and chosen workspace")
    check(recordingStateLines(waiting, names: [:])[1] == "Transcript in progress", "recordings: delivery problem is not transcript problem")
    let bad = Meeting(id: "bad", dir: m.dir, app: "Teams", started: m.started, minutes: 1, transcript: "failed", workspaces: [], ticket: "ORCH-1", newTicket: false, delivered: "ORCH-1", problem: nil)
    check(recordingStateLines(bad, names: [:])[1...] == ["No transcript could be made", "On ORCH-1"], "recordings: failed and delivered")
    let stuck = Meeting(id: "stuck", dir: m.dir, app: "Teams", started: m.started, minutes: 5, transcript: "done", workspaces: ["a"], ticket: "PIL-9", newTicket: false, delivered: nil, problem: "There is no ticket PIL-9.")
    check(recordingStateLines(stuck, names: ["a": "Pilatus"])[2] == "Not on Pilatus yet: There is no ticket PIL-9.", "recordings: a failed delivery says why")
    let none = Meeting(id: "none", dir: m.dir, app: "Teams", started: m.started, minutes: 0, transcript: "none", workspaces: [], ticket: nil, newTicket: false, delivered: nil, problem: nil)
    check(recordingStateLines(none, names: [:])[1] == "No transcript yet", "recordings: no transcript")
    check(recordingStateLines(waiting, names: [:], problem: String(repeating: "x", count: 100))[1].hasSuffix("…"), "recordings: long wait reason shortened")
    let now = Date()
    check(recordingDay(now, now: now) == "Today" && recordingDay(now.addingTimeInterval(-86400), now: now) == "Yesterday"
          && recordingDay(now.addingTimeInterval(-30 * 86400), now: now) == "Earlier", "recordings grouped by day")
    var long = m; long.name = String(repeating: "Quartalsplanung ", count: 10)
    check(recordingRowLine(bad, day: "Today").hasSuffix("· 1 min · no transcript"), "list line: failed says no transcript")
    check(recordingRowLine(long, day: "Today").hasSuffix("· 24 min · only on this Mac"), "list line: only on this Mac")
    check(recordingRowLine(waiting, day: "Today").hasSuffix("transcript in progress"), "list line: in progress")
    check(recordingMark(bad) == "exclamationmark.triangle" && recordingMark(m) == nil, "only a problem gets a mark")
    let md = "# Teams call\n\n**00:18 Others:** The longer version for Müller + Söhne follows once the numbers are checked.\n\n**1:02:03 You:** ok"
    let snip = searchSnippet(md, "muller") ?? ""
    check(snip == "00:18 The longer version for Müller + Söhne follows once the nu …"
          && searchSnippet(String(repeating: "word ", count: 20) + "Müller", "müller")?.hasPrefix("… ") == true, "search in every transcript: snippet, umlauts (\(snip))")
    check(searchSnippet(md, "Teams") == nil && searchSnippet(md, "") == nil, "search skips the title line and empty words")
    // a match inside a word keeps the word whole, also when nothing before it has a space
    let inWord = searchSnippet("**00:01 You:** We talked for a very long time about the Quartalsplanung", "planung") ?? ""
    check(inWord == "00:01 … time about the Quartalsplanung", "search: a match inside a word is not split (\(inWord))")
    let noSpace = searchSnippet(String(repeating: "a", count: 40) + "planung", "planung") ?? ""
    check(noSpace == "… " + String(repeating: "a", count: 28) + "planung", "search: a long word before the match stays (\(noSpace))")
    // Companion's own sentence under the title is in every transcript: nobody said it, so it is no match
    let own = [transcriptMarkdown(["state": "done", "app": "Teams", "minutes": 1, "lines": [["start": 1.0, "who": "me", "text": "Hello."]]]) ?? "",
               transcriptMarkdown(["state": "done", "app": inPersonApp, "minutes": 1, "lines": [["start": 1.0, "who": "me", "text": "Hello."]]]) ?? ""]
    check(own.allSatisfy { searchSnippet($0, "microphone") == nil && searchSnippet($0, "orch Companion") == nil }
          && own.allSatisfy { searchSnippet($0, "hello") != nil }, "search: Companion's own sentence is not what was said")
    check(lineSeconds("00:18 Others") == 18 && lineSeconds("1:02:03 You") == 3723 && lineSeconds("Room") == nil, "line start for click to hear")
    let rendered = renderTranscript(md, title: false)
    let at = (rendered.string as NSString).range(of: "follows").location
    check(rendered.attribute(.orchLineStart, at: at, effectiveRange: nil) as? Double == 18, "a click on a line knows its time")
    check(speedWords(1.5) == "1.5×" && speedWords(2) == "2×" && playbackSpeeds.contains(1.5), "playback speeds")
    var sent = bad; sent.sentTo = "Pilatus"
    check(recordingStateLines(sent, names: [:])[2] == "Sent to Pilatus", "recordings: sent remote")
    var ruled = waiting; ruled.byRule = true
    check(recordingStateLines(ruled, names: ["a": "Pilatus"])[2] == "Goes to Pilatus · always for this meeting", "where it went names the rule")
    var local = m; local.byRule = true
    check(recordingStateLines(local, names: [:])[2] == "Only on this Mac", "a rule never shows for one kept on this Mac")
    let sum = MeetingSummary(ticket: "ALTY-60", summary: "Draft on Monday.", decided: ["Draft on Monday."], todos: ["Anna: send it"])
    let shown = renderSummary(sum).string
    check(shown.contains("Decided\n•\tDraft on Monday.") && shown.contains("To-dos\n☐\tAnna: send it"), "summary shown with its to-dos")
    var added = sum; added.added = true
    check(renderSummary(added).string.contains("☑\tAnna: send it"), "added to-dos are ticked")
    check(summaryRecord(["ok": true, "summary": "x\ny", "decided": [], "todos": ["a", " "]], ticket: "T-1")?["todos"] as? [String] == ["a"]
          && summaryRecord(["ok": true, "summary": "", "decided": [], "todos": []], ticket: "T-1") == nil
          && summaryRecord(["ok": false], ticket: "T-1") == nil, "summary.json only from a usable answer")
    return failed
}

/// --render-recordings <out.png> [--select N] [--search WORDS] [--dark]: the window with sample recordings (long
/// names, every state, three days), for the PR's pictures and review.
func renderRecordings(_ out: String, select: Int = 0, query: String = "", dark: Bool = false) -> Bool {
    _ = NSApplication.shared
    let controller = RecordingsWindow(); controller.preview = true
    let now = Date()
    let cal = Calendar.current
    func at(_ daysAgo: Int, _ h: Int, _ m: Int) -> Date {
        cal.date(bySettingHour: h, minute: m, second: 0, of: cal.date(byAdding: .day, value: -daysAgo, to: now) ?? now) ?? now
    }
    let base = URL(fileURLWithPath: "/nonexistent")
    var rows: [Meeting] = [
        Meeting(id: "s0", dir: base.appendingPathComponent("s0"), app: "Teams", started: at(1, 15, 0), minutes: 187, transcript: "done",
                workspaces: ["a"], ticket: "ALTY-60", newTicket: false, delivered: nil, problem: nil),
        Meeting(id: "s1", dir: base.appendingPathComponent("s1"), app: "Teams", started: at(1, 10, 1), minutes: 56, transcript: "failed",
                workspaces: [], ticket: nil, newTicket: false, delivered: nil, problem: nil),
        Meeting(id: "s2", dir: base.appendingPathComponent("s2"), app: "Zoom", started: at(1, 9, 0), minutes: 30, transcript: "done",
                workspaces: ["b"], ticket: nil, newTicket: false, delivered: nil, problem: nil),
        Meeting(id: "s3", dir: base.appendingPathComponent("s3"), app: "Zoom", started: at(2, 20, 15), minutes: 32, transcript: "waiting",
                workspaces: ["a"], ticket: nil, newTicket: false, delivered: nil, problem: nil),
        Meeting(id: "s4", dir: base.appendingPathComponent("s4"), app: inPersonApp, started: at(2, 14, 30), minutes: 11, transcript: "done",
                workspaces: [], ticket: nil, newTicket: false, delivered: nil, problem: nil),
        Meeting(id: "s5", dir: base.appendingPathComponent("s5"), app: "Google Meet", started: at(9, 11, 0), minutes: 42, transcript: "done",
                workspaces: ["a"], ticket: nil, newTicket: false, delivered: "PIL-12", problem: nil),
    ]
    rows[0].name = "Quartalsplanung Q1 2027: Vertrieb, Marketing und Kundenprojekte Süd – Abstimmung mit Müller + Söhne AG"
    rows[0].people = ["Anna Müller", "Jonas Keller", "Priya Shah", "Beat Huber", "Lea Frei"]
    rows[0].sentTo = "Kundenprojekte Zürich – Vertrieb & Marketing Süd (geteilt mit Müller + Söhne AG)"
    rows[2].name = "Wöchentlicher Jour fixe Qualitätssicherung Übersee"
    rows[2].byRule = true  // feature 6: went to Kistler because of "Always for this meeting"
    rows[5].name = "Angebot Müller + Söhne: zweite Runde"
    rows[5].summary = MeetingSummary(ticket: "PIL-12", summary: "The first draft goes out on Monday. The longer version for Müller + Söhne follows once the numbers for the south region are checked.",
                                     decided: ["First draft goes out on Monday.", "The English version is sent along."],
                                     todos: ["Severin: check the numbers for the south region", "Anna: send the English version"])
    controller.onAddTodos = { _, done in done(nil) }
    controller.list = { rows }
    controller.names = { ["a": "Kundenprojekte Zürich – Vertrieb & Marketing Süd", "b": "Kistler Instrumente AG"] }
    let sample = "**00:00 You:** Shall we start with next week’s calls?\n\n**00:18 Others:** Yes. The first draft is ready. We can send it on Monday, and the longer version for Müller + Söhne follows once the numbers for the south region are checked.\n\n**01:04 You:** Good. I’ll check the numbers this afternoon.\n\n**02:32 Others:** I’ll send you the English version as well.\n\n**03:06 You:** Thanks. Let’s keep the next call short."
    controller.previewTexts = ["s0": sample, "s2": "**00:05 Others:** Kistler needs the report by Friday.\n\n**12:40 You:** I’ll ask Frau Müller about the offer.",
                               "s4": "**00:02 You:** Welcome everyone.", "s5": "**00:10 Others:** Hello."]
    controller.build()
    controller.show(select: rows[min(max(select, 0), rows.count - 1)].id)
    controller.window?.orderOut(nil)
    if !query.isEmpty { controller.searchFor(query) }
    return controller.picture(out, dark: dark)
}

/// Feature 5: the summary as styled text: the short summary, "Decided", "To-dos" (a box before each, ticked once
/// they are checks on the ticket).
func renderSummary(_ s: MeetingSummary) -> NSAttributedString {
    let out = NSMutableAttributedString()
    let body: [NSAttributedString.Key: Any] = [.font: NSFont.systemFont(ofSize: 13), .foregroundColor: NSColor.labelColor]
    let head: [NSAttributedString.Key: Any] = [.font: NSFont.boldSystemFont(ofSize: 13), .foregroundColor: NSColor.labelColor]
    let para = NSMutableParagraphStyle(); para.paragraphSpacing = 6; para.headIndent = 18
    para.tabStops = [NSTextTab(textAlignment: .left, location: 18)]
    func block(_ title: String, _ lines: [String], mark: String) {
        guard !lines.isEmpty else { return }
        out.append(NSAttributedString(string: title + "\n", attributes: head))
        for l in lines {
            let start = out.length
            out.append(NSAttributedString(string: "\(mark)\t\(l)\n", attributes: body))
            out.addAttribute(.paragraphStyle, value: para, range: NSRange(location: start, length: out.length - start))
        }
        out.append(NSAttributedString(string: "\n", attributes: body))
    }
    if !s.summary.isEmpty { out.append(NSAttributedString(string: s.summary + "\n\n", attributes: body)) }
    block("Decided", s.decided, mark: "•")
    block("To-dos", s.todos, mark: s.added ? "☑" : "☐")
    return out
}

/// The small Markdown Companion writes (# title, **bold** prefix) as styled text. Each spoken line carries its start
/// time (.orchLineStart), so a click on it can play the recording from there (feature 3).
func renderTranscript(_ md: String, title: Bool = true) -> NSAttributedString {
    let out = NSMutableAttributedString()
    let para = NSMutableParagraphStyle(); para.headIndent = 110; para.paragraphSpacing = 8
    para.tabStops = [NSTextTab(textAlignment: .left, location: 110)]
    let body: [NSAttributedString.Key: Any] = [.font: NSFont.systemFont(ofSize: 13), .foregroundColor: NSColor.labelColor]
    for line in md.components(separatedBy: "\n") {
        if line.hasPrefix("# ") {
            if title {
                out.append(NSAttributedString(string: String(line.dropFirst(2)) + "\n",
                                              attributes: [.font: NSFont.boldSystemFont(ofSize: 18),
                                                           .foregroundColor: NSColor.labelColor]))
            }
        } else if line.hasPrefix("**"), let end = line.range(of: ":**") {
            let head = String(line[line.index(line.startIndex, offsetBy: 2)..<end.lowerBound])
            let start = out.length
            out.append(NSAttributedString(string: head + "\t", attributes: [
                .font: NSFont.monospacedDigitSystemFont(ofSize: 12, weight: .semibold),
                .foregroundColor: head.hasSuffix("You") || head.hasSuffix("Room") ? NSColor.labelColor : NSColor.controlAccentColor]))
            out.append(NSAttributedString(string: String(line[end.upperBound...]).trimmingCharacters(in: .whitespaces) + "\n",
                                          attributes: body))
            let r = NSRange(location: start, length: out.length - start)
            out.addAttribute(.paragraphStyle, value: para, range: r)
            if let secs = lineSeconds(head) {
                out.addAttribute(.orchLineStart, value: secs, range: r)
                out.addAttribute(.cursor, value: NSCursor.pointingHand, range: r)
            }
        } else if !line.isEmpty || !title {
            if !line.isEmpty { out.append(NSAttributedString(string: line + "\n", attributes: body)) }
        } else {
            out.append(NSAttributedString(string: "\n", attributes: body))
        }
    }
    return out
}
