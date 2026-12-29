import SwiftUI

extension EnvironmentValues {
    /// The card is drawn inside another card (Needs you, ORCH-5922), which has the frame and the heading.
    @Entry var insideCard = false
    /// The line above the card names its ticket already (a Space's chat, ORCH-4228): the card leaves the same title out.
    @Entry var ticketNamedAbove = false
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

/// The last row of a question card, on Needs you and in a chat: "Write your own", "Discard" and the date side by side, so more cards fit on the
/// screen; one under the other when the text is too large for one row.
struct CardFootRow<Ways: View, End: View>: View {
    @ViewBuilder var ways: () -> Ways
    @ViewBuilder var end: () -> End
    var body: some View {
        ViewThatFits(in: .horizontal) {
            HStack(spacing: 20) { ways(); Spacer(minLength: 0); end() }
            VStack(alignment: .leading, spacing: 4) { ways(); end() }
        }
    }
}
