import AVFoundation
import Foundation

/// "Record a voice note" in the share sheet (look M): a short m4a recorded next to the shared files, sent as a voice
/// file with them. Where iOS gives a share extension no microphone, the sheet says so and the person types a line.
@MainActor @Observable
final class ShareVoice {
    enum Phase: Equatable { case idle, recording, recorded, unavailable }
    private(set) var phase: Phase = .idle
    private(set) var seconds = 0
    private(set) var url: URL?
    @ObservationIgnored private var recorder: AVAudioRecorder?
    @ObservationIgnored private var ticker: Task<Void, Never>?
    static let maxSeconds = 1800

    func start(in dir: URL) async {
        guard phase != .recording else { return }
        guard await AVAudioApplication.requestRecordPermission() else { phase = .unavailable; return }
        do {
            let session = AVAudioSession.sharedInstance()
            try session.setCategory(.record, mode: .default)
            try session.setActive(true)
            let file = dir.appendingPathComponent("Voice note.m4a")
            try? FileManager.default.removeItem(at: file)
            let r = try AVAudioRecorder(url: file, settings: [AVFormatIDKey: kAudioFormatMPEG4AAC, AVSampleRateKey: 16_000,
                                                              AVNumberOfChannelsKey: 1, AVEncoderBitRateKey: 32_000, AVEncoderAudioQualityKey: AVAudioQuality.medium.rawValue])
            guard r.record(forDuration: TimeInterval(Self.maxSeconds)) else { phase = .unavailable; return }
            recorder = r; url = file; seconds = 0; phase = .recording
            ticker = Task { [weak self] in
                while !Task.isCancelled {
                    try? await Task.sleep(for: .seconds(1))
                    guard let self, self.phase == .recording else { return }
                    self.seconds = Int(self.recorder?.currentTime ?? 0)
                    if self.recorder?.isRecording == false { self.stop() }
                }
            }
        } catch {
            phase = .unavailable
        }
    }

    func stop() {
        guard phase == .recording else { return }
        seconds = max(1, seconds, Int((recorder?.currentTime ?? 0).rounded()))
        recorder?.stop(); recorder = nil; ticker?.cancel(); ticker = nil
        try? AVAudioSession.sharedInstance().setActive(false, options: .notifyOthersOnDeactivation)
        phase = (url.map { FileManager.default.fileExists(atPath: $0.path) } ?? false) ? .recorded : .idle
    }

    func discard() {
        stop()
        if let url { try? FileManager.default.removeItem(at: url) }
        url = nil; seconds = 0; phase = .idle
    }
}
