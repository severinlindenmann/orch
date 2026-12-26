import SwiftUI

/// "Sorted for you" under one of this phone's General texts (ORCH-3430, the dashboard's ORCH-3060 draft A): one quiet
/// line says where it went and why, with Move; when orch is not sure, one "Where does this go?" card instead. A Move
/// shows at once with the answers' Undo (ORCH-3434) and is sent when the window ends.
struct SortedUnder: View {
    @Environment(AppModel.self) private var model
    let item: ConvItem
    let sorted: SortedLine
    let workspace: String
    /// An earlier day: read only.
    var readOnly = false
    @State private var picking = false

    var body: some View {
        Group {
            if let m = model.move(for: item) {
                moveState(m)
            } else if let card = SortedRules.card(sorted), !readOnly {
                unsureCard(card)
            } else if let line = SortedRules.line(sorted) {
                lineRow(line)
            }
        }
        .frame(maxWidth: .infinity, alignment: .trailing)
        .sheet(isPresented: $picking) {
            MoveSheet(sorted: sorted, topics: topics) { to, label in
                picking = false
                model.chooseMove(item, workspace: workspace, to: to, label: label)
            }
            .presentationDetents([.medium, .large])
        }
    }

    /// The workspace's open topics the phone knows (newest work first), for the Move sheet.
    private var topics: [(ticket: String, key: String?, title: String)] {
        model.tickets.filter { $0.workspace == workspace && $0.ticket != nil && $0.status != .done }
            .sorted { $0.at > $1.at }
            .map { ($0.ticket!, $0.key, $0.displayTitle) }
    }

    private func lineRow(_ line: String) -> some View {
        HStack(spacing: 6) {
            Text(line).themeFont(12).foregroundStyle(Theme.muted).lineLimit(2).multilineTextAlignment(.trailing)
                .accessibilityIdentifier("sorted-line-\(item.id)")
            if sorted.bestGuess == true {
                Text("best guess").themeFont(11, .semibold).foregroundStyle(Theme.brand).padding(.horizontal, 8).padding(.vertical, 3)
                    .overlay(Capsule(style: .continuous).stroke(Theme.brand.opacity(0.6)))
                    .accessibilityLabel("Best guess: orch was not fully sure. Check it, or Move it.")
            }
            if !readOnly && SortedRules.showsMove(sorted) {
                Button { picking = true } label: {
                    Text("Move").themeFont(13, .semibold).foregroundStyle(Theme.brand).frame(minWidth: 44, minHeight: 44).contentShape(Rectangle())
                }.buttonStyle(PressStyle())
                    .accessibilityLabel("Move \(String(item.preview.prefix(40)))").accessibilityIdentifier("sorted-move-\(item.id)")
            }
        }.padding(.trailing, 4)
    }

    private func unsureCard(_ card: (note: String, options: [SortedPlace])) -> some View {
        VStack(alignment: .leading, spacing: 8) {
            Text("Where does this go?").themeFont(15, .semibold)
            Text(card.note).themeFont(13).foregroundStyle(Theme.muted)
            ForEach(Array(card.options.enumerated()), id: \.element.ticket) { i, o in
                pick(SortedRules.name(o), sub: o.key, to: o.ticket ?? "", primary: i == 0 && card.note != "orch is not sure")
            }
            pick("New ticket", sub: nil, to: "new", primary: false)
            pick("Keep in General chat", sub: nil, to: "chat", primary: false)
        }
        .padding(12).frame(maxWidth: 320, alignment: .leading)
        .themeCard()
        .accessibilityElement(children: .contain).accessibilityIdentifier("sorted-card-\(item.id)")
    }

    private func pick(_ label: String, sub: String?, to: String, primary: Bool) -> some View {
        Button { model.chooseMove(item, workspace: workspace, to: to, label: label) } label: {
            HStack(spacing: 6) {
                Text(label).themeFont(14, .semibold).lineLimit(1)
                if let sub { Text(sub).themeFont(12).foregroundStyle(primary ? Theme.onBrand : Theme.muted) }
                Spacer(minLength: 0)
            }
            .foregroundStyle(primary ? Theme.onBrand : Theme.text)
            .padding(.horizontal, 12).frame(minHeight: 44)
            .background(primary ? Theme.brand : Theme.surface3, in: RoundedRectangle(cornerRadius: Theme.Radius.m, style: .continuous))
        }.buttonStyle(PressStyle()).accessibilityIdentifier("sorted-pick-\(item.id)-\(to)")
    }

    @ViewBuilder private func moveState(_ m: AppModel.PendingMove) -> some View {
        let said = SortedRules.movedText(to: m.to, label: m.label)
        switch m.phase {
        case .chosen:
            VStack(alignment: .trailing, spacing: 0) {
                Text(said).themeFont(12, .semibold).foregroundStyle(Theme.text)
                UndoCountdown(answer: said, seconds: undoSeconds, start: m.at, undoId: "sorted-undo-\(item.id)") { model.undoMove(item.id) }
                    .frame(maxWidth: 260)
            }
        case .sending, .sent:
            Text("\(said)…").themeFont(12).foregroundStyle(Theme.muted).accessibilityIdentifier("sorted-moving-\(item.id)")
        case .failed:
            HStack(spacing: 6) {
                Text("Not moved").themeFont(12, .semibold).foregroundStyle(Theme.danger)
                Button { Task { await model.sendChosenMove(item.id) } } label: {
                    Text("Try again").themeFont(13, .semibold).foregroundStyle(Theme.brand).frame(minWidth: 44, minHeight: 44)
                }.buttonStyle(PressStyle()).accessibilityIdentifier("sorted-retry-\(item.id)")
            }
        }
    }

    private var undoSeconds: Double {
        Double(model.undoDelay.components.seconds) + Double(model.undoDelay.components.attoseconds) / 1e18
    }
}

/// "Move to": orch's best tickets for the text first, then the workspace's other open topics (search narrows them),
/// New ticket, and Keep in General chat when it is on a ticket now. The dashboard's picker, as a sheet from the bottom.
struct MoveSheet: View {
    let sorted: SortedLine
    let topics: [(ticket: String, key: String?, title: String)]
    var onPick: (_ to: String, _ label: String) -> Void
    @State private var query = ""
    @Environment(\.dismiss) private var dismiss

    var body: some View {
        NavigationStack {
            List {
                let found = SortedRules.moveTargets(sorted, topics: topics, query: query)
                if !found.isEmpty {
                    Section(query.isEmpty ? "Suggested" : "Tickets") {
                        ForEach(found, id: \.ticket) { p in
                            row(SortedRules.name(p), sub: p.key, to: p.ticket ?? "")
                        }
                    }
                } else if !query.isEmpty {
                    Text("Nothing matches. Try another word.").themeFont(14).foregroundStyle(Theme.muted)
                }
                Section {
                    row("New ticket", sub: "Make a ticket from it", to: "new")
                    if sorted.where.isTicket {
                        row("Keep in General chat", sub: "Take it off \(sorted.where.key ?? "the ticket")", to: "chat")
                    }
                }
            }
            .searchable(text: $query, prompt: "Search tickets")
            .navigationTitle("Move to").navigationBarTitleDisplayMode(.inline)
            .toolbar { ToolbarItem(placement: .cancellationAction) { Button("Cancel") { dismiss() } } }
        }
        .accessibilityIdentifier("move-sheet")
    }

    private func row(_ label: String, sub: String?, to: String) -> some View {
        Button { onPick(to, label) } label: {
            VStack(alignment: .leading, spacing: 2) {
                Text(label).themeFont(15, .semibold).foregroundStyle(Theme.text)
                if let sub { Text(sub).themeFont(12).foregroundStyle(Theme.muted) }
            }.frame(maxWidth: .infinity, minHeight: 44, alignment: .leading).contentShape(Rectangle())
        }.accessibilityIdentifier("move-to-\(to)")
    }
}
