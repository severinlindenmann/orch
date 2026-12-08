import SwiftUI

/// The five haptics of the phone (ORCH-3434, owner pick 8 Dec: actions only). Played at the touch, never after the server
/// answered; opening a row, a chat or a sheet stays silent. They follow the phone's own haptics setting.
enum Haptic: CaseIterable, Hashable, Sendable {
    /// An answer, Undo.
    case light
    /// Send, Archive, start recording.
    case firm
    /// The bell, a switch, a filter.
    case tick
    /// Discard, Delete.
    case warning
    /// Not sent (the one haptic that comes from the server's no).
    case error

    var feedback: SensoryFeedback {
        switch self {
        case .light: .impact(weight: .light)
        case .firm: .impact(weight: .medium)
        case .tick: .selection
        case .warning: .warning
        case .error: .error
        }
    }
}

/// Plays every haptic the model asked for (one modifier per kind, so two kinds in one tap both play).
struct HapticPlayer: ViewModifier {
    let model: AppModel
    func body(content: Content) -> some View {
        content
            .sensoryFeedback(Haptic.light.feedback, trigger: model.hapticCount(.light))
            .sensoryFeedback(Haptic.firm.feedback, trigger: model.hapticCount(.firm))
            .sensoryFeedback(Haptic.tick.feedback, trigger: model.hapticCount(.tick))
            .sensoryFeedback(Haptic.warning.feedback, trigger: model.hapticCount(.warning))
            .sensoryFeedback(Haptic.error.feedback, trigger: model.hapticCount(.error))
    }
}
