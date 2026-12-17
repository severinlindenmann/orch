import SwiftUI

/// ORCH-3550 (A1, picture a-after): the typed message holds a password or token. Never automatic: the person keeps it
/// as a key for the workspace (only when the workspace can keep it out of its files) or removes it; either way Send
/// goes on. Pulling the sheet down goes back to the message, nothing is sent.
struct KeyAsk: Identifiable, Equatable {
    let id = UUID()
    let found: KeyHints.Found
    /// The workspace keeps a key sent from this phone (it says so); else only Remove is offered.
    let canKeep: Bool
    /// Where the key would go, in the sheet's words: this ticket's helper, or the workspace.
    let forTicket: Bool
}

struct KeyAskSheet: View {
    let ask: KeyAsk
    let workspaceName: String
    var onKeep: (_ value: String, _ name: String) -> Void
    var onRemove: (_ values: [String]) -> Void
    @State private var name = ""

    private var keepable: (value: String, name: String)? {
        if case .one(let value, let name) = ask.found, ask.canKeep { return (value, name) }
        return nil
    }
    private var values: [String] {
        switch ask.found {
        case .one(let value, _): [value]
        case .removeOnly(let values): values
        case .none: []
        }
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            Text("This message holds a key").themeFont(20, .bold).accessibilityAddTraits(.isHeader)
            Text(explanation).themeFont(15).foregroundStyle(Theme.muted).fixedSize(horizontal: false, vertical: true)
            if let keepable {
                HStack {
                    Text("Name").themeFont(15).foregroundStyle(Theme.muted)
                    TextField("key-name", text: $name).themeFont(15, .semibold).multilineTextAlignment(.trailing)
                        .textInputAutocapitalization(.never).autocorrectionDisabled()
                        .onChange(of: name) { _, typed in let clean = KeyHints.cleanName(typed); if clean != typed { name = clean } }
                        .accessibilityIdentifier("key-ask-name")
                }
                .padding(.horizontal, 14).frame(minHeight: 48)
                .overlay(RoundedRectangle(cornerRadius: Theme.Radius.m, style: .continuous).stroke(Theme.borderStrong))
                Button("Keep it as a key and send") { onKeep(keepable.value, name) }
                    .buttonStyle(PrimaryButtonStyle()).disabled(!KeyHints.nameOK(name))
                    .accessibilityIdentifier("key-ask-keep")
                Button("Remove it and send") { onRemove(values) }.buttonStyle(SecondaryButtonStyle())
                    .accessibilityIdentifier("key-ask-remove")
            } else {
                Button("Remove it and send") { onRemove(values) }.buttonStyle(PrimaryButtonStyle())
                    .accessibilityIdentifier("key-ask-remove")
            }
        }
        .padding(20)
        .onAppear { if name.isEmpty, let keepable { name = keepable.name } }
        .presentationDetents([.medium]).presentationBackground(Theme.surface).presentationDragIndicator(.visible)
        .accessibilityIdentifier("key-ask-sheet")
    }

    private var explanation: String {
        if keepable != nil {
            let who = ask.forTicket ? "Only this ticket's helper may use it." : "A helper may use it when a ticket needs it."
            return "Keep it safe on \(workspaceName) as a key. \(who) The chat shows only its name."
        }
        if case .removeOnly(let values) = ask.found, values.count > 1 { return "It holds more than one key. They are removed before the message is sent." }
        if case .removeOnly = ask.found { return "The key is part of a web address. It is removed before the message is sent." }
        return "It is removed before the message is sent. The chat shows [removed] in its place."
    }
}
