import Foundation

/// The texts typed but not sent yet, one per chat (ORCH-4238). They were kept in memory only, so a text was lost when iOS
/// ended the app. Now they are also written to one small file next to the outbox: it never leaves the phone, is in no
/// backup and goes with a sign-out. A text that holds a password or token stays in memory only (ORCH-3550).
@MainActor
final class DraftStore {
    struct Key: Hashable, Sendable {
        let target: SendTarget
        var group: GroupKey? = nil
        /// Its name in the file.
        var name: String {
            let place = switch target {
            case .general(let w): "general|\(w)"
            case .topic(let w, let t): "topic|\(w)|\(t)"
            case .newTopic(let w): "new|\(w)"
            }
            return group.map { "\(place)|group|\($0.host)|\($0.id)" } ?? place
        }
    }

    private let url: URL
    /// nil: the file has not been read yet (the first chat that opens reads it).
    private var texts: [String: String]?
    private var saving: Task<Void, Never>?
    /// How long typing goes on before the file is written: at most this much of a text is lost.
    private let delay: Duration
    nonisolated private static let queue = DispatchQueue(label: "io.severin.orch.drafts", qos: .utility)

    init(besideOutbox directory: URL, delay: Duration = .milliseconds(500)) {
        url = directory.deletingLastPathComponent().appendingPathComponent(directory.lastPathComponent + "-drafts.json")
        self.delay = delay
    }

    subscript(key: Key) -> String? {
        get { all[key.name] }
        set {
            let new = newValue?.isEmpty == false ? newValue : nil
            guard all[key.name] != new else { return }
            all[key.name] = new
            if new == nil { saveNow() }   // sent or cleared: it must not come back after a restart
            else if saving == nil {
                saving = Task { [weak self, delay] in
                    try? await Task.sleep(for: delay)
                    if !Task.isCancelled { self?.saveNow() }
                }
            }
        }
    }

    private var all: [String: String] {
        get {
            if let texts { return texts }
            Self.flush()
            let read = (try? Data(contentsOf: url)).flatMap { try? JSONDecoder().decode([String: String].self, from: $0) } ?? [:]
            texts = read
            return read
        }
        set { texts = newValue }
    }

    /// Hands the texts to the background writer now.
    func saveNow() {
        saving?.cancel(); saving = nil
        guard let texts else { return }
        Self.queue.async { [url] in
            let kept = texts.filter { KeyHints.find($0.value) == .none }
            guard !kept.isEmpty, let data = try? JSONEncoder().encode(kept) else { try? FileManager.default.removeItem(at: url); return }
            try? FileManager.default.createDirectory(at: url.deletingLastPathComponent(), withIntermediateDirectories: true)
            try? data.write(to: url, options: [.atomic, .completeFileProtectionUntilFirstUserAuthentication])
            BackupExclusion.exclude(url)
        }
    }

    func wipe() {
        saving?.cancel(); saving = nil; texts = [:]
        Self.queue.async { [url] in try? FileManager.default.removeItem(at: url) }
    }

    /// Waits until queued writes have landed.
    nonisolated static func flush() { queue.sync {} }
}
