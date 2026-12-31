import Foundation

/// What a push from a workspace may show (ORCH-1296, design ORCH-1198 section 7). The relay writes the push text, so
/// the notification extension shows a message's words only when the workspace's signature over them checks out with
/// the key the person accepted; otherwise only "New message from <workspace>" and never an answer button.
/// Compiled into the app (tests) and the notification extension.
enum PushCheck {
    struct Shown: Equatable {
        let title: String
        let body: String
        /// The words come from the signed message; only then may an answer button stay.
        let verified: Bool
        /// The question's options when it can be answered right on the notification (ORCH-5927), else empty.
        var choices: [PushAnswer.Choice] = []
    }

    /// The same cap the relay uses for its own push text.
    static let maxChars = 120
    /// A workspace name the relay sends is shown at most this long.
    static let maxNameChars = 40
    static let maxGroupChars = 60

    static func generic(_ name: String) -> String { name.isEmpty ? "New message" : "New message from \(name)" }

    /// News of a ticket the person follows (ORCH-5921): fixed words, a number and the ticket key, nothing else the relay
    /// wrote. nil when the push has no news or no key of the right form (contracts/vectors/ticket-news-v1.json).
    static func newsLine(_ userInfo: [AnyHashable: Any]) -> String? {
        guard !(userInfo["news"] is String), let n = userInfo["news"] as? Int, n > 0,
              let key = userInfo["key"] as? String, isTicketKey(key) else { return nil }
        return n == 1 ? "News in \(key)" : "\(n) new lines in \(key)"
    }
    static func isTicketKey(_ key: String) -> Bool { key.range(of: "^[A-Z0-9]{2,4}-[1-9][0-9]{0,8}$", options: .regularExpression) != nil }

    /// `userInfo` is the push payload; `title` and `body` are what the relay put in `aps.alert`.
    /// `names` are the workspace names saved at Accept: a checked push is titled with that name, never the relay's.
    static func decide(_ userInfo: [AnyHashable: Any], title: String, body: String, me: String?,
                       accepted: [String: [[UInt8]]], names: [String: String] = [:], nowMs: Int64) -> Shown {
        // The plain notice names the workspace by the name saved at Accept when there is one; otherwise the relay's
        // name, cut short (a name, not room for a message).
        let ws = userInfo["workspace"] as? String ?? ""
        let name = names[ws] ?? String(title.prefix(maxNameChars))
        let fallback = Shown(title: name, body: newsLine(userInfo) ?? generic(name), verified: false)
        guard !ws.isEmpty, let me, !me.isEmpty else { return fallback }
        let id: String, type: String
        if let q = userInfo["message_id"] as? String {
            id = q; type = "question"
        } else if let t = userInfo["text_id"] as? String {
            id = t; type = (userInfo["msg_type"] as? String) ?? "text"
        } else {
            return fallback
        }
        // ORCH-3183: since the relay's one feed, a workspace's push is an `orch.msg/2` item to its person; its
        // envelope signs that item (the relay sends it only when the item holds nothing beyond its summary).
        if let env = userInfo["envelope"] as? [String: Any],
           let (text, signed) = v2Signed(env, workspace: ws, id: id, type: type, key: userInfo["key"] as? String, accepted: accepted, nowMs: nowMs) {
            // buttons only under the name the person accepted and the key in the question: the relay's could say anything
            let own = names[ws] != nil && userInfo["key"] as? String == PushAnswer.key(signed)
            return Shown(title: name, body: text, verified: true, choices: type == "question" && own ? PushAnswer.choices(signed) : [])
        }
        // ORCH-5809: a message with more than its summary rides as the workspace's signed copy of those words only.
        if let env = userInfo["envelope"] as? [String: Any],
           let (text, group) = copyText(env, workspace: ws, id: id, type: type, userInfo: userInfo, accepted: accepted, nowMs: nowMs) {
            return Shown(title: groupTitle(group, names: names) ?? name, body: text, verified: true)
        }
        // Not accepted yet (held) counts as not checked: the push never shows it, the app holds it until Accept.
        let (verdict, s) = SignedCheck.run(envelope: userInfo["envelope"] as? [String: Any], from: ws, id: id, type: type,
                                           me: me, accepted: accepted, hints: [:], nowMs: nowMs)
        guard verdict == .ok, let s, let text = pushText(s, key: userInfo["key"] as? String) else { return fallback }
        return Shown(title: name, body: text, verified: true)
    }

    /// The push line from the signed message, as the relay would write it: "<key> · <update title>: <first line>"
    /// or "<key> · <text>", cut to 120 characters. `key` (DM1-12) is the relay's label; it is not signed.
    static func pushText(_ s: [String: MessageSignature.JSON], key: String?) -> String? {
        guard let body = s["body"]?.object, let text = body["text"]?.string else { return nil }
        return line(text, updateTitle: body["update"]?.object?["title"]?.string, key: key)
    }

    /// The words of a signed `orch.msg/2` push (ORCH-3183): checked with the accepted key of the pushing workspace, the
    /// same id, and the kind the push claims (`request` for a question, `message` for a text); the line is built from
    /// the signed `summary` as the relay builds its own. nil = not checked (the plain notice shows).
    static func v2Signed(_ env: [String: Any], workspace: String, id: String, type: String, key: String?,
                         accepted: [String: [[UInt8]]], nowMs: Int64) -> (text: String, signed: [String: MessageSignature.JSON])? {
        guard let s = try? MessageSignature.receiverCheckV2(env, from: workspace, accepted: accepted, nowMs: nowMs),
              s["id"]?.string == id, let summary = s["summary"]?.string else { return nil }
        let kind = s["kind"]?.string
        guard type == "question" ? kind == "request" : kind == "message" else { return nil }
        if type != "question", ["answer", "decision", "receipt"].contains(s["subtype"]?.string ?? "") { return nil }
        return line(summary, updateTitle: s["body"]?.object?["update"]?.object?["title"]?.string, key: key).map { ($0, s) }
    }

    /// The words of a push copy (`orch.push/1`, signed for `push`, contracts/msgsig.md): the same id, the pushing
    /// workspace and the kind the push claims. nil = not checked. A copy of kind `state` (ORCH-6914) names only who wrote
    /// in which group: the words are then the fixed ones of a ticket's news.
    static func copyText(_ env: [String: Any], workspace: String, id: String, type: String, userInfo: [AnyHashable: Any],
                         accepted: [String: [[UInt8]]], nowMs: Int64) -> (text: String, group: MessageSignature.JSON?)? {
        guard let s = try? MessageSignature.receiverCheckPush(env, from: workspace, accepted: accepted, nowMs: nowMs),
              s["id"]?.string == id else { return nil }
        let group = s["group"]
        if s["kind"]?.string == "state" {
            guard type != "question", group != nil else { return nil }
            return newsLine(userInfo).map { ($0, group) }
        }
        guard let summary = s["summary"]?.string, s["kind"]?.string == (type == "question" ? "request" : "message") else { return nil }
        return line(summary, updateTitle: s["update_title"]?.string, key: userInfo["key"] as? String).map { ($0, group) }
    }

    /// "Archive in “Market day”" from the signed `group` of a push copy, with this phone's own name for the writer where
    /// it knows the workspace. nil = no group, or no name to show.
    static func groupTitle(_ group: MessageSignature.JSON?, names: [String: String]) -> String? {
        guard let g = group?.object, let ws = g["ws"]?.string else { return nil }
        let who = oneLine(names[ws] ?? g["name"]?.string ?? "", maxNameChars), title = oneLine(g["title"]?.string ?? "", maxGroupChars)
        return who.isEmpty || title.isEmpty ? nil : "\(who) in “\(title)”"
    }

    /// A name on one line, without marks that hide or turn text, cut to `n` characters.
    static func oneLine(_ s: String, _ n: Int) -> String {
        var out = String.UnicodeScalarView()
        for u in s.precomposedStringWithCompatibilityMapping.unicodeScalars {
            switch u.properties.generalCategory {
            case .control, .lineSeparator, .paragraphSeparator: out.append(" ")
            case .format, .privateUse, .unassigned: continue
            default: out.append(u)
            }
        }
        let one = String(out).split(whereSeparator: \.isWhitespace).joined(separator: " ")
        return one.count > n ? String(one.prefix(n - 1)) + "…" : one
    }

    /// "<key> · <update title>: <first line>" or "<key> · <text>", cut to 120 characters; nil when empty.
    static func line(_ text: String, updateTitle: String?, key: String?) -> String? {
        var out = text
        if let t = updateTitle {
            out = "\(t): \(text.split(separator: "\n", omittingEmptySubsequences: false).first.map(String.init) ?? "")"
        }
        if let key, isTicketKey(key) {
            out = "\(key) · \(out)"
        }
        let cut = String(out.prefix(maxChars))
        return cut.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty ? nil : cut
    }
}
