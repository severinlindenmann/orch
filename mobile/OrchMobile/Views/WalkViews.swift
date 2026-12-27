import SwiftUI

/// Above the message box after an answer: how many more need the person, the next one, and Next (ORCH-6361).
struct NextBar: View {
    let next: WalkRules.Next
    let onNext: () -> Void
    let onClose: () -> Void
    @Environment(AppModel.self) private var model
    @Environment(\.dynamicTypeSize) private var typeSize

    var body: some View {
        let ticket = next.chat.ticket.flatMap { model.ticket(next.chat.workspace, $0) }
        let name = model.workspace(next.chat.workspace).map { WorkspaceAlias.name(for: $0) } ?? "Workspace"
        let layout = typeSize.isAccessibilitySize ? AnyLayout(VStackLayout(alignment: .leading, spacing: 8)) : AnyLayout(HStackLayout(spacing: 8))
        layout {
            VStack(alignment: .leading, spacing: 2) {
                Text(WalkRules.count(next.left)).themeFont(13, .semibold).foregroundStyle(Theme.warn)
                Text(ticket?.displayTitle ?? name).themeFont(15, .semibold).lineLimit(1)
                Text(NeedsYouRules.place(next.kind, workspace: ticket == nil ? "" : name, key: nil)).themeFont(13).foregroundStyle(Theme.muted).lineLimit(1)
            }.frame(maxWidth: .infinity, alignment: .leading).accessibilityElement(children: .combine).accessibilityIdentifier("next-bar-words")
            HStack(spacing: 0) {
                Button(WalkRules.button, action: onNext).buttonStyle(ChoiceButtonStyle(primary: true)).accessibilityIdentifier("next-bar-next")
                Button(action: onClose) {
                    Image(systemName: "xmark").themeFont(15).foregroundStyle(Theme.muted).frame(width: 44, height: 44).contentShape(Rectangle())
                }.buttonStyle(PressStyle()).accessibilityLabel("Close").accessibilityIdentifier("next-bar-close")
            }
        }
        .foregroundStyle(Theme.text).padding(.leading, 16).padding(.trailing, 4).padding(.vertical, 8)
        .background(Theme.surface, in: RoundedRectangle(cornerRadius: Theme.Radius.l, style: .continuous))
        .overlay { RoundedRectangle(cornerRadius: Theme.Radius.l, style: .continuous).strokeBorder(Theme.border, lineWidth: 1) }
        .padding(.horizontal, 12).padding(.top, 8)
        .accessibilityElement(children: .contain).accessibilityIdentifier("next-bar")
    }
}

/// "Suggested: TIMESTAMP. The old files carry a time of day; DATE would lose it.", under a question (ORCH-6361).
struct SuggestionLine: View {
    let line: SuggestionRules.Line
    var body: some View {
        (Text(verbatim: line.lead).fontWeight(.semibold).foregroundStyle(Theme.brand) + Text(verbatim: " " + line.reason).foregroundStyle(Theme.muted))
            .themeFont(15).fixedSize(horizontal: false, vertical: true).accessibilityIdentifier("question-because")
    }
}

/// An empty Needs you: what is worked on now and what was finished today, three of each at most (ORCH-6361).
struct IdleLists: View {
    let lists: IdleRules.Lists
    let onOpen: (ConversationID) -> Void
    @Environment(AppModel.self) private var model

    var body: some View {
        part(IdleRules.workingTitle, lists.working)
        part(IdleRules.finishedTitle, lists.finished)
    }
    @ViewBuilder private func part(_ title: String, _ rows: [IdleRules.Row]) -> some View {
        if !rows.isEmpty {
            Eyebrow(text: title).padding(.top, 8)
            ForEach(rows) { row($0) }
        }
    }
    private func row(_ row: IdleRules.Row) -> some View {
        let name = model.workspace(row.workspace).map { WorkspaceAlias.name(for: $0) } ?? "Workspace"
        let working = row.line?.tone == .working
        return Button { onOpen(.topic(workspace: row.workspace, ticket: row.ticket)) } label: {
            VStack(alignment: .leading, spacing: 4) {
                HStack(alignment: .firstTextBaseline, spacing: 8) {
                    Text(row.title).themeFont(17, .semibold).foregroundStyle(Theme.text).lineLimit(2)
                    Spacer(minLength: 0)
                    Text(ShellTime.short(row.at)).themeFont(13).foregroundStyle(Theme.muted)
                }
                Text(TicketTabRules.line(key: row.key, workspace: name)).themeFont(13).foregroundStyle(Theme.muted)
                HStack(alignment: .firstTextBaseline, spacing: 6) {
                    Circle().fill(working ? Theme.brand : Theme.muted).frame(width: 8, height: 8).accessibilityHidden(true)
                    Text(row.line?.words ?? TopicStatus.done.label).themeFont(15).foregroundStyle(working ? Theme.brand : Theme.muted).lineLimit(2)
                }
            }.multilineTextAlignment(.leading).frame(maxWidth: .infinity, alignment: .leading).contentShape(Rectangle())
        }.buttonStyle(PressStyle()).cardFrame(waits: false)
            .accessibilityElement(children: .combine).accessibilityAddTraits(.isButton).accessibilityIdentifier("idle-\(row.ticket)")
    }
}
