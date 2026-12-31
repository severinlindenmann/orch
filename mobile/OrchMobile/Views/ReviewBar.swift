import SwiftUI

/// What the chat keeps of an Accept (ORCH-6358): "You accepted this · 09:35", quiet, in the middle like a day line.
struct AcceptedLine: View {
    let item: ConvItem
    var body: some View {
        HStack(spacing: 6) {
            Image(systemName: "checkmark").accessibilityHidden(true)
            Text([item.text, ShellTime.date(item.at).map(ShellTime.clock) ?? ""].filter { !$0.isEmpty }.joined(separator: " · "))
                .multilineTextAlignment(.center)
        }.themeFont(13).foregroundStyle(Theme.muted).padding(.vertical, 4).frame(maxWidth: .infinity)
            .accessibilityElement(children: .combine).accessibilityIdentifier("accepted-line")
    }
}

struct ReviewBar: View {
    let question: Question
    let onAskChanges: () -> Void
    @Environment(AppModel.self) private var model
    @State private var accepting = false
    @Environment(\.accessibilityReduceMotion) private var reduceMotion

    private var pending: String? { model.pendingAnswers[question.id] ?? model.queuedAnswers[question.id] }
    private var busy: Bool { accepting || pending != nil }
    /// Refused by the relay: the bar is open again with "Not sent · Try again" (ORCH-3434).
    private var refused: String? { if case .failed(let id)? = model.answerStatus(question) { id } else { nil } }

    var body: some View {
        VStack(spacing: 4) {
            if let refused { NotSentRetryLine(clientId: refused).padding(.horizontal, 16) }
            if accepting || pending == "accept" {
                // ORCH-3434: Accept shows at once; it is sent behind (the bar leaves when the review closes).
                HStack(spacing: 6) {
                    Image(systemName: "checkmark").accessibilityHidden(true)
                    Text("Accepted").themeFont(15, .semibold)
                }.foregroundStyle(Theme.brand).frame(maxWidth: .infinity, minHeight: 48)
                    .padding(.horizontal, 16).padding(.top, 12).padding(.bottom, 4)
                    .accessibilityElement(children: .combine).accessibilityIdentifier("review-accepted")
                    .transition(.scale(scale: 0.85).combined(with: .opacity))
            } else {
                // They go at once: fading, "Ask for changes" stood behind the word "Accepted".
                buttons.transition(.asymmetric(insertion: .opacity, removal: .identity))
            }
        }.animation(Motion.smooth(reduceMotion), value: accepting || pending == "accept")
            .background(Theme.bg)
            .accessibilityElement(children: .contain).accessibilityIdentifier("review-bar")
    }

    private var buttons: some View {
        HStack(spacing: 10) {
            Button {
                guard !busy else { return }
                accepting = true; model.haptic(.light)
                if let refused { model.discardAnswer(refused) }
                Task {
                    await model.answer(question, with: "accept")
                    accepting = false
                }
            } label: {
                label("Accept", spinning: false)
                    .foregroundStyle(Theme.onBrand)
                    .background(Theme.brand, in: RoundedRectangle(cornerRadius: Theme.Radius.m))
            }.accessibilityIdentifier("review-accept")
            Button(action: onAskChanges) {
                label("Ask for changes", spinning: pending != nil && pending != "accept")
                    .foregroundStyle(Theme.text)
                    .overlay(RoundedRectangle(cornerRadius: Theme.Radius.m).stroke(Theme.borderStrong))
            }.accessibilityIdentifier("review-changes")
        }
        .buttonStyle(PressStyle()).disabled(busy)
        .padding(.horizontal, 16).padding(.top, 12).padding(.bottom, 4)
    }

    private func label(_ title: String, spinning: Bool) -> some View {
        HStack(spacing: 6) {
            if spinning { ProgressView().controlSize(.small) }
            Text(title).themeFont(15, .semibold)
        }.frame(maxWidth: .infinity, minHeight: 48)
    }
}
