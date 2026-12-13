// orch Companion, step 4 (ORCH-1195): record the call into two encrypted tracks. Design: ORCH-1267
// recording-design.md. Audio is written to disk only encrypted (AES-256-GCM, a new key per recording, kept in the
// Keychain). Audio callbacks only copy samples; converting, encrypting and writing run on one worker queue.
//
//   recordings/<id>/me.ocr, others.ocr   "OCR1" | track u8 | id 16 bytes | frames
//   frame   = u32 BE n | nonce 12 | n bytes ciphertext+tag
//   nonce   = u32 BE track | u64 BE counter;  AAD = "OCR1" | track | id | u64 BE counter
//   plain   = kind u8 | payload: 0 details JSON, 1 audio (u64 BE start sample | s16le PCM 16 kHz mono),
//             2 end (u64 BE frames | u64 BE samples)
//   recordings/<id>/info.json            a hint only (not authenticated, no audio, no key)

import AVFoundation
import CoreAudio
import CryptoKit
import Foundation
import Security

let sampleRate = 16000.0
let maxFrame = 1 << 20
let queueLimit = 600  // about one minute of buffers per track before the recording stops as "too slow"

enum Track: UInt8 { case me = 1, others = 2; var file: String { self == .me ? "me.ocr" : "others.ocr" } }

func be32(_ v: UInt32) -> Data { withUnsafeBytes(of: v.bigEndian) { Data($0) } }
func be64(_ v: UInt64) -> Data { withUnsafeBytes(of: v.bigEndian) { Data($0) } }

// MARK: - keys

protocol KeyStore {
    func put(_ id: String, _ key: SymmetricKey) -> Bool
    func get(_ id: String) -> SymmetricKey?
    func remove(_ id: String)
}

struct KeychainStore: KeyStore {
    let service = "orch Companion recordings"
    func query(_ id: String) -> [String: Any] {
        [kSecClass as String: kSecClassGenericPassword, kSecAttrService as String: service,
         kSecAttrAccount as String: id]
    }
    func put(_ id: String, _ key: SymmetricKey) -> Bool {
        var q = query(id)
        q[kSecValueData as String] = key.withUnsafeBytes { Data($0) }
        q[kSecAttrAccessible as String] = kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly
        SecItemDelete(query(id) as CFDictionary)
        return SecItemAdd(q as CFDictionary, nil) == errSecSuccess
    }
    func get(_ id: String) -> SymmetricKey? {
        var q = query(id)
        q[kSecReturnData as String] = true
        var out: CFTypeRef?
        guard SecItemCopyMatching(q as CFDictionary, &out) == errSecSuccess, let d = out as? Data, d.count == 32
        else { return nil }
        return SymmetricKey(data: d)
    }
    func remove(_ id: String) { SecItemDelete(query(id) as CFDictionary) }
}

/// Tests only: keys as files in a folder, used only with --headless and ORCH_COMPANION_TEST_KEYS.
struct FileKeyStore: KeyStore {
    let dir: URL
    func put(_ id: String, _ key: SymmetricKey) -> Bool {
        try? FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
        return FileManager.default.createFile(atPath: dir.appendingPathComponent(id).path,
                                              contents: key.withUnsafeBytes { Data($0) },
                                              attributes: [.posixPermissions: 0o600])
    }
    func get(_ id: String) -> SymmetricKey? {
        guard let d = FileManager.default.contents(atPath: dir.appendingPathComponent(id).path), d.count == 32
        else { return nil }
        return SymmetricKey(data: d)
    }
    func remove(_ id: String) { try? FileManager.default.removeItem(at: dir.appendingPathComponent(id)) }
}

// MARK: - one encrypted track

final class TrackWriter {
    let track: Track
    let idBytes: Data
    let key: SymmetricKey
    let handle: FileHandle
    var counter: UInt64 = 0
    var failed = false  // after any write error nothing more is written (a nonce is never used twice)
    var audioFrames: UInt64 = 0
    var samples: UInt64 = 0

    init?(folder: URL, track: Track, idBytes: Data, key: SymmetricKey) {
        let url = folder.appendingPathComponent(track.file)
        var head = Data("OCR1".utf8)
        head.append(track.rawValue)
        head.append(idBytes)
        guard FileManager.default.createFile(atPath: url.path, contents: head, attributes: [.posixPermissions: 0o600]),
              let h = try? FileHandle(forWritingTo: url) else { return nil }
        h.seekToEndOfFile()
        self.track = track
        self.idBytes = idBytes
        self.key = key
        handle = h
    }

    func frame(kind: UInt8, _ payload: Data) throws {
        guard !failed else { throw CaptureError.files }
        let counter = self.counter
        self.counter += 1
        var aad = Data("OCR1".utf8)
        aad.append(track.rawValue)
        aad.append(idBytes)
        aad.append(be64(counter))
        var nonceBytes = be32(UInt32(track.rawValue))
        nonceBytes.append(be64(counter))
        var plain = Data([kind])
        plain.append(payload)
        let box = try AES.GCM.seal(plain, using: key, nonce: try AES.GCM.Nonce(data: nonceBytes),
                                   authenticating: aad)
        let body = box.ciphertext + box.tag
        var out = be32(UInt32(body.count))
        out.append(nonceBytes)
        out.append(body)
        do { try handle.write(contentsOf: out) } catch { failed = true; throw error }
    }

    func details(_ obj: [String: Any]) throws {
        try frame(kind: 0, try JSONSerialization.data(withJSONObject: obj, options: [.sortedKeys]))
    }

    func audio(start: UInt64, pcm: [Int16]) throws {
        var payload = be64(start)
        pcm.withUnsafeBufferPointer { b in
            for s in b { withUnsafeBytes(of: s.littleEndian) { payload.append(contentsOf: $0) } }
        }
        try frame(kind: 1, payload)
        audioFrames += 1
        samples += UInt64(pcm.count)
    }

    func end() throws {
        guard !failed else { try? handle.close(); throw CaptureError.files }
        var payload = be64(audioFrames)
        payload.append(be64(samples))
        try frame(kind: 2, payload)
        try handle.synchronize()
        try handle.close()
    }
}

// MARK: - sources: copy samples out of the audio callback, nothing else

/// What a capture hands the worker (always called on the recording's worker queue): which track, when (seconds
/// since the recording started), 16 kHz mono samples.
typealias Deliver = (Track, Double, [Int16]) -> Void

/// Buffers handed from audio callbacks to the worker but not written yet; over the limit the recording stops.
final class Backlog {
    let lock = NSLock()
    var n = 0
    var over: () -> Void = {}
    func add() -> Bool {
        lock.lock(); defer { lock.unlock() }
        if n >= queueLimit * 2 { DispatchQueue.global().async(execute: over); return false }
        n += 1
        return true
    }
    func done() { lock.lock(); n -= 1; lock.unlock() }
}

protocol Capture { func start(_ deliver: @escaping Deliver) throws; func stop() }

/// Tests: 440 Hz for me, 660 Hz for others, 100 ms buffers, so the whole path runs without audio devices.
final class FakeCapture: Capture {
    var timer: DispatchSourceTimer?
    let q: DispatchQueue
    let tracks: [Track]
    init(work: DispatchQueue, tracks: [Track] = [.me, .others]) { q = work; self.tracks = tracks }
    func start(_ deliver: @escaping Deliver) throws {
        var n = 0
        let t = DispatchSource.makeTimerSource(queue: q)
        t.schedule(deadline: .now(), repeating: .milliseconds(100))
        t.setEventHandler {
            for (track, hz) in [(Track.me, 440.0), (Track.others, 660.0)] where self.tracks.contains(track) {
                let base = n * 1600
                let pcm = (0..<1600).map { i in Int16(8000 * sin(2 * .pi * hz * Double(base + i) / sampleRate)) }
                deliver(track, Double(base) / sampleRate, pcm)
            }
            n += 1
        }
        t.resume()
        timer = t
    }
    func stop() { timer?.cancel(); timer = nil }
}

/// Converts any float/int PCM buffer to 16 kHz mono s16 (on the worker, not in the callback).
final class To16k {
    var converter: AVAudioConverter?
    var from: AVAudioFormat?
    let out = AVAudioFormat(commonFormat: .pcmFormatInt16, sampleRate: sampleRate, channels: 1, interleaved: true)!

    func convert(_ buf: AVAudioPCMBuffer) -> [Int16] {
        if from == nil || from! != buf.format {
            from = buf.format
            converter = AVAudioConverter(from: buf.format, to: out)
        }
        guard let c = converter else { return [] }
        let cap = AVAudioFrameCount(Double(buf.frameLength) * sampleRate / buf.format.sampleRate) + 32
        guard let dst = AVAudioPCMBuffer(pcmFormat: out, frameCapacity: cap) else { return [] }
        var given = false
        var err: NSError?
        c.convert(to: dst, error: &err) { _, status in
            if given { status.pointee = .noDataNow; return nil }
            given = true
            status.pointee = .haveData
            return buf
        }
        guard err == nil, let p = dst.int16ChannelData else { return [] }
        return Array(UnsafeBufferPointer(start: p[0], count: Int(dst.frameLength)))
    }
}

/// My microphone: AVAudioEngine input; a configuration change (AirPods, new default microphone) rebuilds it.
/// What MicCapture needs from the audio engine; the selftest gives a fake one.
protocol MicEngine: AnyObject {
    /// From now on `changed` is called whenever the input device changes (nil: no more calls).
    func watch(_ changed: (() -> Void)?)
    /// The input's hardware format now (0 Hz or no channel while a device switch is under way).
    var hardwareFormat: AVAudioFormat { get }
    /// Stop, take the old tap off, install a tap in `format` and start again. Throws instead of aborting, also
    /// when AVFAudio raises an Objective-C exception.
    func tap(_ format: AVAudioFormat, _ block: @escaping AVAudioNodeTapBlock) throws
    func halt()
}

enum MicError: Error { case notReady, raised(String) }

/// A microphone format a tap can be installed with (ORCH-3028).
func micFormatUsable(_ f: AVAudioFormat) -> Bool { f.sampleRate > 0 && f.channelCount > 0 }

final class AVMicEngine: MicEngine {
    let engine = AVAudioEngine()
    var observer: NSObjectProtocol?
    func watch(_ changed: (() -> Void)?) {
        if let o = observer { NotificationCenter.default.removeObserver(o); observer = nil }
        guard let changed else { return }
        observer = NotificationCenter.default.addObserver(forName: .AVAudioEngineConfigurationChange, object: engine,
                                                          queue: nil) { _ in changed() }
    }
    var hardwareFormat: AVAudioFormat { engine.inputNode.inputFormat(forBus: 0) }

    func tap(_ format: AVAudioFormat, _ block: @escaping AVAudioNodeTapBlock) throws {
        var failed: Error?
        let raised = orchTry {
            self.engine.stop()
            let input = self.engine.inputNode
            input.removeTap(onBus: 0)
            // The tap takes the hardware format: the bus's output format can still be the old device's during a
            // switch, and a mismatch raises an exception (To16k converts whatever comes).
            input.installTap(onBus: 0, bufferSize: 4096, format: format, block: block)
            do { try self.engine.start() } catch { failed = error }
        }
        if let e = raised {
            _ = orchTry { self.engine.inputNode.removeTap(onBus: 0); self.engine.stop() }
            throw MicError.raised(e.name.rawValue)
        }
        if let e = failed { throw e }
    }

    func halt() { _ = orchTry { self.engine.inputNode.removeTap(onBus: 0); self.engine.stop() } }
}

final class MicCapture: Capture {
    let mic: MicEngine
    let started: UInt64
    let work: DispatchQueue
    let conv = To16k()
    let backlog: Backlog
    var deliver: Deliver?
    var onFail: ((String) -> Void)?
    /// After a device change the input can be unusable for a moment: tries this often, this far apart, then the
    /// recording stops cleanly instead of crashing.
    var retries = 5
    var retryDelay = 0.25
    /// Held around every engine change and the stopped flag, so stop() never overlaps a reinstall and no try
    /// starts the engine again after stop().
    let lock = NSLock()
    var stopped = false
    var generation = 0  // a newer configuration change ends the older one's tries (on the work queue)
    init(startedHostTime: UInt64, work: DispatchQueue, backlog: Backlog, mic: MicEngine = AVMicEngine()) {
        started = startedHostTime
        self.work = work
        self.backlog = backlog
        self.mic = mic
    }

    var isStopped: Bool { lock.lock(); defer { lock.unlock() }; return stopped }

    func start(_ deliver: @escaping Deliver) throws {
        self.deliver = deliver
        try install()
        mic.watch { [weak self] in self?.configurationChanged() }
    }

    /// The microphone changed (another input, a headset going into call mode): install the tap again.
    func configurationChanged() {
        work.async { [weak self] in
            guard let self else { return }
            self.generation += 1
            self.reinstall(attempt: 1, generation: self.generation)
        }
    }

    /// On the work queue.
    func reinstall(attempt n: Int, generation g: Int) {
        guard !isStopped, g == generation else { return }
        do {
            try install()
        } catch {
            if n < retries {
                work.asyncAfter(deadline: .now() + retryDelay) { [weak self] in self?.reinstall(attempt: n + 1, generation: g) }
            } else {
                lock.lock(); mic.halt(); lock.unlock()
                onFail?("the microphone could not be recorded")
            }
        }
    }

    func install() throws {
        lock.lock(); defer { lock.unlock() }
        guard !stopped else { return }
        let fmt = mic.hardwareFormat
        guard micFormatUsable(fmt) else { mic.halt(); throw MicError.notReady }
        try mic.tap(fmt) { [weak self] buf, when in
            guard let self, self.backlog.add() else { return }
            guard let copy = copyBuffer(buf) else { self.backlog.done(); return }
            let t = AVAudioTime.seconds(forHostTime: when.hostTime) - AVAudioTime.seconds(forHostTime: self.started)
            self.work.async { defer { self.backlog.done() }; self.deliver?(.me, t, self.conv.convert(copy)) }
        }
    }

    func stop() {
        mic.watch(nil)
        lock.lock(); stopped = true; mic.halt(); lock.unlock()
    }
}

func copyBuffer(_ b: AVAudioPCMBuffer) -> AVAudioPCMBuffer? {
    guard let c = AVAudioPCMBuffer(pcmFormat: b.format, frameCapacity: b.frameLength) else { return nil }
    c.frameLength = b.frameLength
    let src = UnsafeMutableAudioBufferListPointer(b.mutableAudioBufferList)
    let dst = UnsafeMutableAudioBufferListPointer(c.mutableAudioBufferList)
    for i in 0..<min(src.count, dst.count) {
        if let s = src[i].mData, let d = dst[i].mData { memcpy(d, s, Int(min(src[i].mDataByteSize, dst[i].mDataByteSize))) }
    }
    return c
}

/// The call's sound: a Core Audio process tap on the call app's audio processes (macOS 14.2+), through a private
/// aggregate device. The processes are looked up again every 2 s and the tap rebuilt when they change.
final class CallSoundCapture: Capture {
    let bundles: Set<String>
    let started: UInt64
    let work: DispatchQueue
    let conv = To16k()
    var tap = AudioObjectID(kAudioObjectUnknown)
    var agg = AudioObjectID(kAudioObjectUnknown)
    var proc: AudioDeviceIOProcID?
    var format: AVAudioFormat?
    var current: [AudioObjectID] = []
    var timer: DispatchSourceTimer?
    var deliver: Deliver?
    var onFail: ((String) -> Void)?
    let backlog: Backlog
    let lock = NSLock()
    var stopped = false

    init(bundles: Set<String>, startedHostTime: UInt64, work: DispatchQueue, backlog: Backlog) {
        self.bundles = bundles
        started = startedHostTime
        self.work = work
        self.backlog = backlog
    }

    func objects() -> [AudioObjectID] {
        audioProcesses().filter { p in bundles.contains { p.bundle == $0 || p.bundle.hasPrefix($0 + ".") } }.map { $0.object }.sorted()
    }

    func start(_ deliver: @escaping Deliver) throws {
        self.deliver = deliver
        try rebuild()
        let t = DispatchSource.makeTimerSource(queue: work)
        t.schedule(deadline: .now() + 2, repeating: 2)
        t.setEventHandler { [weak self] in
            guard let self, self.objects() != self.current else { return }
            do { try self.rebuild() } catch { self.onFail?("the call's sound could not be recorded") }
        }
        t.resume()
        timer = t
    }

    func rebuild() throws {
        lock.lock(); defer { lock.unlock() }
        guard !stopped else { return }
        teardownLocked()
        let next = objects()
        guard !next.isEmpty else { current = next; return }
        let desc = CATapDescription(stereoMixdownOfProcesses: next)
        desc.isPrivate = true
        desc.muteBehavior = .unmuted
        guard AudioHardwareCreateProcessTap(desc, &tap) == noErr else { throw CaptureError.tap }
        var asbd = AudioStreamBasicDescription()
        var addr = AudioObjectPropertyAddress(mSelector: kAudioTapPropertyFormat, mScope: kAudioObjectPropertyScopeGlobal,
                                              mElement: kAudioObjectPropertyElementMain)
        var size = UInt32(MemoryLayout<AudioStreamBasicDescription>.size)
        guard AudioObjectGetPropertyData(tap, &addr, 0, nil, &size, &asbd) == noErr,
              let fmt = AVAudioFormat(streamDescription: &asbd) else { throw CaptureError.tap }
        format = fmt
        let uid = desc.uuid.uuidString
        let aggDesc: [String: Any] = [
            kAudioAggregateDeviceNameKey: "orch Companion call sound",
            kAudioAggregateDeviceUIDKey: UUID().uuidString,
            kAudioAggregateDeviceIsPrivateKey: true,
            kAudioAggregateDeviceIsStackedKey: false,
            kAudioAggregateDeviceTapAutoStartKey: true,
            kAudioAggregateDeviceTapListKey: [[kAudioSubTapUIDKey: uid, kAudioSubTapDriftCompensationKey: true]],
        ]
        guard AudioHardwareCreateAggregateDevice(aggDesc as CFDictionary, &agg) == noErr else { throw CaptureError.tap }
        let st = AudioDeviceCreateIOProcIDWithBlock(&proc, agg, nil) { [weak self] _, inData, inTime, _, _ in
            guard let self, let fmt = self.format, self.backlog.add() else { return }
            guard let buf = AVAudioPCMBuffer(pcmFormat: fmt, bufferListNoCopy: inData, deallocator: nil),
                  let copy = copyBuffer(buf) else { self.backlog.done(); return }
            let t = AVAudioTime.seconds(forHostTime: inTime.pointee.mHostTime)
                - AVAudioTime.seconds(forHostTime: self.started)
            self.work.async { defer { self.backlog.done() }; self.deliver?(.others, t, self.conv.convert(copy)) }
        }
        guard st == noErr, let p = proc, AudioDeviceStart(agg, p) == noErr else { teardownLocked(); throw CaptureError.tap }
        current = next
    }

    func teardownLocked() {
        if let p = proc { AudioDeviceStop(agg, p); AudioDeviceDestroyIOProcID(agg, p) }
        proc = nil
        if agg != kAudioObjectUnknown { AudioHardwareDestroyAggregateDevice(agg) }
        if tap != kAudioObjectUnknown { AudioHardwareDestroyProcessTap(tap) }
        agg = AudioObjectID(kAudioObjectUnknown)
        tap = AudioObjectID(kAudioObjectUnknown)
    }

    func stop() {
        timer?.cancel()
        lock.lock(); stopped = true; teardownLocked(); lock.unlock()
    }
}

enum CaptureError: Error { case tap, key, files }

// MARK: - one recording

final class Recording {
    let id: String
    let folder: URL
    let work = DispatchQueue(label: "orch.companion.recording")
    var writers: [Track: TrackWriter] = [:]
    var captures: [Capture] = []
    let backlog = Backlog()
    var stoppedWhy: String?
    let gate = NSLock()
    var closing = false
    let finished = DispatchSemaphore(value: 0)
    var isClosing: Bool { gate.lock(); defer { gate.unlock() }; return closing }
    let onStop: (String) -> Void
    let startedAt = Date()
    let forWs: [String]  // the workspaces that used Companion when it started (authenticated in the tracks)
    var info: [String: Any]
    /// Spans (seconds since the start) while someone joined and had not agreed: no audio of them is kept.
    var pauses: [(from: Double, to: Double?)] = []
    var isPaused: Bool { gate.lock(); defer { gate.unlock() }; return pauses.last.map { $0.to == nil } ?? false }

    /// An in-person recording ("Record now", ORCH-3045): only this Mac's microphone, no call sound.
    let inPerson: Bool

    /// Starts recording now. Throws (and records nothing) when the key cannot be kept or a capture cannot start.
    /// `inPerson`: only the microphone is recorded; the others track stays empty (it is still written, so every
    /// reader sees the same two files). `fakeMic` (tests): the real microphone path (MicCapture) on a fake device
    /// that can be switched, with a fake call sound beside it.
    init(home: URL, keys: KeyStore, app: String, bundles: Set<String>, consentAt: Date, fake: Bool,
         forWorkspaces: [String] = [], inPerson: Bool = false, fakeMic: MicEngine? = nil,
         onStop: @escaping (String) -> Void) throws {
        self.inPerson = inPerson
        let uuid = UUID()
        id = uuid.uuidString.lowercased()
        forWs = forWorkspaces
        let idBytes = withUnsafeBytes(of: uuid.uuid) { Data($0) }
        folder = home.appendingPathComponent("recordings").appendingPathComponent(id)
        self.onStop = onStop
        info = ["v": 1, "id": id, "app": app, "started": iso.string(from: startedAt), "state": "recording",
                "consent": ["answer": "agreed", "at": iso.string(from: consentAt)], "for": forWorkspaces]
        let key = SymmetricKey(size: .bits256)
        guard keys.put(id, key), let back = keys.get(id),
              back.withUnsafeBytes({ Data($0) }) == key.withUnsafeBytes({ Data($0) }) else { throw CaptureError.key }
        // A start that fails leaves nothing (ORCH-3816 G): no folder, no Keychain key, no info.json saying "recording"
        // until the crash sweep turns it into an empty "stopped" recording.
        do {
            try begin(keys: keys, key: key, idBytes: idBytes, app: app, bundles: bundles, consentAt: consentAt,
                      fake: fake, forWorkspaces: forWorkspaces, fakeMic: fakeMic)
        } catch {
            for c in captures { c.stop() }
            for w in writers.values { try? w.handle.close() }
            writers = [:]
            try? FileManager.default.removeItem(at: folder)
            keys.remove(id)
            throw error
        }
    }

    /// The part of the start that can fail after the key is kept: the folder, both tracks, info.json, the captures.
    private func begin(keys: KeyStore, key: SymmetricKey, idBytes: Data, app: String, bundles: Set<String>,
                       consentAt: Date, fake: Bool, forWorkspaces: [String], fakeMic: MicEngine?) throws {
        let fm = FileManager.default
        try fm.createDirectory(at: folder, withIntermediateDirectories: true, attributes: [.posixPermissions: 0o700])
        chmod(folder.deletingLastPathComponent().path, 0o700)
        for t in [Track.me, .others] {
            guard let w = TrackWriter(folder: folder, track: t, idBytes: idBytes, key: key) else {
                throw CaptureError.files
            }
            try w.details(["app": app, "started": iso.string(from: startedAt), "consent": "agreed",
                           "consent_at": iso.string(from: consentAt), "recording": id,
                           "track": t == .me ? "me" : "others", "for": forWorkspaces])
            writers[t] = w
        }
        writeInfo()
        let host = mach_absolute_time()
        backlog.over = { [weak self] in self?.stop(why: "the computer was too slow to keep up") }
        let mic = MicCapture(startedHostTime: host, work: work, backlog: backlog, mic: fakeMic ?? AVMicEngine())
        let sound = CallSoundCapture(bundles: bundles, startedHostTime: host, work: work, backlog: backlog)
        mic.onFail = { [weak self] why in self?.stop(why: why) }
        sound.onFail = { [weak self] why in self?.stop(why: why) }
        captures = fakeMic != nil ? (inPerson ? [mic] : [mic, FakeCapture(work: work, tracks: [.others])])
            : fake ? [FakeCapture(work: work, tracks: inPerson ? [.me] : [.me, .others])]
            : inPerson ? [mic] : [mic, sound]
        for c in captures { try c.start { [weak self] t, s, pcm in self?.take(t, s, pcm) } }
    }

    /// Someone joined: from now on nothing is kept until resume(); a buffer that reaches into a pause is dropped.
    func pause() {
        gate.lock()
        guard !closing, pauses.last.map({ $0.to != nil }) ?? true else { gate.unlock(); return }
        let at = Date().timeIntervalSince(startedAt)
        pauses.append((at, nil))
        gate.unlock()
        work.async { [weak self] in self?.notePauses() }
    }

    /// Everyone agreed again: keep audio from now on.
    func resume() {
        gate.lock()
        guard !closing, let last = pauses.last, last.to == nil else { gate.unlock(); return }
        pauses[pauses.count - 1].to = Date().timeIntervalSince(startedAt)
        gate.unlock()
        work.async { [weak self] in self?.notePauses() }
    }

    /// On the worker queue (info is written there).
    func notePauses() {
        gate.lock(); let p = pauses; gate.unlock()
        info["paused"] = p.map { span -> [String: Any] in
            var o: [String: Any] = ["from": span.from]
            if let to = span.to { o["to"] = to }
            return o
        }
        writeInfo()
    }

    func inPause(_ from: Double, _ to: Double) -> Bool {
        gate.lock(); defer { gate.unlock() }
        return pauses.contains { from < ($0.to ?? .infinity) && to > $0.from }
    }

    /// From a capture, on the worker queue.
    func take(_ t: Track, _ seconds: Double, _ pcm: [Int16]) {
        guard !isClosing, let w = writers[t], !pcm.isEmpty else { return }
        if inPause(seconds, seconds + Double(pcm.count) / sampleRate) { return }
        do { try w.audio(start: UInt64(max(0, seconds) * sampleRate), pcm: pcm) }
        catch { stop(why: "it could not write to the disk") }
    }

    /// Stops taking audio at once (also while the worker is busy writing), then ends both files on the worker.
    func stop(why: String = "the call ended") {
        gate.lock()
        if closing { gate.unlock(); return }
        closing = true
        gate.unlock()
        let caps = captures
        DispatchQueue.global(qos: .userInitiated).async { for c in caps { c.stop() } }
        work.async { [weak self] in
            guard let self else { return }
            defer { self.finished.signal() }
            self.stoppedWhy = why
            var ok = true
            for w in self.writers.values { do { try w.end() } catch { ok = false } }
            self.info["state"] = ok && ["the call ended", "you stopped it", "not everyone agreed"].contains(why) ? "done" : "stopped"
            self.info["why"] = why
            self.info["ended"] = iso.string(from: Date())
            self.info["seconds"] = Double(self.writers[.me]?.samples ?? 0) / sampleRate
            self.writeInfo()
            self.onStop(why)
        }
    }

    /// For quitting and updates: stop and wait (at most `seconds`) until both files are ended.
    func stopAndWait(why: String, seconds: Double = 5) {
        stop(why: why)
        _ = finished.wait(timeout: .now() + seconds)
    }

    func writeInfo() {
        guard let d = try? JSONSerialization.data(withJSONObject: info, options: [.sortedKeys]) else { return }
        let tmp = folder.appendingPathComponent(".info.part")
        FileManager.default.createFile(atPath: tmp.path, contents: d, attributes: [.posixPermissions: 0o600])
        _ = rename(tmp.path, folder.appendingPathComponent("info.json").path)
    }
}

// MARK: - recordings a crash left open

let leftOpenWhy = "orch Companion closed unexpectedly"

/// On start: a recording whose info.json still says "recording" was left open when the app ended without stopping
/// it (a crash). It becomes "stopped" so it is listed, picked and transcribed like any stopped one (ORCH-3028).
/// The audio up to the crash is kept: the tracks read as "cut off". Seconds come from the me track when its key is
/// there, else from when the tracks were last written. Returns the ids it closed.
/// The ids of recordings left open (cheap: reads info.json only). Skips `current` and the one another running
/// Companion reports in now.json. `quietFor` (the look that runs once a minute, ORCH-3047): also skips a recording
/// whose tracks were written in the last so many seconds, so one a second running Companion still writes is
/// never closed under it.
func leftOpenRecordings(home: URL, current: String? = nil, quietFor: Double = 0) -> [String] {
    let fm = FileManager.default
    let rec = home.appendingPathComponent("recordings")
    var liveElsewhere: String?
    if let d = try? Data(contentsOf: home.appendingPathComponent("now.json")), d.count < 65536,
       let o = try? JSONSerialization.jsonObject(with: d) as? [String: Any],
       let pid = o["pid"] as? Int, pid > 0, Int32(pid) != getpid(), kill(Int32(pid), 0) == 0 {
        liveElsewhere = o["recording_id"] as? String
    }
    return ((try? fm.contentsOfDirectory(atPath: rec.path)) ?? []).sorted().filter { name in
        guard name != current, name != liveElsewhere, UUID(uuidString: name) != nil,
              let d = try? Data(contentsOf: rec.appendingPathComponent(name).appendingPathComponent("info.json")),
              d.count < 65536, let o = try? JSONSerialization.jsonObject(with: d) as? [String: Any] else { return false }
        guard (o["id"] as? String) == name, o["state"] as? String == "recording" else { return false }
        if quietFor > 0 {
            for f in [Track.me.file, Track.others.file] {
                let p = rec.appendingPathComponent(name).appendingPathComponent(f).path
                if let m = (try? fm.attributesOfItem(atPath: p))?[.modificationDate] as? Date,
                   Date().timeIntervalSince(m) < quietFor { return false }
            }
        }
        return true
    }
}

/// Closes the given left-open recordings (reads the me track: run it off the main thread for long ones).
@discardableResult
func closeLeftOpen(home: URL, keys: KeyStore, ids: [String]) -> [String] {
    let fm = FileManager.default
    let rec = home.appendingPathComponent("recordings")
    var closed: [String] = []
    for name in ids {
        let dir = rec.appendingPathComponent(name)
        let infoURL = dir.appendingPathComponent("info.json")
        guard let d = try? Data(contentsOf: infoURL), d.count < 65536,
              var info = try? JSONSerialization.jsonObject(with: d) as? [String: Any],
              (info["id"] as? String) == name, info["state"] as? String == "recording" else { continue }
        var last: Date?
        for f in [Track.me.file, Track.others.file] {
            if let m = (try? fm.attributesOfItem(atPath: dir.appendingPathComponent(f).path))?[.modificationDate] as? Date {
                last = max(last ?? m, m)
            }
        }
        let started = (info["started"] as? String).flatMap { iso.date(from: $0) }
        let ended = last ?? started ?? Date()
        var seconds = started.map { max(0, ended.timeIntervalSince($0)) } ?? 0
        if let key = keys.get(name) {
            let r = readTrack(dir.appendingPathComponent(Track.me.file), key: key, expect: .me)
            if ["complete", "cut off"].contains(r["state"] as? String ?? ""), let s = r["seconds"] as? Double { seconds = s }
        }
        info["state"] = "stopped"
        info["why"] = leftOpenWhy
        info["ended"] = iso.string(from: ended)
        info["seconds"] = seconds
        guard let out = try? JSONSerialization.data(withJSONObject: info, options: [.sortedKeys]) else { continue }
        let tmp = dir.appendingPathComponent(".info.part")
        guard fm.createFile(atPath: tmp.path, contents: out, attributes: [.posixPermissions: 0o600]),
              rename(tmp.path, infoURL.path) == 0 else { continue }
        closed.append(name)
    }
    return closed
}

// MARK: - reading a recording back (tests now, sending it on in step 6)

/// Reads one track with every check: "complete" (end frame, totals match), "cut off" (whole frames up to a crash,
/// no end frame) or "broken" (anything else: wrong key, a changed, missing, doubled or swapped frame).
func readTrack(_ url: URL, key: SymmetricKey, expect: Track, onAudio: ((UInt64, [Int16]) -> Void)? = nil)
    -> [String: Any] {
    guard let data = try? Data(contentsOf: url, options: .alwaysMapped), data.count >= 21,
          data.prefix(4) == Data("OCR1".utf8), let track = Track(rawValue: data[data.startIndex + 4])
    else { return ["state": "broken", "why": "not a recording"] }
    guard track == expect else { return ["state": "broken", "why": "the other track"] }
    let idBytes = data.subdata(in: data.startIndex + 5 ..< data.startIndex + 21)
    var at = data.startIndex + 21
    var counter: UInt64 = 0
    var frames: UInt64 = 0, samples: UInt64 = 0
    var details: Any = NSNull()
    var crossings = 0
    var last: Int16 = 0
    var next: UInt64? = nil
    var gaps: [[Double]] = []  // [from, to] seconds with no audio (paused while someone had not agreed)
    func broken(_ why: String) -> [String: Any] { ["state": "broken", "why": why, "frame": counter] }
    while at < data.endIndex {
        guard data.endIndex - at >= 16 else { return cut() }
        let n = Int(data.subdata(in: at ..< at + 4).withUnsafeBytes { $0.loadUnaligned(as: UInt32.self).bigEndian })
        guard n >= 17, n <= maxFrame else { return broken("frame size") }
        guard data.endIndex - at >= 16 + n else { return cut() }
        let nonceBytes = data.subdata(in: at + 4 ..< at + 16)
        var want = be32(UInt32(track.rawValue)); want.append(be64(counter))
        guard nonceBytes == want else { return broken("frame order") }
        let body = data.subdata(in: at + 16 ..< at + 16 + n)
        var aad = Data("OCR1".utf8); aad.append(track.rawValue); aad.append(idBytes); aad.append(be64(counter))
        guard let box = try? AES.GCM.SealedBox(nonce: AES.GCM.Nonce(data: nonceBytes), ciphertext: body.dropLast(16),
                                               tag: body.suffix(16)),
              let plain = try? AES.GCM.open(box, using: key, authenticating: aad), let kind = plain.first
        else { return broken("wrong key or changed frame") }
        let payload = plain.dropFirst()
        switch kind {
        case 0 where counter == 0:
            details = (try? JSONSerialization.jsonObject(with: Data(payload))) ?? NSNull()
        case 1 where counter > 0 && payload.count >= 8 && (payload.count - 8) % 2 == 0:
            let start = Data(payload.prefix(8)).withUnsafeBytes { $0.loadUnaligned(as: UInt64.self).bigEndian }
            let pcm: [Int16] = Data(payload.dropFirst(8)).withUnsafeBytes { raw in
                (0 ..< raw.count / 2).map { Int16(littleEndian: raw.loadUnaligned(fromByteOffset: $0 * 2, as: Int16.self)) }
            }
            for s in pcm { if (s >= 0) != (last >= 0) { crossings += 1 }; last = s }
            if let n = next, start > n + UInt64(sampleRate / 2) {
                gaps.append([Double(n) / sampleRate, Double(start) / sampleRate])
            }
            next = max(next ?? 0, start + UInt64(pcm.count))
            frames += 1; samples += UInt64(pcm.count)
            onAudio?(start, pcm)
        case 2 where counter > 0 && payload.count == 16:
            let f = Data(payload.prefix(8)).withUnsafeBytes { $0.loadUnaligned(as: UInt64.self).bigEndian }
            let s = Data(payload.suffix(8)).withUnsafeBytes { $0.loadUnaligned(as: UInt64.self).bigEndian }
            guard f == frames, s == samples else { return broken("totals") }
            guard at + 16 + n == data.endIndex else { return broken("data after the end") }
            return result("complete")
        default:
            return broken("frame kind")
        }
        counter += 1
        at += 16 + n
    }
    return cut()
    func cut() -> [String: Any] { result("cut off") }
    func result(_ st: String) -> [String: Any] {
        let secs = Double(samples) / sampleRate
        return ["state": st, "track": track == .me ? "me" : "others", "frames": frames, "samples": samples,
                "seconds": secs, "hz": secs > 0 ? Double(crossings) / 2 / secs : 0, "details": details, "gaps": gaps,
                "recording": UUID(uuid: idBytes.withUnsafeBytes { $0.loadUnaligned(as: uuid_t.self) }).uuidString.lowercased()]
    }
}

func readRecording(_ folder: URL, keys: KeyStore) -> [String: Any] {
    let id = folder.lastPathComponent
    guard let key = keys.get(id) else { return ["state": "broken", "why": "no key"] }
    var out: [String: Any] = [:]
    for t in [Track.me, .others] {
        var r = readTrack(folder.appendingPathComponent(t.file), key: key, expect: t)
        if let rid = r["recording"] as? String, rid != id { r = ["state": "broken", "why": "another recording"] }
        out[t == .me ? "me" : "others"] = r
    }
    return out
}

// MARK: - selftest (ORCH-3028)

/// A microphone for tests: its format can be made unusable, and its tap can raise like AVFAudio does. With
/// `feeds` it also hands a 440 Hz tone to the tap, and `switchTo` is a device change in the middle of a recording
/// (ORCH-3031): the engine stops, as the real one does, and tells its watcher.
final class FakeMicEngine: MicEngine {
    let lock = NSLock()
    var formats: [AVAudioFormat]  // one per install; the last one stays
    var raise = false
    var taps = 0, halts = 0
    let feeds: Bool
    var changed: (() -> Void)?
    var timer: DispatchSourceTimer?
    var fed = 0.0  // seconds of tone handed out so far: the tone goes on in step across a switch
    let feedQueue = DispatchQueue(label: "orch.companion.fake-mic")
    init(_ formats: [AVAudioFormat], feeds: Bool = false) { self.formats = formats; self.feeds = feeds }
    /// A fake device at `hz` (0: a device that is not there, as in the middle of a switch).
    static func device(_ hz: Double) -> AVAudioFormat {
        var zero = AudioStreamBasicDescription()
        // AVAudioFormat refuses 0 Hz in its initializer; a stream description with 0 Hz is what a switch shows.
        return (hz > 0 ? AVAudioFormat(standardFormatWithSampleRate: hz, channels: 1) : nil)
            ?? AVAudioFormat(streamDescription: &zero) ?? AVAudioFormat()
    }
    func watch(_ changed: (() -> Void)?) { lock.lock(); self.changed = changed; lock.unlock() }
    var hardwareFormat: AVAudioFormat {
        lock.lock(); defer { lock.unlock() }
        return formats.count > 1 ? formats.removeFirst() : formats[0]
    }
    func tap(_ format: AVAudioFormat, _ block: @escaping AVAudioNodeTapBlock) throws {
        if raise, let e = orchTry({ NSException(name: .invalidArgumentException, reason: "format mismatch").raise() }) {
            throw MicError.raised(e.name.rawValue)
        }
        lock.lock(); defer { lock.unlock() }
        taps += 1
        guard feeds else { return }
        timer?.cancel()
        let n = AVAudioFrameCount(format.sampleRate / 10)
        let t = DispatchSource.makeTimerSource(queue: feedQueue)
        t.schedule(deadline: .now(), repeating: .milliseconds(100))
        t.setEventHandler { [weak self] in
            guard let self, let buf = AVAudioPCMBuffer(pcmFormat: format, frameCapacity: n),
                  let ch = buf.floatChannelData else { return }
            buf.frameLength = n
            for i in 0..<Int(n) { ch[0][i] = Float(0.25 * sin(2 * .pi * 440 * (self.fed + Double(i) / format.sampleRate))) }
            self.fed += 0.1
            block(buf, AVAudioTime(hostTime: mach_absolute_time()))
        }
        t.resume()
        timer = t
    }
    func halt() { lock.lock(); halts += 1; timer?.cancel(); timer = nil; lock.unlock() }
    /// The person switches the microphone: the device is now `hz` (0: gone).
    func switchTo(_ hz: Double) {
        lock.lock()
        formats = [FakeMicEngine.device(hz)]
        timer?.cancel(); timer = nil
        let tell = changed
        lock.unlock()
        tell?()
    }
}

func recordSelftest() -> Int {
    var failed = 0
    func check(_ ok: Bool, _ what: String) { if ok { print("ok   \(what)") } else { failed += 1; print("FAIL \(what)") } }
    let good = AVAudioFormat(standardFormatWithSampleRate: 48000, channels: 1)!
    let bad = FakeMicEngine.device(0)
    check(!micFormatUsable(bad) && micFormatUsable(good), "a 0 Hz or channel-less microphone format is not used")

    func run(_ fake: FakeMicEngine, change: Bool = true) -> (String?, MicCapture) {
        let q = DispatchQueue(label: "selftest.mic")
        let m = MicCapture(startedHostTime: mach_absolute_time(), work: q, backlog: Backlog(), mic: fake)
        m.retryDelay = 0.02
        let done = DispatchSemaphore(value: 0)
        var why: String?
        m.onFail = { w in why = w; done.signal() }
        do { try m.start { _, _, _ in } } catch { return ("start: \(error)", m) }
        if change { m.configurationChanged() }
        _ = done.wait(timeout: .now() + 1)
        q.sync {}
        return (why, m)
    }
    let zeroAfterSwitch = FakeMicEngine([good, bad])
    let (why1, _) = run(zeroAfterSwitch)
    check(why1 == "the microphone could not be recorded" && zeroAfterSwitch.taps == 1,
          "a microphone switch that stays at 0 Hz stops the recording cleanly, no crash")
    let recovers = FakeMicEngine([good, bad, bad, good])
    let (why2, _) = run(recovers)
    check(why2 == nil && recovers.taps == 2, "a microphone that is back after a moment keeps recording")
    let raising = FakeMicEngine([good])
    let q = DispatchQueue(label: "selftest.mic.raise")
    let m = MicCapture(startedHostTime: mach_absolute_time(), work: q, backlog: Backlog(), mic: raising)
    m.retryDelay = 0.02
    let done = DispatchSemaphore(value: 0)
    var why3: String?
    m.onFail = { w in why3 = w; done.signal() }
    try? m.start { _, _, _ in }
    raising.raise = true
    m.configurationChanged()
    _ = done.wait(timeout: .now() + 1)
    check(why3 == "the microphone could not be recorded", "an exception from the audio engine stops the recording cleanly")
    let stopping = FakeMicEngine([good, bad])
    let q4 = DispatchQueue(label: "selftest.mic.stop")
    let m4 = MicCapture(startedHostTime: mach_absolute_time(), work: q4, backlog: Backlog(), mic: stopping)
    m4.retryDelay = 0.05
    var why4: String?
    m4.onFail = { w in why4 = w }
    try? m4.start { _, _, _ in }
    m4.configurationChanged()
    m4.stop()
    Thread.sleep(forTimeInterval: 0.4)
    q4.sync {}
    check(why4 == nil && stopping.taps == 1, "a stopped recording does not start the microphone again")

    failed += micSwitchSelftest()

    // A recording left open by a crash is closed as stopped on the next start; others stay as they are.
    let home = FileManager.default.temporaryDirectory.appendingPathComponent("orch-companion-selftest-\(UUID().uuidString)")
    defer { try? FileManager.default.removeItem(at: home) }
    let keys = FileKeyStore(dir: home.appendingPathComponent("keys"))
    func folder(_ state: String) -> (String, URL) {
        let id = UUID().uuidString.lowercased()
        let dir = home.appendingPathComponent("recordings").appendingPathComponent(id)
        try? FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
        let info: [String: Any] = ["v": 1, "id": id, "app": "Teams", "state": state,
                                   "started": iso.string(from: Date(timeIntervalSinceNow: -120))]
        try? JSONSerialization.data(withJSONObject: info).write(to: dir.appendingPathComponent("info.json"))
        return (id, dir)
    }
    func info(_ dir: URL) -> [String: Any] {
        (try? Data(contentsOf: dir.appendingPathComponent("info.json")))
            .flatMap { try? JSONSerialization.jsonObject(with: $0) as? [String: Any] } ?? [:]
    }
    let (crashed, crashedDir) = folder("recording")
    let key = SymmetricKey(size: .bits256)
    _ = keys.put(crashed, key)
    let uuid = UUID(uuidString: crashed)!.uuid
    if let w = TrackWriter(folder: crashedDir, track: .me, idBytes: withUnsafeBytes(of: uuid) { Data($0) }, key: key) {
        try? w.details(["recording": crashed, "track": "me"])
        try? w.audio(start: 0, pcm: [Int16](repeating: 1, count: 24000))  // 1.5 s, no end frame: cut off by the crash
    }
    let (noKey, noKeyDir) = folder("recording")
    let (current, currentDir) = folder("recording")
    let (_, doneDir) = folder("done")
    check(leftOpenRecordings(home: home, current: current, quietFor: 120) == [noKey],
          "the look once a minute leaves a recording alone whose tracks were just written")
    let found = leftOpenRecordings(home: home, current: current)
    let closed = closeLeftOpen(home: home, keys: keys, ids: found)
    let c = info(crashedDir), n = info(noKeyDir)
    check(Set(closed) == [crashed, noKey] && c["state"] as? String == "stopped" && c["why"] as? String == leftOpenWhy
          && c["seconds"] as? Double == 1.5 && c["ended"] is String,
          "a recording left open by a crash becomes stopped with its length")
    check(n["state"] as? String == "stopped" && (n["seconds"] as? Double).map { $0 >= 0 } == true,
          "without its key it is still closed")
    check(info(currentDir)["state"] as? String == "recording" && info(doneDir)["state"] as? String == "done",
          "the running and the finished recordings are left alone")
    check(Set(found) == [crashed, noKey] && closeLeftOpen(home: home, keys: keys, ids: found).isEmpty
          && leftOpenRecordings(home: home, current: current).isEmpty, "closing twice changes nothing")

    // The look that runs once a minute (ORCH-3047): a recording another orch Companion makes is left alone while
    // that one runs, and closed once it is gone.
    let (elsewhere, elsewhereDir) = folder("recording")
    func writeNow(pid: Int) {
        let now: [String: Any] = ["v": 1, "state": "call", "pid": pid, "recording_id": elsewhere]
        try? JSONSerialization.data(withJSONObject: now).write(to: home.appendingPathComponent("now.json"))
    }
    writeNow(pid: Int(getppid()))
    check(leftOpenRecordings(home: home, current: current).isEmpty,
          "a recording another running orch Companion makes is left alone")
    writeNow(pid: Int(Int32.max - 1))
    let gone = leftOpenRecordings(home: home, current: current)
    check(gone == [elsewhere] && closeLeftOpen(home: home, keys: keys, ids: gone) == [elsewhere]
          && info(elsewhereDir)["state"] as? String == "stopped" && info(currentDir)["state"] as? String == "recording",
          "once that orch Companion is gone its recording is closed; the one made here stays")
    return failed
}

/// ORCH-3031: the microphone is switched in the middle of a whole recording (fake device, real MicCapture and
/// Recording). It goes on with the new device, or it ends by itself with both tracks ended and the part so far
/// readable; it is never left as "recording".
func micSwitchSelftest() -> Int {
    var failed = 0
    func check(_ ok: Bool, _ what: String) { if ok { print("ok   \(what)") } else { failed += 1; print("FAIL \(what)") } }
    let home = FileManager.default.temporaryDirectory.appendingPathComponent("orch-companion-selftest-\(UUID().uuidString)")
    defer { try? FileManager.default.removeItem(at: home) }
    let keys = FileKeyStore(dir: home.appendingPathComponent("keys"))
    func info(_ r: Recording) -> [String: Any] {
        (try? Data(contentsOf: r.folder.appendingPathComponent("info.json")))
            .flatMap { try? JSONSerialization.jsonObject(with: $0) as? [String: Any] } ?? [:]
    }
    /// A recording on a fake 48 kHz microphone; `stopped` gets the reason when it ends.
    func record(_ mic: FakeMicEngine, _ stopped: DispatchSemaphore, _ why: @escaping (String) -> Void) -> Recording? {
        let r = try? Recording(home: home, keys: keys, app: "Teams", bundles: [], consentAt: Date(), fake: false,
                               fakeMic: mic) { w in why(w); stopped.signal() }
        (r?.captures.first as? MicCapture)?.retryDelay = 0.02
        return r
    }
    func meSeconds(_ r: Recording) -> Double { r.work.sync { Double(r.writers[.me]?.samples ?? 0) / sampleRate } }
    func wait(_ seconds: Double, _ ok: () -> Bool) -> Bool {
        let end = Date().addingTimeInterval(seconds)
        while Date() < end { if ok() { return true }; Thread.sleep(forTimeInterval: 0.02) }
        return ok()
    }

    // 0. A microphone that cannot start (ORCH-3816 G): nothing is recorded and nothing is left behind.
    let recordings = home.appendingPathComponent("recordings")
    func listed(_ u: URL) -> [String] { ((try? FileManager.default.contentsOfDirectory(atPath: u.path)) ?? []).sorted() }
    let keysBefore = listed(home.appendingPathComponent("keys"))
    let dead = FakeMicEngine([FakeMicEngine.device(48000)], feeds: true)
    dead.raise = true
    let failedStart = try? Recording(home: home, keys: keys, app: "Teams", bundles: [], consentAt: Date(), fake: false,
                                     fakeMic: dead) { _ in }
    check(failedStart == nil && listed(recordings).isEmpty && listed(home.appendingPathComponent("keys")) == keysBefore
          && leftOpenRecordings(home: home).isEmpty,
          "a recording that cannot start leaves no folder, no key and nothing marked recording")

    // 1. Another microphone (48 kHz -> 44.1 kHz): the same recording goes on with it.
    let mic1 = FakeMicEngine([FakeMicEngine.device(48000)], feeds: true)
    let end1 = DispatchSemaphore(value: 0)
    var why1: String?
    guard let r1 = record(mic1, end1, { why1 = $0 }) else { print("FAIL a recording on the fake microphone starts"); return 1 }
    check(wait(2) { meSeconds(r1) >= 0.2 }, "the fake microphone is recorded")
    mic1.switchTo(44100)
    let atSwitch = meSeconds(r1)
    check(wait(2) { meSeconds(r1) >= atSwitch + 0.3 } && mic1.taps == 2 && why1 == nil && !r1.isClosing
          && info(r1)["state"] as? String == "recording", "after a switch to another microphone the recording goes on")
    r1.stopAndWait(why: "the call ended")
    let read1 = readRecording(r1.folder, keys: keys)["me"] as? [String: Any] ?? [:]
    check(read1["state"] as? String == "complete" && (read1["hz"] as? Double).map { abs($0 - 440) < 30 } == true
          && info(r1)["state"] as? String == "done", "both microphones are in one complete track")

    // 2. The new microphone never works (0 Hz), or the audio engine raises: the recording ends by itself, cleanly.
    for (raises, what) in [(false, "a microphone that is gone after the switch"), (true, "an exception at the switch")] {
        let mic = FakeMicEngine([FakeMicEngine.device(48000)], feeds: true)
        let end = DispatchSemaphore(value: 0)
        var why: String?
        guard let r = record(mic, end, { why = $0 }) else { failed += 1; print("FAIL \(what): starts"); continue }
        _ = wait(2) { meSeconds(r) >= 0.3 }
        mic.raise = raises
        mic.switchTo(raises ? 44100 : 0)
        let ended = end.wait(timeout: .now() + 3) == .success
        let i = info(r), tracks = readRecording(r.folder, keys: keys)
        let me = tracks["me"] as? [String: Any] ?? [:], others = tracks["others"] as? [String: Any] ?? [:]
        check(ended && why == "the microphone could not be recorded" && i["state"] as? String == "stopped"
              && i["why"] as? String == why && i["ended"] is String, "\(what) ends the recording, it is not left open")
        check(me["state"] as? String == "complete" && others["state"] as? String == "complete"
              && (me["seconds"] as? Double ?? 0) >= 0.3 && i["seconds"] as? Double == me["seconds"] as? Double
              && leftOpenRecordings(home: home).isEmpty, "\(what): the part so far is saved in two ended tracks")
        let before = mic.taps
        mic.raise = false
        mic.switchTo(48000)  // a later change must not start the microphone of an ended recording again
        Thread.sleep(forTimeInterval: 0.2)
        check(mic.taps == before, "\(what): a later change does not start the microphone again")
    }
    return failed
}
