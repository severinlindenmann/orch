import Foundation

/// The one picture or page of a result, shown on its Needs you card so the result can be accepted there (ORCH-6361).
struct ResultLook: Equatable, Sendable {
    let item: ArtifactItem
    let size: Int?
    /// What exactly is shown: another revision of the file is another stamp.
    var stamp: String { [item.id, item.rev ?? "", item.blobId ?? "", item.url?.absoluteString ?? ""].joined(separator: "|") }

    /// Pictures and pages up to this size are loaded for the card; a larger one opens as before.
    static let maxBytes = 12_000_000
    /// A card shows this much of a result, as height per width; what is longer opens in full before it can be accepted.
    static let maxHeight = 1.3
    /// So many results show their file at once; the next ones move up.
    static let shownAtOnce = 3

    /// Is the ticket's whole file list as new as the result? An earlier one may still show the file of the round before.
    /// Both times are the computer's own; it may ask a moment after it made the list.
    static func isCurrent(list: String?, asked: String) -> Bool {
        guard let list = ShellTime.date(list), let asked = ShellTime.date(asked) else { return false }
        return list >= asked.addingTimeInterval(-60)
    }

    /// nil = no file, several, or one the card cannot show: "Open the result" stays. `current`: `isCurrent`. A list that does
    /// not say how many files there are may leave some out.
    static func single(_ view: TicketSnapshot?, current: Bool, in chat: ConversationID) -> ResultLook? {
        guard let view, current, view.away.isEmpty, let total = view.filesTotal, total <= view.attachments.filter(\.isBlob).count else { return nil }
        // a page comes with its own picture right behind it: one result, the page is the one to look at
        let pictures = Set(view.attachments.compactMap(\.preview))
        let things = view.attachments.filter { ["image", "file", "html", "link"].contains($0.kind) && !pictures.contains($0.artifactId ?? "") }
        guard things.count == 1, let only = things.first, (only.size ?? 0) <= maxBytes else { return nil }
        let item = ArtifactItem(only, in: chat)
        switch item.kind {
        case .image where item.blobId != nil: return ResultLook(item: item, size: only.size)
        case .html where item.webPage == nil && item.url != nil: return ResultLook(item: item, size: only.size)
        case .file where item.blobId != nil && item.mime?.hasPrefix("text/html") == true: return ResultLook(item: item, size: only.size)
        default: return nil
        }
    }

    /// The height per width the card gives it, and whether all of it is then on the card.
    static func fit(height: Double, width: Double) -> (ratio: Double, whole: Bool) {
        guard width > 0, height > 0, height.isFinite, width.isFinite else { return (maxHeight, false) }
        let ratio = height / width
        return (min(max(ratio, 0.2), maxHeight), ratio >= 0.2 && ratio <= maxHeight * 1.01)
    }

    /// An app of several pages shows only its first one on the card.
    static func hasMore(_ content: PublishContent) -> Bool {
        guard case .bundle(let bundle, _) = content else { return false }
        return bundle.files.contains { $0.path != bundle.entry && ($0.type.hasPrefix("text/html") || $0.path.lowercased().hasSuffix(".html") || $0.path.lowercased().hasSuffix(".htm")) }
    }

    enum Button: Equatable { case open, look, accept }
    /// The filled button: Accept only for what was seen, whole on the card or opened in full.
    static func button(shown: Shown, opened: Bool) -> Button {
        if opened || shown == .whole { return .accept }
        return shown == .start ? .look : .open
    }
    /// What the card shows of the file right now.
    enum Shown: Equatable, Sendable { case loading, failed, start, whole }

    /// Runs in the page, apart from its own scripts: its height and width, and whether more is hidden inside it (a list
    /// that scrolls, a closed part, another page).
    static let measure = """
    (function () {
      var d = document.documentElement, b = document.body || d;
      var more = !!document.querySelector('iframe,frame,object,embed,details:not([open]),dialog,video,audio');
      if (!more) Array.prototype.some.call(document.querySelectorAll('*'), function (e) {
        if (e === d || e === b) return false;
        var s = getComputedStyle(e);
        var cut = (e.scrollHeight > e.clientHeight + 4 && s.overflowY !== 'visible') || (e.scrollWidth > e.clientWidth + 4 && s.overflowX !== 'visible');
        return more = cut && e.clientHeight > 0;
      });
      return { h: Math.max(d.scrollHeight, b.scrollHeight), w: window.innerWidth, wide: Math.max(d.scrollWidth, b.scrollWidth), more: more };
    })()
    """
    static func measured(_ value: Any?) -> (ratio: Double, whole: Bool) {
        guard let d = value as? [String: Any], let h = (d["h"] as? NSNumber)?.doubleValue, let w = (d["w"] as? NSNumber)?.doubleValue else { return (maxHeight, false) }
        let fit = fit(height: h, width: w), wide = (d["wide"] as? NSNumber)?.doubleValue ?? .infinity
        return (fit.ratio, fit.whole && wide <= w + 4 && (d["more"] as? NSNumber)?.boolValue == false)
    }
}

extension AppModel {
    func resultLook(workspace: String, ticket: String, asked: String) -> ResultLook? {
        ResultLook.single(self.ticket(workspace, ticket)?.view, current: hasResultFiles(workspace: workspace, ticket: ticket, asked: asked),
                          in: .topic(workspace: workspace, ticket: ticket))
    }
    /// The phone has the whole file list of the ticket, made for the result asked about at `asked`.
    func hasResultFiles(workspace: String, ticket: String, asked: String) -> Bool {
        let feed = v2.listAt(Self.loadKey(workspace: workspace, ticket: ticket))
        if ResultLook.isCurrent(list: feed, asked: asked) { return true }
        return updates.contains { $0.workspace == workspace && $0.ticket == ticket && $0.ticketView?.filesTotal != nil && ResultLook.isCurrent(list: $0.at, asked: asked) }
    }
}
