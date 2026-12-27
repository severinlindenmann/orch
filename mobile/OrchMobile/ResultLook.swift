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

    /// nil = no file, several, or one the card cannot show: "Open the result" stays. `whole`: the phone has the ticket's full page.
    static func single(_ view: TicketSnapshot?, whole: Bool, in chat: ConversationID) -> ResultLook? {
        guard let view, whole, view.away.isEmpty else { return nil }
        let blobs = view.attachments.filter(\.isBlob)
        if let total = view.filesTotal, total > blobs.count { return nil }   // the list was cut: there is more to check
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
        return (min(max(ratio, 0.2), maxHeight), ratio <= maxHeight * 1.01)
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
    func resultLook(workspace: String, ticket: String) -> ResultLook? {
        ResultLook.single(self.ticket(workspace, ticket)?.view, whole: hasFullPage(workspace: workspace, ticket: ticket),
                          in: .topic(workspace: workspace, ticket: ticket))
    }
}
