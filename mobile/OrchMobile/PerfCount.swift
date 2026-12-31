import Foundation

/// Counted work (ORCH-4234, step 0 of the smoothness plan): how often the costly things run. The CI perf tests read
/// these counts instead of milliseconds (a shared CI Mac makes timings flaky), and the phone's smoothness report
/// carries them too. A count is one lock and one add: cheap enough to stay on in every build.
enum PerfCount {
    enum Kind: String, CaseIterable, Sendable {
        /// A message or question with an envelope went through the envelope check (rows without one are not counted).
        case envelopeCheck = "envelope_checks"
        /// The shared derived-data cache was emptied (a change anywhere, or the minute rolled over).
        case cacheDrop = "cache_drops"
        /// One derived value (tickets, summaries, a chat's items, ...) was built again after a drop.
        case derivedBuild = "derived_builds"
        /// One markdown parse of a message (blocks or inline text with links).
        case markdownParse = "markdown_parses"
        /// One body run of a chat bubble.
        case bubbleBody = "bubble_bodies"
        /// One body run of a whole chat screen, and one row of the Chats list built again (ORCH-4238).
        case chatBody = "chat_bodies"
        /// One message row of a chat made for its list, on screen or not (ORCH-6289).
        case chatRow = "chat_rows"
        case listRow = "list_rows"
        /// A read (hit or miss) or write of the picture and file cache.
        case diskRead = "disk_reads"
        case diskWrite = "disk_writes"
        /// A read or write of the picture and file cache that ran on the main thread (ORCH-4235: should stay 0).
        case mainThreadDisk = "main_thread_disk"
    }

    private final class Store: @unchecked Sendable {
        let lock = NSLock()
        var counts: [Kind: Int] = [:]
    }
    private static let store = Store()

    static func add(_ kind: Kind, _ n: Int = 1) {
        store.lock.lock(); store.counts[kind, default: 0] += n; store.lock.unlock()
    }
    static func value(_ kind: Kind) -> Int {
        store.lock.lock(); defer { store.lock.unlock() }
        return store.counts[kind] ?? 0
    }
    /// Every kind, zero included, keyed by its report name.
    static func snapshot() -> [String: Int] {
        store.lock.lock(); defer { store.lock.unlock() }
        return Dictionary(uniqueKeysWithValues: Kind.allCases.map { ($0.rawValue, store.counts[$0] ?? 0) })
    }
    static func reset() {
        store.lock.lock(); store.counts = [:]; store.lock.unlock()
    }
}
