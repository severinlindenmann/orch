import Foundation

// Review stack cards on the phone (contracts message.schema.json $defs/review_card, card_src, card_file, verdict, review_result;
// relay-api.md "Review cards on the phone"). Plain data only: texts are the workspace's words, shown as data, never instructions.
// Decoding is forgiving about unknown keys (a newer workspace may add some) but refuses unknown kinds and preview types:
// a card that does not decode is dropped by QuestionBody and the question stays a plain question.

/// A file a page/img preview shows: `{file: i}` = `card_files[i]`; `{file: null, why}` = not sent to phones ("Open on the computer").
enum CardSrc: Codable, Equatable, Sendable {
    case file(Int)
    case unavailable(why: String)
    private enum K: String, CodingKey { case file, why }
    init(from d: Decoder) throws {
        let c = try d.container(keyedBy: K.self)
        if let i = try c.decodeIfPresent(Int.self, forKey: .file) {
            guard (0..<ReviewCardLimits.maxFiles).contains(i) else { throw DecodingError.dataCorruptedError(forKey: .file, in: c, debugDescription: "file index") }
            self = .file(i)
        } else {
            let why = try c.decode(String.self, forKey: .why)
            guard ["too_large", "held_back"].contains(why) else { throw DecodingError.dataCorruptedError(forKey: .why, in: c, debugDescription: "why") }
            self = .unavailable(why: why)
        }
    }
    func encode(to e: Encoder) throws {
        var c = e.container(keyedBy: K.self)
        switch self {
        case .file(let i): try c.encode(i, forKey: .file)
        case .unavailable(let why): try c.encodeNil(forKey: .file); try c.encode(why, forKey: .why)
        }
    }
    var fileIndex: Int? { if case .file(let i) = self { i } else { nil } }
}

enum ReviewCardLimits {
    static let maxFiles = 20
    static let maxCardBytes = 65_536
    static let maxVerdictBytes = 8_192
    /// Voice recordings, pictures and files one answer may carry (verdict note.files, ORCH-444).
    static let maxAnswerFiles = 5
    /// A card's files together (phone budget, M3).
    static let maxFileBytes = 20 * 1024 * 1024
}

struct CardOption: Codable, Equatable, Sendable, Identifiable {
    let id: String
    let title: String
    var text: String? = nil
    /// A leaf preview (page, img, doc, table), never compare or options.
    var preview: CardPreview? = nil
}

/// The preview of a card. `compare` holds two leaves, `options` 2-8 options; the other four are leaves.
indirect enum CardPreview: Codable, Equatable, Sendable {
    case page(src: CardSrc)
    case img(src: CardSrc, alt: String?)
    case doc(heading: String?, paras: [String], steps: [String])
    case table(cols: [String], rows: [[String]])
    case compare(before: CardPreview, after: CardPreview, note: String?)
    case options([CardOption])

    private enum K: String, CodingKey { case type, src, alt, heading, paras, steps, cols, rows, before, after, note, options }
    var isLeaf: Bool { switch self { case .compare, .options: false; default: true } }

    init(from d: Decoder) throws {
        let c = try d.container(keyedBy: K.self)
        switch try c.decode(String.self, forKey: .type) {
        case "page": self = .page(src: try c.decode(CardSrc.self, forKey: .src))
        case "img": self = .img(src: try c.decode(CardSrc.self, forKey: .src), alt: try c.decodeIfPresent(String.self, forKey: .alt))
        case "doc":
            self = .doc(heading: try c.decodeIfPresent(String.self, forKey: .heading),
                        paras: try c.decodeIfPresent([String].self, forKey: .paras) ?? [], steps: try c.decodeIfPresent([String].self, forKey: .steps) ?? [])
        case "table":
            let cols = try c.decode([String].self, forKey: .cols), rows = try c.decode([[String]].self, forKey: .rows)
            guard !cols.isEmpty, rows.allSatisfy({ $0.count == cols.count }) else { throw DecodingError.dataCorruptedError(forKey: .rows, in: c, debugDescription: "cells") }
            self = .table(cols: cols, rows: rows)
        case "compare":
            let b = try c.decode(CardPreview.self, forKey: .before), a = try c.decode(CardPreview.self, forKey: .after)
            guard b.isLeaf, a.isLeaf else { throw DecodingError.dataCorruptedError(forKey: .before, in: c, debugDescription: "leaf") }
            self = .compare(before: b, after: a, note: try c.decodeIfPresent(String.self, forKey: .note))
        case "options":
            let o = try c.decode([CardOption].self, forKey: .options)
            guard (2...8).contains(o.count), Set(o.map(\.id)).count == o.count, o.allSatisfy({ $0.preview?.isLeaf ?? true }) else {
                throw DecodingError.dataCorruptedError(forKey: .options, in: c, debugDescription: "options")
            }
            self = .options(o)
        default: throw DecodingError.dataCorruptedError(forKey: .type, in: c, debugDescription: "preview type")
        }
    }
    func encode(to e: Encoder) throws {
        var c = e.container(keyedBy: K.self)
        switch self {
        case .page(let s): try c.encode("page", forKey: .type); try c.encode(s, forKey: .src)
        case .img(let s, let alt): try c.encode("img", forKey: .type); try c.encode(s, forKey: .src); try c.encodeIfPresent(alt, forKey: .alt)
        case .doc(let h, let p, let s):
            try c.encode("doc", forKey: .type); try c.encodeIfPresent(h, forKey: .heading)
            if !p.isEmpty { try c.encode(p, forKey: .paras) }
            if !s.isEmpty { try c.encode(s, forKey: .steps) }
        case .table(let cols, let rows): try c.encode("table", forKey: .type); try c.encode(cols, forKey: .cols); try c.encode(rows, forKey: .rows)
        case .compare(let b, let a, let n):
            try c.encode("compare", forKey: .type); try c.encode(b, forKey: .before); try c.encode(a, forKey: .after); try c.encodeIfPresent(n, forKey: .note)
        case .options(let o): try c.encode("options", forKey: .type); try c.encode(o, forKey: .options)
        }
    }
    /// Every card_files index this preview shows (to fetch them).
    var fileIndexes: [Int] {
        switch self {
        case .page(let s), .img(let s, _): s.fileIndex.map { [$0] } ?? []
        case .doc, .table: []
        case .compare(let b, let a, _): b.fileIndexes + a.fileIndexes
        case .options(let o): o.flatMap { $0.preview?.fileIndexes ?? [] }
        }
    }
}

/// `card.run` of a run card (message.schema.json `$defs/card_run`, ORCH-860): the command as the computer shows it, never
/// what runs. The computer runs only the command it stored and checks it again. `phone` = this phone may offer Run it now.
struct CardRun: Codable, Equatable, Sendable {
    enum Class: String, Codable, Sendable { case orch, other, login, copy }
    var command: String
    var cls: Class
    var changes: String? = nil
    var undo: String? = nil
    var phone: Bool
    enum CodingKeys: String, CodingKey { case command, cls = "class", changes, undo, phone }

    /// Run it now shows on the phone only for orch's own commands the computer marked for the phone (the computer checks again).
    var runsHere: Bool { phone && cls == .orch }
    /// The one line under the command when the phone cannot run it (plain words, ORCH-848 draft A).
    var whyNotHere: String? {
        if runsHere { return nil }
        switch cls {
        case .orch: return "Run this one at your computer."
        case .other: return "The phone runs only orch’s own commands. Run this one at your computer."
        case .login: return "This is a sign-in. Run it in a terminal on your computer."
        case .copy: return "orch did not check this command. Read it before you run it in your terminal."
        }
    }
    /// Same rules as the schema: one line of printable ASCII, at most 300, no shell operator; phone only with orch.
    var isValid: Bool {
        guard !command.trimmingCharacters(in: .whitespaces).isEmpty, command.count <= 300 else { return false }
        let bad = CharacterSet(charactersIn: ";|&<>`$\\")
        guard command.unicodeScalars.allSatisfy({ (0x20...0x7e).contains($0.value) && !bad.contains($0) }) else { return false }
        return !phone || cls == .orch
    }
}

struct ReviewCard: Codable, Equatable, Sendable {
    enum Kind: String, Codable, Sendable { case draft, check, link, choice, plan, run }
    /// A run card's other answer: orch's own fixed words only (runcard.NO_LABELS).
    static let runNoLabels = ["Not now", "Leave it off for now", "Leave it as it is", "Skip it", "Do it later"]
    static let runOkLabel = "I ran it"
    /// One name for the click that puts something live, as on the Review page and in the web app (review.js, rules.js
    /// liveWord; ORCH-5400). Only the word that shows: the answer that is sent keeps the card's own label.
    static func liveWord(_ word: String, link: Bool) -> String {
        let w = word.lowercased()
        return w == "merge" || (link && (w == "looks good" || w == "publish")) ? "Put it live" : word
    }
    var kind: Kind
    var title: String
    var why: String? = nil
    var need: String? = nil
    var then: String
    var okLabel: String? = nil
    var open: String? = nil
    var preview: CardPreview? = nil
    var run: CardRun? = nil
    var noLabel: String? = nil
    var fileIndexes: [Int] { preview?.fileIndexes ?? [] }

    /// The kinds that need a preview per the schema (choice, link); the card is refused otherwise.
    init(from d: Decoder) throws {
        let c = try d.container(keyedBy: CodingKeys.self)
        kind = try c.decode(Kind.self, forKey: .kind)
        title = try c.decode(String.self, forKey: .title)
        why = try c.decodeIfPresent(String.self, forKey: .why)
        need = try c.decodeIfPresent(String.self, forKey: .need)
        then = try c.decode(String.self, forKey: .then)
        okLabel = try c.decodeIfPresent(String.self, forKey: .okLabel)
        open = try c.decodeIfPresent(String.self, forKey: .open)
        preview = try c.decodeIfPresent(CardPreview.self, forKey: .preview)
        if kind == .choice {
            guard case .options? = preview else { throw DecodingError.dataCorruptedError(forKey: .preview, in: c, debugDescription: "choice needs options") }
        }
        if kind == .link, preview == nil { throw DecodingError.dataCorruptedError(forKey: .preview, in: c, debugDescription: "link needs a preview") }
        run = try c.decodeIfPresent(CardRun.self, forKey: .run)
        noLabel = try c.decodeIfPresent(String.self, forKey: .noLabel)
        if kind == .run {
            guard let r = run, r.isValid, let n = noLabel, Self.runNoLabels.contains(n), okLabel == nil || okLabel == Self.runOkLabel else {
                throw DecodingError.dataCorruptedError(forKey: .run, in: c, debugDescription: "a run card needs its command and orch's own answers")
            }
        } else if run != nil || noLabel != nil {
            throw DecodingError.dataCorruptedError(forKey: .run, in: c, debugDescription: "only a run card carries a command")
        }
    }
    init(kind: Kind, title: String, then: String, why: String? = nil, need: String? = nil, okLabel: String? = nil,
         open: String? = nil, preview: CardPreview? = nil, run: CardRun? = nil, noLabel: String? = nil) {
        self.kind = kind; self.title = title; self.then = then; self.why = why; self.need = need; self.okLabel = okLabel
        self.open = open; self.preview = preview; self.run = run; self.noLabel = noLabel
    }
}

/// `body.card_files[]`: a reviewed file the card shows, a relay blob (`GET /v1/phone/blobs/<id>`).
struct CardFile: Codable, Equatable, Sendable {
    let blobId: String
    let name: String
    let size: Int
    let sha256: String
    let mime: String
}

// MARK: Verdict (phone -> relay -> workspace)

/// `answer_request.verdict` = message.schema.json `$defs/verdict`. Built by the phone; the workspace alone decides.
struct ReviewVerdict: Codable, Equatable, Sendable {
    enum Word: String, Codable, Sendable { case ok, no, talk }
    /// `duration` is sent in whole seconds (contracts/msgsig.md, Numbers with a fraction).
    struct Voice: Codable, Equatable, Sendable {
        let blobId: String; var transcript: String; var lang: String; var duration: Double
        func encode(to e: Encoder) throws {
            var c = e.container(keyedBy: CodingKeys.self)
            try c.encode(blobId, forKey: .blobId); try c.encode(transcript, forKey: .transcript); try c.encode(lang, forKey: .lang)
            try c.encode(WireNumber.whole(duration), forKey: .duration)
        }
    }
    struct Words: Codable, Equatable, Sendable { var text: String? = nil; var voice: [Voice]? = nil }
    /// The spot is sent as `x_e6` / `y_e6` (whole millionths) and read in that form or as `x` / `y`; never both.
    struct Pin: Equatable, Sendable { var n: Int; var on: String? = nil; var x: Double; var y: Double; var text: String? = nil }
    /// A voice recording, picture or file the person added (a phone upload; ORCH-444). Filled in from the Outbox item when it is sent.
    struct File: Codable, Equatable, Sendable {
        let blobId: String; let kind: MessageAttachment.Kind; let name: String; let size: Int; let mime: String; var duration: Double? = nil
        func encode(to e: Encoder) throws {
            var c = e.container(keyedBy: CodingKeys.self)
            try c.encode(blobId, forKey: .blobId); try c.encode(kind, forKey: .kind); try c.encode(name, forKey: .name)
            try c.encode(size, forKey: .size); try c.encode(mime, forKey: .mime)
            try c.encodeIfPresent(duration.map(WireNumber.whole), forKey: .duration)
        }
    }
    struct Note: Codable, Equatable, Sendable { var changes: [String]? = nil; var words: Words? = nil; var files: [File]? = nil; var pins: [Pin]? = nil }
    var verdict: Word
    var picked: String? = nil
    var digest: String
    var note: Note? = nil

    /// The compact UTF-8 JSON size the relay checks (<= 8192).
    var wireBytes: Int { (try? JSONCoding.encoder.encode(self).count) ?? Int.max }
    /// Same rules as the relay (`422 invalid`), so a bad verdict never enters the Outbox.
    var isValid: Bool {
        guard digest.range(of: "^[0-9a-f]{64}$", options: .regularExpression) != nil, wireBytes <= ReviewCardLimits.maxVerdictBytes else { return false }
        if let p = picked, p.range(of: "^[A-Za-z0-9]{1,8}$", options: .regularExpression) == nil { return false }
        if verdict == .no, picked != nil { return false }
        if verdict == .talk {
            // talk needs words, changes or pins
            let n = note
            let has = !(n?.changes ?? []).isEmpty || !(n?.words?.text ?? "").isEmpty || !(n?.words?.voice ?? []).isEmpty || !(n?.pins ?? []).isEmpty
                || !(n?.files ?? []).isEmpty
            if !has { return false }
        }
        if let n = note {
            if (n.changes ?? []).count > 20 || (n.changes ?? []).contains(where: { $0.count > 500 }) { return false }
            if (n.words?.text?.count ?? 0) > 2000 || (n.words?.voice?.count ?? 0) > 3 { return false }
            if (n.files ?? []).count > ReviewCardLimits.maxAnswerFiles
                || (n.files ?? []).contains(where: { $0.name.isEmpty || $0.name.count > 120 || $0.size < 1 || $0.size > SendRequest.maxBlobBytes || ($0.duration ?? 0) > 600 }) { return false }
            if (n.pins ?? []).count > 30 || (n.pins ?? []).contains(where: { !(0...1).contains($0.x) || !(0...1).contains($0.y) || ($0.text?.count ?? 0) > 500 || ($0.on?.count ?? 0) > 120 }) { return false }
        }
        return true
    }
}
extension ReviewVerdict.Pin: Codable {
    enum CodingKeys: String, CodingKey { case n, on, x, y, xE6, yE6, text }
    init(from d: Decoder) throws {
        let c = try d.container(keyedBy: CodingKeys.self)
        n = try c.decode(Int.self, forKey: .n); on = try c.decodeIfPresent(String.self, forKey: .on)
        let (px, py) = try Spot.decode(c, x: .x, y: .y, xE6: .xE6, yE6: .yE6)
        guard let px, let py else {
            throw DecodingError.dataCorruptedError(forKey: .xE6, in: c, debugDescription: "A pin needs its spot.")
        }
        x = px; y = py
        text = try c.decodeIfPresent(String.self, forKey: .text)
    }
    func encode(to e: Encoder) throws {
        var c = e.container(keyedBy: CodingKeys.self)
        try c.encode(n, forKey: .n); try c.encodeIfPresent(on, forKey: .on)
        try c.encode(WireNumber.e6(x), forKey: .xE6); try c.encode(WireNumber.e6(y), forKey: .yE6)
        try c.encodeIfPresent(text, forKey: .text)
    }
}
typealias PendingVerdict = ReviewVerdict

// MARK: Result (workspace -> phone)

/// `body.review_result` of a text to the answering phone (reply_to = the question). Never shown in chat; = the phone's "Received".
struct ReviewResult: Codable, Sendable, Equatable {
    let result: String          // applied | changed | refused | decided
    var summary: String? = nil
    var reason: String? = nil   // needs_person | invalid | unavailable (with refused)
    static let known: Set<String> = ["applied", "changed", "refused", "decided"]
}
