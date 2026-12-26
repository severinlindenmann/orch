import Foundation

extension AppModel {
    /// The file or page behind a tap in a chat or on its card: `id` is a blob id, or the id of a topic attachment or
    /// question preview.
    func artifact(_ id: String, in chat: ConversationID) -> ArtifactItem? {
        let items = conversationItems(chat)
        let ticket = tickets.first { $0.workspace == chat.workspace && $0.ticket == chat.ticket && chat.ticket != nil }
        var found: ArtifactItem? = nil
        if let a = items.flatMap({ $0.attachments }).first(where: { $0.blobId == id }) { found = ArtifactItem(a, in: chat) }
        if found == nil, let a = items.flatMap({ $0.artifacts }).first(where: { $0.id == id || $0.blobId == id || $0.artifactId == id }) {
            found = ArtifactItem(a, in: chat)
        }
        if found == nil, let a = ticket?.view?.attachments.first(where: { $0.id == id || $0.blobId == id || $0.artifactId == id }) {
            found = ArtifactItem(a, in: chat)
        }
        if found == nil, let f = ticket?.view?.away.first(where: { $0.id == id && $0.canFetch }) { found = ArtifactItem(f, in: chat) }
        if found == nil, let a = tickets.compactMap({ $0.view?.attachments.first { $0.id == id } }).first {
            found = ArtifactItem(a, in: chat)
        }
        // ORCH-2540: a result message may carry a shared file link without its key; the ticket's snapshot to this phone has it.
        if var keyless = found, let u = keyless.url, PublishLink(u) == nil,
           let keyed = ticket?.view?.attachments.compactMap(\.url)
               .first(where: { TicketSnapshot.address($0) == TicketSnapshot.address(u.absoluteString) }).flatMap(URL.init(string:)),
           PublishLink(keyed) != nil {
            keyless.url = keyed; found = keyless
        }
        return found ?? MessageLinks.sharedPage(id)
    }
}
