import AuthenticationServices
import CryptoKit
import UIKit

/// This phone's sign-in with the person's relay account (ORCH-6954, relay-api.md "A phone signs in"): the relay's
/// own page in the system's sign-in window, back to `orch://signin/back` with a code that only this app can use.
enum RelaySignIn {
    /// The relay address as typed ("relay.example.com" or with https://), reduced to its origin; nil when not safe.
    static func address(_ text: String) -> URL? {
        var t = text.trimmingCharacters(in: .whitespacesAndNewlines)
        if t.isEmpty { return nil }
        if !t.contains("://") { t = "https://" + t }
        guard var c = URLComponents(string: t), c.user == nil, c.password == nil, c.host?.isEmpty == false else { return nil }
        c.path = ""; c.query = nil; c.fragment = nil
        guard let url = c.url, RelayURL.isSafe(url) else { return nil }
        return url
    }

    /// A PKCE verifier or a state: 43 characters of base64url.
    static func secret() -> String {
        base64url(Data(SymmetricKey(size: .bits256).withUnsafeBytes { Array($0) }))
    }

    static func challenge(_ verifier: String) -> String {
        base64url(Data(SHA256.hash(data: Data(verifier.utf8))))
    }

    private static func base64url(_ data: Data) -> String {
        data.base64EncodedString().replacingOccurrences(of: "+", with: "-")
            .replacingOccurrences(of: "/", with: "_").replacingOccurrences(of: "=", with: "")
    }

    /// The one-time code of the way back, only for the sign-in this app started (`state`).
    static func code(from url: URL, state: String) -> String? {
        guard url.scheme == "orch", url.host == "signin", url.path == "/back",
              let items = URLComponents(url: url, resolvingAgainstBaseURL: false)?.queryItems,
              items.first(where: { $0.name == "state" })?.value == state,
              let code = items.first(where: { $0.name == "code" })?.value, code.hasPrefix("sc_")
        else { return nil }
        return code
    }
}

/// Where the phone may send its token. ATS does not cover IP addresses or `.local` names, so the app checks itself:
/// https only, plain http just for this device's own loopback (the Simulator e2e talks to a local relay).
enum RelayURL {
    static func isSafe(_ url: URL) -> Bool {
        guard let host = url.host?.lowercased(), !host.isEmpty else { return false }
        switch url.scheme?.lowercased() {
        case "https": return true
        case "http": return ["127.0.0.1", "localhost", "::1"].contains(host)
        default: return false
        }
    }
}

/// The system's sign-in window. Ephemeral: it shares no cookies with Safari, so every sign-in asks again.
@MainActor final class RelaySignInWindow: NSObject, ASWebAuthenticationPresentationContextProviding {
    private var session: ASWebAuthenticationSession?

    func open(_ url: URL) async throws -> URL {
        defer { session = nil }
        return try await withCheckedThrowingContinuation { continuation in
            let s = ASWebAuthenticationSession(url: url, callback: .customScheme("orch")) { @Sendable back, error in
                if let back { continuation.resume(returning: back) }
                else { continuation.resume(throwing: error ?? CancellationError()) }
            }
            s.prefersEphemeralWebBrowserSession = true
            s.presentationContextProvider = self
            session = s
            if !s.start() { continuation.resume(throwing: CancellationError()) }
        }
    }

    func presentationAnchor(for session: ASWebAuthenticationSession) -> ASPresentationAnchor {
        UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.flatMap(\.windows).first(where: \.isKeyWindow)
            ?? ASPresentationAnchor()
    }
}
