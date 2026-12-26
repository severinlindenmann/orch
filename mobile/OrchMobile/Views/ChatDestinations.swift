import SwiftUI

extension EnvironmentValues {
    /// Opens a chat screen on top of the one the person is on (ORCH-6217): a link to another ticket stays in its own tab,
    /// and Back returns to where it was tapped. Set by the stack; nil outside of one (then the Workspaces stack opens it).
    @Entry var openRoute: (@MainActor (ChatRoute) -> Void)?
}

extension View {
    /// The screens a `ChatRoute` opens: the same in the stacks of Workspaces, Tickets and Needs you. `path`: that stack's.
    func chatDestinations(_ path: Binding<[ChatRoute]>) -> some View {
        navigationDestination(for: ChatRoute.self) { route in
            Group {
                switch route {
                case .workspace(let id): WorkspaceView(workspaceId: id)
                case .general(let id): ChatRoomView(workspaceId: id)
                case .ticket(let ws, let ticket): TicketChatView(workspaceId: ws, ticketId: ticket)
                case .starting(let ws, let id): ConversationView(id: .starting(workspace: ws, id: id))
                case .info(let ws, let ticket):
                    ConversationInfoView(conversation: ticket.map { .topic(workspace: ws, ticket: $0) } ?? .general(workspace: ws))
                case .group(let host, let id): GroupRoomView(key: GroupKey(host: host, id: id))
                case .groupHistory: GroupHistoryView()
                case .newChat: NewTopicScreen(workspaceId: nil)
                case .newTopic(let ws): NewTopicScreen(workspaceId: ws)
                case .space(let ws, let id): SpaceView(workspaceId: ws, spaceId: id)
                }
            }.toolbar({ if case .group = route { return Visibility.hidden }; return Visibility.visible }(), for: .navigationBar)
            .environment(\.openRoute) { path.wrappedValue.append($0) }
            .toolbar(.hidden, for: .tabBar)  // ORCH-3542: inside a chat the composer has the whole bottom
        }
    }
}
