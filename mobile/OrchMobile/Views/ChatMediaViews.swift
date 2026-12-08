import SwiftUI
import AVKit
import AVFoundation

// Media in a chat bubble (ORCH-3434): pictures in a grid with a viewer you swipe through, video that plays in the chat,
// voice notes from the workspace, file cards with kind, size and download progress, and the upload ring. Rules: ChatMedia.swift.

/// The pictures of one message in a grid (MediaGrid). `tile(i)` draws picture i; a "+N" sits on the fourth from 5 on.
struct PictureGrid<Tile: View>: View {
    let count: Int
    @ViewBuilder let tile: (Int) -> Tile
    var body: some View {
        let height = MediaGrid.rowHeight(count: count), more = MediaGrid.more(count: count)
        VStack(spacing: 2) {
            ForEach(Array(MediaGrid.rows(count: count).enumerated()), id: \.offset) { _, row in
                HStack(spacing: 2) {
                    ForEach(row, id: \.self) { i in
                        tile(i).frame(maxWidth: .infinity).frame(height: height).clipped()
                            .overlay {
                                if i == 3 && more > 0 {
                                    ZStack {
                                        Color.black.opacity(0.55)
                                        Text("+\(more)").themeFont(24, .semibold).foregroundStyle(.white)
                                    }.allowsHitTesting(false).accessibilityHidden(true)
                                }
                            }
                    }
                }
            }
        }.accessibilityElement(children: .contain)
            .accessibilityLabel(count == 1 ? "1 picture" : "\(count) pictures")
            .accessibilityIdentifier("picture-grid")
    }
}

/// Where the viewer starts.
struct GalleryStart: Identifiable { let index: Int; var id: Int { index } }

/// Every picture of a message, full screen: swipe between them, share the one on screen.
struct GalleryViewer: View {
    let ids: [String]
    let names: [String]
    @State private var index: Int
    @State private var loaded: [Int: UIImage] = [:]
    @Environment(\.dismiss) private var dismiss

    init(ids: [String], names: [String], start: Int) {
        self.ids = ids; self.names = names
        _index = State(initialValue: min(max(0, start), max(0, ids.count - 1)))
    }

    var body: some View {
        ZStack(alignment: .top) {
            Color.black.ignoresSafeArea()
            TabView(selection: $index) {
                ForEach(ids.indices, id: \.self) { i in
                    GalleryPage(id: ids[i], name: name(i)) { loaded[i] = $0 }.tag(i)
                }
            }.tabViewStyle(.page(indexDisplayMode: ids.count > 1 ? .always : .never))
                .ignoresSafeArea(edges: .bottom)
            HStack(spacing: 12) {
                if ids.count > 1 {
                    Text("\(index + 1) of \(ids.count)").themeFont(15, .semibold).foregroundStyle(.white).monospacedDigit()
                        .accessibilityIdentifier("gallery-position")
                }
                Spacer()
                if let image = loaded[index] {
                    ShareLink(item: Image(uiImage: image), preview: SharePreview(name(index), image: Image(uiImage: image))) {
                        Image(systemName: "square.and.arrow.up").themeFont(18).foregroundStyle(.white)
                            .frame(width: 44, height: 44).background(Color.black.opacity(0.5), in: Circle())
                    }.accessibilityLabel("Share").accessibilityIdentifier("gallery-share")
                }
                Button { dismiss() } label: {
                    Image(systemName: "xmark").themeFont(18).foregroundStyle(.white)
                        .frame(width: 44, height: 44).background(Color.black.opacity(0.5), in: Circle())
                }.buttonStyle(.plain).accessibilityLabel("Close").accessibilityIdentifier("gallery-close")
            }.padding(.horizontal, 16).padding(.top, 8)
        }.preferredColorScheme(.dark).accessibilityIdentifier("gallery")
    }
    private func name(_ i: Int) -> String { i < names.count ? names[i] : "Picture" }
}

private struct GalleryPage: View {
    @Environment(AppModel.self) private var model
    let id: String
    let name: String
    let onLoad: (UIImage) -> Void
    @State private var image: UIImage?
    @State private var failed = false
    @State private var attempt = 0
    var body: some View {
        ZStack {
            if let image {
                Image(uiImage: image).resizable().scaledToFit().accessibilityLabel(name)
            } else if failed {
                Button { failed = false; attempt += 1 } label: {
                    VStack(spacing: 8) {
                        Image(systemName: "arrow.clockwise").themeFont(24)
                        Text(BlobImageState.failed.text ?? "").themeFont(15)
                    }.foregroundStyle(Theme.muted).frame(minWidth: 44, minHeight: 44)
                }.buttonStyle(.plain).accessibilityIdentifier("gallery-retry-\(id)")
            } else {
                ProgressView(value: TransferProgress.shared.fraction(id)).progressViewStyle(.circular).tint(Theme.muted)
                    .accessibilityLabel("Loading picture")
            }
        }.frame(maxWidth: .infinity, maxHeight: .infinity)
            .task(id: attempt) {
                guard image == nil else { return }
                guard let data = await model.blob(id) else { if !Task.isCancelled { failed = true }; return }
                if let picture = await Thumbnail.decoded(id: id, data: data, maxPixel: 2048) { image = picture; onLoad(picture) }
                else { failed = true }
            }
    }
}

/// A circle that fills as the upload goes; a tap cancels it (the message is not sent).
struct UploadRing: View {
    let key: String
    let name: String
    var size: CGFloat = 56
    let onCancel: () -> Void
    var body: some View {
        let f = TransferProgress.shared.fraction(key) ?? 0
        Button(action: onCancel) {
            ZStack {
                Circle().fill(Color.black.opacity(0.55))
                Circle().stroke(Color.white.opacity(0.25), lineWidth: 3)
                Circle().trim(from: 0, to: max(0.02, f)).stroke(Color.white, style: StrokeStyle(lineWidth: 3, lineCap: .round))
                    .rotationEffect(.degrees(-90))
                Text(TransferMath.percent(f)).themeFont(size < 50 ? 11 : 13, .semibold).foregroundStyle(.white).monospacedDigit()
            }.frame(width: size, height: size).contentShape(Circle())
        }.buttonStyle(.plain)
            .accessibilityLabel("Cancel sending \(name)").accessibilityValue(TransferMath.percent(f))
            .accessibilityIdentifier("upload-ring")
    }
}

/// A picture still on the phone (it is being sent): drawn from disk.
struct QueuedPicture: View {
    let url: URL
    let name: String
    @State private var image: UIImage?
    var body: some View {
        ZStack {
            Theme.surface3
            if let image { Image(uiImage: image).resizable().scaledToFill() }
            else { Image(systemName: "photo").foregroundStyle(Theme.muted) }
        }.clipped().accessibilityLabel(name)
            .task(id: url) {
                let key = url.path
                if let hit = Thumbnail.cached(id: key) { image = hit; return }
                let data = await Task.detached(priority: .userInitiated) { try? Data(contentsOf: url) }.value
                if let data { image = await Thumbnail.decoded(id: key, data: data) }
            }
    }
}

/// The first frame of a video on the phone (picker preview, a video that is being sent).
struct VideoThumb: View {
    let url: URL
    @State private var image: UIImage?
    var body: some View {
        ZStack {
            Theme.surface3
            if let image { Image(uiImage: image).resizable().scaledToFill() }
            Image(systemName: "play.fill").themeFont(20).foregroundStyle(.white)
                .frame(width: 48, height: 48).background(Color.black.opacity(0.55), in: Circle())
        }.clipped().accessibilityLabel("Video")
            .task(id: url) {
                let generator = AVAssetImageGenerator(asset: AVURLAsset(url: url))
                generator.appliesPreferredTrackTransform = true
                generator.maximumSize = CGSize(width: 600, height: 600)
                if let frame = try? await generator.image(at: .zero).image { image = UIImage(cgImage: frame) }
            }
    }
}

/// A video in the chat: a tap loads it (the ring shows how far; a tap on it stops) and plays it right there.
struct InlineVideo: View {
    @Environment(AppModel.self) private var model
    let blobId: String
    let name: String
    let size: Int
    var duration: Double? = nil
    @State private var player: AVPlayer?
    @State private var job: Task<Void, Never>?
    @State private var failed = false
    /// The played copy: a temp file of this bubble only, removed when the bubble goes (never kept across sessions).
    @State private var played: URL?

    var body: some View {
        ZStack {
            if let player {
                VideoPlayer(player: player).accessibilityIdentifier("video-player")
            } else {
                Button(action: tap) { poster }.buttonStyle(PressStyle())
                    .accessibilityLabel(job != nil ? "Stop loading \(name)" : (failed ? "Video couldn't load. Try again" : "Play video \(name)"))
                    .accessibilityValue([MediaClock.text(duration), FileFace.size(size)].compactMap { $0 }.joined(separator: ", "))
                    .accessibilityIdentifier("video-\(blobId)")
            }
        }.frame(maxWidth: .infinity).frame(height: 200)
            .clipShape(RoundedRectangle(cornerRadius: Theme.Radius.s, style: .continuous))
            .onDisappear {
                player?.pause(); player = nil; job?.cancel(); job = nil
                if let played { try? FileManager.default.removeItem(at: played.deletingLastPathComponent()); self.played = nil }
            }
    }

    private var poster: some View {
        ZStack {
            Theme.surface3
            if job != nil {
                let f = TransferProgress.shared.fraction(blobId) ?? 0
                ZStack {
                    Circle().fill(Color.black.opacity(0.55))
                    Circle().stroke(Color.white.opacity(0.25), lineWidth: 3)
                    Circle().trim(from: 0, to: max(0.02, f)).stroke(Color.white, style: StrokeStyle(lineWidth: 3, lineCap: .round)).rotationEffect(.degrees(-90))
                    Image(systemName: "xmark").themeFont(16, .semibold).foregroundStyle(.white)
                }.frame(width: 56, height: 56)
            } else if failed {
                VStack(spacing: 6) {
                    Image(systemName: "arrow.clockwise").themeFont(22)
                    Text("Couldn't load · Tap to try again").themeFont(13)
                }.foregroundStyle(Theme.muted)
            } else {
                Image(systemName: "play.fill").themeFont(22).foregroundStyle(.white)
                    .frame(width: 56, height: 56).background(Color.black.opacity(0.55), in: Circle())
            }
        }.overlay(alignment: .bottomLeading) {
            Text(MediaClock.text(duration) ?? FileFace.size(size)).themeFont(12, .semibold).foregroundStyle(.white).monospacedDigit()
                .padding(.horizontal, 8).padding(.vertical, 3).background(Color.black.opacity(0.6), in: Capsule()).padding(8)
        }
    }

    private func tap() {
        if let job { job.cancel(); self.job = nil; return }
        failed = false
        job = Task { @MainActor in
            defer { job = nil }
            guard let url = await file() else { if !Task.isCancelled { failed = true }; return }
            guard !Task.isCancelled else { return }
            AudioSession.playback()
            let p = AVPlayer(url: url)
            player = p
            p.play()
        }
    }

    /// The video on disk to play: tmp/orch-video-<uuid>/<blob id>.<mp4|mov|m4v> (FileFace.videoFileName: the name from
    /// the workspace never picks the folder or the type). Removed when the bubble goes.
    private func file() async -> URL? {
        if let played, FileManager.default.fileExists(atPath: played.path) { return played }
        guard let fileName = FileFace.videoFileName(blobId: blobId, name: name),
              let data = await model.blob(blobId), !Task.isCancelled else { return nil }
        let folder = FileManager.default.temporaryDirectory.appendingPathComponent("orch-video-\(UUID().uuidString)", isDirectory: true)
        let url = folder.appendingPathComponent(fileName)
        do {
            try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
            try data.write(to: url, options: [.atomic, .completeFileProtection])
            played = url
            return url
        } catch { try? FileManager.default.removeItem(at: folder); return nil }
    }
}

/// A voice note or audio file from the workspace: plays in the chat like your own recordings.
struct VoiceNoteRow: View {
    @Environment(AppModel.self) private var model
    let blobId: String
    var duration: Double? = nil
    @State private var player = NotePlayer()
    @State private var loading = false
    @State private var failed = false

    private var length: Double { player.duration > 0 ? player.duration : (duration ?? 0) }
    private var state: VoicePlayState {
        if loading { return .loading }
        if failed { return .failed }
        if player.isPlaying { return .playing }
        if player.progress >= 1 { return .finished }
        return player.progress > 0 ? .paused : .ready
    }

    var body: some View {
        HStack(spacing: 8) {
            Button(action: toggle) {
                Group {
                    if loading { ProgressView().tint(Theme.onBrand) } else { Image(systemName: state.symbol) }
                }.themeFont(16).frame(width: 44, height: 44)
                    .foregroundStyle(Theme.onBrand).background(Theme.brand, in: Circle())
            }.buttonStyle(PressStyle()).disabled(loading)
                .accessibilityIdentifier("voice-note-play")
                .accessibilityLabel(state.label(duration: length)).accessibilityValue(state.value)
            GeometryReader { proxy in
                Waveform(seed: blobId, progress: player.progress).frame(height: 44)
                    .contentShape(Rectangle())
                    .gesture(DragGesture(minimumDistance: 0).onChanged { value in
                        player.seek(to: value.location.x / max(1, proxy.size.width))
                    })
            }.frame(height: 44).allowsHitTesting(player.isAvailable)
                .accessibilityElement(children: .ignore).accessibilityLabel("Voice message position")
                .accessibilityValue("\(Int(player.progress * 100)) percent")
                .accessibilityAdjustableAction { direction in player.seek(to: player.progress + (direction == .increment ? 0.1 : -0.1)) }
            if let t = voiceTimeLabel(duration: length, progress: player.progress, started: player.isPlaying || player.progress > 0) {
                Text(t).themeFont(13).monospacedDigit().foregroundStyle(Theme.muted)
            }
        }.frame(minHeight: 48).accessibilityElement(children: .contain).accessibilityIdentifier("voice-note")
            .onDisappear { player.stop() }
    }

    private func toggle() {
        if player.isAvailable {
            if player.isPlaying { player.pause() } else { player.play(model: model) }
            return
        }
        failed = false; loading = true
        Task { @MainActor in
            if let data = await model.blob(blobId) { player.load(data) }
            loading = false
            if player.isAvailable { player.play(model: model) } else { failed = true }
        }
    }
}

/// The tile of a file card: the extension in letters, tinted by kind.
struct FileBadge: View {
    let name: String
    var mime: String? = nil
    var body: some View {
        let kind = FileFace.kind(name: name, mime: mime)
        let tint: Color = switch kind {
        case .code, .text: Theme.brand
        case .pdf: Theme.danger
        case .archive: Theme.warn
        case .audio, .video, .picture: Theme.purple
        default: Theme.muted
        }
        Text(FileFace.badge(name)).themeFont(12, .bold).foregroundStyle(tint).lineLimit(1).minimumScaleFactor(0.7)
            .frame(width: 42, height: 48)
            .background(Theme.surface3, in: RoundedRectangle(cornerRadius: Theme.Radius.avatar(42), style: .continuous))
            .accessibilityHidden(true)
    }
}

/// A file in a message: kind and size before the tap; a tap loads it with a bar (a second tap stops) and opens it.
struct FileCard: View {
    @Environment(AppModel.self) private var model
    let blobId: String
    let name: String
    var mime: String? = nil
    let size: Int
    let onOpen: () -> Void
    @State private var job: Task<Void, Never>?
    @State private var failed = false

    private var fraction: Double? { job == nil ? nil : (TransferProgress.shared.fraction(blobId) ?? 0) }
    private var subtitle: String {
        failed ? "Couldn't load · Tap to try again" : FileFace.subtitle(name: name, mime: mime, size: size, downloading: fraction)
    }

    var body: some View {
        Button(action: tap) {
            HStack(spacing: 10) {
                FileBadge(name: name, mime: mime)
                VStack(alignment: .leading, spacing: 4) {
                    Text(name).themeFont(14, .semibold).lineLimit(2).multilineTextAlignment(.leading)
                    Text(subtitle).themeFont(13).foregroundStyle(failed ? Theme.danger : Theme.muted)
                    if let fraction {
                        ProgressView(value: fraction).tint(Theme.brand).accessibilityHidden(true)
                    }
                }
                Spacer(minLength: 0)
                if job != nil {
                    Image(systemName: "xmark").themeFont(14, .semibold).foregroundStyle(Theme.muted).frame(width: 32, height: 44)
                }
            }.frame(minHeight: 48).contentShape(Rectangle())
        }.buttonStyle(PressStyle()).foregroundStyle(Theme.text)
            .accessibilityLabel(job != nil ? "Stop loading \(name)" : "Open \(name)").accessibilityValue(subtitle)
            .accessibilityIdentifier("file-\(blobId)")
            .onDisappear { job?.cancel(); job = nil }
    }

    private func tap() {
        if let job { job.cancel(); self.job = nil; return }
        failed = false
        job = Task { @MainActor in
            let data = await model.blob(blobId)
            guard !Task.isCancelled else { return }
            job = nil
            if data != nil { onOpen() } else { failed = true }
        }
    }
}
