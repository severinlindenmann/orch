import Foundation
import Observation

/// The read marks per chat (ORCH-4238): a store of their own, so a mark redraws only what shows an unread count, never
/// the open chat. Kept in UserDefaults and written in the background; marks that come while a write waits go out with it.
@MainActor @Observable
final class ReadMarks {
    nonisolated static let key = "chatRead"
    private(set) var state: ReadState

    init() {
        ReadMarks.flush()   // a write of the model before this one is on disk first
        state = ReadState(seen: UserDefaults.standard.dictionary(forKey: ReadMarks.key) as? [String: String] ?? [:])
    }

    func set(_ new: ReadState) {
        guard new != state else { return }
        state = new
        ReadMarks.writer.save(new.seen)
    }

    /// Sign-out: nothing waiting may write the old marks back.
    func clear() {
        state = ReadState()
        ReadMarks.writer.clear()
    }

    /// Returns once every waiting mark is written (the app is leaving the screen).
    nonisolated static func flush() { writer.flush() }

    private nonisolated static let writer = Writer()

    private final class Writer: @unchecked Sendable {
        private let queue = DispatchQueue(label: "orch.readmarks", qos: .utility)
        private let lock = NSLock()
        private var waiting: [String: String]?

        func save(_ seen: [String: String]) {
            lock.lock(); let scheduled = waiting != nil; waiting = seen; lock.unlock()
            if !scheduled { queue.async { self.write() } }
        }
        private func write() {
            lock.lock(); let seen = waiting; waiting = nil; lock.unlock()
            if let seen { UserDefaults.standard.set(seen, forKey: ReadMarks.key) }
        }
        func clear() {
            lock.lock(); waiting = nil; lock.unlock()
            queue.sync { UserDefaults.standard.removeObject(forKey: ReadMarks.key) }
        }
        func flush() { queue.sync {} }
    }
}
