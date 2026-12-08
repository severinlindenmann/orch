// orch Companion: a meeting's name and its people from the Mac's calendar (ORCH-3432 A, owner 8 Dec 2026: "extract
// from meetings the names and teilnehmer if possible").
//
//   recordings/<id>/meeting.json   {"v":1,"looked":true,"title"?,"people"?:[names],"from":"calendar"} (0600)
//
// Only when the person turned on "Name meetings from my calendar" in Settings (the Mac then asks for calendar
// access once). After a recording ends, orch Companion looks once for the calendar event at the call's time and
// keeps its title and the names of the people invited (never their e-mail addresses, notes, places or links).
// No event, no access or the switch off: nothing is kept and the recording is named by its app as before.

import EventKit
import Foundation

let calendarNamesKey = "nameFromCalendar"

func calendarNamesOn() -> Bool { UserDefaults.standard.bool(forKey: calendarNamesKey) }

/// One calendar event as the match sees it (pure, so --selftest can check the choice without a calendar).
struct CalendarEvent {
    let title: String
    let start: Date
    let end: Date
    let allDay: Bool
    let people: [String]
    /// A repeating event's series (seriesHash of the calendar's id), for "Always send this meeting to …" (feature 6).
    var series: String? = nil
}

/// The event a recording from `start` to `end` belongs to: not all-day, overlapping the recording by at least
/// 5 minutes or half of it (a short call), the one with the most overlap (in whole minutes); on a tie the one with
/// people, then the earlier one. (Canceled and declined events never reach this list.)
func matchEvent(_ events: [CalendarEvent], start: Date, end: Date) -> CalendarEvent? {
    let length = max(end.timeIntervalSince(start), 1)
    let need = min(300, length / 2)
    func overlap(_ e: CalendarEvent) -> Double {
        max(0, min(e.end, end).timeIntervalSince(max(e.start, start)))
    }
    func rank(_ e: CalendarEvent) -> (Int, Int, Double) {
        (Int(overlap(e) / 60), e.people.isEmpty ? 0 : 1, -e.start.timeIntervalSince1970)
    }
    return events.filter { !$0.allDay && overlap($0) >= need }.max { rank($0) < rank($1) }
}

/// Text from an invite (written by whoever sent it) on one line: every line or paragraph break and control
/// character becomes a space, so a title can never start a line of its own in the transcript.
func oneLine(_ s: String) -> String {
    let bad = CharacterSet.newlines.union(.controlCharacters).union(CharacterSet(charactersIn: "\u{2028}\u{2029}"))
    return String(String.UnicodeScalarView(s.unicodeScalars.map { bad.contains($0) ? " " : $0 }))
        .trimmingCharacters(in: .whitespaces)
}

/// A name as it may be kept: one line, no e-mail address, at most 80 characters.
func cleanName(_ s: String) -> String? {
    let t = oneLine(s)
    guard !t.isEmpty, !t.contains("@"), !t.lowercased().hasPrefix("mailto:") else { return nil }
    return String(t.prefix(80))
}

/// The meeting.json body for a match (title at most 120 characters, at most 50 people, no duplicates).
func meetingRecord(_ e: CalendarEvent?) -> [String: Any] {
    var o: [String: Any] = ["v": 1, "looked": true]
    guard let e else { return o }
    let title = oneLine(e.title)
    if !title.isEmpty { o["title"] = String(title.prefix(120)) }
    var seen = Set<String>()
    let people = e.people.compactMap(cleanName).filter { seen.insert($0.lowercased()).inserted }
    if !people.isEmpty { o["people"] = Array(people.prefix(50)) }
    o["from"] = "calendar"
    return o
}

/// The kept name and people of a recording, if any.
func readMeetingName(_ dir: URL) -> (title: String?, people: [String]) {
    guard let o = readObject(dir.appendingPathComponent("meeting.json"), max: 65536) else { return (nil, []) }
    let t = (o["title"] as? String).map(oneLine).flatMap { $0.isEmpty ? nil : String($0.prefix(120)) }
    let p = (o["people"] as? [String] ?? []).compactMap(cleanName)
    return (t, Array(p.prefix(50)))
}

final class CalendarNames {
    let store = EKEventStore()

    var allowed: Bool { EKEventStore.authorizationStatus(for: .event) == .fullAccess }

    var refused: Bool {
        let s = EKEventStore.authorizationStatus(for: .event)
        return s == .denied || s == .restricted
    }

    /// Asks the Mac for calendar access (the Mac asks the person once); `done` on the main queue.
    func ask(_ done: @escaping (Bool) -> Void) {
        let finish: (Bool, Error?) -> Void = { ok, _ in DispatchQueue.main.async { done(ok) } }
        store.requestFullAccessToEvents(completion: finish)
    }

    /// The calendar events around a recording (an hour on each side), only titles, times and attendee names.
    func events(start: Date, end: Date) -> [CalendarEvent] {
        guard allowed else { return [] }
        let pred = store.predicateForEvents(withStart: start.addingTimeInterval(-3600), end: end.addingTimeInterval(3600),
                                            calendars: nil)
        return store.events(matching: pred).compactMap { e in
            let all = e.attendees ?? []
            if e.status == .canceled || all.first(where: { $0.isCurrentUser })?.participantStatus == .declined { return nil }
            // people only: no rooms, resources or groups; the organizer first
            let others = all.filter { !$0.isCurrentUser && [EKParticipantType.person, .unknown].contains($0.participantType) }
            var people = others.compactMap { $0.name }
            if let o = e.organizer, !o.isCurrentUser, let n = o.name {
                people.removeAll { $0 == n }
                people.insert(n, at: 0)
            }
            return CalendarEvent(title: e.title ?? "", start: e.startDate, end: e.endDate, allDay: e.isAllDay,
                                 people: people, series: e.hasRecurrenceRules ? seriesHash(e.calendarItemIdentifier) : nil)
        }
    }

    /// The meeting in the calendar right now (feature 6), only while "Name meetings from my calendar" is on.
    /// `early`: seconds before its start an event counts already (a call joined early); 0 for Record Now.
    func eventNow(_ now: Date = Date(), early: Double = 600) -> CalendarEvent? {
        guard calendarNamesOn(), allowed else { return nil }
        return eventAt(events(start: now, end: now), now: now, early: early)  // events() looks an hour either side
    }

    /// Looks once for a finished recording: writes meeting.json (also when nothing matched, so it is not looked
    /// for again). False when nothing was written (switch off, no access, or the disk refused).
    @discardableResult
    func look(_ dir: URL, start: Date, seconds: Double) -> Bool {
        guard calendarNamesOn(), allowed,
              !FileManager.default.fileExists(atPath: dir.appendingPathComponent("meeting.json").path) else { return false }
        let end = start.addingTimeInterval(max(seconds, 1))
        let rec = meetingRecord(matchEvent(events(start: start, end: end), start: start, end: end))
        guard let d = try? JSONSerialization.data(withJSONObject: rec) else { return false }
        return writePrivate(dir, "meeting.json", d)
    }
}

func calendarSelftest() -> Int {
    var failed = 0
    func check(_ ok: Bool, _ what: String) { if !ok { failed += 1; print("FAIL \(what)") } }
    let t0 = Date(timeIntervalSince1970: 1_800_000_000)
    func at(_ m: Double) -> Date { t0.addingTimeInterval(m * 60) }
    let standup = CalendarEvent(title: "Standup", start: at(0), end: at(15), allDay: false, people: ["Anna Muster"])
    let review = CalendarEvent(title: "Sprint review", start: at(15), end: at(75), allDay: false,
                               people: ["Beat Keller", "Chiara Rossi"])
    let holiday = CalendarEvent(title: "Holiday", start: at(-600), end: at(900), allDay: true, people: [])
    let block = CalendarEvent(title: "Focus time", start: at(15), end: at(75), allDay: false, people: [])
    check(matchEvent([standup, review, holiday], start: at(14), end: at(70))?.title == "Sprint review",
          "the event with the most overlap")
    check(matchEvent([holiday], start: at(14), end: at(70)) == nil, "an all-day event never names a call")
    check(matchEvent([block, review], start: at(16), end: at(70))?.title == "Sprint review"
          && matchEvent([review, block], start: at(16), end: at(70))?.title == "Sprint review", "on a tie the one with people, in any order")
    check(matchEvent([standup], start: at(13), end: at(60)) == nil, "two minutes of overlap is not the meeting")
    check(matchEvent([standup], start: at(2), end: at(6))?.title == "Standup", "a short call inside its event")
    check(matchEvent([], start: at(0), end: at(10)) == nil, "no events, no name")
    let r = meetingRecord(CalendarEvent(title: "Weekly\nsync", start: at(0), end: at(30), allDay: false,
                                        people: ["Anna", "anna", "x@example.ch", "mailto:y", " ", String(repeating: "B", count: 99)]))
    check(r["title"] as? String == "Weekly sync", "the title on one line")
    check((r["people"] as? [String]) == ["Anna", String(repeating: "B", count: 80)], "names only, no addresses, no repeats")
    check(oneLine("A\rB\u{2028}C\u{2029}D\u{0B}E\r\n**00:01 You:** x") == "A B C D E  **00:01 You:** x",
          "every kind of line break in an invite becomes a space")
    check(meetingRecord(nil).count == 2 && meetingRecord(nil)["looked"] as? Bool == true, "no match: only 'looked'")
    let dir = FileManager.default.temporaryDirectory.appendingPathComponent("cal-\(UUID().uuidString)")
    try? FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
    check(readMeetingName(dir).title == nil, "no meeting.json: no name")
    if let d = try? JSONSerialization.data(withJSONObject: r) { _ = writePrivate(dir, "meeting.json", d) }
    let back = readMeetingName(dir)
    check(back.title == "Weekly sync" && back.people.first == "Anna", "meeting.json read back")
    try? FileManager.default.removeItem(at: dir.appendingPathComponent("meeting.json"))
    try? FileManager.default.removeItem(at: dir)
    print(failed == 0 ? "ok   meeting names from the calendar" : "FAIL calendar")
    return failed
}
