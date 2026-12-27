import SwiftUI

/// ORCH-4413 (Space Review 2, build plan of ORCH-4410): the open questions of a Space's tickets show on the workspace
/// screen as ONE row per Space ("World Trip 2027", "3 waiting") that opens the Space's questions; each opens its card in
/// its ticket chat. A question carries its Space in `body.space` (relay-api.md "Questions"). Since ORCH-4228 only for a
/// Space the workspace did not list (an older one, or one just made): a listed Space has its own screen (SpaceViews.swift).
enum SpaceQuestionRules {
    struct Row: Equatable, Identifiable {
        let space: SpaceRef
        /// Oldest first, one per question (deduplicated).
        let questions: [Question]
        var id: String { space.id }
    }

    static let nameMax = 80

    /// A Space the phone can show: an id like the workspace makes them (`s_` + 6 to 16 of a-z0-9) and a name of one line.
    static func usable(_ s: SpaceRef) -> SpaceRef? {
        let id = s.id, name = s.name.trimmingCharacters(in: .whitespacesAndNewlines)
        guard id.hasPrefix("s_"), (8...18).contains(id.count),
              id.dropFirst(2).allSatisfy({ ("a"..."z").contains($0) || ("0"..."9").contains($0) }),
              !name.isEmpty, name.count <= nameMax,
              !name.unicodeScalars.contains(where: { CharacterSet.controlCharacters.contains($0) || CharacterSet.newlines.contains($0) })
        else { return nil }
        return SpaceRef(id: id, name: name)
    }

    /// The open questions of this workspace that belong to a Space, one row per Space: the Space waiting longest first.
    /// A group room question and a review or make-ticket question never fold in (they have their own places).
    static func rows(_ questions: [Question], answers: [String: String], workspace: String) -> [Row] {
        let open = ChatsRowRules.openQuestions(questions.filter { $0.message.body.groupRef == nil }, answers: answers, workspace: workspace)
            .filter { $0.message.body.space != nil && $0.message.ticket != nil }
            .deduplicated()
            .sorted { $0.message.createdAt < $1.message.createdAt }
        var order: [String] = [], by: [String: [Question]] = [:]
        for q in open {
            guard let sid = q.message.body.space?.id else { continue }
            if by[sid] == nil { order.append(sid) }
            by[sid, default: []].append(q)
        }
        return order.compactMap { sid in
            guard let qs = by[sid], let newest = qs.last?.message.body.space else { return nil }
            return Row(space: newest, questions: qs)   // a renamed Space shows its newest name
        }
    }

    /// The questions of one Space (the Space screen), oldest first.
    static func questions(_ questions: [Question], answers: [String: String], workspace: String, space: String) -> [Question] {
        rows(questions, answers: answers, workspace: workspace).first { $0.space.id == space }?.questions ?? []
    }

    /// The row's status line, the words the dashboard's In Spaces block uses: "3 waiting".
    static func waiting(_ count: Int) -> String { "\(count) waiting" }
    /// VoiceOver: "World Trip 2027, 3 questions wait for you".
    static func spoken(_ row: Row) -> String {
        let n = row.questions.count
        return "\(row.space.name), " + (n == 1 ? "1 question waits for you" : "\(n) questions wait for you")
    }
}

/// The one row of a Space on the workspace screen.
struct SpaceQuestionsRow: View {
    let workspaceId: String
    let row: SpaceQuestionRules.Row

    var body: some View {
        NavigationLink(value: ChatRoute.space(workspace: workspaceId, id: row.space.id)) {
            ChatRowLabel(badgeName: row.space.name, title: row.space.name,
                         status: WorkspaceChatsRules.Status(key: nil, words: SpaceQuestionRules.waiting(row.questions.count), tone: .needsYou),
                         preview: row.questions.first?.message.body.text ?? "", at: row.questions.first?.message.createdAt, unread: 0)
        }.buttonStyle(PressStyle()).foregroundStyle(Theme.text).navigationLinkIndicatorVisibility(.hidden)
            .accessibilityElement(children: .combine).accessibilityLabel(SpaceQuestionRules.spoken(row))
            .accessibilityIdentifier("space-\(workspaceId)|\(row.space.id)")
    }
}

/// The open questions of one Space: one row per question, oldest first; a tap opens its card in its ticket chat.
struct SpaceQuestionsView: View {
    let workspaceId: String
    let spaceId: String
    @Environment(AppModel.self) private var model

    var body: some View {
        let rows = SpaceQuestionRules.rows(model.questions, answers: model.answers, workspace: workspaceId)
        let row = rows.first { $0.space.id == spaceId }
        List {
            if let row {
                ForEach(row.questions) { q in questionRow(q) }
            } else {
                Text("No questions wait here now.").themeFont(15).foregroundStyle(Theme.muted)
                    .accessibilityIdentifier("space-empty")
            }
        }.listStyle(.plain).scrollContentBackground(.hidden)
            .listRowBackground(Theme.bg).listRowSeparatorTint(Theme.border)
            .background(Theme.bg.ignoresSafeArea())
            .navigationTitle(row?.space.name ?? "Space").navigationBarTitleDisplayMode(.inline)   // as WorkspaceView
            .refreshable { await model.refresh() }
    }

    @ViewBuilder private func questionRow(_ q: Question) -> some View {
        if let ticket = q.message.ticket {
            let title = (q.message.body.title ?? "").isEmpty ? "Question" : (q.message.body.title ?? "")
            NavigationLink(value: ChatRoute.ticket(workspace: workspaceId, ticket: ticket)) {
                ChatRowLabel(badgeName: title, title: title,
                             status: WorkspaceChatsRules.Status(key: q.message.key, words: TopicStatus.waitingOnYou.chip, tone: .needsYou),
                             preview: q.message.body.text, at: q.message.createdAt, unread: 0)
            }.buttonStyle(PressStyle()).foregroundStyle(Theme.text).navigationLinkIndicatorVisibility(.hidden)
                .listRowInsets(EdgeInsets(top: 10, leading: 16, bottom: 10, trailing: 16))
                .accessibilityIdentifier("space-question-\(q.id)")
        }
    }
}
