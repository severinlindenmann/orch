import Foundation

// orch Companion: connects a request the Mac took (MacLink) to the actions (MacActions), ORCH-4901.
//
// MacLink did everything that decides before this is called: ticked and checked workspace, signature, the person's
// rule, limits, the card. Here only the shape changes, plus what no answer of the person could allow (`refusal`).

@MainActor
final class MacLinkActions: MacActionHandler {
    let mac: MacActions
    /// One file action after the other, away from the main thread: a search or a big file never holds up Stop or a card.
    let fileWork = DispatchQueue(label: "orch.mac.files", qos: .userInitiated)

    var pictureWait: TimeInterval = 20

    init(link: MacLink, home: URL) {
        // read when the action looks, not when the request came: a folder removed meanwhile is gone
        let picked = { [weak link] () -> [MacPickedFolder] in
            let read = { MainActor.assumeIsolated { (link?.settings.folders ?? []).map { MacPickedFolder(id: $0.id, name: $0.name, path: $0.path) } } }
            return Thread.isMainThread ? read() : DispatchQueue.main.sync(execute: read)
        }
        mac = MacActions(puts: MacPuts(home: home), folders: picked)
    }

    func refusal(_ r: MacRequest) async -> MacActionResult? {
        let no: MacResult?
        guard Self.fits(r.action, r.args) else { return Self.result(.refused("bad_args")) }
        switch r.action {
        case "mac.screenshot": no = mac.mayTakePicture() ? nil : .failed("no_screen_permission")
        case "mac.tell": no = mac.tell == nil ? .failed("no_card") : nil
        case "mac.open_url":
            // the host the card names and a grant or the list of hosts is about is the host that opens
            let u = r.args["url"]?.string ?? ""
            let opens = macOpenableURL(u)?.host?.lowercased()
            no = opens != nil && opens == macTarget(action: r.action, args: r.args, folders: []).host ? nil : .refused("not_https")
        case "mac.open_file":
            switch macOpens(r.args) {
            case "app": no = mac.apps().contains(r.args["app"]?.string ?? "") ? nil : .refused("app_not_in_list")
            case "reveal": no = known(r.args["reveal"]?.object?["folder"])
            default: no = nil
            }
        // the card shows the name as it came, so it must be the name the file gets
        case "mac.files_put": no = macCleanPutName(r.args["name"]?.string ?? "") == r.args["name"]?.string ? nil : .refused("bad_name")
        case "mac.files_list": no = r.args["folder"] == nil ? nil : known(r.args["folder"])
        case "mac.files_find", "mac.files_read", "mac.files_get": no = known(r.args["folder"])
        default: no = nil
        }
        return no.map(Self.result)
    }

    /// Only what the action uses, in the right form: a request with more could show one thing on the card and do another.
    static func fits(_ action: String, _ args: [String: MS.JSON]) -> Bool {
        let keys = Set(args.keys)
        let texts = { (must: Set<String>, may: Set<String>) in
            must.isSubset(of: keys) && keys.isSubset(of: must.union(may)) && args.values.allSatisfy { $0.string != nil }
        }
        switch action {
        case "mac.status", "mac.whats_open", "mac.clipboard_get": return keys.isEmpty
        case "mac.screenshot":
            switch args["target"] {
            case nil: return keys.isEmpty
            case .string("window"): return keys == ["target"]
            case .string("app"): return texts(["target", "app"], [])
            case .string("display"): return keys == ["target"] || (keys == ["target", "display"] && args["display"]?.int != nil)
            default: return false
            }
        case "mac.open_url": return texts(["url"], [])
        case "mac.open_file":
            guard keys == ["reveal"] else { return texts(["put_id"], []) || texts(["app"], []) }
            let r = args["reveal"]?.object ?? [:]
            return Set(r.keys) == ["folder", "path"] && r.values.allSatisfy { $0.string != nil }
        case "mac.files_list": return keys.isEmpty || texts(["folder"], ["path"])
        case "mac.files_find": return texts(["folder", "words"], [])
        case "mac.files_read", "mac.files_get": return texts(["folder", "path"], [])
        case "mac.files_put": return texts(["name"], [])
        case "mac.clipboard_set": return texts(["text"], [])
        case "mac.tell":
            return keys.isSubset(of: ["text", "options"]) && args["text"]?.string != nil
                && (args["options"] == nil || args["options"]?.array?.allSatisfy { $0.string != nil } == true)
        default: return false
        }
    }

    private func known(_ folder: MS.JSON?) -> MacResult? {
        mac.folders().contains { $0.id == folder?.string } ? nil : .refused("unknown_folder")
    }

    func preview(_ r: MacRequest) async -> MacActionResult { await run(r) { nil } }

    func run(_ r: MacRequest, still: @escaping @MainActor () -> String?) async -> MacActionResult {
        if let why = still() { return Self.result(.refused(why)) }
        let args = r.args.mapValues(Self.plain), mac = mac
        var got: MacResult = await withCheckedContinuation { k in
            let once = MacOnce { k.resume(returning: $0) }
            // it may have waited behind other files: Off, an untick or a sign-out since then counts
            let file = { (work: @escaping () -> Void) in
                self.fileWork.async {
                    if let why = DispatchQueue.main.sync(execute: { MainActor.assumeIsolated { still() } }) { once.end(.refused(why)) } else { work() }
                }
            }
            switch r.action {
            case "mac.files_put":
                file { once.end(r.file.isEmpty ? .failed("no_file") : mac.runPut(args, file: Data(r.file))) }
            case "mac.files_list", "mac.files_find", "mac.files_read", "mac.files_get":
                file { mac.run(r.action, args, workspaceName: r.wsName) { once.end($0) } }
            case "mac.screenshot":
                // a picture macOS never hands over must not keep one of the three cards for ever
                DispatchQueue.main.asyncAfter(deadline: .now() + pictureWait) { once.end(.failed("capture_failed")) }
                mac.run(r.action, args, workspaceName: r.wsName) { once.end($0) }
            default:
                mac.run(r.action, args, workspaceName: r.wsName) { once.end($0) }
            }
        }
        // a folder taken away while it was read
        if r.action.hasPrefix("mac.files_"), let f = r.args["folder"], known(f) != nil { got = .refused("unknown_folder") }
        return Self.result(got)
    }

    static func plain(_ v: MS.JSON) -> Any {
        switch v {
        case let .object(o): return o.mapValues(plain)
        case let .array(a): return a.map(plain)
        case let .string(s): return s
        case let .int(n): return Int(n)
        case let .bool(b): return b
        case .null: return NSNull()
        }
    }

    static func result(_ m: MacResult) -> MacActionResult {
        if m.status != "done" {
            var r = MacActionResult.failed(m.reason ?? "")
            r.status = m.status
            return r
        }
        guard let d = try? JSONSerialization.data(withJSONObject: m.json, options: [.sortedKeys]) else { return .failed("no_answer") }
        return MacActionResult(status: "done", json: [UInt8](d), file: [UInt8](m.file))
    }
}

/// The first answer counts, from whatever thread it comes.
private final class MacOnce {
    private let lock = NSLock()
    private var then: ((MacResult) -> Void)?
    init(_ then: @escaping (MacResult) -> Void) { self.then = then }
    func end(_ r: MacResult) {
        lock.lock()
        let t = then
        then = nil
        lock.unlock()
        t?(r)
    }
}

extension MacLink {
    /// The Mac part as the app runs it, with its actions.
    static func withActions(home: URL, keys: MacKeyStore, tokens: MacTokenStore) -> MacLink {
        let l = MacLink(home: home, keys: keys, tokens: tokens)
        l.actions = MacLinkActions(link: l, home: home)
        return l
    }
}
