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

    /// The settings after the relay refused `patch`: only the fields of that patch go back to what they were at the
    /// tap, and only while they still show the refused value. A change made meanwhile stays (ORCH-5517: the switches
    /// are not locked while a change is on its way, so the whole settings from the tap would undo a saved one).
    static func takenBack(_ patch: SettingsPatch, from now: PhoneSettings, to before: PhoneSettings) -> PhoneSettings {
        var s = now
        if let v = patch.speak, s.speak == v { s.speak = before.speak }
        if let v = patch.swissGerman, s.swissGerman == v { s.swissGerman = before.swissGerman }
        if let v = patch.ttsCapUsd, s.ttsCapUsd == v { s.ttsCapUsd = before.ttsCapUsd }
        if let v = patch.msg, s.msg == v { s.msg = before.msg }
        return s
    }

    /// The group mutes as they read once the relay took `mute` for `key`.
    static func groupMutes(_ mutes: [GroupMute], key: GroupKey, mute: Mute) -> [GroupMute] {
        var out = mutes.filter { $0.key != key }
        if let wire = mute.wire { out.append(GroupMute(host: key.host, id: key.id, mutedUntil: wire)) }
        return out
    }
}
