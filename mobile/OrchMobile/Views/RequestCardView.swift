import SwiftUI

/// A request to the person from the feed (message standard §4, §6.2, §12; ORCH-2834): the summary, the details, then
/// one button per option (the recommended one filled). After the answer the buttons go and the state shows where it was
/// answered: "Answered on the phone · from the relay" until the workspace checks it, "Answered in the browser",
/// "Answered in the workspace", "No longer needed".
struct RequestCardView: View {
    let card: RequestCard
    @Environment(AppModel.self) private var model

    private var pending: String? { model.v2Pending[card.id] }
    private var label: String? { V2Words.label(card) }

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            Text(verbatim: card.title).themeFont(17, .semibold).fixedSize(horizontal: false, vertical: true)
                .accessibilityIdentifier("request-title")
            if !card.details.isEmpty {
                Text(verbatim: card.details).themeFont(15).foregroundStyle(Theme.text).fixedSize(horizontal: false, vertical: true)
            }
            if let label {
                VStack(alignment: .leading, spacing: 2) {
                    Text(label).themeFont(15, .semibold).foregroundStyle(Theme.muted).accessibilityIdentifier("request-state")
                    if let reason = card.state?.reason, !reason.isEmpty, ["expired", "taken_back"].contains(card.state?.value ?? "") {
                        Text(verbatim: reason).themeFont(13).foregroundStyle(Theme.muted)
                    }
                }
            } else if let pending {
                let chosen = card.options.first { $0.id == pending }?.label ?? pending
                Text("\(chosen). Sending…").themeFont(15).foregroundStyle(Theme.muted).accessibilityIdentifier("request-sent")
            } else if card.isOpen {
                buttons
            }
        }.padding(16).frame(maxWidth: .infinity, alignment: .leading)
            .background(Theme.surface2, in: RoundedRectangle(cornerRadius: Theme.Radius.m, style: .continuous))
            .overlay(RoundedRectangle(cornerRadius: Theme.Radius.m, style: .continuous)
                .stroke(card.isOpen && pending == nil ? Theme.warn.opacity(0.35) : Theme.border))
            .accessibilityElement(children: .contain).accessibilityIdentifier("request-\(card.id)")
    }

    private var buttons: some View {
        let row = ForEach(card.options, id: \.id) { option in
            Button(option.label) { Task { await model.answerRequest(card, option: option) } }
                .buttonStyle(ChoiceButtonStyle(primary: option.recommended)).accessibilityIdentifier("request-option-\(option.id)")
        }
        return ViewThatFits(in: .horizontal) {
            HStack(spacing: 10) { row }
            VStack(alignment: .leading, spacing: 10) { row }
        }
    }
}
