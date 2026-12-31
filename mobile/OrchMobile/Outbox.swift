import CryptoKit
import Foundation
import Observation
import os

// MARK: Drafts (what a composer hands over)

/// Where a message goes. `newTopic` = no ticket, no `general`: the workspace starts a ticket and acks it with `reply_to`.
enum SendTarget: Hashable, Sendable {
    case general(workspace: String)
    case topic(workspace: String, ticket: String)
    case newTopic(workspace: String)

    var workspace: String {
        switch self { case .general(let w), .newTopic(let w): w; case .topic(let w, _): w }
    }
    var ticket: String? { if case .topic(_, let t) = self { t } else { nil } }
    var isGeneral: Bool { if case .general = self { true } else { false } }
}

/// A local file the person picked or recorded. The Outbox copies it, so the caller may delete its own copy.
struct DraftFile: Sendable, Equatable {
    var url: URL
    var kind: MessageAttachment.Kind
    var name: String
    var mime: String
    var duration: Double? = nil
}
struct DraftVoice: Sendable, Equatable {
    var url: URL
    var duration: Double
    var transcript: String
    var lang: String
    var langSource: VoiceMemo.LangSource
    /// The words are still being written down (ORCH-3434): the bubble shows at once, the item waits until they are in.
    var writing: Bool = false
}
struct DraftPin: Sendable, Equatable {
    var n: Int
    var anchor: Anchor
    var text: String? = nil
    var voiceFile: URL? = nil
    var transcript: String? = nil
}
struct DraftFeedback: Sendable, Equatable {
    var artifactId: String
    var artifactRev: String
    var verdict: Feedback.Verdict
    var pins: [DraftPin] = []
}
/// Everything one outgoing message can carry. At least one field must be set (SendRequest.validate()).
/// ORCH-3550: a password or token the person chose to keep as a key for the workspace. The value never goes into
/// the saved outbox (only its name does): it waits in `KeyCarry`, in memory, until the message is sent.
struct KeptKey: Sendable, Equatable {
    let name: String
    let value: String
}

/// The values of kept keys waiting to be sent, by `client_id`, in memory only: a restart of the app forgets them, and
/// the message then says "Not sent: type the key again" instead of going without its key.
final class KeyCarry: @unchecked Sendable {
    static let shared = KeyCarry()
    private let lock = NSLock()
    private var held: [String: KeptKey] = [:]
    func put(_ clientId: String, _ key: KeptKey) { lock.lock(); held[clientId] = key; lock.unlock() }
    func get(_ clientId: String) -> KeptKey? { lock.lock(); defer { lock.unlock() }; return held[clientId] }
    func drop(_ clientId: String) { lock.lock(); held[clientId] = nil; lock.unlock() }
    /// An envelope whose signed bytes carry a kept key is never kept on the phone (the value would be saved with it).
    static func withoutKeptKey(_ env: SignedEnvelope?) -> SignedEnvelope? {
        guard let env else { return nil }
        guard let e = try? MessageSignature.readEnvelope(env.wire) else { return nil }   // unreadable: never kept
        return Data(e.signed).range(of: Data("\"keep_key\"".utf8)) == nil ? env : nil
    }
}

struct MessageDraft: Sendable, Equatable {
    var text: String? = nil
    /// ORCH-3550: sent signed in `ext.keep_key`; the text already says `[key <name>]` where the value was.
    var keptKey: KeptKey? = nil
    var files: [DraftFile] = []
    var voice: DraftVoice? = nil
    var location: LocationShare? = nil
    var feedback: DraftFeedback? = nil
    var replyTo: String? = nil
    var humanReview: Bool? = nil
    /// Workspaces tagged with @ in a ticket chat (`team.mentions`, ORCH-1175; draft A @ picker, ORCH-2537).
    var mentions: [String] = []
    init(text: String? = nil, files: [DraftFile] = [], voice: DraftVoice? = nil, location: LocationShare? = nil, feedback: DraftFeedback? = nil, replyTo: String? = nil, humanReview: Bool? = nil) {
        self.humanReview = humanReview
        self.text = text; self.files = files; self.voice = voice; self.location = location; self.feedback = feedback; self.replyTo = replyTo
    }
}

// MARK: Persisted item

/// A file waiting in the outbox folder; `blobId` is set once it is uploaded (so a restart never uploads it twice).
struct PendingFile: Codable, Sendable, Equatable {
    var file: String                      // name inside the item's folder
    var kind: MessageAttachment.Kind
    var name: String
    var mime: String
    var size: Int
    var duration: Double? = nil
    var blobId: String? = nil
}
struct PendingVoice: Codable, Sendable, Equatable {
    var file: PendingFile
    var transcript: String
    var lang: String
    var langSource: VoiceMemo.LangSource
    /// true while the words are being written down (ORCH-3434): not sent until `fillTranscript`; nil once they are in.
    var writing: Bool? = nil
}
struct PendingPin: Codable, Sendable, Equatable {
    var n: Int
    var anchor: Anchor
    var text: String? = nil
    var voice: PendingFile? = nil
    var transcript: String? = nil
}
struct PendingFeedback: Codable, Sendable, Equatable {
    var artifactId: String
    var artifactRev: String
    var verdict: Feedback.Verdict
    var pins: [PendingPin]
}

struct OutboxItem: Codable, Sendable, Equatable, Identifiable {
    enum Kind: String, Codable, Sendable { case send, answer }
    /// The UUID every retry carries (`client_id`).
    let clientId: String
    let phone: String
    let kind: Kind
    let workspace: String
    let createdAt: String
    var ticket: String? = nil
    var general: Bool = false
    var humanReview: Bool? = nil
    var replyTo: String? = nil
    var mentions: [String]? = nil
    var text: String? = nil
    /// ORCH-3550: the name of a key kept with this message; its value waits in `KeyCarry` (never saved here).
    var keyName: String? = nil
    var files: [PendingFile] = []
    var voice: PendingVoice? = nil
    var location: LocationShare? = nil
    var feedback: PendingFeedback? = nil
    // answers
    var questionMessageId: String? = nil
    var answer: String? = nil
    /// Review stack swipe: sent as `verdict` with the plain `answer` summary. Such an item stays after the relay stored it
    /// (`sentMessageId`) until the workspace's review_result arrives (`reconcile`), so the phone can show Received / Changed / Refused.
    var verdict: PendingVerdict? = nil
    /// The workspace's newest result for this question when the swipe was queued ("" = none yet): only a result after
    /// that one closes this answer (`reconcile`). Both times are the workspace's, so a phone clock that runs ahead of
    /// the computer's cannot keep the answer here for good. Nil: queued without the list (and by older versions).
    var resultBefore: String? = nil
    /// The person discarded the question (ORCH-3336): sent as `discard: true`. nil on every other answer.
    var discard: Bool? = nil
    /// The question this answer is for, as the workspace signed it (ORCH-1204): the signed answer names its
    /// `question_id` and the SHA-256 of its signed bytes. Nil for an unsigned question (the answer goes unsigned).
    var questionEnvelope: SignedEnvelope? = nil
    var questionId: String? = nil
    var questionTicket: String? = nil
    // An answer in own words with files (ORCH-6312): a `send` item with the files and this answer, queued in one write.
    /// client_id of the message with its files, until the relay stored that one: the answer leaves only then.
    var after: String? = nil
    /// The words as typed ("" = files alone); nil on an answer without files. They go back to the message box when the
    /// question closed before the answer got there.
    var typedWords: String? = nil
    /// The answer to a feed question (§12.3), built once, so a retry sends the very same message. Nil: `answer` to an older question.
    var feedAnswer: JSONValue? = nil
    // progress
    /// The relay stored it (first tick). The item stays until `/messages` lists it, so a restart in between never sends twice.
    var sentMessageId: String? = nil
    /// ORCH-2126: the answer's POST went out and its reply did not come back (yet): the relay may already hold exactly this body.
    /// Saved before the request leaves, cleared only when the relay refused it for sure or the phone never reached it.
    /// While set the answer is final: a retry resends the same client_id and body (the relay answers a known client_id as a duplicate).
    var mayBeStored: Bool? = nil
    /// A permanent refusal (4xx): shown as "Not sent"; `retry` clears it.
    var failure: String? = nil
    var attempts: Int = 0
    /// Status of the refusal in `failure` (so `retry` knows whether a blob has to be uploaded again).
    var failureStatus: Int? = nil
    /// 408 / 429 / 503: the relay is busy. The item stays queued and is not tried again before this time (ISO).
    var retryAfter: String? = nil
    var throttleCount: Int? = nil
    /// An extra take of a new topic whose workspace has not acked the first message yet: client_id of that first message.
    /// ORCH-3546: it waits only until the relay stored that first message (`joinMessageId`), then goes with `join` and
    /// `reply_to` = that id, in the first message's lane; when the ticket is known first (`resolveJoins`) it goes to the ticket.
    var joinAfter: String? = nil
    /// The relay id of the first message of `joinAfter` once the relay stored it (ORCH-3546).
    var joinMessageId: String? = nil

    var id: String { clientId }
    var isNewTopic: Bool { kind == .send && ticket == nil && !general && joinAfter == nil }
    /// A voice memo whose words are still being written down: shown, not sent yet (ORCH-3434).
    var isWritingDown: Bool { voice?.writing == true }
    /// May leave now as far as its topic goes: not an extra take, or its first message is stored on the relay (ORCH-3546);
    /// an answer with files: the relay has them (ORCH-6312).
    var joinReady: Bool { after == nil && (joinAfter == nil || joinMessageId != nil) }
    var isWaiting: Bool { sentMessageId == nil && failure == nil }
    /// A review verdict can still be changed while it only lives on this phone (M4): not stored by the relay yet, and no
    /// request that may have been stored is on its way or unanswered (ORCH-2126).
    var canChangeVerdict: Bool { kind == .answer && verdict != nil && sentMessageId == nil && mayBeStored != true }
    /// Waiting and past its backoff.
    func isDue(now: Date = Date()) -> Bool {
        guard isWaiting else { return false }
        guard let r = retryAfter, let t = ISO8601DateFormatter().date(from: r) else { return true }
        return t <= now
    }
    /// The chat an answer with files belongs to.
    var answerChat: SendTarget { ticket.map { .topic(workspace: workspace, ticket: $0) } ?? .general(workspace: workspace) }
    /// All local files of the item (attachments, voice memo, pin recordings).
    var allFiles: [PendingFile] { files + (voice.map { [$0.file] } ?? []) + (feedback?.pins.compactMap(\.voice) ?? []) }
}

// MARK: Outbox

/// Durable queue of everything the phone writes: texts, voice memos, photos, files, locations, feedback and question answers.
/// queued -> (uploads) -> sent (relay 201, first tick) -> [leaves the outbox once `/messages` lists its client_id].
/// Delivered (second tick) and started/working come from the messages themselves (`ConversationBuilder`).
/// Every retry reuses the item's `client_id`, so the relay never stores a message twice. Survives restarts; one folder per item
/// holds its files. `directory` can be an app group container (see `defaultDirectory`).
/// Writes `outbox.json` off the main actor. `submit` keeps only the newest items while a write is running.
/// Every result says which items it covered, so the Outbox knows which ones really reached the disk (ORCH-2125).
private final class IndexWriter: @unchecked Sendable {
    struct Result: Sendable {
        let seq: Int
        let ids: Set<String>
        let error: String?
        /// A newer state was already waiting when this write ended (its result follows).
        let more: Bool
    }
    static let queue = DispatchQueue(label: "io.severin.orch.outbox-index", qos: .utility)
    private static let log = Logger(subsystem: "io.severin.orch", category: "outbox")
    private let url: URL
    private let lock = NSLock()
    private var pending: [OutboxItem]?
    private var scheduled = false
    private var seq = 0
    private var fault = false
    init(url: URL) { self.url = url }
    /// Tests only: every write fails as if the disk were full.
    var failWrites: Bool {
        get { lock.lock(); defer { lock.unlock() }; return fault }
        set { lock.lock(); fault = newValue; lock.unlock() }
    }
    func submit(_ items: [OutboxItem], result: @escaping @Sendable (Result) -> Void) {
        lock.lock(); pending = items; let start = !scheduled; scheduled = true; lock.unlock()
        guard start else { return }
        Self.queue.async { [self] in
            while true {
                lock.lock()
                guard let next = pending else { scheduled = false; lock.unlock(); return }
                pending = nil; seq += 1; let n = seq, failing = fault; lock.unlock()
                var problem: String?
                do {
                    if failing { throw CocoaError(.fileWriteOutOfSpace) }
                    let d = try JSONEncoder().encode(next)
                    try d.write(to: url, options: [.atomic, .completeFileProtectionUntilFirstUserAuthentication])
                } catch {
                    Self.log.error("outbox save failed: \(error.localizedDescription, privacy: .public)")
                    problem = error.localizedDescription
                }
                lock.lock(); let more = pending != nil; lock.unlock()
                result(Result(seq: n, ids: Set(next.map(\.clientId)), error: problem, more: more))
            }
        }
    }
}

@MainActor @Observable
final class Outbox {
    enum Event: Equatable {
        case sent(clientId: String, messageId: String, duplicate: Bool)
        case answered(clientId: String, questionMessageId: String, answer: String)
        /// The relay refused it for good (not 401/5xx/network). The item stays, marked failed.
        case failed(clientId: String, status: Int, message: String)
        /// Someone else answered first (409).
        case answerTaken(clientId: String, questionMessageId: String, message: String)
        /// The workspace took the question back (409 taken_back): the card goes, `message` is the relay's line.
        case questionTakenBack(clientId: String, questionMessageId: String, message: String)
        case unauthorized
        /// The relay took an answer to a feed question (ORCH-6312).
        case feedAnswered(cardId: String)
        /// The question closed before this answer with files got there (its words are back, `AnswerRoute.closed`).
        case answerClosed(clientId: String)
        /// 408 / 429 / 503: kept queued with a backoff (30 s, doubling, at most 5 min). Show "Try again later".
        case throttled(clientId: String, status: Int)
        /// No network (or a 5xx): everything stays queued, in order.
        case offline
    }

    /// What the outbox asks the app for an answer in own words with files (ORCH-6312).
    struct AnswerRoute {
        /// Sends an answer to a feed question, signed.
        var sendFeed: @MainActor (JSONValue) async throws -> Void = { _ in throw RelayError.network("Not connected.") }
        /// The phone knows that this answer's question is closed.
        var isClosed: @MainActor (OutboxItem) -> Bool = { _ in false }
        /// Both are called before the item leaves the outbox, not at the end of the pass (a big file in another chat can
        /// hold that back for minutes): the question closed first, so the typed words need another place; the relay has
        /// the answer, so the card says so.
        var closed: @MainActor (OutboxItem) -> Void = { _ in }
        var answered: @MainActor (OutboxItem) -> Void = { _ in }
    }

    private(set) var items: [OutboxItem] = []
    let directory: URL
    private(set) var phone: String
    /// Lanes being sent right now (ORCH-3540): a second flush leaves them to the pass that runs them.
    @ObservationIgnored private var busyLanes: Set<String> = []
    /// Items being delivered right now.
    @ObservationIgnored private var inFlight: Set<String> = []
    /// Busy lanes a newer flush wanted: the pass that runs one goes on with it even when that pass itself stopped (the
    /// network may be back), so nothing waits for an unrelated trigger.
    @ObservationIgnored private var wantedLanes: Set<String> = []
    @ObservationIgnored private let fm = FileManager.default

    init(directory: URL, phone: String) {
        self.directory = directory; self.phone = phone
        IndexWriter.queue.sync {}      // a write from an earlier Outbox on this folder must have landed before we read it
        try? fm.createDirectory(at: directory, withIntermediateDirectories: true)
        BackupExclusion.exclude(directory)
        // No owner (not paired, or the pairing could not be read): read nothing, so nothing is dropped as another phone's.
        guard !phone.isEmpty else { return }
        if let d = try? Data(contentsOf: indexURL), let all = try? JSONDecoder().decode([OutboxItem].self, from: d) {
            items = all.filter { $0.phone == phone }
            onDisk = Set(all.map(\.clientId))
            for foreign in all where foreign.phone != phone { removeFolder(foreign.clientId) }   // never send another phone's message
            removeLostFolders(keeping: Set(items.map(\.clientId)))
            if items.count != all.count { save() }
        }
    }

    /// Application Support. The app has the app group since the share spike (ORCH-4003), but the outbox stays where
    /// phones already keep it (an update must not lose waiting messages); the share extension writes its own folder.
    static func defaultDirectory() -> URL {
        FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask)[0].appendingPathComponent("outbox", isDirectory: true)
    }

    private var indexURL: URL { directory.appendingPathComponent("outbox.json") }
    func folder(_ clientId: String) -> URL { directory.appendingPathComponent(clientId, isDirectory: true) }
    func fileURL(_ item: OutboxItem, _ f: PendingFile) -> URL { folder(item.clientId).appendingPathComponent(f.file) }
    private func removeFolder(_ clientId: String) { try? fm.removeItem(at: folder(clientId)) }
    /// Item folders the list does not hold: the copied files of a message whose list write failed (phone full) and
    /// that was never sent again before the app closed, or of a copy the app stopped in. Nothing else removed them
    /// (up to 25 MB a file). Only called with a list that was read: an unreadable one says nothing about what is needed.
    /// Only folders named like a `client_id` go; anything else in the directory is not the outbox's.
    private func removeLostFolders(keeping ids: Set<String>) {
        for name in (try? fm.contentsOfDirectory(atPath: directory.path)) ?? [] where !ids.contains(name) {
            guard name.count == 36, name == name.lowercased(), UUID(uuidString: name) != nil else { continue }
            removeFolder(name)
        }
    }
    private static let log = Logger(subsystem: "io.severin.orch", category: "outbox")
    /// Set when the index could not be written (disk full...): the queue only lives in memory until the next good save.
    private(set) var lastSaveError: String?
    private static let protection = FileProtectionType.completeUntilFirstUserAuthentication
    /// The queue in memory is the truth and updates at once; the index file is written afterwards on a background queue,
    /// coalesced (only the newest state is written when saves come in quick succession), atomic and file-protected as before.
    private func save() {
        writer.submit(items) { [weak self] result in
            Task { @MainActor in self?.saved(result) }
        }
    }
    /// Items the last good index write holds: only these survive a relaunch. Starts with what was read from disk.
    @ObservationIgnored private var onDisk: Set<String> = []
    @ObservationIgnored private var lastResult = 0
    @ObservationIgnored private var saveWaiters: [String: [CheckedContinuation<Bool, Never>]] = [:]
    /// Items whose index write failed when they were queued: kept out of the queue, so they are neither shown nor sent, while
    /// the composer still holds the text. Sending the same draft to the same place again brings the item back with its
    /// `client_id` and copied files; a different draft drops it. One per place.
    @ObservationIgnored private var unsaved: [SendTarget: OutboxItem] = [:]
    private func saved(_ r: IndexWriter.Result) {
        if r.seq > lastResult {
            lastResult = r.seq
            lastSaveError = r.error
            if r.error == nil { onDisk = r.ids }
        }
        for (id, waiters) in saveWaiters {
            let answer: Bool
            if onDisk.contains(id) { answer = true }
            else if item(clientId: id) == nil || (r.error != nil && r.ids.contains(id) && !r.more) { answer = false }
            else { continue }                                   // an older write without it, or a newer one still runs
            saveWaiters[id] = nil
            for w in waiters { w.resume(returning: answer) }
        }
    }
    /// True once an index write that holds the item has reached the disk; false when that write failed. Never blocks the UI.
    func waitUntilSaved(_ clientId: String) async -> Bool {
        if onDisk.contains(clientId) { return true }
        guard item(clientId: clientId) != nil else { return false }
        return await withCheckedContinuation { saveWaiters[clientId, default: []].append($0) }
    }
    /// The index write of a just-queued item failed: take it out of the queue (the composer keeps the text) until the same
    /// draft is sent again. Returns false when it may stay: it reached the disk or the relay in the meantime.
    @discardableResult
    func holdUnsaved(_ clientId: String, target: SendTarget) -> Bool {
        guard let i = items.firstIndex(where: { $0.clientId == clientId }), !onDisk.contains(clientId), items[i].sentMessageId == nil else { return false }
        if let old = unsaved[target], old.clientId != clientId { removeFolder(old.clientId) }
        unsaved[target] = items.remove(at: i)
        save()
        return true
    }
    /// Tests only: make every index write fail, as on a full disk.
    var failIndexWrites: Bool {
        get { writer.failWrites }
        set { writer.failWrites = newValue }
    }
    @ObservationIgnored private lazy var writer = IndexWriter(url: indexURL)
    /// Waits until every queued index write has reached the disk (restore, wipe and tests that read the file).
    /// Writes the queue as it is now (the app is going to the background); `flushWrites` then waits for it.
    func submitCurrentIndex() { save() }
    func flushWrites() { Self.flushAllWrites() }
    nonisolated static func flushAllWrites() { IndexWriter.queue.sync {} }

    // MARK: Enqueue

    /// Queue a message. Files are copied into the item's folder. Throws `SendRequest.Problem` for an empty or invalid message.
    @discardableResult
    func enqueue(_ draft: MessageDraft, to target: SendTarget, joinAfter: String? = nil, now: Date = Date()) throws -> OutboxItem {
        if let held = unsaved.removeValue(forKey: target) {
            if joinAfter == held.joinAfter, Self.same(held, draft) { items.append(held); save(); return held }   // the same message again
            removeFolder(held.clientId)
        }
        let item = try made(draft, to: target, joinAfter: joinAfter, now: now)
        items.append(item); save()
        return item
    }

    /// The item of a draft with its files copied in, not queued yet.
    private func made(_ draft: MessageDraft, to target: SendTarget, joinAfter: String? = nil, now: Date) throws -> OutboxItem {
        let clientId = UUID().uuidString.lowercased()
        var item = OutboxItem(clientId: clientId, phone: phone, kind: .send, workspace: target.workspace,
                              createdAt: ISO8601DateFormatter().string(from: now), ticket: target.ticket, general: target.isGeneral, replyTo: draft.replyTo)
        let text = draft.text?.trimmingCharacters(in: .whitespacesAndNewlines)
        item.text = (text?.isEmpty ?? true) ? nil : text
        item.joinAfter = joinAfter
        item.humanReview = item.isNewTopic ? draft.humanReview : nil
        item.mentions = target.ticket != nil && item.text != nil && !draft.mentions.isEmpty ? Array(draft.mentions.prefix(7)) : nil
        item.location = draft.location
        if let k = draft.keptKey { item.keyName = k.name }
        try fm.createDirectory(at: folder(clientId), withIntermediateDirectories: true, attributes: [.protectionKey: Self.protection])
        do {
            var n = 0
            func copy(_ url: URL, kind: MessageAttachment.Kind, name: String, mime: String, duration: Double?) throws -> PendingFile {
                n += 1
                return try copyIn(url, clientId: clientId, n: n, kind: kind, name: name, mime: mime, duration: duration)
            }
            item.files = try draft.files.map { try copy($0.url, kind: $0.kind, name: $0.name, mime: $0.mime, duration: $0.duration) }
            if let v = draft.voice {
                item.voice = PendingVoice(file: try copy(v.url, kind: .voice, name: "voice.m4a", mime: "audio/m4a", duration: v.duration),
                                          transcript: v.transcript, lang: v.lang, langSource: v.langSource, writing: v.writing ? true : nil)
            }
            if let f = draft.feedback {
                item.feedback = PendingFeedback(artifactId: f.artifactId, artifactRev: f.artifactRev, verdict: f.verdict, pins: try f.pins.map { p in
                    PendingPin(n: p.n, anchor: p.anchor, text: p.text,
                               voice: try p.voiceFile.map { try copy($0, kind: .voice, name: "pin-\(p.n).m4a", mime: "audio/m4a", duration: nil) }, transcript: p.transcript)
                })
            }
            try Self.request(for: item, dummy: true).validate()
        } catch { removeFolder(clientId); throw error }
        if let k = draft.keptKey { KeyCarry.shared.put(clientId, k) }   // memory only, before the item can be sent
        return item
    }

    /// An answer in own words with its files (ORCH-6312): a message with the files in the question's chat, and the answer
    /// that names them. Both are queued in one write, so after a restart both are there or neither is; the answer leaves
    /// once the relay has the files. `typed`: the words as the person wrote them. `feed`: the message to a feed question,
    /// else `question` is the older kind. Throws when an answer to this question is already on its way.
    func enqueueAnswer(to questionId: String, question: Question? = nil, feed: JSONValue? = nil, answer: String, typed: String,
                       files: [DraftFile], in target: SendTarget, now: Date = Date()) throws -> OutboxItem {
        guard liveAnswer(to: questionId) == nil else { throw AnswerOnItsWay() }
        let first = try made(MessageDraft(files: files), to: target, now: now)
        var item = OutboxItem(clientId: feed?["answer"]?["client_id"]?.string ?? UUID().uuidString.lowercased(), phone: phone, kind: .answer,
                              workspace: question?.message.from ?? target.workspace, createdAt: first.createdAt, ticket: target.ticket,
                              general: target.isGeneral, questionMessageId: questionId, answer: answer)
        item.after = first.clientId; item.typedWords = typed; item.feedAnswer = feed
        if let question { Self.remember(question, in: &item) }
        items += [first, item]; save()
        return item
    }
    struct AnswerOnItsWay: LocalizedError { var errorDescription: String? { "Your chosen answer is being sent." } }
    /// The answer that waits for the files of this message.
    private func answer(after clientId: String) -> OutboxItem? { items.first { $0.after == clientId } }
    /// The write of a just-queued answer with files failed: both go and the composer keeps everything. False when they may
    /// stay: they reached the disk, or the files are already on their way.
    func dropUnsaved(answer clientId: String) -> Bool {
        guard let files = item(clientId: clientId)?.after, !onDisk.contains(clientId), !inFlight.contains(files) else { return false }
        discard(clientId)
        return true
    }

    /// Whether a held item is the draft sent again (same words, reply, place, attachments by name and size, voice, feedback).
    private static func same(_ item: OutboxItem, _ draft: MessageDraft) -> Bool {
        let text = draft.text?.trimmingCharacters(in: .whitespacesAndNewlines)
        func size(_ url: URL) -> Int? { (try? FileManager.default.attributesOfItem(atPath: url.path)[.size] as? Int) ?? nil }
        guard item.keyName == nil, draft.keptKey == nil else { return false }   // a kept key is never matched: its value is not saved
        guard item.text == ((text?.isEmpty ?? true) ? nil : text), item.replyTo == draft.replyTo, item.location == draft.location,
              item.humanReview == (item.isNewTopic ? draft.humanReview : nil),
              item.files.map({ [$0.name, "\($0.size)"] }) == draft.files.map({ [$0.name, "\(size($0.url) ?? -1)"] }),
              item.voice?.transcript == draft.voice?.transcript, item.voice?.file.duration == draft.voice?.duration,
              item.voice?.file.size == draft.voice.flatMap({ size($0.url) }) else { return false }
        guard let f = draft.feedback else { return item.feedback == nil }
        guard let g = item.feedback else { return false }
        return f.artifactId == g.artifactId && f.artifactRev == g.artifactRev && f.verdict == g.verdict
            && f.pins.map { [String($0.n), $0.text ?? "", $0.transcript ?? ""] } == g.pins.map { [String($0.n), $0.text ?? "", $0.transcript ?? ""] }
    }

    /// Copies one picked or recorded file into the item's folder as file number `n` (`tag`: part of the name, so a
    /// replacement never reuses an older copy's name). Throws for an empty file or one over 25 MB.
    private func copyIn(_ url: URL, clientId: String, n: Int, tag: String = "", kind: MessageAttachment.Kind, name: String, mime: String, duration: Double?) throws -> PendingFile {
        let local = "\(n)-" + tag + Self.safeFileName(name)
        let dest = folder(clientId).appendingPathComponent(local)
        try fm.copyItem(at: url, to: dest)
        try? fm.setAttributes([.protectionKey: Self.protection], ofItemAtPath: dest.path)    // same protection as the index
        let size = (try fm.attributesOfItem(atPath: dest.path)[.size] as? Int) ?? 0
        guard size > 0, size <= SendRequest.maxBlobBytes else { throw SendRequest.Problem.attachmentTooBig }
        return PendingFile(file: local, kind: kind, name: name, mime: mime, size: size, duration: duration)
    }

    /// Copies the files of a review answer into the item's folder under new names. The caller removes the old copies
    /// once the new answer is stored; when a copy fails only the new ones go and the old answer stays whole.
    /// Throws `VerdictProblem.invalid`.
    private func answerFiles(_ files: [DraftFile], clientId: String) throws -> [PendingFile] {
        guard !files.isEmpty else { return [] }
        guard files.count <= ReviewCardLimits.maxAnswerFiles else { throw VerdictProblem.invalid }
        let tag = String(UUID().uuidString.prefix(8)).lowercased() + "-"
        var done: [PendingFile] = []
        do {
            try fm.createDirectory(at: folder(clientId), withIntermediateDirectories: true, attributes: [.protectionKey: Self.protection])
            for (i, f) in files.enumerated() {
                done.append(try copyIn(f.url, clientId: clientId, n: i + 1, tag: tag, kind: f.kind, name: f.name, mime: f.mime, duration: f.duration))
            }
            return done
        } catch {
            for f in done { try? fm.removeItem(at: folder(clientId).appendingPathComponent(f.file)) }
            try? fm.removeItem(at: folder(clientId).appendingPathComponent("\(done.count + 1)-" + tag + Self.safeFileName(files[done.count].name)))
            throw VerdictProblem.invalid
        }
    }

    /// The verdict as the relay gets it: the item's files (uploaded, or `dummy` ids for the size check) in `note.files`.
    nonisolated static func wireVerdict(_ verdict: PendingVerdict, files: [PendingFile], dummy: Bool = false) -> PendingVerdict {
        guard !files.isEmpty else { return verdict }
        var v = verdict
        var note = v.note ?? ReviewVerdict.Note()
        note.files = files.map { f in
            ReviewVerdict.File(blobId: f.blobId ?? (dummy ? "b_" + String(repeating: "0", count: 16) : ""), kind: f.kind,
                               name: String(f.name.prefix(120)), size: f.size, mime: f.mime, duration: f.duration)
        }
        v.note = note
        return v
    }

    /// What a signed answer needs of its question (ORCH-1204): kept with the item, so a retry after a restart signs the same.
    nonisolated static func remember(_ question: Question, in item: inout OutboxItem) {
        item.questionEnvelope = question.message.envelope
        item.questionId = question.message.body.questionId
        item.questionTicket = question.message.ticket
    }

    /// The answer already queued for this question, if it still counts. A refused one (ORCH-3694: "Not sent", the card is
    /// open again) that the relay surely never stored is dropped, so a new answer to the question can take its place.
    private func liveAnswer(to questionId: String) -> OutboxItem? {
        guard let existing = items.first(where: { $0.kind == .answer && $0.questionMessageId == questionId }) else { return nil }
        guard existing.failure != nil, existing.mayBeStored != true, existing.sentMessageId == nil else { return existing }
        discard(existing.clientId)
        return nil
    }

    /// Queue an answer to a question. The same `client_id` is used on every retry; one answer per question is queued.
    /// A refused earlier answer is replaced (new `client_id`).
    @discardableResult
    func enqueueAnswer(question: Question, answer: String, discard: Bool = false, now: Date = Date()) -> OutboxItem {
        if let existing = liveAnswer(to: question.id) { return existing }
        var item = OutboxItem(clientId: UUID().uuidString.lowercased(), phone: phone, kind: .answer, workspace: question.message.from,
                              createdAt: ISO8601DateFormatter().string(from: now), questionMessageId: question.id, answer: answer)
        if discard { item.discard = true }
        Self.remember(question, in: &item)
        items.append(item); save()
        return item
    }

    /// The message could not be saved on this phone (disk full...). Nothing was queued; the composer keeps it.
    enum SaveProblem: LocalizedError, Equatable {
        case notSaved
        var errorDescription: String? { "Couldn't save this message on your phone. Free up some space, then tap Send again." }
    }

    /// Why a swipe on a review card cannot be queued.
    enum VerdictProblem: Error, Equatable {
        /// The verdict breaks the contract rules (digest, size, picked, talk without words): the relay would refuse it.
        case invalid
        /// The relay already has this answer: it can no longer be changed (M4).
        case alreadySent
    }

    /// Queue a review card swipe. The same `client_id` is used on every retry; one answer per question is queued.
    /// `answer` is the plain summary line for old readers (contract). `files`: voice recordings, pictures and files added to the answer
    /// (copied; uploaded before the answer is sent). Throws `VerdictProblem`; nothing is queued then.
    /// `known`: the messages the phone lists now. The newest result among them for this question is remembered, so
    /// only a later one closes the answer (`reconcile`).
    @discardableResult
    func enqueueAnswer(question: Question, answer: String, verdict: PendingVerdict, files: [DraftFile] = [], known: [PhoneMessage]? = nil,
                       now: Date = Date()) throws -> OutboxItem {
        if let existing = liveAnswer(to: question.id) { return existing }
        let clientId = UUID().uuidString.lowercased()
        let pending = try answerFiles(files, clientId: clientId)
        do { try Self.checkVerdict(Self.wireVerdict(verdict, files: pending, dummy: true), for: question) } catch { removeFolder(clientId); throw error }
        var item = OutboxItem(clientId: clientId, phone: phone, kind: .answer, workspace: question.message.from,
                              createdAt: ISO8601DateFormatter().string(from: now), questionMessageId: question.id, answer: answer, verdict: verdict)
        Self.remember(question, in: &item)
        item.files = pending
        item.resultBefore = known.map { Self.newestResult(for: question, in: $0) }
        items.append(item); save()
        return item
    }

    /// When the question's own workspace last sent a result for it ("" = never), by that workspace's clock.
    nonisolated static func newestResult(for question: Question, in messages: [PhoneMessage]) -> String {
        messages.filter { $0.message.body.isReviewResult && $0.message.replyTo == question.id && $0.message.from == question.message.from }
            .map(\.message.createdAt).max() ?? ""
    }

    /// Change a swipe that has not left the Outbox yet (M4). After the relay stored it the answer is final: `.alreadySent`.
    /// The new answer's `files` replace the old ones (none for a plain right or left swipe).
    @discardableResult
    func changeVerdict(question: Question, answer: String, verdict: PendingVerdict, files: [DraftFile] = [], known: [PhoneMessage]? = nil) throws -> OutboxItem {
        guard let i = items.firstIndex(where: { $0.kind == .answer && $0.questionMessageId == question.id && $0.verdict != nil }) else { throw VerdictProblem.invalid }
        guard items[i].canChangeVerdict else { throw VerdictProblem.alreadySent }
        let dummies = files.enumerated().map { n, f in PendingFile(file: "\(n)", kind: f.kind, name: f.name, mime: f.mime, size: 1, duration: f.duration) }
        try Self.checkVerdict(Self.wireVerdict(verdict, files: dummies, dummy: true), for: question)
        let old = items[i].files
        items[i].files = try answerFiles(files, clientId: items[i].clientId)    // the old answer stays whole when this throws
        for f in old { try? fm.removeItem(at: folder(items[i].clientId).appendingPathComponent(f.file)) }
        items[i].answer = answer; items[i].verdict = verdict; items[i].failure = nil; items[i].failureStatus = nil
        items[i].retryAfter = nil; items[i].throttleCount = nil
        if let known { items[i].resultBefore = Self.newestResult(for: question, in: known) }   // it has not left yet: all of them are older
        save()
        return items[i]
    }

    nonisolated static func checkVerdict(_ verdict: PendingVerdict, for question: Question) throws {
        guard let digest = question.message.body.digest, verdict.digest == digest, verdict.isValid else { throw VerdictProblem.invalid }
        if let picked = verdict.picked, case .options(let o)? = question.message.body.card?.preview, !o.contains(where: { $0.id == picked }) { throw VerdictProblem.invalid }
        // ORCH-860: Run it now only where the computer allowed it on the phone (orch's own commands); the computer checks again
        if verdict.verdict == .ok, let card = question.message.body.card, card.kind == .run, card.run?.runsHere != true { throw VerdictProblem.invalid }
    }

    // MARK: Manage

    func item(clientId: String) -> OutboxItem? { items.first { $0.clientId == clientId } }

    /// The words of a voice memo that was shown at once (ORCH-3434): the item can go now. Returns false when it is gone.
    @discardableResult
    func fillTranscript(_ clientId: String, transcript: String, lang: String, langSource: VoiceMemo.LangSource) -> Bool {
        guard let i = items.firstIndex(where: { $0.clientId == clientId }), items[i].voice != nil else { return false }
        items[i].voice?.transcript = transcript; items[i].voice?.lang = lang; items[i].voice?.langSource = langSource
        items[i].voice?.writing = nil
        save(); return true
    }
    /// Drops an item and its files. Extra voice takes waiting for it (`joinAfter`) go with it: their topic will never
    /// exist, so they could never be sent (ORCH-3698). An answer and its files that have not left go together (ORCH-6312).
    func discard(_ clientId: String) {
        let gone = Set([clientId] + items.filter { $0.joinAfter == clientId || $0.after == clientId }.map(\.clientId) + [item(clientId: clientId)?.after].compactMap { $0 })
        for id in gone { KeyCarry.shared.drop(id) }
        items.removeAll { gone.contains($0.clientId) }
        for id in gone { removeFolder(id) }
        save()
    }
    /// Try a refused message again (same client_id). An answer and its files are tried together (ORCH-6312).
    func retry(_ clientId: String) {
        guard let asked = item(clientId: clientId) else { return }
        for i in items.indices where [clientId, asked.after].contains(items[i].clientId) || items[i].after == clientId {
            // A refusal about a blob (404 not found / 422 size): the upload may be gone, so every file goes up again.
            if items[i].failureStatus == 404 || items[i].failureStatus == 422 { Self.clearBlobIds(&items[i]) }
            items[i].failure = nil; items[i].failureStatus = nil; items[i].retryAfter = nil; items[i].throttleCount = nil
        }
        save()
    }
    /// A server from before ORCH-6736 does not take an answer to a line that came on the one feed, where a group's lines
    /// are. Its own words are for programs ("`reply_to` must be ..."): this says what to do.
    nonisolated static func refusal(_ status: Int, _ message: String, answers: Bool) -> String {
        guard status == 422, answers, message.hasPrefix("`reply_to`") else { return message }
        return "Your server does not know the message you answer. Ask its admin to update it, then try again."
    }
    /// Refused: the message is marked, and so is the answer that waits for its files. The event names the answer then.
    private func refuse(_ id: String, status: Int, message: String) -> Event {
        let waiting = answer(after: id)?.clientId
        for i in items.indices where [id, waiting].contains(items[i].clientId) { items[i].failure = message; items[i].failureStatus = status }
        save()
        return .failed(clientId: waiting ?? id, status: status, message: message)
    }
    /// Sign-out: nothing may stay for the next person.
    func wipe() {
        // the values of kept keys wait in memory (KeyCarry): they go with the items they were typed for
        for id in items.map(\.clientId) + unsaved.values.map(\.clientId) { KeyCarry.shared.drop(id) }
        items = []; unsaved = [:]
        flushWrites()
        do { try fm.removeItem(at: directory) } catch { Self.log.error("outbox wipe failed: \(error.localizedDescription, privacy: .public)") }
        do { try fm.createDirectory(at: directory, withIntermediateDirectories: true) } catch { Self.log.error("outbox recreate failed: \(error.localizedDescription, privacy: .public)") }
        BackupExclusion.exclude(directory)
    }

    /// Items the relay now lists (by `client_id`) are done: drop them and their files. Call after every `/messages` load.
    func reconcile(with messages: [PhoneMessage]) {
        let known = Set(messages.compactMap { $0.clientId ?? $0.message.body.clientId })
        // A stored review answer is done once the workspace's result for its question is listed (the result text itself stays in the list).
        // Matched as (workspace, question) pairs: a result from another workspace never closes this answer.
        // Only a result newer than the answer counts: an older "changed" result must not close a fresh answer.
        // "Newer" is told by the workspace's own clock where the answer knows it: a result after the newest one listed
        // when the swipe was queued (`resultBefore`). The phone's clock is not compared with the computer's then: a
        // phone a few seconds ahead kept every answer here for good, and a "changed" card never came back.
        var resulted: [String: String] = [:]   // "workspace|question" -> newest result time
        for m in messages where m.message.body.isReviewResult {
            guard let q = m.message.replyTo else { continue }
            let k = "\(m.message.from)|\(q)"
            if (resulted[k] ?? "") < m.message.createdAt { resulted[k] = m.message.createdAt }
        }
        let done = items.filter {
            ($0.kind == .send && known.contains($0.clientId))
                || ($0.kind == .answer && $0.verdict != nil && ($0.sentMessageId != nil || $0.mayBeStored == true)
                    && Self.closes(resulted["\($0.workspace)|\($0.questionMessageId ?? "")"], $0))
        }
        guard !done.isEmpty else { return }
        for d in done { removeFolder(d.clientId) }
        for i in items.indices where done.contains(where: { $0.clientId == items[i].after }) { items[i].after = nil }   // its files are there
        items.removeAll { i in done.contains { $0.clientId == i.clientId } }
        save()
    }

    /// Does the newest listed result (its time; nil = none) come after this answer?
    nonisolated static func closes(_ result: String?, _ item: OutboxItem) -> Bool {
        guard let result else { return false }
        if let before = item.resultBefore { return result > before }
        return result >= item.createdAt   // queued without the list: the phone's clock is all there is
    }

    // MARK: Flush

    /// Wire request of an answer item: `answer` (plain summary) plus the optional `verdict`.
    nonisolated static func answerRequest(for item: OutboxItem) -> AnswerRequest {
        AnswerRequest(questionMessageId: item.questionMessageId ?? "", answer: item.answer ?? "", clientId: item.clientId,
                      verdict: item.verdict.map { wireVerdict($0, files: item.files) },
                      discard: item.discard == true && item.verdict == nil ? true : nil)
    }

    /// Wire request of an item. Needs every blob id (`dummy` = placeholder ids, for validation only).
    nonisolated static func request(for item: OutboxItem, dummy: Bool = false) throws -> SendRequest {
        func blob(_ f: PendingFile) throws -> String {
            if let b = f.blobId { return b }
            if dummy { return "b_" + String(repeating: "0", count: 16) }
            throw SendRequest.Problem.nothingToSend
        }
        var r = SendRequest(to: item.workspace, clientId: item.clientId, text: item.text, ticket: item.ticket,
                            general: item.general ? true : nil, replyTo: item.replyTo)
        r.humanReview = item.isNewTopic ? item.humanReview : nil
        // ORCH-3546: an extra take whose first message the relay stored goes with it before the ack (join + reply_to)
        if item.ticket == nil, !item.general, item.joinAfter != nil, let first = item.joinMessageId { r.join = true; r.replyTo = first }
        if let m = item.mentions, !m.isEmpty { r.team = TeamChoice(mentions: m) }
        if !item.files.isEmpty {
            r.attachments = try item.files.map { MessageAttachment(blobId: try blob($0), kind: $0.kind, name: $0.name, size: $0.size, mime: $0.mime, duration: $0.duration) }
        }
        if let v = item.voice { r.voice = VoiceMemo(blobId: try blob(v.file), transcript: v.transcript, lang: v.lang, langSource: v.langSource) }
        r.location = item.location
        if let f = item.feedback {
            r.feedback = Feedback(artifactId: f.artifactId, artifactRev: f.artifactRev, verdict: f.verdict, pins: try f.pins.map {
                Pin(n: $0.n, anchor: $0.anchor, text: $0.text, voiceBlobId: try $0.voice.map(blob), transcript: $0.transcript)
            })
        }
        return r
    }

    /// Files bigger than this (not uploaded yet) send beside the rest, so a video never holds a quick ticket (ORCH-3540).
    nonisolated static let bigUploadBytes = 1_000_000

    /// The order an item keeps (ORCH-3540): messages to one ticket (or one General) go one after the other; every new
    /// topic and every answer is a lane of its own, so it never waits behind another ticket's upload.
    nonisolated static func lane(of item: OutboxItem) -> String {
        if item.kind == .answer && item.typedWords == nil { return "a|" + item.clientId }   // one with files goes right after them (ORCH-6312)
        if let t = item.ticket { return "t|\(item.workspace)|\(t)" }
        if item.general { return "g|" + item.workspace }
        if let first = item.joinAfter { return "n|" + first }   // an extra take goes right after its first message (ORCH-3546)
        return "n|" + item.clientId
    }
    /// Bytes this item still has to upload.
    nonisolated static func pendingUploadBytes(_ item: OutboxItem) -> Int {
        item.allFiles.filter { $0.blobId == nil }.reduce(0) { $0 + $1.size }
    }

    /// One flush pass: once it stops (offline, signed out, relay busy) no lane of it starts another item.
    @MainActor private final class Pass {
        let route: AnswerRoute
        init(_ route: AnswerRoute) { self.route = route }
        var stopped = false
        var events: [Event] = []
        /// offline / unauthorized are said once per pass, however many lanes ran into it.
        func stop(_ e: Event?) {
            if let e, !stopped { events.append(e) }
            stopped = true
        }
    }

    /// Send everything that waits. Every ticket keeps its order (oldest first); different tickets do not wait for each other
    /// (ORCH-3540): small items go at once in order, a lane with a big file (not uploaded yet) runs beside them. A network
    /// problem, a 401 or a busy relay stops the whole pass (everything stays queued); a refused item is marked failed and the
    /// next one of its lane goes on. A lane another pass is sending is left to that pass. Returns what happened.
    @discardableResult
    func flush(using client: any RelayAPI, route: AnswerRoute = AnswerRoute(), now: @autoclosure () -> Date = Date()) async -> [Event] {
        let pass = Pass(route), start = now()
        var big: [Task<Void, Never>] = []                       // lanes uploading a big file beside the rest
        for id in items.filter(\.isWaiting).map(\.clientId) {
            guard !pass.stopped else { break }
            guard let item = self.item(clientId: id), item.isWaiting, item.joinReady, !item.isWritingDown else { continue }
            let lane = Self.lane(of: item)
            guard !busyLanes.contains(lane) else { wantedLanes.insert(lane); continue }
            // a lane with a big file anywhere in it runs beside the rest (its small items keep their place in it)
            if items.contains(where: { $0.isWaiting && Self.lane(of: $0) == lane && Self.pendingUploadBytes($0) > Self.bigUploadBytes }) {
                busyLanes.insert(lane)
                big.append(Task { @MainActor in await self.drain(lane, client, pass, start) })
            } else {
                busyLanes.insert(lane)
                await drain(lane, client, pass, start)
            }
        }
        for t in big { await t.value }
        return pass.events
    }

    /// Sends the waiting items of one lane, oldest first, until it is empty or the pass stops. Frees the lane at the end.
    private func drain(_ lane: String, _ client: any RelayAPI, _ pass: Pass, _ now: Date) async {
        defer { busyLanes.remove(lane); wantedLanes.remove(lane) }
        var tried: Set<String> = []
        while !pass.stopped || wantedLanes.remove(lane) != nil {
            guard let item = items.first(where: { $0.isWaiting && !tried.contains($0.clientId) && $0.joinReady && !$0.isWritingDown && Self.lane(of: $0) == lane }) else { return }
            let id = item.clientId
            tried.insert(id)
            if !item.isDue(now: now) { pass.stop(nil); return }      // backing off: the relay is busy, everything waits
            inFlight.insert(id); defer { inFlight.remove(id) }
            do { pass.events.append(try await deliver(item, client, pass.route)) }
            catch let error where self.item(clientId: id) == nil {
                _ = error; continue   // discarded while it was sending (a tap on the upload ring, ORCH-3434): nothing to report
            }
            catch let e as RelayError {
                switch e {
                case .unauthorized: pass.stop(.unauthorized); return
                case .network: pass.stop(.offline); return
                case .api(let status, let code, let message):
                    if [408, 429, 503].contains(status) {
                        let n = (item.throttleCount ?? 0) + 1
                        let wait = min(30.0 * pow(2, Double(n - 1)), 300)
                        mark(id) { $0.throttleCount = n; $0.retryAfter = ISO8601DateFormatter().string(from: now.addingTimeInterval(wait)) }
                        pass.events.append(.throttled(clientId: id, status: status)); pass.stop(nil); return
                    }
                    if status >= 500 { pass.stop(.offline); return }
                    if status == 409, item.typedWords != nil, let kept = self.item(clientId: id) { pass.route.closed(kept) }
                    if item.feedAnswer != nil && status == 409 {
                        discard(id); pass.events.append(.answerClosed(clientId: id))   // settled somewhere else: the card shows where
                    } else if item.kind == .answer && status == 409 && code == "already_answered" {
                        pass.events.append(.answerTaken(clientId: id, questionMessageId: item.questionMessageId ?? "", message: message)); discard(id)
                    } else if item.kind == .answer && status == 409 && code == "taken_back" {
                        pass.events.append(.questionTakenBack(clientId: id, questionMessageId: item.questionMessageId ?? "", message: message)); discard(id)
                    } else { pass.events.append(refuse(id, status: status, message: Self.refusal(status, message, answers: item.replyTo != nil))) }
                case .badLink: break
                }
            } catch is URLError { pass.stop(.offline); return }
            catch is PhoneKey.Locked { pass.stop(nil); return }   // ORCH-3697: everything waits for the next unlock
            catch { pass.events.append(refuse(id, status: 0, message: "Could not send this.")) }
        }
    }

    /// Gives every waiting extra take its topic once `ticketFor(firstClientId)` knows it, else the relay id of its first message
    /// once `messageFor(firstClientId)` knows it (ORCH-3546: it may leave then); returns true when something changed.
    @discardableResult
    func resolveJoins(ticketFor: (String) -> String?, messageFor: (String) -> String? = { _ in nil }) -> Bool {
        var changed = false
        for i in items.indices {
            guard let first = items[i].joinAfter else { continue }
            if let t = ticketFor(first) {
                items[i].ticket = t; items[i].joinAfter = nil; items[i].joinMessageId = nil; changed = true
            } else if items[i].joinMessageId == nil, let m = item(clientId: first)?.sentMessageId ?? messageFor(first) {
                items[i].joinMessageId = m; changed = true
            }
        }
        if changed { save() }
        return changed
    }

    /// The relay stored the first message of a new topic: its waiting extra takes may leave now (ORCH-3546).
    private func joinStored(firstClientId: String, messageId: String) {
        var changed = false
        for i in items.indices where items[i].joinAfter == firstClientId && items[i].ticket == nil && items[i].joinMessageId == nil {
            items[i].joinMessageId = messageId; changed = true
        }
        if changed { save() }
    }

    /// The answer value inside a 409 "already answered" message ("This question was already answered: Blue." -> "Blue").
    /// Nil when the text has no recognisable value: the error text must never be shown as the answer.
    nonisolated static func takenAnswer(from message: String) -> String? {
        guard let prefix = message.range(of: "already answered: ", options: .caseInsensitive) else { return nil }
        var value = message[prefix.upperBound...].trimmingCharacters(in: .whitespacesAndNewlines)
        // Only the server's own closing period goes; a value's own dot ("v1.2.") stays.
        if value.hasSuffix(".") { value.removeLast() }
        value = value.trimmingCharacters(in: .whitespacesAndNewlines)
        return value.isEmpty ? nil : value
    }

    private static func clearBlobIds(_ i: inout OutboxItem) {
        for k in i.files.indices { i.files[k].blobId = nil }
        i.voice?.file.blobId = nil
        if let f = i.feedback { for k in f.pins.indices { i.feedback?.pins[k].voice?.blobId = nil } }
    }

    /// True when a failed request certainly left nothing on the relay: the phone never reached it, or the relay refused it
    /// (4xx except 408). A lost connection, a timeout, a 5xx or a reply the phone could not read stay uncertain.
    nonisolated static func neverStored(_ error: Error) -> Bool {
        if let u = error as? URLError {
            let notReached: Set<URLError.Code> = [.notConnectedToInternet, .cannotFindHost, .cannotConnectToHost, .dnsLookupFailed,
                                                  .internationalRoamingOff, .dataNotAllowed, .callIsActive, .secureConnectionFailed,
                                                  .appTransportSecurityRequiresSecureConnection, .badURL, .unsupportedURL]
            return notReached.contains(u.code)
        }
        switch error as? RelayError {
        case .unauthorized?: return true
        case .api(let status, _, _)?: return (400..<500).contains(status) && status != 408
        default: return false
        }
    }

    private func mark(_ id: String, _ change: (inout OutboxItem) -> Void) {
        guard let i = items.firstIndex(where: { $0.clientId == id }) else { return }
        change(&items[i]); save()
    }

    /// The files of an answer whose question closed meanwhile do not leave alone: both go.
    private func droppedAsClosed(_ filesId: String, _ route: AnswerRoute) -> Event? {
        guard let answer = answer(after: filesId), route.isClosed(answer) else { return nil }
        route.closed(answer)
        discard(filesId)
        return .answerClosed(clientId: answer.clientId)
    }

    private func deliver(_ item: OutboxItem, _ client: any RelayAPI, _ route: AnswerRoute) async throws -> Event {
        mark(item.clientId) { $0.attempts += 1 }
        if let closed = droppedAsClosed(item.clientId, route) { return closed }
        if item.kind == .answer {
            try await uploadMissing(item.clientId, client)     // the answer's recordings, pictures and files first (ORCH-444)
            if self.item(clientId: item.clientId)?.files.contains(where: { $0.blobId == nil }) == true {
                try await uploadMissing(item.clientId, client)  // the answer changed during the upload: its new files
            }
            // up to 25 MB per file: hashed off the main thread before the item is read for signing (ORCH-4235)
            let answerFacts = await Self.hashed(self.item(clientId: item.clientId).map(answerFiles) ?? [:])
            guard let item = self.item(clientId: item.clientId), !item.files.contains(where: { $0.blobId == nil }) else { throw RelayError.network("gone") }
            var req = Self.answerRequest(for: item)
            req.envelope = try answerSignature(for: req, item: item, facts: answerFacts)   // a locked key throws before anything may be stored
            // From here on the relay may store this body: no Change or Undo, also after a relaunch (on disk before the request leaves).
            mark(item.clientId) { $0.mayBeStored = true }; flushWrites()
            let messageId: String
            do {
                if let feed = item.feedAnswer { try await route.sendFeed(feed); messageId = feed["id"]?.string ?? "" }
                else { messageId = try await client.answer(req).id }
            }
            catch {
                if Self.neverStored(error) { mark(item.clientId) { $0.mayBeStored = nil } }
                throw error
            }
            if item.verdict != nil { mark(item.clientId) { $0.sentMessageId = messageId; $0.retryAfter = nil; $0.throttleCount = nil } }   // stays until the result
            else {
                if item.typedWords != nil { route.answered(item) }
                discard(item.clientId)
            }
            if item.feedAnswer != nil { return .feedAnswered(cardId: item.questionMessageId ?? messageId) }
            return .answered(clientId: item.clientId, questionMessageId: item.questionMessageId ?? messageId, answer: item.answer ?? "")
        }
        try await uploadMissing(item.clientId, client)
        let facts = await Self.hashed(self.item(clientId: item.clientId).map(sendFiles) ?? [:])   // off the main thread (ORCH-4235)
        guard let fresh = self.item(clientId: item.clientId) else { throw RelayError.network("gone") }
        var req = try Self.request(for: fresh)
        var kept: KeptKey? = nil
        if let name = fresh.keyName {   // ORCH-3550: never without its key (it would say [key name] for nothing)
            guard let k = KeyCarry.shared.get(item.clientId), k.name == name else {
                throw RelayError.api(status: 410, code: "key_not_kept", message: "Not sent: type the key again.")
            }
            kept = k
        }
        req.envelope = try signature(for: req, item: fresh, facts: facts, kept: kept)
        if kept != nil && req.envelope == nil {   // unsigned, the workspace would never take the key
            throw RelayError.api(status: 410, code: "key_not_signed", message: "Not sent: type the key again.")
        }
        if let closed = droppedAsClosed(item.clientId, route) { return closed }   // it closed while the files went up
        let r = try await client.send(req)
        KeyCarry.shared.drop(item.clientId)
        for i in items.indices where items[i].after == item.clientId { items[i].after = nil }   // its files are there: the answer goes next
        mark(item.clientId) { $0.sentMessageId = r.id; $0.retryAfter = nil; $0.throttleCount = nil }
        joinStored(firstClientId: item.clientId, messageId: r.id)   // its extra takes may leave now (ORCH-3546)
        return .sent(clientId: item.clientId, messageId: r.id, duplicate: r.duplicate ?? false)
    }

    /// The phone signs each send with its own key (ORCH-1204). A retry signs again: the relay answers a known
    /// client id as a duplicate before it looks at the signature, so a retry never makes a second message.
    /// Throws `PhoneKey.Locked` while the key cannot be read (ORCH-3697): the item waits, it never goes unsigned then.
    /// Reads and hashes the local copies off the main thread (a video can be 25 MB; ORCH-4235).
    nonisolated static func hashed(_ local: [String: URL]) async -> [String: OutboxFileFacts] {
        guard !local.isEmpty else { return [:] }
        return await Task.detached(priority: .userInitiated) {
            let sp = PerfSignpost.begin("Outbox.hash"); defer { PerfSignpost.end(sp) }
            var out: [String: OutboxFileFacts] = [:]
            for (b, url) in local { if let f = MessageSigner.facts(of: url) { out[b] = OutboxFileFacts(size: f.size, sha256: f.sha256) } }
            return out
        }.value
    }

    /// The facts of one blob of the item being signed: from the hashing before, else (a file added meanwhile) read now.
    nonisolated private static func facts(_ blob: String, _ facts: [String: OutboxFileFacts], _ local: [String: URL]) -> (size: Int64, sha256: String)? {
        guard let url = local[blob] else { return nil }
        if let f = facts[blob] { return (f.size, f.sha256) }
        return MessageSigner.facts(of: url)
    }

    /// The blobs a send signs, by their local copy.
    private func sendFiles(_ item: OutboxItem) -> [String: URL] {
        var local: [String: URL] = [:]
        for f in item.files { if let b = f.blobId { local[b] = fileURL(item, f) } }
        if let v = item.voice, let b = v.file.blobId { local[b] = fileURL(item, v.file) }
        for p in item.feedback?.pins ?? [] { if let f = p.voice, let b = f.blobId { local[b] = fileURL(item, f) } }
        return local
    }

    /// The blobs an answer signs, by their local copy.
    private func answerFiles(_ item: OutboxItem) -> [String: URL] {
        var local: [String: URL] = [:]
        for f in item.files { if let b = f.blobId { local[b] = fileURL(item, f) } }
        return local
    }

    private func signature(for r: SendRequest, item: OutboxItem, facts: [String: OutboxFileFacts], kept: KeptKey? = nil) throws -> SignedEnvelope? {
        let sp = PerfSignpost.begin("Outbox.signature"); defer { PerfSignpost.end(sp) }
        guard let key = try PhoneKey.forSigning() else { return nil }
        let local = sendFiles(item)
        // a blob id names one uploaded file: its hash from before stays right; one added meanwhile is hashed here
        let e = MessageSigner.sign(r, phoneId: phone, key: key, keptKey: kept) { b in Self.facts(b, facts, local) }
        if e == nil { Self.log.info("sent unsigned: this message cannot be signed in v1") }
        return e
    }

    /// The phone signs an answer to a signed question (ORCH-1204 c9): it names the question's id and the hash of its
    /// signed bytes, so a broken relay cannot move the answer to another question. Unsigned question: unsigned answer.
    private func answerSignature(for r: AnswerRequest, item: OutboxItem, facts: [String: OutboxFileFacts]) throws -> SignedEnvelope? {
        guard let qe = item.questionEnvelope, let qid = item.questionId, let key = try PhoneKey.forSigning() else { return nil }
        let local = answerFiles(item)
        let e = MessageSigner.signAnswer(r, to: item.workspace, ticket: item.questionTicket, questionId: qid,
                                         questionEnvelope: qe.wire, phoneId: phone, key: key) { b in Self.facts(b, facts, local) }
        if e == nil { Self.log.info("answer sent unsigned: it cannot be signed in v1") }
        return e
    }

    /// The longest one file of an answer may take: two minutes, longer for a big one (at least 25 KB a second). The answer
    /// waits for it, so an upload that hardly moves ends as "Not sent" with Try again instead of never (ORCH-6312).
    @ObservationIgnored var uploadLimit: (Int) -> Duration = { .seconds(max(120, $0 / 25_000)) }
    /// Runs `work` for at most `limit`. A phone that slept meanwhile did not try that long: that counts as no connection.
    nonisolated static func within<T: Sendable>(_ limit: Duration, _ work: @escaping @Sendable () async throws -> T) async throws -> T {
        try await withThrowingTaskGroup(of: T?.self) { group in
            let start = ContinuousClock.now
            group.addTask { try await work() }
            group.addTask { try await Task.sleep(for: limit); return nil }
            defer { group.cancelAll() }
            if let done = try await group.next() ?? nil { return done }
            if ContinuousClock.now - start > limit + .seconds(10) { throw RelayError.network("The upload was interrupted.") }
            throw RelayError.api(status: 0, code: "too_slow", message: "Could not send this.")
        }
    }

    private func uploadMissing(_ id: String, _ client: any RelayAPI) async throws {
        func upload(_ f: PendingFile, set: @escaping (inout OutboxItem, String) -> Void) async throws {
            guard f.blobId == nil, let it = item(clientId: id) else { return }
            let url = fileURL(it, f)
            let b = answer(after: id) == nil ? try await client.uploadBlob(file: url, contentType: f.mime)
                : try await Self.within(uploadLimit(f.size)) { try await client.uploadBlob(file: url, contentType: f.mime) }
            mark(id) { set(&$0, b.blobId) }     // saved at once: a restart never uploads this file again
        }
        guard let item0 = item(clientId: id) else { return }
        // matched by the copy's own name: the answer may have changed (fewer or other files) while this upload ran
        for f in item0.files { try await upload(f) { it, blob in if let j = it.files.firstIndex(where: { $0.file == f.file }) { it.files[j].blobId = blob } } }
        if let v = item0.voice { try await upload(v.file) { $0.voice?.file.blobId = $1 } }
        for (i, p) in (item0.feedback?.pins ?? []).enumerated() { if let v = p.voice { try await upload(v) { $0.feedback?.pins[i].voice?.blobId = $1 } } }
    }

    nonisolated static func safeFileName(_ name: String) -> String {
        let cleaned = name.unicodeScalars.filter { $0.value >= 32 && $0 != "/" && $0 != "\\" }.map(Character.init)
        var s = String(cleaned).trimmingCharacters(in: .whitespaces)
        while s.hasPrefix(".") { s.removeFirst() }
        return s.isEmpty ? "file" : String(s.prefix(100))
    }
}

/// Size and SHA-256 of an outbox file's local copy, worked out off the main thread before signing (ORCH-4235).
struct OutboxFileFacts: Sendable { let size: Int64; let sha256: String }
