import Foundation

/// Kept results of work on a message's text (ORCH-4238): the same text always gives the same blocks, links, summary and
/// chips, so each is worked out once, not on every draw and every time a chat opens. Holds at most `2 * limit` results:
/// when `limit` new ones came, the ones not used since then go.
final class TextMemo<Key: Hashable & Sendable, Value: Sendable>: @unchecked Sendable {
    private let lock = NSLock()
    private let limit: Int
    private var fresh: [Key: Value] = [:], aged: [Key: Value] = [:]
    private var warning: (any NSObjectProtocol)?

    init(limit: Int = 500) {
        self.limit = limit
        warning = NotificationCenter.default.addObserver(forName: .orchTextMemoEmpty, object: nil, queue: nil) { [weak self] _ in self?.empty() }
    }

    func value(_ key: Key, _ make: () -> Value) -> Value {
        lock.lock()
        if let hit = fresh[key] { lock.unlock(); return hit }
        if let hit = aged[key] { keep(key, hit); lock.unlock(); return hit }
        lock.unlock()
        let made = make()   // outside the lock: one kept result may be built from another
        lock.lock(); keep(key, made); lock.unlock()
        return made
    }
    var count: Int { lock.lock(); defer { lock.unlock() }; return Set(fresh.keys).union(aged.keys).count }
    func empty() { lock.lock(); fresh = [:]; aged = [:]; lock.unlock() }

    private func keep(_ key: Key, _ value: Value) {
        if fresh.count >= limit { aged = fresh; fresh = [:] }
        fresh[key] = value
    }
}

extension Notification.Name {
    /// Every kept text result goes (iOS is short of memory, or this phone was signed out).
    static let orchTextMemoEmpty = Notification.Name("orchTextMemoEmpty")
}
