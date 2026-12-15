import Foundation
import os

/// Signpost intervals for the tap-lag work (Instruments > os_signpost, category "perf"). Each interval also lands in
/// `WorkLog` in TestFlight builds (ORCH-4234: total per name, and what ran on the main thread before a late frame);
/// that costs one clock read and one lock.
enum PerfSignpost {
    struct Interval { let name: StaticString; let state: OSSignpostIntervalState; let start: Double }
    private static let signposter = OSSignposter(subsystem: Bundle.main.bundleIdentifier ?? "io.severin.orch", category: "perf")
    static func begin(_ name: StaticString) -> Interval {
        Interval(name: name, state: signposter.beginInterval(name, id: signposter.makeSignpostID()),
                 start: ProcessInfo.processInfo.systemUptime)
    }
    static func end(_ i: Interval) {
        signposter.endInterval(i.name, i.state)
        guard PerfLog.enabled else { return }
        let now = ProcessInfo.processInfo.systemUptime
        WorkLog.shared.record(i.name.description, ms: (now - i.start) * 1000, onMain: Thread.isMainThread, end: now)
    }
    /// The body between, as one interval.
    @discardableResult
    static func measure<T>(_ name: StaticString, _ body: () throws -> T) rethrows -> T {
        let i = begin(name); defer { end(i) }
        return try body()
    }
}
