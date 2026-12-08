// orch Companion: the Record Now shortcut ⌃⌥R (feature 2, owner's pick on 8 Dec 2026, ORCH-3432). Works from any
// app. It uses the Mac's own hot key call (Carbon RegisterEventHotKey), which needs no Accessibility or Input
// Monitoring permission. Pressed while nothing records: Record Now; while a recording runs: Stop Recording, the same
// as the menu. Settings can turn it off (another app may want the same keys).

import AppKit
import Carbon

let recordHotkeyKey = "recordHotkey"
/// On by default (R4.4: the default covers most people; the switch is for a clash with another app).
func recordHotkeyOn() -> Bool { UserDefaults.standard.object(forKey: recordHotkeyKey) as? Bool ?? true }

/// How the shortcut is written in the menu and in Settings.
let recordHotkeyWords = "⌃⌥R"

final class RecordHotkey {
    private var ref: EventHotKeyRef?
    private var handler: EventHandlerRef?
    var onPress: (() -> Void)?
    /// The last register call's result: false when another app holds ⌃⌥R already.
    private(set) var registered = false

    /// Turns the shortcut on or off as Settings says; safe to call again.
    func apply(on: Bool) {
        if on { register() } else { unregister() }
    }

    private func register() {
        guard ref == nil else { return }
        if handler == nil {
            var spec = EventTypeSpec(eventClass: OSType(kEventClassKeyboard), eventKind: UInt32(kEventHotKeyPressed))
            let me = Unmanaged.passUnretained(self).toOpaque()
            InstallEventHandler(GetApplicationEventTarget(), { _, _, data in
                guard let data else { return noErr }
                let hk = Unmanaged<RecordHotkey>.fromOpaque(data).takeUnretainedValue()
                DispatchQueue.main.async { hk.onPress?() }
                return noErr
            }, 1, &spec, me, &handler)
        }
        var id = EventHotKeyID()  // one hot key only: its tag stays 0, its number 1
        id.id = 1
        let status = RegisterEventHotKey(UInt32(kVK_ANSI_R), UInt32(controlKey | optionKey), id,
                                         GetApplicationEventTarget(), 0, &ref)
        registered = status == noErr && ref != nil
        if !registered { ref = nil }
    }

    private func unregister() {
        if let ref { UnregisterEventHotKey(ref) }
        ref = nil
        registered = false
    }
}
