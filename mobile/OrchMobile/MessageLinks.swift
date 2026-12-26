import Foundation
import SwiftUI

/// Where a tap in a message leads (ORCH-5778). The rules are here so a bubble, a question card and the reader behind
/// Details do the same.
enum MessageLinks {
    /// What the app opens itself for a tapped address: a file of the ticket (its attachment id) or a shared page that came
    /// with its key (the address). nil: any other web page, it opens over the app (`InAppLink`).
    static func viewerId(_ url: URL) -> String? {
        ArtifactMentions.attachmentId(from: url) ?? (PublishLink(url) != nil ? url.absoluteString : nil)
    }

    /// The viewer's item for a shared page written in a text (`id` is its address, see `viewerId`).
    static func sharedPage(_ id: String) -> ArtifactItem? {
        guard let url = SafeLink.url(id), PublishLink(url) != nil else { return nil }
        return ArtifactItem(id: id, title: "Preview", kind: .html, url: url)
    }

    /// The ticket a key in a message names, when this phone has it: only of the same workspace. `old`: the finished ones
    /// it keeps only a line of (ORCH-5789); they open too, and their page is fetched then.
    static func ticket(key: String, workspace: String, in tickets: [Ticket], old: [String: OldTicket] = [:]) -> String? {
        tickets.first { $0.workspace == workspace && $0.key == key && $0.ticket != nil }?.ticket
            ?? old.first { $0.value.key == key && $0.key.hasPrefix(workspace + "|") }.map { String($0.key.dropFirst(workspace.count + 1)) }
    }

    /// The address of a pull request: from the text, else from the links of the ticket the message belongs to.
    static func pullRequest(_ n: Int, in text: String, attachments: [TicketSnapshot.Attachment]) -> URL? {
        if let url = MessageChips.pullRequestURL(n, in: text) { return url }
        return attachments.lazy.compactMap(\.url).compactMap { MessageChips.pullRequestURL(n, in: $0) }.first
    }

    /// An address that was cut ("…" at its end or right after it): it opens nowhere, so it is no link.
    static func isCut(_ url: URL, words: String, next: Character?, showsAddress: Bool) -> Bool {
        url.absoluteString.uppercased().hasSuffix("%E2%80%A6") || (showsAddress && (words.hasSuffix("…") || next == "…"))
    }

    /// The short first line of a cut text without the address the cut went through (the whole one is under Details).
    static func wholeAddresses(_ cut: String) -> String {
        guard let address = cut.range(of: #"[ (<\["']*https?://\S*$"#, options: [.regularExpression, .caseInsensitive]) else { return cut }
        return address.lowerBound == cut.startIndex ? "link" : String(cut[..<address.lowerBound])
    }
}

/// Ticket keys and pull request numbers under a message or a question (message standard §9). A key opens its ticket when
/// this phone has it; a pull request opens when its address is known. The others only say what they are.
struct MessageChipRow: View {
    @Environment(AppModel.self) private var model
    @Environment(\.openRoute) private var openRoute
    let text: String
    let workspace: String
    var attachments: [TicketSnapshot.Attachment] = []

    var body: some View {
        HStack(spacing: 6) {
            ForEach(MessageChips.find(text), id: \.self) { chip in
                switch chip {
                case .ticket(let key):
                    if let ticket = MessageLinks.ticket(key: key, workspace: workspace, in: model.tickets, old: model.v2.old ?? [:]) {
                        Button {
                            let route = ChatRoute.ticket(workspace: workspace, ticket: ticket)
                            if let openRoute { openRoute(route) } else { model.path.append(route) }
                        } label: {
                            label(key, symbol: "number", tint: Theme.brand).frame(minHeight: 44).contentShape(Rectangle())
                        }.buttonStyle(PressStyle()).accessibilityLabel("Open \(key)").accessibilityIdentifier("chip-\(key)")
                    } else {
                        label(key, symbol: "number").accessibilityIdentifier("chip-\(key)")
                    }
                case .opensDirectly:
                    label("Opens without sign-in", symbol: "key.fill", tint: Theme.brand).accessibilityIdentifier("chip-opens-directly")
                        .accessibilityHint("Only your own phones get the whole link")
                case .pullRequest(let n):
                    if let url = MessageLinks.pullRequest(n, in: text, attachments: attachments) {
                        Link(destination: url) {
                            label("PR \(n)", symbol: "arrow.triangle.branch", tint: Theme.brand).frame(minHeight: 44).contentShape(Rectangle())
                        }.accessibilityIdentifier("chip-pr-\(n)")
                    } else {
                        label("PR \(n)", symbol: "arrow.triangle.branch").accessibilityIdentifier("chip-pr-\(n)")
                    }
                }
            }
        }
    }

    private func label(_ text: String, symbol: String, tint: Color = Theme.muted) -> some View {
        Label(text, systemImage: symbol).labelStyle(.titleAndIcon).themeFont(12, .semibold).foregroundStyle(tint)
            .padding(.horizontal, 8).padding(.vertical, 4).background(Theme.surface3, in: Capsule())
    }
}
