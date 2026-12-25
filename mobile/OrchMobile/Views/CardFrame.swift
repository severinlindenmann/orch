import SwiftUI

extension EnvironmentValues {
    /// The card is drawn inside another card (Needs you, ORCH-5922), which has the frame and the heading.
    @Entry var insideCard = false
}

/// The box of a question, request or command card: amber while it waits for the person.
private struct CardFrame: ViewModifier {
    let waits: Bool
    @Environment(\.insideCard) private var insideCard
    func body(content: Content) -> some View {
        if insideCard {
            content.frame(maxWidth: .infinity, alignment: .leading)
        } else {
            content.padding(16).frame(maxWidth: .infinity, alignment: .leading)
                .background(Theme.surface2, in: RoundedRectangle(cornerRadius: Theme.Radius.m, style: .continuous))
                .overlay(RoundedRectangle(cornerRadius: Theme.Radius.m, style: .continuous)
                    .stroke(waits ? Theme.warn.opacity(0.35) : Theme.border))
        }
    }
}

extension View {
    func cardFrame(waits: Bool) -> some View { modifier(CardFrame(waits: waits)) }
}
