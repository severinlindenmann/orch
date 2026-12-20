import AppKit
import Foundation

// `orch-companion --mac-agent <home>`: the Mac part with no windows, driven by one command per line on stdin and
// answering one JSON object per line on stdout. Only for tests (relay/tests/mac_companion.rs) and only with plain
// test keys (ORCH_COMPANION_TEST_KEYS): it never touches the Secure Enclave or the Keychain.
//   signin <origin> <listen address> <name>   → {"signin_url"}; then: callback <url> → {"signed_in"} or {"error"}
//   places | tick <ws> | untick <ws> | code <ws> <digits> | rule <feature> off|ask|allowed | answer <mq> once|always|no
//   state | activity | grants | signout | quit
// Cards come as {"card": {...}} lines while they are open.

@MainActor
final class MacAgent {
    let link: MacLink
    var pendingCallback: CheckedContinuation<URL, Error>?

    init(home: URL, keys: URL) {
        link = MacLink(home: home, keys: FileMacKeyStore(dir: keys), tokens: FileTokenStore(file: keys.appendingPathComponent("mac-token")))
        link.showCard = { [weak self] a, _ in
            self?.out(["card": ["request": a.request, "ws": a.ws, "ws_name": a.wsName, "ws_short": a.wsShort, "ticket": a.ticket,
                                "ticket_title": a.ticketTitle, "action": a.action, "what": a.what, "can_always": a.canAlways]])
        }
        link.notify = { [weak self] t in self?.out(["notice": t]) }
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
