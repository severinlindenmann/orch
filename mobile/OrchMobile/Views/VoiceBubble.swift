import SwiftUI
import UIKit
import AVFoundation
import MediaPlayer
import Observation

struct Waveform: View {
    var levels: [Double]
    var progress: Double? = nil
    var tint: Color = Theme.borderStrong
    /// While playing the fill glides from one reading of the clock to the next; else it is where it is.
    var playing = false
    @Environment(\.accessibilityReduceMotion) private var reduceMotion

    init(levels: [Double], progress: Double? = nil, tint: Color = Theme.borderStrong) {
        self.levels = levels; self.progress = progress; self.tint = tint
    }

    init(seed: String, progress: Double? = nil, tint: Color = Theme.borderStrong, playing: Bool = false) {
        self.playing = playing
        var state = seed.utf8.reduce(UInt64(5381)) { ($0 &* 33) &+ UInt64($1) }
        self.levels = (0..<28).map { _ in
            state = state &* 6364136223846793005 &+ 1442695040888963407
            return 0.15 + Double((state >> 32) % 86) / 100
        }
        self.progress = progress; self.tint = tint
    }

    var body: some View {
        GeometryReader { proxy in
            bars(tint, in: proxy.size)
                .overlay(alignment: .leading) {
                    bars(Theme.brand, in: proxy.size).mask(alignment: .leading) {
                        Rectangle().frame(width: proxy.size.width * min(1, max(0, progress ?? 0)))
                            .animation(playing && !reduceMotion ? .linear(duration: 0.1) : nil, value: progress)
                    }
                }
        }.frame(height: 32).accessibilityHidden(true)
    }
    private func bars(_ color: Color, in size: CGSize) -> some View {
        HStack(spacing: max(1, (size.width - 84) / 27)) {
            ForEach(0..<28, id: \.self) { index in
                let level = levels.isEmpty ? 0.2 : levels[min(levels.count - 1, index * levels.count / 28)]
                RoundedRectangle(cornerRadius: Theme.Radius.s, style: .continuous).fill(color)
                    .frame(width: min(3, size.width / 55), height: max(4, 28 * min(1, max(0, level))))
            }
        }.frame(width: size.width, height: size.height)
    }
}

/// ORCH-4236: a waveform inside the chat scrolls like the rest of the chat. It scrubs only once a drag clearly goes
/// sideways; a swipe up or down that starts on it scrolls the chat and leaves the position alone. A tap still jumps there.
enum ScrubRules {
    /// Decided once, on the drag's first move: sideways scrubs, anything steeper belongs to the scroll.
    static func scrubs(_ translation: CGSize) -> Bool { abs(translation.width) > abs(translation.height) * 1.2 }
    /// Where on the memo a finger at `x` points, 0...1.
    static func fraction(x: CGFloat, width: CGFloat) -> Double { min(1, max(0, Double(x / max(1, width)))) }
}

private struct WaveformScrub: ViewModifier {
    let width: CGFloat
    let seek: (Double) -> Void

    func body(content: Content) -> some View {
        content.contentShape(Rectangle())
            .onTapGesture(coordinateSpace: .local) { point in seek(ScrubRules.fraction(x: point.x, width: width)) }
            // A UIKit pan, not a SwiftUI DragGesture: since iOS 18 any DragGesture inside a ScrollView (simultaneous too)
            // keeps the scroll from starting. This pan refuses to start on a vertical move, so the scroll gets it.
            .gesture(SidewaysPan(width: width, seek: seek))
    }
}

/// The pan behind `waveformScrub`: begins only when the finger's first move goes sideways (`ScrubRules.scrubs`).
private struct SidewaysPan: UIGestureRecognizerRepresentable {
    let width: CGFloat
    let seek: (Double) -> Void

    func makeCoordinator(converter: CoordinateSpaceConverter) -> Coordinator { Coordinator() }
    func makeUIGestureRecognizer(context: Context) -> UIPanGestureRecognizer {
        let pan = UIPanGestureRecognizer()
        pan.delegate = context.coordinator
        return pan
    }
    func handleUIGestureRecognizerAction(_ recognizer: UIPanGestureRecognizer, context: Context) {
        guard recognizer.state == .began || recognizer.state == .changed else { return }
        seek(ScrubRules.fraction(x: context.converter.localLocation.x, width: width))
    }

    @MainActor final class Coordinator: NSObject, UIGestureRecognizerDelegate {
        func gestureRecognizerShouldBegin(_ gestureRecognizer: UIGestureRecognizer) -> Bool {
            guard let pan = gestureRecognizer as? UIPanGestureRecognizer else { return true }
            let moved = pan.translation(in: pan.view)
            return ScrubRules.scrubs(CGSize(width: moved.x, height: moved.y))
        }
        /// The chat's scroll waits until this pan has said no (it says so on the first move), so a sideways scrub is
        /// never taken by the scroll and a vertical swipe still scrolls at once.
        func gestureRecognizer(_ gestureRecognizer: UIGestureRecognizer,
                               shouldBeRequiredToFailBy otherGestureRecognizer: UIGestureRecognizer) -> Bool {
            otherGestureRecognizer.view is UIScrollView
        }
    }
}

extension View {
    func waveformScrub(width: CGFloat, seek: @escaping (Double) -> Void) -> some View {
        modifier(WaveformScrub(width: width, seek: seek))
    }
}

@MainActor @Observable final class NotePlayer {
    static weak var current: NotePlayer?
    private(set) var isPlaying = false
    private(set) var progress: Double = 0
    private(set) var rate: Double = 1
    private(set) var duration: Double = 0
    private(set) var isAvailable = false
    @ObservationIgnored private var audio: AVAudioPlayer?
    @ObservationIgnored private var loop: Task<Void, Never>?

    init(data: Data? = nil) { if let data { load(data) } }

    func load(_ data: Data) {
        stop()
        audio = try? AVAudioPlayer(data: data)
        audio?.enableRate = true
        audio?.prepareToPlay()
        duration = audio?.duration ?? 0
        isAvailable = audio != nil
        if duration <= 0 { Task { [weak self] in if let d = await AudioLength.seconds(of: data) { self?.duration = d } } }
    }

    func play(model: AppModel) {
        guard let audio else { return }
        Self.current?.pause()
        if Self.current !== self { Self.current?.stop() }
        Self.current = self
        model.speech.stop()
        AudioSession.playback()
        if progress >= 1 { audio.currentTime = 0; progress = 0 }
        audio.rate = Float(rate)
        isPlaying = audio.play()
        guard isPlaying else { return }
        loop?.cancel()
        loop = Task { [weak self] in
            while !Task.isCancelled {
                try? await Task.sleep(for: .milliseconds(100))
                guard !Task.isCancelled, let self, let audio = self.audio else { return }
                self.progress = audio.duration > 0 ? min(1, audio.currentTime / audio.duration) : 0
                if !audio.isPlaying {
                    self.progress = 1; self.isPlaying = false
                    if Self.current === self { Self.current = nil }
                    return
                }
            }
        }
    }

    func pause() { audio?.pause(); isPlaying = false; loop?.cancel(); loop = nil }
    func stop() {
        pause(); audio?.stop(); audio?.currentTime = 0; progress = 0
        if Self.current === self { Self.current = nil }
    }
    func cycleRate() { rate = rate == 1 ? 1.5 : (rate == 1.5 ? 2 : 1); audio?.rate = Float(rate) }
    func seek(to fraction: Double) {
        guard let audio, fraction.isFinite else { return }
        progress = min(1, max(0, fraction)); audio.currentTime = progress * audio.duration
    }
}

/// Outcome of loading a sent note: only a real failure shows "Audio not available"; a note still uploading (no blob yet) waits.
enum VoiceLoadResult: Equatable {
    case noSource, loaded, failed
    static func from(blobId: String?, data: Data?, loaded: Bool) -> VoiceLoadResult {
        guard let blobId, !blobId.isEmpty else { return .noSource }
        return data != nil && loaded ? .loaded : .failed
    }
}

func voiceRateText(_ rate: Double) -> String { rate == 1.5 ? "1.5x" : "\(Int(rate))x" }
/// Nothing is shown until the length is known (never "00:00" for a real note).
func voiceDurationLabel(_ duration: Double) -> String? { duration > 0 ? clockText(duration) : nil }
/// The full length when stopped; the time left (counting down) once playback has started.
func voiceTimeLabel(duration: Double, progress: Double, started: Bool) -> String? {
    guard duration > 0 else { return nil }
    guard started, progress > 0, progress < 1 else { return clockText(duration) }
    return clockText(max(0, duration * (1 - progress)).rounded(.up))
}

/// What one voice bubble's play button shows and says. The label names the next action and matches the symbol
/// (play or pause); the value only names the state and never changes while playing, so VoiceOver does not repeat it.
enum VoicePlayState: Equatable {
    case ready, loading, playing, paused, finished, failed

    static func own(loadFailed: Bool, isAvailable: Bool, isPlaying: Bool, progress: Double) -> VoicePlayState {
        if loadFailed { return .failed }
        if !isAvailable { return .loading }
        if isPlaying { return .playing }
        if progress >= 1 { return .finished }
        return progress > 0 ? .paused : .ready
    }

    /// Another message playing leaves this one `ready` (or `finished` once listened): only the playing message offers Pause.
    static func agent(_ speech: SpeechPlayer.State, id: String, listened: Bool) -> VoicePlayState {
        switch speech {
        case .loading(id): return .loading
        case .playing(id): return .playing
        case .paused(id): return .paused
        default: return listened ? .finished : .ready
        }
    }

    var symbol: String {
        switch self {
        case .playing: "pause.fill"
        case .failed: "arrow.clockwise"
        default: "play.fill"
        }
    }

    func label(duration: Double) -> String {
        let length = voiceDurationLabel(duration).map { ", \($0)" } ?? ""
        switch self {
        case .failed: return "Audio not available, try again"
        case .playing: return "Pause voice message" + length
        default: return "Play voice message" + length
        }
    }

    var value: String {
        switch self {
        case .ready, .failed: ""
        case .loading: "Loading"
        case .playing: "Playing"
        case .paused: "Paused"
        case .finished: "Listened"
        }
    }
}

struct OwnVoiceBubble: View, Equatable {
    let item: ConvItem
    let conversationLanguage: String
    let onRetry: () -> Void
    let onDiscard: () -> Void
    var onReply: (() -> Void)? = nil
    var waitNote: String? = nil
    var readOnly = false
    /// The day the time stamp is written for, as in `MessageBubble`.
    var day = Date.distantPast
    @Environment(AppModel.self) private var model
    @Environment(\.underDayHeading) private var underDayHeading
    @State private var player = NotePlayer()
    @State private var loadFailed = false
    @State private var reload = 0

    /// The closures do the same for the same message, so they are left out (ORCH-4238).
    nonisolated static func == (a: OwnVoiceBubble, b: OwnVoiceBubble) -> Bool {
        a.item == b.item && a.conversationLanguage == b.conversationLanguage && a.waitNote == b.waitNote
            && a.readOnly == b.readOnly && a.day == b.day
    }

    private var duration: Double {
        item.attachments.first(where: { $0.kind == .voice })?.duration
            ?? item.queuedFiles.first(where: { $0.kind == .voice })?.duration ?? player.duration
    }
    private var playState: VoicePlayState {
        .own(loadFailed: loadFailed, isAvailable: player.isAvailable, isPlaying: player.isPlaying, progress: player.progress)
    }

    var body: some View {
        let _ = PerfCount.add(.bubbleBody)
        return VStack(alignment: .leading, spacing: 6) {
            HStack(spacing: 8) {
                Button {
                    if loadFailed { reload += 1 }
                    else if player.isPlaying { player.pause() } else { player.play(model: model) }
                } label: {
                    Image(systemName: playState.symbol)
                        .themeFont(16).dynamicTypeSize(...DynamicTypeSize.xxxLarge).frame(width: 44, height: 44)
                        .foregroundStyle(Theme.onBrand).background(Theme.brand, in: Circle())
                        .opacity(playState == .loading ? 0.45 : 1)   // still loading: looks waiting, not tappable
                }.disabled(playState == .loading)
                    .accessibilityIdentifier("voice-play")
                    .accessibilityLabel(playState.label(duration: duration))
                    .accessibilityValue(playState.value)
                scrubber
                Button { player.cycleRate() } label: {
                    Text(voiceRateText(player.rate)).themeFont(13)
                        .frame(width: 44, height: 44).background(Theme.surface3, in: RoundedRectangle(cornerRadius: Theme.Radius.m, style: .continuous))
                }.accessibilityIdentifier("voice-speed").accessibilityLabel("Playback speed")
                    .accessibilityValue(voiceRateText(player.rate))
            }
            HStack(spacing: 5) {
                if loadFailed { Text("Audio not available").foregroundStyle(Theme.muted) }
                else if let t = voiceTimeLabel(duration: duration, progress: player.progress, started: player.isPlaying || player.progress > 0) {
                    Text(t).monospacedDigit().foregroundStyle(Theme.muted).accessibilityIdentifier("voice-time")
                }
                Circle().fill(Theme.brand).frame(width: 10, height: 10).accessibilityHidden(true)
                Text("Voice memo").foregroundStyle(Theme.brand)
            }.themeFont(13).padding(.leading, 52)
            if item.writingDown {
                Text("Writing it down…").themeFont(15).foregroundStyle(Theme.muted).accessibilityIdentifier("voice-writing")
            } else {
                Text(item.voice?.transcript ?? item.text).themeFont(17).textSelection(.enabled)
                    .accessibilityIdentifier("voice-transcript")
            }
            ViewThatFits(in: .horizontal) {
                HStack(alignment: .bottom, spacing: 5) { language; receipt }
                VStack(alignment: .trailing, spacing: 4) { language; receipt }
            }
        }.foregroundStyle(Theme.text).buttonStyle(PressStyle())
            .padding(.vertical, 11).padding(.horizontal, 13)
            .background(Theme.brand.opacity(0.14), in: RoundedRectangle(cornerRadius: Theme.Radius.l, style: .continuous))
            .overlay(RoundedRectangle(cornerRadius: Theme.Radius.l, style: .continuous).stroke(Theme.brand.opacity(0.3)))
            .containerRelativeFrame(.horizontal) { width, _ in width * 0.8 }
            .frame(maxWidth: .infinity, alignment: .trailing)
            .task(id: "\(item.voice?.blobId ?? "")#\(reload)") {
                loadFailed = false
                let result = await loadAudio()
                if !Task.isCancelled { loadFailed = result == .failed }
            }
            .onDisappear { player.stop() }
            .accessibilityAction(named: "Reply") { onReply?() }
            .accessibilityActions {
                if case .failed? = item.receipt { Button("Try again") { onRetry() }; Button("Discard") { onDiscard() } }
            }
    }

    @ViewBuilder private var language: some View {
        if let voice = item.voice, let label = LanguageLabel.label(memo: voice.lang, conversation: conversationLanguage) {
            Text(label).themeFont(13).foregroundStyle(Theme.muted)
        }
    }
    private var receipt: some View {
        ReceiptView(receipt: item.receipt ?? .sent, time: ChatBuilder.bubbleTime(item.at, underDayHeading: underDayHeading), note: waitNote, onRetry: onRetry, onDiscard: onDiscard, word: item.receiptWord)
    }
    private var scrubber: some View {
        GeometryReader { proxy in
            Waveform(seed: item.id, progress: player.progress, playing: player.isPlaying).frame(height: 44)
                .waveformScrub(width: proxy.size.width) { player.seek(to: $0) }
        }.frame(height: 44).accessibilityElement(children: .ignore)
            .accessibilityLabel("Voice message position").accessibilityValue("\(Int(player.progress * 100)) percent")
            .accessibilityIdentifier("voice-seek")
            .accessibilityAdjustableAction { direction in
                player.seek(to: player.progress + (direction == .increment ? 0.1 : -0.1))
            }.allowsHitTesting(player.isAvailable)
    }
    private func loadAudio() async -> VoiceLoadResult {
        if let queued = model.outbox.item(clientId: item.clientId ?? ""),
           let file = queued.voice?.file ?? item.queuedFiles.first(where: { $0.kind == .voice }),
           let data = try? Data(contentsOf: model.outbox.fileURL(queued, file)) {
            player.load(data); return .from(blobId: "local", data: data, loaded: player.isAvailable)
        }
        let blob = item.voice?.blobId ?? item.attachments.first(where: { $0.kind == .voice })?.blobId
        var data: Data?
        if let blob, !blob.isEmpty { data = await model.blob(blob) }
        if Task.isCancelled { return .noSource }
        if let data { player.load(data) }
        return .from(blobId: blob, data: data, loaded: player.isAvailable)
    }
}

struct AgentMemoBubble: View, Equatable {
    let item: ConvItem
    let conversationId: ConversationID
    let workspaceName: String
    var onReply: (() -> Void)? = nil
    var readOnly = false
    var day = Date.distantPast
    /// Whether it can be answered follows from `readOnly` and the item, so the closure is left out (ORCH-4238).
    nonisolated static func == (a: AgentMemoBubble, b: AgentMemoBubble) -> Bool {
        a.item == b.item && a.conversationId == b.conversationId && a.workspaceName == b.workspaceName
            && a.day == b.day && a.readOnly == b.readOnly
    }
    @Environment(AppModel.self) private var model
    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    @Environment(\.dynamicTypeSize) private var typeSize
    @Environment(\.underDayHeading) private var underDayHeading
    @State private var showText = false
    @State private var timingDate = Date()
    @State private var elapsed: Double = 0
    @State private var duration: Double = 0
    private var current: Bool { model.speech.current?.messageId == item.id }
    private var playing: Bool { model.speech.state == .playing(item.id) }
    private var listened: Bool { model.speech.isListened(item.id) }
    private var failed: Bool { model.speech.failedId == item.id }
    private var playState: VoicePlayState { failed ? .failed : .agent(model.speech.state, id: item.id, listened: listened) }

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            VStack(alignment: .leading, spacing: 8) {
                HStack(spacing: 8) {
                    Button(action: toggle) {
                        Group {
                            if model.speech.state == .loading(item.id) { ProgressView().tint(Theme.onBrand) }
                            else { Image(systemName: playState.symbol) }
                        }.themeFont(16).dynamicTypeSize(...DynamicTypeSize.xxxLarge).frame(width: 44, height: 44)
                            .foregroundStyle(listened ? Theme.brand : Theme.onBrand)
                            .background(listened ? Theme.surface3 : Theme.brand, in: Circle())
                    }.disabled(!item.canPlay || playState == .loading)
                        .accessibilityIdentifier("voice-play")
                        .accessibilityLabel(playState.label(duration: duration))
                        .accessibilityValue(playState.value).accessibilityHint(workspaceName)
                    GeometryReader { proxy in
                        Waveform(seed: item.id, progress: current ? model.speech.progress : 0, playing: playing).frame(height: 44)
                            .waveformScrub(width: proxy.size.width) { if current { model.speech.seek(to: $0) } }
                    }.frame(height: 44).accessibilityElement(children: .ignore)
                        .accessibilityLabel("Voice message position")
                        .accessibilityValue("\(Int((current ? model.speech.progress : 0) * 100)) percent")
                        .accessibilityHint(current ? "" : "Play the message first")
                        .accessibilityAdjustableAction { direction in
                            guard current else { return }
                            model.speech.seek(to: min(1, max(0, model.speech.progress + (direction == .increment ? 0.1 : -0.1))))
                        }
                        .accessibilityIdentifier("voice-scrub")
                    Button { model.speech.cycleRate() } label: {
                        Text(voiceRateText(model.speech.rate)).themeFont(13).frame(width: 44, height: 44)
                            .background(Theme.surface3, in: RoundedRectangle(cornerRadius: Theme.Radius.m, style: .continuous))
                    }.accessibilityIdentifier("voice-speed").accessibilityLabel("Playback speed")
                        .accessibilityValue(voiceRateText(model.speech.rate))
                }
                HStack(spacing: 5) {
                    if let t = voiceTimeLabel(duration: duration, progress: current ? model.speech.progress : 0, started: current) {
                        Text(t).monospacedDigit().foregroundStyle(Theme.muted)
                    }
                    Circle().fill(listened ? Theme.muted : Theme.brand).frame(width: 10, height: 10).accessibilityHidden(true)
                    Text(listened ? "Listened" : "Voice memo").foregroundStyle(listened ? Theme.muted : Theme.brand)
                }.themeFont(13).padding(.leading, 52)
                HStack {
                    Button {
                        withAnimation(Motion.smooth(reduceMotion)) { showText.toggle() }
                    } label: {
                        Text(showText ? "Hide text" : "Show text").themeFont(13).foregroundStyle(Theme.muted)
                            .frame(minHeight: 44).contentShape(Rectangle())
                    }.accessibilityIdentifier("memo-show-text")
                        .accessibilityValue(showText ? "Expanded" : "Collapsed")
                    Spacer(minLength: 8)
                    Text(ChatBuilder.bubbleTime(item.at, underDayHeading: underDayHeading)).themeFont(13).foregroundStyle(Theme.muted)
                }
                if showText {
                    Text(item.text).themeFont(17).textSelection(.enabled).accessibilityIdentifier("voice-transcript")
                }
            }.padding(.vertical, 11).padding(.horizontal, 13)
                .background(Theme.surface2, in: RoundedRectangle(cornerRadius: Theme.Radius.l, style: .continuous))
            if failed {
                Text("Audio not available, try again").themeFont(13).foregroundStyle(Theme.muted).accessibilityIdentifier("voice-failed")
            }
            if current, let notice = model.speech.notice {
                Text(notice).themeFont(13).foregroundStyle(Theme.muted)
            }
        }.foregroundStyle(Theme.text).buttonStyle(PressStyle())
            .frame(maxWidth: .infinity, alignment: .leading)
            .padding(.trailing, ChatBubbleLayout.agentTrailingSpace(for: typeSize))
            .onChange(of: model.speech.state, initial: true) { _, _ in captureTiming() }
            .task { if duration <= 0, let clip = model.speechClip(item, workspaceName: workspaceName), let d = await model.speech.cachedDuration(for: clip) { duration = d } }
            .onChange(of: model.speech.rate) { _, _ in captureTiming() }
            .accessibilityAction(named: "Reply") { onReply?() }
            .accessibilityAction(named: playState == .playing ? "Pause" : "Play") { toggle() }
    }

    private func toggle() {
        NotePlayer.current?.stop()
        switch model.speech.state {
        case .playing(let id) where id == item.id: model.speech.pause()
        case .paused(let id) where id == item.id: model.speech.resume()
        default: model.play(item, in: conversationId)
        }
    }
    // SpeechPlayer publishes timing for recorded audio through its existing system controls.
    // Synthesized speech has no duration; leave its waveform indeterminate.
    private func captureTiming() {
        guard current, !model.speech.usingPhoneVoice else { elapsed = 0; duration = 0; return }
        let info = MPNowPlayingInfoCenter.default().nowPlayingInfo ?? [:]
        elapsed = (info[MPNowPlayingInfoPropertyElapsedPlaybackTime] as? NSNumber)?.doubleValue ?? 0
        duration = (info[MPMediaItemPropertyPlaybackDuration] as? NSNumber)?.doubleValue ?? 0
        timingDate = Date()
        if duration <= 0, let clip = model.speechClip(item, workspaceName: workspaceName) {
            Task { if let d = await model.speech.cachedDuration(for: clip) { duration = d } }   // known once the audio is on disk
        }
    }
    private func progress(at date: Date) -> Double? {
        guard current, duration > 0 else { return listened ? 1 : nil }
        return min(1, max(0, (elapsed + (playing ? date.timeIntervalSince(timingDate) * model.speech.rate : 0)) / duration))
    }
}
