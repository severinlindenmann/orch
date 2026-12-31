import Foundation
import os

/// What the phone last knew, kept on disk so the Chats list and groups are there at once on the next launch while a refresh runs
/// in the background (prototype: one versioned JSON file, no database). It never leaves the phone and is deleted on sign-out.
struct LocalSnapshot: Codable, Equatable {
    static let currentVersion = 1
    /// Newest messages kept; older ones come back by scrolling up.
    static let messageLimit = 500
    /// General opens from what the phone kept, also offline (ORCH-6216): this many of its newest messages stay per
    /// workspace, however much the tickets wrote since, and at most `generalTotal` over all workspaces.
    static let generalLimit = 500, generalTotal = 2_000

    /// What is kept of `messages` (newest first). `wholeTo`: below that time messages are missing, so nothing older is
    /// kept (the next start would show the hole as if nothing had been said).
    static func kept(_ messages: [PhoneMessage], wholeTo: String? = nil) -> [PhoneMessage] {
        var perWorkspace: [String: Int] = [:], general = 0, out: [PhoneMessage] = []
        for (i, m) in messages.enumerated() {
            if let wholeTo, m.message.createdAt < wholeTo { break }
            let chat = m.message.ticket == nil && m.message.body.general == true
            if chat { perWorkspace[m.workspaceId, default: 0] += 1; general += 1 }
            if i < messageLimit || (chat && perWorkspace[m.workspaceId]! <= generalLimit && general <= generalTotal) { out.append(m) }
        }
        return out
    }

    var version = LocalSnapshot.currentVersion
    var phoneId: String
    var savedAt: Date
    var workspaces: [Workspace]
    var questions: [Question]
    var questionLog: [String: Question]
    /// Newest first, what `kept` leaves.
    var messages: [PhoneMessage]
    var updates: [TicketUpdate]
    var answers: [String: String]
    /// What this phone answered to results (ORCH-6358): nil in a file from before.
    var ownReviews: [String: OwnReview]? = nil
    /// Cursor for older messages; nil when the list was cut (the next refresh sets it again).
    var messagesNext: String?
    /// The device feed read so far (ORCH-3535, issue 4459): nil in a file from before, then the feed is read from the start.
    var feed: KeptFeed? = nil
    /// Envelope check verdicts of the kept rows (ORCH-4235): nil in a file from before, then each row is checked once more.
    var verdicts: [String: SignatureVerdicts.Saved]? = nil

    /// Lets go of what is old (ORCH-5789), so a file an older app grew for weeks is small from the first start on.
    /// `waiting`: tickets with something of this phone's not sent yet.
    mutating func forgetOld(waiting: Set<String>, now: Date = Date()) {
        let needed = FeedKeep.needed(questions: questions, answers: answers, messages: messages, waiting: waiting, now: now)
        feed?.fold?.forgetOld(now: now, needed: needed)
    }
}

/// Where the phone stopped reading the device feed (`/v1/feed`) and the fold that reading made: a start goes on from the
/// cursor. A cursor of another relay is refused there (422) and the feed is read again from the start. A fold that no
/// longer decodes (a newer or older app) is dropped alone: the rest of the snapshot stays.
struct KeptFeed: Codable, Equatable {
    var cursor: String
    var fold: V2Fold?

    init(cursor: String, fold: V2Fold) { self.cursor = cursor; self.fold = fold }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        cursor = try c.decode(String.self, forKey: .cursor)
        fold = try? c.decode(V2Fold.self, forKey: .fold)
    }
}

/// Ticket pictures and files the phone already downloaded (`GET /v1/phone/blobs/<id>`), kept on disk between starts
/// (ORCH-3535) next to the snapshot: never sent anywhere, deleted on sign-out, at most `limit` files (the oldest go).
enum BlobDiskCache {
    static let limit = 300

    static func directory(besideOutbox directory: URL) -> URL {
        directory.deletingLastPathComponent().appendingPathComponent(directory.lastPathComponent + "-blobs", isDirectory: true)
    }

    /// Only relay blob ids are file names here (letters, digits, _ and -): nothing else can name a path.
    static func file(_ id: String, in dir: URL) -> URL? {
        guard (1...80).contains(id.count), id.allSatisfy({ $0.isASCII && ($0.isLetter || $0.isNumber || $0 == "_" || $0 == "-") }) else { return nil }
        return dir.appendingPathComponent(id)
    }

    static func read(_ id: String, in dir: URL) -> Data? {
        guard let url = file(id, in: dir) else { return nil }
        PerfCount.add(.diskRead)
        if Thread.isMainThread { PerfCount.add(.mainThreadDisk) }
        let sp = PerfSignpost.begin("BlobDiskCache.read"); defer { PerfSignpost.end(sp) }
        return try? Data(contentsOf: url)
    }

    static func write(_ data: Data, id: String, in dir: URL) {
        guard let url = file(id, in: dir) else { return }
        PerfCount.add(.diskWrite)
        if Thread.isMainThread { PerfCount.add(.mainThreadDisk) }
        let sp = PerfSignpost.begin("BlobDiskCache.write"); defer { PerfSignpost.end(sp) }
        let fm = FileManager.default
        if !fm.fileExists(atPath: dir.path) {
            try? fm.createDirectory(at: dir, withIntermediateDirectories: true)
            BackupExclusion.exclude(dir)   // a copy of what the relay holds: never in a device or iCloud backup
        }
        try? data.write(to: url, options: [.atomic, .completeFileProtectionUntilFirstUserAuthentication])
        // ORCH-4235: the folder is listed once in `trimEvery` writes (and at the first write of a start), not on every write
        guard trimDue() else { return }
        let keys: [URLResourceKey] = [.contentModificationDateKey]
        guard let all = try? fm.contentsOfDirectory(at: dir, includingPropertiesForKeys: keys), all.count > limit else { return }
        let dated = all.map { ($0, (try? $0.resourceValues(forKeys: Set(keys)).contentModificationDate) ?? .distantPast) }
        for (old, _) in dated.sorted(by: { $0.1 < $1.1 }).prefix(all.count - limit) { try? fm.removeItem(at: old) }
    }

    static func delete(_ dir: URL) { try? FileManager.default.removeItem(at: dir) }

    /// Writes between two looks at the folder: it may hold up to `limit + trimEvery - 1` files for a moment.
    static let trimEvery = 20
    private final class Writes: @unchecked Sendable { let lock = NSLock(); var count = 0 }
    private static let writes = Writes()
    private static func trimDue() -> Bool {
        writes.lock.lock(); defer { writes.lock.unlock() }
        writes.count += 1
        return writes.count % trimEvery == 1
    }
}

/// Files that only mirror the relay or wait to be sent (blob cache, last lists, outbox) stay out of the device and
/// iCloud backup (ORCH-3698): message texts must not travel to a backup, and the phone's key and sign-in never do either.
enum BackupExclusion {
    static func exclude(_ url: URL) {
        var u = url, values = URLResourceValues()
        values.isExcludedFromBackup = true
        try? u.setResourceValues(values)
    }
}

/// Commands that did not reach the relay yet (their text included), beside the outbox: protected and kept out of
/// backups, which UserDefaults cannot be (ORCH-5174).
enum KeptCommands {
    /// Where they were before; moved to the file on the first read.
    static let oldDefaultsKey = "v2KeptCommands"

    static func url(besideOutbox directory: URL) -> URL {
        directory.deletingLastPathComponent().appendingPathComponent(directory.lastPathComponent + "-commands.json")
    }

    /// nil: there is a file, but it cannot be read now (before the first unlock); ask again later.
    static func load(_ url: URL, moving defaults: UserDefaults = .standard) -> [JSONValue]? {
        if let old = defaults.data(forKey: oldDefaultsKey) {
            let list = (try? JSONDecoder().decode([JSONValue].self, from: old)) ?? []
            if list.isEmpty || save(list, to: url) { defaults.removeObject(forKey: oldDefaultsKey) }
            return list
        }
        guard FileManager.default.fileExists(atPath: url.path) else { return [] }
        guard let data = try? Data(contentsOf: url) else { return nil }
        return (try? JSONDecoder().decode([JSONValue].self, from: data)) ?? []
    }

    /// The pairing is gone: nothing waiting is ever sent under the next one.
    static func wipe(besideOutbox directory: URL, defaults: UserDefaults = .standard) {
        defaults.removeObject(forKey: oldDefaultsKey)
        try? FileManager.default.removeItem(at: url(besideOutbox: directory))
    }

    @discardableResult
    static func save(_ list: [JSONValue], to url: URL) -> Bool {
        if list.isEmpty { try? FileManager.default.removeItem(at: url); return true }
        do {
            try FileManager.default.createDirectory(at: url.deletingLastPathComponent(), withIntermediateDirectories: true)
            try JSONEncoder().encode(list).write(to: url, options: [.atomic, .completeFileProtectionUntilFirstUserAuthentication])
        } catch { return false }
        BackupExclusion.exclude(url)   // an atomic write makes a new file: mark it every time
        return true
    }
}

/// Files of a message or ticket written to disk only to show or share them: one folder each under tmp, readable while
/// the phone is unlocked, removed when the view goes and all together at sign-out (ORCH-5174).
enum OpenedFiles {
    static let previewPrefix = "orch-preview-", videoPrefix = "orch-video-"

    static func folder(_ prefix: String, in root: URL = FileManager.default.temporaryDirectory) -> URL {
        root.appendingPathComponent(prefix + UUID().uuidString, isDirectory: true)
    }

    /// The file `name` (already a safe name) in a new folder of its own; nothing stays behind when the write fails.
    static func write(_ data: Data, name: String, prefix: String = previewPrefix, in root: URL = FileManager.default.temporaryDirectory) throws -> URL {
        let folder = folder(prefix, in: root)
        do {
            try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
            let url = folder.appendingPathComponent(name)
            try data.write(to: url, options: [.atomic, .completeFileProtection])
            return url
        } catch { try? FileManager.default.removeItem(at: folder); throw error }
    }

    static func removeAll(in root: URL = FileManager.default.temporaryDirectory) {
        let fm = FileManager.default
        for name in (try? fm.contentsOfDirectory(atPath: root.path)) ?? [] where name.hasPrefix(previewPrefix) || name.hasPrefix(videoPrefix) {
            try? fm.removeItem(at: root.appendingPathComponent(name))
        }
    }
}

enum LocalSnapshotStore {
    private static let log = Logger(subsystem: "io.severin.orch", category: "snapshot")

    /// Next to the outbox folder (not inside it: wiping the outbox must not be what removes or keeps the snapshot).
    static func url(besideOutbox directory: URL) -> URL {
        directory.deletingLastPathComponent().appendingPathComponent(directory.lastPathComponent + "-snapshot.json")
    }

    /// The snapshot for this phone, or nil. A file of another phone, another version or one that does not decode is deleted.
    static func load(from url: URL, phoneId: String) -> LocalSnapshot? {
        writer(for: url).flush()
        guard let data = try? Data(contentsOf: url) else { return nil }
        let decoder = JSONDecoder()
        guard let s = try? decoder.decode(LocalSnapshot.self, from: data), s.version == LocalSnapshot.currentVersion, s.phoneId == phoneId else {
            try? FileManager.default.removeItem(at: url)
            return nil
        }
        return s
    }

    static func save(_ snapshot: LocalSnapshot, to url: URL) { writer(for: url).submit(snapshot) }
    static func delete(at url: URL) { writer(for: url).delete() }
    /// Waits until queued writes and deletes have landed (tests, and the load at launch).
    static func flush(at url: URL) { writer(for: url).flush() }

    private static let lock = NSLock()
    nonisolated(unsafe) private static var writers: [URL: Writer] = [:]
    private static func writer(for url: URL) -> Writer {
        lock.lock(); defer { lock.unlock() }
        if let w = writers[url] { return w }
        let w = Writer(url: url); writers[url] = w; return w
    }

    /// Encodes and writes off the main actor, atomically; only the newest queued snapshot is written.
    private final class Writer: @unchecked Sendable {
        private static let queue = DispatchQueue(label: "io.severin.orch.snapshot", qos: .utility)
        private let url: URL
        private let lock = NSLock()
        private var pending: LocalSnapshot?
        private var scheduled = false
        init(url: URL) { self.url = url }

        func submit(_ snapshot: LocalSnapshot) {
            lock.lock(); pending = snapshot; let start = !scheduled; scheduled = true; lock.unlock()
            guard start else { return }
            Self.queue.async { [self] in
                while true {
                    lock.lock()
                    guard let next = pending else { scheduled = false; lock.unlock(); return }
                    pending = nil; lock.unlock()
                    do {
                        try FileManager.default.createDirectory(at: url.deletingLastPathComponent(), withIntermediateDirectories: true)
                        let data = try JSONEncoder().encode(next)
                        try data.write(to: url, options: [.atomic, .completeFileProtectionUntilFirstUserAuthentication])
                        BackupExclusion.exclude(url)   // an atomic write makes a new file: mark it every time (ORCH-3698)
                    } catch {
                        LocalSnapshotStore.log.error("snapshot save failed: \(error.localizedDescription, privacy: .public)")
                    }
                }
            }
        }

        /// Drops a queued write and removes the file, after any write already running.
        func delete() {
            lock.lock(); pending = nil; lock.unlock()
            Self.queue.async { [url] in try? FileManager.default.removeItem(at: url) }
        }
        func flush() { Self.queue.sync {} }
    }
}
