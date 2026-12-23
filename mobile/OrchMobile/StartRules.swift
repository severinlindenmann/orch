import Foundation
import Network

// The Start tab (ORCH-3542, owner picks D1 + S3): each workspace with its pinned pages and apps and its dashboard.
// Logic only, no views. The relay hands the list (`GET /v1/phone/workspaces` `pins`, `dashboard_url`); the phone keeps
// nothing of its own. A dashboard opens at the address the relay admin set and the person signs in there the normal
// way (password and authenticator code, 30 days): the phone adds no sign-in of its own.

/// What a tile does when tapped.
enum StartOpen: Equatable, Sendable {
    /// A shared file with its key: the app's own viewer decrypts it on the phone (PublishPage.swift).
    case viewer(URL)
    /// An app or a page: the in-app browser.
    case browser(URL)
}

struct StartTile: Equatable, Identifiable, Sendable {
    let id: String
    let title: String
    let kind: String
    let open: StartOpen
    var symbol: String { kind == "file" ? "doc.text" : "square.grid.2x2" }
}

struct StartRow: Equatable, Identifiable, Sendable {
    let id: String
    let name: String
    let icon: String?
    let color: String?
    let dashboard: URL?
    let tiles: [StartTile]
    /// ORCH-4525: under Hidden (N). nil = an older relay that keeps none: no Hide.
    var hidden: Bool? = nil
}

/// Whether the dashboard answers from this phone right now.
enum DashboardReach: Equatable, Sendable {
    case checking, reachable, unreachable
    var label: String {
        switch self {
        case .checking: return "checking"
        case .reachable: return "reachable"
        case .unreachable: return "not reachable from here"
        }
    }
}

enum StartRules {
    static let maxTiles = 50
    static let empty = "Nothing pinned. Pin pages in Publish on the computer."
    static let privateHint = "Some dashboards are only on the private network: the dot says if this phone gets there now."

    /// A dashboard address as the relay keeps it: `https://host[:port]` only. Anything else is not offered.
    static func dashboard(_ raw: String?) -> URL? {
        guard let raw, let c = URLComponents(string: raw), c.scheme?.lowercased() == "https",
              let host = c.host, !host.isEmpty, c.user == nil, c.password == nil, c.query == nil, c.fragment == nil,
              c.path.isEmpty || c.path == "/" else { return nil }
        return c.url
    }

    /// A pin's tile, or nil when its address would not open (not http(s), a user part, an odd kind).
    static func tile(_ p: WorkspacePin, index: Int, workspace: String) -> StartTile? {
        guard p.kind == "file" || p.kind == "app", let url = SafeLink.url(p.url),
              let c = URLComponents(url: url, resolvingAgainstBaseURL: false), c.user == nil, c.password == nil else { return nil }
        let title = p.title.split(whereSeparator: \.isNewline).joined(separator: " ").trimmingCharacters(in: .whitespaces)
        guard !title.isEmpty else { return nil }
        let open: StartOpen = PublishLink(url) != nil ? .viewer(url) : .browser(url)
        return StartTile(id: "\(workspace)#\(index)", title: String(title.prefix(80)), kind: p.kind, open: open)
    }

    /// The rows in the order the relay lists the workspaces (the same order as Chats' workspace list).
    static func rows(_ workspaces: [Workspace]) -> [StartRow] {
        workspaces.map { w in
            let tiles = (w.pins ?? []).prefix(maxTiles).enumerated().compactMap { tile($0.element, index: $0.offset, workspace: w.id) }
            return StartRow(id: w.id, name: w.displayName, icon: w.icon, color: w.color,
                            dashboard: dashboard(w.dashboardUrl), tiles: tiles, hidden: w.hidden)
        }
    }

    /// Only workspaces with something to open: a dashboard or a pinned page (owner 11 Dec, ORCH-3999: an empty card
    /// per workspace was noise). Same order as `rows`.
    static func shown(_ rows: [StartRow]) -> [StartRow] {
        rows.filter { $0.dashboard != nil || !$0.tiles.isEmpty }
    }

    /// The cards, and the ones the person hid (ORCH-4525): under Hidden (N) every hidden workspace is listed, also one
    /// with nothing to open here, so it can always be shown again.
    static func listed(_ rows: [StartRow]) -> [StartRow] { shown(rows).filter { $0.hidden != true } }
    static func away(_ rows: [StartRow]) -> [StartRow] { rows.filter { $0.hidden == true } }
    static func awayTitle(_ count: Int) -> String { "Hidden (\(count))" }

    /// The private-network hint shows only when at least one dashboard did not answer.
    static func showsPrivateHint(_ reach: [String: DashboardReach]) -> Bool {
        reach.values.contains(.unreachable)
    }
}

/// Tries the dashboard address once, with nothing of the person's: an ephemeral session (no cookies, no cache, no
/// stored credentials), a short timeout, and no redirect followed. Any HTTP answer (a sign-in page, 401, a redirect)
/// means the phone gets there; no answer means it does not (often a dashboard only on the private network).
final class DashboardProbe: NSObject, URLSessionTaskDelegate, @unchecked Sendable {
    static let shared = DashboardProbe()
    private lazy var session: URLSession = {
        let c = URLSessionConfiguration.ephemeral
        c.timeoutIntervalForRequest = 8
        c.timeoutIntervalForResource = 10
        c.httpCookieStorage = nil
        c.httpShouldSetCookies = false
        c.urlCredentialStorage = nil
        c.urlCache = nil
        c.requestCachePolicy = .reloadIgnoringLocalAndRemoteCacheData
        c.waitsForConnectivity = false
        return URLSession(configuration: c, delegate: self, delegateQueue: nil)
    }()

    /// ORCH-3999 (owner 11 Dec: "not reachable" while the private network was on and the dashboard opened): a first
    /// answer over a private network that just came up can take longer than the old 4 s, so a miss is tried once more
    /// before the dot says no. The Start tab asks again whenever it shows, the app comes back or the network changes.
    func reach(_ url: URL) async -> DashboardReach {
        for attempt in 0..<2 {
            if await answers(url) { return .reachable }
            if Task.isCancelled { return .checking }
            if attempt == 0 { try? await Task.sleep(for: .seconds(1)) }
        }
        return .unreachable
    }

    private func answers(_ url: URL) async -> Bool {
        var r = URLRequest(url: url)
        r.httpMethod = "HEAD"
        do {
            let (_, resp) = try await session.data(for: r)
            return resp is HTTPURLResponse
        } catch {
            return false
        }
    }

    // only the address the relay admin set is tried: a redirect is an answer, never followed
    func urlSession(_ session: URLSession, task: URLSessionTask, willPerformHTTPRedirection response: HTTPURLResponse,
                    newRequest request: URLRequest) async -> URLRequest? { nil }
}

/// Each change of the phone's network (Wi-Fi, mobile data, the private network coming up or going): the Start tab checks
/// its dashboards again (ORCH-3999). The first value comes at once.
enum NetworkChanges {
    static func stream() -> AsyncStream<Void> {
        AsyncStream { c in
            let monitor = NWPathMonitor()
            monitor.pathUpdateHandler = { _ in c.yield() }
            c.onTermination = { _ in monitor.cancel() }
            monitor.start(queue: DispatchQueue(label: "orch.start.network"))
        }
    }
}
