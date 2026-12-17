import CryptoKit
import Foundation

// Share spike (ORCH-4003, plan ORCH-3997 "The share extension only copies"): the share extension saves what the
// person shared into the folder it shares with the app (the app group), as it is, with a small list. The app sends
// it later. This file is built into the app and into the share extension (OrchShare), so it only uses Foundation.

/// One share: the files as they came (bytes and metadata kept, ORCH-3998) and the words, if any.
struct SharedDrop: Codable, Sendable, Equatable, Identifiable {
    static let currentFormat = "orch.drop/0"
    struct File: Codable, Sendable, Equatable {
        var file: String      // name inside the drop's folder
        var name: String      // the name it had
        var type: String      // uniform type identifier, e.g. public.heic
        var size: Int
        var sha256: String
    }
    var format: String = SharedDrop.currentFormat
    var id: String
    /// The paired phone it was saved under: after a sign-out or a new pairing the app never sends it.
    var phone: String
    var createdAt: String
    var text: String?
    var files: [File]
}

/// What the app did with a drop. Only the app writes it, next to the extension's list (one writer per file).
struct SharedDropState: Codable, Sendable, Equatable {
    var blobIds: [String: String] = [:]   // SharedDrop.File.file -> blob id at the relay
    var sentAt: String?
}

/// The drops folder in the app group: `<id>/drop.json` plus the files. A drop is written under `.tmp-<id>` and made
/// visible with one rename, so the app never reads half a drop.
struct SharedDropStore: Sendable {
    static let appGroup = "group.io.severin.orch"
    enum Problem: Error, Equatable { case notPaired, empty, tooMany, tooBig(String), notAFile(String) }

    let root: URL
    var maxFiles = 20
    var maxFileBytes = 25 * 1024 * 1024   // the relay's blob limit today (SendRequest.maxBlobBytes)

    /// The folder in the app group; nil when the app or extension was built without the app group entitlement.
    static func shared(appGroup: String = SharedDropStore.appGroup) -> SharedDropStore? {
        FileManager.default.containerURL(forSecurityApplicationGroupIdentifier: appGroup)
            .map { SharedDropStore(root: $0.appendingPathComponent("drops", isDirectory: true)) }
    }

    func folder(_ id: String) -> URL { root.appendingPathComponent(id, isDirectory: true) }
    private func listURL(_ id: String) -> URL { folder(id).appendingPathComponent("drop.json") }
    private func stateURL(_ id: String) -> URL { folder(id).appendingPathComponent("state.json") }
    private var phoneURL: URL { root.appendingPathComponent(".phone") }

    /// The paired phone id, written by the app (never a token or key); nil = not paired: the extension saves nothing.
    func pairedPhone() -> String? {
        (try? String(contentsOf: phoneURL, encoding: .utf8)).flatMap { $0.isEmpty ? nil : $0 }
    }
    func setPairedPhone(_ id: String?) {
        guard let id else { try? FileManager.default.removeItem(at: phoneURL); return }
        guard pairedPhone() != id else { return }
        try? FileManager.default.createDirectory(at: root, withIntermediateDirectories: true)
        try? Data(id.utf8).write(to: phoneURL, options: .atomic)
    }
    /// Sign-out: every drop and the pairing mark go.
    func removeAll() { try? FileManager.default.removeItem(at: root) }

    /// The extension's half. `files` are local files, copied byte for byte (`moving`: they are the caller's own
    /// temporary copies and are moved instead, so a 25 MB video is not on disk three times).
    @discardableResult
    func write(files: [(url: URL, name: String, type: String)], text: String?, moving: Bool = false, now: Date = Date(),
               id: String = UUID().uuidString.lowercased()) throws -> SharedDrop {
        guard let phone = pairedPhone() else { throw Problem.notPaired }
        let words = text?.trimmingCharacters(in: .whitespacesAndNewlines)
        let text = (words?.isEmpty ?? true) ? nil : words
        guard !files.isEmpty || text != nil else { throw Problem.empty }
        guard files.count <= maxFiles else { throw Problem.tooMany }
        let fm = FileManager.default
        try fm.createDirectory(at: root, withIntermediateDirectories: true)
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
                out.append(.init(file: local, name: f.name, type: f.type, size: size, sha256: try Self.sha256(of: dest)))
            }
            let drop = SharedDrop(id: id, phone: phone, createdAt: ISO8601DateFormatter().string(from: now), text: text, files: out)
            try JSONEncoder().encode(drop).write(to: tmp.appendingPathComponent("drop.json"), options: .atomic)
            try fm.moveItem(at: tmp, to: folder(id))
            return drop
        } catch {
            try? fm.removeItem(at: tmp)
            throw error
        }
    }

    /// Every finished drop, oldest first. Half-written folders and unreadable lists are left out.
    func pending() -> [SharedDrop] {
        let names = (try? FileManager.default.contentsOfDirectory(atPath: root.path)) ?? []
        return names.filter { !$0.hasPrefix(".") }
            .compactMap { try? JSONDecoder().decode(SharedDrop.self, from: Data(contentsOf: listURL($0))) }
            .filter { $0.format == SharedDrop.currentFormat }
            .sorted { ($0.createdAt, $0.id) < ($1.createdAt, $1.id) }
    }

    func state(_ id: String) -> SharedDropState {
        (try? JSONDecoder().decode(SharedDropState.self, from: Data(contentsOf: stateURL(id)))) ?? SharedDropState()
    }
    func save(_ state: SharedDropState, for id: String) throws {
        try JSONEncoder().encode(state).write(to: stateURL(id), options: .atomic)
    }
    func remove(_ id: String) { try? FileManager.default.removeItem(at: folder(id)) }

    /// Half-written drops of an extension that was stopped while copying (memory limit, the person left).
    func clearUnfinished(olderThan age: TimeInterval = 3600, now: Date = Date()) {
        let fm = FileManager.default
        for name in (try? fm.contentsOfDirectory(atPath: root.path)) ?? [] where name.hasPrefix(".tmp-") {
            let url = root.appendingPathComponent(name)
            let made = (try? fm.attributesOfItem(atPath: url.path)[.creationDate] as? Date) ?? .distantPast
            if now.timeIntervalSince(made) > age { try? fm.removeItem(at: url) }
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
