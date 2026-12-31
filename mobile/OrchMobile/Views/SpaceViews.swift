import SwiftUI

/// A Space's icon: its emoji, else the first letter of its name, on a rounded square.
struct SpaceIcon: View {
    let space: WorkspaceSpace
    var size: CGFloat = 52
    var body: some View {
        Text(space.icon ?? String(space.name.prefix(1)).uppercased())
            .font(.system(size: size * 0.48, weight: .semibold)).lineLimit(1).minimumScaleFactor(0.5)
            .foregroundStyle(Theme.text).frame(width: size, height: size)
            .background(Theme.surface3, in: RoundedRectangle(cornerRadius: size * 0.27, style: .continuous))
            .accessibilityHidden(true)
    }
}

/// The open Spaces on top of a workspace's screen (draft A): one group of rows, then the chats.
struct SpacesBlock: View {
    let workspaceId: String
    let spaces: [WorkspaceSpace]
    @Environment(AppModel.self) private var model

    static func heading(_ words: String) -> some View {
        Text(words).themeFont(13, .medium).foregroundStyle(Theme.muted).accessibilityAddTraits(.isHeader)
            .listRowBackground(Color.clear).listRowSeparator(.hidden)
            .listRowInsets(EdgeInsets(top: 12, leading: 30, bottom: 4, trailing: 16))
    }

    var body: some View {
        let holds = model.needsOpen.holds.filter { $0.conversation.workspace == workspaceId }
        let reachable = model.presence(of: workspaceId).isOnline
        Section {
            Self.heading("Spaces")
            ForEach(Array(spaces.enumerated()), id: \.element.id) { n, space in
                row(space, holds: holds.filter { $0.space?.id == space.id }, reachable: reachable)
                    .listRowBackground(group(first: n == 0, last: n == spaces.count - 1))
                    .listRowSeparator(.hidden, edges: .top).listRowSeparator(n == spaces.count - 1 ? .hidden : .visible, edges: .bottom)
                    .listRowSeparatorTint(Theme.border)
                    .listRowInsets(EdgeInsets(top: 12, leading: 30, bottom: 12, trailing: 30))
            }
        }
    }

    private func group(first: Bool, last: Bool) -> some View {
        UnevenRoundedRectangle(topLeadingRadius: first ? Theme.Radius.m : 0, bottomLeadingRadius: last ? Theme.Radius.m : 0,
                               bottomTrailingRadius: last ? Theme.Radius.m : 0, topTrailingRadius: first ? Theme.Radius.m : 0, style: .continuous)
            .fill(Theme.surface2).padding(.horizontal, 16)
    }

    private func row(_ space: WorkspaceSpace, holds: [NeedsYouRules.Hold], reachable: Bool) -> some View {
        let status = SpaceRules.status(waiting: holds.count, working: space.working, reachable: reachable)
        // the list says no time: the newest thing this phone knows of the Space
        let at = (holds.map(\.item.at) + [space.chat.flatMap { model.conversationItems(.topic(workspace: workspaceId, ticket: $0)).last?.at }].compactMap { $0 }).max()
        return NavigationLink(value: ChatRoute.space(workspace: workspaceId, id: space.id)) {
            HStack(alignment: .top, spacing: 14) {
                SpaceIcon(space: space)
                VStack(alignment: .leading, spacing: 3) {
                    HStack(alignment: .firstTextBaseline, spacing: 6) {
                        Text(space.name).themeFont(17, .semibold).lineLimit(2)
                        Spacer(minLength: 4)
                        Text(ShellTime.short(at)).themeFont(13).foregroundStyle(holds.isEmpty ? Theme.muted : Theme.brand).lineLimit(1)
                    }
                    Text(status.words).themeFont(14).foregroundStyle(color(status.tone)).lineLimit(1)
                    if let goal = space.goal { Text(goal).themeFont(15).foregroundStyle(Theme.muted).lineLimit(1) }
                }.frame(maxWidth: .infinity, alignment: .leading).multilineTextAlignment(.leading)
            }.contentShape(Rectangle())
        }.buttonStyle(PressStyle()).foregroundStyle(Theme.text).navigationLinkIndicatorVisibility(.hidden)
            .accessibilityElement(children: .combine).accessibilityLabel(SpaceRules.spoken(space, status: status.words))
            .accessibilityIdentifier("space-\(workspaceId)|\(space.id)")
    }

    private func color(_ tone: SpaceRules.Tone) -> Color {
        switch tone { case .muted: Theme.muted; case .working: Theme.brand; case .needsYou: Theme.warn }
    }
}

/// One Space: its chat with the lead helper and what needs the person, side by side. A Space the workspace did not list
/// (an older one, finished meanwhile) shows only its open questions.
struct SpaceView: View {
    let workspaceId: String
    let spaceId: String
    @Environment(AppModel.self) private var model

    var body: some View {
        if let space = model.space(spaceId, workspace: workspaceId), let chat = space.chat {
            ConversationView(id: .topic(workspace: workspaceId, ticket: chat), space: space)
        } else {
            SpaceQuestionsView(workspaceId: workspaceId, spaceId: spaceId)
        }
    }
}

/// Goal, counts and the switch between the two parts, under the Space's name.
struct SpaceHead: View {
    let space: WorkspaceSpace
    let waiting: Int
    @Binding var part: SpacePart

    var body: some View {
        let facts = SpaceRules.facts(space).joined(separator: " · ")
        VStack(alignment: .leading, spacing: 10) {
            if space.goal != nil || !facts.isEmpty {
                VStack(alignment: .leading, spacing: 2) {
                    if let goal = space.goal { Text(goal).themeFont(15, .medium).foregroundStyle(Theme.text).lineLimit(2) }
                    if !facts.isEmpty { Text(facts).themeFont(13).foregroundStyle(Theme.muted) }
                }.padding(.horizontal, 4).accessibilityElement(children: .combine).accessibilityIdentifier("space-goal")
            }
            HStack(spacing: 2) {
                button("Chat", .chat, id: "space-part-chat")
                button(NeedsYouRules.title, .needs, id: "space-part-needs")
            }.padding(2).background(Theme.surface2, in: RoundedRectangle(cornerRadius: Theme.Radius.m, style: .continuous))
        }
        .padding(.horizontal, 12).padding(.vertical, 8).frame(maxWidth: .infinity, alignment: .leading)
        .background(Theme.bg).overlay(alignment: .bottom) { Rectangle().fill(Theme.border).frame(height: 1) }
        .accessibilityElement(children: .contain)
    }

    private func button(_ words: String, _ value: SpacePart, id: String) -> some View {
        Button { part = value } label: {
            HStack(spacing: 6) {
                Text(words).themeFont(15, .semibold)
                if value == .needs { ShellBadge(count: waiting) }
            }.frame(maxWidth: .infinity, minHeight: 44)
                .background(part == value ? Theme.surface3 : .clear, in: RoundedRectangle(cornerRadius: Theme.Radius.m - 2, style: .continuous))
                .contentShape(Rectangle())
        }.buttonStyle(PressStyle()).foregroundStyle(Theme.text)
            .accessibilityElement(children: .ignore)
            .accessibilityLabel(value == .needs && waiting > 0 ? "\(words), \(waiting)" : words)
            .accessibilityAddTraits(part == value ? [.isButton, .isSelected] : .isButton)
            .accessibilityIdentifier(id)
    }
}

/// The Needs you part: the cards of the Needs you list, only this Space's.
struct SpaceNeeds: View {
    let workspaceId: String
    let spaceId: String
    /// "Write your own": the answer goes into the message box of the Chat part.
    let onWriteOwn: (ReplyPreview) -> Void
    @Environment(AppModel.self) private var model
    @Environment(\.openURL) private var openURL
    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    @State private var viewing: ArtifactItem?
    @State private var opened: Opened?
    private struct Opened: Identifiable, Hashable { let ticket: String; var id: String { ticket } }

    var body: some View {
        let holds = model.spaceHolds(spaceId, workspace: workspaceId)
        ScrollView {
            VStack(alignment: .leading, spacing: 12) {
                if holds.isEmpty {
                    Text(SpaceRules.nothingHere).themeFont(17).foregroundStyle(Theme.muted)
                        .frame(maxWidth: .infinity).padding(.vertical, 40).accessibilityIdentifier("space-needs-empty")
                }
                ForEach(holds) { hold in
                    HoldCard(hold: hold, inSpace: true, onOpen: { opened = hold.conversation.ticket.map { Opened(ticket: $0) } },
                             onWriteOwn: onWriteOwn, onOpenArtifact: { openArtifact($0, in: hold.conversation) })
                        .transition(.opacity)
                }
            }.padding(16).animation(reduceMotion ? nil : .easeOut(duration: 0.25), value: holds.map(\.id))
        }
        .refreshable { await model.refresh() }
        .fullScreenCover(item: $viewing) { ArtifactViewer(item: $0) }
        .navigationDestination(item: $opened) { TicketChatView(workspaceId: workspaceId, ticketId: $0.ticket).toolbar(.visible, for: .navigationBar) }
    }

    private func openArtifact(_ id: String, in chat: ConversationID) {
        guard let item = model.artifact(id, in: chat) else { return }
        if item.kind == ArtifactItem.Kind.link { if let url = item.safeLinkURL { openURL(url) } } else { viewing = item }
    }
}

/// The chat of a Space before the first message.
struct SpaceNothingSaid: View {
    var body: some View {
        VStack(spacing: 8) {
            Text("Nothing said yet").themeFont(20, .semibold)
            Text("Tell the lead helper what you need. It keeps this one chat for the whole Space.")
                .themeFont(15).foregroundStyle(Theme.muted)
        }.multilineTextAlignment(.center).frame(maxWidth: .infinity).padding(.horizontal, 24).padding(.vertical, 48)
            .accessibilityElement(children: .combine).accessibilityIdentifier("space-nothing-said")
    }
}
