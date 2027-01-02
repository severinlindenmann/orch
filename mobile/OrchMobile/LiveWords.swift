import Foundation
import UserNotifications

/// What the helper writes right now as the answer to this phone's General text (ORCH-7021, relay-api.md "Live words"):
/// the whole text so far, only in memory, until the answer itself stands in the chat. The same rules as the web app's
/// (relay/web/app/rules.js, wordsPut and wordsNow).
struct LiveWords: Decodable, Sendable, Equatable {
    let workspace: String
    let replyTo: String
    let text: String
    var at: String = ""
    /// Until when they are shown. Set by this phone: the relay sends words that still stand again every 30 seconds.
    var until = Date.distantPast
    enum CodingKeys: String, CodingKey { case workspace, replyTo = "reply_to", text, at }

    static let kept: TimeInterval = 90
    /// After the end the words stay this long, so there is no gap before the answer itself comes.
    static let gap: TimeInterval = 3

    static func take(_ new: LiveWords, into all: inout [String: LiveWords], now: Date) {
        if new.text.isEmpty {
            guard var old = all[new.workspace] else { return }
            old.until = min(old.until, now.addingTimeInterval(gap))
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
    /// Live words from the stream; they go by themselves when nobody renews them.
    func takeWords(_ new: LiveWords, now: Date = Date()) {
        LiveWords.take(new, into: &liveWords, now: now)
        guard let until = liveWords[new.workspace]?.until else { return }
        Task { [weak self] in
            try? await Task.sleep(for: .seconds(max(0, until.timeIntervalSince(now)) + 0.05))
            guard let self, self.liveWords[new.workspace]?.until == until else { return }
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
        try? await relayClient.pushSeen(id: id, at: Int(at.timeIntervalSince1970 * 1000))
    }
}
