import SwiftUI

/// ORCH-4239 (iPhone smooth 3): the one set of motions of the app, springs only, so every move feels like the system's
/// own. Reduce Motion: no animation at all, the screen changes at once.
enum Motion {
    /// A touch answering: a pressed button, a control appearing under the finger, a row settling after a swipe.
    static let quick = Animation.snappy(duration: 0.2)
    /// Things arriving, leaving or making room: messages, rows, banners, the toast.
    static let smooth = Animation.smooth(duration: 0.3)

    static func quick(_ reduceMotion: Bool) -> Animation? { reduceMotion ? nil : quick }
    static func smooth(_ reduceMotion: Bool) -> Animation? { reduceMotion ? nil : smooth }
}

/// The pressed state of every custom button: a little smaller and dimmer, and back on a spring.
private struct PressFeedback: ViewModifier {
    let pressed: Bool
    let dim: Double
    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    func body(content: Content) -> some View {
        content.opacity(pressed ? dim : 1)
            .scaleEffect(pressed && !reduceMotion ? 0.97 : 1)
            .animation(Motion.quick(reduceMotion), value: pressed)
    }
}

/// Banners and notes above a screen's content slide the content instead of popping it (tap problem, model message,
/// mobile mode, tool warnings).
private struct BannerMotion: ViewModifier {
    let workspaceId: String?
    @Environment(AppModel.self) private var model
    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    private var shown: [String] {
        var keys = [model.tapProblem?.text ?? "", model.message ?? ""]
        keys += model.workspaces.filter { $0.mobileMode?.on == true }.map(\.id)
        if let workspaceId {
            keys += ToolAlertRules.rows(model.messages, workspaceId: workspaceId).map(\.name)
            if model.workspace(workspaceId)?.outdated == true { keys.append("outdated") }
        }
        return keys
    }
    func body(content: Content) -> some View { content.animation(Motion.smooth(reduceMotion), value: shown) }
}

/// Which messages slide in: only the ones added at the end of a chat that is already on screen. Not the first load,
/// not older pages above, not a whole batch after a long time away, and not a row that only changed its id (a sent
/// group message taking its place: one row goes, one comes).
enum ArrivalRules {
    static let mostAtOnce = 3
    /// `before` = the rows drawn last time; nil = the chat was not on screen yet.
    static func fresh(before: [String]?, now: [String]) -> Set<String> {
        guard let before, Set(before).isSubset(of: now) else { return [] }
        let known = Set(before)
        let start = now.lastIndex(where: known.contains).map { $0 + 1 } ?? 0
        let added = now[start...]
        return added.count > mostAtOnce ? [] : Set(added)
    }
}

/// A plain box, not state (as `VisibleRows`): noting the rows draws nothing again.
final class Arrivals {
    private var chat = ""
    private var before: [String]?
    private var fresh = Set<String>()

    /// Called with the rows about to be drawn; another chat starts over.
    func note(chat: String, rows: [String]) {
        if chat != self.chat { self.chat = chat; before = nil; fresh = [] }
        fresh.formUnion(ArrivalRules.fresh(before: before, now: rows))
        before = rows
    }
    func isFresh(_ id: String) -> Bool { fresh.contains(id) }
    /// Slid in once: a lazy row that scrolls away and back is simply there.
    func done(_ id: String) { fresh.remove(id) }
}

/// A new message rises into place. Only what is drawn moves (offset and opacity): the list's layout is final at once,
/// so the scroll to the end never chases a growing row (the loops of ORCH-3434).
private struct SlideIn: ViewModifier {
    let id: String
    let arrivals: Arrivals
    @State private var shown: Bool
    @Environment(\.accessibilityReduceMotion) private var reduceMotion

    init(id: String, arrivals: Arrivals) {
        self.id = id; self.arrivals = arrivals
        _shown = State(initialValue: !arrivals.isFresh(id))
    }
    func body(content: Content) -> some View {
        content.opacity(shown || reduceMotion ? 1 : 0)
            .offset(y: shown || reduceMotion ? 0 : 16)
            .onAppear {
                arrivals.done(id)
                if !shown { withAnimation(Motion.smooth(reduceMotion)) { shown = true } }
            }
    }
}

extension View {
    func pressFeedback(_ pressed: Bool, dim: Double = 0.7) -> some View { modifier(PressFeedback(pressed: pressed, dim: dim)) }
    func bannerMotion(workspaceId: String? = nil) -> some View { modifier(BannerMotion(workspaceId: workspaceId)) }
    func slideIn(_ id: String, _ arrivals: Arrivals) -> some View { modifier(SlideIn(id: id, arrivals: arrivals)) }
}
