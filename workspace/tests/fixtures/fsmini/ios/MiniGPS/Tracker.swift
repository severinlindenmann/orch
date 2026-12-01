import Foundation
import CoreLocation
import CoreMotion
import UIKit

/// Records where the phone is a few times a day and sends it in batches.
///
/// The battery pattern is the one the fernscout recorder settled on
/// (fernscout ios/App/App/Recorder.swift):
/// - Low-power services that keep running and relaunch the app after it is
///   swiped away: significant location changes (~500 m) and visits.
/// - GPS only between "left a place" and "stopped somewhere", at 100 m
///   accuracy and a 100 m distance filter.
/// - On settling, GPS goes off and a 150 m fence around the spot restarts it
///   on exit, so leaving is noticed within a minute instead of ~500 m later.
/// - Core Motion labels each point with a transport mode.
/// - Uploads at most every 30 minutes, piggy-backed on a fix or on opening
///   the app (iOS gives a background app no timers). Failed batches stay
///   queued and are retried for 7 days.
@MainActor
final class Tracker: NSObject, ObservableObject {
    static let shared = Tracker()

    /// 30 minutes. A launch argument `-uploadInterval <seconds>` overrides it
    /// for tests (simulated routes), e.g. `simctl launch … -uploadInterval 20`.
    static var uploadInterval: TimeInterval {
        let v = UserDefaults.standard.double(forKey: "uploadInterval")
        return v > 0 ? v : 30 * 60
    }

    /// Fixes coarser than this are cell-tower guesses, useless for a route.
    static let worstAccuracy: CLLocationAccuracy = 2_000
    static let fenceRadius: CLLocationDistance = 150
    private static let fenceId = "minigps-resume"

    @Published private(set) var setup: Setup? = SetupStore.load()
    @Published private(set) var authorization: CLAuthorizationStatus = .notDetermined
    @Published private(set) var moving = false
    @Published private(set) var queued = 0
    @Published private(set) var lastPoint: Point?
    @Published private(set) var lastUpload: Date?
    @Published private(set) var lastUploadCount = 0
    @Published private(set) var lastError: String?
    @Published private(set) var uploading = false
    @Published var paused: Bool {
        didSet {
            defaults.set(paused, forKey: "paused")
            applyRunning()
        }
    }

    private let manager = CLLocationManager()
    private let motion = CMMotionActivityManager()
    private let defaults = UserDefaults.standard
    private let queue: PointQueue
    private let session: URLSession
    private var currentMode: String?
    private var lastLocation: CLLocation?
    private var running = false
    private var lastAttempt: Date?

    init(queue: PointQueue = PointQueue(), session: URLSession = .shared) {
        self.queue = queue
        self.session = session
        self.paused = UserDefaults.standard.bool(forKey: "paused")
        super.init()
        authorization = manager.authorizationStatus
        lastUpload = defaults.object(forKey: "lastUpload") as? Date
        lastUploadCount = defaults.integer(forKey: "lastUploadCount")
        lastError = defaults.string(forKey: "lastError")
        if let d = defaults.data(forKey: "lastPoint") { lastPoint = try? JSONDecoder().decode(Point.self, from: d) }
        queued = queue.count
    }

    /// Called once at launch, including a background relaunch by iOS.
    func start() {
        manager.delegate = self
        manager.desiredAccuracy = kCLLocationAccuracyHundredMeters
        manager.distanceFilter = 100
        manager.activityType = .other // trains, cars and feet in one trip
        manager.showsBackgroundLocationIndicator = false
        applyBackgroundFlags()
        applyRunning()
        maybeUpload()
    }

    var needsPermission: Bool { authorization == .notDetermined }

    func requestPermission() {
        if authorization == .notDetermined {
            manager.requestWhenInUseAuthorization()
        } else if authorization == .authorizedWhenInUse {
            manager.requestAlwaysAuthorization()
        }
    }

    func openSettings() {
        if let url = URL(string: UIApplication.openSettingsURLString) { UIApplication.shared.open(url) }
    }

    // MARK: setup

    func apply(_ s: Setup) {
        // Waiting points belong to the server they were recorded for. Fail
        // closed: unless that owner is exactly this server, drop them, also
        // when no setup is present (lost Keychain, older install).
        if defaults.string(forKey: "queueServer") != s.server.absoluteString { dropQueue() }
        defaults.set(s.server.absoluteString, forKey: "queueServer")
        SetupStore.save(s)
        setup = s
        setError(nil)
        applyRunning()
        if authorization == .notDetermined { requestPermission() }
        maybeUpload(force: true)
    }

    /// Forget the server and key, stop recording, and delete what was waiting
    /// to be sent, so it can never go to a server set up later.
    func forget() {
        SetupStore.clear()
        dropQueue()
        setup = nil
        applyRunning()
    }

    // MARK: running

    private var shouldRun: Bool {
        setup != nil && !paused && (authorization == .authorizedAlways || authorization == .authorizedWhenInUse)
    }

    private func applyBackgroundFlags() {
        let always = manager.authorizationStatus == .authorizedAlways
        manager.allowsBackgroundLocationUpdates = always
        manager.pausesLocationUpdatesAutomatically = always
    }

    private func applyRunning() {
        if shouldRun == running { return }
        running = shouldRun
        if running {
            manager.startMonitoringSignificantLocationChanges()
            manager.startMonitoringVisits()
            startMotion()
            startMoving()
        } else {
            moving = false
            manager.stopUpdatingLocation()
            manager.stopMonitoringSignificantLocationChanges()
            manager.stopMonitoringVisits()
            clearFence()
            motion.stopActivityUpdates()
            currentMode = nil
        }
    }

    private func startMotion() {
        guard CMMotionActivityManager.isActivityAvailable() else { return }
        motion.startActivityUpdates(to: .main) { [weak self] activity in
            guard let self, let activity else { return }
            if let m = Self.mode(for: activity) { self.currentMode = m }
        }
    }

    /// Same mapping as fernscout: a stationary reading says nothing about
    /// the transport mode, so it never overwrites a real one.
    nonisolated static func mode(for a: CMMotionActivity) -> String? {
        if a.walking || a.running { return "on_foot" }
        if a.cycling { return "bike" }
        if a.automotive { return "car" }
        if a.stationary { return nil }
        return a.unknown ? nil : "unknown"
    }

    private func startMoving() {
        clearFence()
        moving = true
        manager.startUpdatingLocation()
    }

    private func settle(at c: CLLocationCoordinate2D) {
        moving = false
        manager.stopUpdatingLocation()
        clearFence()
        let fence = CLCircularRegion(center: c, radius: Self.fenceRadius, identifier: Self.fenceId)
        fence.notifyOnExit = true
        fence.notifyOnEntry = false
        manager.startMonitoring(for: fence)
    }

    private func clearFence() {
        for r in manager.monitoredRegions where r.identifier == Self.fenceId { manager.stopMonitoring(for: r) }
    }

    private func record(_ time: Date, _ c: CLLocationCoordinate2D, acc: Double) {
        guard running, acc >= 0, acc <= Self.worstAccuracy else { return }
        let p = Point(t: Int(time.timeIntervalSince1970), lat: c.latitude, lon: c.longitude,
                      acc: (acc * 10).rounded() / 10, mode: currentMode)
        queue.append(p)
        queued += 1
        if lastPoint.map({ p.t >= $0.t }) ?? true {
            lastPoint = p
            defaults.set(try? JSONEncoder().encode(p), forKey: "lastPoint")
        }
        maybeUpload()
    }

    // MARK: upload

    /// Sends one batch when 30 minutes have passed since the last success
    /// (or always with `force`). Keeps going batch by batch while each one
    /// succeeds and more are waiting.
    func maybeUpload(force: Bool = false) {
        guard let setup, !uploading else { return }
        // Counted from the last attempt, not the last success, so a phone
        // that is offline does not retry on every fix.
        if !force, let last = lastAttempt ?? lastUpload, Date().timeIntervalSince(last) < Self.uploadInterval { return }
        let batch = queue.nextBatch()
        queued = queue.count
        guard !batch.isEmpty else { return }
        uploading = true
        lastAttempt = Date()
        let bg = UIApplication.shared.beginBackgroundTask(withName: "minigps-upload")
        Task {
            let result = await Self.send(batch, to: setup, session: session)
            uploading = false
            switch result {
            case .success:
                queue.remove(batch)
                lastUpload = Date()
                lastUploadCount = batch.count
                defaults.set(lastUpload, forKey: "lastUpload")
                defaults.set(batch.count, forKey: "lastUploadCount")
                setError(nil)
                queued = queue.count
                // A full batch means more were waiting before this one; send
                // them now. Points that arrived during the request wait for
                // the next interval, which is what keeps uploads batched.
                if batch.count == PointQueue.batchSize, queued > 0 { maybeUpload(force: true) }
            case .failure(let e):
                setError(e.message)
            }
            if bg != .invalid { UIApplication.shared.endBackgroundTask(bg) }
        }
    }

    struct UploadError: Error { let message: String }

    nonisolated static func request(_ batch: [Point], to setup: Setup) -> URLRequest {
        var req = URLRequest(url: setup.gpsURL, timeoutInterval: 30)
        req.httpMethod = "POST"
        req.setValue("Bearer \(setup.token)", forHTTPHeaderField: "Authorization")
        req.setValue("application/json", forHTTPHeaderField: "Content-Type")
        req.httpBody = try? JSONSerialization.data(withJSONObject: batch.map(\.wire))
        return req
    }

    nonisolated static func send(_ batch: [Point], to setup: Setup, session: URLSession) async -> Result<Void, UploadError> {
        do {
            let (data, resp) = try await session.data(for: request(batch, to: setup))
            let code = (resp as? HTTPURLResponse)?.statusCode ?? 0
            if (200..<300).contains(code) { return .success(()) }
            if code == 401 { return .failure(UploadError(message: "The server refused the key. Scan the setup code again.")) }
            let detail = (try? JSONSerialization.jsonObject(with: data) as? [String: Any])?["error"] as? String
            return .failure(UploadError(message: "Server answered \(code)" + (detail.map { ": \($0)" } ?? "")))
        } catch {
            return .failure(UploadError(message: "Not sent: \(error.localizedDescription)"))
        }
    }

    private func dropQueue() {
        queue.clear()
        defaults.removeObject(forKey: "queueServer")
        queued = 0
        lastAttempt = nil
        lastUpload = nil
        lastUploadCount = 0
        defaults.removeObject(forKey: "lastUpload")
        defaults.removeObject(forKey: "lastUploadCount")
        setError(nil)
    }

    private func setError(_ e: String?) {
        lastError = e
        defaults.set(e, forKey: "lastError")
    }

    /// Opening the app is a good moment to retry: the network is likely up.
    func foreground() {
        queued = queue.count
        maybeUpload(force: lastError != nil)
    }
}

// MARK: - CLLocationManagerDelegate

extension Tracker: CLLocationManagerDelegate {
    nonisolated func locationManager(_ manager: CLLocationManager, didUpdateLocations locations: [CLLocation]) {
        Task { @MainActor in
            for l in locations {
                record(l.timestamp, l.coordinate, acc: l.horizontalAccuracy)
                lastLocation = l
            }
            // A fix while GPS is off came from the significant-change
            // service: the phone moved ~500 m since it settled.
            if running && !moving { startMoving() }
        }
    }

    nonisolated func locationManager(_ manager: CLLocationManager, didVisit visit: CLVisit) {
        Task { @MainActor in
            guard running else { return }
            let acc = visit.horizontalAccuracy
            if visit.arrivalDate != .distantPast { record(visit.arrivalDate, visit.coordinate, acc: acc) }
            if visit.departureDate == .distantFuture {
                settle(at: visit.coordinate)
            } else {
                record(visit.departureDate, visit.coordinate, acc: acc)
                if !moving { startMoving() }
            }
        }
    }

    /// iOS paused GPS because the phone stopped. Pauses never resume by
    /// themselves, so fence the spot and restart on exit.
    nonisolated func locationManagerDidPauseLocationUpdates(_ manager: CLLocationManager) {
        Task { @MainActor in
            guard running, let l = lastLocation else { return }
            settle(at: l.coordinate)
        }
    }

    nonisolated func locationManager(_ manager: CLLocationManager, didExitRegion region: CLRegion) {
        Task { @MainActor in
            guard region.identifier == Self.fenceId, running else { return }
            startMoving()
        }
    }

    nonisolated func locationManager(_ manager: CLLocationManager, didFailWithError error: Error) {}

    nonisolated func locationManagerDidChangeAuthorization(_ manager: CLLocationManager) {
        Task { @MainActor in
            authorization = manager.authorizationStatus
            applyBackgroundFlags()
            // "While using" first, then ask once for "Always", as iOS wants.
            if authorization == .authorizedWhenInUse, !defaults.bool(forKey: "askedAlways") {
                defaults.set(true, forKey: "askedAlways")
                manager.requestAlwaysAuthorization()
            }
            applyRunning()
        }
    }
}
