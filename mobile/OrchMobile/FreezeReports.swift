import Foundation

/// ORCH-4240 (step 4 of the smoothness plan): opt-in. After a freeze the phone sends its smoothness report to one of the
/// person's own workspaces, as a drop to that workspace's Inbox through their own relay (no other service). Off until
/// the person turns it on in Settings > Test build; at most once a day; the report holds no message text.
@MainActor
enum FreezeReports {
    /// The workspace the report goes to (`ws_…`); absent = off.
    nonisolated static let toKey = "freezeReportsTo"
    nonisolated static let sentKey = "freezeReportsSentAt"
    nonisolated static let every: TimeInterval = 86_400

    /// One report: there was a freeze since the last one, and the last one is at least a day old.
    nonisolated static func due(lastSent: Date?, freeze: Date?, now: Date) -> Bool {
        guard let freeze else { return false }
        guard let lastSent else { return true }
        return freeze > lastSent && now.timeIntervalSince(lastSent) >= every
    }

    /// Saves the report as a drop when one is due; `SharedDropSender` then takes it to the workspace, with its retries.
    /// `workspaces`: the paired ones (a picked workspace that is gone gets nothing, and no other one does).
    @discardableResult
    static func queueIfDue(_ store: SharedDropStore, workspaces: [String], defaults: UserDefaults = .standard, now: Date = Date(),
                           freeze: () async -> Date? = { await PerfLog.shared.lastFreeze() },
                           report: () async -> URL? = { await PerfLog.shared.exportFile() }) async -> Bool {
        guard let to = defaults.string(forKey: toKey), workspaces.contains(to) else { return false }
        let last = defaults.object(forKey: sentKey) as? Date
        if let last, now.timeIntervalSince(last) < every { return false }
        guard due(lastSent: last, freeze: await freeze(), now: now) else { return false }
        // Marked before the report is made: a second load meanwhile does not make a second one.
        guard defaults.object(forKey: sentKey) as? Date == last else { return false }
        defaults.set(now, forKey: sentKey)
        guard let file = await report(),
              (try? store.write(files: [(file, file.lastPathComponent, "public.json")], text: "iPhone smoothness report after a freeze",
                                moving: true, now: now, workspace: to)) != nil else {
            defaults.set(last, forKey: sentKey)
            return false
        }
        return true
    }

    /// Sign-out: off again.
    nonisolated static func clear(_ defaults: UserDefaults = .standard) {
        defaults.removeObject(forKey: toKey)
        defaults.removeObject(forKey: sentKey)
    }
}
