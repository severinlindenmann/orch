import SwiftUI

/// "Working ›" at the top of a ticket whose helper this person may stop (ORCH-5928, picture phone-8); a tap opens
/// `StopSheet`. After a Stop it says so until the person goes on.
struct StopPill: View {
    let ticket: Ticket
    let ticketId: String
    let items: [ConvItem]
    let open: () -> Void
    @Environment(AppModel.self) private var model

    @MainActor static func show(_ model: AppModel, _ ticket: Ticket, items: [ConvItem], now: Date = Date()) -> StopRules.Show? {
        guard let t = ticket.ticket else { return nil }
        let last = model.lastStop(workspace: ticket.workspace, ticket: t, now: now)
        guard ticket.view?.run != nil || last != nil else { return nil }
        let stoppedAt = last?.at.flatMap(ConversationRules.date)
        let later = stoppedAt.map { s in items.contains { $0.side == .me && (ConversationRules.date($0.at) ?? .distantPast) > s } } ?? false
        return StopRules.show(run: ticket.view?.run?.id, last: last, online: model.presence(of: ticket.workspace, now: now) == .online,
                              later: later, closed: ticket.status == .done, ran: ticket.view?.ran)
    }

    var body: some View {
        // the clock: "Stopping…" ends by itself when the computer went off or gives no answer
        TimelineView(.periodic(from: .now, by: 15)) { context in
            if let show = Self.show(model, ticket, items: items, now: context.date) {
                let word = StopRules.pill(show, away: model.away(ticket.workspace, now: context.date) != nil)
                Button(action: open) {
                    HStack(spacing: 4) {
                        Text(word).lineLimit(1)
                        Image(systemName: "chevron.right").imageScale(.small)
                    }.themeFont(13, .semibold).foregroundStyle(show == .stopped ? Theme.muted : Theme.brand)
                        .padding(.horizontal, 12).frame(minHeight: 32)
                        .overlay { Capsule().stroke(show == .stopped ? Theme.borderStrong : Theme.brand) }
                        .frame(minHeight: 44).contentShape(Rectangle())
                        .dynamicTypeSize(...DynamicTypeSize.xxLarge)   // the top bar has a fixed height
                }.buttonStyle(PressStyle()).fixedSize()
                    .accessibilityLabel("Helper: \(word)").accessibilityHint("Shows what it does and lets you stop it")
                    .accessibilityIdentifier("helper-pill")
            }
        }
    }
}

/// "The helper is working", what it does, one button: Stop, and after it Continue in the same place.
struct StopSheet: View {
    let ticket: Ticket
    let ticketId: String
    let workspaceName: String
    let items: [ConvItem]
    @Environment(AppModel.self) private var model
    @Environment(\.dismiss) private var dismiss
    @State private var going = false

    var body: some View {
        TimelineView(.periodic(from: .now, by: 15)) { context in
            let show = StopPill.show(model, ticket, items: items, now: context.date)
            let last = model.lastStop(workspace: ticket.workspace, ticket: ticketId, now: context.date), run = ticket.view?.run
            ScrollView {
                VStack(alignment: .leading, spacing: 16) {
                    VStack(alignment: .leading, spacing: 4) {
                        Text(show.map { StopRules.title($0, at: StopRules.time(last?.at), away: model.away(ticket.workspace, now: context.date) != nil) } ?? "The helper is not working")
                            .themeFont(18, .semibold).accessibilityAddTraits(.isHeader).accessibilityIdentifier("helper-title")
                        let line = show.map { StopRules.line($0, run: run, since: StopRules.time(run?.since), workspace: workspaceName, reason: last?.reason) } ?? ""
                        if !line.isEmpty { Text(verbatim: line).themeFont(15).foregroundStyle(Theme.muted).accessibilityIdentifier("helper-line") }
                    }.fixedSize(horizontal: false, vertical: true)
                    switch show {
                    case .working, .again:
                        Button("Stop") {
                            Task {
                                await model.stopHelper(workspace: ticket.workspace, ticket: ticketId)
                                await model.followStop(workspace: ticket.workspace, ticket: ticketId)
                            }
                        }
                            .buttonStyle(PrimaryButtonStyle()).accessibilityIdentifier("helper-stop")
                    case .stopped:
                        Button("Continue") {
                            going = true
                            Task { await model.continueHelper(workspace: ticket.workspace, ticket: ticketId); dismiss() }
                        }.buttonStyle(ChoiceButtonStyle()).disabled(going).accessibilityIdentifier("helper-continue")
                    case .stopping, .waiting, nil: EmptyView()
                    }
                }.padding(16).padding(.top, 16).frame(maxWidth: .infinity, alignment: .leading)
            }
        }
        .foregroundStyle(Theme.text).presentationBackground(Theme.surface)
        .presentationDetents([.height(220), .medium]).presentationDragIndicator(.visible)
        .accessibilityIdentifier("helper-sheet")
    }
}
