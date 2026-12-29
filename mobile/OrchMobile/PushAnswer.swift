import Foundation
import UserNotifications

/// Answer buttons on a question's notification (ORCH-5927): only for a plain question with two or three short options,
/// read from the workspace's own checked message, never from the relay's own words. Any other question has no such buttons
/// and opens the app. Compiled into the app and the notification extension.
enum PushAnswer {
    struct Choice: Equatable, Sendable { let id: String; let label: String }

    /// A label up to this long fits one button on a 390 point phone.
    static let maxLabel = 28
    /// A longer question is cut on the notification (PushCheck.maxChars, with room for "ABCD-123456789 · "): who answers
    /// there has read all of it, so a cut one is answered in the app.
    static let maxQuestion = PushCheck.maxChars - 17
    static let openAction = "orch.open", openTitle = "Open the ticket"
    private static let optionPrefix = "orch.option.", categoryPrefix = "orch.answer."

    /// The options of a checked `orch.msg/2` request that fit on a notification, the recommended one first; empty = the
    /// person reads it in the app (a review, an offer, pictures, more text, long or too many options, too late).
    static func choices(_ m: [String: MessageSignature.JSON], now: Date = Date()) -> [Choice] {
        guard m["kind"]?.string == "request", m["subtype"]?.string == "question", m["details"] == nil, m["attachments"] == nil,
              let summary = m["summary"]?.string, summary.count <= maxQuestion,
              let request = m["request"]?.object, let options = request["options"]?.array, (2...3).contains(options.count),
              (request["respondents"]?.array ?? []).contains(where: { $0.string?.hasPrefix("human:") == true }) else { return [] }
        if let e = request["expires_at"]?.string {
            guard let end = ISO8601DateFormatter().date(from: e), end > now else { return [] }
        }
        let body = m["body"]?.object ?? [:]
        // a permission or an offer is more than a word: it is read in the app
        // (`because`, why an answer is suggested, is read in the app and changes no answer: ORCH-6361)
        guard Set(body.keys).isSubset(of: ["question_id", "general", "because"]) else { return [] }
        var found: [(Choice, Bool)] = []
        for o in options {
            guard let o = o.object, o["file"] == nil, let id = o["id"]?.string, let label = o["label"]?.string,
                  id.range(of: "^[a-z0-9_-]{1,64}$", options: .regularExpression) != nil, id != "other",
                  !label.isEmpty, label.count <= maxLabel, label == label.trimmingCharacters(in: .whitespacesAndNewlines),
                  !label.unicodeScalars.contains(where: { CharacterSet.controlCharacters.union(.newlines).contains($0) || $0.properties.isDefaultIgnorableCodePoint }) else { return [] }
            found.append((Choice(id: id, label: label), o["recommended"] == .bool(true)))
        }
        guard Set(found.map(\.0.id)).count == found.count, Set(found.map(\.0.label)).count == found.count else { return [] }
        // "Once, Always, No" is a permission: read in the app
        guard !found.contains(where: { $0.0.label.lowercased() == "always" }) else { return [] }
        return found.filter(\.1).map(\.0) + found.filter { !$0.1 }.map(\.0)
    }

    static func categoryId(_ messageId: String) -> String { categoryPrefix + messageId }
    static func isOurs(_ category: String) -> Bool { category.hasPrefix(categoryPrefix) }

    /// One category per question: its own options as buttons. `.authenticationRequired`: a locked phone asks for Face ID
    /// first; the answer goes without opening the app.
    static func category(_ messageId: String, _ choices: [Choice]) -> UNNotificationCategory {
        let answers = choices.map { UNNotificationAction(identifier: optionPrefix + $0.id, title: $0.label, options: [.authenticationRequired]) }
        let open = UNNotificationAction(identifier: openAction, title: openTitle, options: [.foreground])
        return UNNotificationCategory(identifier: categoryId(messageId), actions: answers + [open], intentIdentifiers: [], options: [])
    }

    /// The option a tapped button stands for; nil = a tap on the notification itself, or Open.
    static func option(of action: String) -> String? {
        action.hasPrefix(optionPrefix) ? String(action.dropFirst(optionPrefix.count)) : nil
    }

    /// The ticket's key as the workspace wrote it in the question: the one a notification with buttons may show.
    static func key(_ m: [String: MessageSignature.JSON]) -> String? { m["ticket"]?.object?["key"]?.string }

    /// Makes this question's buttons known to iOS, one question after the other: two that arrive together would each
    /// write the list without the other's.
    static func register(_ messageId: String, _ choices: [Choice]) async {
        await line.run {
            let center = UNUserNotificationCenter.current()
            let delivered = Set(await center.deliveredNotifications().map(\.request.content.categoryIdentifier))
            let known = await center.notificationCategories()
            // the newest ones stay also before iOS lists their notification; older ones as long as it is there
            let recent = recentIds(adding: categoryId(messageId))
            let kept = known.filter { $0.identifier != categoryId(messageId) && (!isOurs($0.identifier) || recent.contains($0.identifier) || delivered.contains($0.identifier)) }
            center.setNotificationCategories(kept.union([category(messageId, choices)]))
            _ = await center.notificationCategories()   // iOS stores them on the side: read back, or the buttons are missing
        }
    }
    private static let line = Line()
    private actor Line {
        private var last: Task<Void, Never>?
        func run(_ work: @escaping @Sendable () async -> Void) async {
            let before = last
            let task = Task { await before?.value; await work() }
            last = task
            await task.value
        }
    }
    static func recentIds(adding id: String, in store: UserDefaults = .standard) -> [String] {
        let ids = Array((store.stringArray(forKey: "answerCategories") ?? []).filter { $0 != id }.suffix(19)) + [id]
        store.set(ids, forKey: "answerCategories")
        return ids
    }
}
