import Foundation
import Security
import UniformTypeIdentifiers

// Send to orch (ORCH-4004): the share extension starts the upload of the shared originals in a background URLSession,
// so they go up even when the person never opens orch (spike finding 3). iOS finishes the upload after the extension is
// gone and wakes the app, which records the blob ids and sends the drop message (with the phone's own key, which
// the extension never sees). Built into the app and the share extension.

/// What the extension needs to upload a file (`POST /v1/phone/blobs`) and nothing else: the relay address, this phone's
/// id and its relay token. In a keychain group only the app and the share extension have (`io.severin.orch.share`; the
/// notification extension has no access), this device only, readable after the first unlock; written by the app while
/// paired, deleted at sign-out or a new pairing.
struct ShareUploadPass: Codable, Sendable, Equatable {
    var relay: URL
    var phoneId: String
    var token: String

    private static let service = "io.severin.orch.mobile"
    private static let account = "share-upload-v1"
    private static var group: String {
        (Bundle.main.object(forInfoDictionaryKey: "AppIdentifierPrefix") as? String ?? "") + "io.severin.orch.share"
    }
    private static var query: [String: Any] {
        [kSecClass as String: kSecClassGenericPassword, kSecAttrService as String: service, kSecAttrAccount as String: account,
         kSecAttrAccessGroup as String: group]
    }

    static func read() -> ShareUploadPass? {
        var q = query
        q[kSecReturnData as String] = true
        q[kSecMatchLimit as String] = kSecMatchLimitOne
        var out: AnyObject?
        guard SecItemCopyMatching(q as CFDictionary, &out) == errSecSuccess, let d = out as? Data else { return nil }
        return try? JSONDecoder().decode(ShareUploadPass.self, from: d)
    }

    /// nil deletes it. Only a relay address that is safe to send the token to (https, or a local test relay).
    static func save(_ pass: ShareUploadPass?) {
        guard read() != pass else { return }
        SecItemDelete(query as CFDictionary)
        guard let pass, isSafe(pass.relay), let data = try? JSONEncoder().encode(pass) else { return }
        var q = query
        q[kSecValueData as String] = data
        q[kSecAttrAccessible as String] = kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly
        SecItemAdd(q as CFDictionary, nil)
    }

    static func isSafe(_ url: URL) -> Bool {
        guard let host = url.host?.lowercased(), !host.isEmpty else { return false }
        switch url.scheme?.lowercased() {
        case "https": return true
        case "http": return ["127.0.0.1", "localhost", "::1"].contains(host)
        default: return false
        }
    }

    /// The upload request of one shared file (the relay checks the token, the size and the daily budget).
    func uploadRequest(mime: String, version: String?) -> URLRequest? {
        guard Self.isSafe(relay), let url = URL(string: "/v1/phone/blobs", relativeTo: relay)?.absoluteURL else { return nil }
        var req = URLRequest(url: url)
        req.httpMethod = "POST"
        req.setValue("application/json", forHTTPHeaderField: "Accept")
        req.setValue(phoneId, forHTTPHeaderField: "X-Orch-Phone")
        req.setValue("Bearer \(token)", forHTTPHeaderField: "Authorization")
        if let version { req.setValue(version, forHTTPHeaderField: "X-Orch-Version") }
        req.setValue(mime, forHTTPHeaderField: "Content-Type")
        return req
    }
}

/// The background sessions of shared files. The app's own and the extension's have different names (one process per
/// session name at a time); iOS wakes the app for either, and the app's delegate records the answers.
enum ShareSessions {
    static let app = "io.severin.orch.drops"
    /// One session per share (two shares at once never use one name in two processes): "<share>.<drop id>".
    static let share = "io.severin.orch.drops.share"
    static func share(_ drop: String) -> String { share + "." + drop }
    static func isOurs(_ identifier: String) -> Bool { identifier == app || identifier.hasPrefix(share + ".") }

    static func configuration(_ identifier: String) -> URLSessionConfiguration {
        let c = URLSessionConfiguration.background(withIdentifier: identifier)
        c.sharedContainerIdentifier = SharedDropStore.appGroup
        c.isDiscretionary = false
        c.sessionSendsLaunchEvents = true
        c.httpMaximumConnectionsPerHost = 1   // the relay takes one upload per phone at a time
        c.timeoutIntervalForResource = 24 * 3600
        return c
    }

    /// The MIME type a file goes up with (a hint only: the relay serves every blob as bytes).
    static func mime(_ type: String) -> String {
        let m = UTType(type)?.preferredMIMEType?.lowercased() ?? "application/octet-stream"
        let ok = m.range(of: "^[a-z0-9][a-z0-9.+-]{0,63}/[a-z0-9][a-z0-9.+-]{0,63}$", options: .regularExpression) != nil
        return ok ? m : "application/octet-stream"
    }

    /// The task's name: "<drop id>/<file>", so whoever gets the answer knows where it belongs.
    static func describe(_ drop: String, _ file: String) -> String { drop + "/" + file }
    static func parts(_ description: String?) -> (drop: String, file: String)? {
        let p = (description ?? "").split(separator: "/", maxSplits: 1).map(String.init)
        return p.count == 2 ? (p[0], p[1]) : nil
    }

    /// A refusal of the file itself (bad, too big, not valid). A sign-in problem (401, 403), busy or a timeout waits instead:
    /// it works again after the phone is paired again or the relay has room.
    static func isContentRefusal(_ status: Int) -> Bool { [400, 413, 422].contains(status) }

    /// What one finished upload said: the relay's blob, or nil with `refused` for a clear 4xx (not busy, not timeout).
    static func answer(status: Int, body: Data, failed: Bool) -> (upload: SharedUpload?, refused: Bool) {
        guard !failed else { return (nil, false) }
        if (200..<300).contains(status) {
            let d = JSONDecoder()
            d.keyDecodingStrategy = .convertFromSnakeCase
            return (try? d.decode(SharedUpload.self, from: body), false)
        }
        return (nil, ShareSessions.isContentRefusal(status))
    }
}

/// The relay's answer to one upload (`POST /v1/phone/blobs`).
struct SharedUpload: Codable, Sendable, Equatable { var blobId: String; var size: Int; var sha256: String }
