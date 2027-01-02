import CryptoKit
import Foundation
import UniformTypeIdentifiers

/// The app's half of Send to orch (ORCH-4004, built on the spike ORCH-4003). Every finished drop in the app group goes
/// up as blobs, byte for byte (`POST /v1/phone/blobs`), then as ONE message to the workspace's Inbox
/// (`POST /v1/phone/send` with `drop: true`, its client id = the drop id, so a retry is the same message). The phone keeps
/// its copy until the workspace confirms with its ack ("In the Inbox: 3 items"); then the files go (`confirm`).
enum SharedDropSender {
    struct Result: Sendable, Equatable {
        /// Drops whose message the relay stored now (waiting for the workspace's ack).
        var sent: [String] = []
        /// Drops that wait for the next try (offline, the relay busy, a file still going up in the background).
        var waiting: [String] = []
    }

    /// One file going up. Returns the relay's answer, or nil when the upload runs in the background and its answer comes
    /// later (`BackgroundDropUploads` writes it into the drop's state and asks the app to send again).
    typealias Upload = @Sendable (_ drop: SharedDrop, _ file: SharedDrop.File, _ url: URL) async throws -> BlobUpload?

    /// The direct upload (tests, and the fallback without a background session).
    static func direct(_ client: any RelayAPI) -> Upload {
        { _, f, url in try await client.uploadBlob(file: url, contentType: mime(f.type)) }
    }

    /// `workspaces`: the paired workspaces (a drop for one that is gone ends as Could not send). `key`: this phone's own key
    /// (nil = the message goes without an envelope, as every send without a key). `words`: writes down a voice note.
    @MainActor
    static func send(_ store: SharedDropStore, as phone: String, using client: any RelayAPI, workspaces: [String] = [],
                     upload: Upload? = nil, words: DropWords.Write? = nil, key: PhoneKeyValue? = nil, now: Date = Date()) async -> Result {
        let upload = upload ?? direct(client)
        var result = Result()
        store.forgetOld(now: now)
        for drop in store.pending() {
            guard drop.phone == phone else { store.remove(drop.id); continue }   // saved under another pairing
            let first = store.state(drop.id)
            guard first.messageId == nil, first.phase != .couldNotSend else { continue }
            var complete = true, reached = true
            for f in drop.files where store.state(drop.id).blobIds[f.file] == nil {
                let url = store.folder(drop.id).appendingPathComponent(f.file)
                if let up = store.extensionUpload(drop: drop.id, file: f.file), up.sha256 == f.sha256, up.size == f.size {
                    store.update(drop.id) { $0.blobIds[f.file] = up.blobId }   // the share extension's upload finished while it ran
                    continue
                }
                if store.leftToExtension(drop, now: now) { complete = false; continue }   // still going up from the extension
                do {
                    guard let up = try await upload(drop, f, url) else { complete = false; continue }   // in the background
                    guard up.sha256 == f.sha256 else {   // the copy changed or broke on the way: count it, try again later
                        store.update(drop.id) { $0.badTries += 1 }; complete = false; break
                    }
                    store.update(drop.id) { $0.blobIds[f.file] = up.blobId }
                } catch {
                    if refused(error) { store.update(drop.id) { $0.badTries += 1 } }
                    complete = false; reached = false
                    break   // the next start tries again; blobs already up are kept in the state
                }
            }
            // the files go up in the background meanwhile; with no way to the relay the words wait too
            if reached, let words, await !DropWords.collect(store, drop, words) { complete = false }
            guard complete else { result.waiting.append(drop.id); continue }
            let stamp = ISO8601DateFormatter().string(from: now)
            let state = store.update(drop.id) { if $0.sentAt == nil { $0.sentAt = stamp } }
            guard let to = target(drop, workspaces) else {   // the picked workspace is gone from this phone: never elsewhere
                store.update(drop.id) { $0.badTries = SharedDropState.maxBadTries }; continue
            }
            let said = DropWords.compose(drop, state, maxFiles: store.maxFiles)
            var whole: (blob: String, size: Int, sha256: String)?
            if let text = said.whole {
                do { whole = try await wordsFile(text, drop: drop, store: store, client: client) } catch {
                    if refused(error) { store.update(drop.id) { $0.badTries += 1 } }
                    result.waiting.append(drop.id); continue
                }
            }
            guard var request = request(for: drop, state: state, to: to, text: said.text, whole: whole.map { ($0.blob, $0.size) }) else { result.waiting.append(drop.id); continue }
            var facts: [String: (size: Int64, sha256: String)] = [:]
            for f in drop.files { if let b = state.blobIds[f.file] { facts[b] = (Int64(f.size), f.sha256) } }
            if let whole { facts[whole.blob] = (Int64(whole.size), whole.sha256) }
            request.envelope = MessageSigner.dropEnvelope(request, phoneId: phone, key: key, facts: facts)
            do {
                let receipt = try await client.send(request)
                store.update(drop.id) { $0.messageId = receipt.id }
                result.sent.append(drop.id)
            } catch {
                let gone: Bool = { if case RelayError.api(404, _, _) = error { return true } else { return false } }()
                let counted = refused(error)
                if gone { store.forgetExtensionUploads(drop: drop.id) }   // else the same gone id is read again
                store.update(drop.id) { s in
                    if gone { s.blobIds = [:] }   // the uploads are gone at the relay: again
                    if counted { s.badTries += 1 }
                }
                result.waiting.append(drop.id)
            }
        }
        return result
    }

    /// The workspace's ack for each sent drop (`answer(messageId)` = its text, or nil while none came): the phone's copy
    /// of the files goes and the drop shows "In the workspace". Returns the ids it confirmed now.
    @discardableResult @MainActor
    static func confirm(_ store: SharedDropStore, answer: (String) -> String?, now: Date = Date()) -> [String] {
        var done: [String] = []
        for drop in store.pending() {
            guard let mid = store.state(drop.id).messageId, let text = answer(mid) else { continue }
            store.confirm(drop.id, answer: text, now: now)
            done.append(drop.id)
        }
        return done
    }

    /// The message ids of every drop this phone sent: their own text and the workspace's ack never show in a chat.
    static func messageIds(_ store: SharedDropStore) -> Set<String> {
        Set(store.all().compactMap { store.state($0.id).messageId })
    }

    /// The workspace the person picked, only while this phone is still paired with it: a share never goes to another
    /// workspace than the one picked (its ticket belongs to that one). No pick (an older drop): the first paired one.
    static func target(_ drop: SharedDrop, _ workspaces: [String]) -> String? {
        guard let w = drop.workspace else { return drop.ticket == nil ? workspaces.first : nil }
        return workspaces.isEmpty || workspaces.contains(w) ? w : nil
    }

    /// The drop message: words, files (a recorded voice note as kind voice) and the picked ticket, nothing else.
    /// `text`: what it says with the words of its voice notes; `whole`: the text file of long words (blob id, size).
    static func request(for drop: SharedDrop, state: SharedDropState, to: String, text: String? = nil, whole: (String, Int)? = nil) -> SendRequest? {
        var r = SendRequest(to: to, clientId: drop.id, text: (text ?? drop.text).map { String($0.prefix(20000)) }, ticket: drop.ticket)
        r.drop = true
        var files: [MessageAttachment] = []
        for f in drop.files {
            guard let blob = state.blobIds[f.file] else { return nil }
            let kind: MessageAttachment.Kind = f.kind == "voice" ? .voice : (UTType(f.type)?.conforms(to: .image) == true ? .image : .file)
            files.append(MessageAttachment(blobId: blob, kind: kind, name: String(f.name.prefix(255)), size: f.size, mime: mime(f.type),
                                           duration: f.kind == "voice" ? f.duration.map(Double.init) : nil))
        }
        if let whole { files.append(MessageAttachment(blobId: whole.0, kind: .file, name: DropWords.fileName, size: whole.1, mime: "text/plain", duration: nil)) }
        r.attachments = files.isEmpty ? nil : files
        do { try r.validate() } catch { return nil }
        return r
    }

    /// The text file with all the words goes up like a shared file (once; again when the relay lost it).
    @MainActor
    private static func wordsFile(_ text: String, drop: SharedDrop, store: SharedDropStore, client: any RelayAPI) async throws -> (blob: String, size: Int, sha256: String) {
        let url = store.folder(drop.id).appendingPathComponent(DropWords.localFile), data = Data(text.utf8)
        try data.write(to: url, options: .atomic)
        let sha = try SharedDropStore.sha256(of: url)
        if let blob = store.state(drop.id).blobIds[DropWords.localFile] { return (blob, data.count, sha) }
        let up = try await client.uploadBlob(file: url, contentType: "text/plain")
        guard up.sha256 == sha else { throw RelayError.network("The copy changed on the way.") }
        store.update(drop.id) { $0.blobIds[DropWords.localFile] = up.blobId }
        return (up.blobId, data.count, sha)
    }

    /// A clear refusal of the content (400, 413, 422): counted, so a file the relay never takes ends as "Could not send".
    static func refused(_ error: Error) -> Bool {
        if case RelayError.api(let s, _, _) = error { return ShareSessions.isContentRefusal(s) }
        return false
    }

    static func mime(_ type: String) -> String { ShareSessions.mime(type) }
}
