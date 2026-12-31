import SwiftUI

struct ReceiptView: View {
    let receipt: Receipt
    var time: String
    var note: String? = nil
    var onRetry: (() -> Void)? = nil
    var onDiscard: (() -> Void)? = nil
    /// Sits at the bottom-right inside the bubble next to the text (no own full-width line).
    var inline = false
    var tint: Color = Theme.muted
    /// "Waiting" beside the clock while no offline banner says why the message has not left yet.
    var waitingWord = false
    /// The state written out next to the ticks (the newest own text in General).
    var word = false
    static func showsWaitingWord(offline: Bool, note: String?) -> Bool { !offline && note == nil }
    @Environment(\.accessibilityReduceMotion) private var reduceMotion

    var body: some View {
        VStack(alignment: .trailing, spacing: 6) {
            if case .failed(let why) = receipt {
                stamp
                // Read once through "Not sent" above, so VoiceOver skips the visible copy.
                Text(why).foregroundStyle(tint).multilineTextAlignment(.trailing)
                    .fixedSize(horizontal: false, vertical: true)
                    .accessibilityHidden(true).accessibilityIdentifier("receipt-why")
                recovery
            } else {
                stamp
                if case .queued = receipt, let note {
                    Text(note).foregroundStyle(tint).accessibilityIdentifier("receipt-wait")
                        .fixedSize(horizontal: false, vertical: true)
                }
            }
        }
        .themeFont(inline ? 12 : 13).foregroundStyle(tint)
        .frame(maxWidth: inline ? nil : .infinity, alignment: .trailing)
    }

    private var stamp: some View {
        HStack(spacing: 5) {
            Text(time)
            Group {
                switch receipt {
                case .queued:
                    if waitingWord { Text("Waiting").accessibilityHidden(true) }
                    Image(systemName: "clock").accessibilityLabel("Waiting to send").accessibilityIdentifier("receipt-queued")
                case .sent:
                    if word { Text("Sent").accessibilityHidden(true) }
                    Image(systemName: "checkmark").accessibilityLabel("Sent").accessibilityIdentifier("receipt-sent")
                case .delivered:
                    if word { Text("Delivered").accessibilityHidden(true) }
                    checks.accessibilityLabel("Delivered").accessibilityIdentifier("receipt-delivered")
                case .started:
                    if word { Text("Read").accessibilityHidden(true) }
                    checks
                        .foregroundStyle(Theme.brand).accessibilityElement(children: .ignore)
                        .accessibilityLabel(word ? "Read" : "Delivered").accessibilityIdentifier("receipt-started")
                case .read:
                    if word { Text("Read").accessibilityHidden(true) }
                    checks
                        .foregroundStyle(Theme.brand).accessibilityElement(children: .ignore)
                        .accessibilityLabel("Read").accessibilityIdentifier("receipt-read")
                case .failed(let why):
                    Text("Not sent").foregroundStyle(Theme.danger).accessibilityLabel(NotSentNote.spoken(why))
                        .accessibilityIdentifier("receipt-failed")
                }
            }.id(receiptKey).transition(reduceMotion ? .identity : .opacity.combined(with: .offset(y: 3)))
        }.animation(reduceMotion ? nil : Motion.smooth, value: receipt)
    }

    private var checks: some View {
        HStack(spacing: 0) {
            Image(systemName: "checkmark")
            Image(systemName: "checkmark").offset(x: -5).padding(.trailing, -5)
        }.accessibilityElement(children: .ignore)
    }

    private var receiptKey: String {
        switch receipt { case .queued: "queued"; case .sent: "sent"; case .delivered: "delivered"
        case .started: "started"; case .read: "read"; case .failed: "failed" }
    }

    @ViewBuilder private var recovery: some View {
        if case .failed = receipt {
            HStack(spacing: 8) {
                Button { onRetry?() } label: {
                    Text("Try again").frame(minWidth: 44, minHeight: 44).contentShape(Rectangle())
                }.disabled(onRetry == nil).accessibilityIdentifier("receipt-retry")
                Button { onDiscard?() } label: {
                    Text("Discard").frame(minWidth: 44, minHeight: 44).contentShape(Rectangle())
                }.disabled(onDiscard == nil).accessibilityIdentifier("receipt-discard")
            }.foregroundStyle(Theme.brand).buttonStyle(PressStyle())
        }
    }
}
