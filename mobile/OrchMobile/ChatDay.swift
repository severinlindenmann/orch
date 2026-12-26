import Foundation

/// Chat dates follow the local wall clock, including on daylight-saving changes.
enum ChatDay {
    static let queuedNote = "Waiting · will send when online"
    typealias Day = (day: String, items: [ConvItem])

    static func key(for date: Date, calendar: Calendar = .current) -> String {
        let components = calendar.dateComponents([.year, .month, .day, .hour], from: date)
        let start = calendar.date(from: DateComponents(year: components.year, month: components.month, day: components.day)) ?? date
        let day = (components.hour ?? 0) < 4 ? calendar.date(byAdding: .day, value: -1, to: start) ?? start : start
        let c = calendar.dateComponents([.year, .month, .day], from: day)
        return String(format: "%04d-%02d-%02d", c.year ?? 0, c.month ?? 0, c.day ?? 0)
    }

    static func key(of item: ConvItem, calendar: Calendar = .current) -> String {
        if let day = item.day { return day }
        if let date = SharedISO.iso.date(from: item.at) ?? SharedISO.isoFraction.date(from: item.at) { return key(for: date, calendar: calendar) }
        return String(item.at.prefix(10))
    }

    /// Earlier days, and what shows as today. A line dated after `today` is shown with today's: the workspace stamps
    /// its own day (`body.day`: another time zone, or a clock that passes 04:00 a little before the phone's), and a
    /// line in neither half was not shown at all until the phone's day caught up.
    static func split(_ items: [ConvItem], today: String) -> (past: [Day], today: [ConvItem]) {
        var past: [String: [ConvItem]] = [:], now: [ConvItem] = []
        for item in items {
            let day = key(of: item)
            if day < today { past[day, default: []].append(item) } else { now.append(item) }
        }
        return (past.keys.sorted().map { ($0, past[$0] ?? []) }, now)
    }

    /// The messages of one local day. A chat can hold thousands: a date is worked out only for those written within a day
    /// of it (a local day reaches from the UTC date before it to the one after).
    static func items(_ items: [ConvItem], on day: String) -> [ConvItem] {
        let c = day.split(separator: "-").compactMap { Int($0) }
        var utc = Calendar(identifier: .gregorian); utc.timeZone = TimeZone(secondsFromGMT: 0)!
        guard c.count == 3, let mid = utc.date(from: DateComponents(year: c[0], month: c[1], day: c[2])) else { return items.filter { key(of: $0) == day } }
        let near = Set([-1.0, 0, 1].map { String(SharedISO.iso.string(from: mid.addingTimeInterval($0 * 86_400)).prefix(10)) })
        return items.filter { ($0.day != nil || near.contains(String($0.at.prefix(10)))) && key(of: $0) == day }
    }

    static func label(forDay day: String, today: String) -> String {
        if day == today { return "Today" }
        let formatter = DateFormatter()
        formatter.locale = Locale(identifier: "en_US_POSIX")
        formatter.calendar = Calendar(identifier: .gregorian)
        formatter.timeZone = TimeZone(secondsFromGMT: 0)
        formatter.dateFormat = "yyyy-MM-dd"
        guard let date = formatter.date(from: day), let current = formatter.date(from: today) else { return day }
        if formatter.calendar.date(byAdding: .day, value: -1, to: current) == date { return "Yesterday" }
        formatter.dateFormat = "EEE d MMM"
        return formatter.string(from: date)
    }

    /// One search rule for Older messages: the trimmed query, case-insensitive; an empty query matches everything.
    static func matches(_ text: String, _ q: String) -> Bool {
        let query = q.trimmingCharacters(in: .whitespacesAndNewlines)
        return query.isEmpty || text.localizedCaseInsensitiveContains(query)
    }

    /// Keep whole days so opening a search result retains its surrounding conversation.
    static func search(_ days: [Day], _ q: String) -> [Day] {
        days.filter { $0.items.contains { matches($0.preview, q) } }
    }

    /// Finished groups in Older messages are searched by their title.
    static func searchTitles<T>(_ items: [T], _ q: String, title: (T) -> String) -> [T] {
        items.filter { matches(title($0), q) }
    }

    /// What Older messages shows for a search: no history at all (whatever the query), the matching days, or "no match" for the trimmed term.
    enum Found { case noHistory, days([Day]), noMatch(String) }

    static func find(_ days: [Day], _ q: String) -> Found {
        if days.isEmpty { return .noHistory }
        let hits = search(days, q)
        return hits.isEmpty ? .noMatch(q.trimmingCharacters(in: .whitespacesAndNewlines)) : .days(hits)
    }

    static func noMatchText(_ term: String) -> String { "No older messages in this chat match “\(term)”." }
    static func noGroupMatchText(_ term: String) -> String { "No finished groups match “\(term)”." }

    /// The transport direction decides; `by` may only add "you typed it on the dashboard" to a workspace text
    /// (contract chat-groups §1/G4: only the Chat's own workspace speaks as "you", and only via the dashboard).
    static func side(by: String?, via: String? = nil, fromPhone: Bool) -> ConvItem.Side {
        if fromPhone { return .me }
        return by == "you" && via == "dashboard" ? .me : .them
    }
}

/// Shared ISO-8601 parsers: creating one per call (per row) is slow.
enum SharedISO {
    nonisolated(unsafe) static let relative: RelativeDateTimeFormatter = {
        let f = RelativeDateTimeFormatter(); f.unitsStyle = .full; return f
    }()
    nonisolated(unsafe) private static var patterns: [String: DateFormatter] = [:]
    private static let patternLock = NSLock()
    /// One shared DateFormatter per (pattern, locale id, time zone id); creating one per call is slow.
    static func formatter(_ pattern: String, localeId: String? = nil, timeZone: TimeZone = .current) -> DateFormatter {
        let key = "\(pattern)|\(localeId ?? "")|\(timeZone.identifier)"
        patternLock.lock(); defer { patternLock.unlock() }
        if let f = patterns[key] { return f }
        let f = DateFormatter()
        if let localeId { f.locale = Locale(identifier: localeId) }
        f.dateFormat = pattern; f.timeZone = timeZone
        patterns[key] = f
        return f
    }
    nonisolated(unsafe) static let iso = ISO8601DateFormatter()
    nonisolated(unsafe) static let isoFraction: ISO8601DateFormatter = {
        let f = ISO8601DateFormatter(); f.formatOptions.insert(.withFractionalSeconds); return f
    }()
}
