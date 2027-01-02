import CryptoKit
import Foundation

// Send to orch (ORCH-4004, built on the share spike ORCH-4003; plan ORCH-3997 "The share extension only copies"): the
// share extension saves what the person shared into the folder it shares with the app (the app group), as it is, with
// a small list and where it goes (workspace, Inbox only or a ticket). The app uploads the originals and hands them to
// the workspace's Inbox (`POST /v1/phone/send` with `drop: true`). This file is built into the app and into the share
// extension (OrchShare), so it only uses Foundation.

/// One share: the files as they came (bytes and metadata kept, ORCH-3998), the words, and where it goes.
struct SharedDrop: Codable, Sendable, Equatable, Identifiable {
    static let currentFormat = "orch.drop/1"
    struct File: Codable, Sendable, Equatable {
        var file: String      // name inside the drop's folder
        var name: String      // the name it had
        var type: String      // uniform type identifier, e.g. public.heic
        var size: Int
        var sha256: String
        /// "voice" for a voice note the person recorded in the share sheet; nil for a shared file.
        var kind: String? = nil
        /// Seconds, voice notes only.
        var duration: Int? = nil
    }
    var format: String = SharedDrop.currentFormat
    var id: String
    /// The paired phone it was saved under: after a sign-out or a new pairing the app never sends it.
    var phone: String
    var createdAt: String
    var text: String?
    var files: [File]
    /// The workspace it goes to (`ws_…`); nil = the first paired one when the app sends it.
    var workspace: String? = nil
    /// The ticket the person picked (`t_…`); nil = Inbox only.
    var ticket: String? = nil
    /// The picked ticket as the sheet showed it ("ORCH-412 Kitchen offer Meier"), for the phone's own lists.
    var ticketLabel: String? = nil
    /// The share extension started the background upload itself (`ShareSessions.share`); the app waits for it a while.
    var extensionUpload: Bool? = nil
}

/// Where a share is, in the phone's words: it stays "On this phone" until the workspace confirms it.
enum SharedDropPhase: String, Codable, Sendable, Equatable {
    case onPhone, inWorkspace, couldNotSend
    var words: String {
        switch self {
        case .onPhone: "On this phone"
        case .inWorkspace: "In the workspace"
        case .couldNotSend: "Could not send"
        }
    }
}

/// What the app did with a drop. Only the app writes it, next to the extension's list (one writer per file).
struct SharedDropState: Codable, Sendable, Equatable {
    var blobIds: [String: String] = [:]   // SharedDrop.File.file -> blob id at the relay
    /// All files are up (the spike's mark); the drop message goes next.
    var sentAt: String?
    /// The relay's id of the drop message (`POST /v1/phone/send`); the workspace's ack names it.
    var messageId: String? = nil
    /// The workspace confirmed it ("In the Inbox: 3 items" / "On ORCH-412: 3 items"); the files are gone from the phone.
    var confirmedAt: String? = nil
    var answer: String? = nil
    /// Uploads that came back with another SHA-256 than the file (a changed or broken copy) or a refusal.
    var badTries: Int = 0
    /// One voice note: what was said, or a plain sentence why there are no words (then `spoken` is false).
    struct VoiceNote: Codable, Sendable, Equatable { var text: String; var spoken: Bool }
    /// The words of its voice notes (SharedDrop.File.file -> note), written down by the app (`DropWords`).
    var words: [String: VoiceNote]? = nil

    static let maxBadTries = 3
    var phase: SharedDropPhase {
        if confirmedAt != nil { return .inWorkspace }
        return badTries >= Self.maxBadTries ? .couldNotSend : .onPhone
    }
}

/// What the share sheet needs from the app, written by the app into the app group (never a token or key): the paired
/// workspaces, their open tickets (newest first) and the ticket the person had open last on this phone.
struct ShareContext: Codable, Sendable, Equatable {
    struct TicketRow: Codable, Sendable, Equatable, Identifiable {
        var id: String          // t_…
        var key: String?        // ORCH-412
        var title: String
        var label: String { [key, title].compactMap { $0 }.joined(separator: " ") }
    }
    struct Workspace: Codable, Sendable, Equatable, Identifiable {
        var id: String          // ws_…
        var name: String
        var tickets: [TicketRow] = []
        /// The ticket open last on this phone in this workspace, if it is still open.
        var lastOpen: String? = nil
    }
    var phone: String
    var workspaces: [Workspace] = []
    static let maxTickets = 60
}

/// The drops folder in the app group: `<id>/drop.json` plus the files. A drop is written under `.tmp-<id>` and made
/// visible with one rename, so the app never reads half a drop.
struct SharedDropStore: Sendable {
    static let appGroup = "group.io.severin.orch"
    enum Problem: Error, Equatable { case notPaired, empty, tooMany, tooBig(String), notAFile(String) }

    let root: URL
    /// The relay takes at most 10 files in one message (message.schema.json attachments).
    var maxFiles = 10
    var maxFileBytes = 25 * 1024 * 1024   // the relay's blob limit today (SendRequest.maxBlobBytes)
    /// A drop the workspace confirmed, or one that never went, is forgotten after this long (spike finding 10).
    static let keepDays = 14

    /// The folder in the app group; nil when the app or extension was built without the app group entitlement.
    static func shared(appGroup: String = SharedDropStore.appGroup) -> SharedDropStore? {
        FileManager.default.containerURL(forSecurityApplicationGroupIdentifier: appGroup)
            .map { SharedDropStore(root: $0.appendingPathComponent("drops", isDirectory: true)) }
    }

    func folder(_ id: String) -> URL { root.appendingPathComponent(id, isDirectory: true) }
    private func listURL(_ id: String) -> URL { folder(id).appendingPathComponent("drop.json") }
    private func stateURL(_ id: String) -> URL { folder(id).appendingPathComponent("state.json") }
    private var phoneURL: URL { root.appendingPathComponent(".phone") }
    private var contextURL: URL { root.appendingPathComponent(".context.json") }
    private var choiceURL: URL { root.appendingPathComponent(".choice.json") }

    /// The paired phone id, written by the app (never a token or key); nil = not paired: the extension saves nothing.
    func pairedPhone() -> String? {
        (try? String(contentsOf: phoneURL, encoding: .utf8)).flatMap { $0.isEmpty ? nil : $0 }
    }
    func setPairedPhone(_ id: String?) {
        guard let id else { try? FileManager.default.removeItem(at: phoneURL); return }
        try? makeRoot()   // before the early return: a folder made by an older version is marked at the next start too
        guard pairedPhone() != id else { return }
        try? Data(id.utf8).write(to: phoneURL, options: .atomic)
    }
    /// The folder, kept out of device and iCloud backups with all it holds: originals, texts, names of workspaces and
    /// topics (ORCH-5174). Not BackupExclusion: the share extension is built without that file.
    private func makeRoot() throws {
        try FileManager.default.createDirectory(at: root, withIntermediateDirectories: true)
        var folder = root, values = URLResourceValues()
        values.isExcludedFromBackup = true
        try? folder.setResourceValues(values)
    }
    /// Sign-out: every drop, the pairing mark and the share sheet's lists go.
    func removeAll() { try? FileManager.default.removeItem(at: root) }

    // MARK: The share sheet's lists (app writes, extension reads)

    /// The app's lists, only when they belong to the paired phone.
    func context() -> ShareContext? {
        guard let phone = pairedPhone(),
              let c = try? JSONDecoder().decode(ShareContext.self, from: Data(contentsOf: contextURL)), c.phone == phone else { return nil }
        return c
    }
    func setContext(_ c: ShareContext) {
        guard context() != c else { return }
        try? makeRoot()
        try? JSONEncoder().encode(c).write(to: contextURL, options: .atomic)
    }

    /// The workspace the person sent to last (remembered by the share sheet).
    func lastWorkspace() -> String? {
        (try? JSONDecoder().decode([String: String].self, from: Data(contentsOf: choiceURL)))?["workspace"]
    }
    func setLastWorkspace(_ id: String) {
        try? makeRoot()
        try? JSONEncoder().encode(["workspace": id]).write(to: choiceURL, options: .atomic)
    }

    // MARK: Drops

    /// The extension's half. `files` are local files, copied byte for byte (`moving`: they are the caller's own
    /// temporary copies and are moved instead, so a 25 MB video is not on disk three times). `kinds` marks a recorded
    /// voice note by its index in `files` (with its length in seconds).
    @discardableResult
    func write(files: [(url: URL, name: String, type: String)], text: String?, moving: Bool = false, now: Date = Date(),
               id: String = UUID().uuidString.lowercased(), workspace: String? = nil, ticket: String? = nil,
               ticketLabel: String? = nil, voice: [Int: Int] = [:], extensionUpload: Bool = false) throws -> SharedDrop {
        guard let phone = pairedPhone() else { throw Problem.notPaired }
        let words = text?.trimmingCharacters(in: .whitespacesAndNewlines)
        let text = (words?.isEmpty ?? true) ? nil : words
        guard !files.isEmpty || text != nil else { throw Problem.empty }
        guard files.count <= maxFiles else { throw Problem.tooMany }
        let fm = FileManager.default
        for f in files {   // every size before anything is moved: a refusal leaves the person's copies where they were
            let size = (try? fm.attributesOfItem(atPath: f.url.path)[.size] as? Int) ?? 0
            guard size > 0 else { throw Problem.notAFile(f.name) }
            guard size <= maxFileBytes else { throw Problem.tooBig(f.name) }
        }
        try makeRoot()
        let tmp = root.appendingPathComponent(".tmp-" + id, isDirectory: true)
        try fm.createDirectory(at: tmp, withIntermediateDirectories: true,
                               attributes: [.protectionKey: FileProtectionType.completeUntilFirstUserAuthentication])
        do {
            var out: [SharedDrop.File] = []
            for (n, f) in files.enumerated() {
                let local = "\(n + 1)-" + Self.safeName(f.name)
                let dest = tmp.appendingPathComponent(local)
                let size = (try fm.attributesOfItem(atPath: f.url.path)[.size] as? Int) ?? 0   // checked before any copy
                guard size > 0 else { throw Problem.notAFile(f.name) }
                guard size <= maxFileBytes else { throw Problem.tooBig(f.name) }
                // never a re-encode: time, place and camera stay (ORCH-3998)
                if moving { try fm.moveItem(at: f.url, to: dest) } else { try fm.copyItem(at: f.url, to: dest) }
                out.append(.init(file: local, name: f.name, type: f.type, size: size, sha256: try Self.sha256(of: dest),
                                 kind: voice[n] != nil ? "voice" : nil, duration: voice[n]))
            }
            let ws = workspace.flatMap { $0.range(of: "^ws_[a-z0-9]{10}$", options: .regularExpression) != nil ? $0 : nil }
            let tk = ticket.flatMap { $0.range(of: "^t_[a-z0-9]{6,16}$", options: .regularExpression) != nil ? $0 : nil }
            let drop = SharedDrop(id: id, phone: phone, createdAt: ISO8601DateFormatter().string(from: now), text: text, files: out,
                                  workspace: ws, ticket: tk, ticketLabel: tk == nil ? nil : ticketLabel.map { String($0.prefix(200)) },
                                  extensionUpload: extensionUpload && !out.isEmpty ? true : nil)
            try JSONEncoder().encode(drop).write(to: tmp.appendingPathComponent("drop.json"), options: .atomic)
            try fm.moveItem(at: tmp, to: folder(id))
            return drop
        } catch {
            try? fm.removeItem(at: tmp)
            throw error
        }
    }

    /// Every finished drop (sent or not, confirmed or not), oldest first. Half-written folders and unreadable lists
    /// are left out.
    func all() -> [SharedDrop] {
        let names = (try? FileManager.default.contentsOfDirectory(atPath: root.path)) ?? []
        return names.filter { !$0.hasPrefix(".") }
            .compactMap { try? JSONDecoder().decode(SharedDrop.self, from: Data(contentsOf: listURL($0))) }
            .filter { $0.format == SharedDrop.currentFormat }
            .sorted { ($0.createdAt, $0.id) < ($1.createdAt, $1.id) }
    }

    /// The drops the workspace has not confirmed yet, oldest first.
    func pending() -> [SharedDrop] { all().filter { state($0.id).confirmedAt == nil } }

    func state(_ id: String) -> SharedDropState {
        (try? JSONDecoder().decode(SharedDropState.self, from: Data(contentsOf: stateURL(id)))) ?? SharedDropState()
    }
    func save(_ state: SharedDropState, for id: String) throws {
        try JSONEncoder().encode(state).write(to: stateURL(id), options: .atomic)
    }
    func remove(_ id: String) { try? FileManager.default.removeItem(at: folder(id)) }
    /// Read, change and write the state in one step (the app's writers never keep a stale copy across a wait).
    @discardableResult
    func update(_ id: String, _ change: (inout SharedDropState) -> Void) -> SharedDropState {
        var s = state(id)
        change(&s)
        try? save(s, for: id)
        return s
    }

    /// An upload the share extension saw finish while it still ran (`.up-<file>.json`; the app's state stays app-only).
    func saveExtensionUpload(_ u: SharedUpload, drop id: String, file: String) {
        try? JSONEncoder().encode(u).write(to: folder(id).appendingPathComponent(".up-" + file + ".json"), options: .atomic)
    }
    func extensionUpload(drop id: String, file: String) -> SharedUpload? {
        try? JSONDecoder().decode(SharedUpload.self, from: Data(contentsOf: folder(id).appendingPathComponent(".up-" + file + ".json")))
    }
    /// The relay no longer holds the drop's uploads: the extension's answers name them, so they go too (kept, the
    /// same gone blob id was read again on every try and the share never left the phone).
    func forgetExtensionUploads(drop id: String) {
        let fm = FileManager.default
        for name in (try? fm.contentsOfDirectory(atPath: folder(id).path)) ?? [] where name.hasPrefix(".up-") && name.hasSuffix(".json") {
            try? fm.removeItem(at: folder(id).appendingPathComponent(name))
        }
    }
    /// How long the app leaves a drop's files to the extension's background upload before it uploads them itself.
    static let extensionWait: TimeInterval = 15 * 60
    func leftToExtension(_ drop: SharedDrop, now: Date = Date()) -> Bool {
        guard drop.extensionUpload == true, let made = ISO8601DateFormatter().date(from: drop.createdAt) else { return false }
        return now.timeIntervalSince(made) < Self.extensionWait
    }

    /// The workspace has it: the phone's copy of the files goes, the list and the state stay for the phone's own lists
    /// ("In the workspace") until `forgetOld`.
    func confirm(_ id: String, answer: String?, now: Date = Date()) {
        var s = state(id)
        guard s.confirmedAt == nil else { return }
        s.confirmedAt = ISO8601DateFormatter().string(from: now)
        s.answer = answer.map { String($0.prefix(300)) }
        try? save(s, for: id)
        let fm = FileManager.default
        for name in (try? fm.contentsOfDirectory(atPath: folder(id).path)) ?? [] where name != "drop.json" && name != "state.json" {
            try? fm.removeItem(at: folder(id).appendingPathComponent(name))
        }
    }

    /// Half-written drops of an extension that was stopped while copying (memory limit, the person left).
    func clearUnfinished(olderThan age: TimeInterval = 3600, now: Date = Date()) {
        let fm = FileManager.default
        for name in (try? fm.contentsOfDirectory(atPath: root.path)) ?? [] where name.hasPrefix(".tmp-") {
            let url = root.appendingPathComponent(name)
            let made = (try? fm.attributesOfItem(atPath: url.path)[.creationDate] as? Date) ?? .distantPast
            if now.timeIntervalSince(made) > age { try? fm.removeItem(at: url) }
        }
    }

    /// Drops older than `keepDays`: a confirmed one is only a line in the phone's lists by then, and one that never got
    /// through (a file the relay kept refusing) is not kept for ever (spike finding 10). A drop still trying is kept.
    func forgetOld(now: Date = Date()) {
        let f = ISO8601DateFormatter()
        for d in all() {
            guard let made = f.date(from: d.createdAt), now.timeIntervalSince(made) > Double(Self.keepDays) * 86400 else { continue }
            let s = state(d.id)
            if s.confirmedAt != nil || s.phase == .couldNotSend { remove(d.id) }
        }
    }

    /// Reads the file in pieces: a 25 MB video never sits in the extension's memory whole.
    static func sha256(of url: URL) throws -> String {
        let h = try FileHandle(forReadingFrom: url)
        defer { try? h.close() }
        var hasher = SHA256()
        while let chunk = try h.read(upToCount: 1 << 20), !chunk.isEmpty { hasher.update(data: chunk) }
        return hasher.finalize().map { String(format: "%02x", $0) }.joined()
    }

    static func safeName(_ name: String) -> String {
        let allowed = CharacterSet.alphanumerics.union(CharacterSet(charactersIn: ".-_ "))
        let cleaned = String(name.unicodeScalars.map { allowed.contains($0) ? Character($0) : "_" })
            .trimmingCharacters(in: CharacterSet(charactersIn: ". "))
        return cleaned.isEmpty ? "file" : String(cleaned.prefix(80))
    }
}
