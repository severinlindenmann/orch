import SwiftUI

/// Another workspace's request, or the answer to one that waits for Send (`body.request_card`, relay-api.md "Questions",
/// ORCH-6261): each choice is a tile that says what it does, nothing preselected. "Always start theirs" is a small button.
/// A workspace or an app without it shows the plain buttons.
struct WorkspaceRequestCard: Codable, Sendable, Equatable {
    let title: String
    var said: String? = nil
    /// Set when `said` is not the whole message: where the rest is.
    var more: String? = nil
    /// option -> what picking it does
    let notes: [String: String]

    /// The answer card: own words ask for a change. The request card has its own "Answer only" instead.
    var isAnswer: Bool { notes["Send"] != nil }
    static let quiet = "Always start theirs"
    /// "Change": the edited answer goes out as it stands in the field, after this mark (relayask.py SEND_EDITED).
    static let edited = "Send this:\n"

    /// The drafted answer in a card's text: what stands after its first line.
    static func draft(in text: String) -> String {
        text.range(of: "\n\n").map { String(text[$0.upperBound...]) } ?? ""
    }
    /// What own words on a card send: an answer card's words are the changed answer, any other card's stay as typed.
    static func ownWords(_ words: String, card: WorkspaceRequestCard?) -> String {
        card?.isAnswer == true ? edited + words : words
    }

    init(title: String, said: String? = nil, more: String? = nil, notes: [String: String]) {
        self.title = title; self.said = said; self.more = more; self.notes = notes
    }

    /// From a feed request's raw body (message standard §12); nil when it is not this kind of card.
    init?(_ raw: JSONValue?) {
        guard let raw, let title = raw["title"]?.string, let notes = raw["notes"]?.object else { return nil }
        self.init(title: title, said: raw["said"]?.string, more: raw["more"]?.string, notes: notes.compactMapValues(\.string))
    }
}

struct WorkspaceRequestTiles: View {
    /// The answer as the workspace takes it, and its word.
    let options: [(id: String, label: String)]
    let card: WorkspaceRequestCard
    var disabled = false
    let pick: (String) -> Void

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            ForEach(options.filter { $0.label != WorkspaceRequestCard.quiet }, id: \.id) { option in
                Button { pick(option.id) } label: {
                    HStack(alignment: .center, spacing: 8) {
                        VStack(alignment: .leading, spacing: 4) {
                            Text(verbatim: option.label).themeFont(17, .semibold).foregroundStyle(Theme.text)
                            if let note = card.notes[option.label] {
                                Text(verbatim: note).themeFont(13).foregroundStyle(Theme.muted)
                            }
                        }.multilineTextAlignment(.leading).fixedSize(horizontal: false, vertical: true)
                        Spacer(minLength: 0)
                        Image(systemName: "chevron.right").foregroundStyle(Theme.muted).accessibilityHidden(true)
                    }.padding(12).frame(maxWidth: .infinity, minHeight: 44, alignment: .leading)
                        .background(Theme.surface3, in: RoundedRectangle(cornerRadius: Theme.Radius.m, style: .continuous))
                        .overlay(RoundedRectangle(cornerRadius: Theme.Radius.m, style: .continuous).stroke(Theme.border))
                        .contentShape(Rectangle())
                }.buttonStyle(PressStyle()).disabled(disabled).accessibilityIdentifier("request-tile-\(option.label)")
            }
            ForEach(options.filter { $0.label == WorkspaceRequestCard.quiet }, id: \.id) { option in
                Button { pick(option.id) } label: {
                    Text(verbatim: option.label).themeFont(15).foregroundStyle(Theme.brand)
                        .frame(minHeight: 44).contentShape(Rectangle())
                }.buttonStyle(.plain).disabled(disabled).accessibilityIdentifier("request-tile-\(option.label)")
                    .accessibilityHint(card.notes[option.label] ?? "")
            }
        }
    }
}
