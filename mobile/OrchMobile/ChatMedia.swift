import Foundation

// Rules behind the chat media (ORCH-3434, accepted 8 Dec): the picture grid, video and voice in the chat, and the file
// cards that say what a file is. Views: Views/ChatMediaViews.swift.

/// Pictures of one message sit in a grid like in every messenger: 1 large, 2 side by side, 3 as one wide over two,
/// 4 as two by two; from 5 on the fourth tile says "+N" and the viewer shows them all.
enum MediaGrid {
    /// Rows of picture indexes to draw.
    static func rows(count n: Int) -> [[Int]] {
        switch n {
        case ..<1: []
        case 1: [[0]]
        case 2: [[0, 1]]
        case 3: [[0], [1, 2]]
        default: [[0, 1], [2, 3]]
        }
    }
    /// How many pictures the "+N" tile stands for (0: no such tile).
    static func more(count n: Int) -> Int { max(0, n - 4) }
    /// Height of one row: one picture alone is taller.
    static func rowHeight(count n: Int) -> CGFloat { n == 1 ? 190 : (n == 2 ? 150 : 120) }
}

/// What a file is, shown on its card before the tap: "PY" in the tile, "Code · 4 KB · opens in the app".
enum FileFace {
    enum Kind: Equatable, Sendable { case code, text, pdf, archive, audio, video, picture, sheet, document, slides, other }

    static let codeExtensions: Set<String> = [
        "py", "js", "mjs", "cjs", "ts", "tsx", "jsx", "swift", "sh", "bash", "zsh", "ps1", "rb", "go", "rs", "java", "kt", "kts",
        "c", "h", "cpp", "cc", "hpp", "m", "cs", "php", "sql", "yaml", "yml", "toml", "ini", "cfg", "conf", "xml", "css",
        "scss", "diff", "patch", "gradle", "lua", "r", "pl", "dart", "vue", "svelte", "tf", "dockerfile", "makefile",
    ]
    static let textExtensions: Set<String> = ["txt", "md", "markdown", "log", "json", "jsonl", "ndjson", "csv", "tsv"]
    static let archiveExtensions: Set<String> = ["zip", "gz", "tgz", "tar", "bz2", "xz", "7z", "rar"]
    static let audioExtensions: Set<String> = ["m4a", "mp3", "aac", "wav", "caf", "aiff", "opus", "ogg"]
    /// Videos the phone plays in the app: AVFoundation reads these, except the web ones (`webVideoExtensions`).
    static let videoExtensions: Set<String> = ["mp4", "mov", "m4v", "webm"]
    /// What helpers record in a browser: only WebKit plays it (`WebVideoPlayer`), not AVFoundation or Quick Look.
    static let webVideoExtensions: Set<String> = ["webm"]
    static func isWebVideo(_ name: String) -> Bool { webVideoExtensions.contains(ext(name)) }
    static let pictureExtensions: Set<String> = ["png", "jpg", "jpeg", "heic", "gif", "webp"]

    static func ext(_ name: String) -> String {
        let n = (name as NSString).lastPathComponent.lowercased()
        if ["dockerfile", "makefile"].contains(n) { return n }
        return (n as NSString).pathExtension
    }

    static func kind(name: String, mime: String? = nil) -> Kind {
        let e = ext(name), m = (mime ?? "").lowercased()
        if e == "pdf" || m == "application/pdf" { return .pdf }
        if codeExtensions.contains(e) { return .code }
        if textExtensions.contains(e) { return .text }
        if archiveExtensions.contains(e) { return .archive }
        if videoExtensions.contains(e) || (e.isEmpty && m.hasPrefix("video/")) { return .video }
        if audioExtensions.contains(e) || (e.isEmpty && m.hasPrefix("audio/")) { return .audio }
        if pictureExtensions.contains(e) || (e.isEmpty && m.hasPrefix("image/")) { return .picture }
        if ["xlsx", "xls", "numbers", "ods"].contains(e) { return .sheet }
        if ["docx", "doc", "pages", "odt", "rtf"].contains(e) { return .document }
        if ["pptx", "ppt", "key", "odp"].contains(e) { return .slides }
        if m.hasPrefix("text/") { return .text }
        return .other
    }

    static func word(_ k: Kind) -> String {
        switch k {
        case .code: "Code"; case .text: "Text"; case .pdf: "PDF"; case .archive: "Archive"; case .audio: "Audio"
        case .video: "Video"; case .picture: "Picture"; case .sheet: "Spreadsheet"; case .document: "Document"
        case .slides: "Slides"; case .other: "File"
        }
    }

    /// The letters in the tile: the extension (at most 4 letters), else "FILE".
    static func badge(_ name: String) -> String {
        let e = ext(name)
        if e == "dockerfile" { return "DOCK" }
        if e == "makefile" { return "MAKE" }
        let letters = e.filter { $0.isLetter || $0.isNumber }
        return letters.isEmpty || letters.count > 4 ? "FILE" : letters.uppercased()
    }

    /// Code and text open in the app (a text page, nothing runs).
    static func opensAsText(name: String, mime: String? = nil) -> Bool {
        let k = kind(name: name, mime: mime)
        return k == .code || (k == .text && !["csv", "tsv"].contains(ext(name)))
    }

    static func size(_ bytes: Int) -> String { ByteCountFormatter.string(fromByteCount: Int64(max(0, bytes)), countStyle: .file) }

    /// The line under the name: "Code · 4 KB · opens in the app", or while loading "38 MB · Downloading 40%".
    static func subtitle(name: String, mime: String? = nil, size bytes: Int, downloading: Double? = nil) -> String {
        if let downloading { return "\(size(bytes)) · Downloading \(TransferMath.percent(downloading))" }
        let k = kind(name: name, mime: mime)
        var parts = [word(k), size(bytes)]
        if opensAsText(name: name, mime: mime) { parts.append("opens in the app") }
        return parts.joined(separator: " · ")
    }

    /// What a tap on a file that is here does: play it, open it in the app, or hand it to another app.
    static func action(name: String, mime: String? = nil) -> String {
        switch kind(name: name, mime: mime) {
        case .video, .audio: return opensInApp(name: name, mime: mime) ? "Play" : "Share"
        default: return opensInApp(name: name, mime: mime) ? "Open" : "Share"
        }
    }
    static func opensInApp(name: String, mime: String? = nil) -> Bool {
        let file = ArtifactItem.previewName(name)
        return opensAsText(name: name, mime: mime) || file.previewable || isWebVideo(file.safe)
    }
    /// "18 KB · opens in another app".
    static func detail(name: String, mime: String? = nil, size bytes: Int?) -> String {
        [bytes.map(size), opensInApp(name: name, mime: mime) ? word(kind(name: name, mime: mime)) : "opens in another app"]
            .compactMap { $0 }.joined(separator: " · ")
    }

    /// A message attachment the chat plays itself (voice note, audio file, video) instead of a file card.
    static func playsInline(_ a: MessageAttachment) -> Bool { isVoice(a) || isVideo(a) }
    static func isVoice(_ a: MessageAttachment) -> Bool {
        BlobID.isValid(a.blobId) && (a.kind == .voice || (a.kind == .file && kind(name: a.name, mime: a.mime) == .audio))
    }
    static func isVideo(_ a: MessageAttachment) -> Bool {
        BlobID.isValid(a.blobId) && a.kind == .file && kind(name: a.name, mime: a.mime) == .video
    }
    static func isPicture(_ a: MessageAttachment) -> Bool { a.kind == .image && BlobID.isValid(a.blobId) }
    static func isVideo(_ f: PendingFile) -> Bool { f.kind == .file && kind(name: f.name, mime: f.mime) == .video }

    /// The file a video is kept under to play: only the blob id (checked: letters, digits, _ and -) and a known
    /// extension, so a name from the workspace can never pick the folder or the type.
    static func videoFileName(blobId: String, name: String) -> String? {
        guard BlobID.isValid(blobId) else { return nil }
        let e = ext(name)
        return blobId + "." + (videoExtensions.contains(e) ? e : "mp4")
    }

    /// Text files at most this big open in the app; a bigger one is shared to Files.
    static let maxTextBytes = 2 * 1024 * 1024
    /// The text of a file to show in the app: UTF-8 only, never bigger than `maxTextBytes`; nil = not text.
    static func text(of data: Data) -> String? {
        guard data.count <= maxTextBytes, let s = String(data: data, encoding: .utf8) else { return nil }
        return s.contains("\u{0}") ? nil : s
    }
}

/// "0:24" for a video or a voice note; nil until the length is known.
enum MediaClock {
    /// 99:59:59, the longest length a clock text shows.
    static let longest: Double = 359_999
    static func text(_ seconds: Double?) -> String? {
        guard let seconds, seconds.isFinite, seconds > 0 else { return nil }
        // a length is data from outside: one no clock can show stops at the longest (`Int(1e300)` would stop the app)
        let s = Int(min(seconds, longest).rounded())
        return s >= 3600 ? String(format: "%d:%02d:%02d", s / 3600, s / 60 % 60, s % 60) : String(format: "%d:%02d", s / 60, s % 60)
    }
}

/// The send button of the media picker: photos, videos or both.
enum MediaPickerWords {
    static func send(photos: Int, videos: Int) -> String {
        switch (photos, videos) {
        case (_, 0): photos > 1 ? "Send \(photos) photos" : "Send photo"
        case (0, _): videos > 1 ? "Send \(videos) videos" : "Send video"
        default: "Send \(photos + videos)"
        }
    }
}
