import AppKit
import ApplicationServices
import Carbon
import CoreGraphics
import Foundation

// The steps of a watched session (ORCH-4580 wave 2, design note ORCH-4660 §2.2 and §3): click, type, press a key,
// scroll, drag, wait, and the front window as text. Every posted event is checked first, and a failed check stops the
// batch (fail closed): the session runs and is calm (no input of the person for 100 ms), the front app is one of the
// session's apps and never on the never-list, a browser's front tab is on one of the session's sites, the element
// under a click or the focused element belongs to that app's own process, and before every key no secure input, no
// password field, a readable focus, the same field the typing began in and no open menu.
// While an Open or Save window is in front only plain escape is sent. Pure parts: --mac-selftest.

// MARK: - pure parts

/// One step of `mac.control`, checked.
enum MacStep: Equatable {
    case click(target: MacPoint, button: String, count: Int)
    case type(String)
    case press(MacKey)
    case scroll(target: MacPoint, dx: Int, dy: Int)
    case drag(from: MacPoint, to: MacPoint)
    case wait(ms: Int)

    var isRead: Bool { false }
}

/// Where a step acts: an element id from the latest screen read (preferred) or a point in the front window.
enum MacPoint: Equatable {
    case el(String)
    case at(x: Double, y: Double)
}

/// One key with modifiers ("cmd+s", "shift+tab", "return").
struct MacKey: Equatable {
    var code: CGKeyCode
    var flags: CGEventFlags
    var name: String
}

let macKeyCodes: [String: CGKeyCode] = [
    "a": 0, "s": 1, "d": 2, "f": 3, "h": 4, "g": 5, "z": 6, "x": 7, "c": 8, "v": 9, "b": 11, "q": 12, "w": 13, "e": 14,
    "r": 15, "y": 16, "t": 17, "1": 18, "2": 19, "3": 20, "4": 21, "6": 22, "5": 23, "=": 24, "9": 25, "7": 26, "-": 27,
    "8": 28, "0": 29, "]": 30, "o": 31, "u": 32, "[": 33, "i": 34, "p": 35, "l": 37, "j": 38, "'": 39, "k": 40, ";": 41,
    "\\": 42, ",": 43, "/": 44, "n": 45, "m": 46, ".": 47, "`": 50,
    "return": 36, "tab": 48, "space": 49, "delete": 51, "escape": 53, "forwarddelete": 117, "home": 115, "end": 119,
    "pageup": 116, "pagedown": 121, "left": 123, "right": 124, "down": 125, "up": 126,
    "f1": 122, "f2": 120, "f3": 99, "f4": 118, "f5": 96, "f6": 97, "f7": 98, "f8": 100, "f9": 101, "f10": 109, "f11": 103, "f12": 111,
]

/// Keys a helper may press (an allowlist, never a block list): plain keys and Shift; with ⌘ only the editing and
/// app-internal shortcuts below; ⌥ only with arrows and delete; no Control, no ⌘⌥, no function keys (Mission Control,
/// Launchpad, Spotlight, force quit, Go to Folder, screenshots, lock, hide, quit and the macro editor all stay out).
let macCmdKeys: Set<String> = ["a", "c", "v", "x", "z", "s", "f", "g", "b", "i", "u", "n", "t", "w", "l", "k", "e", "d", "r",
                               "left", "right", "up", "down", "delete", "return", "[", "]", "=", "-"]
let macCmdShiftKeys: Set<String> = ["z", "g", "t", "left", "right", "up", "down", "[", "]"]
let macOptKeys: Set<String> = ["left", "right", "up", "down", "delete", "forwarddelete"]

/// In a browser, keys that go to another address or tab are never sent (the site check reads the tab before a key,
/// not where the key leads): ⌘L, ⌘T, ⌘N, ⌘K, ⌘[ ⌘], ⌘⇧T, ⌘⇧[ ⌘⇧], ⌘ with digits.
func macBrowserKeyRefused(_ k: MacKey) -> Bool {
    guard k.flags.contains(.maskCommand) else { return false }
    return ["l", "t", "n", "k", "[", "]", "left", "right", "up", "down", "r"].contains(k.name)
        || k.name.allSatisfy(\.isNumber)
}

func macKeyAllowed(_ k: MacKey) -> Bool {
    if k.name.hasPrefix("f"), k.name.count > 1, k.name.dropFirst().allSatisfy(\.isNumber) { return false }
    let cmd = k.flags.contains(.maskCommand), ctrl = k.flags.contains(.maskControl)
    let opt = k.flags.contains(.maskAlternate), shift = k.flags.contains(.maskShift)
    if ctrl { return false }
    if cmd && opt { return false }
    if cmd && shift { return macCmdShiftKeys.contains(k.name) && k.name != "g" }  // ⌘⇧G is Go to Folder
    if cmd { return macCmdKeys.contains(k.name) }
    if opt { return macOptKeys.contains(k.name) }
    return true  // a plain key or with Shift
}

/// "cmd+shift+s" -> the key, or nil (unknown key or modifier, or refused).
func macParseKey(_ s: String) -> MacKey? {
    let parts = s.lowercased().split(separator: "+").map(String.init)
    guard (1...4).contains(parts.count), let last = parts.last else { return nil }
    var flags: CGEventFlags = []
    for m in parts.dropLast() {
        switch m {
        case "cmd", "command": flags.insert(.maskCommand)
        case "shift": flags.insert(.maskShift)
        case "opt", "option", "alt": flags.insert(.maskAlternate)
        case "ctrl", "control": flags.insert(.maskControl)
        default: return nil
        }
    }
    guard let code = macKeyCodes[last] else { return nil }
    let k = MacKey(code: code, flags: flags, name: last)
    return macKeyAllowed(k) ? k : nil
}

/// Whether the app `pid` shows a menu (a context menu, a pop-up button's list, a menu of the menu bar): a window of
/// its own at the pop-up menu level. The focus check cannot tell: the text field stays focused under an open menu
/// while arrows and Return go to the menu (tried on macOS 27.0.1, ORCH-5004). No window list = open (fail closed).
func macMenuOpen(_ windows: [[String: Any]]?, pid: pid_t) -> Bool {
    guard let windows = windows else { return true }
    let level = Int(CGWindowLevelForKey(.popUpMenuWindow))
    return windows.contains {
        ($0[kCGWindowOwnerPID as String] as? NSNumber)?.int32Value == pid && ($0[kCGWindowLayer as String] as? NSNumber)?.intValue == level
    }
}

/// Why a key is not sent, or nil. Keys would go to an open menu, whose entries reach other apps (Services: Shortcuts,
/// Quick Actions). After a right-click they wait for a click, or an escape sent while the menu was there, because a slow
/// app's menu may not be on screen yet. Plain escape always passes: it only closes. `key` is nil for typed text.
func macKeyHeld(_ key: MacKey?, menuOpen: Bool, rightClicked: Bool) -> String? {
    if let k = key, k.name == "escape", k.flags.isEmpty { return nil }
    return menuOpen || rightClicked ? "menu_open" : nil
}

/// Whether a window is the system's Open or Save window, or a sheet on it (Go to Folder, Replace?), told by the
/// identifiers of the focused window and what holds it. Typing "/" there reaches every folder (tried on macOS 27.0.1,
/// ORCH-5004), so the person picks the file; a helper may only close it with plain escape.
/// Walks from `start` up to the application; an answer that failed or came late, or no application at the top, counts
/// as one. A web page is never one, and its elements carry names the page chose: the walk ends there.
func macInFilePanel<Node>(_ start: Node, now: () -> Double = macMono, attribute: (Node, String) -> Any?) -> Bool {
    let deadline = now() + 1
    var cur = start
    for _ in 0..<200 {
        guard now() < deadline, let role = attribute(cur, kAXRoleAttribute) as? String else { return true }
        if role == kAXApplicationRole || role == "AXWebArea" { return false }
        if role == kAXWindowRole || role == kAXSheetRole {
            let id = attribute(cur, "AXIdentifier")
            if id is MacReadFailed { return true }
            if let i = id as? String, ["save-panel", "open-panel", "GoToWindow"].contains(i) { return true }
        }
        guard let up = attribute(cur, kAXParentAttribute) as? Node else { return true }
        cur = up
    }
    return true
}

/// Seconds between a posted click or key and the next step's checks, so what it opened is there to be seen.
func macSettle(rightClick: Bool) -> Double { rightClick ? 0.5 : 0.3 }

func macParsePoint(_ v: MS.JSON?) -> MacPoint? {
    guard let o = v?.object else { return nil }
    if let el = o["el"]?.string, o.count == 1, el.hasPrefix("e"), el.count <= 8, el.dropFirst().allSatisfy(\.isNumber) { return .el(el) }
    if let x = o["x"]?.int, let y = o["y"]?.int, o.count == 2, (0...20000).contains(x), (0...20000).contains(y) {
        return .at(x: Double(x), y: Double(y))
    }
    return nil
}

/// The steps of `mac.control` (pure): 1 to 20, each one known shape, text at most 500 characters.
func macParseSteps(_ args: [String: MS.JSON]) -> [MacStep]? {
    guard Set(args.keys).isSubset(of: ["sid", "steps", "read_after"]), let raw = args["steps"]?.array, (1...20).contains(raw.count) else { return nil }
    var out: [MacStep] = []
    for r in raw {
        guard let o = r.object, o.count == 1 || (o.count <= 3 && o["click"] != nil), let (k, v) = o.first(where: { ["click", "type", "press", "scroll", "drag", "wait"].contains($0.key) }) else { return nil }
        switch k {
        case "click":
            guard let p = macParsePoint(v) else { return nil }
            let button = o["button"]?.string ?? "left"
            let count = Int(o["count"]?.int ?? 1)
            guard ["left", "right"].contains(button), (1...3).contains(count), Set(o.keys).isSubset(of: ["click", "button", "count"]) else { return nil }
            out.append(.click(target: p, button: button, count: count))
        case "type":
            guard let t = v.string, !t.isEmpty, t.count <= 500, !t.unicodeScalars.contains(where: { CharacterSet.controlCharacters.contains($0) && $0 != "\n" && $0 != "\t" }) else { return nil }
            out.append(.type(t))
        case "press":
            guard let s = v.string, let key = macParseKey(s) else { return nil }
            out.append(.press(key))
        case "scroll":
            guard let so = v.object, let p = macParsePoint(so["el"] != nil ? .object(["el": so["el"]!]) : .object(so.filter { $0.key == "x" || $0.key == "y" })),
                  let dx = so["dx"]?.int ?? 0 as Int64?, let dy = so["dy"]?.int ?? 0 as Int64?, abs(dx) <= 50, abs(dy) <= 50, dx != 0 || dy != 0 else { return nil }
            out.append(.scroll(target: p, dx: Int(dx), dy: Int(dy)))
        case "drag":
            guard let dobj = v.object, dobj.count == 2, let f = macParsePoint(dobj["from"]), let t = macParsePoint(dobj["to"]) else { return nil }
            out.append(.drag(from: f, to: t))
        case "wait":
            guard let ms = v.int, (1...2000).contains(ms) else { return nil }
            out.append(.wait(ms: Int(ms)))
        default: return nil
        }
    }
    return out
}

/// Names and labels of fields whose values are hidden on the Mac before a screen read leaves it (§3).
let macSecretWords = ["password", "passwort", "passcode", "pin", "code", "one-time", "otp", "token", "key", "secret", "card",
                      "cvc", "cvv", "iban", "security", "2fa", "verification"]

/// True when a field is named or labelled like a secret (its whole value is hidden).
func macLooksSecret(label: String, value: String) -> Bool {
    let l = label.lowercased()
    if macSecretWords.contains(where: { w in l.split(whereSeparator: { !$0.isLetter && !$0.isNumber && $0 != "-" }).contains { $0 == w || $0.hasPrefix(w) && w.count >= 4 } }) {
        return true
    }
    // card numbers (13 to 19 digits, spaces or dashes allowed)
    let v = value.trimmingCharacters(in: .whitespaces)
    let digits = v.filter(\.isNumber)
    if (13...19).contains(digits.count), v.allSatisfy({ $0.isNumber || $0 == " " || $0 == "-" }) { return true }
    return false
}

/// One word that looks like a token: a provider prefix, a JWT, a long hex or base64 run, or a long word of three kinds
/// of characters, whatever separators it holds.
func macTokenLike(_ w: Substring) -> Bool {
    let s = String(w)
    for p in ["sk-", "sk_live_", "sk_test_", "ghp_", "gho_", "ghs_", "github_pat_", "xoxb-", "xoxp-", "AKIA", "AIza", "glpat-", "-----BEGIN"]
    where s.contains(p) { return true }
    if s.hasPrefix("eyJ"), s.split(separator: ".").count >= 3 { return true }  // JWT
    var run = 0, best = 0
    for c in s.unicodeScalars {
        if CharacterSet.alphanumerics.contains(c) || c == "+" || c == "/" || c == "=" || c == "_" || c == "-" { run += 1; best = max(best, run) } else { run = 0 }
    }
    // a run of 32 or more hex characters anywhere in the word
    var hex = 0
    for c in s { hex = c.isHexDigit ? hex + 1 : 0; if hex >= 32 { return true } }
    if best >= 40 { return true }
    // random-looking: long, three kinds of characters, and they change kind often (words and dates do not),
    // whatever separators sit between the parts
    let alnum = s.filter { $0.isLetter || $0.isNumber }
    if alnum.count >= 20 {
        func kind(_ c: Character) -> Int { c.isNumber ? 0 : (c.isUppercase ? 1 : 2) }
        let kinds = Set(alnum.map(kind)).count
        var changes = 0
        var last = -1
        for c in alnum { let k = kind(c); if last >= 0 && k != last { changes += 1 }; last = k }
        if kinds >= 3 && changes * 3 >= alnum.count { return true }
    }
    return false
}

/// Text that leaves the Mac in a screen read: token-like words become [hidden].
func macRedact(_ text: String) -> String {
    guard text.contains(where: { !$0.isWhitespace }) else { return text }
    // every word (split on any whitespace) and every piece of it between = : " ' , ; ( ) < > [ ] { } is checked;
    // a word with any token-like piece is hidden whole
    let seps = CharacterSet(charactersIn: "=:\"',;()<>[]{}|`")
    var out = "", word = ""
    func flush() {
        if word.isEmpty { return }
        let ws = Substring(word)
        let pieces = word.unicodeScalars.split(whereSeparator: { seps.contains($0) }).map { Substring(String(String.UnicodeScalarView($0))) }
        out += (macTokenLike(ws) || pieces.contains(where: macTokenLike)) ? "[hidden]" : word
        word = ""
    }
    for ch in text {
        if ch.isWhitespace { flush(); out.append(ch) } else { word.append(ch) }
    }
    flush()
    return out
}

/// One-time codes: 4 to 8 digit runs are hidden when the text or its label speaks of a code.
let macCodeWords = ["code", "verification", "verify", "otp", "passcode", "pin", "2fa", "one-time", "einmal", "bestätigung", "token"]
func macHideCodes(_ text: String, context: String) -> String {
    let c = (context + " " + text).lowercased()
    guard macCodeWords.contains(where: { c.contains($0) }) else { return text }
    // a run is digits with single spaces, dashes or dots between them ("482 913", "48-29-13")
    let chars = Array(text)
    var out = "", i = 0
    while i < chars.count {
        guard chars[i].isASCII, chars[i].isNumber else { out.append(chars[i]); i += 1; continue }
        var j = i, digits = 0
        while j < chars.count {
            if chars[j].isASCII, chars[j].isNumber { digits += 1; j += 1; continue }
            if " -.".contains(chars[j]), j + 1 < chars.count, chars[j + 1].isASCII, chars[j + 1].isNumber { j += 1; continue }
            break
        }
        if (4...10).contains(digits) { out += "[hidden]" }
        else if digits > 10 {
            // several codes in a row (or a code next to a date): each group of 4 to 8 digits is hidden on its own
            var g = ""
            func put() { out += (4...8).contains(g.count) ? "[hidden]" : g; g = "" }
            for c in chars[i..<j] { if c.isNumber { g.append(c) } else { put(); out.append(c) } }
            put()
        } else { out += String(chars[i..<j]) }
        i = j
    }
    return out
}

/// An address as it leaves the Mac: scheme, host and path only (no query, fragment or sign-in part), redacted.
func macCleanAddress(_ u: String) -> String {
    guard var c = URLComponents(string: u) else { return "" }
    c.query = nil; c.fragment = nil; c.user = nil; c.password = nil
    return macRedact(String((c.string ?? "").prefix(2048)))
}

/// A provider's answer when a call failed or timed out, which is not the same as "this element has no such attribute".
struct MacReadFailed {}

/// One read's bounded AX access, also used with an in-memory tree in the selftest.
/// Each provider call checks the same deadline and cancellation; children are fetched one at a time.
final class MacScreenTree<Node> {
    var now: () -> Double = macMono
    var allowed: () -> Bool = { true }
    let attribute: (Node, String) -> Any?
    let child: (Node, Int) -> Node?
    let same: (Node, Node) -> Bool
    let deadline: Double
    private var calls = 0
    private var visits = 0
    private(set) var cut = false
    private var full = false
    private var failures = 0
    private(set) var elements: [String: Node] = [:]

    init(deadline: Double, attribute: @escaping (Node, String) -> Any?,
         child: @escaping (Node, Int) -> Node?, same: @escaping (Node, Node) -> Bool) {
        self.deadline = deadline; self.attribute = attribute; self.child = child; self.same = same
    }

    func live() -> Bool {
        guard !cut, now() < deadline, calls < 24000, allowed(), now() < deadline else { cut = true; return false }
        return true
    }

    func value(_ e: Node, _ name: String) -> Any? {
        guard live() else { return nil }
        calls += 1
        let result = attribute(e, name)
        if result is MacReadFailed { failures += 1; return nil }
        return live() ? result : nil
    }

    func text(_ e: Node, _ name: String) -> String? { value(e, name) as? String }

    /// The last look before a result goes out. It works after the read hit a limit (a long page is given in part),
    /// but never after a stop. Each call is bounded by the provider's own timeout.
    func recheck(_ e: Node, _ name: String) -> Any? {
        guard allowed() else { return nil }
        let result = attribute(e, name)
        return allowed() ? result : nil
    }

    func frame(_ e: Node) -> CGRect? {
        guard let p = value(e, kAXPositionAttribute) as? CGPoint,
              let s = value(e, kAXSizeAttribute) as? CGSize else { return nil }
        return CGRect(origin: p, size: s)
    }

    /// A browser read needs focus inside the active page. Chrome, other tabs and ambiguous roots fail closed.
    func page(_ focus: Node?, window: Node, address: String) -> Node? {
        var cur = focus
        var page: Node?
        for _ in 0..<60 {
            guard let e = cur, live() else { return nil }
            if same(e, window) { return page }
            if text(e, kAXRoleAttribute) == "AXWebArea" {
                guard page == nil, text(e, "AXURL") == address else { return nil }
                page = e
            }
            cur = value(e, kAXParentAttribute) as? Node
        }
        return nil
    }

    func read(window: Node, focus: Node?, address: String?, depth: Int) -> [String: Any] {
        let root: Node
        if let address = address {
            guard let p = page(focus, window: window, address: address) else { return ["items": [], "cut": "page_unavailable"] }
            root = p
        } else { root = window }
        let wf = frame(window) ?? .zero
        var out: [String: Any] = [:]
        // The browser window title is chrome too. Only the selected page's title is emitted.
        out["window"] = macRedact(String((text(root, kAXTitleAttribute) ?? "").prefix(300)))
        if let address = address { out["address"] = macCleanAddress(address) }
        var items: [[String: Any]] = []
        var size = 0
        func walk(_ e: Node, _ d: Int, _ label: String) -> String? {
            guard live(), d <= depth else { return nil }
            guard visits < 1500, items.count < 1500, size < 56 * 1024 else { full = true; cut = true; return nil }
            visits += 1
            // No role (a slow or failed answer): it could be an embedded page or a password field, so leave it out.
            guard let role = text(e, kAXRoleAttribute) else { return nil }
            // Embedded web areas can belong to a different site; never walk them under the top page's allowance.
            if address != nil, d > 0, role == "AXWebArea" { return nil }
            let failedBefore = failures
            let title = text(e, kAXTitleAttribute) ?? text(e, kAXDescriptionAttribute) ?? ""
            var item: [String: Any] = ["role": role.replacingOccurrences(of: "AX", with: "")]
            if !title.isEmpty { item["title"] = macHideCodes(macRedact(String(title.prefix(300))), context: label) }
            let raw = value(e, kAXValueAttribute)
            let str = (raw as? String) ?? (raw as? NSNumber)?.stringValue ?? ""
            if !str.isEmpty {
                let name = [title, label, text(e, kAXPlaceholderValueAttribute) ?? "", text(e, "AXIdentifier") ?? ""].joined(separator: " ")
                let secure = role == "AXSecureTextField" || text(e, kAXSubroleAttribute) == "AXSecureTextField"
                // A label or subrole that did not answer could be the one that says "password": hide the value.
                if secure || failures > failedBefore || macLooksSecret(label: name, value: str) {
                    item["value"] = "[hidden]"
                } else { item["value"] = macHideCodes(macRedact(String(str.prefix(2000))), context: name) }
            }
            if let f = frame(e), f.width > 0, f.height > 0 {
                let id = "e\(elements.count + 1)"
                elements[id] = e; item["el"] = id
                item["x"] = Int(f.minX - wf.minX); item["y"] = Int(f.minY - wf.minY)
                item["w"] = Int(f.width); item["h"] = Int(f.height)
            }
            guard live() else { return nil }
            if item.count > 1 { items.append(item); size += ((try? JSONSerialization.data(withJSONObject: item))?.count ?? 0) + 1 }
            // A text that did not answer may have been the label of the next field: treat that field as a secret one.
            let mine = failures > failedBefore && str.isEmpty ? "password" : str
            var lastText = role == "AXStaticText" ? mine : label
            if d < depth {
                var i = 0
                while live(), visits < 1500 {
                    calls += 1
                    guard let k = child(e, i), live() else { break }
                    i += 1
                    if let text = walk(k, d + 1, lastText) { lastText = text }
                    // No sibling attribute reads while unwinding after a limit or Stop.
                    guard live() else { break }
                }
            }
            return role == "AXStaticText" ? mine : nil
        }
        _ = walk(root, 0, "")
        if full || visits >= 1500 { out["cut"] = "long" } else if !live() { out["cut"] = "slow" }
        // An active browser page must still be exactly the page we selected, not a replacement after navigation.
        if let address = address, recheck(root, "AXURL") as? String != address {
            elements = [:]; return ["items": [], "cut": "page_changed"]
        }
        out["items"] = items
        return out
    }
}

// MARK: - the Mac (glue)

private func ax(_ e: AXUIElement, _ attr: String) -> CFTypeRef? {
    var v: CFTypeRef?
    return AXUIElementCopyAttributeValue(e, attr as CFString, &v) == .success ? v : nil
}
/// Like `ax`, but a call that failed or timed out is told apart from "no such attribute".
private func axAnswer(_ e: AXUIElement, _ attr: String) -> Any? {
    AXUIElementSetMessagingTimeout(e, 0.2)
    var v: CFTypeRef?
    switch AXUIElementCopyAttributeValue(e, attr as CFString, &v) {
    case .success: return v
    case .noValue, .attributeUnsupported: return nil
    default: return MacReadFailed()
    }
}
private func axString(_ e: AXUIElement, _ attr: String) -> String? { ax(e, attr) as? String }
private func axPid(_ e: AXUIElement) -> pid_t? {
    var p: pid_t = 0
    return AXUIElementGetPid(e, &p) == .success ? p : nil
}
private func axFrame(_ e: AXUIElement) -> CGRect? {
    guard let pv = ax(e, kAXPositionAttribute), let sv = ax(e, kAXSizeAttribute) else { return nil }
    var p = CGPoint.zero, s = CGSize.zero
    // swiftlint:disable force_cast
    guard AXValueGetValue(pv as! AXValue, .cgPoint, &p), AXValueGetValue(sv as! AXValue, .cgSize, &s) else { return nil }
    return CGRect(origin: p, size: s)
}
private func axIsSecure(_ e: AXUIElement) -> Bool {
    axString(e, kAXRoleAttribute) == "AXSecureTextField" || axString(e, kAXSubroleAttribute) == "AXSecureTextField"
}

/// Runs the steps and reads of a running session.
final class MacControl: MacControlHandler {
    private var elements: [String: AXUIElement] = [:]  // ids of the latest screen read of the session
    private var elementsSid = ""
    private var rightClicked = false  // a right-click with no later click, or escape into its menu: keys wait
    private var settled = 0.0  // monotonic time before which the next step is not checked
    var activity: (MacActivity) -> Void = { _ in }
    /// The link's own state, read before every event (rule, switch, workspace still ticked and its key unchanged):
    /// a stop from the menu or the rule reaches a running batch at once (nil = still allowed).
    var stillAllowed: @MainActor (MacSession) -> String? = { _ in nil }
    private let source = CGEventSource(stateID: .privateState)
    @MainActor private var busy = false
    @MainActor private var frontAddress: String?  // the browser address the latest frontCheck saw

    func run(_ r: MacRequest, _ s: MacSession, core: MacSessionCore) async -> MacActionResult {
        await runOnMain(r, s, core: core)
    }

    @MainActor private func runOnMain(_ r: MacRequest, _ s: MacSession, core: MacSessionCore) async -> MacActionResult {
        guard !busy else { return .failed("busy") }
        busy = true
        defer { busy = false }
        if elementsSid != s.sid { elements = [:]; elementsSid = s.sid; rightClicked = false; settled = 0; prepareApps(s) }
        if r.action == "mac.screen_read" {
            let depth = Int(r.args["depth"]?.int ?? 12)
            guard Set(r.args.keys).isSubset(of: ["sid", "depth"]), (1...30).contains(depth) else { return .failed("bad_args") }
            guard core.take(steps: 0, reads: 1) else { return .failed("session_limit") }
            if let why = frontCheck(s, core: core) { return .failed(why) }
            return done(await read(s, depth: depth, core: core))
        }
        guard let steps = macParseSteps(r.args) else { return .failed("bad_args") }
        let readAfter = r.args["read_after"].map { $0 == .bool(true) } ?? false
        guard core.take(steps: steps.count, reads: readAfter ? 1 : 0) else { return .failed("session_limit") }
        var doneN = 0
        var failed: (Int, String)?
        var typed = 0
        var what: [String] = []
        for (i, st) in steps.enumerated() {
            if let why = perform(st, s, core: core, typed: &typed, what: &what) { failed = (i, why); break }
            doneN += 1
        }
        // each step checks the front app and site first; after the last one too, so a click that left the session's
        // site or app makes the helper wait at once (the bar says so) instead of at its next request
        if failed == nil, core.running != nil { _ = frontCheck(s, core: core) }
        let front = NSWorkspace.shared.frontmostApplication
        var line = "\(doneN) of \(steps.count) steps"
        if !what.isEmpty { line += ": " + what.prefix(6).joined(separator: ", ") }
        if typed > 0 { line += ", typed \(typed) characters" }
        if let f = front { line += " · \(f.localizedName ?? "")" }
        if let b = front?.bundleIdentifier, macBrowsers.contains(b.lowercased()), let u = macFrontTab(b)?["url"], let h = URL(string: u)?.host {
            line += " · \(h)"
        }
        activity(MacActivity(at: Date().timeIntervalSince1970, ws: s.ws, wsName: s.wsName, ticket: s.ticket, ticketTitle: s.ticketTitle,
                             action: "mac.control", what: line, outcome: failed == nil ? "done" : "failed", decided: "rule",
                             reason: failed?.1 ?? ""))
        var out: [String: Any] = ["done": doneN]
        if let (i, why) = failed {
            if core.running == nil, let l = core.lastStop, l.sid == s.sid { out["stopped"] = l.reason.rawValue }
            else { out["failed"] = ["step": i, "why": why] }
        }
        if readAfter, core.running != nil, frontCheck(s, core: core) == nil { out["screen"] = await read(s, depth: 12, core: core) }
        return done(out)
    }

    private func done(_ o: [String: Any]) -> MacActionResult {
        let d = (try? JSONSerialization.data(withJSONObject: o, options: [.sortedKeys])) ?? Data("{}".utf8)
        guard d.count <= 64 * 1024 else { return .failed("too_big") }
        return MacActionResult(status: "done", json: Array(d))
    }

    /// Chromium and Electron apps build their accessibility tree only when asked.
    private func prepareApps(_ s: MacSession) {
        for app in NSWorkspace.shared.runningApplications where s.apps.contains(app.bundleIdentifier?.lowercased() ?? "") {
            let e = AXUIElementCreateApplication(app.processIdentifier)
            AXUIElementSetAttributeValue(e, "AXManualAccessibility" as CFString, kCFBooleanTrue)
            AXUIElementSetAttributeValue(e, "AXEnhancedUserInterface" as CFString, kCFBooleanTrue)
        }
    }

    // MARK: checks

    /// The front app is a session app (and never on the never-list); a browser's front tab is on a session site.
    @MainActor private func frontCheck(_ s: MacSession, core: MacSessionCore) -> String? {
        frontAddress = nil
        guard core.running?.sid == s.sid else { return "stopped" }
        guard let front = NSWorkspace.shared.frontmostApplication, let b = front.bundleIdentifier?.lowercased() else { return "app_not_allowed" }
        if macIsNeverListed(b) { core.front(bundle: b, now: macMono()); return "never_listed" }
        guard s.apps.contains(b) else { core.setOutside(true); return "app_not_allowed" }
        guard let title = frontWindowTitle(front.processIdentifier) else { return "no_window" }
        if macIsCodeWindow(title) { core.setOutside(true); return "code_window" }
        if macBrowsers.contains(b) {
            guard let u = macFrontTab(front.bundleIdentifier ?? "")?["url"], let h = URL(string: u)?.host, macHostAllowed(h, s.sites) else {
                core.setOutside(true)
                return "site_not_allowed"
            }
            frontAddress = u
        }
        core.setOutside(false)
        return nil
    }

    /// Before every posted event: running, calm, front app.
    @MainActor private func eventCheck(_ s: MacSession, core: MacSessionCore, frontPid: inout pid_t?, site: Bool = true, closing: Bool = false) -> String? {
        // the tap may be behind by a few ms: let it run once before the calm check
        RunLoop.main.run(until: Date(timeIntervalSinceNow: 0.002))
        guard core.running?.sid == s.sid else { return "stopped" }
        guard core.calm(now: macMono()) else { return "not_calm" }
        if macScreenClosed() { core.stop(.locked, now: macMono()); return "stopped" }
        if macMono() >= s.ends { core.stop(.timeUp, now: macMono()); return "stopped" }
        if let why = stillAllowed(s) { core.stop(.gone, now: macMono()); return why }
        guard let front = NSWorkspace.shared.frontmostApplication, let b = front.bundleIdentifier?.lowercased(),
              s.apps.contains(b), !macIsNeverListed(b) else { return "app_not_allowed" }
        if let p = frontPid, p != front.processIdentifier { return "app_changed" }
        frontPid = front.processIdentifier
        guard let title = frontWindowTitle(front.processIdentifier) else { return "no_window" }
        if macIsCodeWindow(title) { core.setOutside(true); return "code_window" }
        if !closing, filePanelOpen(front.processIdentifier) { return "file_window" }
        // a browser's front tab, before every click, key and scroll (and every 20 typed characters and each new line)
        if site, macBrowsers.contains(b) {
            guard let u = macFrontTab(front.bundleIdentifier ?? "")?["url"], let h = URL(string: u)?.host, macHostAllowed(h, s.sites) else {
                core.setOutside(true)
                return "site_not_allowed"
            }
        }
        return nil
    }

    /// The element at a point (screen points, top-left origin) belongs to the front app's own process.
    private func pointOwned(_ p: CGPoint, pid: pid_t) -> Bool {
        var el: AXUIElement?
        let sys = AXUIElementCreateSystemWide()
        AXUIElementSetMessagingTimeout(sys, 0.2)
        guard AXUIElementCopyElementAtPosition(sys, Float(p.x), Float(p.y), &el) == .success, let e = el, axPid(e) == pid else { return false }
        // in a browser a click or drag lands only in the page, never on its own buttons (back, tabs, bookmarks)
        if isBrowserFront(), !inWebPage(e) { return false }
        // the window under the point need not be the focused one
        if macInFilePanel(e, attribute: axAnswer) { return false }
        // never a menu (the menu bar, a context menu's Services, the Apple menu): menus reach other apps
        var cur: AXUIElement? = e
        for _ in 0..<30 {
            guard let c = cur else { break }
            if ["AXMenuBar", "AXMenuBarItem", "AXMenu", "AXMenuItem"].contains(axString(c, kAXRoleAttribute) ?? "") { return false }
            cur = ax(c, kAXParentAttribute).map { $0 as! AXUIElement }
        }
        return true
    }

    /// The title of the front app's focused window ("" when it cannot be read).
    /// nil when the focused window cannot be read: the step is refused then (fail closed).
    private func frontWindowTitle(_ pid: pid_t) -> String? {
        let app = AXUIElementCreateApplication(pid)
        AXUIElementSetMessagingTimeout(app, 0.2)
        guard let w = ax(app, kAXFocusedWindowAttribute) else { return nil }
        return axString(w as! AXUIElement, kAXTitleAttribute) ?? ""
    }

    /// The front app's focused window is an Open or Save window, or sits on one. Any answer that did not come = yes.
    private func filePanelOpen(_ pid: pid_t) -> Bool {
        let app = AXUIElementCreateApplication(pid)
        AXUIElementSetMessagingTimeout(app, 0.2)
        guard let w = ax(app, kAXFocusedWindowAttribute) else { return true }
        return macInFilePanel(w as! AXUIElement, attribute: axAnswer)
    }

    /// In a browser keys go only into the page (an element inside the web area), never into the address bar or other
    /// browser parts.
    private func inWebPage(_ e: AXUIElement) -> Bool {
        var cur: AXUIElement? = e
        for _ in 0..<60 {
            guard let c = cur else { return false }
            if axString(c, kAXRoleAttribute) == "AXWebArea" { return true }
            cur = ax(c, kAXParentAttribute).map { $0 as! AXUIElement }
        }
        return false
    }

    private func isBrowserFront() -> Bool {
        macBrowsers.contains(NSWorkspace.shared.frontmostApplication?.bundleIdentifier?.lowercased() ?? "")
    }

    /// The focused element: readable, in the front app's process, not a password field, no secure input.
    private func focusCheck(pid: pid_t) -> (AXUIElement?, String?) {
        if IsSecureEventInputEnabled() { return (nil, "secure_input") }
        let sys = AXUIElementCreateSystemWide()
        AXUIElementSetMessagingTimeout(sys, 0.2)
        guard let f = ax(sys, kAXFocusedUIElementAttribute) else { return (nil, "password_field") }  // unreadable = refuse
        let e = f as! AXUIElement
        guard axPid(e) == pid else { return (nil, "app_not_allowed") }
        if axIsSecure(e) { return (nil, "password_field") }
        return (e, nil)
    }

    private func menuOpen(_ pid: pid_t) -> Bool {
        macMenuOpen(CGWindowListCopyWindowInfo([.optionOnScreenOnly], kCGNullWindowID) as? [[String: Any]], pid: pid)
    }

    private func keyHeld(_ key: MacKey?, pid: pid_t) -> String? {
        macKeyHeld(key, menuOpen: menuOpen(pid), rightClicked: rightClicked)
    }

    /// A click or key was posted: the app gets this long to act on it before the next check looks.
    private func posted(rightClick: Bool = false) { settled = max(settled, macMono() + macSettle(rightClick: rightClick)) }

    @MainActor private func settle() {
        while macMono() < settled { RunLoop.main.run(until: Date(timeIntervalSinceNow: min(0.05, settled - macMono()))) }
    }

    // MARK: steps

    @MainActor private func perform(_ st: MacStep, _ s: MacSession, core: MacSessionCore, typed: inout Int, what: inout [String]) -> String? {
        if case let .wait(ms) = st {
            let until = Date(timeIntervalSinceNow: Double(ms) / 1000)
            while Date() < until { RunLoop.main.run(until: min(until, Date(timeIntervalSinceNow: 0.05))); if core.running?.sid != s.sid { return "stopped" } }
            return nil
        }
        settle()
        if let why = frontCheck(s, core: core) { return why }
        var pid: pid_t?
        switch st {
        case let .click(target, button, count):
            guard let p = point(target) else { return "no_element" }
            if let why = eventCheck(s, core: core, frontPid: &pid) { return why }
            guard pointOwned(p, pid: pid!) else { return "app_not_allowed" }
            for n in 1...count {
                // a menu from the first right-click would sit under the second one
                if button == "right", n > 1 { settle() }
                if let why = eventCheck(s, core: core, frontPid: &pid) { return why }
                guard pointOwned(p, pid: pid!) else { return "app_not_allowed" }
                post(mouse: button == "right" ? .rightMouseDown : .leftMouseDown, at: p, clicks: n, s)
                post(mouse: button == "right" ? .rightMouseUp : .leftMouseUp, at: p, clicks: n, s)
                rightClicked = button == "right"
                posted(rightClick: rightClicked)
            }
            what.append(button == "right" ? "right-clicked" : "clicked")
        case let .type(text):
            if let why = eventCheck(s, core: core, frontPid: &pid) { return why }
            let (start, why0) = focusCheck(pid: pid!)
            guard let field = start else { return why0 }
            if let why = keyHeld(nil, pid: pid!) { return why }
            if isBrowserFront(), !inWebPage(field) { return "not_in_page" }
            for (n, ch) in text.enumerated() {
                if let why = eventCheck(s, core: core, frontPid: &pid, site: n % 20 == 0 || ch == "\n") { return why }
                let (now, why) = focusCheck(pid: pid!)
                guard let f = now else { return why }
                guard CFEqual(f, field) else { return "focus_changed" }
                if let why = keyHeld(nil, pid: pid!) { return why }
                let u = Array(String(ch).utf16)
                for down in [true, false] {
                    guard let e = CGEvent(keyboardEventSource: source, virtualKey: 0, keyDown: down) else { return "post_failed" }
                    e.flags = []  // else ⌘ of the key pressed before still counts, and text becomes shortcuts
                    e.keyboardSetUnicodeString(stringLength: u.count, unicodeString: u)
                    stamp(e, s)
                    e.post(tap: .cghidEventTap)
                }
                typed += 1
                // a new line can act like Return, and open something
                if ch == "\n" { posted(); settle() }
            }
        case let .press(k):
            let closing = k.name == "escape" && k.flags.isEmpty
            if let why = eventCheck(s, core: core, frontPid: &pid, closing: closing) { return why }
            let (focused, fwhy) = focusCheck(pid: pid!)
            guard let fe = focused else { return fwhy }
            if let why = keyHeld(k, pid: pid!) { return why }
            let closesMenu = closing && menuOpen(pid!)
            if isBrowserFront() {
                if macBrowserKeyRefused(k) { return "key_refused" }
                if !inWebPage(fe) { return "not_in_page" }
            }
            for down in [true, false] {
                guard let e = CGEvent(keyboardEventSource: source, virtualKey: k.code, keyDown: down) else { return "post_failed" }
                e.flags = k.flags
                stamp(e, s)
                e.post(tap: .cghidEventTap)
            }
            if closesMenu { rightClicked = false }
            posted()
            what.append("pressed \(k.name)")
        case let .scroll(target, dx, dy):
            guard let p = point(target) else { return "no_element" }
            if let why = eventCheck(s, core: core, frontPid: &pid) { return why }
            guard pointOwned(p, pid: pid!) else { return "app_not_allowed" }
            post(mouse: .mouseMoved, at: p, clicks: 0, s)
            guard let e = CGEvent(scrollWheelEvent2Source: source, units: .line, wheelCount: 2, wheel1: Int32(dy), wheel2: Int32(dx), wheel3: 0) else { return "post_failed" }
            stamp(e, s)
            e.post(tap: .cghidEventTap)
            what.append("scrolled")
        case let .drag(from, to):
            guard let a = point(from), let b = point(to) else { return "no_element" }
            if let why = eventCheck(s, core: core, frontPid: &pid) { return why }
            guard pointOwned(a, pid: pid!), pointOwned(b, pid: pid!) else { return "app_not_allowed" }
            post(mouse: .leftMouseDown, at: a, clicks: 1, s)
            rightClicked = false
            posted()
            var last = a
            for i in 1...10 {
                if let why = eventCheck(s, core: core, frontPid: &pid) {
                    post(mouse: .leftMouseUp, at: last, clicks: 1, s)  // never leave the button held
                    return why
                }
                let t = Double(i) / 10
                last = CGPoint(x: a.x + (b.x - a.x) * t, y: a.y + (b.y - a.y) * t)
                post(mouse: .leftMouseDragged, at: last, clicks: 1, s)
            }
            if let why = eventCheck(s, core: core, frontPid: &pid) { post(mouse: .leftMouseUp, at: last, clicks: 1, s); return why }
            guard pointOwned(b, pid: pid!) else { post(mouse: .leftMouseUp, at: last, clicks: 1, s); return "app_not_allowed" }
            post(mouse: .leftMouseUp, at: b, clicks: 1, s)
            what.append("dragged")
        case .wait: break
        }
        return nil
    }

    /// A step's point in screen coordinates: an element's centre, or x/y inside the front window.
    @MainActor private func point(_ p: MacPoint) -> CGPoint? {
        switch p {
        case let .el(id):
            guard let e = elements[id], let f = axFrame(e) else { return nil }
            return CGPoint(x: f.midX, y: f.midY)
        case let .at(x, y):
            guard let front = NSWorkspace.shared.frontmostApplication else { return nil }
            let app = AXUIElementCreateApplication(front.processIdentifier)
            guard let w = ax(app, kAXFocusedWindowAttribute), let f = axFrame(w as! AXUIElement),
                  x < f.width, y < f.height else { return nil }
            return CGPoint(x: f.minX + x, y: f.minY + y)
        }
    }

    private func stamp(_ e: CGEvent, _ s: MacSession) {
        e.setIntegerValueField(.eventSourceUserData, value: s.marker)
    }

    private func post(mouse type: CGEventType, at p: CGPoint, clicks: Int, _ s: MacSession) {
        let button: CGMouseButton = (type == .rightMouseDown || type == .rightMouseUp) ? .right : .left
        guard let e = CGEvent(mouseEventSource: source, mouseType: type, mouseCursorPosition: p, mouseButton: button) else { return }
        if clicks > 0 { e.setIntegerValueField(.mouseEventClickState, value: Int64(clicks)) }
        stamp(e, s)
        e.post(tap: .cghidEventTap)
    }

    // MARK: the front window as text

    @MainActor private func read(_ s: MacSession, depth: Int, core: MacSessionCore) async -> [String: Any] {
        elements = [:]
        guard let front = NSWorkspace.shared.frontmostApplication else { return ["items": []] }
        let pid = front.processIdentifier
        let bundle = front.bundleIdentifier ?? ""
        let appName = front.localizedName ?? ""
        let browser = macBrowsers.contains(bundle.lowercased())
        let address = browser ? frontAddress : nil  // every read comes right after a passed frontCheck
        if browser, address == nil { return ["items": [], "cut": "page_unavailable"] }
        let isAllowed: @MainActor @Sendable () -> Bool = {
            core.running?.sid == s.sid && macMono() < s.ends && !macScreenClosed()
                && self.stillAllowed(s) == nil && NSWorkspace.shared.frontmostApplication?.processIdentifier == pid
        }
        // AX IPC is never performed on the Stop/input/UI thread. The worker checks the live session on
        // that thread between each bounded call; Stop never has to wait for a slow AX server to return.
        let result: ([String: Any], [String: AXUIElement]) = await withCheckedContinuation { continuation in
            DispatchQueue.global(qos: .userInitiated).async {
                let tree = MacScreenTree<AXUIElement>(deadline: macMono() + 1.5, attribute: { e, name in
                    AXUIElementSetMessagingTimeout(e, 0.05)
                    var got: CFTypeRef?
                    switch AXUIElementCopyAttributeValue(e, name as CFString, &got) {
                    case .success: break
                    case .noValue, .attributeUnsupported: return nil
                    default: return MacReadFailed()
                    }
                    guard let v = got else { return nil }
                    if name == "AXURL" { return (v as? URL)?.absoluteString ?? (v as? String) }
                    if name == kAXPositionAttribute, CFGetTypeID(v) == AXValueGetTypeID() {
                        var p = CGPoint.zero
                        return AXValueGetValue(v as! AXValue, .cgPoint, &p) ? p : nil
                    }
                    if name == kAXSizeAttribute, CFGetTypeID(v) == AXValueGetTypeID() {
                        var size = CGSize.zero
                        return AXValueGetValue(v as! AXValue, .cgSize, &size) ? size : nil
                    }
                    return v
                }, child: { e, index in
                    AXUIElementSetMessagingTimeout(e, 0.05)
                    var values: CFArray?
                    guard AXUIElementCopyAttributeValues(e, kAXChildrenAttribute as CFString, index, 1, &values) == .success else { return nil }
                    return (values as? [AXUIElement])?.first
                }, same: { CFEqual($0, $1) })
                tree.allowed = {
                    DispatchQueue.main.sync { isAllowed() }
                }
                let app = AXUIElementCreateApplication(pid)
                guard let win = tree.value(app, kAXFocusedWindowAttribute) as! AXUIElement? else {
                    continuation.resume(returning: (["items": []], [:])); return
                }
                let focus = browser ? tree.value(app, kAXFocusedUIElementAttribute) as! AXUIElement? : nil
                var out = tree.read(window: win, focus: focus, address: address, depth: depth)
                // Drop a read from a window which lost focus while the worker was running.
                if let current = tree.recheck(app, kAXFocusedWindowAttribute) as! AXUIElement?, CFEqual(win, current) {
                    out["app"] = appName
                    continuation.resume(returning: (out, tree.elements))
                } else { continuation.resume(returning: (["items": [], "cut": "window_changed"], [:])) }
            }
        }
        // Revalidate on the UI thread before releasing any content or element IDs to the remote helper.
        guard core.running?.sid == s.sid, macMono() < s.ends, !macScreenClosed(), stillAllowed(s) == nil,
              NSWorkspace.shared.frontmostApplication?.processIdentifier == pid,
              frontCheck(s, core: core) == nil else { return ["items": [], "cut": "stopped"] }
        if browser, frontAddress != address { return ["items": [], "cut": "page_changed"] }
        elements = result.1
        return result.0
    }

}

// MARK: - selftest

func macControlSelftest(_ check: (Bool, String) -> Void) {
    macScreenTreeSelftest(check)
    func steps(_ a: [MS.JSON]) -> [MacStep]? { macParseSteps(["sid": .string("ms_x"), "steps": .array(a)]) }
    check(steps([.object(["click": .object(["el": .string("e12")])])]) == [.click(target: .el("e12"), button: "left", count: 1)], "steps: click an element")
    check(steps([.object(["click": .object(["x": .int(10), "y": .int(20)]), "count": .int(2)])]) == [.click(target: .at(x: 10, y: 20), button: "left", count: 2)], "steps: double click a point")
    check(steps([.object(["type": .string("Offer 2027")])]) == [.type("Offer 2027")], "steps: type")
    check(steps([.object(["type": .string(String(repeating: "a", count: 501))])]) == nil, "steps: at most 500 characters")
    check(steps([.object(["type": .string("a\u{1b}b")])]) == nil, "steps: no control characters")
    check(steps(Array(repeating: .object(["wait": .int(10)]), count: 21)) == nil, "steps: at most 20")
    check(steps([.object(["wait": .int(2001)])]) == nil, "steps: wait at most 2 s")
    check(steps([.object(["run": .string("ls")])]) == nil, "steps: unknown step refused")
    check(steps([.object(["click": .object(["el": .string("e1; rm")])])]) == nil, "steps: bad element id refused")
    check(steps([.object(["drag": .object(["from": .object(["el": .string("e1")]), "to": .object(["x": .int(5), "y": .int(5)])])])]) != nil, "steps: drag")
    check(steps([.object(["scroll": .object(["el": .string("e3"), "dy": .int(-5)])])]) == [.scroll(target: .el("e3"), dx: 0, dy: -5)], "steps: scroll")
    check(macParseKey("cmd+s")?.code == 1 && macParseKey("cmd+s")?.flags == .maskCommand, "keys: cmd+s")
    for bad in ["cmd+space", "ctrl+space", "cmd+opt+escape", "ctrl+opt+escape", "cmd+shift+g", "cmd+shift+3", "cmd+shift+4",
                "cmd+shift+5", "ctrl+cmd+q", "opt+f11", "f11", "f3", "cmd+tab", "hyper+s", "cmd+unknownkey", "cmd+shift+q",
                "cmd+opt+shift+q", "ctrl+left", "ctrl+up", "cmd+h", "cmd+opt+h", "cmd+opt+d", "cmd+q", "cmd+p", "cmd+m", "cmd+,"] {
        check(macParseKey(bad) == nil, "keys: \(bad) never sent")
    }
    check(macParseKey("shift+tab") != nil && macParseKey("return") != nil && macParseKey("cmd+v") != nil
          && macParseKey("cmd+shift+z") != nil && macParseKey("opt+left") != nil && macParseKey("shift+a") != nil, "keys: ordinary keys pass")
    check(macLooksSecret(label: "Password", value: "x"), "secret: password label")
    check(macLooksSecret(label: "API key", value: "x"), "secret: key label")
    check(macRedact("token ghp_abcdefghijklmnopqrstuvwxyz0123456789 here") == "token [hidden] here", "redact: token value")
    check(macLooksSecret(label: "Note", value: "4111 1111 1111 1111"), "secret: card number")
    check(macRedact("Zq8vL2mN4pR7sT1uW3xY6aB9cD") == "[hidden]", "redact: long random word")
    check(macRedact("eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjMifQ.abc_DEF-123") == "[hidden]", "redact: a JWT")
    check(macRedact("id 9f86d081884c7d659a2feaa0c55ad015a3bf4f1b2b0b822cd15d6c15b0f00a08") == "id [hidden]", "redact: long hex")
    check(macRedact("key=Zq8v/L2mN.4pR7sT1uW3xY6aB9cD") == "[hidden]", "redact: separators do not hide a token")
    check(macRedact("Offer for Helvetia insurance 2027, 1'250.00 CHF") == "Offer for Helvetia insurance 2027, 1'250.00 CHF", "redact: plain text stays")
    check(macRedact("github.com/keller-partner/offers/pull/41") == "github.com/keller-partner/offers/pull/41", "redact: a plain path stays")
    check(macRedact("Offer2027-Helvetia-Insurance-Final") == "Offer2027-Helvetia-Insurance-Final", "redact: a long file name stays")
    check(macHideCodes("Your code is 482913", context: "") == "Your code is [hidden]", "codes: a one-time code in text")
    check(macHideCodes("482913", context: "Verification") == "[hidden]", "codes: by its label")
    check(macHideCodes("Code: 482 913.", context: "") == "Code: [hidden].", "codes: spaced groups are one code")
    check(macHideCodes("Codes 482913 551204 778812", context: "") == "Codes [hidden] [hidden] [hidden]", "codes: a list of codes")
    check(macHideCodes("Code 482913 20.12.2026", context: "") == "Code [hidden] 20.12.[hidden]", "codes: next to a date")
    check(macHideCodes("Total 2027: 1250 CHF", context: "Offer") == "Total 2027: 1250 CHF", "codes: numbers without a code word stay")
    check(macBrowserKeyRefused(macParseKey("cmd+l")!) && macBrowserKeyRefused(macParseKey("cmd+t")!) && macBrowserKeyRefused(macParseKey("cmd+[")!)
          && !macBrowserKeyRefused(macParseKey("cmd+c")!), "browser: keys that leave the page are refused")
    let popUp = Int(CGWindowLevelForKey(.popUpMenuWindow))
    func win(_ pid: Int32, _ layer: Int) -> [String: Any] { [kCGWindowOwnerPID as String: NSNumber(value: pid), kCGWindowLayer as String: NSNumber(value: layer)] }
    check(macMenuOpen([win(7, 0), win(7, popUp)], pid: 7), "menu: the app's open menu is seen")
    check(!macMenuOpen([win(7, 0), win(8, popUp)], pid: 7), "menu: another app's menu and a normal window are not")
    check(macMenuOpen(nil, pid: 7), "menu: no window list counts as open")
    for name in ["down", "up", "right", "return", "space", "a", "shift+tab", "cmd+a", "shift+escape"] {
        check(macKeyHeld(macParseKey(name)!, menuOpen: true, rightClicked: false) == "menu_open", "menu: \(name) not sent into an open menu")
    }
    check(macKeyHeld(nil, menuOpen: true, rightClicked: false) == "menu_open", "menu: no typing into an open menu")
    check(macKeyHeld(macParseKey("down")!, menuOpen: false, rightClicked: true) == "menu_open", "menu: keys wait after a right-click")
    check(macKeyHeld(macParseKey("escape")!, menuOpen: true, rightClicked: true) == nil, "menu: escape closes it")
    check(macKeyHeld(macParseKey("down")!, menuOpen: false, rightClicked: false) == nil && macKeyHeld(nil, menuOpen: false, rightClicked: false) == nil,
          "menu: keys pass without one")
    // a chain of "role#identifier" from an element up to its application; "!" = the answer failed
    func panel(_ chain: [String], now: @escaping () -> Double = { 0 }) -> Bool {
        macInFilePanel(0, now: now) { (n: Int, name: String) -> Any? in
            let part = chain[n].split(separator: "#", omittingEmptySubsequences: false).map(String.init)
            if name == kAXParentAttribute { return n + 1 < chain.count ? n + 1 : nil }
            let v = name == kAXRoleAttribute ? part[0] : (part.count > 1 ? part[1] : "")
            return v == "!" ? MacReadFailed() : (v.isEmpty ? nil : v)
        }
    }
    let app = "AXApplication"
    check(panel(["AXSheet#save-panel", "AXWindow", app]) && panel(["AXWindow#open-panel", app])
          && panel(["AXSheet#GoToWindow", "AXSheet#save-panel", "AXWindow", app]), "file window: Open, Save and Go to Folder are seen")
    check(panel(["AXButton", "AXSheet", "AXSheet#save-panel", "AXWindow", app]), "file window: a question on the Save window counts too")
    check(!panel(["AXTextArea#save-panel", "AXWindow#_NS:34", app]) && !panel(["AXWindow", app]), "file window: other windows do not")
    check(!panel(["AXGroup#save-panel", "AXWebArea", "AXWindow", app]), "file window: a page cannot name itself one")
    check(panel(["AXWindow#!", app]) && panel(["!", app]) && panel(["AXGroup", "AXWindow"]), "file window: a failed answer or a broken chain counts as one")
    var clock = 0.0
    check(panel(["AXWindow", app], now: { clock += 0.8; return clock }), "file window: a slow answer counts as one")
    check(macCleanAddress("https://u:p@helvetia.ch/offer?token=abc#x") == "https://helvetia.ch/offer", "address: no query, fragment or sign-in")
    check(macRedact("a\tZq8vL2mN4pR7sT1uW3xY6aB9cD\nb") == "a\t[hidden]\nb", "redact: tabs and new lines split words too")
    check(macRedact("api_key:\"Zq8vL2mN4pR7sT1uW3xY6aB9cD\",") == "[hidden]", "redact: a token in quotes after a colon")
    check(macRedact("x9f86d081884c7d659a2feaa0c55ad015a3bf") == "[hidden]", "redact: a hex run inside a word")
    check(!macLooksSecret(label: "Keyboard", value: "Swiss German"), "secret: a word starting like key is not a key")
    check(!macLooksSecret(label: "Price 2027", value: "1'250.00 CHF"), "secret: a price is shown")
}

private func macScreenTreeSelftest(_ check: (Bool, String) -> Void) {
    let address = "https://example.com/offer?private_marker=yes#private_fragment"
    let nodes: [String: [String: Any]] = [
        "window": ["AXRole": "AXWindow", "AXTitle": "private_other_tab", "AXPosition": CGPoint.zero, "AXSize": CGSize(width: 800, height: 600)],
        "page": ["AXRole": "AXWebArea", "AXURL": address, "AXTitle": "Offer", "AXParent": "window"],
        "text": ["AXRole": "AXStaticText", "AXValue": "Allowed page content", "AXParent": "page"],
        "chrome": ["AXRole": "AXTextField", "AXValue": address, "AXTitle": "private_bookmark", "AXParent": "window"],
        "other": ["AXRole": "AXWebArea", "AXURL": "https://private.example/", "AXValue": "private_other_page", "AXParent": "window"],
        "frame": ["AXRole": "AXWebArea", "AXURL": "https://private.example/", "AXValue": "private_frame", "AXParent": "page"]
    ]
    let kids = ["window": ["chrome", "page", "other"], "page": ["text", "frame"]]
    var clock = 0.0, calls = 0, childCalls = 0
    func reader() -> MacScreenTree<String> {
        let tree = MacScreenTree<String>(deadline: 1.5, attribute: { e, key in
            calls += 1; return nodes[e]?[key]
        }, child: { e, i in
            childCalls += 1
            let list = kids[e] ?? []
            return i < list.count ? list[i] : nil
        }, same: ==)
        tree.now = { clock }
        return tree
    }
    let tree = reader()
    let out = tree.read(window: "window", focus: "text", address: address, depth: 12)
    let json = String(data: try! JSONSerialization.data(withJSONObject: out), encoding: .utf8)!
    check(json.contains("Allowed page content") && !json.contains("private_"), "screen: only active page, no chrome, unrelated page, iframe or address query")
    let chrome = reader().read(window: "window", focus: "chrome", address: address, depth: 12)
    check((chrome["items"] as? [[String: Any]])?.isEmpty == true, "screen: focus in browser chrome refuses the read")
    let wrong = reader().read(window: "window", focus: "text", address: "https://example.com/other", depth: 12)
    check((wrong["items"] as? [[String: Any]])?.isEmpty == true, "screen: same host but different page refuses the read")
    let stopped = reader(); stopped.allowed = { false }
    let before = calls + childCalls
    _ = stopped.read(window: "window", focus: nil, address: nil, depth: 12)
    check(before == calls + childCalls, "screen: cancellation makes no provider calls")

    calls = 0; childCalls = 0
    let slow = MacScreenTree<String>(deadline: 1.5, attribute: { _, key in
        calls += 1
        if key == "AXRole" { clock = 2 }
        return "AXGroup"
    }, child: { _, _ in childCalls += 1; return "child" }, same: ==)
    slow.now = { clock }
    _ = slow.read(window: "window", focus: nil, address: nil, depth: 30)
    let atDeadline = calls
    _ = slow.value("child", "AXRole")
    check(slow.cut && calls == atDeadline && childCalls == 0, "screen: deadline halts all sibling and attribute reads")

    clock = 0; childCalls = 0; calls = 0
    let sibling = MacScreenTree<String>(deadline: 1.5, attribute: { e, key in
        calls += 1
        if e == "leaf" { clock = 2 }
        return key == "AXRole" ? "AXGroup" : nil
    }, child: { _, _ in childCalls += 1; return "leaf" }, same: ==)
    sibling.now = { clock }
    _ = sibling.read(window: "window", focus: nil, address: nil, depth: 12)
    let afterLeaf = calls
    _ = sibling.value("sibling", "AXRole")
    check(sibling.cut && childCalls == 1 && calls == afterLeaf, "screen: a slow child prevents every subsequent sibling call")

    clock = 0; childCalls = 0
    let wide = MacScreenTree<String>(deadline: 1.5, attribute: { _, key in key == kAXRoleAttribute ? "AXGroup" : nil }, child: { _, _ in
        childCalls += 1; return "child"
    }, same: ==)
    wide.now = { clock }
    _ = wide.read(window: "window", focus: nil, address: nil, depth: 1)
    check(childCalls == 1499, "screen: visited-node budget bounds an endless list even when nodes emit no items")

    let tab = macTabAnswer("if 1 > 0 then get {\"Offer\", \"https://example.com/\"}")
    check(tab?.0 == "Offer" && tab?.1 == "https://example.com/" && macTabAnswer("if 1 > 2 then get {\"a\", \"b\"}") == nil,
          "screen: one timed browser question gives title and address, or nothing")

    // A long or slow page is given in part; a page that changed, or a stop, after the limit gives nothing.
    func partial(url: String, stop: Bool) -> [String: Any] {
        clock = 0
        var urlNow = address
        let t = MacScreenTree<String>(deadline: 1.5, attribute: { e, key in
            if e == "late" { clock = 2; urlNow = url }
            return key == "AXURL" && e == "page" ? urlNow : nodes[e]?[key]
        }, child: { e, i in e == "page" && i < 2 ? ["text", "late"][i] : nil }, same: ==)
        t.now = { clock }
        t.allowed = { !(stop && clock >= 2) }
        return t.read(window: "window", focus: "text", address: address, depth: 12)
    }
    let part = partial(url: address, stop: false)
    check((part["items"] as? [[String: Any]])?.contains { $0["value"] as? String == "Allowed page content" } == true
          && part["cut"] as? String == "slow", "screen: a slow page is given in part")
    check((partial(url: "https://example.com/next", stop: false)["items"] as? [[String: Any]])?.isEmpty == true,
          "screen: a page that changed after the limit gives nothing")
    check((partial(url: address, stop: true)["items"] as? [[String: Any]])?.isEmpty == true,
          "screen: a stop after the limit gives nothing")

    // An embedded page whose role does not answer in time is left out, not walked as part of the approved page.
    let mute = MacScreenTree<String>(deadline: 1.5, attribute: { e, key in e == "frame" && key == "AXRole" ? nil : nodes[e]?[key] },
                                     child: { e, i in e == "page" && i < 2 ? ["text", "frame"][i] : nil }, same: ==)
    mute.now = { 0 }
    let muteOut = String(data: try! JSONSerialization.data(withJSONObject: mute.read(window: "window", focus: "text", address: address, depth: 12)),
                         encoding: .utf8)!
    check(muteOut.contains("Allowed page content") && !muteOut.contains("private_"), "screen: an element without a role is left out")

    // A failed label or subrole call hides the value; an attribute the element does not have does not.
    func form(fails: String?, on: String) -> String {
        let f: [String: [String: Any]] = [
            "window": ["AXRole": "AXWindow"], "name": ["AXRole": "AXStaticText", "AXValue": "Customer"],
            "field": ["AXRole": "AXTextField", "AXValue": "plain value"]]
        let t = MacScreenTree<String>(deadline: 1.5, attribute: { e, key in e == on && key == fails ? MacReadFailed() : f[e]?[key] },
                                      child: { e, i in e == "window" && i < 2 ? ["name", "field"][i] : nil }, same: ==)
        t.now = { 0 }
        return String(data: try! JSONSerialization.data(withJSONObject: t.read(window: "window", focus: nil, address: nil, depth: 12)),
                      encoding: .utf8)!
    }
    check(form(fails: nil, on: "field").contains("plain value"), "screen: a field without a subrole or title is shown")
    for key in ["AXSubrole", "AXTitle", "AXDescription", "AXPlaceholderValue", "AXIdentifier"] {
        let o = form(fails: key, on: "field")
        check(!o.contains("plain value") && o.contains("[hidden]"), "screen: a failed \(key) call hides the value")
    }
    check(!form(fails: "AXValue", on: "name").contains("plain value"), "screen: a label that did not answer hides the next field")

    // A slow provider occupies a worker, while a Stop scheduled on the main queue is processed.
    let entered = DispatchSemaphore(value: 0), release = DispatchSemaphore(value: 0), finished = DispatchSemaphore(value: 0)
    var stoppedOnMain = false
    DispatchQueue.global().async {
        let background = MacScreenTree<String>(deadline: macMono() + 5, attribute: { _, _ in
            entered.signal(); _ = release.wait(timeout: .now() + 2); return nil
        }, child: { _, _ in nil }, same: ==)
        background.allowed = { DispatchQueue.main.sync { !stoppedOnMain } }
        _ = background.value("window", "AXTitle")
        finished.signal()
    }
    let until = Date(timeIntervalSinceNow: 2)
    var sawEntry = false
    while Date() < until {
        if entered.wait(timeout: .now()) == .success { sawEntry = true; break }
        RunLoop.main.run(until: Date(timeIntervalSinceNow: 0.002))
    }
    DispatchQueue.main.async { stoppedOnMain = true }
    RunLoop.main.run(until: Date(timeIntervalSinceNow: 0.02))
    check(sawEntry && stoppedOnMain, "screen: Stop runs on main while an AX provider is blocked off main")
    release.signal()
    let finishBy = Date(timeIntervalSinceNow: 2)
    while finished.wait(timeout: .now()) != .success, Date() < finishBy {
        RunLoop.main.run(until: Date(timeIntervalSinceNow: 0.002))
    }
}
