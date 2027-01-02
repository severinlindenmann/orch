import Foundation
import UserNotifications

/// What the helper writes right now as the answer to this phone's General text (ORCH-7021, relay-api.md "Live words"):
/// the whole text so far, only in memory, until the answer itself stands in the chat. The same rules as the web app's
/// (relay/web/app/rules.js, wordsPut and wordsNow).
struct LiveWords: Sendable, Equatable {
    let workspace: String
    let replyTo: String
    /// Empty: nothing more to show.
    let text: String
    /// Rises with every send: older words that come again are dropped.
    var n: Int
    var at: String = ""
    /// Until when they are shown. Set by this phone: the relay sends words that still stand again every 30 seconds.
    var until = Date.distantPast

    static let kept: TimeInterval = 90
    /// After the end the words stay this long, so there is no gap before the answer itself comes.
    static let gap: TimeInterval = 3

    /// The phone's own check, as for every message (SignedCheck): only words of an accepted workspace for this phone,
    /// read from the copy that was checked; words without an envelope only where such messages show too.
    static func checked(_ message: JSONValue, me: String, keys: FeedCheck.Keys, nowMs: Int64 = MessageSigner.nowMs()) -> LiveWords? {
        guard let from = message["from"]?.string, let id = message["id"]?.string else { return nil }
        let env = message["envelope"].flatMap { FeedCheck.plain($0) as? [String: Any] }
        let (verdict, copy) = SignedCheck.run(envelope: env, from: from, id: id, type: "text", me: me, accepted: keys.accepted,
                                                hints: keys.hints, nowMs: nowMs, signedOnly: keys.signedOnly)
        let said: JSONValue
        switch (verdict, copy) {
        case (.ok, let s?): said = FeedCheck.value(.object(s))
        case (.unsigned, _): said = message
        default: return nil
        }
        guard said["type"]?.string == "text", said["to"]?.string == me, let body = said["body"], let live = body["live"],
              let n = live["n"]?.int, let asked = said["reply_to"]?.string, let text = body["text"]?.string else { return nil }
        let at = said["created_ms"]?.int.map { SignedCheck.iso(Int64($0)) } ?? said["created_at"]?.string ?? ""
        return LiveWords(workspace: from, replyTo: asked, text: live["end"] == .bool(true) ? "" : text, n: n, at: at)
    }

    static func take(_ new: LiveWords, into all: inout [String: LiveWords], now: Date) {
        if let old = all[new.workspace], new.n <= old.n { return }
        if new.text.isEmpty {
            guard var old = all[new.workspace] else { return }
            old.until = min(old.until, now.addingTimeInterval(gap))
            old.n = new.n
            all[new.workspace] = old
        } else {
            var words = new
            words.until = now.addingTimeInterval(kept)
            all[new.workspace] = words
        }
    }

    /// The chat with the words as its last line. An answer to that text, or any line of the helper after it, stands
    /// there already: then the chat as it is.
    static func showing(_ words: LiveWords?, in items: [ConvItem]) -> [ConvItem] {
        guard let words, !words.text.isEmpty else { return items }
        let asked = items.firstIndex { $0.id == words.replyTo }
        let answered = items.enumerated().contains { i, item in
            item.incoming && (item.replyTo == words.replyTo || asked.map { i > $0 } == true)
        }
        guard !answered else { return items }
        var line = ConvItem(id: "words-" + words.replyTo, at: words.at, side: .them, text: words.text)
        line.writing = true
        return items + [line]
    }
}

extension AppModel {
    /// Live words from the stream, once this phone's check lets them through.
    func takeWords(_ message: JSONValue) {
        guard let me = credentials?.phoneId ?? (useMock ? "ph_mock000000" : nil),
              let words = LiveWords.checked(message, me: me, keys: feedKeys) else { return }
        takeWords(words)
    }

    /// They go by themselves when nobody renews them.
    func takeWords(_ new: LiveWords, now: Date = Date()) {
        LiveWords.take(new, into: &liveWords, now: now)
        guard let until = liveWords[new.workspace]?.until else { return }
        wordsGo[new.workspace]?.cancel()
        wordsGo[new.workspace] = Task { [weak self] in
            try? await Task.sleep(for: .seconds(max(0, until.timeIntervalSince(now)) + 0.05))
            guard !Task.isCancelled, let self, self.liveWords[new.workspace]?.until == until else { return }
            self.liveWords[new.workspace] = nil
        }
    }

    /// How long a push takes (relay-api.md "Push times"): iOS says when it delivered each notification that is still in
    /// the list; the relay keeps only the milliseconds. Each one is said once; an older relay answers 404 and nothing is missing.
    func tellDelivered() async {
        guard !useMock, phase == .ready else { return }
        let all = await UNUserNotificationCenter.current().deliveredNotifications().map { note in
            let info = note.request.content.userInfo
            return (id: PushPayload.messageId(info) ?? PushPayload.textId(info), at: note.date)
        }
        for note in all.sorted(by: { $0.at > $1.at }).prefix(20) {
            guard let id = note.id else { continue }
            await tellDelivered(id, at: note.at)
        }
    }

    func tellDelivered(_ id: String, at: Date) async {
        guard toldDelivered.insert(id).inserted else { return }
        do { try await relayClient.pushSeen(id: id, at: Int(at.timeIntervalSince1970 * 1000)) }
        catch RelayError.api(let status, _, _) where status == 404 {}   // an older relay: not asked again
        catch { toldDelivered.remove(id) }   // no connection: with the next opening
    }
}
