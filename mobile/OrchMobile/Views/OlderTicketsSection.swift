import SwiftUI

/// "Older, from your computers" in the search (ORCH-5923, owner's pick A on ORCH-5778 q3): the tickets the computers found,
/// under the phone's own, and one plain line each for a computer that is off, silent or too old.
struct OlderTicketsSection: View {
    let query: String
    let hits: [FoundTicket]
    /// The Tickets page also asks the workspaces hidden on this phone, and says so on a hit (ORCH-6353).
    var withHidden = false
    /// The screen that shows the search opens a hit in its own stack; nil = in the Workspaces stack.
    var open: ((FoundTicket) -> Void)? = nil
    @Environment(AppModel.self) private var model
    @State private var asked = 0

    private struct Ask: Equatable { var words: String?; var times: Int }

    var body: some View {
        let find = model.ticketFind.flatMap { $0.words == TicketFindRules.words(query) ? $0 : nil }
        let notes = find.map { TicketFindRules.notes($0) { model.senderName($0) } } ?? []
        VStack(alignment: .leading, spacing: 12) {
            if !hits.isEmpty || !notes.isEmpty { Eyebrow(text: TicketFindRules.title).accessibilityAddTraits(.isHeader) }
            ForEach(hits) { row($0) }
            ForEach(Array(notes.enumerated()), id: \.offset) { _, note in noteRow(note) }
        }.frame(maxWidth: .infinity, alignment: .leading)
            .accessibilityElement(children: .contain).accessibilityIdentifier("older-tickets")
            .task(id: Ask(words: TicketFindRules.words(query), times: asked)) { [asked] in
                if asked == 0 { try? await Task.sleep(for: TicketFind.typing) }
                if !Task.isCancelled { await model.findOnComputers(query, again: asked > 0, withHidden: withHidden) }
            }
            .onChange(of: query) { _, _ in asked = 0 }
    }

    private func row(_ h: FoundTicket) -> some View {
        let name = model.isHiddenHere(h.workspace) ? WorkspaceSwipeRules.hit(model.senderName(h.workspace)) : model.senderName(h.workspace)
        return Button { if let open { open(h) } else { model.openFound(h) } } label: {
            HStack {
                VStack(alignment: .leading, spacing: 4) {
                    Text(TitleTags.clean(h.title)).themeFont(16, .semibold).lineLimit(3)
                    Text(TicketFindRules.line(h, workspace: name)).themeFont(13).foregroundStyle(Theme.muted)
                }.multilineTextAlignment(.leading)
                Spacer(); ShellChevron()
            }.orchCard().contentShape(Rectangle())
        }.buttonStyle(PressStyle()).foregroundStyle(Theme.text).accessibilityIdentifier("found-\(h.id)")
    }

    @ViewBuilder private func noteRow(_ note: TicketFindRules.Note) -> some View {
        switch note {
        case .asking(let words):
            HStack(spacing: 10) {
                ProgressView().controlSize(.small).accessibilityHidden(true)
                Text(words).themeFont(14).foregroundStyle(Theme.muted)
            }.accessibilityElement(children: .combine).accessibilityIdentifier("find-asking")
        case .line(let words):
            Text(words).themeFont(14).foregroundStyle(Theme.muted).accessibilityIdentifier("find-note")
        case .again(let words):
            HStack(spacing: 12) {
                Text(words).themeFont(14).foregroundStyle(Theme.muted).accessibilityIdentifier("find-silent")
                Button("Try again") { asked += 1 }.themeFont(15, .semibold).foregroundStyle(Theme.brand).buttonStyle(PressStyle())
                    .frame(minHeight: 44).contentShape(Rectangle()).accessibilityIdentifier("find-again")
            }
        }
    }
}
