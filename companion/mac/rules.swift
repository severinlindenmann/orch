// orch Companion: "Always send this meeting to …" (ORCH-3432 feature 6, owner's pick on 8 Dec 2026: "2, 3, 4 now,
// then 6 and 5").
//
//   rules.json   {"v":1,"rules":[{"title","series"?,"workspace","workspace_name","ticket"?,"new_ticket","made"}]} (0600)
//
// A meeting from the calendar (needs "Name meetings from my calendar") can be bound once, on the record card, to a
// workspace and a ticket ("Always for this meeting"). The next time the same meeting starts (the same series of a
// repeating event, or the same title) the card already has that workspace and ticket, the menu's "Yes, everyone
// agreed" uses them too, and the transcript goes there without asking where. Everyone must still agree each time:
// a rule never records by itself. Settings shows one row per rule (change the workspace, or remove it); the
// Recordings window says "always for this meeting" in the line of where it went.
// The series is kept only as a short hash of the calendar's own id: no address, no notes, nothing to read back.

import CryptoKit
import Foundation

struct MeetingRule: Equatable {
    var title: String
    var series: String?
    var workspace: String  // a wanted id, or remote:<via>:<name> for a workspace on another computer
    var workspaceName: String
    var ticket: String?
    var newTicket: Bool
    var made: String

    var choice: CardChoice {
        CardChoice(workspace: workspace, remote: MeetingWorkspace(id: workspace, name: "").remote, ticket: ticket,
                   newTicket: newTicket, byRule: true)
    }

    /// Where it goes, in words: "Pilatus · ALTY-60", "Pilatus · a new ticket each time", "Pilatus".
    var whereWords: String {
        let t = ticket ?? (newTicket ? "a new ticket each time" : nil)
        return t.map { "\(workspaceName) · \($0)" } ?? workspaceName
    }
}

let rulesMax = 50

/// A meeting's title as a rule keeps it: one line, at most 120 characters. Kept and looked up through this one
/// function, so a longer title finds its rule again (ORCH-5525).
func ruleTitle(_ s: String) -> String { String(oneLine(s).prefix(120)) }

/// The words a title is matched by: one line, lower case, single spaces.
func ruleKey(_ s: String) -> String {
    oneLine(s).lowercased().split(whereSeparator: { $0.isWhitespace }).joined(separator: " ")
}

/// A repeating event's series as a short hash of the calendar's id for it (the same for every time it repeats).
func seriesHash(_ id: String) -> String {
    SHA256.hash(data: Data(id.utf8)).prefix(12).map { String(format: "%02x", $0) }.joined()
}

/// The rule for a meeting: its series first, else the same title, but never a rule of another series (two clients'
/// "Weekly sync" stay apart). Pure, checked by --selftest.
func ruleFor(_ rules: [MeetingRule], title: String?, series: String?) -> MeetingRule? {
    if let s = series, let r = rules.first(where: { $0.series == s }) { return r }
    guard let t = title.map({ ruleKey(ruleTitle($0)) }), !t.isEmpty else { return nil }
    return rules.first { ruleKey($0.title) == t && ($0.series == nil || series == nil) }
}

/// The rules with `r` added (or replacing the one for the same meeting), newest first, at most rulesMax.
func rulesWith(_ rules: [MeetingRule], _ r: MeetingRule) -> [MeetingRule] {
    let key = ruleKey(r.title)
    let rest = rules.filter { o in
        if let s = r.series, let os = o.series { return s != os }  // two series: apart, even with one title
        // a rule without a series replaces only the one without a series: the series rules of that title stay
        if r.series == nil && o.series != nil { return true }
        return ruleKey(o.title) != key
    }
    return Array(([r] + rest).prefix(rulesMax))
}

/// The rules without this one: a series rule by its series, a rule without a series by its title (only rules
/// without a series). Two clients' "Weekly sync" series stay apart (ORCH-3801).
func rulesWithout(_ rules: [MeetingRule], _ r: MeetingRule) -> [MeetingRule] {
    rules.filter { o in
        if let s = r.series { return o.series != s }
        return o.series != nil || ruleKey(o.title) != ruleKey(r.title)
    }
}

/// The calendar event running now (or starting within 10 minutes): not all-day, the one whose start is nearest.
func eventAt(_ events: [CalendarEvent], now: Date) -> CalendarEvent? {
    eventAt(events, now: now, early: 600)
}

/// `early`: how long before its start an event already counts (10 minutes for a call joined early; 0 for Record Now).
func eventAt(_ events: [CalendarEvent], now: Date, early: Double) -> CalendarEvent? {
    events.filter { !$0.allDay && $0.start.addingTimeInterval(-early) <= now && now < $0.end && !oneLine($0.title).isEmpty }
        .min { abs($0.start.timeIntervalSince(now)) < abs($1.start.timeIntervalSince(now)) }
}

func readRules(_ home: URL) -> [MeetingRule] {
    guard let o = readObject(home.appendingPathComponent("rules.json"), max: 256 << 10), o["v"] as? Int == 1,
          let rows = o["rules"] as? [[String: Any]] else { return [] }
    return rows.prefix(rulesMax).compactMap { r in
        guard let t = r["title"] as? String, !oneLine(t).isEmpty, let w = r["workspace"] as? String, !w.isEmpty,
              w.count <= 200 else { return nil }
        let ticket = (r["ticket"] as? String).flatMap { $0.isEmpty || $0.count > 24 ? nil : $0 }
        return MeetingRule(title: ruleTitle(t), series: r["series"] as? String, workspace: w,
                           workspaceName: String(oneLine(r["workspace_name"] as? String ?? "Workspace").prefix(120)),
                           ticket: ticket, newTicket: r["new_ticket"] as? Bool ?? false, made: r["made"] as? String ?? "")
    }
}

@discardableResult
func writeRules(_ home: URL, _ rules: [MeetingRule]) -> Bool {
    let rows: [[String: Any]] = rules.prefix(rulesMax).map { r in
        var o: [String: Any] = ["title": r.title, "workspace": r.workspace, "workspace_name": r.workspaceName,
                                "new_ticket": r.newTicket, "made": r.made]
        if let s = r.series { o["series"] = s }
        if let t = r.ticket { o["ticket"] = t }
        return o
    }
    guard let d = try? JSONSerialization.data(withJSONObject: ["v": 1, "rules": rows], options: [.sortedKeys]) else { return false }
    try? FileManager.default.createDirectory(at: home, withIntermediateDirectories: true, attributes: [.posixPermissions: 0o700])
    return writePrivate(home, "rules.json", d)
}

/// What the card does with "Always for this meeting" when the person says yes: keep the rule for this choice, or
/// drop the one there was when it was unticked. "Only this Mac" changes nothing. Checked by --selftest.
func applyAlways(_ home: URL, meeting: CalendarEvent, choice c: CardChoice, always: Bool, workspaceName: String,
                 now: Date = Date()) {
    guard let w = c.workspace else { return }  // "Only this Mac" this once: the rule stays as it is
    var rules = readRules(home)
    if always {
        rules = rulesWith(rules, MeetingRule(title: ruleTitle(meeting.title), series: meeting.series,
                                             workspace: w, workspaceName: workspaceName, ticket: c.ticket,
                                             newTicket: c.newTicket, made: iso.string(from: now)))
    } else if let had = ruleFor(rules, title: meeting.title, series: meeting.series) {
        rules = rulesWithout(rules, had)
    } else { return }
    writeRules(home, rules)
}

func rulesSelftest() -> Int {
    var failed = 0
    func check(_ ok: Bool, _ what: String) { if !ok { failed += 1; print("FAIL \(what)") } }
    let a = MeetingRule(title: "Jour fixe Qualitätssicherung", series: "s1", workspace: "w1", workspaceName: "Kistler",
                        ticket: "ALTY-60", newTicket: false, made: "")
    let b = MeetingRule(title: "Weekly sync", series: nil, workspace: "w2", workspaceName: "Pilatus", ticket: nil,
                        newTicket: true, made: "")
    check(ruleFor([a, b], title: "Something else", series: "s1") == a, "the same series, even renamed")
    check(ruleFor([a, b], title: "  weekly   SYNC ", series: "s9") == b, "the same title, any case and spaces")
    check(ruleFor([a, b], title: "Weekly", series: nil) == nil, "another title: no rule")
    check(ruleFor([a], title: nil, series: nil) == nil, "no meeting: no rule")
    check(a.whereWords == "Kistler · ALTY-60" && b.whereWords == "Pilatus · a new ticket each time", "where it goes, in words")
    check(a.choice.byRule && a.choice.ticket == "ALTY-60" && a.choice.workspace == "w1", "a rule's card choice")
    var c = a; c.ticket = "ALTY-61"
    check(rulesWith([a, b], c) == [c, b], "a new rule for the same meeting replaces the old one")
    check(rulesWithout([a, b], b) == [a] && rulesWithout([a, b], a) == [b], "removed: only that rule")
    let many = (0..<60).map { MeetingRule(title: "M\($0)", series: nil, workspace: "w", workspaceName: "W", ticket: nil, newTicket: false, made: "") }
    check(rulesWith(many, a).count == rulesMax, "at most \(rulesMax) rules")
    let otherClient = MeetingRule(title: "Weekly sync", series: "s7", workspace: "w3", workspaceName: "Kistler", ticket: nil, newTicket: false, made: "")
    let theirs = MeetingRule(title: "Weekly sync", series: "s8", workspace: "w4", workspaceName: "Other", ticket: nil, newTicket: false, made: "")
    check(ruleFor([otherClient], title: "Weekly sync", series: "s8") == nil, "another series with the same title: no rule")
    check(ruleFor([otherClient], title: "Weekly sync", series: nil) == otherClient, "a one-off event with the title: the rule")
    check(rulesWith([otherClient], theirs).count == 2, "two series with one title are two rules")
    check(rulesWithout([otherClient, theirs], otherClient) == [theirs], "Remove of one series keeps the other with the same title")
    let oneOff = MeetingRule(title: "weekly SYNC", series: nil, workspace: "w5", workspaceName: "Me", ticket: nil, newTicket: false, made: "")
    check(rulesWithout([otherClient, oneOff, theirs], oneOff) == [otherClient, theirs], "Remove of the rule without a series keeps the series")
    check(rulesWith([otherClient, theirs], oneOff) == [oneOff, otherClient, theirs], "a rule without a series keeps the series rules")
    let t0 = Date(timeIntervalSince1970: 1_800_000_000)
    func ev(_ title: String, _ from: Double, _ to: Double, allDay: Bool = false) -> CalendarEvent {
        CalendarEvent(title: title, start: t0.addingTimeInterval(from * 60), end: t0.addingTimeInterval(to * 60), allDay: allDay, people: [])
    }
    check(eventAt([ev("Earlier", -60, -5), ev("Now", -2, 30), ev("Day", -600, 900, allDay: true)], now: t0)?.title == "Now", "the event running now")
    check(eventAt([ev("Soon", 8, 40)], now: t0)?.title == "Soon", "joined a few minutes early")
    check(eventAt([ev("Later", 20, 40), ev("", -5, 30)], now: t0) == nil, "nothing now, or no title: none")
    check(eventAt([ev("Long", -55, 5), ev("Next", 0, 30)], now: t0)?.title == "Next", "back to back: the one that starts now")
    check(eventAt([ev("Soon", 8, 40)], now: t0, early: 0) == nil, "Record Now: only a meeting that has started")
    check(seriesHash("abc") == seriesHash("abc") && seriesHash("abc") != seriesHash("abd") && seriesHash("x").count == 24, "series hash")
    let dir = FileManager.default.temporaryDirectory.appendingPathComponent("rules-\(UUID().uuidString)")
    check(readRules(dir).isEmpty, "no file: no rules")
    var meeting = ev("Jour fixe Qualitätssicherung", 0, 30); meeting.series = "s1"
    applyAlways(dir, meeting: meeting, choice: CardChoice(workspace: "w1", ticket: "ALTY-60"), always: true, workspaceName: "Kistler")
    let back = readRules(dir)
    check(back.count == 1 && back[0].ticket == "ALTY-60" && back[0].series == "s1" && back[0].workspaceName == "Kistler", "kept and read back")
    let mode = (try? FileManager.default.attributesOfItem(atPath: dir.appendingPathComponent("rules.json").path))?[.posixPermissions] as? Int
    check(mode == 0o600, "rules.json is private")
    applyAlways(dir, meeting: meeting, choice: CardChoice(workspace: nil, ticket: nil), always: true, workspaceName: "")
    check(readRules(dir).count == 1, "Only this Mac makes no rule and keeps the old one")
    applyAlways(dir, meeting: meeting, choice: CardChoice(workspace: "w1", ticket: "ALTY-60"), always: false, workspaceName: "Kistler")
    check(readRules(dir).isEmpty, "unticked: the rule is gone")
    // a title over 120 characters and no series: the rule is found again, and unticking removes it (ORCH-5525)
    let long = ev("Quarterly planning " + String(repeating: "x", count: 111), 0, 30)
    check(long.title.count == 130 && long.series == nil, "a 130 character title without a series")
    applyAlways(dir, meeting: long, choice: CardChoice(workspace: "w2", ticket: nil, newTicket: true), always: true, workspaceName: "Pilatus")
    let longRules = readRules(dir)
    check(longRules.count == 1 && longRules[0].title.count == 120, "a long title is kept cut to 120 characters")
    check(ruleFor(longRules, title: long.title, series: nil)?.workspace == "w2", "a long title finds its rule again")
    check(ruleFor(longRules, title: String(long.title.prefix(119)), series: nil) == nil, "a shorter other title: no rule")
    applyAlways(dir, meeting: long, choice: CardChoice(workspace: "w2", ticket: nil, newTicket: true), always: false, workspaceName: "Pilatus")
    check(readRules(dir).isEmpty, "unticked for a long title: the rule is gone")
    try? FileManager.default.removeItem(at: dir)
    print(failed == 0 ? "ok   always send this meeting to …" : "FAIL rules")
    return failed
}
