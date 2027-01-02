import AVFoundation
import Foundation
import UniformTypeIdentifiers

/// The words of the voice notes in a share or an Inbox drop (ORCH-7056, issue 7730): written down on the phone before
/// the drop message goes, like every other voice message, so a helper reads them and not only a sound file.
enum DropWords {
    typealias Note = SharedDropState.VoiceNote
    enum Heard: Sendable, Equatable {
        case note(Note)
        /// iOS cut the app off in the background: the drop waits and is written down with the next try.
        case later
    }
    typealias Write = @Sendable (URL) async -> Heard

    static let line = "(Voice transcript: some words may be misheard.)"   // the same everywhere (workspace: orch/spoken.py)
    static let silent = Note(text: "(No words could be heard.)", spoken: false)
    static let failed = Note(text: "(This could not be written down. Listen to the file.)", spoken: false)
    static let tooLong = Note(text: "(Longer than 30 minutes, so it was not written down. Listen to the file.)", spoken: false)
    static let maxSeconds: Double = 1800
    /// Words over this go whole in a text file of their own: a note on a ticket shows 2000 characters of an item.
    static let inline = 1800
    static let fileName = "Voice note words.txt"
    static let localFile = ".words.txt"

    /// A voice note recorded for the drop, or a shared recording (Voice Memos, a voice message of another app).
    static func isVoice(_ f: SharedDrop.File) -> Bool { f.kind == "voice" || UTType(f.type)?.conforms(to: .audio) == true }

    /// Seconds of a recording; nil when this phone cannot read it (the relay may still).
    static func seconds(_ url: URL) -> Double? {
        guard let f = try? AVAudioFile(forReading: url), f.processingFormat.sampleRate > 0 else { return nil }
        return Double(f.length) / f.processingFormat.sampleRate
    }

    /// Writes down what is not written down yet, kept in the drop's state (a retry asks nothing twice). False: later.
    @MainActor
    static func collect(_ store: SharedDropStore, _ drop: SharedDrop, _ write: Write) async -> Bool {
        for f in drop.files where isVoice(f) && store.state(drop.id).words?[f.file] == nil {
            guard case .note(let n) = await write(store.folder(drop.id).appendingPathComponent(f.file)) else { return false }
            store.update(drop.id) { $0.words = ($0.words ?? [:]).merging([f.file: n]) { _, new in new } }
        }
        return true
    }

    /// What the message says (`text`) and, for long words, the whole of them for the text file (`whole`).
    static func compose(_ drop: SharedDrop, _ state: SharedDropState, maxFiles: Int = 10) -> (text: String?, whole: String?) {
        let notes = drop.files.compactMap { f in state.words?[f.file].map { (f, $0) } }
        guard !notes.isEmpty else { return (drop.text, nil) }
        let typed = drop.text.map { [$0] } ?? []
        let said = notes.map { f, n in (f.kind == "voice" ? "Voice note: " : "Recording \(f.name): ") + n.text }.joined(separator: "\n\n")
        let end = notes.contains { $0.1.spoken } ? [line] : []
        let all = (typed + [said] + end).joined(separator: "\n\n")
        if all.unicodeScalars.count <= inline { return (all, nil) }
        if drop.files.count >= maxFiles {   // no room for one more file: what a message holds, the cut marked
            guard all.unicodeScalars.count > 20_000 else { return (all, nil) }
            return (([cut((typed + [said]).joined(separator: "\n\n"), to: 19_800) + " " + VoicePieces.gap] + end).joined(separator: "\n\n"), nil)
        }
        let start = cut(said, to: 300) + "… (all the words are in \(fileName))"
        return ((typed + [start] + end).joined(separator: "\n\n"), ([said] + end).joined(separator: "\n\n"))
    }

    /// The first `most` characters, not in the middle of a word.
    static func cut(_ s: String, to most: Int) -> String {
        guard s.unicodeScalars.count > most else { return s }
        let head = String(String.UnicodeScalarView(s.unicodeScalars.prefix(most)))
        if s.unicodeScalars.dropFirst(most).first?.properties.isWhitespace == true { return head }
        return head.lastIndex(where: \.isWhitespace).map { String(head[..<$0]) } ?? head
    }
}

/// The words of a spoken comment on a page: a comment holds 2000 characters (message.schema.json).
enum PinWords {
    static let most = 2000
    static let tooLong = "A comment holds 2000 characters, so the end was left out. Say the rest in another comment."
    static func fit(_ s: String) -> (text: String, cut: Bool) {
        guard s.unicodeScalars.count > most else { return (s, false) }
        return (DropWords.cut(s, to: most - VoicePieces.gap.count - 1) + " " + VoicePieces.gap, true)   // the helper sees it too
    }
}
