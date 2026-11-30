import Foundation

/// One recorded position. `acc` is kept on the phone for filtering; the wire
/// shape is decided in one place, `Point.wire`.
struct Point: Codable, Equatable {
    let t: Int // epoch seconds
    let lat: Double
    let lon: Double
    let acc: Double // horizontal accuracy in metres
    let mode: String? // on_foot, bike, car, unknown, or nil when motion said nothing

    /// One row of `POST api/gps` as docs/api.md defines it:
    /// `[t, lat, lon, mode?, alt?]`, t in Unix seconds, at most 20 000 rows per
    /// call, resending is safe. `acc` stays on the phone: the contract has no
    /// field for it. Change only this if the contract changes.
    var wire: Any {
        var row: [Any] = [t, lat, lon]
        if let mode { row.append(mode) }
        return row
    }
}

/// Points waiting to be sent, as JSON lines in the app's own protected,
/// non-backed-up storage. Append is cheap and survives a kill; an upload
/// takes a batch from the front and removes it only after the server said 2xx.
/// Points older than `maxAge` (7 days) are dropped: that is the retry window.
final class PointQueue {
    static let maxAge: TimeInterval = 7 * 24 * 3600
    static let maxPoints = 50_000 // far above a week of moving; protects the disk
    static let batchSize = 2_000

    let url: URL
    private let lock = NSLock()

    init(url: URL? = nil) {
        if let url {
            self.url = url
        } else {
            let dir = FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask)[0]
            try? FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
            self.url = dir.appendingPathComponent("queue.jsonl")
        }
        if !FileManager.default.fileExists(atPath: self.url.path) {
            FileManager.default.createFile(atPath: self.url.path, contents: nil,
                                           attributes: [.protectionKey: FileProtectionType.completeUntilFirstUserAuthentication])
        }
        var u = self.url
        var values = URLResourceValues()
        values.isExcludedFromBackup = true
        try? u.setResourceValues(values)
    }

    func append(_ p: Point) {
        guard let line = try? JSONEncoder().encode(p) else { return }
        lock.lock(); defer { lock.unlock() }
        guard let h = try? FileHandle(forWritingTo: url) else { return }
        defer { try? h.close() }
        _ = try? h.seekToEnd()
        try? h.write(contentsOf: line + Data([0x0a]))
    }

    func all() -> [Point] {
        lock.lock(); defer { lock.unlock() }
        return readLocked()
    }

    var count: Int { all().count }

    /// The oldest `batchSize` points still inside the retry window, after
    /// dropping expired ones from the file.
    func nextBatch(now: Date = Date()) -> [Point] {
        lock.lock(); defer { lock.unlock() }
        var pts = readLocked()
        let cutoff = Int(now.timeIntervalSince1970 - Self.maxAge)
        let before = pts.count
        pts.removeAll { $0.t < cutoff }
        if pts.count > Self.maxPoints { pts.removeFirst(pts.count - Self.maxPoints) }
        if pts.count != before { writeLocked(pts) }
        return Array(pts.prefix(Self.batchSize))
    }

    /// Remove exactly the points that were sent (they sit at the front; new
    /// ones may have been appended while the request was in flight).
    func remove(_ sent: [Point]) {
        lock.lock(); defer { lock.unlock() }
        var pts = readLocked()
        let n = zip(pts, sent).prefix { $0 == $1 }.count
        pts.removeFirst(n)
        writeLocked(pts)
    }

    /// Drop everything waiting. Used when the server changes or is forgotten,
    /// so points recorded for one blog are never sent to another.
    func clear() {
        lock.lock(); defer { lock.unlock() }
        writeLocked([])
    }

    private func readLocked() -> [Point] {
        guard let data = try? Data(contentsOf: url), !data.isEmpty else { return [] }
        let dec = JSONDecoder()
        return data.split(separator: 0x0a).compactMap { try? dec.decode(Point.self, from: Data($0)) }
    }

    private func writeLocked(_ pts: [Point]) {
        let enc = JSONEncoder()
        var out = Data()
        for p in pts { if let l = try? enc.encode(p) { out.append(l); out.append(0x0a) } }
        try? out.write(to: url, options: [.atomic, .completeFileProtectionUntilFirstUserAuthentication])
    }
}
