import SwiftUI

/// A tappable "RIG-4 started ›" line under General: the workspace acked a message with a new ticket.
struct StartedChip: Identifiable, Equatable {
    let id: String          // the ack's message id: one chip per ack
    let at: String
    let workspace: String
    let ticket: String
    let label: String
}

/// Pure rules of the conversation screen (unit-tested).
enum ConversationRules {
    /// The one chat with the workspace's helper that is not about a ticket (docs/wording.md, ORCH-6216).
    static let generalName = "General chat"
    /// General: the newest own text says its state in a word; those above it keep the ticks.
    static func markingNewestOwn(_ items: [ConvItem]) -> [ConvItem] {
        guard let i = items.lastIndex(where: { $0.side == .me }) else { return items }
        var out = items
        out[i].receiptWord = true
        return out
    }
    /// General: may the top of the chat ask the relay for more? Not once the archive starts below what is loaded, unless
    /// messages are missing in between.
    static func generalLoadsOlder(hasOlder: Bool, failed: Bool, moreHere: Bool, archived: Int, hole: Bool) -> Bool {
        hasOlder && !failed && !moreHere && (archived == 0 || hole)
    }

    /// An empty chat says nothing while its earlier messages are on their way. In General that is only as long as its top
    /// row loads them: where its archive starts, the rest is behind "Older messages" and the chat says so.
    static func emptyWaits(general: Bool, loadsOlder: Bool, hasOlder: Bool, failed: Bool) -> Bool {
        general ? loadsOlder : hasOlder && !failed
    }

    /// How far the end of the messages is below the lower edge of the list (0 = the end is on screen).
    static func distanceToEnd(contentHeight: CGFloat, offset: CGFloat, containerHeight: CGFloat) -> CGFloat {
        contentHeight - offset - containerHeight
    }
    static func distanceToEnd(_ g: ScrollGeometry) -> CGFloat {
        distanceToEnd(contentHeight: g.contentSize.height, offset: g.contentOffset.y, containerHeight: g.containerSize.height)
    }
    /// ORCH-3999 (owner 11 Dec): an empty band between the last message and the message box. The list rests past its
    /// end (the keyboard went, the line above the box went, a row took a smaller height) and nothing scrolled it back.
    /// True when more than 24 pt of nothing shows below the end of a list that is longer than its window.
    static func blankBelowEnd(contentHeight: CGFloat, offset: CGFloat, containerHeight: CGFloat, bottomInset: CGFloat) -> Bool {
        contentHeight > containerHeight && distanceToEnd(contentHeight: contentHeight, offset: offset, containerHeight: containerHeight) + bottomInset < -24
    }
    static func blankBelowEnd(_ g: ScrollGeometry) -> Bool {
        blankBelowEnd(contentHeight: g.contentSize.height, offset: g.contentOffset.y, containerHeight: g.containerSize.height, bottomInset: g.contentInsets.bottom)
    }
    /// The list has reached its end: the jump row goes and what is shown counts as read.
    static func reachedEnd(_ distance: CGFloat) -> Bool { distance <= 24 }
    /// The person has scrolled away from the end. The gap to `reachedEnd` is wider than the jump row is high (56 pt):
    /// the row takes its height from the list when it shows, and that alone must never count as reaching or leaving
    /// the end (ORCH-2672).
    static func leftEnd(_ distance: CGFloat) -> Bool { distance > 96 }
    /// The distance as far as `reachedEnd` and `leftEnd` need it: one value for everything far away, so a scroll through
    /// old messages reports nothing.
    static func nearEnd(_ distance: CGFloat) -> CGFloat { min(distance.rounded(), 97) }

    /// ORCH-4335 (owner 16 Dec): a chat of up to this many rows is laid out whole (VStack), not lazily. A lazy stack
    /// places rows it has not measured yet by an estimate; with the list held at its bottom, a row that changes height
    /// (a review card after Accept: buttons, Undo, Sending, Answered) left a big empty band between or below messages,
    /// and the rows snapped into place on the next scroll. Only a very long chat stays lazy, for memory.
    static let wholeListRows = 150
    static func laysOutLazily(rows: Int) -> Bool { rows > wholeListRows }

    /// How the list follows a new last message. At the end it only jumps, never glides: the list already holds its end
    /// (`defaultScrollAnchor(.bottom)`), and an animated scroll there could chase the end without stopping while the
    /// lazy rows took their real heights, so the app never went idle (ORCH-3544: the person's Add text under the Add
    /// sheet, ci run 48232305784). Away from the end only the person's own message glides down to the end.
    enum FollowEnd: Equatable { case jump, glide }
    static func followEnd(atBottom: Bool, lastIsMine: Bool) -> FollowEnd? {
        if atBottom { return .jump }
        return lastIsMine ? .glide : nil
    }

    static func showsWriteOwn(_ q: Question) -> Bool {
        !q.isMakeTicket && !q.isAllow && !q.message.body.options.isEmpty
            && q.message.body.requestCard?.isAnswer != false   // ORCH-6261: "Answer only" is its own tile
    }

    /// The General "<ws> is working…" line ends this long after the last working, even with no new message.
    static let generalWorkingTimeout: TimeInterval = 600   // 10 min, the group-chat contract (#294 §1)

    /// General shows "<ws> is working…" while the last item is this phone's text and a helper has it ("working"; the
    /// computer's own "Got it" comes before any helper runs and does not count, ORCH-6216), for at most `timeout` after that. A later workspace text ends it (it becomes the last item). General carries no result, failure or
    /// stopped update and no ticket_view (contracts/relay-api.md: only ack and working), so no run-end signal can reach it; the
    /// timeout is what ends a run that stopped without answering.
    static func generalWorking(_ items: [ConvItem], now: Date, timeout: TimeInterval = generalWorkingTimeout) -> Bool {
        guard let last = items.last, last.side == .me, last.receipt == .started else { return false }
        guard let since = last.workingSince.flatMap(date) else { return true }
        return now.timeIntervalSince(since) < timeout
    }

    /// General: a "Working" receipt ends (it stays "Read") once the workspace answered after it, or `timeout` after the last
    /// working — the same rule and constant as `generalWorking`, so the label and the line always agree.
    static func endingGeneralReceipts(_ items: [ConvItem], now: Date, timeout: TimeInterval = generalWorkingTimeout) -> [ConvItem] {
        guard items.contains(where: { $0.receipt == .started }) else { return items }
        let lastReply = items.lastIndex { $0.side == .them } ?? -1
        return items.enumerated().map { i, item in
            guard item.side == .me, item.receipt == .started else { return item }
            let timedOut = item.workingSince.flatMap(date).map { now.timeIntervalSince($0) >= timeout } ?? false
            guard i < lastReply || timedOut else { return item }
            var ended = item
            ended.receipt = .read
            return ended
        }
    }

    static func date(_ iso: String) -> Date? {
        let s = String(iso.prefix(while: { $0 != "~" }))
        return SharedISO.iso.date(from: s) ?? SharedISO.isoFraction.date(from: s)
    }

    /// An open question is stale once the workspace has moved on: a later result/failure/stopped line exists.
    static func isStale(index: Int, in items: [ConvItem]) -> Bool {
        let q = items[index]
        guard q.kind == .question, q.answer == nil else { return false }
        return items.dropFirst(index + 1).contains { $0.side == .them && $0.kind == .message && $0.label != nil }
    }

    /// Checklist progress in plain words: "1 step", "2 of 5 steps done". The status has its own line.
    static func summaryText(done: Int, total: Int, status: String, separator: String = " · ", wontDo: Int = 0) -> String {
        guard total > 0 else { return "" }
        if wontDo > 0 { return "\(done) of \(total) steps done, \(wontDo) won't do" }
        if total == 1 { return done >= 1 ? "1 step\(separator)done" : "1 step" }
        return "\(done) of \(total) steps done"
    }

    /// A ticket's title may take two lines in its chat (ORCH-6362); General, a new ticket and a Space keep one.
    static func titleLines(ticket: Bool, _ accessibilitySize: Bool) -> Int { ticket ? 2 : ChatsRowRules.titleLines(accessibilitySize) }

    /// The steps row whenever the topic has steps (a single step shows as "1 step", it still opens the sheet).
    static func showsStepsRow(total: Int, wontDo: Int) -> Bool { total >= 1 || wontDo > 0 }  // one step still opens the steps sheet (second opinion on P23)

    /// Open questions still waiting for an answer (not stale, not a make-topic card), feed requests too.
    static func openQuestionIds(in items: [ConvItem]) -> [String] {
        items.indices.filter { isOpenQuestion(index: $0, in: items) }.map { items[$0].id }
    }

    /// "3 questions" banner above the messages: only with two or more open questions (one card says it by itself).
    static func questionsBanner(in items: [ConvItem]) -> String? {
        let n = openQuestionIds(in: items).count
        return n >= 2 ? "\(n) questions" : nil
    }

    /// The header shows the topic status unless a card below already says it (an open question, the review bar), or the
    /// person has just answered and the workspace has not sent the ticket's next page yet (`answered`).
    static func headerStatus(_ status: TopicStatus, openQuestions: Int, reviewBar: Bool, answered: Bool = false) -> TopicStatus? {
        if (status == .waitingOnYou && openQuestions > 0) || ([.waitingOnYou, .waiting].contains(status) && answered) { return nil }
        if status == .review && reviewBar { return nil }
        return status
    }

    /// The day separator of General once earlier days exist: "Today · fresh start".
    static func freshStartLabel(_ day: String) -> String { "\(day) · fresh start" }

    static func summaryRepeatsResult(_ summary: String, in items: [ConvItem]) -> Bool {
        func normalized(_ text: String) -> String {
            text.split(whereSeparator: { $0.isWhitespace }).joined(separator: " ")
        }
        let summary = normalized(summary)
        guard !summary.isEmpty else { return false }
        return items.contains { item in
            // ORCH-4159 (e2e r12 #10): the workspace's own "Ready for your review: <title>\n<summary>" text is the
            // result too; the summary above it then showed the same words twice.
            let readyText = item.side == .them && item.text.lowercased().hasPrefix("ready for your review")
            guard item.label == "Result" || readyText else { return false }
            let text = normalized(readyText ? ConversationRules.withoutReviewHeadline(item.text) : item.text)
            return !text.isEmpty && (text.contains(summary) || summary.contains(text))
        }
    }

    /// General only: acks (a workspace text with `reply_to`) naming a ticket for a General text of this phone.
    static func startedChips(messages: [PhoneMessage], workspace: String, key: (String) -> String?) -> [StartedChip] {
        // The few acks that name a ticket first, then only the texts they answer: a chat can hold thousands of messages.
        let acks = messages.filter { !$0.fromPhone && $0.message.ticket != nil && $0.message.replyTo != nil && $0.workspaceId == workspace && $0.message.body.update?.kind == "ack" }
        guard !acks.isEmpty else { return [] }
        let named = Set(acks.compactMap(\.message.replyTo))
        let generalAt = Dictionary(messages.filter { $0.fromPhone && named.contains($0.id) && $0.workspaceId == workspace && $0.message.body.general == true }
            .map { ($0.id, $0.message.createdAt) }, uniquingKeysWith: { a, _ in a })
        var seen = Set<String>(), out: [StartedChip] = []
        for pm in acks.sorted(by: { $0.message.createdAt < $1.message.createdAt }) {
            guard let t = pm.message.ticket, let r = pm.message.replyTo, let at = generalAt[r], seen.insert(pm.id).inserted else { continue }
            // After the message it answers (clocks of phone and workspace may differ): never above it.
            out.append(StartedChip(id: pm.id, at: max(pm.message.createdAt, at), workspace: workspace, ticket: t, label: "Ticket started"))
        }
        return out
    }
}

private enum ConversationFormat {
    nonisolated(unsafe) static let day: DateFormatter = { let f = DateFormatter(); f.dateFormat = "EEE d MMM"; return f }()
    nonisolated(unsafe) static let iso = ISO8601DateFormatter()
    nonisolated(unsafe) static let isoFraction: ISO8601DateFormatter = { let f = ISO8601DateFormatter(); f.formatOptions.insert(.withFractionalSeconds); return f }()
}

struct ChatRoomView: View {
    let workspaceId: String
    var body: some View { ConversationView(id: .general(workspace: workspaceId)) }
}

struct TicketChatView: View {
    let workspaceId: String
    let ticketId: String
    @Environment(AppModel.self) private var model
    var body: some View {
        // A Space's chat opens in its Space, however the person got here (search, a link).
        if let space = model.space(chat: ticketId, workspace: workspaceId) { SpaceView(workspaceId: workspaceId, spaceId: space.id) }
        else { ConversationView(id: .topic(workspace: workspaceId, ticket: ticketId)) }
    }
}

struct ConversationView: View {
    let id: ConversationID
    @State var historyDay: String? = nil
    @Environment(\.dynamicTypeSize) private var typeSize
    var goToToday: (() -> Void)? = nil
    /// The Space this is the chat of (ORCH-4228): its goal, counts and the two parts Chat and Needs you sit on top.
    var space: WorkspaceSpace? = nil
    @State private var spacePart = SpacePart.chat
    @AppStorage("workspaceAliasRevision") private var aliasRevision = 0
    @State private var titleWraps = false
    @State private var historyShown = false
    @State private var dayDetails = false
    @Environment(AppModel.self) private var model
    @Environment(\.openURL) private var openURL
    @Environment(\.dismiss) private var dismiss
    @Environment(\.openRoute) private var openRoute
    @State private var viewing: ArtifactItem?
    @State private var reply: ReplyPreview?
    @State private var tasksShown = false
    @State private var foundShown = false
    @State private var helperShown = false
    @State private var atBottom = true
    /// Where the end of the list was last (a plain box: noting it draws nothing again).
    @State private var end = EndPlace()
    private final class EndPlace { var distance: CGFloat = 0 }
    /// The person turned this ticket's news off here: the line stays for a second tap until they leave.
    @State private var newsTurnedOff = false
    private var newsShown: Bool { newsTurnedOff || model.ticketNews(resolved.workspace, resolved.ticket) != nil }
    private var newsUnseen: Int { model.ticketNews(resolved.workspace, resolved.ticket)?.unseen ?? 0 }
    /// The list is not being dragged, flung or animated (ORCH-3999: only then is an empty band below the end closed).
    @State private var listResting = true
    /// The earlier-messages row is on screen: only then it fetches (a whole list builds every row at once).
    @State private var olderOnScreen = false
    /// Once a chat grew past `wholeListRows` it stays lazy while it is open: a flip back and forth would rebuild every row.
    @State private var lazyList = false
    /// Which messages slide in (a plain box: noting them draws nothing again).
    @State private var arrivals = Arrivals()
    /// General: which of its messages are drawn (a plain box, like `arrivals`).
    @State private var window = GeneralWindow()
    /// Moves when the window grew, so the list is drawn again.
    @State private var windowGrew = 0
    @State private var loaded = false
    @State private var scrolledQuestion: String?
    @State private var seenIncoming: Set<String> = []
    private var resolved: ConversationID { model.resolve(id) }
    /// One clock for the General "Working" receipt and the "is working…" line, so both end together.
    @State private var now = Date()
    /// When this chat was opened: an answer given in it since brings the bar with the next one (ORCH-6361).
    @State private var openedAt = Date()
    private var isGeneral: Bool { if case .general = resolved { true } else { false } }
    private var today: String { ChatDay.key(for: now) }
    private var allItems: [ConvItem] {
        if let space { return model.spaceItems(space, workspace: resolved.workspace) }
        return model.conversationItems(resolved)
    }
    private var items: [ConvItem] {
        guard isGeneral else { return allItems }
        if let historyDay { return ConversationRules.endingGeneralReceipts(ChatDay.items(allItems, on: historyDay), now: now) }
        return ConversationRules.markingNewestOwn(ConversationRules.endingGeneralReceipts(slice.items, now: now))
    }
    /// General runs over all its days (ORCH-6216): the newest messages, older ones as the person scrolls up, and the
    /// archived ones behind "Older messages".
    private var slice: GeneralWindow.Slice {
        let _ = windowGrew
        return window.slice(allItems, chat: ReadState.key(resolved), days: model.archive.autoDays, today: today, now: now,
                            openQuestions: Set(model.questions.map(\.id)), read: model.readState)
    }
    private var generalLoadsOlder: Bool {
        let s = slice
        return ConversationRules.generalLoadsOlder(hasOlder: model.hasOlderMessages, failed: model.olderFailed, moreHere: s.more,
                                                   archived: s.archived, hole: model.messagesWholeTo != nil)
    }
    /// Whose older messages this chat reads: a ticket its own (ORCH-6290); General and a Space the list of all.
    private var olderIn: ConversationID { space == nil ? resolved : .general(workspace: resolved.workspace) }
    private var workspaceName: String {
        let _ = aliasRevision
        return model.workspace(resolved.workspace).map { WorkspaceAlias.name(for: $0) } ?? "Workspace"
    }
    private var ticket: Ticket? { model.tickets.first { $0.workspace == resolved.workspace && $0.ticket == resolved.ticket && resolved.ticket != nil } }
    private var topicSummary: String? {
        guard historyDay == nil, case .topic = resolved,
              let summary = ticket?.view?.summary?.trimmingCharacters(in: .whitespacesAndNewlines),
              !summary.isEmpty else { return nil }
        return summary
    }
    private var title: String {
        switch resolved {
        // ORCH-6216 (owner, 26 Dec): "General chat"; the workspace stands under it.
        case .general: historyDay.map { ChatDay.label(forDay: $0, today: today) + " · you can read, not reply" } ?? ConversationRules.generalName
        case .starting: "New ticket"
        case .topic: space?.name ?? ticket.map { $0.displayTitle } ?? "Ticket"
        }
    }
    /// A Space's chat has no status of its own: its page only says whether the lead helper runs now.
    private var leadWorks: Bool { ticket?.view?.running == true }
    private func working(_ items: [ConvItem], now: Date) -> Bool {
        if space != nil { return leadWorks }
        if let ticket { return TopicStatus(ticket) == .working }
        if case .general = resolved { return ConversationRules.generalWorking(items, now: now) }
        return false
    }
    private func unread(_ items: [ConvItem]) -> Int { items.filter { $0.incoming && $0.question?.isMakeTicket != true && !seenIncoming.contains($0.id) }.count }

    var body: some View {
        let _ = PerfCount.add(.chatBody)
        let items = self.items
        VStack(spacing: 0) {
            if model.speech.isActive { MiniPlayer() }
            if let space {
                SpaceHead(space: space, waiting: model.spaceHolds(space.id, workspace: resolved.workspace).count, part: $spacePart)
            }
            OfflineBanner()
            if let t = resolved.ticket, historyDay == nil {
                TicketLoadBanner(workspace: resolved.workspace, ticket: t)
                if space == nil { TeamChatStrip(workspace: resolved.workspace, ticket: t, workspaceName: workspaceName) }
            }
            if let ticket, space == nil {
                if let row = PrepareRules.foundRow(ticket.view?.found) { foundRow(row) }
                TicketHeadRow(workspace: resolved.workspace, ticketId: ticket.ticket ?? "") { tasksShown = true }
                if let due = TicketDue.words(ticket.view?.due, status: ticket.view?.status, now: now) {
                    dueLine(due)
                }
                if historyDay == nil, let t = resolved.ticket, newsTurnedOff || model.ticketNews(resolved.workspace, t) != nil { newsLine(t) }
                if let banner = ConversationRules.questionsBanner(in: items),
                   let first = ConversationRules.openQuestionIds(in: items).first {
                    questionsBanner(banner, first: first)
                }
            }
            if let space, spacePart == .needs {
                SpaceNeeds(workspaceId: resolved.workspace, spaceId: space.id) { preview in
                    spacePart = .chat
                    DispatchQueue.main.async { reply = preview }   // the message box is back first, then it takes the answer
                }
            } else {
                messages(items)
            }
        }
            // Keep the message area dark without letting it paint the status-bar safe area.
            .background(Theme.bg, ignoresSafeAreaEdges: .bottom)
            .background(Theme.bg.ignoresSafeArea(edges: .top))
            .foregroundStyle(Theme.text).accessibilityElement(children: .contain).accessibilityIdentifier("conversation-view")
            .navigationBarBackButtonHidden()
            .edgeSwipeBack()   // ORCH-4236: the own round back button must not cost the swipe from the edge
            .toolbar {
                ToolbarItem(placement: .topBarLeading) {
                    Button { dismiss() } label: { headerIcon("chevron.left") }
                        .buttonStyle(.plain).accessibilityLabel("Back").accessibilityIdentifier("chat-back")
                }.chatCircleBackground()
                ToolbarItem(placement: .principal) {
                    HStack(spacing: 10) {
                    if let space { SpaceIcon(space: space, size: 34) }
                    let isTicket = resolved.ticket != nil && space == nil
                    VStack(alignment: .leading, spacing: titleWraps ? 0 : 2) {
                        Text(title).themeFont(16, .semibold).lineLimit(ConversationRules.titleLines(ticket: isTicket, typeSize.isAccessibilitySize)).truncationMode(.tail)
                            .fixedSize(horizontal: false, vertical: true).accessibilityIdentifier("chat-title")
                            .onGeometryChange(for: Bool.self) { $0.size.height > 30 } action: { titleWraps = isTicket && $0 }
                        if ChatsRowRules.showsHeaderSubtitle(typeSize.isAccessibilitySize) { presence }
                    }
                    // the bar centres it a little high: two lines and the one under them would be cut at the top (ORCH-6362)
                    .offset(y: titleWraps && !typeSize.isAccessibilitySize ? 6 : 0)
                    .dynamicTypeSize(...(isTicket && !typeSize.isAccessibilitySize ? DynamicTypeSize.large : .accessibility5))
                    }
                    // The toolbar slot has a fixed height: two title lines fit up to AX2 (without the line under them) and at
                    // the usual size with it, so a ticket's head stays at that; one line fits up to xxLarge. Larger would clip.
                    .dynamicTypeSize(...(typeSize.isAccessibilitySize ? DynamicTypeSize.accessibility2 : .xxLarge))
                }
                // ORCH-3434 pick A (8 Dec): Earlier, bell and info in one tight group, 44 pt apart (one toolbar item, no gaps).
                if historyDay == nil && space == nil {
                    ToolbarItem(placement: .topBarTrailing) {
                        HStack(spacing: HeaderGroup.spacing) {
                            if isGeneral {
                                Button { historyShown = true } label: {
                                    headerIcon("clock")
                                }.buttonStyle(.plain).accessibilityLabel("Older messages").accessibilityIdentifier("chat-history")
                            }
                            if let ticket, let t = ticket.ticket, StopPill.show(model, ticket, items: items) != nil {
                                // the bell steps aside while a helper works: with both, a title has no room at 390 points
                                StopPill(ticket: ticket, ticketId: t, items: items) { helperShown = true }
                            } else {
                                HeaderMuteButton(name: workspaceName, muted: model.workspace(resolved.workspace)?.isMuted(now: now) ?? false) { mute in
                                    Task { await model.setMute(resolved.workspace, mute) }
                                }
                            }
                            // a ticket that only starts has no info yet: the button opened General chat's
                            if isGeneral || resolved.ticket != nil {
                                NavigationLink(value: ChatRoute.info(workspace: resolved.workspace, ticket: resolved.ticket)) {
                                    headerIcon("info.circle")
                                }.buttonStyle(.plain).accessibilityLabel(isGeneral ? "Chat info" : "Ticket info").accessibilityIdentifier("chat-info")
                            }
                        }
                        // Keep each button its own element (otherwise the group reads as one 132 pt element named "chat-history").
                        .accessibilityElement(children: .contain)
                    }.chatCircleBackground()
                }
            }
            .navigationBarTitleDisplayMode(.inline).toolbarColorScheme(.dark, for: .navigationBar)
            .toolbarBackground(Theme.bg, for: .navigationBar).toolbarBackground(.visible, for: .navigationBar)
            .tint(Theme.brand)
            .safeAreaInset(edge: .bottom, spacing: 0) {
                VStack(spacing: 0) {
                    if let historyDay {
                        Text("\(ChatDay.label(forDay: historyDay, today: today)) · you can read, not reply")
                            .themeFont(13).foregroundStyle(Theme.muted).padding(8)
                        Button("Back to chat") {
                            if let goToToday { goToToday() }
                            else { self.historyDay = nil }
                        }.buttonStyle(WideButtonStyle(color: Theme.brand))
                    } else if spacePart == .chat {
                    if working(items, now: now) {
                        let line = StatusLine(space != nil ? "Lead helper is working…" : "\(workspaceName) is working…")
                        if resolved.ticket == nil { line } else { WhenAway(workspace: resolved.workspace) { _ in EmptyView() } here: { line } }
                    }
                    TapProblemLine().padding(.horizontal, 16)
                    let reviewQuestion = resolved.ticket.flatMap { ticketId in
                        ReviewRules.reviewQuestion(ticket: ticket, workspaceId: resolved.workspace, ticketId: ticketId, questions: model.questions, answers: model.answers)
                    }
                    if let q = reviewQuestion {
                        ReviewBar(question: q) { reply = ReplyPreview(messageId: q.id, title: "Changes:", quote: "", answering: q) }.id(q.id)
                    }
                    if space == nil, let next = model.nextNeed(after: resolved, opened: openedAt) {
                        NextBar(next: next, onNext: { goOn(to: next.chat) }, onClose: { model.walkFrom = nil }).id(next.id)
                    }
                    Composer(target: resolved.target, placeholder: space == nil ? "Message…" : reply?.answersId == nil ? SpaceRules.tellLead : "Type your answer",
                             note: resolved.ticket == nil ? nil : ChatBuilder.composerNote(workspaceName: space == nil ? workspaceName : "The lead helper", running: space != nil ? leadWorks : ticket.map { TopicStatus($0) == .working }, review: ticket.map { TopicStatus($0) == .review } ?? false, finished: finished), reply: $reply, currentReviewId: reviewQuestion?.id, mentionables: mentionables, computer: resolved.ticket == nil ? nil : resolved.workspace)
                    }
                }
            }
            .onAppear {
                // "Write your own" on Needs you (ORCH-5922) opens this chat with the answer already in the message box
                if let asked = model.replyOnOpen, asked.chat == resolved { reply = asked.preview; model.replyOnOpen = nil }
            }
            .sheet(isPresented: $historyShown) { ChatHistoryView(workspaceId: resolved.workspace) }
            .sheet(isPresented: $dayDetails) {
                Text("Every day at 04:00 \(workspaceName) starts fresh: it no longer remembers what you said on earlier days, so mention again what it needs to know. You can still read them here.")
                    .themeFont(17).foregroundStyle(Theme.text).padding(24)
                    .presentationDetents([.medium]).presentationBackground(Theme.surface).presentationDragIndicator(.visible)
            }
            .sheet(isPresented: $tasksShown) { tasksSheet }
            .sheet(isPresented: $foundShown) { foundSheet }
            .sheet(isPresented: $helperShown) {
                if let ticket, let t = ticket.ticket { StopSheet(ticket: ticket, ticketId: t, workspaceName: workspaceName, items: items) }
            }
            .fullScreenCover(item: $viewing) { ArtifactViewer(item: $0) }
            // the clock: the General receipt and line also end by the timeout without a new message
            // Load on open (ORCH-3541): a ticket's full page and file list come from its computer when it is opened.
            .task(id: resolved.ticket) {
                guard historyDay == nil, let t = resolved.ticket else { return }
                await model.loadTicket(workspace: resolved.workspace, ticket: t)
            }
            .task {
                // Only General reads the clock (receipt + working line); a topic must not redraw every 15 s.
                guard case .general = id else { return }
                while !Task.isCancelled {
                    now = Date()
                    try? await Task.sleep(for: .seconds(15))
                }
            }
    }
    /// Header actions: plain icons of one size, no circle or capsule, so the title and subtitle keep their room.
    private func headerIcon(_ symbol: String) -> some View {
        Image(systemName: symbol).themeFont(20).foregroundStyle(Theme.text)
            .frame(width: 44, height: 44).contentShape(Rectangle())
    }
    /// The topic status for the header, unless a card below already says it.
    private var headerStatus: TopicStatus? {
        guard let ticket, historyDay == nil, StopPill.show(model, ticket, items: items) == nil else { return nil }   // the pill says it
        let review = resolved.ticket.flatMap { ticketId in
            ReviewRules.reviewQuestion(ticket: ticket, workspaceId: resolved.workspace, ticketId: ticketId, questions: model.questions, answers: model.answers)
        }
        return ConversationRules.headerStatus(TopicStatus(ticket), openQuestions: ConversationRules.openQuestionIds(in: items).count, reviewBar: review != nil,
                                              answered: ConversationRules.isAnsweredSince(ticket.at, in: items))
    }
    /// The subtitle says how the helper is (status or last seen), never the phone's connection: the banner says that.
    @ViewBuilder private var presence: some View {
        if let space {
            Text(SpaceRules.leadLine(working: leadWorks,
                                     reachable: model.presence(of: resolved.workspace).isOnline))
                .themeFont(13).foregroundStyle(Theme.muted).lineLimit(1).accessibilityIdentifier("space-lead-\(space.id)")
        }
        else if case .starting = resolved { Text("Getting started…").themeFont(13).foregroundStyle(Theme.muted) }
        else if case .topic = resolved, !finished {
            WhenAway(workspace: resolved.workspace) { _ in
                HeaderLine(name: workspaceName) { Text(TicketStepWords.notReachable).foregroundStyle(Theme.warn) }
                    .themeFont(13).foregroundStyle(Theme.muted)
                    .accessibilityElement(children: .combine).accessibilityLabel("\(TicketStepWords.notReachable), \(workspaceName)")
                    .accessibilityIdentifier("chat-away")
            } here: { state }
        } else { state }
    }
    /// A finished ticket says Done: nothing waits for its computer.
    private var finished: Bool { ticket.map { [.done, .dropped, .stopped, .didntWork].contains(TopicStatus($0)) } ?? false }
    /// How the ticket or the chat stands while nothing is known to be wrong with its computer.
    @ViewBuilder private var state: some View {
        if historyDay == nil, let mark = PrepareRules.mark(ticket?.view) {
            // ORCH-742 (look B): a saved ticket says Preparing / Prepared (described by the helper, not checked)
            HeaderLine(name: workspaceName) {
                HStack(spacing: 4) {
                    if mark == .preparing { ProgressView().controlSize(.mini).tint(Theme.muted) }
                    Text(PrepareRules.word(mark)).foregroundStyle(mark == .prepared ? Theme.text : Theme.muted)
                        .fontWeight(mark == .prepared ? .semibold : .regular)
                }
            }.themeFont(13).foregroundStyle(Theme.muted)
                .accessibilityElement(children: .combine)
                .accessibilityLabel(mark == .preparing ? "Preparing, \(workspaceName)" : "Prepared: described by the helper, not checked, \(workspaceName)")
                .accessibilityIdentifier("chat-prepare")
        }
        else if headerStatus == .review, let ticket, ConversationRules.isAcceptedSince(ticket.at, in: items) {
            HeaderLine(name: workspaceName) {
                HStack(spacing: 4) {
                    Image(systemName: "checkmark").fontWeight(.semibold).foregroundStyle(Theme.brand)
                    Text(ReviewRules.acceptedTop).fontWeight(.semibold).foregroundStyle(Theme.brand)
                }
            }.themeFont(13).foregroundStyle(Theme.muted)
                .accessibilityElement(children: .combine).accessibilityLabel("Status: \(ReviewRules.acceptedTop), \(workspaceName)")
                .accessibilityIdentifier("chat-status")
        }
        else if let status = headerStatus {
            HeaderLine(name: workspaceName) {
                HStack(spacing: 4) {
                    Circle().fill(status.tone).frame(width: 7, height: 7)
                    Text(status.label).foregroundStyle(status.tone)
                }
            }.themeFont(13).foregroundStyle(Theme.muted)
                .accessibilityElement(children: .combine).accessibilityLabel("Status: \(status.label), \(workspaceName)")
                .accessibilityIdentifier("chat-status")
        } else {
            TimelineView(.everyMinute) { context in
                let presence = model.presence(of: resolved.workspace, now: context.date)
                HeaderLine(name: workspaceName) {
                    HStack(spacing: 4) {
                        if presence == .online { PresenceDot() }
                        Text(presence.text(now: context.date))
                    }
                }
            }.themeFont(13).foregroundStyle(Theme.muted)
        }
    }
    /// "Due 18:30" / "Late since 18:30": one quiet line under the status (G1b); read only, the phone never edits a due.
    private func dueLine(_ text: String) -> some View {
        HStack { Text(text); Spacer(minLength: 8) }
            .themeFont(13).foregroundStyle(Theme.muted).padding(.horizontal, 18).frame(minHeight: 32)
            .background(Theme.bg, ignoresSafeAreaEdges: .top)
            .overlay(alignment: .bottom) { Rectangle().fill(Theme.border).frame(height: 1) }
            .accessibilityElement(children: .combine).accessibilityIdentifier("ticket-due")
    }
    /// News of this ticket (ORCH-5921): shown only while they are on, one tap ends them. After the tap the line stays
    /// until the chat is left, so a second tap takes it back.
    private func newsLine(_ ticket: String) -> some View {
        let on = model.ticketNews(resolved.workspace, ticket) != nil
        return HStack(spacing: 12) {
            Text(on ? TicketNewsRules.onLine : TicketNewsRules.offLine).fixedSize(horizontal: false, vertical: true)
            Spacer(minLength: 8)
            Button {
                newsTurnedOff = on
                Task { await model.setTicketNews(resolved.workspace, ticket, on: !on) }
            } label: {
                HStack(spacing: 6) {
                    Image(systemName: on ? "bell" : "bell.slash")
                    Text(on ? TicketNewsRules.on : TicketNewsRules.off)
                }.themeFont(13, .medium).foregroundStyle(on ? Theme.brand : Theme.muted).lineLimit(1)
                    .padding(.horizontal, 12).padding(.vertical, 6)
                    .overlay(Capsule().stroke(on ? Theme.brand : Theme.border, lineWidth: 1))
                    .frame(minHeight: 44).contentShape(Rectangle())
            }.buttonStyle(.plain).layoutPriority(1)
                .accessibilityHint(on ? "Turns the news of this ticket off" : "Turns the news of this ticket on")
                .accessibilityIdentifier("ticket-news")
        }.themeFont(13).foregroundStyle(Theme.muted).padding(.horizontal, 18).padding(.vertical, 2)
            .background(Theme.bg, ignoresSafeAreaEdges: .top)
            .overlay(alignment: .bottom) { Rectangle().fill(Theme.border).frame(height: 1) }
    }
    /// What I found (ORCH-742, look B): one row with the count; the sources it could not open are named on it.
    private func foundRow(_ row: (count: String, closed: String?)) -> some View {
        Button { foundShown = true } label: {
            HStack(spacing: 8) {
                Text("What I found").foregroundStyle(Theme.text)
                Text(row.count)
                if let closed = row.closed { Text("! " + closed).foregroundStyle(Theme.warn).lineLimit(1) }
                Spacer(minLength: 8)
                Image(systemName: "chevron.down")
            }.themeFont(13).foregroundStyle(Theme.muted).padding(.horizontal, 18).frame(minHeight: 44)
                .background(Theme.bg, ignoresSafeAreaEdges: .top)
                .overlay(alignment: .bottom) { Rectangle().fill(Theme.border).frame(height: 1) }
        }.buttonStyle(PressStyle()).accessibilityLabel("What I found, " + row.count + (row.closed.map { ", " + $0 } ?? ""))
            .accessibilityIdentifier("found-toggle")
    }
    private var foundSheet: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 16) {
                HStack {
                    Text("What I found").themeFont(18, .semibold)
                    Spacer()
                    Button { foundShown = false } label: { Image(systemName: "xmark").frame(width: 44, height: 44).background(Theme.surface3, in: Circle()) }
                        .accessibilityLabel("Close What I found").accessibilityIdentifier("found-close")
                }
                if let found = ticket?.view?.found {
                    if !found.facts.isEmpty {
                        VStack(alignment: .leading, spacing: 4) {
                            ForEach(Array(found.facts.enumerated()), id: \.offset) { _, fact in
                                Text(fact).themeFont(15).fixedSize(horizontal: false, vertical: true)
                            }
                        }
                    }
                    ForEach(Array(found.read.enumerated()), id: \.offset) { _, source in
                        foundSource(source)
                        Divider().overlay(Theme.border)
                    }
                    if !found.closed.isEmpty {
                        Text("Could not open").themeFont(13, .semibold).foregroundStyle(Theme.muted)
                        ForEach(Array(found.closed.enumerated()), id: \.offset) { _, source in
                            foundSource(source)
                            Divider().overlay(Theme.border)
                        }
                        Text("Send it here with + below.").themeFont(13).foregroundStyle(Theme.muted)
                    }
                }
            }.padding(16)
        }.foregroundStyle(Theme.text).presentationBackground(Theme.surface)
            .presentationDetents([.medium, .large]).presentationDragIndicator(.visible)
            .accessibilityIdentifier("found-sheet")
    }
    private func foundSource(_ source: TicketFound.Source) -> some View {
        VStack(alignment: .leading, spacing: 4) {
            HStack(alignment: .firstTextBaseline, spacing: 8) {
                Text(source.name).themeFont(15, .medium).foregroundStyle(source.opened ? Theme.text : Theme.warn)
                    .fixedSize(horizontal: false, vertical: true)
                Spacer(minLength: 8)
                if source.opened, let url = source.webURL {
                    Button("Open") { openURL(url) }.themeFont(13).foregroundStyle(Theme.brand).frame(minHeight: 44)
                        .accessibilityLabel("Open " + source.name)
                }
            }
            if let line = source.opened ? source.lines : source.why {
                Text(line).themeFont(13).foregroundStyle(Theme.muted).fixedSize(horizontal: false, vertical: true)
            }
        }.frame(minHeight: 38)
    }
    /// Two or more open questions: one calm line; a tap scrolls to the first.
    private func questionsBanner(_ text: String, first: String) -> some View {
        Button {
            model.focusedQuestion = nil
            DispatchQueue.main.async { model.focusedQuestion = first }
        } label: {
            HStack(spacing: 8) {
                Circle().fill(TopicStatus.waitingOnYou.tone).frame(width: 8, height: 8)
                Text(text).foregroundStyle(Theme.text)
                Spacer(minLength: 8)
                Image(systemName: "chevron.down").foregroundStyle(Theme.muted)
            }.themeFont(13).padding(.horizontal, 18).frame(minHeight: 44)
                .background(Theme.bg)
                .overlay(alignment: .bottom) { Rectangle().fill(Theme.border).frame(height: 1) }
        }.buttonStyle(PressStyle()).accessibilityLabel("\(text) waiting for you. Show the first")
            .accessibilityIdentifier("questions-banner")
    }
    /// Ticket chats with more than one workspace: the @ picker lists them (relay `team.mentions`, ORCH-1175).
    private var mentionables: [Mentionable] {
        guard let ticketId = resolved.ticket,
              let group = TeamChatRules.group(in: model.groups.groups, workspace: resolved.workspace, ticket: ticketId),
              group.members.count > 1 else { return [] }
        return group.members.map { Mentionable(id: $0.ws, name: $0.name) }
    }

    private var tasksSheet: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 16) {
                HStack {
                    Text("Tasks").themeFont(18, .semibold)
                    Spacer()
                    Button { tasksShown = false } label: { Image(systemName: "xmark").frame(width: 44, height: 44).background(Theme.surface3, in: Circle()) }
                        .accessibilityLabel("Close tasks").accessibilityIdentifier("tasks-close")
                }
                Text(title).themeFont(13).foregroundStyle(Theme.muted)
                if let view = ticket?.view {
                    // Won't do steps leave the bar: it never shows work as finished that was not done.
                    if view.totalCount - view.wontDoCount > 0 { ProgressBar(done: view.doneCount, total: view.totalCount - view.wontDoCount) }
                    ForEach(Array(view.checklist.enumerated()), id: \.offset) { _, task in
                        if task.wontDo {
                            HStack(spacing: 16) {
                                Image(systemName: "minus.circle").accessibilityHidden(true)
                                VStack(alignment: .leading, spacing: 4) {
                                    Text(task.text).strikethrough().themeFont(15).fixedSize(horizontal: false, vertical: true)
                                        .accessibilityValue("Won't do" + (task.reason.map { ", " + $0 } ?? ""))
                                    Text("Won't do" + (task.reason.map { " · " + $0 } ?? ""))
                                        .themeFont(13).fixedSize(horizontal: false, vertical: true)
                                }
                            }.foregroundStyle(Theme.muted).frame(minHeight: 38)
                        } else {
                            HStack(spacing: 16) {
                                Image(systemName: task.done ? "checkmark" : "circle").foregroundStyle(Theme.brand).accessibilityHidden(true)
                                Text(task.text).themeFont(15).fixedSize(horizontal: false, vertical: true)
                            }.frame(minHeight: 38).accessibilityElement(children: .combine).accessibilityValue(task.done ? "Done" : "Not done")
                        }
                        Divider().overlay(Theme.border)
                    }
                }
            }.padding(16)
        }.foregroundStyle(Theme.text).presentationBackground(Theme.surface)
            .presentationDetents([.medium, .large]).presentationDragIndicator(.visible)
    }
    private enum Row: Identifiable {
        case item(ConvItem, index: Int)
        case chip(StartedChip)
        var id: String { switch self { case .item(let i, _): i.rowID; case .chip(let c): "chip-" + c.id } }
        var at: String { switch self { case .item(let i, _): i.at; case .chip(let c): c.at } }
        var isChip: Bool { if case .chip = self { true } else { false } }
    }
    private func rows(_ items: [ConvItem]) -> [Row] {
        var all = items.enumerated().map { Row.item($0.element, index: $0.offset) }
        if case .general(let ws) = resolved {
            let start = historyDay == nil ? items.first?.at ?? "" : "", cutoff = historyDay == nil ? slice.cutoff : nil
            let chips = ConversationRules.startedChips(messages: model.messages, workspace: ws, key: { model.ticket(ws, $0)?.key }).filter { chip in
                if let historyDay { return ChatDay.key(of: ConvItem(id: chip.id, at: chip.at, side: .them)) == historyDay }
                return !items.isEmpty && chip.at >= start && !(cutoff.map { GeneralArchive.isOld(chip.at, $0) } ?? false)
            }
            guard !chips.isEmpty else { return all }
            // By time; at the same time a chip comes after the message it belongs to, and messages keep their order.
            all = (all + chips.map(Row.chip)).enumerated().sorted { a, b in
                (a.element.at, a.element.isChip ? 1 : 0, a.offset) < (b.element.at, b.element.isChip ? 1 : 0, b.offset)
            }.map(\.element)
        }
        return all
    }
    private func messages(_ kept: [ConvItem]) -> some View {
        // only drawn: what counts as read, unread or answered goes by the chat's own messages
        let items = isGeneral && historyDay == nil ? LiveWords.showing(model.liveWords[resolved.workspace], in: kept) : kept
        let language = LanguageLabel.conversationLanguage(items)
        let rows = rows(items), files = ticket?.view?.tappable ?? []   // once, not per row
        let waiting = Dictionary(model.outbox.items.compactMap { o in QueuedNote.text(for: o).map { (o.clientId, $0) } }, uniquingKeysWith: { a, _ in a })
        let quotes = self.quotes(items)
        arrivals.note(chat: "\(resolved)|\(historyDay ?? "")", rows: rows.map(\.id))
        return ScrollViewReader { proxy in
            ScrollView {
                ConversationStack(lazy: lazyList || ConversationRules.laysOutLazily(rows: rows.count)) {
                    if isGeneral && historyDay == nil {
                        let slice = self.slice
                        if slice.more { moreRow(proxy) }
                        else if generalLoadsOlder { olderRow }
                        else if slice.archived > 0 { archiveRow(slice.archived) }
                    } else if historyDay == nil && model.hasOlderMessages(in: olderIn) && !model.olderFailed(in: olderIn) { olderRow }
                    if let topicSummary, !ConversationRules.summaryRepeatsResult(topicSummary, in: items) {
                        NavigationLink(value: ChatRoute.info(workspace: resolved.workspace, ticket: resolved.ticket)) {
                            Text(topicSummary).themeFont(15).foregroundStyle(Theme.muted).lineLimit(3)
                                .multilineTextAlignment(.leading).frame(maxWidth: .infinity, alignment: .leading)
                                .padding(14).background(Theme.surface2, in: RoundedRectangle(cornerRadius: 12))
                        }.buttonStyle(PressStyle()).accessibilityIdentifier("topic-summary")
                    }
                    if items.isEmpty { emptyState }
                    ForEach(Array(rows.enumerated()), id: \.element.id) { n, row in
                        let _ = PerfCount.add(.chatRow)
                        // One view per row, always (ORCH-6217): with the day line beside it a row was one view or two, and the
                        // lazy list built every row of a long chat only to count them (0.6 s before 400 messages showed).
                        VStack(spacing: 8) {
                            if n == 0 || rowDay(row) != rowDay(rows[n - 1]) {
                                dayDivider(row)
                            }
                            Group {
                                switch row {
                                case .item(let item, let index): self.row(item, index: index, items: items, language: language, waiting: waiting, files: files, quotes: quotes)
                                case .chip(let chip): chipView(chip)
                                }
                            }.slideIn(row.id, arrivals)
                        }   // no .id here, ForEach has it: with a second one every redraw of a long chat built all its rows (ORCH-6289)
                    }
                    // Only the place to scroll to. It does not say whether the list is at its end: a lazy row comes and
                    // goes with the layout, and the jump row below changes the layout (ORCH-2672).
                    Color.clear.frame(height: 1).id("conversation-bottom")
                }.padding(.horizontal, 16).padding(.vertical, 10)
            }.defaultScrollAnchor(.bottom).defaultScrollAnchor(.top, for: .alignment).scrollDismissesKeyboard(.interactively)
                .accessibilityIdentifier("message-list")
                // Not an overlay: the button takes its own row above the composer, so it never covers a bubble.
                .safeAreaInset(edge: .bottom, spacing: 0) {
                    if !atBottom {
                        // The tap itself says that the person is at the end: a long chat measures its rows only after the jump (ORCH-6217).
                        Button { atBottom = true; rememberRead(); scroll(proxy, to: "conversation-bottom", anchor: .bottom) } label: { JumpToLatestButton(count: unread(items)) }
                            .buttonStyle(PressStyle()).accessibilityIdentifier("jump-latest")
                            .frame(maxWidth: .infinity, alignment: .trailing).padding(.horizontal, 12).padding(.bottom, 12)
                    }
                }
                // ORCH-2672: `atBottom` comes from the scroll position, in two halves that cannot feed each other.
                // Reaching the end counts at once, however the list got there. Leaving it is something the person does:
                // it is read when a scroll of theirs glides or stops, or a jump to a question ends, never while the
                // layout changes (a new row, the jump row itself) or while the list is on its way to the end.
                // Before, the end marker's onAppear / onDisappear set it: when a sent photo made the list grow and
                // scroll, the marker left, the jump row came and took height, the marker came back, the row went,
                // and so on without end inside one update: the app stood still.
                // The distance, not a yes or no, and nothing while the end is far: a yes that was overruled once by a scroll
                // phase with the place from before a far jump was never said again, and the arrow stayed at the end (ORCH-6217).
                .onScrollGeometryChange(for: CGFloat.self) { ConversationRules.nearEnd(ConversationRules.distanceToEnd($0)) } action: { _, distance in
                    end.distance = distance
                    if ConversationRules.reachedEnd(distance) && !atBottom { atBottom = true; rememberRead() }
                }
                .onScrollPhaseChange { _, phase, context in
                    listResting = phase == .idle
                    if phase != .animating && atBottom && ConversationRules.leftEnd(ConversationRules.distanceToEnd(context.geometry)) {
                        atBottom = false
                        DispatchQueue.main.async { if ConversationRules.reachedEnd(end.distance) && !atBottom { atBottom = true; rememberRead() } }
                    }
                    // ORCH-3999: a list left past its end at rest goes back to its end (one jump, never a glide)
                    if phase == .idle && ConversationRules.blankBelowEnd(context.geometry) { proxy.scrollTo("conversation-bottom", anchor: .bottom) }
                }
                // the band can also open with no scroll at all (keyboard, the line above the box, a row that got smaller)
                .onScrollGeometryChange(for: Bool.self) { ConversationRules.blankBelowEnd($0) } action: { _, blank in
                    if blank && listResting { proxy.scrollTo("conversation-bottom", anchor: .bottom) }
                }
                // General opens at its newest message and stays there while rows join or leave above (ORCH-6216). Only a
                // new height asks, and the jump changes no height, so it cannot feed itself (ORCH-2672).
                .onScrollGeometryChange(for: CGFloat.self) { isGeneral ? $0.contentSize.height.rounded() : 0 } action: { _, _ in
                    guard isGeneral, atBottom, listResting, model.focusedQuestion == nil else { return }
                    DispatchQueue.main.async { if atBottom && listResting { proxy.scrollTo("conversation-bottom", anchor: .bottom) } }
                }
                .onChange(of: items.last?.rowID) { _, _ in
                    switch ConversationRules.followEnd(atBottom: atBottom, lastIsMine: items.last?.side == .me) {
                    case .jump: proxy.scrollTo("conversation-bottom", anchor: .bottom)
                    case .glide: scroll(proxy, to: "conversation-bottom", anchor: .bottom)
                    case nil: break
                    }
                    rememberRead(bottomSeen: atBottom)   // while scrolled up, new messages stay unread
                }
                // The room for the messages got smaller or bigger (the news line after a sent text, the keyboard, a taller message
                // box): whoever was at the end stays there. The line itself changes before the new layout is there, and the
                // text just sent stayed half under the message box (ORCH-6217).
                .onScrollGeometryChange(for: CGFloat.self) { $0.containerSize.height - $0.contentInsets.top - $0.contentInsets.bottom } action: { _, _ in
                    if atBottom && listResting && model.focusedQuestion == nil { proxy.scrollTo("conversation-bottom", anchor: .bottom) }
                }
                // the news row comes or goes above the chat: whoever was at the end stays there
                .onChange(of: newsShown) { _, _ in if atBottom { proxy.scrollTo("conversation-bottom", anchor: .bottom) } }
                // the count can arrive after the line itself: with the end on screen it is seen
                .onChange(of: newsUnseen) { _, n in if n > 0 { rememberRead(bottomSeen: atBottom) } }
                .onChange(of: model.focusedQuestion) { _, focus in focusQuestion(focus, proxy: proxy) }
                .onChange(of: rows.count, initial: true) { _, n in if !lazyList && ConversationRules.laysOutLazily(rows: n) { lazyList = true } }
                .task(id: items.count) {
                    rememberRead(bottomSeen: !loaded || atBottom)
                    loaded = true
                    if scrolledQuestion != model.focusedQuestion { focusQuestion(model.focusedQuestion, proxy: proxy) }
                }
        }
        .environment(\.underDayHeading, true)
    }
    /// A tap on a picture, file or preview in the conversation: `id` is a blob id, or the id of a topic attachment / question preview.
    private func openArtifact(_ id: String) { openArtifact(id, in: resolved) }
    private func openArtifact(_ id: String, in chat: ConversationID) {
        guard let item = model.artifact(id, in: chat) else { return }
        if let url = item.webPage { openURL(url) } else if item.kind != ArtifactItem.Kind.link { viewing = item }
    }
    /// General today, once earlier days exist: "Today · fresh start"; a tap says what the helper forgets.
    @ViewBuilder private func dayDivider(_ row: Row) -> some View {
        if isGeneral && historyDay == nil && rowDay(row) == today, let first = allItems.first, ChatDay.key(of: first) < today {
            Button { dayDetails = true } label: {
                HStack(spacing: 4) {
                    Text(ConversationRules.freshStartLabel(ChatDay.label(forDay: today, today: today)))
                    Image(systemName: "info.circle").themeFont(12)
                }.themeFont(13).foregroundStyle(Theme.muted).frame(maxWidth: .infinity, minHeight: 44)
            }.buttonStyle(PressStyle()).accessibilityHint("What the helper forgets each day")
                .accessibilityIdentifier("chat-newday")
        } else {
            DayDivider(isGeneral ? ChatDay.label(forDay: rowDay(row), today: today) : dayLabel(row.at))
        }
    }
    private func chipView(_ chip: StartedChip) -> some View {
        Button {
            if historyDay != nil { goToToday?() }
            let route = ChatRoute.ticket(workspace: chip.workspace, ticket: chip.ticket)
            if let openRoute { openRoute(route) } else { model.path.append(route) }
        } label: {
            HStack(spacing: 4) { Text(chip.label); Image(systemName: "chevron.right").themeFont(11, .semibold) }
                .themeFont(13, .semibold).foregroundStyle(Theme.brand).padding(.horizontal, 14).frame(minHeight: 44)
                .background(Theme.surface2, in: Capsule(style: .continuous))
        }.buttonStyle(PressStyle()).frame(maxWidth: .infinity, alignment: .leading)
            .accessibilityLabel("\(chip.label). Open ticket").accessibilityIdentifier("started-chip-\(chip.ticket)")
    }
    /// The bubble, and under this phone's own General text where it went (ORCH-3430, "Sorted for you").
    @ViewBuilder private func row(_ item: ConvItem, index: Int, items: [ConvItem], language: String, waiting: [String: String], files: [TicketSnapshot.Attachment], quotes: [String: String]) -> some View {
        if item.side == .me, isGeneral, let sorted = item.sorted {
            VStack(alignment: .trailing, spacing: 2) {
                bubbleRow(item, index: index, items: items, language: language, waiting: waiting, files: files, quotes: quotes)
                SortedUnder(item: item, sorted: sorted, workspace: resolved.workspace, readOnly: historyDay != nil)
            }
        } else {
            bubbleRow(item, index: index, items: items, language: language, waiting: waiting, files: files, quotes: quotes)
        }
    }
    @ViewBuilder private func bubbleRow(_ item: ConvItem, index: Int, items: [ConvItem], language: String, waiting: [String: String], files: [TicketSnapshot.Attachment], quotes: [String: String]) -> some View {
        let retry: () -> Void = { Task { await model.retrySend(item.clientId ?? "") } }
        let discard: () -> Void = { model.discardSend(item.clientId ?? "") }
        let replyHere: () -> Void = { reply = ReplyPreview(messageId: item.id, title: "Answering \(workspaceName)", quote: item.preview) }
        // Only a message with a real id can be answered (reply_to); an old chat line from the computer has none.
        let canReply = historyDay == nil && !ChatNames.isLocalId(item.id)
        // The banner says "offline" and the clock marks the message: only a throttle note is worth a caption.
        let wait = item.clientId.flatMap { waiting[$0] }.flatMap { $0 == QueuedNote.waiting ? nil : $0 }
        if space != nil, item.question != nil || item.request != nil, let t = item.ticketId {
            spaceQuestion(item, chat: .topic(workspace: resolved.workspace, ticket: t))
        } else if let card = item.command {
            CommandCardView(card: card, here: card.target == resolved.workspace).disabled(historyDay != nil)
        } else if let card = item.request {
            RequestCardView(card: card, onWriteOwn: { request in
                reply = ReplyPreview(messageId: request.id, title: "Answer:", quote: request.title, request: request)
            }, onOpenArtifact: openArtifact, position: ConversationRules.openPosition(of: item.id, in: items),
                            attachments: ticket?.view?.attachments ?? []).disabled(historyDay != nil)
        } else if let question = item.question, question.isMakeTicket {
            MakeTicketCard(question: question, answer: item.answer).disabled(historyDay != nil)
        } else if item.kind == .question && historyDay == nil {
            let stale = ConversationRules.isStale(index: index, in: items)
            QuestionCard(item: item, conversationId: resolved, onReply: { question in
                reply = ReplyPreview(messageId: question.id, title: "Answering \(workspaceName)", quote: question.message.body.text)
            }, onWriteOwn: { q in
                reply = ReplyPreview(messageId: q.id, title: "Answer:", quote: q.message.body.text, answering: q)
            }, onOpenArtifact: openArtifact, isStale: stale, position: ConversationRules.openPosition(of: item.id, in: items))
                .steady()
        } else if item.kind == .accepted {
            AcceptedLine(item: item)
        } else if item.side == .me && item.voice != nil {
            OwnVoiceBubble(item: item, conversationLanguage: language, onRetry: historyDay == nil ? retry : {}, onDiscard: historyDay == nil ? discard : {}, onReply: historyDay == nil ? replyHere : nil, waitNote: wait,
                           readOnly: historyDay != nil, day: Calendar.current.startOfDay(for: Date()))
                .steady()
        } else {
            VStack(alignment: .leading, spacing: 4) {
                // Ticket chats name who wrote each incoming message (team chat step 1); General is one-to-one.
                if resolved.ticket != nil && space == nil && ChatNames.showsCaption(at: index, in: items) {
                    senderCaption(item)
                }
                if item.side == .them && item.label == nil && item.canPlay && item.speak != nil {
                    AgentMemoBubble(item: item, conversationId: resolved, workspaceName: workspaceName, onReply: canReply ? replyHere : nil,
                                    readOnly: historyDay != nil, day: Calendar.current.startOfDay(for: Date()))
                        .steady()
                } else {
                    MessageBubble(item: item, conversationId: resolved, conversationLanguage: language, workspaceName: workspaceName,
                                  quotedText: item.replyTo.flatMap { key in quotes[key] },
                                  onRetry: historyDay == nil ? retry : nil, onDiscard: historyDay == nil ? discard : nil, onOpenArtifact: openArtifact, attachments: files, onReply: canReply && !item.writing ? replyHere : nil, waitNote: wait,
                                  hugsContent: MessageBubble.hugs(item), readOnly: historyDay != nil,
                                  day: Calendar.current.startOfDay(for: Date()))
                        .steady()
                }
            }
        }
    }
    /// Next: that chat in the place of this one, so Back returns to where the walk began.
    private func goOn(to chat: ConversationID) {
        model.walkFrom = nil
        let route: ChatRoute = switch chat {
        case .general(let ws): .general(ws)
        case .topic(let ws, let t): .ticket(workspace: ws, ticket: t)
        case .starting(let ws, let id): .starting(workspace: ws, id: id)
        }
        if let swap = openRoute?.swap { swap(route) } else if let openRoute { openRoute(route) } else { model.path.append(route) }
    }
    /// A question of one of the Space's tickets in the Space's chat: which ticket asks, then the same card as in its own chat.
    private func spaceQuestion(_ item: ConvItem, chat: ConversationID) -> some View {
        let asking = chat.ticket.flatMap { model.ticket(chat.workspace, $0) }
        let line = [item.ticketKey ?? asking?.key, asking?.displayTitle].compactMap { $0 }.joined(separator: " · ")
        return VStack(alignment: .leading, spacing: 4) {
            if !line.isEmpty { Text(line).themeFont(13, .medium).foregroundStyle(Theme.muted).padding(.leading, 4) }
            if let card = item.request {
                RequestCardView(card: card, onWriteOwn: { r in
                    reply = ReplyPreview(messageId: r.id, title: "Answer:", quote: r.title, request: r)
                }, onOpenArtifact: { openArtifact($0, in: chat) }, attachments: asking?.view?.attachments ?? [])
            } else {
                QuestionCard(item: item, conversationId: chat, onReply: { q in
                    reply = ReplyPreview(messageId: q.id, title: "Answer:", quote: q.message.body.text, answering: q)
                }, onWriteOwn: { q in
                    reply = ReplyPreview(messageId: q.id, title: "Answer:", quote: q.message.body.text, answering: q)
                }, onOpenArtifact: { openArtifact($0, in: chat) }).steady().environment(\.ticketNamedAbove, true)
            }
        }
    }
    /// "Claude · Marketing" / "Nina Weber · not signed in" above an incoming bubble, with the workspace mark.
    private func senderCaption(_ item: ConvItem) -> some View {
        // Another workspace in the ticket chat (team chat step 2): its name and mark as the ticket's group lists them.
        let member = item.senderWs.flatMap { sw in
            resolved.ticket.flatMap { TeamChatRules.group(in: model.groups.groups, workspace: resolved.workspace, ticket: $0) }?
                .members.first { $0.ws == sw }
        }
        let text = ChatNames.caption(item, workspaceName: workspaceName, memberName: member?.name)
        let ws = model.workspace(resolved.workspace)
        return HStack(spacing: 6) {
            Group {
                if item.senderWs != nil {
                    WorkspaceBadge(name: member?.name ?? "Workspace", icon: member?.look?.icon, color: member?.look?.color, size: 18)
                } else {
                    WorkspaceBadge(name: item.typedName ? (item.sender ?? workspaceName) : workspaceName, icon: item.typedName ? nil : ws?.icon,
                                   color: item.typedName ? nil : ws?.color, size: 18)
                }
            }
                .accessibilityHidden(true)
            Text(text).themeFont(12).foregroundStyle(Theme.muted).lineLimit(1).truncationMode(.tail)
        }.padding(.leading, 4).frame(maxWidth: .infinity, alignment: .leading)
            .accessibilityElement(children: .ignore).accessibilityLabel("From " + text).accessibilityIdentifier("chat-sender-\(item.id)")
    }
    @ViewBuilder private var emptyState: some View {
        if space != nil {
            // before the first page came nothing is known yet: the strip above says Loading…
            if let view = ticket?.view, view.light != true { SpaceNothingSaid() }
        } else if historyDay == nil && ConversationRules.emptyWaits(general: isGeneral, loadsOlder: isGeneral && generalLoadsOlder,
                                                                    hasOlder: model.hasOlderMessages(in: olderIn), failed: model.olderFailed(in: olderIn)) {
            EmptyView()   // earlier messages are still on their way (the row above says so): nobody knows yet that there are none
        } else if topicSummary != nil {
            Text("Updates and results show up in this ticket.").themeFont(13).foregroundStyle(Theme.muted)
                .frame(maxWidth: .infinity, alignment: .leading).padding(.horizontal, 14).padding(.vertical, 8)
        } else if let t = resolved.ticket, model.ticketLoadWords(workspace: resolved.workspace, ticket: t) != nil {
            EmptyView()   // its page is still on the way, or its computer is off: the strip above says so, nothing is known here
        } else {
            VStack(spacing: 12) {
                Image(systemName: "bubble.left.and.bubble.right").themeFont(32).foregroundStyle(Theme.brand)
                if isGeneral && model.showsLoadingPlaceholder && model.message == nil {
                    Text("Loading…").themeFont(17).foregroundStyle(Theme.muted)   // what the phone kept is being read
                } else if isGeneral && historyDay == nil && slice.archived > 0 {
                    Text("Nothing in the last \(model.archive.autoDays) days").themeFont(17).foregroundStyle(Theme.muted)
                } else if case .general = resolved {
                    Text("Say hello to \(workspaceName)").themeFont(20, .semibold)
                } else { Text("Nothing here yet").themeFont(17).foregroundStyle(Theme.muted) }
            }.multilineTextAlignment(.center).frame(maxWidth: .infinity).padding(.vertical, 48)
        }
    }
    /// Only what was seen is read: new messages that arrive while scrolled up stay unread (the jump button counts them)
    /// until the bottom is reached.
    private func rememberRead(bottomSeen: Bool = true) {
        guard historyDay == nil, bottomSeen else { return }
        seenIncoming = Set(items.filter(\.incoming).map(\.id))
        model.markRead(resolved, atBottom: true)
    }
    /// At the top of the loaded messages: fetch the next older page. No error line (ORCH-4335): the fetch is cancelled
    /// whenever the row scrolls away, and the paging covers every chat, so "Couldn't load" showed in almost every
    /// chat. A real failure hides the row until the next good refresh; a cancelled fetch tries again when it shows.
    private var olderRow: some View {
        HStack(spacing: 6) { ProgressView(); Text("Loading earlier messages…").themeFont(13) }
            .foregroundStyle(Theme.muted)
            .frame(maxWidth: .infinity).padding(.vertical, 8).accessibilityIdentifier("older-messages")
            .onScrollVisibilityChange(threshold: 0.01) { olderOnScreen = $0 }
            .onDisappear { olderOnScreen = false }
            .task(id: OlderFetch(onScreen: olderOnScreen, cursor: model.olderCursor(in: olderIn))) {
                guard olderOnScreen else { return }
                // A fetch cancelled a moment ago may still be winding down: wait for it, else this one is dropped.
                while model.loadingOlder(in: olderIn) && !Task.isCancelled { try? await Task.sleep(for: .milliseconds(100)) }
                if !Task.isCancelled { await model.loadOlderMessages(in: olderIn) }
            }
    }
    /// General: older messages are on this phone already. They join as soon as the row shows; what was on screen stays.
    private func moreRow(_ proxy: ScrollViewProxy) -> some View {
        Color.clear.frame(maxWidth: .infinity).frame(height: 44).accessibilityHidden(true)
            .onScrollVisibilityChange(threshold: 0.01) { shows in
                // not while the chat opens: it rests at its end, and the top only passes by
                guard shows, loaded, !(atBottom && listResting), let row = window.grow() else { return }
                windowGrew += 1
                DispatchQueue.main.async { proxy.scrollTo(row, anchor: .top) }
            }.id("more-\(windowGrew)")
    }
    /// General: the way to its archive, at the top of the chat.
    private func archiveRow(_ count: Int) -> some View {
        Button { historyShown = true } label: {
            HStack(spacing: 8) {
                Image(systemName: "archivebox").accessibilityHidden(true)
                Text("Older messages").themeFont(15, .semibold)
                Text("\(count)").foregroundStyle(Theme.muted)
                Image(systemName: "chevron.right").themeFont(11, .semibold).foregroundStyle(Theme.muted).accessibilityHidden(true)
            }.themeFont(15).foregroundStyle(Theme.brand).frame(maxWidth: .infinity, minHeight: 44).contentShape(Rectangle())
        }.buttonStyle(PressStyle()).accessibilityElement(children: .ignore).accessibilityAddTraits(.isButton)
            .accessibilityLabel("Older messages, \(count) archived").accessibilityIdentifier("older-archive")
    }
    /// What a shown message answers, by id: looked up beyond the drawn rows only when it is not among them.
    private func quotes(_ items: [ConvItem]) -> [String: String] {
        var open = Set(items.compactMap(\.replyTo)), out: [String: String] = [:]
        guard !open.isEmpty else { return out }
        for item in items where open.remove(item.id) != nil { out[item.id] = item.preview }
        if isGeneral && !open.isEmpty { for item in allItems where open.remove(item.id) != nil { out[item.id] = item.preview } }
        return out
    }
    private struct OlderFetch: Equatable { let onScreen: Bool; let cursor: String? }
    private func focusQuestion(_ focus: String?, proxy: ScrollViewProxy) {
        guard let focus else { return }
        if isGeneral, historyDay == nil, !items.contains(where: { $0.id == focus }), window.reach(focus) {
            windowGrew += 1   // drawn first, then scrolled to
            DispatchQueue.main.async { focusQuestion(focus, proxy: proxy) }
            return
        }
        guard items.contains(where: { $0.id == focus }) else { return }
        scrolledQuestion = focus
        scroll(proxy, to: items.first { $0.id == focus }?.rowID ?? focus, anchor: .center)
        // Done: a later return to this chat must not jump back to the question.
        DispatchQueue.main.async { if model.focusedQuestion == focus { model.focusedQuestion = nil; scrolledQuestion = nil } }
    }
    /// A jump, never an animated scroll (ORCH-3434). The rows are lazy and their heights are estimates until they are
    /// laid out: an animated scroll to a row far away re-aims at every frame as rows appear and get their real height,
    /// and could keep doing that without end. The app then stood still at full CPU with an animation that never ended
    /// (the Add the workspace refused, a sent photo: a new own message arrived while the chat was not at its end).
    private func scroll(_ proxy: ScrollViewProxy, to id: String, anchor: UnitPoint) {
        proxy.scrollTo(id, anchor: anchor)
    }
    private func rowDay(_ row: Row) -> String {
        guard isGeneral else { return dayKey(row.at) }
        switch row {
        case .item(let item, _): return ChatDay.key(of: item)
        case .chip(let chip): return ChatDay.key(of: ConvItem(id: chip.id, at: chip.at, side: .them))
        }
    }
    private func date(_ iso: String) -> Date? { ConversationFormat.iso.date(from: iso) ?? ConversationFormat.isoFraction.date(from: iso) }
    private func dayKey(_ iso: String) -> String { date(iso).map { String(Calendar.current.startOfDay(for: $0).timeIntervalSince1970) } ?? String(iso.prefix(10)) }
    private func dayLabel(_ iso: String) -> String {
        guard let date = date(iso) else { return String(iso.prefix(10)) }
        if Calendar.current.isDateInToday(date) { return "Today" }
        if Calendar.current.isDateInYesterday(date) { return "Yesterday" }
        return ConversationFormat.day.string(from: date)
    }
}

struct TicketStatusChip: View {
    let status: TopicStatus
    var body: some View {
        Text(status.label).themeFont(13, .medium).foregroundStyle(status.tone)
            .padding(.horizontal, 10).padding(.vertical, 6)
            .background(status.tone.opacity(0.16), in: Capsule())
            .accessibilityLabel("Status: \(status.label)")
    }
}

/// The chat header's mute action: the same plain icon as the other header actions (no circle).
struct HeaderMuteButton: View {
    let name: String
    let muted: Bool
    let select: (Mute) -> Void
    @State private var choosing = false
    var body: some View {
        Button {
            if muted { select(.off) } else { choosing = true }
        } label: {
            Image(systemName: muted ? "bell.slash" : "bell").themeFont(20).foregroundStyle(Theme.text)
                .frame(width: 44, height: 44).contentShape(Rectangle())
        }.buttonStyle(PressStyle()).accessibilityLabel(muted ? "Unmute" : "Mute").accessibilityIdentifier("chat-mute")
            .confirmationDialog("Mute \(name)", isPresented: $choosing, titleVisibility: .visible) {
                MuteChoices(select: select)
                Button("Cancel", role: .cancel) {}
            }
    }
}

/// The header actions of a chat or workspace (ORCH-3434 pick A): one group, each 44 pt wide, no gap between them.
enum HeaderGroup {
    static let spacing: CGFloat = 0
    static let buttonSize: CGFloat = 44
    /// Centre to centre of two neighbours (the owner's pick: 44 pt, the smallest size a finger hits well).
    static var pitch: CGFloat { buttonSize + spacing }
}

// iOS 26 otherwise joins adjacent toolbar actions in one glass pill.
extension ToolbarItem {
    @ToolbarContentBuilder func chatCircleBackground() -> some ToolbarContent {
        if #available(iOS 26.0, *) { self.sharedBackgroundVisibility(.hidden) }
        else { self }
    }
}

/// The rows of a conversation: whole (VStack) for a normal chat, lazy only for a very long one
/// (`ConversationRules.laysOutLazily`, ORCH-4335).
private struct ConversationStack<Content: View>: View {
    let lazy: Bool
    @ViewBuilder let content: () -> Content
    var body: some View {
        if lazy { LazyVStack(spacing: 8, content: content) } else { VStack(spacing: 8, content: content) }
    }
}

/// The row under a ticket's title: its steps, and its files and links one tap away (ORCH-6362). Not there without either.
/// A view of its own: the files are only counted again when something of the ticket changed.
struct TicketHeadRow: View {
    let workspace: String
    let ticketId: String
    let openSteps: () -> Void
    @Environment(AppModel.self) private var model
    @Environment(\.dynamicTypeSize) private var typeSize

    var body: some View {
        let view = model.ticket(workspace, ticketId)?.view
        let steps = ConversationRules.showsStepsRow(total: view?.totalCount ?? 0, wontDo: view?.wontDoCount ?? 0)
        let files = model.sharedFiles(.topic(workspace: workspace, ticket: ticketId)).all.count
        if steps || files > 0 {
            let row = typeSize.isAccessibilitySize ? AnyLayout(VStackLayout(alignment: .leading, spacing: 0)) : AnyLayout(HStackLayout(spacing: 8))
            row {
                if let view, steps { stepsButton(view, wide: files == 0) }
                if files > 0 {
                    if !typeSize.isAccessibilitySize { Spacer(minLength: 0) }
                    filesButton(files)
                }
            }.frame(maxWidth: .infinity, alignment: .leading)
                .background(Theme.bg, ignoresSafeAreaEdges: .top)
                .overlay(alignment: .bottom) { Rectangle().fill(Theme.border).frame(height: 1) }
        }
    }

    private func stepsButton(_ view: TicketSnapshot, wide: Bool) -> some View {
        let text = ConversationRules.summaryText(done: view.doneCount, total: view.totalCount, status: "", wontDo: view.wontDoCount)
        return Button(action: openSteps) {
            HStack(spacing: 8) {
                Text(text).multilineTextAlignment(.leading)
                if wide { Spacer(minLength: 0) }
                Image(systemName: "chevron.down")
            }.themeFont(13).foregroundStyle(Theme.muted).padding(.horizontal, 18).frame(minHeight: 44).contentShape(Rectangle())
        }.buttonStyle(PressStyle()).accessibilityLabel("Steps, " + text).accessibilityIdentifier("tasks-toggle")
    }

    private func filesButton(_ count: Int) -> some View {
        NavigationLink(value: ChatRoute.files(workspace: workspace, ticket: ticketId)) {
            Text("\(SharedFiles.button) · \(count)").themeFont(13, .semibold).foregroundStyle(Theme.brand)
                .padding(.horizontal, 12).padding(.vertical, 7).background(Theme.surface2, in: Capsule())
                .frame(minHeight: 44).contentShape(Rectangle())
        }.buttonStyle(PressStyle()).fixedSize().padding(.horizontal, 18)
            .accessibilityLabel("\(SharedFiles.button), \(count)").accessibilityIdentifier("ticket-files")
    }
}

/// The line under a chat's title, always in one order: the workspace, then how it stands. The name gives way (ORCH-6572).
struct HeaderLine<Standing: View>: View {
    let name: String
    @ViewBuilder let state: () -> Standing
    var body: some View {
        HStack(spacing: 4) {
            Text(name).lineLimit(1).truncationMode(.tail)
            Text("·").accessibilityHidden(true)
            state().lineLimit(1).layoutPriority(1)
        }
    }
}
