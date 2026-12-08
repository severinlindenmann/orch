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
    let sharing: String
    if let remote = m.sentTo { sharing = "Sent to \(remote)" }
    else if let ticket = m.delivered { sharing = "On \(ticket)" }
    else if let id = m.workspaces.first, m.transcript == "done", let p = m.problem, !p.isEmpty {
        // a failed delivery says why until a later try goes through (ORCH-3432)
        sharing = "Not on \(names[id] ?? m.remote ?? "the workspace") yet: " + String(p.prefix(70)) + (p.count > 70 ? "…" : "")
    }
    else if let id = m.workspaces.first { sharing = "Goes to \(names[id] ?? m.remote ?? "workspace")" }
    else { sharing = "Only on this Mac" }
    return ["Saved · \(m.minutes) min", transcript, sharing]
}

private final class RecordingRow: NSTableRowView {
    override func drawSelection(in dirtyRect: NSRect) {
        NSColor.unemphasizedSelectedContentBackgroundColor.setFill()
        bounds.fill()
    }
}

private final class RecordingsBackground: NSView {
    override func draw(_ dirtyRect: NSRect) {
        NSColor.windowBackgroundColor.setFill()
        dirtyRect.fill()
    }
}

final class RecordingsWindow: NSObject, NSTableViewDataSource, NSTableViewDelegate, NSWindowDelegate, NSSearchFieldDelegate {
    var list: () -> [Meeting] = { [] }
    var names: () -> [String: String] = { [:] }
    var keys: KeyStore = KeychainStore()
    var onDelete: ((Meeting) -> Void)?
    var onTryAgain: (() -> Void)?
    private(set) var window: NSWindow?
    private var meetings: [Meeting] = []
    private var selected: String?
    private var problems: [String: String] = [:]
    private var markdown: String?
    private let table = NSTableView()
    private let detail = NSView()
    private let empty = NSTextField(wrappingLabelWithString: "No recordings yet. When a call starts, orch Companion asks whether to record it.")
    private let title = NSTextField(labelWithString: "")
    private let facts = NSTextField(labelWithString: "")
    private let text = NSTextView()
    private let search = NSSearchField()
    private let play = NSButton(title: "Play", target: nil, action: nil)
    private let slider = NSSlider(value: 0, minValue: 0, maxValue: 1, target: nil, action: nil)
    private let time = NSTextField(labelWithString: "0:00 / 0:00")
    private let status = NSTextField(labelWithString: "")
    private let copy = NSButton(title: "Copy", target: nil, action: nil)
    private let save = NSButton(title: "Save a copy…", target: nil, action: nil)
    private let retry = NSButton(title: "Try again", target: nil, action: nil)
    private var player: AVAudioPlayer?
    private var timer: Timer?
    private var generation = UUID()
    private var loading = false
    private let audioQueue = DispatchQueue(label: "orch.companion.playback", qos: .userInitiated)
    fileprivate var preview = false
    private var meeting: Meeting? { meetings.first { $0.id == selected } }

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
        problems = [:]
        for m in meetings {
            problems[m.id] = readObject(m.dir.appendingPathComponent("transcript.json"))?["problem"] as? String
        }
        if !meetings.contains(where: { $0.id == selected }) { selected = meetings.first?.id }
        if old != selected { stop() }
        table.reloadData()
        if let i = meetings.firstIndex(where: { $0.id == selected }) { table.selectRowIndexes(IndexSet(integer: i), byExtendingSelection: false) }
        detail.isHidden = meetings.isEmpty
        table.enclosingScrollView?.isHidden = meetings.isEmpty
        empty.isHidden = !meetings.isEmpty
        displaySelection(reset: old != selected)
    }

    fileprivate func build() {
        guard window == nil else { return }
        let w = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 880, height: 560), styleMask: [.titled, .closable, .miniaturizable, .resizable], backing: .buffered, defer: false)
        w.title = "Recordings"; w.sharingType = .none; w.isReleasedWhenClosed = false; w.delegate = self
        w.contentMinSize = NSSize(width: 880, height: 460)
        w.center()
        if !preview { w.setFrameAutosaveName("orchRecordings") }
        let root = RecordingsBackground(); w.contentView = root; window = w
        let column = NSTableColumn(identifier: NSUserInterfaceItemIdentifier("recording"))
        column.width = 280; table.addTableColumn(column); table.headerView = nil
        table.rowHeight = 132; table.intercellSpacing = NSSize(width: 0, height: 0)
        table.delegate = self; table.dataSource = self; table.allowsEmptySelection = false
        table.setAccessibilityLabel("Recordings")
        let left = NSScrollView(); left.documentView = table; left.hasVerticalScroller = true
        let divider = NSBox(); divider.boxType = .separator
        for v in [left, divider, detail, empty] { v.translatesAutoresizingMaskIntoConstraints = false; root.addSubview(v) }
        empty.alignment = .center
        NSLayoutConstraint.activate([
            left.leadingAnchor.constraint(equalTo: root.leadingAnchor), left.topAnchor.constraint(equalTo: root.topAnchor), left.bottomAnchor.constraint(equalTo: root.bottomAnchor), left.widthAnchor.constraint(equalToConstant: 280),
            divider.leadingAnchor.constraint(equalTo: left.trailingAnchor), divider.widthAnchor.constraint(equalToConstant: 1), divider.topAnchor.constraint(equalTo: root.topAnchor), divider.bottomAnchor.constraint(equalTo: root.bottomAnchor),
            detail.leadingAnchor.constraint(equalTo: divider.trailingAnchor), detail.trailingAnchor.constraint(equalTo: root.trailingAnchor), detail.topAnchor.constraint(equalTo: root.topAnchor), detail.bottomAnchor.constraint(equalTo: root.bottomAnchor),
            empty.centerXAnchor.constraint(equalTo: root.centerXAnchor), empty.centerYAnchor.constraint(equalTo: root.centerYAnchor), empty.widthAnchor.constraint(lessThanOrEqualToConstant: 560)
        ])
        title.font = .boldSystemFont(ofSize: 20); facts.font = .systemFont(ofSize: 12); facts.textColor = .secondaryLabelColor
        time.font = .monospacedDigitSystemFont(ofSize: 11, weight: .regular)
        time.setContentCompressionResistancePriority(.required, for: .horizontal)
        play.target = self; play.action = #selector(togglePlayback)
        slider.target = self; slider.action = #selector(seek); slider.isContinuous = true; slider.setAccessibilityLabel("Recording position")
        let audio = NSStackView(views: [play, slider, time]); audio.spacing = 12
        search.placeholderString = "Search transcript"; search.delegate = self; search.setAccessibilityLabel("Search transcript")
        text.isEditable = false; text.isVerticallyResizable = true; text.isHorizontallyResizable = false
        text.autoresizingMask = [.width]; text.textContainer?.widthTracksTextView = true
        text.maxSize = NSSize(width: CGFloat.greatestFiniteMagnitude, height: CGFloat.greatestFiniteMagnitude)
        text.textContainerInset = NSSize(width: 0, height: 12)
        let scroll = NSScrollView(); scroll.documentView = text; scroll.hasVerticalScroller = true
        copy.target = self; copy.action = #selector(copyTranscript)
        save.target = self; save.action = #selector(saveCopy)
        let finder = NSButton(title: "Show in Finder", target: self, action: #selector(showInFinder))
        retry.target = self; retry.action = #selector(tryAgain)
        let delete = NSButton(title: "Delete…", target: self, action: #selector(askDelete)); delete.contentTintColor = .systemRed
        delete.attributedTitle = NSAttributedString(string: "Delete…", attributes: [.foregroundColor: NSColor.systemRed, .font: NSFont.systemFont(ofSize: 13)])
        let spacer = NSView(); spacer.setContentHuggingPriority(.defaultLow, for: .horizontal)
        let bar = NSStackView(views: [copy, save, finder, spacer, retry, delete]); bar.spacing = 4
        status.font = .systemFont(ofSize: 11); status.textColor = .secondaryLabelColor
        let stack = NSStackView(views: [title, facts, audio, search, scroll, status, bar])
        stack.orientation = .vertical; stack.alignment = .leading; stack.spacing = 12
        stack.translatesAutoresizingMaskIntoConstraints = false; detail.addSubview(stack)
        NSLayoutConstraint.activate([stack.leadingAnchor.constraint(equalTo: detail.leadingAnchor, constant: 20), stack.trailingAnchor.constraint(equalTo: detail.trailingAnchor, constant: -20), stack.topAnchor.constraint(equalTo: detail.topAnchor, constant: 20), stack.bottomAnchor.constraint(equalTo: detail.bottomAnchor, constant: -16)])
        for v in [audio, search, scroll, status, bar] { v.widthAnchor.constraint(equalTo: stack.widthAnchor).isActive = true }
        scroll.heightAnchor.constraint(greaterThanOrEqualToConstant: 100).isActive = true
    }

    func numberOfRows(in tableView: NSTableView) -> Int { meetings.count }
    func tableView(_ tableView: NSTableView, rowViewForRow row: Int) -> NSTableRowView? { RecordingRow() }
    func tableView(_ tableView: NSTableView, viewFor tableColumn: NSTableColumn?, row: Int) -> NSView? {
        let m = meetings[row]
        let lines = recordingStateLines(m, names: names(), problem: problems[m.id])
        let labels = (["\(meetingTitle(m))", "\(meetingWhen(m.started)) · \(m.minutes) min"] + lines).enumerated().map { i, s -> NSTextField in
            let label = NSTextField(labelWithString: s)
            label.font = i == 0 ? .boldSystemFont(ofSize: 13) : .systemFont(ofSize: 12)
            label.textColor = i == 0 ? .labelColor : .secondaryLabelColor
            if i == 3 && m.transcript == "done" { label.textColor = .systemGreen }
            if i == 3 && m.transcript == "failed" { label.textColor = .systemRed }
            label.lineBreakMode = .byTruncatingTail; label.toolTip = s
            return label
        }
        let cell = NSView()
        let stack = NSStackView(views: labels); stack.orientation = .vertical; stack.alignment = .leading; stack.spacing = 6
        stack.translatesAutoresizingMaskIntoConstraints = false; cell.addSubview(stack)
        NSLayoutConstraint.activate([stack.leadingAnchor.constraint(equalTo: cell.leadingAnchor, constant: 16), stack.trailingAnchor.constraint(equalTo: cell.trailingAnchor, constant: -12), stack.topAnchor.constraint(equalTo: cell.topAnchor, constant: 12)])
        for label in labels { label.widthAnchor.constraint(equalTo: stack.widthAnchor).isActive = true }
        return cell
    }
    func tableViewSelectionDidChange(_ notification: Notification) {
        guard meetings.indices.contains(table.selectedRow) else { return }
        let id = meetings[table.selectedRow].id
        guard id != selected else { return }
        selected = id; stop(); displaySelection(reset: true)
    }
    private func displaySelection(reset: Bool) {
        guard let m = meeting else { stop(); return }
        title.stringValue = meetingTitle(m)
        title.toolTip = meetingTitle(m)
        facts.stringValue = "\(m.app) · \(meetingWhen(m.started)) · \(m.minutes) min"
            + (peopleWords(m.people).map { " · with \($0)" } ?? "")
        facts.toolTip = m.people.isEmpty ? nil : "People invited: " + m.people.joined(separator: ", ")
        let previous = markdown
        markdown = try? String(contentsOf: m.dir.appendingPathComponent("transcript.md"), encoding: .utf8)
        if markdown == nil, let object = readObject(m.dir.appendingPathComponent("transcript.json")) { markdown = transcriptMarkdown(object) }
        if preview && markdown == nil && m.transcript == "done" {
            markdown = "**00:00 You:** Shall we start with next week’s calls?\n\n**00:18 Others:** Yes. The first draft is ready. We can send it on Monday.\n\n**01:04 You:** Good. I’ll check the numbers this afternoon.\n\n**02:32 Others:** I’ll send you the English version as well.\n\n**03:06 You:** Thanks. Let’s keep the next call short."
        }
        if reset { search.stringValue = ""; status.stringValue = "" }
        if reset || previous != markdown || markdown == nil { updateText() }
        copy.isEnabled = markdown != nil; save.isEnabled = markdown != nil; search.isEnabled = markdown != nil
        retry.isHidden = !(m.transcript == "failed" || (m.transcript == "waiting" && problems[m.id] != nil))
        if player == nil && !loading { slider.doubleValue = 0; slider.isEnabled = false; time.stringValue = "0:00 / \(duration(Double(m.minutes * 60)))" }
    }
    private func updateText() {
        guard let m = meeting else { return }
        let fallback = recordingStateLines(m, names: names(), problem: problems[m.id])[1] + ". The recording is kept on this Mac."
        let rendered = NSMutableAttributedString(attributedString: renderTranscript(markdown ?? fallback))
        let query = search.stringValue
        var first: NSRange?
        if !query.isEmpty {
            let source = rendered.string as NSString
            var range = NSRange(location: 0, length: source.length)
            while range.length > 0 {
                let match = source.range(of: query, options: .caseInsensitive, range: range)
                if match.location == NSNotFound { break }
                rendered.addAttribute(.backgroundColor, value: NSColor.selectedTextBackgroundColor, range: match)
                if first == nil { first = match }
                range = NSRange(location: NSMaxRange(match), length: source.length - NSMaxRange(match))
            }
        }
        text.textStorage?.setAttributedString(rendered)
        if let first { text.scrollRangeToVisible(first) }
    }
    func controlTextDidChange(_ obj: Notification) { updateText() }
    private func duration(_ seconds: Double) -> String { let s = max(0, Int(seconds)); return String(format: "%d:%02d", s / 60, s % 60) }
    private func stop() {
        generation = UUID(); loading = false; player?.stop(); player = nil; timer?.invalidate(); timer = nil
        play.title = "Play"; play.isEnabled = true; slider.isEnabled = false
    }
    func windowWillClose(_ notification: Notification) { stop() }
    @objc private func togglePlayback() {
        if let player {
            if player.isPlaying { player.pause() } else { if player.currentTime >= player.duration { player.currentTime = 0 }; player.play() }
            tick(); return
        }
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
                guard let audio else { self.status.stringValue = "Could not open the recording. Try Play again."; return }
                self.player = audio; self.slider.maxValue = audio.duration; self.slider.isEnabled = true
                self.status.stringValue = audio.duration >= 10800 ? "Playback is limited to the first 3 hours." : ""
                audio.play(); self.tick()
                self.timer = Timer.scheduledTimer(withTimeInterval: 0.25, repeats: true) { [weak self] _ in self?.tick() }
            }
        }
    }
    private func tick() {
        guard let player else { return }
        play.title = player.isPlaying ? "Pause" : "Play"
        slider.doubleValue = player.currentTime
        time.stringValue = "\(duration(player.currentTime)) / \(duration(player.duration))"
    }
    @objc private func seek() { player?.currentTime = slider.doubleValue; tick() }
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
    @objc private func tryAgain() { onTryAgain?(); reload() }
    @objc private func askDelete() {
        guard let m = meeting, let window else { return }
        let alert = NSAlert(); alert.messageText = "Delete this recording and its transcript from this Mac?"
        alert.informativeText = "Copies already on a ticket or in a workspace stay there."
        alert.addButton(withTitle: "Keep it"); alert.addButton(withTitle: "Delete")
        alert.buttons.last?.contentTintColor = .systemRed
        alert.beginSheetModal(for: window) { [weak self] result in
            guard result == .alertSecondButtonReturn, let self else { return }
            self.stop(); self.onDelete?(m); self.reload()
        }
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
    var sent = bad; sent.sentTo = "Pilatus"
    check(recordingStateLines(sent, names: [:])[2] == "Sent to Pilatus", "recordings: sent remote")
    return failed
}

func renderRecordings(_ out: String) -> Bool {
    _ = NSApplication.shared
    let controller = RecordingsWindow(); controller.preview = true
    controller.list = {
        [ ("Teams", "done", 24), ("Zoom", "waiting", 32), ("Google Meet", "none", 42) ].enumerated().map { i, item in
            Meeting(id: "sample\(i)", dir: URL(fileURLWithPath: "/nonexistent/sample\(i)"), app: item.0, started: Date(timeIntervalSinceNow: -Double(i + 1) * 3600), minutes: item.2, transcript: item.1, workspaces: i == 1 ? ["a"] : [], ticket: nil, newTicket: false, delivered: nil, problem: nil)
        }
    }
    controller.names = { ["a": "Pilatus"] }
    controller.build(); controller.reload()
    guard let view = controller.window?.contentView else { return false }
    view.appearance = NSAppearance(named: .aqua)
    view.layoutSubtreeIfNeeded()
    guard let rep = view.bitmapImageRepForCachingDisplay(in: view.bounds) else { return false }
    view.cacheDisplay(in: view.bounds, to: rep)
    guard let data = rep.representation(using: .png, properties: [:]) else { return false }
    return FileManager.default.createFile(atPath: out, contents: data)
}

/// The small Markdown Companion writes (# title, **bold** prefix) as styled text.
func renderTranscript(_ md: String) -> NSAttributedString {
    let out = NSMutableAttributedString()
    let body: [NSAttributedString.Key: Any] = [.font: NSFont.systemFont(ofSize: 13), .foregroundColor: NSColor.labelColor]
    for line in md.components(separatedBy: "\n") {
        if line.hasPrefix("# ") {
            out.append(NSAttributedString(string: String(line.dropFirst(2)) + "\n",
                                          attributes: [.font: NSFont.boldSystemFont(ofSize: 18),
                                                       .foregroundColor: NSColor.labelColor]))
        } else if line.hasPrefix("**"), let end = line.range(of: ":**") {
            let head = String(line[line.index(line.startIndex, offsetBy: 2)..<end.lowerBound])
            out.append(NSAttributedString(string: head + "  ", attributes: [
                .font: NSFont.monospacedDigitSystemFont(ofSize: 12, weight: .semibold),
                .foregroundColor: head.hasSuffix("You") ? NSColor.labelColor : NSColor.systemOrange]))
            out.append(NSAttributedString(string: String(line[end.upperBound...]).trimmingCharacters(in: .whitespaces) + "\n",
                                          attributes: body))
        } else {
            out.append(NSAttributedString(string: line + "\n", attributes: body))
        }
    }
    return out
}

