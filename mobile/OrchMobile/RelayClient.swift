import CryptoKit
import Foundation
import ImageIO
import UIKit

/// The phone side of orch-relay. `URLSessionRelayClient` is the real thing, `MockRelay` the in-process fake.
protocol RelayAPI: Sendable {
    /// `publicKey`: this phone's own signing key (PhoneKey), registered with the relay by this pairing (ORCH-1204).
    func pair(code: String, name: String, publicKey: String?) async throws -> PairResponse
    /// Sign in with the relay account (ORCH-6954): the page to open, then the phone's token for the page's code.
    func signInStart(challenge: String, state: String, name: String) async throws -> URL
    func signInToken(code: String, verifier: String, publicKey: String?) async throws -> PairResponse
    func registerPush(apnsToken: String, sandbox: Bool) async throws
    func workspaces() async throws -> [Workspace]
    func questions() async throws -> [Question]
    /// Newest first. `after` = the id of the last item of the previous page; `next` is the cursor for the page after this one.
    func messages(after: String?, limit: Int?) async throws -> ListResponse<PhoneMessage>
    func ticketMessages(workspace: String, ticket: String, after: String?, limit: Int) async throws -> TicketMessagesPage
    func updates() async throws -> [TicketUpdate]
    func answer(_ request: AnswerRequest) async throws -> SendReceipt
    func send(_ request: SendRequest) async throws -> SendReceipt
    /// A phone upload (photo, file, voice memo), max 25 MB. Streams from a file on disk. Today it runs in the normal URLSession
    /// (it stops when the app is suspended; the Outbox simply sends it again); a background session can replace it later.
    func uploadBlob(file: URL, contentType: String) async throws -> BlobUpload
    func transcribe(audio: Data, language: String?) async throws -> Transcript
    /// The text read aloud (`audio/mpeg`). Throws `.api(402 tts_cap_reached | 503 tts_off | 502 tts_failed | 404)`.
    func speech(messageId: String, lang: String?) async throws -> Data
    func settings() async throws -> PhoneSettings
    func muteAll(_ mute: Mute) async throws -> PhoneSettings
    func setGroupMute(_ key: GroupKey, mute: Mute) async throws -> GroupMute
    /// News of one ticket on, off or seen (ORCH-5921); the answer is the person's whole list.
    func setTicketNews(workspace: String, ticket: String, _ patch: TicketNewsPatch) async throws -> [TicketNews]
    func updateSettings(_ patch: SettingsPatch) async throws -> PhoneSettings
    /// Redeem an invitation code (an already paired phone gets more workspaces).
    func redeem(code: String) async throws -> RedeemResponse
    func setMute(workspace: String, mute: Mute) async throws -> Workspace
    /// Hide or show a workspace in this person's lists (ORCH-4525); the mute stays as it is.
    func setHidden(workspace: String, hidden: Bool) async throws -> Workspace
    func removeWorkspace(_ id: String) async throws
    func turnOffMobileMode(workspace: String) async throws
    func signOut() async throws
    /// Raw bytes of a relay blob (images in a ticket chat). Only ever called with the paired credentials.
    func blob(id: String) async throws -> Data
    /// The phone's orch.msg/2 items, oldest first (`GET /v1/phone/items`, ORCH-2622): command cards, their state, the
    /// Always list and read marks. An older relay answers 404: the phone then simply has none.
    func items(after: String?, limit: Int?) async throws -> PhoneItemsPage
    /// One orch.msg/2 message from this phone (`POST /v1/phone/messages`): a decision, a read mark, a Take back, a command.
    func sendV2(_ message: JSONValue) async throws -> V2Receipt
    /// The one device feed (`GET /v1/feed`, message-standard.md §12.2): every row this phone is a target of, oldest
    /// first, by the relay's cursor. A relay before §12 answers 404: the phone then reads `/v1/phone/items`.
    func feed(after: String?, limit: Int?) async throws -> PhoneItemsPage
    /// One orch.msg/2 write of this phone with its signature (`POST /v1/feed/messages`, §12.3, §12.5). `body` is
    /// the message with its `envelope` (FeedSign.body).
    func sendFeed(_ body: JSONValue) async throws -> FeedReceipt
    /// The live stream (`GET /v1/feed/live`): every row after `after`, then live. Only while the app is in the
    /// foreground; push and `/v1/feed` cover the rest.
    func feedLive(after: String?) async throws -> AsyncThrowingStream<PhoneItem, Error>
}

extension RelayAPI {
    func pair(code: String, name: String) async throws -> PairResponse { try await pair(code: code, name: name, publicKey: nil) }
    func messages() async throws -> [PhoneMessage] { try await messages(after: nil, limit: nil).items }
    /// A plain text: `ticket` nil = a new topic (see Phone app v3). Fresh client_id; the Outbox is what retries.
    func send(to: String, text: String, ticket: String?) async throws -> String {
        try await send(SendRequest(to: to, clientId: UUID().uuidString.lowercased(), text: text, ticket: ticket)).id
    }
    /// A reviewed file of a card (`GET /v1/phone/blobs/<id>`, the existing blob path). The bytes must match the card's `size` and
    /// `sha256`, else the file is not shown (the person opens it on the computer).
    func cardFile(_ file: CardFile) async throws -> Data {
        let d = try await blob(id: file.blobId)
        guard d.count == file.size, SHA256.hash(data: d).map({ String(format: "%02x", $0) }).joined() == file.sha256 else {
            throw RelayError.api(status: 422, code: "invalid", message: "This file changed. Open it on the computer.")
        }
        return d
    }
    func answer(questionMessageId: String, answer: String) async throws -> String {
        try await self.answer(AnswerRequest(questionMessageId: questionMessageId, answer: answer, clientId: UUID().uuidString.lowercased())).id
    }
}

enum RelayError: Error, Equatable, LocalizedError {
    case api(status: Int, code: String, message: String)
    case unauthorized
    case network(String)
    case badLink

    var errorDescription: String? {
        switch self {
        case .api(_, _, let m): return m
        case .unauthorized: return "This phone was signed out. Open the invitation you were sent to connect again."
        case .network(let m): return m
        case .badLink: return "That invitation link does not look right. Check you copied the whole link, or ask the person who invited you for a new one."
        }
    }
}

/// Server-sent events of `/v1/feed/live` (relay-api.md "Relay fan-out"): `id: <cursor>`, `event: msg`,
/// `data: <one feed item on one line>`, a blank line ends an event; `: ping` lines are comments.
struct FeedEvents {
    private var event = "", data: [String] = [], id: String?

    /// Feed one line; returns an item when this line ended an `msg` event.
    mutating func line(_ raw: String) -> PhoneItem? {
        let l = raw.hasSuffix("\r") ? String(raw.dropLast()) : raw
        if l.isEmpty {
            defer { event = ""; data = []; id = nil }
            guard event == "msg" || (event.isEmpty && !data.isEmpty), !data.isEmpty,
                  var item = try? JSONDecoder().decode(PhoneItem.self, from: Data(data.joined(separator: "\n").utf8)) else { return nil }
            if item.cursor == nil { item.cursor = id }
            return item
        }
        if l.hasPrefix(":") { return nil }
        let parts = l.split(separator: ":", maxSplits: 1, omittingEmptySubsequences: false)
        let field = String(parts[0])
        var value = parts.count > 1 ? String(parts[1]) : ""
        if value.hasPrefix(" ") { value.removeFirst() }
        switch field {
        case "event": event = value
        case "data": data.append(value)
        case "id": id = value
        default: break
        }
        return nil
    }
}

struct URLSessionRelayClient: RelayAPI {
    let base: URL
    let credentials: Credentials?
    let session: URLSession

    init(base: URL, credentials: Credentials? = nil, session: URLSession = .shared) {
        self.base = base; self.credentials = credentials; self.session = session
    }

    /// "iOS 1.4 (212)": the app version and build, sent as X-Orch-Version so the relay admin page shows which
    /// version each phone runs (ORCH-2820).
    static let appVersion: String = {
        let info = Bundle.main.infoDictionary
        let short = info?["CFBundleShortVersionString"] as? String ?? "?"
        let build = info?["CFBundleVersion"] as? String ?? "?"
        return "iOS \(short) (\(build))"
    }()

    private struct ErrorBody: Decodable { let error: String?; let message: String? }

    private func request(_ method: String, _ path: String, body: (any Encodable)? = nil, auth: Bool = true,
                         raw: (data: Data, type: String)? = nil, file: (url: URL, type: String)? = nil, accept: String = "application/json",
                         keepURLError: Bool = false) async throws -> Data {
        var req = URLRequest(url: URL(string: path, relativeTo: base)!.absoluteURL)
        req.httpMethod = method
        req.setValue(accept, forHTTPHeaderField: "Accept")
        if auth, let c = credentials, RelayURL.isSafe(base) {
            req.setValue(c.phoneId, forHTTPHeaderField: "X-Orch-Phone")
            req.setValue("Bearer \(c.token)", forHTTPHeaderField: "Authorization")
            req.setValue(Self.appVersion, forHTTPHeaderField: "X-Orch-Version")
        }
        if let body {
            req.setValue("application/json", forHTTPHeaderField: "Content-Type")
            req.httpBody = try JSONCoding.encoder.encode(AnyEncodable(body))
        }
        if let raw {
            req.setValue(raw.type, forHTTPHeaderField: "Content-Type")
            req.httpBody = raw.data
            req.timeoutInterval = 60
        }
        let data: Data, resp: URLResponse
        do {
            if let file {
                req.setValue(file.type, forHTTPHeaderField: "Content-Type"); req.timeoutInterval = 120
                // UploadWatch: the ring on a sending picture or file shows how far it is; a tap on it cancels (ORCH-3434)
                let key = file.url.path
                defer { Task { @MainActor in TransferProgress.shared.end(key) } }
                (data, resp) = try await session.upload(for: req, fromFile: file.url, delegate: UploadWatch(key: key))
            } else { (data, resp) = try await session.data(for: req, delegate: RelayRedirects.guardian) }
        }
        catch let e as URLError where keepURLError { throw e }   // the Outbox tells "never reached" from "maybe stored" (ORCH-2126)
        catch { throw RelayError.network("Could not reach your workspace server. Check your connection.") }
        let status = (resp as? HTTPURLResponse)?.statusCode ?? 0
        if (200..<300).contains(status) { return data }
        if status == 401 && auth { throw RelayError.unauthorized }
        let e = try? JSONCoding.decoder.decode(ErrorBody.self, from: data)
        throw RelayError.api(status: status, code: e?.error ?? "error", message: e?.message ?? "Something went wrong (\(status)). Try again.")
    }

    func pair(code: String, name: String, publicKey: String?) async throws -> PairResponse {
        // `msg`: what this phone reads (message-standard.md §7.2); an older relay ignores the field
        struct Req: Encodable { let code: String; let name: String; let publicKey: String?; var msg = V2Caps.phone }
        let d = try await request("POST", "/v1/phone/pair", body: Req(code: code, name: name, publicKey: publicKey), auth: false)
        return try JSONCoding.decoder.decode(PairResponse.self, from: d)
    }
    func signInStart(challenge: String, state: String, name: String) async throws -> URL {
        struct Req: Encodable { let codeChallenge: String; var codeChallengeMethod = "S256"; let state: String; let name: String }
        struct Res: Decodable { let url: URL }
        let d = try await request("POST", "/v1/phone/signin", body: Req(codeChallenge: challenge, state: state, name: name), auth: false)
        return try JSONCoding.decoder.decode(Res.self, from: d).url
    }
    func signInToken(code: String, verifier: String, publicKey: String?) async throws -> PairResponse {
        struct Req: Encodable { let code: String; let codeVerifier: String; let publicKey: String?; var msg = V2Caps.phone }
        let d = try await request("POST", "/v1/phone/signin/token", body: Req(code: code, codeVerifier: verifier, publicKey: publicKey), auth: false)
        return try JSONCoding.decoder.decode(PairResponse.self, from: d)
    }
    func registerPush(apnsToken: String, sandbox: Bool) async throws {
        struct Req: Encodable { let apnsToken: String; let sandbox: Bool }
        _ = try await request("POST", "/v1/phone/push", body: Req(apnsToken: apnsToken, sandbox: sandbox))
    }
    func workspaces() async throws -> [Workspace] {
        try JSONCoding.decoder.decode(ListResponse<Workspace>.self, from: try await request("GET", "/v1/phone/workspaces")).items
    }
    func questions() async throws -> [Question] {
        try JSONCoding.decoder.decode(ListResponse<Question>.self, from: try await request("GET", "/v1/phone/questions")).items
    }
    func messages(after: String?, limit: Int?) async throws -> ListResponse<PhoneMessage> {
        var q: [String] = []
        if let after { q.append("after=\(after.addingPercentEncoding(withAllowedCharacters: .urlQueryAllowed) ?? after)") }
        if let limit { q.append("limit=\(limit)") }
        let path = "/v1/phone/messages" + (q.isEmpty ? "" : "?" + q.joined(separator: "&"))
        return try JSONCoding.decoder.decode(ListResponse<PhoneMessage>.self, from: try await request("GET", path))
    }
    func ticketMessages(workspace: String, ticket: String, after: String?, limit: Int) async throws -> TicketMessagesPage {
        func escaped(_ v: String) -> String { v.addingPercentEncoding(withAllowedCharacters: .alphanumerics.union(.init(charactersIn: "-._~"))) ?? v }
        var path = "/v1/phone/messages?workspace=\(escaped(workspace))&ticket=\(escaped(ticket))&limit=\(limit)"
        if let after { path += "&after=\(escaped(after))" }
        return try JSONCoding.decoder.decode(TicketMessagesPage.self, from: try await request("GET", path))
    }
    func updates() async throws -> [TicketUpdate] {
        let data = try await request("GET", "/v1/phone/updates")
        let key = base.absoluteString + "|" + (credentials?.phoneId ?? "")
        if let hit = DecodeCache.updates.hit(key, data) { return hit }
        let items = try JSONCoding.decoder.decode(ListResponse<TicketUpdate>.self, from: data).items
        DecodeCache.updates.store(key, data, items)
        return items
    }
    func answer(_ r: AnswerRequest) async throws -> SendReceipt {
        try JSONCoding.decoder.decode(SendReceipt.self, from: try await request("POST", "/v1/phone/answer", body: r, keepURLError: true))
    }
    func send(_ r: SendRequest) async throws -> SendReceipt {
        try JSONCoding.decoder.decode(SendReceipt.self, from: try await request("POST", "/v1/phone/send", body: r))
    }
    func uploadBlob(file: URL, contentType: String) async throws -> BlobUpload {
        try JSONCoding.decoder.decode(BlobUpload.self, from: try await request("POST", "/v1/phone/blobs", file: (file, contentType)))
    }
    func speech(messageId: String, lang: String?) async throws -> Data {
        guard BlobID.isValid(messageId) else { throw RelayError.api(status: 404, code: "not_found", message: "Nothing to read aloud.") }
        let q = lang.map { "?lang=\($0)" } ?? ""
        return try await request("GET", "/v1/phone/speech/\(messageId)\(q)", accept: "audio/mpeg")
    }
    func settings() async throws -> PhoneSettings {
        try JSONCoding.decoder.decode(PhoneSettings.self, from: try await request("GET", "/v1/phone/settings"))
    }
    func muteAll(_ mute: Mute) async throws -> PhoneSettings {
        try JSONCoding.decoder.decode(PhoneSettings.self, from: try await request("PATCH", "/v1/phone/settings", body: MuteAllPatch(mute: mute)))
    }
    func setGroupMute(_ key: GroupKey, mute: Mute) async throws -> GroupMute {
        guard BlobID.isValid(key.host), BlobID.isValid(key.id) else {
            throw RelayError.api(status: 404, code: "not_found", message: "Group not found.")
        }
        return try JSONCoding.decoder.decode(GroupMute.self, from: try await request("PATCH", "/v1/phone/groups/\(key.host)/\(key.id)", body: GroupMutePatch(mute: mute)))
    }
    func setTicketNews(workspace: String, ticket: String, _ patch: TicketNewsPatch) async throws -> [TicketNews] {
        guard BlobID.isValid(workspace), BlobID.isValid(ticket) else {
            throw RelayError.api(status: 404, code: "not_found", message: "No such ticket.")
        }
        return try JSONCoding.decoder.decode(TicketNewsList.self, from: try await request("PATCH", "/v1/phone/tickets/\(workspace)/\(ticket)", body: patch)).ticketNews
    }
    func updateSettings(_ patch: SettingsPatch) async throws -> PhoneSettings {
        try JSONCoding.decoder.decode(PhoneSettings.self, from: try await request("PATCH", "/v1/phone/settings", body: patch))
    }
    func redeem(code: String) async throws -> RedeemResponse {
        struct Req: Encodable { let code: String }
        return try JSONCoding.decoder.decode(RedeemResponse.self, from: try await request("POST", "/v1/phone/invitations/redeem", body: Req(code: code)))
    }
    func setMute(workspace: String, mute: Mute) async throws -> Workspace {
        guard BlobID.isValid(workspace) else { throw RelayError.api(status: 404, code: "not_found", message: "Workspace not found.") }
        struct Req: Encodable {
            let mutedUntil: String?
            func encode(to e: Encoder) throws { var c = e.container(keyedBy: Key.self); try c.encode(mutedUntil, forKey: .mutedUntil) }   // always sent, null = unmute
            enum Key: String, CodingKey { case mutedUntil }
        }
        return try JSONCoding.decoder.decode(Workspace.self, from: try await request("PATCH", "/v1/phone/workspaces/\(workspace)", body: Req(mutedUntil: mute.wire)))
    }
    func setHidden(workspace: String, hidden: Bool) async throws -> Workspace {
        guard BlobID.isValid(workspace) else { throw RelayError.api(status: 404, code: "not_found", message: "Workspace not found.") }
        struct Req: Encodable { let hidden: Bool }   // only this field: the relay leaves the mute alone
        return try JSONCoding.decoder.decode(Workspace.self, from: try await request("PATCH", "/v1/phone/workspaces/\(workspace)", body: Req(hidden: hidden)))
    }
    /// The "Turn off" of the Mobile mode banner: the relay hands a `mobile_mode_off` request to the workspace.
    func turnOffMobileMode(workspace: String) async throws {
        guard BlobID.isValid(workspace) else { throw RelayError.api(status: 404, code: "not_found", message: "Workspace not found.") }
        struct Req: Encodable { let to: String; let control = "mobile_mode_off"; let clientId = UUID().uuidString.lowercased() }
        _ = try await request("POST", "/v1/phone/control", body: Req(to: workspace))
    }
    func removeWorkspace(_ id: String) async throws {
        guard BlobID.isValid(id) else { throw RelayError.api(status: 404, code: "not_found", message: "Workspace not found.") }
        _ = try await request("DELETE", "/v1/phone/workspaces/\(id)")
    }
    func transcribe(audio: Data, language: String?) async throws -> Transcript {
        var path = "/v1/phone/transcribe"
        if let language { path += "?language=\(language)" }
        let d = try await request("POST", path, raw: (audio, "audio/m4a"))
        return try JSONCoding.decoder.decode(Transcript.self, from: d)
    }
    func signOut() async throws { _ = try await request("POST", "/v1/phone/signout") }
    func items(after: String?, limit: Int?) async throws -> PhoneItemsPage {
        var q: [String] = []
        if let after { q.append("after=\(after.addingPercentEncoding(withAllowedCharacters: .alphanumerics) ?? after)") }
        if let limit { q.append("limit=\(limit)") }
        // the message itself is read without key conversion: its fields stay as the relay sent them
        return try JSONDecoder().decode(PhoneItemsPage.self, from: try await request("GET", "/v1/phone/items" + (q.isEmpty ? "" : "?" + q.joined(separator: "&"))))
    }
    func sendV2(_ message: JSONValue) async throws -> V2Receipt {
        // the exact bytes, keys as the contract names them (no snake-case conversion of a built message)
        try JSONDecoder().decode(V2Receipt.self, from: try await request("POST", "/v1/phone/messages",
                                                                         raw: (Data(message.canonical.utf8), "application/json"), keepURLError: true))
    }
    func feed(after: String?, limit: Int?) async throws -> PhoneItemsPage {
        var q: [String] = []
        if let after { q.append("after=\(after.addingPercentEncoding(withAllowedCharacters: .alphanumerics) ?? after)") }
        if let limit { q.append("limit=\(limit)") }
        return try JSONDecoder().decode(PhoneItemsPage.self, from: try await request("GET", "/v1/feed" + (q.isEmpty ? "" : "?" + q.joined(separator: "&"))))
    }
    func sendFeed(_ body: JSONValue) async throws -> FeedReceipt {
        try JSONDecoder().decode(FeedReceipt.self, from: try await request("POST", "/v1/feed/messages",
                                                                           raw: (Data(body.canonical.utf8), "application/json"), keepURLError: true))
    }
    func feedLive(after: String?) async throws -> AsyncThrowingStream<PhoneItem, Error> {
        guard let c = credentials, RelayURL.isSafe(base) else { throw RelayError.unauthorized }
        var req = URLRequest(url: URL(string: "/v1/feed/live", relativeTo: base)!.absoluteURL)
        req.setValue("text/event-stream", forHTTPHeaderField: "Accept")
        req.setValue(c.phoneId, forHTTPHeaderField: "X-Orch-Phone")
        req.setValue("Bearer \(c.token)", forHTTPHeaderField: "Authorization")
        if let after { req.setValue(after, forHTTPHeaderField: "Last-Event-ID") }
        req.timeoutInterval = 90   // the relay pings every 25 s; a silent minute and a half means the line is gone
        let (bytes, resp): (URLSession.AsyncBytes, URLResponse)
        do { (bytes, resp) = try await session.bytes(for: req, delegate: RelayRedirects.guardian) }
        catch { throw RelayError.network("Could not reach your workspace server. Check your connection.") }
        let status = (resp as? HTTPURLResponse)?.statusCode ?? 0
        if status == 401 { throw RelayError.unauthorized }
        guard status == 200 else { throw RelayError.api(status: status, code: "error", message: "The live list is not open (\(status)).") }
        return AsyncThrowingStream { cont in
            let task = Task {
                var parser = FeedEvents()
                do {
                    // byte by byte: `AsyncBytes.lines` drops the blank lines that end an event
                    var buf: [UInt8] = []
                    for try await b in bytes {
                        if b != 0x0A { buf.append(b); if buf.count > 1_048_576 { buf.removeAll() }; continue }
                        if let item = parser.line(String(decoding: buf, as: UTF8.self)) { cont.yield(item) }
                        buf.removeAll(keepingCapacity: true)
                    }
                    if let item = parser.line("") { cont.yield(item) }
                    cont.finish()
                } catch { cont.finish(throwing: error) }
            }
            cont.onTermination = { _ in task.cancel() }
        }
    }
    func blob(id: String) async throws -> Data {
        guard BlobID.isValid(id) else { throw RelayError.api(status: 404, code: "not_found", message: "Image not found.") }
        guard let c = credentials, RelayURL.isSafe(base) else { throw RelayError.unauthorized }
        var req = URLRequest(url: URL(string: "/v1/phone/blobs/\(id)", relativeTo: base)!.absoluteURL)
        req.setValue(c.phoneId, forHTTPHeaderField: "X-Orch-Phone")
        req.setValue("Bearer \(c.token)", forHTTPHeaderField: "Authorization")
        req.setValue(Self.appVersion, forHTTPHeaderField: "X-Orch-Version")
        let bytes: URLSession.AsyncBytes, resp: URLResponse
        do { (bytes, resp) = try await session.bytes(for: req, delegate: RelayRedirects.guardian) } catch { throw RelayError.network("Could not reach your workspace server. Check your connection.") }
        let status = (resp as? HTTPURLResponse)?.statusCode ?? 0
        guard (200..<300).contains(status) else { throw RelayError.api(status: status, code: "error", message: "Image not available.") }
        if resp.expectedContentLength > Int64(BlobID.maxBytes) { throw RelayError.api(status: 413, code: "too_large", message: "Image too large.") }
        // The file card shows how far a download is (ORCH-3434): every 256 KB, keyed by the blob id.
        let expected = resp.expectedContentLength
        defer { if expected > 0 { Task { @MainActor in TransferProgress.shared.end(id) } } }
        var d = Data()
        if expected > 0 { d.reserveCapacity(Int(expected)) }
        var nextReport = 256 * 1024
        // ORCH-4235: bytes are gathered in 64 KB chunks; one `Data.append` per byte made a 25 MB file 25 million appends
        let chunk = 64 * 1024
        var buf: [UInt8] = []
        buf.reserveCapacity(chunk)
        func land() throws {
            d.append(contentsOf: buf); buf.removeAll(keepingCapacity: true)
            if d.count > BlobID.maxBytes { throw RelayError.api(status: 413, code: "too_large", message: "Image too large.") }   // stop reading
            if expected > 0, d.count >= nextReport {
                nextReport = d.count + 256 * 1024
                let f = Double(d.count) / Double(expected)
                Task { @MainActor in TransferProgress.shared.set(id, f) }
            }
        }
        for try await b in bytes {
            buf.append(b)
            if buf.count >= chunk { try land() }
        }
        try land()
        return d
    }
}

/// The token is sent as a header, and URLSession keeps headers on a redirect: a redirect may only stay on the same
/// relay (same host and port) over a safe URL; anything else is not followed and the 3xx comes back as an error.
final class RelayRedirects: NSObject, URLSessionTaskDelegate, Sendable {
    static let guardian = RelayRedirects()

    static func allows(from original: URL?, to target: URL?) -> Bool {
        guard let original, let target, RelayURL.isSafe(target) else { return false }
        return original.host?.lowercased() == target.host?.lowercased() && original.port == target.port
            && (target.scheme?.lowercased() == "https" || original.scheme?.lowercased() == target.scheme?.lowercased())
    }

    func urlSession(_ session: URLSession, task: URLSessionTask, willPerformHTTPRedirection response: HTTPURLResponse,
                    newRequest request: URLRequest) async -> URLRequest? {
        Self.allows(from: task.originalRequest?.url, to: request.url) ? request : nil
    }
}

private struct AnyEncodable: Encodable {
    let wrapped: any Encodable
    init(_ w: any Encodable) { wrapped = w }
    func encode(to encoder: Encoder) throws { try wrapped.encode(to: encoder) }
}

enum BlobID {
    static let maxBytes = 25 * 1024 * 1024
    static func isValid(_ id: String) -> Bool { id.range(of: "^[A-Za-z0-9_-]{1,64}$", options: .regularExpression) != nil }
}

/// Links from a workspace are only opened when they are plain web addresses (never tel:, file:, custom schemes).
enum SafeLink {
    static func url(_ raw: String?) -> URL? {
        guard let raw, let u = URL(string: raw.trimmingCharacters(in: .whitespacesAndNewlines)),
              let scheme = u.scheme?.lowercased(), scheme == "https" || scheme == "http", let host = u.host, !host.isEmpty else { return nil }
        return u
    }
    static func host(_ raw: String?) -> String? { url(raw)?.host }
}

/// Decodes an image as a bounded thumbnail (never the full-size bitmap).
enum Thumbnail {
    static func image(from data: Data, maxPixel: Int = 2048) -> UIImage? {
        guard let src = CGImageSourceCreateWithData(data as CFData, [kCGImageSourceShouldCache: false] as CFDictionary) else { return nil }
        let opts: [CFString: Any] = [kCGImageSourceCreateThumbnailFromImageAlways: true, kCGImageSourceCreateThumbnailWithTransform: true,
                                     kCGImageSourceThumbnailMaxPixelSize: maxPixel, kCGImageSourceShouldCacheImmediately: true]
        return CGImageSourceCreateThumbnailAtIndex(src, 0, opts as CFDictionary).map { UIImage(cgImage: $0) }
    }

    /// Inline chat pictures never need more than this many pixels.
    static let inlineMaxPixel = 600
    nonisolated(unsafe) private static let cache: NSCache<NSString, UIImage> = {
        let c = NSCache<NSString, UIImage>(); c.countLimit = 120; c.totalCostLimit = 64 * 1024 * 1024; return c
    }()
    private static func key(_ id: String, _ maxPixel: Int) -> NSString { "\(id)#\(maxPixel)" as NSString }
    /// Already decoded picture for this blob id, or nil (cheap, safe on the main actor).
    static func cached(id: String, maxPixel: Int = inlineMaxPixel) -> UIImage? { cache.object(forKey: key(id, maxPixel)) }
    /// Decodes off the main actor and remembers the result per (id, size).
    static func decoded(id: String, data: Data, maxPixel: Int = inlineMaxPixel) async -> UIImage? {
        if let hit = cached(id: id, maxPixel: maxPixel) { return hit }
        let task: Task<UIImage?, Never> = Task.detached(priority: .userInitiated) { Thumbnail.image(from: data, maxPixel: maxPixel) }
        guard let decoded = await task.value else { return nil }
        let size = decoded.size, scale = decoded.scale
        let pixels: CGFloat = size.width * size.height * scale * scale
        cache.setObject(decoded, forKey: key(id, maxPixel), cost: Int(pixels) * 4)
        return decoded
    }
    static func evictAll() { cache.removeAllObjects() }
}

/// The last answer of a list endpoint and what it decoded to (ORCH-3460). With 30 workspaces x 200 chats a quiet refresh
/// spent most of its 640 ms decoding every ticket update again; the same bytes now return the same array (one byte
/// compare, and `updates != new` is then a pointer check). Keyed by relay and phone, so a new pairing never reuses it.
final class UnchangedDecode<T: Sendable>: @unchecked Sendable {
    private let lock = NSLock()
    private var last: (key: String, data: Data, value: T)?
    func hit(_ key: String, _ data: Data) -> T? {
        lock.lock(); defer { lock.unlock() }
        guard let last, last.key == key, last.data == data else { return nil }
        return last.value
    }
    func store(_ key: String, _ data: Data, _ value: T) { lock.lock(); last = (key, data, value); lock.unlock() }
}
enum DecodeCache { static let updates = UnchangedDecode<[TicketUpdate]>() }
