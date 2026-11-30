import Foundation
import Security

/// Where the points go: the blog's base URL and the phone key (the server's
/// MINI_GPS_TOKEN). The key can only send points, never read anything.
struct Setup: Codable, Equatable {
    let server: URL
    let token: String

    /// The GPS endpoint for this server, relative to its base path, so a site
    /// under a path prefix (…/a/travel) works the same as one at the root.
    var gpsURL: URL { server.appendingPathComponent("api/gps") }

    /// Reads what the setup QR code carries. Two shapes are accepted:
    /// - a link `minigps://setup?server=<url>&token=<key>` (the same link also
    ///   opens the app when tapped on the phone)
    /// - JSON `{"server": "<url>", "token": "<key>"}`
    /// Only http(s) servers are accepted; plain http only for local addresses.
    static func parse(_ text: String) -> Setup? {
        let raw = text.trimmingCharacters(in: .whitespacesAndNewlines)
        var server: String?
        var token: String?
        if raw.hasPrefix("{"), let data = raw.data(using: .utf8),
           let obj = try? JSONSerialization.jsonObject(with: data) as? [String: Any] {
            server = obj["server"] as? String
            token = obj["token"] as? String
        } else if let comps = URLComponents(string: raw), comps.scheme == "minigps" {
            server = comps.queryItems?.first { $0.name == "server" }?.value
            token = comps.queryItems?.first { $0.name == "token" }?.value
        }
        guard let s = server, var url = URL(string: s), let t = token,
              !t.isEmpty, t.count <= 512, !t.contains(where: \.isWhitespace),
              let scheme = url.scheme?.lowercased(), let host = url.host?.lowercased()
        else { return nil }
        // A user name or password in the address only serves to disguise the host.
        if url.user != nil || url.password != nil { return nil }
        // A blog address has no query or fragment; either could pad what the
        // confirmation shows.
        if url.query != nil || url.fragment != nil { return nil }
        // Plain ASCII hosts only (letters, digits, dots, hyphens, IP literals),
        // so the host shown in the confirmation is the host connected to.
        guard let encoded = URLComponents(url: url, resolvingAgainstBaseURL: false)?.percentEncodedHost,
              encoded.lowercased() == host,
              host.allSatisfy({ ("a"..."z").contains($0) || ("0"..."9").contains($0) || ".-:[]".contains($0) })
        else { return nil }
        if scheme == "http" {
            guard isLocal(host) else { return nil }
        } else if scheme != "https" {
            return nil
        }
        if url.absoluteString.hasSuffix("/") { url = URL(string: String(url.absoluteString.dropLast()))! }
        return Setup(server: url, token: t)
    }

    /// The whole address as shown to the person before they confirm it.
    var display: String { server.absoluteString }

    static func isLocal(_ host: String) -> Bool {
        host == "localhost" || host == "127.0.0.1" || host == "::1" || host.hasSuffix(".local")
            || host.hasPrefix("192.168.") || host.hasPrefix("10.")
    }
}

/// The setup lives in the Keychain, readable after the first unlock so a
/// background relaunch (significant change, visit, fence exit) can upload.
/// Never in UserDefaults, never in a backup.
enum SetupStore {
    private static let service = "io.severin.mini.gps"
    private static let account = "setup"

    static func load() -> Setup? {
        var query = base
        query[kSecReturnData as String] = true
        query[kSecMatchLimit as String] = kSecMatchLimitOne
        var out: AnyObject?
        guard SecItemCopyMatching(query as CFDictionary, &out) == errSecSuccess,
              let data = out as? Data else { return nil }
        return try? JSONDecoder().decode(Setup.self, from: data)
    }

    @discardableResult
    static func save(_ setup: Setup) -> Bool {
        guard let data = try? JSONEncoder().encode(setup) else { return false }
        SecItemDelete(base as CFDictionary)
        var add = base
        add[kSecValueData as String] = data
        add[kSecAttrAccessible as String] = kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly
        return SecItemAdd(add as CFDictionary, nil) == errSecSuccess
    }

    static func clear() { SecItemDelete(base as CFDictionary) }

    private static var base: [String: Any] {
        [kSecClass as String: kSecClassGenericPassword,
         kSecAttrService as String: service,
         kSecAttrAccount as String: account]
    }
}
