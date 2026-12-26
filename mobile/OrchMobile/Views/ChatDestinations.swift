import SwiftUI

extension View {
    /// The screens a `ChatRoute` opens: the same in the Workspaces stack and in the Needs you stack.
    func chatDestinations() -> some View {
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
                case .space(let ws, let id): SpaceQuestionsView(workspaceId: ws, spaceId: id)
                }
            }.toolbar({ if case .group = route { return Visibility.hidden }; return Visibility.visible }(), for: .navigationBar)
            .toolbar(.hidden, for: .tabBar)  // ORCH-3542: inside a chat the composer has the whole bottom
        }
    }
}
