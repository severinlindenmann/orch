import SwiftUI

/// A command card in a chat (message standard §5.3, §5.7, §9; ORCH-2600): "Management wants to start a ticket here",
/// the title and the whole task, where it came from, then Allow once (filled) · No · More (Always, with what it covers).
/// After the decision the buttons go and the state shows ("Allowed on the phone", "Started", "No longer needed").
struct CommandCardView: View {
    let card: CommandCard
    /// The card sits in the target's own chat ("here"), else it names the target ("in Reports").
    var here: Bool = true
    @Environment(AppModel.self) private var model

    private var senderName: String { model.senderName(card.sender, named: card.message.fromName) }
    private var targetName: String { model.senderName(card.target) }
    private var pending: String? { model.v2Pending[card.id] }
    private var label: String? { V2Words.label(card) }

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            HStack(spacing: 6) {
                Image(systemName: "lock").accessibilityHidden(true)
                Text(V2Words.headline(card, senderName: senderName, targetName: targetName, here: here))
                    .accessibilityIdentifier("command-headline")
            }.themeFont(13, .semibold).foregroundStyle(card.isOpen && pending == nil ? Theme.warn : Theme.muted)
            Text(verbatim: card.title).themeFont(17, .semibold).fixedSize(horizontal: false, vertical: true)
            if !card.task.isEmpty {
                Text(verbatim: card.task).themeFont(15).foregroundStyle(Theme.text).fixedSize(horizontal: false, vertical: true)
                    .accessibilityIdentifier("command-task")
            }
            Text(provenance).themeFont(13).foregroundStyle(Theme.muted)
            if let label {
                VStack(alignment: .leading, spacing: 2) {
                    Text(label).themeFont(15, .semibold).foregroundStyle(Theme.muted).accessibilityIdentifier("command-state")
                    if let reason = card.reason, !reason.isEmpty, ["expired", "taken_back", "failed", "refused"].contains(card.value ?? "") {
                        Text(verbatim: reason).themeFont(13).foregroundStyle(Theme.muted)
                    }
                }
            } else if let pending {
                Text(pending == "no" ? "Not allowed. Waiting for \(targetName)…" : "Allowed. Waiting for \(targetName)…")
                    .themeFont(15).foregroundStyle(Theme.muted).accessibilityIdentifier("command-sent")
            } else if card.isOpen {
                buttons
                Text("Spending money always asks you.").themeFont(13).foregroundStyle(Theme.muted)
            } else {
                Text("Waiting for \(targetName)").themeFont(15).foregroundStyle(Theme.muted).accessibilityIdentifier("command-waiting")
            }
        }.padding(16).frame(maxWidth: .infinity, alignment: .leading)
            .background(Theme.surface2, in: RoundedRectangle(cornerRadius: Theme.Radius.m, style: .continuous))
            .overlay(RoundedRectangle(cornerRadius: Theme.Radius.m, style: .continuous)
                .stroke(card.isOpen && pending == nil ? Theme.warn.opacity(0.35) : Theme.border))
            .accessibilityElement(children: .contain).accessibilityIdentifier("command-\(card.id)")
    }

    private var provenance: String {
        if card.fromPhone { return card.sender == model.phoneId ? "Sent from this phone" : "Sent from a phone" }
        return "From \(senderName)"
    }

    /// The scopes More… offers: this chat always, this ticket when the command names one of the target's tickets, the
    /// whole workspace last (§5.5: the default is the chat, wider only when the person picks it).
    private var scopes: [AlwaysScope] {
        let ticket = card.commandTicket != nil || card.message.ticketOwner == card.target
        return ticket ? [.chat, .ticket, .workspace] : [.chat, .workspace]
    }

    private var buttons: some View {
        let row = Group {
            Button(V2Words.allowOnce(card)) { Task { await model.decide(card, choice: "allow_once") } }
                .buttonStyle(ChoiceButtonStyle(primary: true)).accessibilityIdentifier("command-allow-once")
            Button("No") { Task { await model.decide(card, choice: "no") } }
                .buttonStyle(ChoiceButtonStyle()).accessibilityIdentifier("command-no")
            Menu {
                ForEach(scopes, id: \.self) { scope in
                    Button(V2Words.always(card, senderName: senderName, scope: scope)) {
                        Task { await model.decide(card, choice: "always", scope: scope) }
                    }.accessibilityIdentifier("command-always-\(scope.rawValue)")
                }
            } label: { Text("More") }
                .buttonStyle(ChoiceButtonStyle()).accessibilityIdentifier("command-more")
                .accessibilityHint("Always allow, with what it covers")
        }
        return ViewThatFits(in: .horizontal) {
            HStack(spacing: 10) { row }
            VStack(alignment: .leading, spacing: 10) { row }
        }
    }
}
