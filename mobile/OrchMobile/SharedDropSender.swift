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
    /// (nil = the message goes without an envelope, as every send without a key).
    @MainActor
    static func send(_ store: SharedDropStore, as phone: String, using client: any RelayAPI, workspaces: [String] = [],
                     upload: Upload? = nil, key: PhoneKeyValue? = nil, now: Date = Date()) async -> Result {
        let upload = upload ?? direct(client)
        var result = Result()
        store.forgetOld(now: now)
        for drop in store.pending() {
            guard drop.phone == phone else { store.remove(drop.id); continue }   // saved under another pairing
            var state = store.state(drop.id)
            guard state.messageId == nil, state.phase != .couldNotSend else { continue }
            var complete = true
            for f in drop.files where state.blobIds[f.file] == nil {
                let url = store.folder(drop.id).appendingPathComponent(f.file)
                if let up = store.extensionUpload(drop: drop.id, file: f.file), up.sha256 == f.sha256, up.size == f.size {
                    state.blobIds[f.file] = up.blobId   // the share extension's upload finished while it ran
                    try? store.save(state, for: drop.id)
                    continue
                }
                if store.leftToExtension(drop, now: now) { complete = false; continue }   // still going up from the extension
                do {
                    guard let up = try await upload(drop, f, url) else { complete = false; continue }   // in the background
                    guard up.sha256 == f.sha256 else {   // the copy changed or broke on the way: count it, try again later
                        state.badTries += 1; try? store.save(state, for: drop.id); complete = false; break
                    }
                    state.blobIds[f.file] = up.blobId
                    try? store.save(state, for: drop.id)
                } catch {
                    if refused(error) { state.badTries += 1; try? store.save(state, for: drop.id) }
                    complete = false
                    break   // the next start tries again; blobs already up are kept in the state
                }
            }
            guard complete else { result.waiting.append(drop.id); continue }
            if state.sentAt == nil { state.sentAt = ISO8601DateFormatter().string(from: now); try? store.save(state, for: drop.id) }
            guard let to = target(drop, workspaces) else {   // the picked workspace is gone from this phone: never elsewhere
                state.badTries = SharedDropState.maxBadTries; try? store.save(state, for: drop.id); continue
            }
            guard var request = request(for: drop, state: state, to: to) else { result.waiting.append(drop.id); continue }
            var facts: [String: (size: Int64, sha256: String)] = [:]
            for f in drop.files { if let b = state.blobIds[f.file] { facts[b] = (Int64(f.size), f.sha256) } }
            request.envelope = MessageSigner.dropEnvelope(request, phoneId: phone, key: key, facts: facts)
            do {
                let receipt = try await client.send(request)
                state.messageId = receipt.id
                try? store.save(state, for: drop.id)
                result.sent.append(drop.id)
            } catch {
                if case RelayError.api(404, _, _) = error { state.blobIds = [:] }   // the uploads are gone at the relay: again
                if refused(error) { state.badTries += 1 }
                try? store.save(state, for: drop.id)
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
    static func request(for drop: SharedDrop, state: SharedDropState, to: String) -> SendRequest? {
        var r = SendRequest(to: to, clientId: drop.id, text: drop.text.map { String($0.prefix(20000)) }, ticket: drop.ticket)
        r.drop = true
        var files: [MessageAttachment] = []
        for f in drop.files {
            guard let blob = state.blobIds[f.file] else { return nil }
            let kind: MessageAttachment.Kind = f.kind == "voice" ? .voice : (UTType(f.type)?.conforms(to: .image) == true ? .image : .file)
            files.append(MessageAttachment(blobId: blob, kind: kind, name: String(f.name.prefix(255)), size: f.size, mime: mime(f.type),
                                           duration: f.kind == "voice" ? f.duration.map(Double.init) : nil))
        }
        r.attachments = files.isEmpty ? nil : files
        do { try r.validate() } catch { return nil }
        return r
    }

    /// A clear refusal (4xx other than busy or timeout): counted, so a file the relay never takes ends as "Could not send".
    static func refused(_ error: Error) -> Bool {
        if case RelayError.api(let s, _, _) = error { return (400..<500).contains(s) && s != 408 && s != 429 }
        return false
    }

    static func mime(_ type: String) -> String { ShareSessions.mime(type) }
}
