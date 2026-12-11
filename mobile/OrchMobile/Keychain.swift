import Foundation
import Security

/// What a credential lookup found. `unavailable` is a read that failed (the phone is still locked after a restart, the
/// keychain is busy): the pairing may well be there, so nothing that belongs to it may be wiped on that answer.
enum CredentialRead: Equatable {
    case found(Credentials)
    case missing
    case unavailable(OSStatus)

    var credentials: Credentials? { if case .found(let c) = self { return c } else { return nil } }
    var isUnavailable: Bool { if case .unavailable = self { return true } else { return false } }
}

/// Where the app keeps its credentials. The Keychain in the app; tests inject a fake to replay read and write failures.
protocol CredentialStore {
    func read() -> CredentialRead
    /// False when the credentials were not stored: the caller must not act as if they were.
    func save(_ c: Credentials) -> Bool
    func delete()
}

struct KeychainCredentials: CredentialStore {
    func read() -> CredentialRead { Keychain.read() }
    func save(_ c: Credentials) -> Bool { Keychain.save(c) }
    func delete() { Keychain.delete() }
}

/// Token and phone id live in the Keychain, nothing else is stored.
enum Keychain {
    private static let service = "io.severin.orch.mobile"
    private static let account = "credentials"

    private static var query: [String: Any] {
        [kSecClass as String: kSecClassGenericPassword, kSecAttrService as String: service, kSecAttrAccount as String: account]
    }

    static func load() -> Credentials? { read().credentials }

    /// Only "no such item" counts as missing; any other failed lookup is `unavailable`. A stored item that does not
    /// decode stays unreadable on every try, so it counts as missing.
    static func read() -> CredentialRead {
        var q = query
        q[kSecReturnData as String] = true
        q[kSecMatchLimit as String] = kSecMatchLimitOne
        var out: AnyObject?
        let status = SecItemCopyMatching(q as CFDictionary, &out)
        if status == errSecItemNotFound { return .missing }
        guard status == errSecSuccess else { return .unavailable(status) }
        guard let data = out as? Data, let c = try? JSONDecoder().decode(Credentials.self, from: data) else { return .missing }
        return .found(c)
    }

    /// Updates in place, so a failed write never leaves the phone without its token. This device only: never in a
    /// backup or iCloud Keychain; readable after the first unlock so a refresh in the background works.
    @discardableResult
    static func save(_ c: Credentials) -> Bool {
        guard let data = try? JSONEncoder().encode(c) else { return false }
        let attributes: [String: Any] = [kSecValueData as String: data,
                                         kSecAttrAccessible as String: kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly]
        let updated = SecItemUpdate(query as CFDictionary, attributes as CFDictionary)
        if updated == errSecSuccess { return true }
        guard updated == errSecItemNotFound else { return false }
        return SecItemAdd(query.merging(attributes) { _, new in new } as CFDictionary, nil) == errSecSuccess
    }

    /// How the stored item may be read (`kSecAttrAccessible…`); nil when nothing is stored.
    static func accessibility() -> String? {
        var q = query
        q[kSecReturnAttributes as String] = true
        q[kSecMatchLimit as String] = kSecMatchLimitOne
        var out: AnyObject?
        guard SecItemCopyMatching(q as CFDictionary, &out) == errSecSuccess, let a = out as? [String: Any] else { return nil }
        return a[kSecAttrAccessible as String] as? String
    }

    static func delete() { SecItemDelete(query as CFDictionary) }
}

/// A sign-out the relay has not heard yet (ORCH-3695): the phone is signed out here at once, but its old sign-in is kept
/// in this one keychain item until the relay takes the sign-out, so the token is revoked and pushes stop. This device
/// only, never in a backup; deleted as soon as the relay answered.
enum PendingSignOut {
    private static let service = "io.severin.orch.mobile"
    private static let account = "pending-signout"

    private static var query: [String: Any] {
        [kSecClass as String: kSecClassGenericPassword, kSecAttrService as String: service, kSecAttrAccount as String: account]
    }

    struct Store: Sendable {
        let load: @Sendable () -> Credentials?
        let save: @Sendable (Credentials) -> Void
        let delete: @Sendable () -> Void

        static let keychain = Store(
            load: {
                var q = PendingSignOut.query
                q[kSecReturnData as String] = true
                q[kSecMatchLimit as String] = kSecMatchLimitOne
                var out: AnyObject?
                guard SecItemCopyMatching(q as CFDictionary, &out) == errSecSuccess, let d = out as? Data else { return nil }
                return try? JSONDecoder().decode(Credentials.self, from: d)
            },
            save: { c in
                guard let data = try? JSONEncoder().encode(c) else { return }
                SecItemDelete(PendingSignOut.query as CFDictionary)
                var q = PendingSignOut.query
                q[kSecValueData as String] = data
                q[kSecAttrAccessible as String] = kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly
                SecItemAdd(q as CFDictionary, nil)
            },
            delete: { SecItemDelete(PendingSignOut.query as CFDictionary) }
        )

        static func memory() -> Store {
            let box = Box()
            return Store(load: { box.value }, save: { box.value = $0 }, delete: { box.value = nil })
        }
        private final class Box: @unchecked Sendable { var value: Credentials? }
    }

    /// True when the relay may still hold the sign-in after this failure (no network, timeout, busy, 5xx): try again
    /// later. A 401 (already gone) or another refusal ends it.
    static func shouldRetry(_ error: Error) -> Bool {
        if error is URLError { return true }
        switch error as? RelayError {
        case .network?: return true
        case .api(let status, _, _)?: return status >= 500 || status == 408 || status == 429
        default: return false
        }
    }
}
