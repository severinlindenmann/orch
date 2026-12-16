import Foundation

/// One run of a job at a time (ORCH-4237). A call while a run is on its way does not start a second, overlapping run:
/// it asks for one more pass after the current one and waits for it, so it still sees data fetched after its call.
/// Overlapping polls, feed pulls and pushes each took the same old state and the slower one put it back: cards
/// appeared, vanished and came back.
@MainActor
final class SingleFlight {
    private var running: Task<Void, Never>?
    private var again = false
    /// Passes started so far (tests count them).
    private(set) var passes = 0

    var isRunning: Bool { running != nil }

    /// Runs `job`, or joins the run on its way (with one more pass after it). Returns when the data is at least as new
    /// as this call. The run is not cancelled with the caller: a closing screen must not drop a half-applied pull.
    func run(_ job: @escaping @MainActor @Sendable () async -> Void) async {
        if let running {
            again = true
            await running.value
            return
        }
        let task = Task { @MainActor in
            repeat {
                again = false
                passes += 1
                await job()
            } while again
            running = nil   // in the same main-actor turn as the last `again` check: no caller can slip in between
        }
        running = task
        await task.value
    }
}

/// Wakes waiters when something changed (ORCH-4237: the fold of feed items). Opening a ticket waits for its page this
/// way instead of polling every 1.5 s.
@MainActor
final class ChangeSignal {
    private var waiters: [UUID: CheckedContinuation<Bool, Never>] = [:]

    /// Wakes every waiter.
    func fire() {
        guard !waiters.isEmpty else { return }
        let all = waiters
        waiters = [:]
        for c in all.values { c.resume(returning: true) }
    }

    /// Returns at the next `fire()` (true), or after `limit` or when the task is cancelled (false).
    @discardableResult
    func wait(upTo limit: Duration) async -> Bool {
        let id = UUID()
        let timer = Task { @MainActor [weak self] in
            try? await Task.sleep(for: limit)
            self?.drop(id)
        }
        defer { timer.cancel() }
        return await withTaskCancellationHandler {
            await withCheckedContinuation { (c: CheckedContinuation<Bool, Never>) in
                if Task.isCancelled { c.resume(returning: false); return }
                waiters[id] = c
            }
        } onCancel: {
            Task { @MainActor [weak self] in self?.drop(id) }
        }
    }

    private func drop(_ id: UUID) {
        waiters.removeValue(forKey: id)?.resume(returning: false)
    }
}
