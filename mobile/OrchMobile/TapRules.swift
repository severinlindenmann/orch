import Foundation

/// Controls that change on the tap (ORCH-3434, owner 8 Dec): the bell, the switches and the review buttons show the new
/// state at once and are sent behind. Only a "no" from the server takes the change back, with one line and Try again.
/// Adding or removing a workspace and leaving the account keep their short wait: they cannot be shown as done before they are.
enum TapRules {
    static let muteNotSaved = "Mute did not change."
    static let newsNotSaved = "News of this ticket did not change."
    static let hideNotSaved = "The list did not change."
    static let settingNotSaved = "That setting did not change."

    /// The settings as they read once the relay took `patch` (what the switch shows while it is on its way).
    static func applied(_ patch: SettingsPatch, to settings: PhoneSettings) -> PhoneSettings {
        var s = settings
        if let v = patch.speak { s.speak = v }
        if let v = patch.swissGerman { s.swissGerman = v }
        if let v = patch.ttsCapUsd { s.ttsCapUsd = v }
        if let v = patch.msg { s.msg = v }
        return s
    }

    /// The group mutes as they read once the relay took `mute` for `key`.
    static func groupMutes(_ mutes: [GroupMute], key: GroupKey, mute: Mute) -> [GroupMute] {
        var out = mutes.filter { $0.key != key }
        if let wire = mute.wire { out.append(GroupMute(host: key.host, id: key.id, mutedUntil: wire)) }
        return out
    }
}

/// What the settings show while changes are on their way (#6358): what the relay last said, with every change it has not
/// answered yet on top, in the order of the taps. The switches are not locked meanwhile (ORCH-5517), so a refusal takes
/// away only its own change, and an answer to one change never moves another.
struct SettingsLine {
    typealias Change = (inout PhoneSettings) -> Void
    private struct Tap { let id: UUID; var change: Change; var saved = false }
    private var said = PhoneSettings()
    /// A saved change stays here until no other is on its way: an answer written before it may still arrive.
    private var taps: [Tap] = []
    /// Moves on with every tap and every answer: a read that started before is older than what is shown.
    private(set) var version = 0

    var shown: PhoneSettings { taps.reduce(into: said) { $1.change(&$0) } }

    mutating func tap(_ change: @escaping Change) -> UUID {
        let id = UUID()
        taps.append(Tap(id: id, change: change)); version += 1
        return id
    }
    /// The relay took it. `whole`: the settings it answered with; `change`: this change as the relay has it now.
    /// False: this phone was signed out meanwhile, the answer is not for the settings shown now.
    mutating func saved(_ id: UUID, whole: PhoneSettings? = nil, _ change: Change? = nil) -> Bool {
        guard let i = taps.firstIndex(where: { $0.id == id }) else { return false }
        if let whole { said = whole }
        if let change { taps[i].change = change }
        taps[i].saved = true
        settle()
        return true
    }
    mutating func refused(_ id: UUID) -> Bool {
        guard let i = taps.firstIndex(where: { $0.id == id }) else { return false }
        taps.remove(at: i)
        settle()
        return true
    }
    /// The settings as just read from the relay.
    mutating func read(_ settings: PhoneSettings) { said = settings }
    /// One part the relay told in between (the news list).
    mutating func told(_ change: @escaping Change) {
        taps.append(Tap(id: UUID(), change: change, saved: true))
        settle()
    }
    private mutating func settle() {
        version += 1
        if taps.allSatisfy(\.saved) { said = shown; taps = [] }
    }
}
