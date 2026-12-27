import SwiftUI

/// Puts a chat screen on top of one tab's stack. Equal when it is the same tab: a new closure of the same stack never
/// redraws the messages that read it (ORCH-4238). A sheet over the tab has its own stack and must say so: SwiftUI keeps
/// the outer value where an equal one is set inside, and a link in the sheet then opened unseen under it (ORCH-6217).
struct OpenRoute: Equatable, Sendable {
    let tab: MainTab
    var inSheet = false
    let push: @MainActor @Sendable (ChatRoute) -> Void
    /// Puts the screen in the place of the one the person is on: Back returns to where the walk began (ORCH-6361).
    var swap: (@MainActor @Sendable (ChatRoute) -> Void)? = nil
    @MainActor func callAsFunction(_ route: ChatRoute) { push(route) }
    static func == (a: OpenRoute, b: OpenRoute) -> Bool { a.tab == b.tab && a.inSheet == b.inSheet }
}

extension EnvironmentValues {
    /// Opens a chat screen on top of the one the person is on (ORCH-6217): a link to another ticket stays in its own tab,
    /// and Back returns to where it was tapped. Set by the stack; nil outside of one (then the Workspaces stack opens it).
    @Entry var openRoute: OpenRoute?
}

extension View {
    /// The screens a `ChatRoute` opens: the same in the stacks of Workspaces, Tickets and Needs you. `path`: that stack's.
    func chatDestinations(_ path: Binding<[ChatRoute]>, tab: MainTab) -> some View {
        navigationDestination(for: ChatRoute.self) { route in
            Group {
                switch route {
                case .workspace(let id): WorkspaceView(workspaceId: id)
                case .general(let id): ChatRoomView(workspaceId: id)
                case .generalDay(let ws, let day): ConversationView(id: .general(workspace: ws), historyDay: day)
                case .ticket(let ws, let ticket): TicketChatView(workspaceId: ws, ticketId: ticket)
                case .starting(let ws, let id): ConversationView(id: .starting(workspace: ws, id: id))
                case .info(let ws, let ticket):
                    ConversationInfoView(conversation: ticket.map { .topic(workspace: ws, ticket: $0) } ?? .general(workspace: ws))
                case .files(let ws, let ticket): ConversationInfoView(conversation: .topic(workspace: ws, ticket: ticket), mediaOnly: true, all: true)
                case .group(let host, let id): GroupRoomView(key: GroupKey(host: host, id: id))
                case .groupHistory: GroupHistoryView()
                case .newChat: NewTopicScreen(workspaceId: nil)
                case .newTopic(let ws): NewTopicScreen(workspaceId: ws)
                case .space(let ws, let id): SpaceView(workspaceId: ws, spaceId: id)
                }
            }.id(route)   // the next one in the place of this one starts fresh (ORCH-6361)
            .toolbar({ if case .group = route { return Visibility.hidden }; return Visibility.visible }(), for: .navigationBar)
            .environment(\.openRoute, OpenRoute(tab: tab, push: { path.wrappedValue.append($0) },
                                                    swap: { path.wrappedValue = Array(path.wrappedValue.dropLast()) + [$0] }))
            .toolbar(.hidden, for: .tabBar)  // ORCH-3542: inside a chat the composer has the whole bottom
        }
    }
}
