// orch Companion: the finished meetings on this Mac (ORCH-1722, owner 30 Nov 2026: "save the transcript on my mac
// somewhere where i can open it in the companion app" and "i want my transcript to be directly useable inside orch").
//
//   recordings/<id>/transcript.md    the transcript as plain Markdown (0600), written once transcript.json is done
//   recordings/<id>/delivered.json   {"v":1,"ticket","at","summary"?} once orch put it on the chosen ticket (or a new
//                                    one); "summary": true when the summary was wanted then (feature 5)
//   recordings/<id>/summary.json     {"v":1,"ticket","summary","decided","todos","at","added"?} what the workspace's
//                                    agent wrote on the ticket (ORCH-3432 feature 5); "added" once the to-dos are checks
//   recordings/<id>/summary-problem.json  {"v":1,"tries","problem","at"} a summary that did not come (3 tries at most)
//   recordings/<id>/sent.json        {"v":1,"to","at","queued"} once orch handed it to the relay for another computer
//   recordings/<id>/send-problem.json     {"v":1,"to","problem","at"} why that did not work, until a later try does
//
// Everything stays in Companion's own folder. orch puts a transcript on a ticket only through
// `orch workspace companion deliver | new-ticket` (secret scan, idempotent per recording); Companion never writes
// into a workspace folder. The workspace itself gets the call through Personal's Meetings as before (pick.json).

import AppKit
import CryptoKit
import Foundation

/// One finished meeting as the menu and the window show it.
struct Meeting: Equatable {
    let id: String
    let dir: URL
    let app: String
    let started: Date
    let minutes: Int
    let transcript: String  // waiting | done | failed | none
    let workspaces: [String]  // wanted ids it was given to
    let ticket: String?  // chosen or made ticket
    let newTicket: Bool
    let delivered: String?  // the ticket it is on
    let problem: String?
    var remote: String? = nil  // the paired workspace on another computer that should get it
    var sentTo: String? = nil  // set once orch handed it to the relay for that workspace
    var name: String? = nil  // the calendar event's title (ORCH-3432)
    var people: [String] = []  // the names of the people invited to it
    var byRule = false  // it went where "Always for this meeting" said (feature 6)
    var summary: MeetingSummary? = nil  // the summary and to-dos on its ticket (feature 5)
    var summaryWanted = false  // the summary was asked for when it was delivered and has not come yet
    var summaryTries = 0
    /// Why the transcript waits or failed (transcript.json "problem"), read here on the background queue so the
    /// Recordings window never parses transcripts on the main thread (ORCH-3829).
    var transcriptProblem: String? = nil
    /// Why the transcript could not be sent to `remote` (send-problem.json), until a later try goes through.
    var sendProblem: String? = nil
}

/// What `orch workspace companion send` answered for a transcript that goes to another computer, kept in the
/// recording's folder: sent.json when it went out, else send-problem.json with orch's own words (relay off,
/// unknown computer, a secret found, too big), which Recordings and the menu show (ORCH-5635). True when it went.
@discardableResult
func noteSend(_ dir: URL, to: String, answer: [String: Any]?) -> Bool {
    var o: [String: Any] = ["v": 1, "to": to, "at": iso.string(from: Date())]
    if answer?["ok"] as? Bool == true {
        o["queued"] = answer?["queued"] as? Bool ?? false
        guard let d = try? JSONSerialization.data(withJSONObject: o, options: [.sortedKeys]),
              writePrivate(dir, "sent.json", d) else { return false }
        try? FileManager.default.removeItem(at: dir.appendingPathComponent("send-problem.json"))
        return true
    }
    o["problem"] = String(oneLine((answer?["message"] as? String) ?? "orch did not answer").prefix(200))
    if let d = try? JSONSerialization.data(withJSONObject: o, options: [.sortedKeys]) {
        _ = writePrivate(dir, "send-problem.json", d)
    }
    return false
}

/// Feature 5: the notes the workspace's agent wrote on the ticket (orch workspace companion summary).
struct MeetingSummary: Equatable {
    let ticket: String
    let summary: String
    let decided: [String]
    let todos: [String]
    var added = false
}

/// Settings "Summary and to-dos on the ticket" (on unless turned off): off asks the workspace for nothing.
let summaryKey = "summaryOnTicket"
func summaryOn() -> Bool { UserDefaults.standard.object(forKey: summaryKey) as? Bool ?? true }
let summaryTriesMax = 3

/// summary.json from orch's answer (ok, summary, decided, todos), cut to sane sizes; nil when it is not one.
func summaryRecord(_ j: [String: Any]?, ticket: String) -> [String: Any]? {
    guard let j, j["ok"] as? Bool == true else { return nil }
    func lines(_ k: String) -> [String] { (j[k] as? [String] ?? []).prefix(12).map { String(oneLine($0).prefix(200)) }.filter { !$0.isEmpty } }
    let text = String(oneLine(j["summary"] as? String ?? "").prefix(800))
    let decided = lines("decided"), todos = lines("todos")
    guard !text.isEmpty || !decided.isEmpty || !todos.isEmpty else { return nil }
    return ["v": 1, "ticket": ticket, "summary": text, "decided": decided, "todos": todos, "at": iso.string(from: Date())]
}

func readSummary(_ dir: URL) -> MeetingSummary? {
    guard let o = readObject(dir.appendingPathComponent("summary.json"), max: 65536), o["v"] as? Int == 1,
          let t = o["ticket"] as? String else { return nil }
    return MeetingSummary(ticket: t, summary: o["summary"] as? String ?? "", decided: o["decided"] as? [String] ?? [],
                          todos: o["todos"] as? [String] ?? [], added: o["added"] as? Bool ?? false)
}

/// How a meeting is named everywhere: its calendar title when known, else "Teams call" / "In-person meeting".
func meetingTitle(_ m: Meeting) -> String { m.name ?? recordingTitle(m.app) }

/// The people line ("Anna Muster, Beat Keller and 3 more"), nil when none are known.
func peopleWords(_ people: [String], max: Int = 4) -> String? {
    guard !people.isEmpty else { return nil }
    if people.count <= max { return people.joined(separator: ", ") }
    return people.prefix(max).joined(separator: ", ") + " and \(people.count - max) more"
}

func meetingWhen(_ d: Date, now: Date = Date()) -> String {
    let f = DateFormatter()
    let cal = Calendar.current
    if cal.isDate(d, inSameDayAs: now) { f.dateFormat = "'Today' HH:mm" }
    else if let y = cal.date(byAdding: .day, value: -1, to: now), cal.isDate(d, inSameDayAs: y) { f.dateFormat = "'Yesterday' HH:mm" }
    else { f.dateFormat = "EEE d MMM HH:mm" }
    return f.string(from: d)
}

func clockOf(_ seconds: Double) -> String {
    let s = max(0, Int(seconds))
    return s >= 3600 ? String(format: "%d:%02d:%02d", s / 3600, s / 60 % 60, s % 60) : String(format: "%02d:%02d", s / 60, s % 60)
}

/// Companion's own sentence under the title of every transcript; nobody said it, so a search leaves it out.
let recordedOnCall = "Recorded by orch Companion after you said everyone agreed. You = your microphone, Others = the call."
let recordedInPerson = "Recorded in person by orch Companion with this Mac's microphone, after you chose Record now."

/// transcript.json (done) as Markdown: a title, one line of facts, then "**mm:ss You:** text" lines.
func transcriptMarkdown(_ o: [String: Any], workspace: String? = nil, ticket: String? = nil, name: String? = nil,
                        people: [String] = []) -> String? {
    guard o["state"] as? String == "done", let lines = o["lines"] as? [[String: Any]] else { return nil }
    let app = (o["app"] as? String).map { String($0.prefix(40)) } ?? "Call"
    let started = (o["started"] as? String).flatMap { iso.date(from: $0) }
    let f = DateFormatter()
    f.dateFormat = "EEEE d MMMM yyyy, HH:mm"
    var facts = [started.map { f.string(from: $0) } ?? "", "\(o["minutes"] as? Int ?? 0) min", app]
    if let w = workspace { facts.append("for \(w)") }
    if let t = ticket { facts.append("ticket \(t)") }
    let room = app == inPersonApp
    var out = "# \(name ?? recordingTitle(app))\n\n\(facts.filter { !$0.isEmpty }.joined(separator: " · "))\n\n"
    if !people.isEmpty { out += "People invited: \(people.joined(separator: ", "))\n\n" }
    out += (room ? recordedInPerson : recordedOnCall) + "\n\n"
    for l in lines {
        guard let t = l["text"] as? String else { continue }
        let who = room ? "Room" : (l["who"] as? String) == "me" ? "You" : "Others"
        let text = t.replacingOccurrences(of: "\n", with: " ").trimmingCharacters(in: .whitespaces)
        if text.isEmpty { continue }
        out += "**\(clockOf(l["start"] as? Double ?? 0)) \(who):** \(text)\n\n"
    }
    if let cut = (o["cut_at"] as? NSNumber)?.doubleValue, cut.isFinite, cut >= 0 { out += cutWords(cut) + "\n" }
    return out
}

/// The line under a transcript whose recording breaks off (ORCH-3800, option 1): the readable part is kept.
func cutWords(_ seconds: Double) -> String {
    "_The recording breaks off at \(clockOf(seconds)). What comes after it could not be read, so it is not in this transcript._"
}

func readObject(_ url: URL, max: Int = 20 << 20) -> [String: Any]? {
    guard let a = try? FileManager.default.attributesOfItem(atPath: url.path),
          (a[.type] as? FileAttributeType) == .typeRegular, ((a[.size] as? Int) ?? 0) <= max,
          let d = try? Data(contentsOf: url) else { return nil }
    return try? JSONSerialization.jsonObject(with: d) as? [String: Any]
}

func writePrivate(_ dir: URL, _ name: String, _ data: Data) -> Bool {
    let tmp = dir.appendingPathComponent(".\(name).part")
    try? FileManager.default.removeItem(at: tmp)
    guard FileManager.default.createFile(atPath: tmp.path, contents: data, attributes: [.posixPermissions: 0o600])
    else { return false }
    return rename(tmp.path, dir.appendingPathComponent(name).path) == 0
}

/// A name was found: transcript.md goes, so it is written again with it. One that is on a ticket or was sent stays as
/// it is; a delivery that failed (delivery-problem.json) is neither (ORCH-5521).
func dropUnnamedTranscript(_ dir: URL) {
    for gone in ["delivered.json", "sent.json"] where readObject(dir.appendingPathComponent(gone), max: 4096) != nil { return }
    try? FileManager.default.removeItem(at: dir.appendingPathComponent("transcript.md"))
}

final class Meetings {
    let home: URL
    var names: () -> [String: String] = { [:] }  // wanted id -> workspace name
    var orchId: (String) -> String? = { _ in nil }  // workspace name -> orch's workspace id
    var calendar: CalendarNames?  // set when the app runs; names meetings from the calendar (ORCH-3432)
    var onChange: (() -> Void)?
    private(set) var list: [Meeting] = []
    private var delivering = false
    /// Failed deliveries wait before the next try (1 min, 5 min, 30 min, then every hour); main queue only.
    private var waitUntil: [String: (tries: Int, next: Date)] = [:]
    private func ready(_ id: String) -> Bool { (waitUntil[id]?.next ?? .distantPast) <= Date() }
    private func failed(_ id: String) {
        let n = (waitUntil[id]?.tries ?? 0) + 1
        let wait = [60.0, 300, 1800, 3600][min(n, 4) - 1]
        waitUntil[id] = (n, Date().addingTimeInterval(wait))
    }
    private let q = DispatchQueue(label: "orch.companion.meetings")

    init(home: URL) { self.home = home }

    var recordings: URL { home.appendingPathComponent("recordings") }

    /// Reads every recording folder (newest first), writes missing transcript.md files and delivers what waits.
    func refresh() {
        q.async { [weak self] in
            guard let self else { return }
            let names = DispatchQueue.main.sync { self.names() }
            var out: [Meeting] = []
            for name in (try? FileManager.default.contentsOfDirectory(atPath: self.recordings.path)) ?? [] {
                let dir = self.recordings.appendingPathComponent(name)
                guard let info = readObject(dir.appendingPathComponent("info.json"), max: 65536),
                      (info["id"] as? String) == name, ["done", "stopped"].contains(info["state"] as? String ?? ""),
                      let s = info["started"] as? String, let started = iso.date(from: s) else { continue }
                let t = readObject(dir.appendingPathComponent("transcript.json")) ?? [:]
                let ws = readPick(dir) ?? []
                let choice = readTicketChoice(dir)
                let done = readObject(dir.appendingPathComponent("delivered.json"), max: 4096)
                    ?? readObject(dir.appendingPathComponent("delivery-problem.json"), max: 4096).map { o -> [String: Any] in
                        var p = o; p.removeValue(forKey: "ticket"); return p
                    }
                // The calendar is looked at once per recording; a transcript not on a ticket yet is written again
                // with the meeting's name and people.
                if let secs = info["seconds"] as? Double, secs > 0,
                   self.calendar?.look(dir, start: started, seconds: secs) == true {
                    dropUnnamedTranscript(dir)
                }
                let named = readMeetingName(dir)
                let sent = readObject(dir.appendingPathComponent("sent.json"), max: 4096)
                let state = t["state"] as? String ?? "none"
                if state == "done", !FileManager.default.fileExists(atPath: dir.appendingPathComponent("transcript.md").path),
                   let md = transcriptMarkdown(t, workspace: ws.first.flatMap { names[$0] },
                                               ticket: choice?.ticket, name: named.title, people: named.people) {
                    _ = writePrivate(dir, "transcript.md", Data(md.utf8))
                }
                out.append(Meeting(id: name, dir: dir, app: info["app"] as? String ?? "Call", started: started,
                                   minutes: Int(((info["seconds"] as? Double) ?? 0) / 60 + 0.5), transcript: state,
                                   workspaces: ws, ticket: (done?["ticket"] as? String) ?? choice?.ticket,
                                   newTicket: choice?.newTicket ?? false, delivered: done?["ticket"] as? String,
                                   problem: done?["problem"] as? String, remote: choice?.remote,
                                   sentTo: sent?["to"] as? String, name: named.title, people: named.people,
                                   byRule: choice?.byRule ?? false, summary: readSummary(dir),
                                   summaryWanted: done?["summary"] as? Bool ?? false,
                                   summaryTries: readObject(dir.appendingPathComponent("summary-problem.json"), max: 4096)?["tries"] as? Int ?? 0,
                                   transcriptProblem: t["problem"] as? String,
                                   sendProblem: sent == nil
                                       ? readObject(dir.appendingPathComponent("send-problem.json"), max: 4096)?["problem"] as? String
                                       : nil))
            }
            out.sort { $0.started > $1.started }
            DispatchQueue.main.async {
                let changed = out != self.list
                self.list = out
                if changed { self.onChange?() }
                self.deliver()
            }
        }
    }

    /// A finished transcript with a chosen (or a new) ticket and a workspace goes on that ticket, once.
    func deliver() {
        summarize()
        guard !delivering, let orch = findOrch() else { return }
        let names = self.names()
        let remote = list.filter { $0.transcript == "done" && $0.remote != nil && $0.sentTo == nil && ready("s" + $0.id) }
            .compactMap { m -> (Meeting, String)? in
                guard let w = m.workspaces.first, let n = names[w], let id = orchId(n) else { return nil }
                return (m, id)
            }
        let todo = list.filter { $0.transcript == "done" && $0.delivered == nil && ($0.ticket != nil || $0.newTicket)
            && ready("d" + $0.id) }
            .compactMap { m -> (Meeting, String)? in
                guard let w = m.workspaces.first, let n = names[w], let id = orchId(n) else { return nil }
                return (m, id)
            }
        guard !todo.isEmpty || !remote.isEmpty else { return }
        delivering = true
        q.async { [weak self] in
            guard let self else { return }
            var bad: [String] = []
            for (m, ws) in remote {
                guard let to = m.remote else { continue }
                let md = m.dir.appendingPathComponent("transcript.md")
                let a = runOrch(orch, ["send", ws, "--to", to, "--file", md.path, "--recording", m.id], timeout: 30)
                // the reason shows in Recordings and the menu until a later try goes through (ORCH-5635)
                if !noteSend(m.dir, to: to, answer: a.json) { bad.append("s" + m.id) }
            }
            for (m, ws) in todo {
                let md = m.dir.appendingPathComponent("transcript.md")
                var ticket = m.ticket
                var problem: String?
                if ticket == nil {
                    let f = DateFormatter()
                    f.dateFormat = "d MMM yyyy HH:mm"
                    let title = "\(meetingTitle(m)) \(f.string(from: m.started))"
                    let a = runOrch(orch, ["new-ticket", ws, "--title=\(title)", "--recording", m.id], timeout: 20)
                    ticket = a.json?["ok"] as? Bool == true ? a.json?["key"] as? String : nil
                    if ticket == nil { problem = (a.json?["message"] as? String) ?? "orch did not answer" }
                    // kept at once: a later try puts the transcript on this ticket, never makes a second one
                    else if let t = ticket {
                        _ = writeTicketChoice(m.dir, madeTicketChoice(m, ticket: t))
                    }
                }
                if let t = ticket {
                    let a = runOrch(orch, ["deliver", ws, "--ticket", t, "--file", md.path, "--recording", m.id], timeout: 20)
                    if a.json?["ok"] as? Bool != true { problem = (a.json?["message"] as? String) ?? "orch did not answer" }
                }
                var o: [String: Any] = ["v": 1, "at": iso.string(from: Date())]
                if let p = problem { o["problem"] = String(p.prefix(200)) } else if let t = ticket { o["ticket"] = t }
                // the summary is asked for only for what is delivered while the switch is on (never for old ones)
                if problem == nil, ticket != nil, m.remote == nil, summaryOn() { o["summary"] = true }
                if problem == nil, let d = try? JSONSerialization.data(withJSONObject: o, options: [.sortedKeys]) {
                    _ = writePrivate(m.dir, "delivered.json", d)
                    try? FileManager.default.removeItem(at: m.dir.appendingPathComponent("delivery-problem.json"))
                } else {
                    // the reason shows in Recordings until a later try goes through (ORCH-3432)
                    if let d = try? JSONSerialization.data(withJSONObject: o, options: [.sortedKeys]) {
                        _ = writePrivate(m.dir, "delivery-problem.json", d)
                    }
                    bad.append("d" + m.id)
                }
            }
            DispatchQueue.main.async {
                self.delivering = false
                bad.forEach(self.failed)
                // a failed one waits for its time; something that went out, or a send that says why it did not,
                // is shown right away (the next deliver finds the failed ones not ready, so this never loops)
                if bad.count < todo.count + remote.count || bad.contains(where: { $0.hasPrefix("s") }) { self.refresh() }
            }
        }
    }

    // MARK: summary and to-dos (feature 5)

    private var summarizing = false
    private let sq = DispatchQueue(label: "orch.companion.summary")

    /// Asks the workspace for the summary of each delivered meeting that wants one (one at a time, on its own queue:
    /// the agent may take a minute). A failure waits like a delivery and gives up after three tries.
    func summarize() {
        guard !summarizing, summaryOn(), let orch = findOrch() else { return }
        let names = self.names()
        let todo = list.filter { $0.summaryWanted && $0.summary == nil && $0.summaryTries < summaryTriesMax
            && $0.delivered != nil && ready("m" + $0.id) }
            .compactMap { m -> (Meeting, String)? in
                guard let w = m.workspaces.first, let n = names[w], let id = orchId(n) else { return nil }
                return (m, id)
            }
        guard !todo.isEmpty else { return }
        summarizing = true
        sq.async { [weak self] in
            var bad: [String] = []
            for (m, ws) in todo {
                guard let t = m.delivered else { continue }
                let a = runOrch(orch, ["summary", ws, "--ticket", t, "--recording", m.id], timeout: 150)
                if let rec = summaryRecord(a.json, ticket: t), let d = try? JSONSerialization.data(withJSONObject: rec, options: [.sortedKeys]) {
                    _ = writePrivate(m.dir, "summary.json", d)
                    try? FileManager.default.removeItem(at: m.dir.appendingPathComponent("summary-problem.json"))
                } else {
                    let p = (a.json?["message"] as? String) ?? "orch did not answer"
                    // a workspace whose helper cannot do it never will: no more tries; a pause or a transcript not
                    // there yet costs nothing and uses up no try
                    let code = a.json?["error"] as? String ?? ""
                    let tries = code == "no_model" ? summaryTriesMax : ["paused", "no_transcript"].contains(code) ? m.summaryTries : m.summaryTries + 1
                    let o: [String: Any] = ["v": 1, "tries": tries, "problem": String(p.prefix(200)), "at": iso.string(from: Date())]
                    if let d = try? JSONSerialization.data(withJSONObject: o, options: [.sortedKeys]) {
                        _ = writePrivate(m.dir, "summary-problem.json", d)
                    }
                    bad.append("m" + m.id)
                }
            }
            DispatchQueue.main.async {
                guard let self else { return }
                self.summarizing = false
                bad.forEach(self.failed)
                self.refresh()
            }
        }
    }

    /// The person accepted the to-dos ("Add to KEY"): orch makes them checks on the ticket. `done(nil)` when it
    /// worked, else orch's words; on the main queue.
    func addTodos(_ m: Meeting, done: @escaping (String?) -> Void) {
        guard let s = m.summary, let w = m.workspaces.first, let n = names()[w], let ws = orchId(n),
              let orch = findOrch() else { done("orch is not reachable on this Mac now."); return }
        DispatchQueue.global(qos: .userInitiated).async { [weak self] in  // never behind a summary that takes a minute
            let a = runOrch(orch, ["todos", ws, "--ticket", s.ticket, "--recording", m.id], timeout: 20)
            let ok = a.json?["ok"] as? Bool == true
            if ok, var o = readObject(m.dir.appendingPathComponent("summary.json"), max: 65536) {
                o["added"] = true
                if let d = try? JSONSerialization.data(withJSONObject: o, options: [.sortedKeys]) { _ = writePrivate(m.dir, "summary.json", d) }
            }
            DispatchQueue.main.async {
                done(ok ? nil : (a.json?["message"] as? String) ?? "orch did not answer")
                self?.refresh()
            }
        }
    }

    /// Deletes one meeting from this Mac: audio, transcript and its key. Copies on a ticket or in a workspace stay.
    func delete(_ m: Meeting, keys: KeyStore) {
        guard m.dir.deletingLastPathComponent() == recordings, m.dir.lastPathComponent == m.id else { return }
        // its jobs on the transcription service and their piece keys go too (ORCH-3803)
        if let d = try? Data(contentsOf: m.dir.appendingPathComponent("journal.json")),
           let j = try? JSONDecoder().decode(Journal.self, from: d) {
            let open = jobsOf(m.id, j)
            addForget(home, open.rows)
            for k in open.keys { keys.remove(k) }
        }
        keys.remove(m.id)
        try? FileManager.default.removeItem(at: m.dir)
        refresh()
    }
}

/// The transcript in a small window of Companion (draft C screen 6): facts, the lines, Show in Finder, Save a copy,
/// Delete recording and transcript.
final class TranscriptWindow: NSObject {
    var window: NSWindow?
    var onDelete: ((Meeting) -> Void)?
    var names: [String: String] = [:]
    private var meeting: Meeting?

    func show(_ m: Meeting) {
        meeting = m
        window?.close()
        let w = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 560, height: 560),
                         styleMask: [.titled, .closable, .resizable], backing: .buffered, defer: false)
        w.title = "\(meetingTitle(m)) · \(meetingWhen(m.started))"
        w.isReleasedWhenClosed = false
        w.sharingType = .none
        let text = NSTextView()
        text.isEditable = false
        text.textContainerInset = NSSize(width: 14, height: 14)
        let md = (try? String(contentsOf: m.dir.appendingPathComponent("transcript.md"), encoding: .utf8))
        text.textStorage?.setAttributedString(renderTranscript(md ?? waitingWords(m)))
        let scroll = NSScrollView()
        scroll.documentView = text
        scroll.hasVerticalScroller = true
        text.autoresizingMask = [.width]
        text.minSize = NSSize(width: 0, height: 0)
        text.maxSize = NSSize(width: CGFloat.greatestFiniteMagnitude, height: CGFloat.greatestFiniteMagnitude)
        text.isVerticallyResizable = true
        let finder = NSButton(title: "Show in Finder", target: self, action: #selector(showInFinder))
        let copy = NSButton(title: "Save a copy…", target: self, action: #selector(saveCopy))
        copy.isEnabled = md != nil
        let del = NSButton(title: "Delete recording and transcript", target: self, action: #selector(askDelete))
        del.contentTintColor = .systemRed
        let spacer = NSView()
        spacer.setContentHuggingPriority(.defaultLow, for: .horizontal)
        let bar = NSStackView(views: [finder, copy, spacer, del])
        bar.edgeInsets = NSEdgeInsets(top: 8, left: 12, bottom: 10, right: 12)
        let all = NSStackView(views: [scroll, bar])
        all.orientation = .vertical
        all.spacing = 0
        w.contentView = all
        w.center()
        window = w
        NSApp.activate(ignoringOtherApps: true)
        w.makeKeyAndOrderFront(nil)
    }

    func waitingWords(_ m: Meeting) -> String {
        switch m.transcript {
        case "failed": return "# \(meetingTitle(m))\n\nThe transcript could not be made. The recording is kept on this Mac."
        case "none": return "# \(meetingTitle(m))\n\nNo transcript yet: no workspace with a transcription service got this call."
        default: return "# \(meetingTitle(m))\n\nThe transcript is being made. It shows here when it is ready."
        }
    }

    @objc func showInFinder() {
        guard let m = meeting else { return }
        let md = m.dir.appendingPathComponent("transcript.md")
        if FileManager.default.fileExists(atPath: md.path) { NSWorkspace.shared.activateFileViewerSelecting([md]) }
        else { NSWorkspace.shared.activateFileViewerSelecting([m.dir]) }
    }

    @objc func saveCopy() {
        guard let m = meeting, let w = window else { return }
        let p = NSSavePanel()
        p.nameFieldStringValue = "\(meetingTitle(m)) \(meetingWhen(m.started)).md".replacingOccurrences(of: ":", with: ".").replacingOccurrences(of: "/", with: "-")
        p.message = "A folder that syncs (iCloud Drive, Dropbox) sends the copy off this Mac."
        p.beginSheetModal(for: w) { r in
            guard r == .OK, let u = p.url else { return }
            if !copyReplacing(m.dir.appendingPathComponent("transcript.md"), to: u) {
                let a = NSAlert()
                a.messageText = "Could not save the copy. Choose another folder."
                a.beginSheetModal(for: w)
            }
        }
    }

    @objc func askDelete() {
        guard let m = meeting, let w = window else { return }
        let a = NSAlert()
        a.messageText = "Delete this recording and its transcript from this Mac?"
        a.informativeText = m.delivered.map { "The copy on \($0) and in the workspace stay." }
            ?? "Copies in a workspace stay."
        a.addButton(withTitle: "Keep it")
        a.addButton(withTitle: "Delete")
        a.beginSheetModal(for: w) { [weak self] r in
            guard r == .alertSecondButtonReturn else { return }
            self?.window?.close()
            self?.onDelete?(m)
        }
    }
}

/// Save a copy: written in one step, so a copy that fails (disk full, transcript gone) never removes the file the
/// person chose to replace. False when nothing was written.
func copyReplacing(_ from: URL, to: URL) -> Bool {
    guard let d = try? Data(contentsOf: from) else { return false }
    return (try? d.write(to: to, options: .atomic)) != nil
}

/// What ticket.json says once "a new ticket each time" has made its ticket: that ticket, no second one, and still
/// that "Always for this meeting" sent it there (ORCH-5525). Pure, checked by --selftest.
func madeTicketChoice(_ m: Meeting, ticket: String) -> CardChoice {
    CardChoice(workspace: nil, remote: m.remote, ticket: ticket, newTicket: false, byRule: m.byRule)
}

func meetingsSelftest() -> Int {
    var failed = 0
    // a rule with "a new ticket each time": the made ticket is kept and the recording still names the rule (ORCH-5525)
    let made = FileManager.default.temporaryDirectory.appendingPathComponent("made-\(UUID().uuidString)")
    try? FileManager.default.createDirectory(at: made, withIntermediateDirectories: true)
    _ = writeTicketChoice(made, CardChoice(workspace: "w2", ticket: nil, newTicket: true, byRule: true))
    let first = readTicketChoice(made)
    let ruled = Meeting(id: "r", dir: made, app: "Teams", started: Date(), minutes: 1, transcript: "done", workspaces: ["w2"],
                        ticket: first?.ticket, newTicket: first?.newTicket ?? false, delivered: nil, problem: nil,
                        byRule: first?.byRule ?? false)
    _ = writeTicketChoice(made, madeTicketChoice(ruled, ticket: "ALTY-61"))
    let kept = readTicketChoice(made)
    if kept?.ticket != "ALTY-61" || kept?.newTicket != false || kept?.byRule != true {
        failed += 1; print("FAIL a rule's new ticket is kept with 'always for this meeting'")
    }
    let onTicket = Meeting(id: "r", dir: made, app: "Teams", started: Date(), minutes: 1, transcript: "done", workspaces: ["w2"],
                           ticket: kept?.ticket, newTicket: false, delivered: kept?.ticket, problem: nil,
                           byRule: kept?.byRule ?? false)
    if recordingStateLines(onTicket, names: ["w2": "Pilatus"])[2] != "On ALTY-61 · always for this meeting" {
        failed += 1; print("FAIL a recording a rule put on a new ticket says 'always for this meeting'")
    }
    let byHand = Meeting(id: "h", dir: made, app: "Teams", started: Date(), minutes: 1, transcript: "done", workspaces: ["w2"],
                         ticket: nil, newTicket: true, delivered: nil, problem: nil)
    if madeTicketChoice(byHand, ticket: "ALTY-62").byRule { failed += 1; print("FAIL a new ticket chosen by hand names no rule") }
    try? FileManager.default.removeItem(at: made)
    let o: [String: Any] = ["v": 1, "state": "done", "app": "Teams", "started": "2026-11-30T07:00:00Z", "minutes": 42,
                            "lines": [["start": 0.0, "end": 3.0, "who": "others", "text": "Morning."],
                                      ["start": 6.5, "end": 9.0, "who": "me", "text": "Yes,\nthe draft."],
                                      ["start": 7.0, "end": 8.0, "who": "me", "text": "  "]]]
    let md = transcriptMarkdown(o, workspace: "Pilatus", ticket: "ORCH-1688") ?? ""
    for want in ["# Teams call", "42 min", "for Pilatus", "ticket ORCH-1688", "**00:00 Others:** Morning.",
                 "**00:06 You:** Yes, the draft."] where !md.contains(want) {
        failed += 1; print("FAIL transcript markdown lacks \(want)")
    }
    if md.components(separatedBy: "You:**").count != 2 { failed += 1; print("FAIL an empty line is left out") }
    let named = transcriptMarkdown(o, name: "Sprint review", people: ["Anna Muster", "Beat Keller"]) ?? ""
    if !named.hasPrefix("# Sprint review\n") || !named.contains("People invited: Anna Muster, Beat Keller") {
        failed += 1; print("FAIL the meeting's name and people head the transcript")
    }
    if peopleWords(["A", "B", "C", "D", "E", "F"]) != "A, B, C, D and 2 more" || peopleWords([]) != nil {
        failed += 1; print("FAIL people line")
    }
    for (record, kept) in [("delivery-problem.json", false), ("delivered.json", true), ("sent.json", true)] {
        let dir = FileManager.default.temporaryDirectory.appendingPathComponent("meet-\(UUID().uuidString)")
        try? FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
        _ = writePrivate(dir, "transcript.md", Data("# Teams call\n".utf8))
        _ = writePrivate(dir, record, Data(#"{"v":1}"#.utf8))
        dropUnnamedTranscript(dir)
        if FileManager.default.fileExists(atPath: dir.appendingPathComponent("transcript.md").path) != kept {
            failed += 1; print("FAIL a name found with \(record) there: the transcript is \(kept ? "kept" : "written again")")
        }
        try? FileManager.default.removeItem(at: dir)
    }
    if transcriptMarkdown(["state": "waiting", "lines": []]) != nil { failed += 1; print("FAIL only a done transcript") }
    if clockOf(3725) != "1:02:05" { failed += 1; print("FAIL clock") }
    var cutO = o; cutO["cut_at"] = 602.4
    let cutMd = transcriptMarkdown(cutO) ?? ""
    if !cutMd.hasSuffix(cutWords(602.4) + "\n") || !cutMd.contains("breaks off at 10:02") || md.contains("breaks off") {
        failed += 1; print("FAIL a cut recording says where it breaks off")
    }
    let tmp = FileManager.default.temporaryDirectory.appendingPathComponent("copy-\(UUID().uuidString)")
    try? FileManager.default.createDirectory(at: tmp, withIntermediateDirectories: true)
    let target = tmp.appendingPathComponent("mine.md"), src = tmp.appendingPathComponent("transcript.md")
    try? Data("kept".utf8).write(to: target)
    if copyReplacing(tmp.appendingPathComponent("gone.md"), to: target) || (try? String(contentsOf: target, encoding: .utf8)) != "kept" {
        failed += 1; print("FAIL a failed Save a copy removed the chosen file")
    }
    try? Data("new".utf8).write(to: src)
    if !copyReplacing(src, to: target) || (try? String(contentsOf: target, encoding: .utf8)) != "new" {
        failed += 1; print("FAIL Save a copy replaces the chosen file")
    }
    try? FileManager.default.removeItem(at: tmp)
    // the transcript's problem comes with the list (read off the main thread), for the Recordings window
    let home = FileManager.default.temporaryDirectory.appendingPathComponent("meet-\(UUID().uuidString)")
    let rec = home.appendingPathComponent("recordings/r1")
    try? FileManager.default.createDirectory(at: rec, withIntermediateDirectories: true)
    _ = writePrivate(rec, "info.json", try! JSONSerialization.data(withJSONObject: ["id": "r1", "state": "done", "seconds": 0,
                                                                                    "started": iso.string(from: Date())]))
    _ = writePrivate(rec, "transcript.json", try! JSONSerialization.data(withJSONObject: ["state": "waiting", "problem": "P"]))
    let ms = Meetings(home: home)
    ms.refresh()
    for _ in 0..<50 where ms.list.isEmpty { RunLoop.main.run(until: Date().addingTimeInterval(0.05)) }
    if ms.list.first?.transcriptProblem != "P" { failed += 1; print("FAIL the transcript's problem comes with the list") }
    // a transcript that could not be sent to another computer keeps orch's reason, and Recordings shows it (ORCH-5635)
    let refusedWords = "orch did not add the transcript. It may hold something that must stay private."  // 78 characters
    if noteSend(rec, to: "develop Mac", answer: ["ok": false, "error": "refused", "message": refusedWords])
        || readObject(rec.appendingPathComponent("send-problem.json"))?["problem"] as? String != refusedWords
        || FileManager.default.fileExists(atPath: rec.appendingPathComponent("sent.json").path) {
        failed += 1; print("FAIL a failed send to another computer writes its reason")
    }
    ms.refresh()
    for _ in 0..<50 where ms.list.first?.sendProblem == nil { RunLoop.main.run(until: Date().addingTimeInterval(0.05)) }
    var unsent = Meeting(id: "u", dir: rec, app: "Teams", started: Date(), minutes: 5, transcript: "done", workspaces: ["a"],
                         ticket: nil, newTicket: false, delivered: nil, problem: nil)
    unsent.remote = "develop Mac"; unsent.sendProblem = ms.list.first?.sendProblem
    if ms.list.first?.sendProblem != refusedWords
        || recordingStateLines(unsent, names: ["a": "Pilatus"])[2] != "Not sent to develop Mac yet: " + String(refusedWords.prefix(70)) + "…"
        || menuStateWords(unsent) != "Not sent to develop Mac yet" {
        failed += 1; print("FAIL Recordings and the menu say why a transcript was not sent to another computer")
    }
    noteSend(rec, to: "develop Mac", answer: nil)
    if readObject(rec.appendingPathComponent("send-problem.json"))?["problem"] as? String != "orch did not answer" {
        failed += 1; print("FAIL a send orch did not answer says so")
    }
    if !noteSend(rec, to: "develop Mac", answer: ["ok": true, "queued": true])
        || readObject(rec.appendingPathComponent("sent.json"))?["to"] as? String != "develop Mac"
        || FileManager.default.fileExists(atPath: rec.appendingPathComponent("send-problem.json").path) {
        failed += 1; print("FAIL a send that went through keeps sent.json and drops the old reason")
    }
    try? FileManager.default.removeItem(at: rec.appendingPathComponent("sent.json"))
    // Delete recording: its piece keys go, its service jobs are handed to the transcriber to delete (ORCH-3803)
    let rid = UUID().uuidString
    let rdir = home.appendingPathComponent("recordings/\(rid)")
    try? FileManager.default.createDirectory(at: rdir, withIntermediateDirectories: true)
    var jr = Journal()
    jr.pieces = [Piece(track: "me", n: 0, start: 0, seconds: 300, job: "j_open", service: "t1")]
    jr.deletes = ["t1 j_done"]
    try? JSONEncoder().encode(jr).write(to: rdir.appendingPathComponent("journal.json"))
    let ks = FileKeyStore(dir: home.appendingPathComponent("keys"))
    _ = ks.put(rid, SymmetricKey(size: .bits256)); _ = ks.put("\(rid).job.me.0", SymmetricKey(size: .bits256))
    ms.delete(Meeting(id: rid, dir: rdir, app: "Teams", started: Date(), minutes: 1, transcript: "waiting", workspaces: [],
                      ticket: nil, newTicket: false, delivered: nil, problem: nil), keys: ks)
    if ks.get(rid) != nil || ks.get("\(rid).job.me.0") != nil || FileManager.default.fileExists(atPath: rdir.path) {
        failed += 1; print("FAIL Delete recording leaves its keys or folder")
    }
    if readForget(home) != ["t1 j_done", "t1 j_open"] { failed += 1; print("FAIL Delete recording leaves its jobs on the service") }
    try? FileManager.default.removeItem(at: home)
    print(failed == 0 ? "ok   transcripts become Markdown on this Mac" : "FAIL meetings")
    return failed
}
