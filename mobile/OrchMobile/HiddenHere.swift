import Foundation

// "Hide on this phone" (ORCH-6215): the person takes a workspace out of this phone's lists. It is this phone's own
// choice: nothing is deleted, and the computer and the person's other phones do not hear of it. Not to be mixed up with
// `Workspace.hidden` (ORCH-4525), which the relay keeps for the person on every device.

/// The workspaces hidden on this phone, kept in UserDefaults (it stays over a restart and an app update). Only the person
/// brings one back: a new message or a new list from the relay never does.
struct HiddenWorkspaces: Codable, Equatable, Sendable {
    /// Hidden workspace -> this phone's mute of it from before ("" = it was not muted).
    private(set) var hidden: [String: String] = [:]
    /// Shown again -> the mute the relay still has to put back (it could not be reached yet).
    private(set) var restoring: [String: String] = [:]

    static let defaultsKey = "hiddenHere"
    var isEmpty: Bool { hidden.isEmpty && restoring.isEmpty }
    func contains(_ workspace: String) -> Bool { hidden[workspace] != nil }

    mutating func hide(_ workspace: String, mutedUntil: String?) {
        guard hidden[workspace] == nil else { return }
        // hidden again before the old mute was back: that one still counts, not the silence of the hiding
        hidden[workspace] = restoring.removeValue(forKey: workspace) ?? mutedUntil ?? ""
    }
    /// Returns the mute from before; nil = it was not hidden.
    @discardableResult mutating func show(_ workspace: String) -> String? {
        guard let before = hidden.removeValue(forKey: workspace) else { return nil }
        restoring[workspace] = before
        return before
    }
    mutating func restored(_ workspace: String) { restoring[workspace] = nil }
    /// The workspace was removed from this phone: added again later, it shows.
    mutating func forget(_ workspace: String) { hidden[workspace] = nil; restoring[workspace] = nil }

    static func mute(_ before: String, now: Date = Date()) -> Mute {
        guard MuteRules.isMuted(before, now: now) else { return .off }
        return MuteRules.date(before).map { .until($0) } ?? .forever
    }

    init() {}
    /// A field a newer or older app does not know never loses the list.
    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        hidden = (try? c.decodeIfPresent([String: String].self, forKey: .hidden)) ?? [:]
        restoring = (try? c.decodeIfPresent([String: String].self, forKey: .restoring)) ?? [:]
    }
    static func load(_ defaults: UserDefaults = .standard) -> HiddenWorkspaces {
        defaults.data(forKey: defaultsKey).flatMap { try? JSONDecoder().decode(HiddenWorkspaces.self, from: $0) } ?? HiddenWorkspaces()
    }
    func save(_ defaults: UserDefaults = .standard) {
        if isEmpty { defaults.removeObject(forKey: Self.defaultsKey) }
        else if let data = try? JSONEncoder().encode(self) { defaults.set(data, forKey: Self.defaultsKey) }
    }
}

/// The words of Read all and Hide, in one place.
enum WorkspaceSwipeRules {
    static let readAll = "Read all"
    /// The narrow button behind the row; the menu and VoiceOver say `hideHere`.
    static let hide = "Hide"
    static let hideHere = "Hide on this phone"
    static let show = "Show"
    static let hiddenMark = "Hidden on this phone"
    static let explain = "Hidden only on this phone, with no notifications. Nothing is deleted, and your computer and other phones still show it."
    static let allHidden = "All workspaces are hidden on this phone."
    static func readDone(_ name: String) -> String { "Everything in \(name) is read." }
    static func hideDone(_ name: String) -> String { "\(name) is hidden on this phone only. No notifications here, nothing deleted." }
    static func line(_ count: Int) -> String { "\(count) hidden on this phone" }
}

extension AppModel {
    func isHiddenHere(_ workspace: String) -> Bool { hiddenHere.contains(workspace) }
    /// The workspaces the lists, Needs you, Tickets, the search and the counts work with.
    var shownWorkspaces: [Workspace] { hiddenHere.hidden.isEmpty ? workspaces : workspaces.filter { !isHiddenHere($0.id) } }
    /// What the line at the end of the list brings back, by the name shown on this phone.
    var hiddenWorkspaces: [Workspace] {
        guard !hiddenHere.hidden.isEmpty else { return [] }
        return workspaces.filter { isHiddenHere($0.id) }
            .sorted { WorkspaceAlias.name(for: $0).localizedCaseInsensitiveCompare(WorkspaceAlias.name(for: $1)) == .orderedAscending }
    }
    /// What the searches look through.
    var searchData: ChatData {
        guard !hiddenHere.hidden.isEmpty else { return chatData }
        var d = chatData
        d.workspaces = shownWorkspaces
        d.messages.removeAll { isHiddenHere($0.workspaceId) }
        return d   // tickets come from `chatRooms`, forgotten ones only of `workspaces`
    }
    /// Tickets of hidden workspaces that match: only the search of the Tickets page shows them, and says so (ORCH-6353).
    func hiddenTicketHits(_ query: String) -> [TicketRow] {
        guard !hiddenHere.hidden.isEmpty else { return [] }
        var d = chatData
        d.workspaces = hiddenWorkspaces
        d.messages = []   // tickets only: their messages stay out of every search
        return ChatBuilder.search(query, d, rows: ChatBuilder.rooms(d, read: readState)).chats.filter { $0.ticket.ticket != nil }
    }
    var shownPins: [PinnedTicket] { hiddenHere.hidden.isEmpty ? ticketPins : ticketPins.filter { !isHiddenHere($0.workspace) } }

    func hideHere(_ workspace: String) {
        guard !isHiddenHere(workspace) else { return }
        haptic(.firm)
        hiddenHere.hide(workspace, mutedUntil: self.workspace(workspace)?.mutedUntil)
        Task { await settleHidden() }
    }
    func showHere(_ workspace: String) {
        guard let before = hiddenHere.show(workspace) else { return }
        haptic(.light)
        setLocalMute(workspace, before.isEmpty ? nil : before)   // no bell for a moment on the row that comes back
        Task { await settleHidden() }
    }

    /// Silence for the hidden ones, and the old mute back for those shown again. The relay keeps the mute per phone, so
    /// no other device changes. Quiet: what does not get through is tried again with every refresh.
    func settleHidden() async {
        guard !hiddenHere.isEmpty else { return }
        await hiddenFlight.run { [weak self] in await self?.settleHiddenPass() }
    }
    private func settleHiddenPass() async {
        let generation = dataGeneration, known = Set(workspaces.map(\.id))
        for ws in hiddenHere.hidden.keys.sorted() where known.contains(ws) {
            PushClear.clear(workspace: ws)
            guard workspace(ws)?.mutedUntil != Mute.forever.wire else { continue }
            guard let w = try? await relayClient.setMute(workspace: ws, mute: .forever) else { continue }
            guard generation == dataGeneration else { return }
            if isHiddenHere(ws) { setLocalMute(ws, w.mutedUntil) }
        }
        for (ws, before) in hiddenHere.restoring where known.contains(ws) {
            let mute = HiddenWorkspaces.mute(before)
            guard (try? await relayClient.setMute(workspace: ws, mute: mute)) != nil else { continue }
            guard generation == dataGeneration else { return }
            guard hiddenHere.restoring[ws] == before else { continue }   // hidden again meanwhile
            hiddenHere.restored(ws)
            setLocalMute(ws, mute.wire)
        }
    }
}
