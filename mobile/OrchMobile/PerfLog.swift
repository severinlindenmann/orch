import CryptoKit
import Foundation
import MetricKit
import QuartzCore
import UIKit
import os

/// ORCH-4234 (step 0 of the smoothness plan): a small hitch and hang logger for TestFlight builds. It watches the gap
/// between screen frames on the main thread, files each late frame under the screen that was open and the named work
/// (`PerfSignpost`) that ran on the main thread just before it, keeps Apple's MetricKit reports (hang rate, scroll
/// hitch rate, launch time, hang call stacks), and writes one report the person shares from Settings.
/// It records no message text, names or ids: only screen kinds, work names, times and counts.
@MainActor
final class PerfLog: NSObject {
    static let shared = PerfLog()

    /// On in TestFlight builds; a debug build turns it on with `-perfLog YES`. App Store builds record nothing
    /// (also no named-work log: `PerfSignpost` checks this once per interval).
    nonisolated static let enabled: Bool = {
        #if DEBUG
        return UserDefaults.standard.bool(forKey: "perfLog")
        #else
        return Bundle.main.appStoreReceiptURL?.lastPathComponent == "sandboxReceipt"
        #endif
    }()

    // MARK: frame gaps

    /// What one gap between two frames was. `frame` is the expected frame time (1/60 or 1/120 s).
    enum Late: String, Codable, Sendable { case hitch, freeze, hang }
    /// A frame is late when it came more than half a frame after it was due; the time beyond one frame is the hitch.
    /// Over 100 ms the main thread was blocked (a freeze), from 250 ms on Apple calls it a hang.
    nonisolated static func classify(gap: Double, frame: Double) -> (hitchMs: Double, late: Late?) {
        guard frame > 0, gap > frame * 1.5 else { return (0, nil) }
        let ms = (gap - frame) * 1000
        return (ms, gap >= 0.25 ? .hang : gap >= 0.1 ? .freeze : .hitch)
    }

    struct ScreenStats: Codable, Sendable {
        var activeSeconds = 0.0
        var frames = 0
        var hitchMs = 0.0
        var hitches = 0, freezes = 0, hangs = 0
        /// Apple's hitch ratio: late-frame time per second on screen (good under 5, poor over 10).
        var hitchMsPerSecond: Double { activeSeconds > 0 ? hitchMs / activeSeconds : 0 }
        enum CodingKeys: String, CodingKey { case activeSeconds, frames, hitchMs, hitches, freezes, hangs }
    }
    struct Event: Codable, Sendable {
        let at: Date
        let ms: Int
        let late: Late
        let screen: String
        /// Named main-thread work that ended during the gap, slowest first ("AppModel.checked 180ms").
        let work: [String]
    }
    struct Stored: Codable, Sendable {
        var build: String
        var since: Date
        var screens: [String: ScreenStats] = [:]
        /// The worst late frames (50 ms and more), at most `keepEvents`.
        var worst: [Event] = []
        /// The last hang (250 ms and more), also one too small to stay among the worst (ORCH-4240).
        var lastHang: Date?
    }
    static let keepEvents = 80

    private var stored: Stored
    private var link: CADisplayLink?
    private var last: CFTimeInterval = 0
    private var dirty = false
    private var lastSave = Date.distantPast
    /// The kind of screen open now ("chats", "ticket chat", "settings"), never an id.
    private(set) var screen = "chats"

    private override init() {
        stored = Stored(build: Self.build, since: Date())
        super.init()
    }

    static var build: String {
        let i = Bundle.main.infoDictionary
        return "\(i?["CFBundleShortVersionString"] as? String ?? "?") (\(i?["CFBundleVersion"] as? String ?? "?"))"
    }

    /// Starts watching (once). Called at launch; does nothing when not `enabled`.
    func start() {
        guard Self.enabled, link == nil else { return }
        // One report per build, across launches: the last one is read off the main thread and taken over when it comes.
        let build = Self.build
        Self.io.async {
            guard let old = Self.load(), old.build == build else { return }
            Task { @MainActor in PerfLog.shared.takeOver(old) }
        }
        let l = CADisplayLink(target: self, selector: #selector(tick(_:)))
        l.add(to: .main, forMode: .common)
        link = l
        let nc = NotificationCenter.default
        nc.addObserver(self, selector: #selector(pause), name: UIApplication.willResignActiveNotification, object: nil)
        nc.addObserver(self, selector: #selector(resume), name: UIApplication.didBecomeActiveNotification, object: nil)
        MXMetricManager.shared.add(MetricInbox.shared)
        let past = (MXMetricManager.shared.pastPayloads.map { $0.jsonRepresentation() },
                    MXMetricManager.shared.pastDiagnosticPayloads.map { $0.jsonRepresentation() })
        Self.io.async {
            for d in past.0 { MetricInbox.store(d, prefix: "metrics") }
            for d in past.1 { MetricInbox.store(d, prefix: "diagnostics") }
        }
    }

    /// Adds the stored report of earlier launches of this build to what this launch counted so far.
    private func takeOver(_ old: Stored) {
        var merged = old
        for (k, v) in stored.screens {
            var s = merged.screens[k] ?? ScreenStats()
            s.activeSeconds += v.activeSeconds; s.frames += v.frames; s.hitchMs += v.hitchMs
            s.hitches += v.hitches; s.freezes += v.freezes; s.hangs += v.hangs
            merged.screens[k] = s
        }
        let mine = stored.worst
        merged.lastHang = [old.lastHang, stored.lastHang].compactMap { $0 }.max()
        stored = merged
        for e in mine { keep(e) }
    }

    @objc private func pause() { link?.isPaused = true; last = 0; save(force: true) }
    @objc private func resume() { last = 0; link?.isPaused = false }

    @objc private func tick(_ l: CADisplayLink) {
        defer { last = l.timestamp }
        guard last > 0 else { return }
        let gap = l.timestamp - last, frame = l.targetTimestamp - l.timestamp
        guard gap < 30 else { return }   // a suspended app, not a hitch
        note(gap: gap, frame: frame, now: Date())
    }

    /// One frame gap: counted under the open screen; a late one of 50 ms or more is kept with the work that ran.
    func note(gap: Double, frame: Double, now: Date) {
        var s = stored.screens[screen] ?? ScreenStats()
        s.activeSeconds += gap; s.frames += 1
        let (ms, late) = Self.classify(gap: gap, frame: frame)
        if late == .hang { stored.lastHang = now }
        if let late {
            s.hitchMs += ms
            switch late { case .hitch: s.hitches += 1; case .freeze: s.freezes += 1; case .hang: s.hangs += 1 }
            if ms >= 50 { keep(Event(at: now, ms: Int(ms), late: late, screen: screen, work: WorkLog.shared.mainWork(within: gap + 0.05))) }
        }
        stored.screens[screen] = s
        dirty = true
        // A hang may end in the system killing the app: keep it at once; otherwise once a minute.
        if late == .hang || now.timeIntervalSince(lastSave) > 60 { save(force: false) }
    }

    private func keep(_ e: Event) {
        stored.worst.append(e)
        if stored.worst.count > Self.keepEvents {
            stored.worst.sort { $0.ms > $1.ms }
            stored.worst.removeLast(stored.worst.count - Self.keepEvents)
        }
    }

    /// The last freeze of 250 ms or more: seen here, or in one of Apple's hang reports (ORCH-4240).
    func lastFreeze() async -> Date? {
        let seen = stored.lastHang
        let apple: Date? = await withCheckedContinuation { c in
            Self.io.async { c.resume(returning: MetricInbox.newestHang()) }
        }
        return [seen, apple].compactMap { $0 }.max()
    }

    /// The open screen's kind, from the chats tab's navigation (no ids).
    func show(tab: Tab, route: ChatRoute?) {
        screen = Self.screenName(tab: tab, route: route)
    }
    nonisolated static func screenName(tab: Tab, route: ChatRoute?) -> String {
        if tab == .settings { return "settings" }
        switch route {
        case nil: return "chats"
        case .workspace: return "workspace"
        case .general, .generalDay: return "general chat"
        case .ticket: return "ticket chat"
        case .starting: return "new ticket sending"
        case .group: return "group room"
        case .groupHistory: return "group history"
        case .newChat: return "new chat"
        case .newTopic: return "new ticket"
        case .info: return "chat info"
        case .files: return "files and links"
        case .space: return "space"
        }
    }

    // MARK: files

    nonisolated static var folder: URL {
        FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask)[0].appendingPathComponent("perf", isDirectory: true)
    }
    private nonisolated static var storedURL: URL { folder.appendingPathComponent("frames.json") }
    private static let io = DispatchQueue(label: "io.severin.orch.perflog", qos: .utility)

    private nonisolated static func load() -> Stored? {
        guard let d = try? Data(contentsOf: storedURL) else { return nil }
        let dec = JSONDecoder(); dec.dateDecodingStrategy = .iso8601
        return try? dec.decode(Stored.self, from: d)
    }

    private func save(force: Bool) {
        guard dirty || force else { return }
        dirty = false; lastSave = Date()
        let snapshot = stored
        Self.io.async { Self.write(snapshot) }
    }
    private nonisolated static func write(_ s: Stored) {
        let enc = JSONEncoder(); enc.dateEncodingStrategy = .iso8601
        guard let d = try? enc.encode(s) else { return }
        try? FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
        BackupExclusion.exclude(folder)
        try? d.write(to: storedURL, options: .atomic)
    }

    /// The whole report as one JSON file to share: frames per screen, the worst moments, named work, counted work
    /// and Apple's MetricKit reports. Written off the main thread; returns its file address.
    func exportFile() async -> URL? {
        let s = stored, counts = PerfCount.snapshot(), work = WorkLog.shared.totals()
        let device = Self.deviceModel, os = UIDevice.current.systemVersion
        return await withCheckedContinuation { (c: CheckedContinuation<URL?, Never>) in
            Self.io.async {
                Self.write(s)
                c.resume(returning: Self.writeReport(s, counts: counts, work: work, device: device, os: os))
            }
        }
    }

    nonisolated static func report(_ s: Stored, counts: [String: Int], work: [String: WorkLog.Total], device: String, os: String,
                                   metrics: [Any], diagnostics: [Any], now: Date = Date()) -> [String: Any] {
        let iso = ISO8601DateFormatter()
        let screens = s.screens.mapValues { st -> [String: Any] in
            ["active_s": Int(st.activeSeconds), "frames": st.frames, "hitch_ms_per_s": (st.hitchMsPerSecond * 10).rounded() / 10,
             "hitches": st.hitches, "freezes_over_100ms": st.freezes, "hangs_over_250ms": st.hangs]
        }
        let worst = s.worst.sorted { $0.ms > $1.ms }.map { e -> [String: Any] in
            ["at": iso.string(from: e.at), "ms": e.ms, "kind": e.late.rawValue, "screen": e.screen, "work": e.work]
        }
        let named = work.sorted { $0.value.mainMs > $1.value.mainMs }.prefix(60).map { k, t -> [String: Any] in
            // inclusive: a timed piece of work that runs inside another counts in both
            ["name": k, "runs": t.runs, "main_runs": t.mainRuns, "main_ms_inclusive": Int(t.mainMs), "max_ms": (t.maxMs * 10).rounded() / 10]
        }
        return ["report": "orch iPhone smoothness", "build": s.build, "device": device, "ios": os,
                "since": iso.string(from: s.since), "made": iso.string(from: now),
                "screens": screens, "worst_moments": worst, "named_work": named, "counted_work": counts,
                "metrickit_metrics": metrics, "metrickit_diagnostics": diagnostics]
    }

    private nonisolated static func writeReport(_ s: Stored, counts: [String: Int], work: [String: WorkLog.Total], device: String, os: String) -> URL? {
        let r = report(s, counts: counts, work: work, device: device, os: os,
                       metrics: MetricInbox.read(prefix: "metrics"), diagnostics: MetricInbox.read(prefix: "diagnostics"))
        guard let d = try? JSONSerialization.data(withJSONObject: r, options: [.prettyPrinted, .sortedKeys]) else { return nil }
        let f = DateFormatter(); f.locale = Locale(identifier: "en_US_POSIX"); f.dateFormat = "yyyy-MM-dd-HHmmss"
        let url = FileManager.default.temporaryDirectory.appendingPathComponent("orch-smoothness-\(f.string(from: Date())).json")
        do { try d.write(to: url, options: .atomic); return url } catch { return nil }
    }

    nonisolated static var deviceModel: String {
        var u = utsname(); uname(&u)
        return withUnsafeBytes(of: &u.machine) { String(decoding: $0.prefix { $0 != 0 }, as: UTF8.self) }
    }
}

/// Named work from `PerfSignpost`: totals per name, and the main-thread runs of the last few seconds so a late frame
/// can say what ran. Any thread; one lock.
final class WorkLog: @unchecked Sendable {
    static let shared = WorkLog()
    struct Total: Sendable { var runs = 0, mainRuns = 0; var mainMs = 0.0, maxMs = 0.0 }
    private struct Recent { let name: String; let end: Double; let ms: Double }
    private let lock = NSLock()
    private var all: [String: Total] = [:]
    private var recent: [Recent] = []

    func record(_ name: String, ms: Double, onMain: Bool, end: Double = ProcessInfo.processInfo.systemUptime) {
        lock.lock(); defer { lock.unlock() }
        var t = all[name] ?? Total()
        t.runs += 1; t.maxMs = max(t.maxMs, ms)
        if onMain {
            t.mainRuns += 1; t.mainMs += ms
            if ms >= 4 {
                recent.append(Recent(name: name, end: end, ms: ms))
                if recent.count > 64 { recent.removeFirst(recent.count - 64) }
            }
        }
        all[name] = t
    }

    /// Main-thread work of 4 ms or more that ended in the last `seconds`, slowest first, at most 6.
    func mainWork(within seconds: Double, now: Double = ProcessInfo.processInfo.systemUptime) -> [String] {
        lock.lock(); defer { lock.unlock() }
        return recent.filter { now - $0.end <= seconds }.sorted { $0.ms > $1.ms }.prefix(6).map { "\($0.name) \(Int($0.ms.rounded()))ms" }
    }

    func totals() -> [String: Total] { lock.lock(); defer { lock.unlock() }; return all }
    func reset() { lock.lock(); all = [:]; recent = []; lock.unlock() }
}

/// Apple's MetricKit reports, kept as they come (at most 14 of each kind) for the smoothness report.
final class MetricInbox: NSObject, MXMetricManagerSubscriber, @unchecked Sendable {
    static let shared = MetricInbox()

    func didReceive(_ payloads: [MXMetricPayload]) { for p in payloads { Self.store(p.jsonRepresentation(), prefix: "metrics") } }
    func didReceive(_ payloads: [MXDiagnosticPayload]) { for p in payloads { Self.store(p.jsonRepresentation(), prefix: "diagnostics") } }

    static func store(_ data: Data, prefix: String) {
        let dir = PerfLog.folder
        try? FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
        let hex = SHA256.hash(data: data).prefix(8).map { String(format: "%02x", $0) }.joined()
        let url = dir.appendingPathComponent("\(prefix)-\(hex).json")   // the same report twice is one file
        // Never written again: its date says when it first came, and every launch hands the past reports over again.
        guard !FileManager.default.fileExists(atPath: url.path) else { return }
        try? data.write(to: url, options: .atomic)
        let mine = files(prefix: prefix)
        for old in mine.dropLast(14) { try? FileManager.default.removeItem(at: old) }
    }

    private static func files(prefix: String) -> [URL] {
        let keys: [URLResourceKey] = [.contentModificationDateKey]
        let all = (try? FileManager.default.contentsOfDirectory(at: PerfLog.folder, includingPropertiesForKeys: keys)) ?? []
        return all.filter { $0.lastPathComponent.hasPrefix(prefix + "-") }
            .map { ($0, (try? $0.resourceValues(forKeys: Set(keys)).contentModificationDate) ?? .distantPast) }
            .sorted { $0.1 < $1.1 }.map(\.0)
    }

    /// When the newest report with a hang in it came.
    static func newestHang() -> Date? {
        files(prefix: "diagnostics").reversed()
            .first { (try? Data(contentsOf: $0)).map(namesAHang) ?? false }
            .flatMap { try? $0.resourceValues(forKeys: [.contentModificationDateKey]).contentModificationDate }
    }

    static func namesAHang(_ data: Data) -> Bool {
        ((try? JSONSerialization.jsonObject(with: data)) as? [String: Any]).map { $0["hangDiagnostics"] != nil } ?? false
    }

    static func read(prefix: String) -> [Any] {
        files(prefix: prefix).compactMap { (try? Data(contentsOf: $0)).flatMap { try? JSONSerialization.jsonObject(with: $0) } }
    }
}
