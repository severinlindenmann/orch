import AppKit
import Foundation

// `orch-companion --mac-agent <home>`: the Mac part with no windows, driven by one command per line on stdin and
// answering one JSON object per line on stdout. Only for tests (relay/tests/mac_companion.rs) and only with plain
// test keys (ORCH_COMPANION_TEST_KEYS): it never touches the Secure Enclave or the Keychain.
//   signin <origin> <listen address> <name>   → {"signin_url"}; then: callback <url> → {"signed_in"} or {"error"}
//   places | tick <ws> | untick <ws> | code <ws> <digits> | rule <feature> off|ask|allowed | answer <mq> once|always|no
//   state | activity | grants | signout | quit
//   wave 2 (ORCH-4580), a test Mac: no event is listened to or posted, the clipboard is not touched:
//   front <bundle id> | owner key|click|scroll|move <dx> <dy> | lock | offer <ws> <minutes> <bundle id> | resume | posted
// Cards come as {"card": {...}} lines while they are open; {"session": sid} when one starts, {"stopped": reason}.

@MainActor
final class MacAgent {
    let link: MacLink
    var pendingCallback: CheckedContinuation<URL, Error>?
    var front = "com.apple.iWork.Numbers"
    var locked = false
    let control = MacTestControl()

    init(home: URL, keys: URL) {
        link = MacLink(home: home, keys: FileMacKeyStore(dir: keys), tokens: FileTokenStore(file: keys.appendingPathComponent("mac-token")))
        link.showCard = { [weak self] a, _ in
            self?.out(["card": ["request": a.request, "ws": a.ws, "ws_name": a.wsName, "ws_short": a.wsShort, "ticket": a.ticket,
                                "ticket_title": a.ticketTitle, "action": a.action, "what": a.what, "can_always": a.canAlways]])
        }
        link.notify = { [weak self] t in self?.out(["notice": t]) }
        link.sys = MacSystem(screenClosed: { [weak self] in self?.locked ?? true }, trusted: { true },
                             frontBundle: { [weak self] in self?.front ?? "" }, beginWatch: { _ in true }, endWatch: { _ in },
                             keepClipboard: { _ in }, putBackClipboard: { _ in }, opensWeb: { $0.hasPrefix("org.test.browser") })
        link.control = control
        link.signReady = true  // the agent prints the sign as {"session": sid} lines
        control.front = { [weak self] in self?.front ?? "" }
        link.showSession = { [weak self] s in self?.out(s.map { ["session": $0.sid] } ?? ["session_over": true]) }
        link.showStopped = { [weak self] _, why in self?.out(["stopped": why.rawValue]) }
    }

    func out(_ o: [String: Any]) {
        guard let d = try? JSONSerialization.data(withJSONObject: o, options: [.sortedKeys]) else { return }
        FileHandle.standardOutput.write(d + Data("\n".utf8))
    }

    func state() -> [String: Any] {
        var rounds: [String: Any] = [:]
        for (ws, r) in link.rounds {
            let st: String
            switch r.state {
            case .waiting: st = "waiting"
            case .typeA: st = "type_a"
            case .showB: st = "show_b"
            case let .failed(w): st = "failed:" + w
            }
            rounds[ws] = ["round": r.id, "state": st, "code_b": r.state == .showB ? r.codeB : ""]
        }
        return ["signed_in": link.signedIn, "device": link.device?.device ?? "", "online": link.online, "ticked": link.ticked,
                "checked": link.checked.mapValues { ["name": $0.name, "short": $0.short, "seal": !$0.seal.isEmpty, "key_changed": $0.keyChanged] },
                "rounds": rounds, "cards": link.openCards]
    }

    func run(_ line: String) async {
        let p = line.split(separator: " ", omittingEmptySubsequences: true).map(String.init)
        guard let cmd = p.first else { return }
        switch cmd {
        case "signin" where p.count >= 4:
            let err = await link.signIn(origin: p[1], name: p[3...].joined(separator: " "), base: p[2]) { [weak self] url in
                try await withCheckedThrowingContinuation { k in
                    self?.pendingCallback = k
                    self?.out(["signin_url": url.absoluteString])
                }
            }
            if let err { out(["error": err]) } else {
                link.startStream()
                out(["signed_in": link.device?.device ?? ""])
            }
        case "callback" where p.count == 2:
            if let u = URL(string: p[1]) { pendingCallback?.resume(returning: u) } else { pendingCallback?.resume(throwing: MacRefused("bad")) }
            pendingCallback = nil
        case "places":
            await link.refreshPlaces()
            out(["places": link.places.map { ["id": $0.id, "name": $0.name, "online": $0.online, "ticked": $0.ticked] }])
        case "tick" where p.count == 2:
            if link.places.isEmpty { await link.refreshPlaces() }
            let err = await link.tick(p[1])
            out(err.map { ["error": $0] } ?? ["tick": p[1], "state": state()])
        case "untick" where p.count == 2:
            await link.untick(p[1])
            out(["state": state()])
        case "code" where p.count == 3:
            let ok = await link.enterCodeA(p[1], p[2])
            out(["code_ok": ok, "state": state()])
        case "rule" where p.count == 3:
            if let r = MacRule(rawValue: p[2]) { link.setRule(p[1], r) }
            out(["ok": true])
        case "answer" where p.count == 3:
            let a: MacAnswer = p[2] == "once" ? .once : p[2] == "always" ? .always : .no
            link.answerCard(p[1], a)
            out(["answered": p[1]])
        case "state":
            out(["state": state()])
        case "activity":
            out(["activity": link.files.activity().map { ["ws": $0.ws, "ticket": $0.ticket, "action": $0.action, "outcome": $0.outcome,
                                                          "decided": $0.decided, "reason": $0.reason, "words": macOutcomeWords($0)] }])
        case "grants":
            out(["grants": link.validGrants().map { ["ws": $0.ws, "ticket": $0.ticket, "action": $0.action, "target": $0.target] }])
        case "signout":
            await link.signOut()
            out(["state": state()])
        case "front" where p.count == 2:
            front = p[1]
            _ = link.session.front(bundle: front, now: macMono())
            out(["ok": true])
        case "owner" where p.count >= 2:
            let input: MacOwnerInput
            switch p[1] {
            case "key": input = .key
            case "click": input = .click
            case "scroll": input = .scroll
            default: input = .move(dx: Double(p.count > 2 ? p[2] : "0") ?? 0, dy: Double(p.count > 3 ? p[3] : "0") ?? 0)
            }
            let stop = link.session.owner(input, now: macMono())
            out(["owner": p[1], "stop": stop?.rawValue ?? ""])
        case "lock":
            locked = true
            _ = link.session.tick(now: macMono(), locked: true, tapAlive: true, trusted: true, secureInput: false)
            out(["ok": true])
        case "offer" where p.count == 4:
            link.offerSession(ws: p[1], minutes: Int(p[2]) ?? 5, apps: [p[3]], sites: [])
            out(["ok": true])
        case "resume":
            out(["resumed": link.resumeSession()])
        case "posted":
            out(["posted": control.posted])
        case "quit":
            exit(0)
        default:
            out(["error": "unknown command"])
        }
    }
}

func runMacAgent(home: String) -> Never {
    guard let keys = ProcessInfo.processInfo.environment["ORCH_COMPANION_TEST_KEYS"], !keys.isEmpty else {
        FileHandle.standardError.write(Data("--mac-agent needs ORCH_COMPANION_TEST_KEYS\n".utf8))
        exit(2)
    }
    let homeURL = URL(fileURLWithPath: home)
    let keysURL = URL(fileURLWithPath: keys)
    Task { @MainActor in
        let agent = MacAgent(home: homeURL, keys: keysURL)
        agent.out(["ready": true])
        let lines = AsyncStream<String> { c in
            Thread {
                while let l = readLine() { c.yield(l) }
                c.finish()
            }.start()
        }
        for await l in lines {
            // each command runs on its own, so a card that waits does not block "answer"
            Task { @MainActor in await agent.run(l) }
        }
        exit(0)
    }
    dispatchMain()
}


/// The test Mac's hands: the same parsing, session, calm and limit checks as `MacControl`, but steps are written down
/// instead of posted, and the screen is a fixed window (its text goes through the same redaction).
final class MacTestControl: MacControlHandler {
    var posted: [String] = []
    var front: () -> String = { "" }

    func run(_ r: MacRequest, _ s: MacSession, core: MacSessionCore) async -> MacActionResult {
        await MainActor.run { runOnMain(r, s, core: core) }
    }

    @MainActor private func runOnMain(_ r: MacRequest, _ s: MacSession, core: MacSessionCore) -> MacActionResult {
        guard s.apps.contains(front().lowercased()), !macIsNeverListed(front()) else { core.setOutside(true); return .failed("app_not_allowed") }
        if r.action == "mac.screen_read" {
            guard core.take(steps: 0, reads: 1) else { return .failed("session_limit") }
            return done(screen())
        }
        guard let steps = macParseSteps(r.args) else { return .failed("bad_args") }
        guard core.take(steps: steps.count, reads: 0) else { return .failed("session_limit") }
        var n = 0
        for st in steps {
            // before every posted event, as on the real Mac: this session still runs and the owner is calm
            guard core.running?.sid == s.sid else { return finish(n, steps.count, "stopped") }
            guard core.calm(now: macMono()) else { return finish(n, steps.count, "owner_busy") }
            switch st {
            case let .click(t, b, c): posted.append("click \(t) \(b) \(c)")
            case let .type(text): posted.append("type " + text)
            case let .press(k): posted.append("press " + k.name)
            case let .scroll(t, dx, dy): posted.append("scroll \(t) \(dx) \(dy)")
            case let .drag(f, t): posted.append("drag \(f) \(t)")
            case let .wait(ms): posted.append("wait \(ms)")
            }
            n += 1
        }
        return finish(n, steps.count, nil)
    }

    private func screen() -> [String: Any] {
        ["app": front(), "window": macRedact("Offer Helvetia"),
         "items": [["el": "e1", "role": "AXTextField", "title": "Price", "value": macRedact("1250")],
                   ["el": "e2", "role": "AXTextField", "title": "Note", "value": macRedact("token ghp_abcdefghijklmnopqrstuvwxyz0123456789")]]]
    }

    private func finish(_ n: Int, _ of: Int, _ why: String?) -> MacActionResult {
        if let why { return MacActionResult(status: "failed", json: Array("{\"done\":\(n),\"of\":\(of),\"error\":\(MacCrypto.jstr(why))}".utf8), reason: why) }
        return done(["done": n, "of": of])
    }

    private func done(_ o: [String: Any]) -> MacActionResult {
        let d = (try? JSONSerialization.data(withJSONObject: o, options: [.sortedKeys])) ?? Data("{}".utf8)
        return MacActionResult(status: "done", json: Array(d))
    }
}
