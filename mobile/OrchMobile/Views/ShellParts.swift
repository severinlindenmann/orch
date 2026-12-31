import SwiftUI

/// One shared minute clock for every avatar, presence line and list row (instead of a TimelineView each).
/// A view that reads `now` in its body is redrawn at the next full minute.
@MainActor @Observable
final class MinuteClock {
    static let shared = MinuteClock()
    private(set) var now = Date()
    private(set) var ticks = 0
    private var task: Task<Void, Never>?
    private init() { start() }
    private func start() {
        task = Task { [weak self] in
            while !Task.isCancelled {
                let t = Date().timeIntervalSinceReferenceDate
                try? await Task.sleep(for: .seconds(max(1, 60 - t.truncatingRemainder(dividingBy: 60))))
                guard let self else { return }
                self.now = Date(); self.ticks += 1
            }
        }
    }
}

struct ShellAvatar: View {
    let name: String
    var size: CGFloat = 46
    /// When set, shows the green dot while the workspace is online (re-checked every minute so "online" expires).
    var lastSeen: String?? = nil
    @Environment(AppModel.self) private var model: AppModel?
    private var tint: Color {
        let hash = name.utf8.reduce(UInt64(5381)) { ($0 &* 33) &+ UInt64($1) }
        return [Theme.brand, Color(red: 0.76, green: 0.64, blue: 0.88), Color(red: 0.85, green: 0.71, blue: 0.46)][Int(hash % 3)]
    }
    var body: some View {
        Text(String(name.trimmingCharacters(in: .whitespaces).prefix(1)).uppercased())
            .font(.system(size: size * 0.44, weight: .semibold)).foregroundStyle(tint)
            .frame(width: size, height: size).background(tint.opacity(0.18), in: RoundedRectangle(cornerRadius: Theme.Radius.avatar(size), style: .continuous))
            .overlay(alignment: .bottomTrailing) {
                if let lastSeen {
                    Circle().fill(WorkspaceStatus.of(connection: model?.connection ?? .ok, presence: Presence.of(lastSeen: lastSeen, now: MinuteClock.shared.now)).isOnline ? Theme.online : Theme.muted).frame(width: 8, height: 8)
                        .overlay(Circle().stroke(Theme.surface, lineWidth: 2))
                }
            }.accessibilityHidden(true)
    }
}

struct ShellBadge: View {
    let count: Int
    var muted = false
    var body: some View {
        if count > 0 {
            Text(count > 99 ? "99+" : "\(count)").themeFont(12, .semibold)
                .foregroundStyle(muted ? Theme.muted : Theme.onBrand).padding(.horizontal, 6).padding(.vertical, 3)
                .background(muted ? Theme.surface3 : Theme.brand, in: Capsule(style: .continuous)).accessibilityLabel("\(count) unread")
        }
    }
}

struct PresenceLine: View {
    let lastSeen: String?
    @Environment(AppModel.self) private var model: AppModel?
    var body: some View {
        let now = MinuteClock.shared.now
        let status = WorkspaceStatus.of(connection: model?.connection ?? .ok, presence: Presence.of(lastSeen: lastSeen, now: now))
        HStack(spacing: 5) {
            Circle().fill(status.isOnline ? Theme.online : Theme.muted).frame(width: 7, height: 7).accessibilityHidden(true)
            Text(status.text(now: now)).themeFont(13).foregroundStyle(Theme.muted)
        }.accessibilityElement(children: .combine)
    }
}

enum ShellTime {
    static func date(_ iso: String?) -> Date? {
        guard let iso else { return nil }
        let clean = String(iso.prefix(while: { $0 != "~" }))
        return SharedISO.iso.date(from: clean) ?? SharedISO.isoFraction.date(from: clean)
    }
    static func short(_ iso: String?, now: Date = Date(), calendar: Calendar = .current) -> String {
        guard let date = date(iso) else { return "" }
        if let yesterday = calendar.date(byAdding: .day, value: -1, to: now), calendar.isDate(date, inSameDayAs: yesterday) { return "Yesterday" }
        return formatted(date, calendar.isDate(date, inSameDayAs: now) ? "HH:mm" : "d MMM", timeZone: calendar.timeZone)
    }
    /// "09:35", the one clock of every screen.
    static func clock(_ date: Date) -> String { formatted(date, "HH:mm") }
    static func day(_ iso: String?) -> String {
        guard let date = date(iso) else { return "" }
        if Calendar.current.isDateInToday(date) { return "today" }
        if Calendar.current.isDateInYesterday(date) { return "yesterday" }
        return formatted(date, "EEE d MMM")
    }
    /// "09:35" of a line under a day's heading; "" when the time is not known.
    static func clock(_ iso: String?) -> String { date(iso).map { clock($0) } ?? "" }
    static func heading(_ iso: String?) -> String { date(iso).map { heading($0) } ?? "" }
    /// The heading over the lines of one day: "Today", "Yesterday", "Mon 21 Dec".
    static func heading(_ date: Date, now: Date = Date(), calendar: Calendar = .current) -> String {
        if calendar.isDate(date, inSameDayAs: now) { return "Today" }
        if let yesterday = calendar.date(byAdding: .day, value: -1, to: now), calendar.isDate(date, inSameDayAs: yesterday) { return "Yesterday" }
        return formatted(date, "EEE d MMM", timeZone: calendar.timeZone)
    }
    private static func formatted(_ date: Date, _ format: String, timeZone: TimeZone = .current) -> String {
        SharedISO.formatter(format, localeId: "en_GB", timeZone: timeZone).string(from: date)
    }
}

struct ShellChevron: View {
    var body: some View { Image(systemName: "chevron.right").themeFont(14).foregroundStyle(Theme.muted).accessibilityHidden(true) }
}

struct ShellCloseButton: View {
    let action: () -> Void
    var body: some View {
        Button(action: action) {
            Image(systemName: "xmark").themeFont(17).foregroundStyle(Theme.muted)
                .frame(width: 44, height: 44).background(Theme.surface2, in: Circle())
        }.buttonStyle(PressStyle()).accessibilityLabel("Close")
    }
}

struct ShellDivider: View {
    var body: some View { Rectangle().fill(Theme.border).frame(height: 0.5).accessibilityHidden(true) }
}
