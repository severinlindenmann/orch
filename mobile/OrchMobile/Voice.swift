import AVFoundation
import Foundation
import Observation
import Speech
#if canImport(UIKit)
import UIKit
#endif

/// Voice to text. Tap the mic: record (AAC m4a, 16 kHz mono) with a live level meter; tap again: the file goes to the relay
/// (`POST /v1/phone/transcribe`) and the text lands in `transcript` for the user to edit. If the relay has no transcription
/// (503 transcription_off) or cannot be reached, the Speech framework transcribes the same file on this phone.
/// Modes: `live` real microphone, `scripted` fake recorder (UI tests, mock relay), `file` a given audio file stands in for the mic.
@MainActor @Observable
final class VoiceInput {
    enum Mode: Equatable { case live, scripted, file(URL) }
    typealias Transcribe = @Sendable (Data) async throws -> String
    typealias OnDevice = @Sendable (URL) async throws -> String

    static let barCount = 12
    static let maxSeconds = 120

    private(set) var isRecording = false
    private(set) var isTranscribing = false
    private(set) var transcript = ""
    private(set) var error: String?
    private(set) var levels = [Double](repeating: 0, count: VoiceInput.barCount)   // 0...1, newest last
    private(set) var usedOnDevice = false
    let mode: Mode

    private let transcribe: Transcribe
    private let onDevice: OnDevice
    private var recorder: AVAudioRecorder?
    private var meter: Task<Void, Never>?
    private var job: Task<Void, Never>?
    private var fileURL: URL?
    private var prefix = ""

    init(mode: Mode, transcribe: @escaping Transcribe, onDevice: @escaping OnDevice = VoiceInput.speechOnDevice) {
        self.mode = mode; self.transcribe = transcribe; self.onDevice = onDevice
    }

    /// Relay without transcription or not reachable: use this phone instead.
    nonisolated static func shouldUseOnDevice(_ error: Error) -> Bool {
        switch error as? RelayError {
        case .api(let status, let code, _): return status == 503 && code == "transcription_off"
        case .network: return true
        default: return false
        }
    }

    nonisolated static func message(for error: Error) -> String {
        if case .api(let status, _, _)? = error as? RelayError {
            if status == 429 { return "Too many recordings in a row. Wait a moment and try again." }
            if status == 413 { return "That recording is too long. Keep it under 2 minutes." }
        }
        return "Couldn't transcribe, try again."
    }

    /// Tap the mic: start, tap again: stop and transcribe. `await` returns when recording has started, or when the text is ready.
    func toggle(current: String) async {
        if isRecording { await finish(); return }
        guard !isTranscribing else { return }
        error = nil; usedOnDevice = false
        prefix = current.isEmpty ? "" : current + " "
        transcript = current
        await start()
    }

    /// Leaving the screen: drop the recording and any running upload.
    func stop() {
        let leftover = Self.leftoverAudio(mode: mode, recording: isRecording, file: fileURL)
        job?.cancel(); job = nil
        stopRecorder()
        isTranscribing = false
        if let leftover { try? FileManager.default.removeItem(at: leftover); fileURL = nil }
    }
    /// The recording to delete when a dictation is dropped while it records (ORCH-3698): only this app's own temp file
    /// (`live`), never a file that stands in for the mic. A dictation being written down deletes its file in `finish`.
    nonisolated static func leftoverAudio(mode: Mode, recording: Bool, file: URL?) -> URL? {
        recording && mode == .live ? file : nil
    }

    // MARK: Recording

    private func start() async {
        switch mode {
        case .scripted:
            fileURL = nil
            begin()
        case .file(let url):
            fileURL = url
            begin()
        case .live:
            guard await AVAudioApplication.requestRecordPermission() else {
                error = "Allow the microphone in Settings to dictate."; return
            }
            let url = FileManager.default.temporaryDirectory.appendingPathComponent("orch-voice-\(UUID().uuidString).m4a")
            do {
                let session = AVAudioSession.sharedInstance()
                try session.setCategory(.record, mode: .default, options: [])
                try session.setActive(true)
                let r = try AVAudioRecorder(url: url, settings: [
                    AVFormatIDKey: kAudioFormatMPEG4AAC, AVSampleRateKey: 16000, AVNumberOfChannelsKey: 1,
                    AVEncoderBitRateKey: 24000, AVEncoderAudioQualityKey: AVAudioQuality.medium.rawValue])
                r.isMeteringEnabled = true
                guard r.record() else { throw RelayError.network("record") }
                recorder = r; fileURL = url
                begin()
            } catch {
                self.error = "Could not start the microphone."
                stopRecorder()
            }
        }
    }

    private func begin() {
        isRecording = true
        levels = [Double](repeating: 0, count: Self.barCount)
        meter = Task { [weak self] in
            var ticks = 0
            while !Task.isCancelled {
                try? await Task.sleep(for: .milliseconds(80))
                if Task.isCancelled { return }
                guard let self else { return }
                self.push(self.currentLevel(tick: ticks))
                ticks += 1
                if ticks >= Self.maxSeconds * 12 { await self.finish(); return }
            }
        }
    }

    private func currentLevel(tick: Int) -> Double {
        if let r = recorder {
            r.updateMeters()
            return max(0, min(1, (Double(r.averagePower(forChannel: 0)) + 50) / 50))
        }
        return 0.35 + 0.35 * abs(sin(Double(tick) * 0.7)) + 0.1 * abs(sin(Double(tick) * 2.3))   // fake recorder
    }

    private func push(_ level: Double) { levels.removeFirst(); levels.append(level) }

    private func stopRecorder() {
        meter?.cancel(); meter = nil
        recorder?.stop(); recorder = nil
        isRecording = false
        levels = [Double](repeating: 0, count: Self.barCount)
        if mode == .live { try? AVAudioSession.sharedInstance().setActive(false, options: .notifyOthersOnDeactivation) }
    }

    // MARK: Transcribing

    private func finish() async {
        guard isRecording else { return }
        let file = fileURL
        let isTemp = mode == .live
        stopRecorder()
        isTranscribing = true
        let work = Task { [weak self] in await self?.run(file: file); return }
        job = work
        await work.value
        if isTemp, let file { try? FileManager.default.removeItem(at: file) }
    }

    private func run(file: URL?) async {
        defer { isTranscribing = false }
        let audio = file.flatMap { try? Data(contentsOf: $0) } ?? Data("scripted-audio".utf8)
        do {
            let text = try await transcribe(audio)
            if Task.isCancelled { return }
            transcript = prefix + text
        } catch {
            if Task.isCancelled { return }
            guard Self.shouldUseOnDevice(error), let file else { self.error = Self.message(for: error); return }
            do {
                usedOnDevice = true
                let text = try await onDevice(file)
                if Task.isCancelled { return }
                transcript = prefix + text
            } catch { self.error = Self.message(for: error) }
        }
    }

    /// The Speech framework, on this phone, on the recorded file.
    nonisolated static func speechOnDevice(_ url: URL) async throws -> String {
        let ok = await withCheckedContinuation { (c: CheckedContinuation<Bool, Never>) in
            SFSpeechRecognizer.requestAuthorization { c.resume(returning: $0 == .authorized) }
        }
        guard ok, let recognizer = SFSpeechRecognizer(), recognizer.isAvailable else { throw RelayError.network("speech unavailable") }
        return try await speechOnDevice(url, recognizer: recognizer)
    }

    nonisolated static func speechOnDevice(_ url: URL, recognizer: SFSpeechRecognizer) async throws -> String {
        let req = SFSpeechURLRecognitionRequest(url: url)
        if recognizer.supportsOnDeviceRecognition { req.requiresOnDeviceRecognition = true }
        return try await withCheckedThrowingContinuation { (c: CheckedContinuation<String, Error>) in
            let done = Done()
            recognizer.recognitionTask(with: req) { result, err in
                if let err { if done.once() { c.resume(throwing: err) }; return }
                if let result, result.isFinal, done.once() { c.resume(returning: result.bestTranscription.formattedString) }
            }
        }
    }

    private final class Done: @unchecked Sendable {
        private let lock = NSLock(); private var fired = false
        func once() -> Bool { lock.lock(); defer { lock.unlock() }; if fired { return false }; fired = true; return true }
    }
}

// MARK: Voice memos (v3)

/// One recorded file of a voice memo.
struct VoiceSegment: Equatable, Sendable {
    let url: URL
    let duration: TimeInterval
}

/// Keeps the phone from locking while a voice memo is recorded, written down or sent (ORCH-1823). Counted: the phone may lock
/// again once every holder has let go.
@MainActor
enum KeepAwake {
    private(set) static var holders = 0
    static var isOn: Bool { holders > 0 }
    static var apply: @MainActor (Bool) -> Void = { on in
        #if canImport(UIKit)
        UIApplication.shared.isIdleTimerDisabled = on
        #endif
    }
    static func hold() { holders += 1; if holders == 1 { apply(true) } }
    static func release() { guard holders > 0 else { return }; holders -= 1; if holders == 0 { apply(false) } }
}

/// Records a voice memo: AAC m4a, metering levels for the waveform. One file is one message, up to `maxSegmentSeconds` (12 minutes: the
/// words of a longer one may not fit in a message, 20000 characters); then the file is closed and a new one starts without a gap, so `stop()` returns
/// several segments (each becomes its own message, in order). After `maxTotalSeconds` (30 minutes) it stops by itself and keeps the take.
/// The relay writes down two minutes at a time: `VoiceTranscriber` cuts a longer file into pieces (ORCH-7056).
/// A lock or interruption never loses the take (ORCH-1823): the phone stays awake while recording, the app keeps recording with the
/// screen locked (background audio), and a call or Siri closes the current segment and a new one starts when it ends.
@MainActor @Observable
final class VoiceRecorder {
    enum Mode: Equatable { case live, scripted }
    static let barCount = 12
    static let defaultMaxSegmentSeconds: TimeInterval = 720
    static let defaultMaxTotalSeconds: TimeInterval = 1800

    private(set) var isRecording = false
    private(set) var levels = [Double](repeating: 0, count: VoiceRecorder.barCount)    // 0...1, newest last
    /// Seconds recorded in the current segment.
    private(set) var elapsed: TimeInterval = 0
    /// Segments already closed by the cap (the one being recorded is not in the list).
    private(set) var finished: [VoiceSegment] = []
    private(set) var error: String?
    /// A call, Siri or another app took the microphone: what was recorded is kept, recording continues when it ends.
    private(set) var isPaused = false
    let mode: Mode
    let maxSegmentSeconds: TimeInterval
    let maxTotalSeconds: TimeInterval
    private let directory: URL
    private var recorder: AVAudioRecorder?
    private var currentURL: URL?
    private var segmentStart = Date()
    private var meter: Task<Void, Never>?
    private var interruptions: NSObjectProtocol?
    private var awake = false

    init(mode: Mode, maxSegmentSeconds: TimeInterval = VoiceRecorder.defaultMaxSegmentSeconds,
         maxTotalSeconds: TimeInterval = VoiceRecorder.defaultMaxTotalSeconds, directory: URL = FileManager.default.temporaryDirectory) {
        self.mode = mode; self.maxSegmentSeconds = maxSegmentSeconds; self.maxTotalSeconds = maxTotalSeconds; self.directory = directory
    }

    /// Starts recording. Throws when the microphone is not allowed or cannot start.
    func start() async throws {
        guard !isRecording else { return }
        error = nil; finished = []; elapsed = 0; isPaused = false
        if mode == .live {
            guard await AVAudioApplication.requestRecordPermission() else { error = "Allow the microphone in Settings to record."; throw RelayError.network("mic") }
            do { try AudioSession.recording() } catch { self.error = "Could not start the microphone."; throw error }
        }
        try beginSegment()
        isRecording = true
        if !awake { awake = true; KeepAwake.hold() }
        if mode == .live { watchInterruptions() }
        meter = Task { [weak self] in
            while !Task.isCancelled {
                try? await Task.sleep(for: .milliseconds(80))
                guard let self, !Task.isCancelled else { return }
                self.tick()
            }
        }
    }

    /// Stops and returns every segment in order (the last one included). Safe when nothing is recording.
    @discardableResult
    func stop() -> [VoiceSegment] {
        guard isRecording else { return finished }
        endSegment()
        halt()
        if mode == .live { AudioSession.playback() }
        return finished
    }

    /// An audio interruption from the system. Began: the current segment is closed and kept. Ended: a new segment starts when iOS
    /// says recording may resume; otherwise it starts when the app is open again (`resume()`).
    func handleInterruption(began: Bool, shouldResume: Bool) {
        if began { pause() } else if shouldResume { resume() }
    }

    /// The app is open again: a recording that iOS stopped without telling, or one still paused, continues in a new segment.
    func resume() {
        guard isRecording else { return }
        if !isPaused, mode == .live, let r = recorder, !r.isRecording { pause() }
        guard isPaused else { return }
        do {
            if mode == .live { try AudioSession.recording() }
            try beginSegment()
            isPaused = false
        } catch { fail() }
    }

    private func pause() {
        guard isRecording, !isPaused else { return }
        endSegment()
        isPaused = true; elapsed = 0
        levels = [Double](repeating: 0, count: Self.barCount)
    }

    /// The microphone could not go on: what was recorded stays in `finished` for Done.
    private func fail() {
        error = "The recording stopped. Tap Done to keep what you have."
        halt()
    }

    private func halt() {
        meter?.cancel(); meter = nil
        if let interruptions { NotificationCenter.default.removeObserver(interruptions) }
        interruptions = nil
        isRecording = false; isPaused = false; elapsed = 0
        levels = [Double](repeating: 0, count: Self.barCount)
        if awake { awake = false; KeepAwake.release() }
    }

    private func watchInterruptions() {
        guard interruptions == nil else { return }
        interruptions = NotificationCenter.default.addObserver(forName: AVAudioSession.interruptionNotification, object: AVAudioSession.sharedInstance(), queue: .main) { [weak self] note in
            let info = note.userInfo ?? [:]
            let began = (info[AVAudioSessionInterruptionTypeKey] as? UInt).flatMap(AVAudioSession.InterruptionType.init) == .began
            let resume = (info[AVAudioSessionInterruptionOptionKey] as? UInt).map { AVAudioSession.InterruptionOptions(rawValue: $0).contains(.shouldResume) } ?? false
            MainActor.assumeIsolated { self?.handleInterruption(began: began, shouldResume: resume) }
        }
    }

    /// Drops everything recorded so far (files deleted).
    func cancel() {
        let segs = stop()
        for s in segs { try? FileManager.default.removeItem(at: s.url) }
        finished = []
    }

    private func beginSegment() throws {
        let url = directory.appendingPathComponent("orch-voice-\(UUID().uuidString).m4a")
        switch mode {
        case .scripted:
            try Data("scripted-audio".utf8).write(to: url)
        case .live:
            let r = try AVAudioRecorder(url: url, settings: [AVFormatIDKey: kAudioFormatMPEG4AAC, AVSampleRateKey: 16000, AVNumberOfChannelsKey: 1,
                                                             AVEncoderBitRateKey: 32000, AVEncoderAudioQualityKey: AVAudioQuality.medium.rawValue])
            r.isMeteringEnabled = true
            guard r.record() else { throw RelayError.network("record") }
            recorder = r
        }
        currentURL = url; segmentStart = Date(); elapsed = 0
    }

    private func endSegment() {
        guard let url = currentURL else { return }
        let seconds = recorder?.currentTime ?? Date().timeIntervalSince(segmentStart)
        recorder?.stop(); recorder = nil
        finished.append(VoiceSegment(url: url, duration: seconds)); currentURL = nil
    }

    private func tick() {
        guard !isPaused else { return }
        elapsed = recorder?.currentTime ?? Date().timeIntervalSince(segmentStart)
        var level = 0.35 + 0.35 * abs(sin(elapsed * 9)) + 0.1 * abs(sin(elapsed * 28))      // scripted
        if let r = recorder { r.updateMeters(); level = max(0, min(1, (Double(r.averagePower(forChannel: 0)) + 50) / 50)) }
        levels.removeFirst(); levels.append(level)
        if finished.reduce(elapsed, { $0 + $1.duration }) >= maxTotalSeconds {
            endSegment(); halt()
            error = "The recording stopped after 30 minutes. Tap Done to keep it."
            return
        }
        if elapsed >= maxSegmentSeconds {                  // the cap: close this file, start the next one
            endSegment()
            do { try beginSegment() } catch { fail() }
        }
    }
}

/// The result of turning a voice memo into text.
struct VoiceTranscription: Equatable, Sendable {
    var text: String
    var lang: String
    var langSource: VoiceMemo.LangSource
    var usedOnDevice: Bool
    /// Nothing could be transcribed (the memo is still sent, with an empty transcript).
    var failed: Bool
    /// Some pieces of a long memo could not be written down (marked in the text).
    var missing = false
}

/// A long recording in pieces of under two minutes, what the relay writes down at a time (relay-api.md, `/v1/phone/transcribe`).
enum VoicePieces {
    static let maxSeconds: Double = 110
    /// The cut is at the quietest moment of the last seconds of a piece, so it rarely falls into a word.
    static let quietWindow: Double = 20
    static let gap = "[part missing]"

    /// The pieces in order, as m4a files in `dir`; the file itself when it is short enough.
    static func split(_ url: URL, into dir: URL) throws -> [URL] {
        let source = try AVAudioFile(forReading: url)
        let rate = source.processingFormat.sampleRate, most = AVAudioFramePosition(maxSeconds * rate)
        guard source.length > most else { return [url] }
        try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
        var out: [URL] = [], start: AVAudioFramePosition = 0
        while start < source.length {
            var end = source.length
            if end - start > most { end = try quietest(source, from: start + most - AVAudioFramePosition(quietWindow * rate), to: start + most) }
            let piece = dir.appendingPathComponent("piece-\(out.count).m4a")
            try copy(source, from: start, to: end, into: piece)
            out.append(piece); start = end
        }
        return out
    }

    /// The middle of the quietest 0.3 seconds between two places.
    private static func quietest(_ file: AVAudioFile, from: AVAudioFramePosition, to: AVAudioFramePosition) throws -> AVAudioFramePosition {
        let block = Int(0.3 * file.processingFormat.sampleRate), total = AVAudioFrameCount(to - from)
        guard let buffer = AVAudioPCMBuffer(pcmFormat: file.processingFormat, frameCapacity: total) else { return to }
        file.framePosition = from
        try file.read(into: buffer, frameCount: total)
        guard let samples = buffer.floatChannelData?[0] else { return to }
        var best = Float.infinity, at = to, i = 0
        while i + block <= Int(buffer.frameLength) {
            var sum: Float = 0
            for j in i..<(i + block) { sum += samples[j] * samples[j] }
            if sum < best { best = sum; at = from + AVAudioFramePosition(i + block / 2) }
            i += block / 2
        }
        return at
    }

    /// The file is closed (and so complete) when this returns.
    private static func copy(_ source: AVAudioFile, from: AVAudioFramePosition, to: AVAudioFramePosition, into url: URL) throws {
        let format = source.processingFormat
        let out = try AVAudioFile(forWriting: url, settings: [AVFormatIDKey: kAudioFormatMPEG4AAC, AVSampleRateKey: format.sampleRate,
                                                              AVNumberOfChannelsKey: format.channelCount, AVEncoderBitRateKey: 32000 * Int(format.channelCount)])
        source.framePosition = from
        while source.framePosition < to {
            let count = AVAudioFrameCount(min(to - source.framePosition, AVAudioFramePosition(10 * format.sampleRate)))
            guard let buffer = AVAudioPCMBuffer(pcmFormat: format, frameCapacity: count) else { throw RelayError.network("audio") }
            try source.read(into: buffer, frameCount: count)
            guard buffer.frameLength > 0 else { return }
            try out.write(from: buffer)
        }
    }

    static func join(_ parts: [VoiceTranscription]) -> VoiceTranscription {
        let spoke = parts.first { !$0.failed && !$0.text.isEmpty } ?? parts.first { !$0.failed } ?? parts[0]
        let failed = parts.allSatisfy(\.failed)
        let text = failed ? "" : parts.map { $0.failed ? gap : $0.text.trimmingCharacters(in: .whitespacesAndNewlines) }.filter { !$0.isEmpty }.joined(separator: " ")
        return VoiceTranscription(text: text, lang: spoke.lang, langSource: spoke.langSource, usedOnDevice: parts.contains(where: \.usedOnDevice), failed: failed,
                                  missing: parts.contains(where: \.failed))
    }
}

/// Relay transcription first (`swiss_german` -> `de-CH`; a corrected language wins), the phone's own speech recognition when the relay
/// has none or cannot be reached.
struct VoiceTranscriber: Sendable {
    typealias Relay = @Sendable (Data, String?) async throws -> Transcript
    typealias OnDevice = @Sendable (URL, String) async throws -> String
    let relay: Relay
    let onDevice: OnDevice
    var deviceLanguage: String = Locale.current.language.languageCode?.identifier ?? "en"
    /// Before the second try of a piece that could not be written down.
    var retryPause: Duration = .seconds(3)

    init(relay: @escaping Relay, onDevice: @escaping OnDevice = OnDeviceSpeech.transcribe, deviceLanguage: String? = nil) {
        self.relay = relay; self.onDevice = onDevice
        if let deviceLanguage { self.deviceLanguage = deviceLanguage }
    }

    /// A long recording goes in pieces the relay takes (ORCH-7056), in order; each gets a second try, and a piece that still could
    /// not be written down is marked where it is instead of the whole memo arriving without words.
    func transcribe(file: URL, swissGerman: Bool, corrected: String? = nil) async -> VoiceTranscription {
        let dir = FileManager.default.temporaryDirectory.appendingPathComponent("orch-pieces-\(UUID().uuidString)", isDirectory: true)
        defer { try? FileManager.default.removeItem(at: dir) }
        let pieces = (try? VoicePieces.split(file, into: dir)) ?? [file]
        guard pieces.count > 1 else { return await one(file, swissGerman: swissGerman, corrected: corrected) }
        var parts: [VoiceTranscription] = []
        for piece in pieces where !Task.isCancelled {
            var t = await one(piece, swissGerman: swissGerman, corrected: corrected)
            if t.failed {
                try? await Task.sleep(for: retryPause)
                t = await one(piece, swissGerman: swissGerman, corrected: corrected)
            }
            parts.append(t)
        }
        // stopped on the way: never the first half as if it were all
        guard !Task.isCancelled, parts.count == pieces.count else { return VoiceTranscription(text: "", lang: corrected ?? deviceLanguage, langSource: .detected, usedOnDevice: false, failed: true) }
        return VoicePieces.join(parts)
    }

    private func one(_ file: URL, swissGerman: Bool, corrected: String?) async -> VoiceTranscription {
        let requested: String? = corrected ?? (swissGerman ? "de-CH" : nil)
        let source: VoiceMemo.LangSource = corrected != nil ? .corrected : (swissGerman ? .setting : .detected)
        do {
            let audio = try Data(contentsOf: file)
            let r = try await relay(audio, requested)
            return VoiceTranscription(text: r.text, lang: requested ?? r.language ?? deviceLanguage, langSource: source, usedOnDevice: false, failed: false)
        } catch where VoiceInput.shouldUseOnDevice(error) {
            let lang = requested ?? deviceLanguage
            do {
                let text = try await onDevice(file, lang)
                return VoiceTranscription(text: text, lang: lang, langSource: source, usedOnDevice: true, failed: false)
            } catch { return VoiceTranscription(text: "", lang: lang, langSource: source, usedOnDevice: true, failed: true) }
        } catch { return VoiceTranscription(text: "", lang: requested ?? deviceLanguage, langSource: source, usedOnDevice: false, failed: true) }
    }
}

/// On-device speech recognition: SpeechAnalyzer (iOS 26+) where the language is available, else SFSpeechRecognizer.
enum OnDeviceSpeech {
    static func transcribe(_ url: URL, language: String) async throws -> String {
        if #available(iOS 26.0, *), let text = try? await analyzer(url, language: language), !text.isEmpty { return text }
        return try await legacy(url, language: language)
    }

    @available(iOS 26.0, *)
    private static func analyzer(_ url: URL, language: String) async throws -> String {
        guard SpeechTranscriber.isAvailable, let locale = await SpeechTranscriber.supportedLocale(equivalentTo: Locale(identifier: language)) else {
            throw RelayError.network("speech unavailable")
        }
        let transcriber = SpeechTranscriber(locale: locale, preset: .transcription)
        if let request = try await AssetInventory.assetInstallationRequest(supporting: [transcriber]) { try await request.downloadAndInstall() }
        let analyzer = SpeechAnalyzer(modules: [transcriber])
        let collect = Task { () -> String in
            var s = ""
            for try await r in transcriber.results { s += String(r.text.characters) }
            return s
        }
        let file = try AVAudioFile(forReading: url)
        if let last = try await analyzer.analyzeSequence(from: file) { try await analyzer.finalizeAndFinish(through: last) } else { await analyzer.cancelAndFinishNow() }
        return try await collect.value.trimmingCharacters(in: .whitespacesAndNewlines)
    }

    private static func legacy(_ url: URL, language: String) async throws -> String {
        let ok = await withCheckedContinuation { (c: CheckedContinuation<Bool, Never>) in
            SFSpeechRecognizer.requestAuthorization { c.resume(returning: $0 == .authorized) }
        }
        guard ok, let recognizer = SFSpeechRecognizer(locale: Locale(identifier: language)) ?? SFSpeechRecognizer(), recognizer.isAvailable else { throw RelayError.network("speech unavailable") }
        return try await VoiceInput.speechOnDevice(url, recognizer: recognizer)
    }
}


/// Length of a recorded or downloaded audio file; nil when it cannot be read or is empty (never 0).
enum AudioLength {
    static func seconds(of url: URL) async -> Double? {
        guard let d = try? await AVURLAsset(url: url).load(.duration).seconds, d.isFinite, d > 0 else { return nil }
        return d
    }
    static func seconds(of data: Data) async -> Double? {
        if let p = try? AVAudioPlayer(data: data), p.duration > 0 { return p.duration }
        let tmp = FileManager.default.temporaryDirectory.appendingPathComponent("len-\(UUID().uuidString).m4a")
        guard (try? data.write(to: tmp)) != nil else { return nil }
        defer { try? FileManager.default.removeItem(at: tmp) }
        return await seconds(of: tmp)
    }
}
