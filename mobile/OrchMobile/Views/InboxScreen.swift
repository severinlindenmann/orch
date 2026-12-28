import SwiftUI
import UIKit
import UniformTypeIdentifiers

/// The Inbox tab (ORCH-4005, look M: the owner's pick on ORCH-3997). Drops grouped as cards with big tiles (draft B),
/// the proposal line with how sure and one reason (draft C), ONE main button that names the ticket ("Put all 4 on
/// ORCH-412 Kitchen offer Meier"), Other ticket and New ticket, Delete in the "…" menu, Undo after each action. Tap a tile
/// to pick part of a drop ("3 of 4 selected"); a bar above the tab bar then names the ticket. "+" drops from the gallery,
/// camera, files or a voice note.
struct InboxScreen: View {
    @Environment(\.dynamicTypeSize) private var typeSize
    @Environment(AppModel.self) private var model
    @AppStorage("inboxWorkspace") private var chosenWorkspace = ""
    @AppStorage("inboxSaidNothingIsRead") private var saidNothingIsRead = false
    /// batch -> the items picked in that drop (empty = none picked: the main button means all waiting items).
    @State private var picked: [String: Set<String>] = [:]
    @State private var adding = false
    @State private var recording = false
    @State private var choosing: Choice?
    @State private var opened: Opened?

    struct Choice: Identifiable { let id = UUID(); let kind: Kind; let items: [String]; let suggestion: String
        enum Kind { case other, new } }
    struct Opened: Identifiable { let item: InboxSnapshot.Item; let group: InboxSnapshot.Group; var id: String { item.id } }

    private var workspace: String? {
        let all = model.inboxWorkspaces
        return all.first { $0.id == chosenWorkspace }?.id ?? all.first?.id
    }

    var body: some View {
        NavigationStack {
            ScrollView {
                LazyVStack(alignment: .leading, spacing: 14) {
                    header
                    if let ws = workspace { content(ws) } else if model.showsLoadingPlaceholder { notKnownYet } else { emptyState }
                }
                .padding(.horizontal, 16).padding(.bottom, 24)
            }
            .scrollDismissesKeyboard(.interactively)
            .background(Theme.bg.ignoresSafeArea())
            .safeAreaInset(edge: .bottom, spacing: 0) { bottomBar }
            .toolbar(.hidden, for: .navigationBar)
            .refreshable { await model.loadInboxIfOld(now: .distantFuture) }
            .task { await model.loadInboxIfOld() }
            .sheet(isPresented: $adding) {
                MediaPicker(forAnswer: true) { selection in
                    adding = false
                    guard case .files(let drafts, let caption) = selection, let ws = workspace else { return }
                    let files = drafts.map { (url: $0.url, name: $0.name, type: Self.uti($0.mime, name: $0.name)) }
                    model.dropIntoInbox(files: files, text: caption, workspace: ws)
                }
                .presentationDetents([.height(220), .large])
            }
            .sheet(isPresented: $recording) {
                InboxVoiceSheet { url, seconds in
                    recording = false
                    guard let url, let ws = workspace else { return }
                    model.dropIntoInbox(files: [(url: url, name: "Voice note.m4a", type: "com.apple.m4a-audio")], text: nil, workspace: ws, voice: [0: seconds])
                }
                .presentationDetents([.height(300)])
            }
            .sheet(item: $choosing) { c in choiceSheet(c) }
            .sheet(item: $opened) { o in InboxItemSheet(item: o.item, group: o.group, workspace: workspace ?? "") }
            .task(id: workspace.flatMap { model.inboxSnapshots[$0]?.view.rev }) { model.tidyInboxPending() }
        }
        .accessibilityIdentifier("inbox-screen")
    }

    // MARK: Header

    private var header: some View {
        HStack(alignment: .center, spacing: 12) {
            VStack(alignment: .leading, spacing: 2) {
                ScreenTitle("Inbox").accessibilityAddTraits(.isHeader)
                if model.inboxWorkspaces.count > 1, let ws = workspace {
                    Menu {
                        ForEach(model.inboxWorkspaces, id: \.id) { w in
                            Button(w.name) { chosenWorkspace = w.id; picked = [:] }
                        }
                    } label: {
                        HStack(spacing: 4) {
                            Text(model.inboxWorkspaces.first { $0.id == ws }?.name ?? "").themeFont(15)
                            Image(systemName: "chevron.down").font(.system(size: 12, weight: .semibold))
                        }.foregroundStyle(Theme.muted)
                    }.accessibilityIdentifier("inbox-workspace")
                }
            }
            Spacer()
            Menu {
                Button { adding = true } label: { Label("Photo, camera or file", systemImage: "photo.on.rectangle") }
                Button { recording = true } label: { Label("Voice note", systemImage: "mic") }
            } label: {
                Image(systemName: "plus").font(.system(size: 22, weight: .medium)).foregroundStyle(Theme.text)
                    .frame(width: 52, height: 52).background(Theme.surface3, in: Circle())
            }
            .accessibilityLabel("Add to the Inbox").accessibilityIdentifier("inbox-add")
            .disabled(workspace == nil)
        }
        .padding(.top, 12)
    }

    // MARK: Content

    @ViewBuilder private func content(_ ws: String) -> some View {
        let view = model.inboxView(ws)
        if !saidNothingIsRead, view?.groups.isEmpty == false || !model.inboxLocalDrops.isEmpty {
            HStack(alignment: .top, spacing: 10) {
                Image(systemName: "lock").foregroundStyle(Theme.muted)
                Text("Nothing here is read by a helper until you put it on a ticket.").themeFont(14).foregroundStyle(Theme.muted)
                Spacer(minLength: 0)
                Button("Got it") { saidNothingIsRead = true }.themeFont(14, .semibold).foregroundStyle(Theme.brand)
                    .accessibilityIdentifier("inbox-got-it")
            }
            .padding(12).themeCard()
        }
        if let view, let strip = InboxRules.strip(view) { stripRow(strip, view: view, ws: ws) }
        ForEach(model.inboxLocalDrops.filter { ($0.drop.workspace ?? ws) == ws }, id: \.drop.id) { d in localCard(d.drop, d.state) }
        if let view {
            let parts = InboxRules.split(view)
            if parts.waiting.isEmpty && model.inboxLocalDrops.isEmpty { emptyState }
            ForEach(parts.waiting) { g in dropCard(g, ws: ws) }
            if !parts.put.isEmpty {
                Text("Put today").themeFont(15).foregroundStyle(Theme.muted).padding(.top, 6)
                VStack(spacing: 0) {
                    ForEach(parts.put.flatMap { g in g.items.map { (g, $0) } }, id: \.1.id) { g, it in putRow(it, group: g) }
                }.themeCard()
            }
            if let more = view.more { Text("\(more) more on the computer").themeFont(13).foregroundStyle(Theme.muted) }
            if let at = model.inboxSnapshots[ws]?.receivedAt, let d = ISO8601DateFormatter().date(from: at), let words = InboxRules.staleWords(receivedAt: d) {
                Text(words).themeFont(13).foregroundStyle(Theme.muted).accessibilityIdentifier("inbox-stale")
            }
        } else if model.inboxLocalDrops.isEmpty, model.showsLoadingPlaceholder {
            notKnownYet
        } else if model.inboxLocalDrops.isEmpty {
            emptyState
        }
    }

    /// Before the first load came: the reason with Try again when it failed, else a spinner; never "Nothing waiting".
    @ViewBuilder private var notKnownYet: some View {
        ModelMessage()
        if model.message == nil { ProgressView().frame(maxWidth: .infinity).padding(.vertical, 48) }
    }

    private var emptyState: some View {
        VStack(spacing: 10) {
            Image(systemName: "tray").font(.system(size: 34)).foregroundStyle(Theme.muted)
            Text("Nothing waiting").themeFont(17, .semibold)
            Text("Share from any app with Send to orch, or press +.").themeFont(15).foregroundStyle(Theme.muted).multilineTextAlignment(.center)
        }
        .frame(maxWidth: .infinity).padding(.vertical, 48)
        .accessibilityElement(children: .combine).accessibilityIdentifier("inbox-empty")
    }

    private func stripRow(_ words: String, view: InboxSnapshot, ws: String) -> some View {
        HStack(spacing: 10) {
            Text(words).themeFont(14).foregroundStyle(Theme.text)
            Spacer(minLength: 0)
            if let ids = view.byItself, !ids.isEmpty {
                Button("Undo") { model.chooseInboxNow(InboxAction(do: .back, items: Array(ids.prefix(InboxRules.maxItems))), workspace: ws, words: "Taken back into the Inbox") }
                    .themeFont(14, .semibold).foregroundStyle(Theme.brand).frame(minHeight: 44)
                    .accessibilityLabel("Undo: take them back into the Inbox").accessibilityIdentifier("inbox-strip-undo")
            }
        }
        .padding(.horizontal, 12).padding(.vertical, 4).themeCard()
        .accessibilityIdentifier("inbox-strip")
    }

    // MARK: A drop still on this phone

    private func localCard(_ d: SharedDrop, _ st: SharedDropState) -> some View {
        HStack(spacing: 12) {
            Image(systemName: d.files.isEmpty ? "text.alignleft" : "photo.on.rectangle").font(.system(size: 22)).foregroundStyle(Theme.muted)
                .frame(width: 56, height: 56).background(Theme.surface3, in: RoundedRectangle(cornerRadius: 10, style: .continuous))
            VStack(alignment: .leading, spacing: 3) {
                Text(Self.localTitle(d)).themeFont(17, .semibold)
                Text(d.ticketLabel.map { "For " + $0 } ?? "Inbox only").themeFont(14).foregroundStyle(Theme.muted).lineLimit(1)
            }
            Spacer(minLength: 0)
            Label(st.phase.words, systemImage: st.phase == .couldNotSend ? "exclamationmark.triangle" : "arrow.up")
                .themeFont(13).foregroundStyle(st.phase == .couldNotSend ? Theme.warn : Theme.muted)
        }
        .padding(14)
        .overlay(RoundedRectangle(cornerRadius: Theme.Radius.m, style: .continuous).strokeBorder(Theme.borderStrong, style: StrokeStyle(lineWidth: 1, dash: [5, 4])))
        .accessibilityElement(children: .combine).accessibilityIdentifier("inbox-local-\(d.id)")
    }

    static func localTitle(_ d: SharedDrop) -> String {
        let items = d.files.map { f -> InboxSnapshot.Item in
            InboxSnapshot.Item(id: f.file, kind: f.kind == "voice" ? "voice" : f.type.contains("image") || f.type.hasPrefix("public.heic") || f.type.hasPrefix("public.jpeg") || f.type.hasPrefix("public.png") ? "picture" : "file", where: "waiting")
        } + (d.text == nil ? [] : [InboxSnapshot.Item(id: "text", kind: "text", where: "waiting")])
        return InboxRules.title(items)
    }

    // MARK: A drop in the workspace

    private func dropCard(_ g: InboxSnapshot.Group, ws: String) -> some View {
        let waiting = g.items.filter(\.waiting)
        let sel = picked[g.batch].map { $0.intersection(waiting.map(\.id)) } ?? []
        let pictures = waiting.filter { $0.kind == "picture" }
        let rows = waiting.filter { $0.kind != "picture" }
        let refusal = model.inboxRefusal(ws, items: Set(g.items.map(\.id)))
        return VStack(alignment: .leading, spacing: 12) {
            // very large letters: under each other, else "workspace" broke in the middle of the word
            let head = typeSize.isAccessibilitySize ? AnyLayout(VStackLayout(alignment: .leading, spacing: 6)) : AnyLayout(HStackLayout(alignment: .firstTextBaseline))
            head {
                VStack(alignment: .leading, spacing: 3) {
                    Text(InboxRules.title(waiting)).themeFont(19, .semibold)
                    Text([Self.time(g.cameAt), InboxRules.from(g)].joined(separator: " · ")).themeFont(15).foregroundStyle(Theme.muted)
                    if !sel.isEmpty {
                        Text(InboxRules.selectedWords(sel.count, of: waiting.count)).themeFont(15, .semibold).foregroundStyle(Theme.brand)
                            .accessibilityIdentifier("inbox-selected-\(g.batch)")
                    }
                }
                if !typeSize.isAccessibilitySize { Spacer(minLength: 8) }
                if g.mine == true { Label("In the workspace", systemImage: "checkmark").themeFont(13).foregroundStyle(Theme.brand) }
            }
            if !pictures.isEmpty {
                LazyVGrid(columns: Array(repeating: GridItem(.flexible(), spacing: 8), count: 3), spacing: 8) {
                    ForEach(pictures) { it in tile(it, group: g, selected: sel.contains(it.id)) }
                }
            }
            ForEach(rows) { it in row(it, group: g, selected: sel.contains(it.id)) }
            if let more = g.itemsMore { Text("\(more) more in this drop on the computer").themeFont(13).foregroundStyle(Theme.muted) }
            Divider().overlay(Theme.border)
            proposal(g)
            if let refusal {
                HStack(alignment: .top, spacing: 8) {
                    Image(systemName: "exclamationmark.triangle").foregroundStyle(Theme.warn)
                    Text(refusal.words + " · " + (refusal.refusal ?? "Not done.")).themeFont(14).foregroundStyle(Theme.text)
                    Spacer(minLength: 0)
                    Button { model.closeInboxRefusal(refusal.clientId) } label: { Image(systemName: "xmark").frame(width: 44, height: 44) }
                        .accessibilityLabel("Close").foregroundStyle(Theme.muted)
                }
                .accessibilityElement(children: .contain).accessibilityIdentifier("inbox-refusal")
            }
            // items picked: only the bar at the bottom has buttons (ORCH-6362)
            if pickedNow == nil { actions(g, ws: ws, items: waiting.map(\.id)) }
        }
        .padding(16).themeCard(Theme.Radius.l)
        .accessibilityElement(children: .contain).accessibilityIdentifier("inbox-drop-\(g.batch)")
    }

    private func toggle(_ it: InboxSnapshot.Item, in g: InboxSnapshot.Group) {
        var s = picked[g.batch] ?? []
        if s.contains(it.id) { s.remove(it.id) } else { s.insert(it.id) }
        picked = [g.batch: s].filter { !$0.value.isEmpty }   // one drop at a time
        model.haptic(.tick)
    }

    private func tile(_ it: InboxSnapshot.Item, group g: InboxSnapshot.Group, selected: Bool) -> some View {
        let any = !(picked[g.batch] ?? []).isEmpty
        return Button { toggle(it, in: g) } label: {
            ZStack(alignment: .topLeading) {
                InboxPicture(item: it, group: g).aspectRatio(1, contentMode: .fill).clipped()
                if selected {
                    Image(systemName: "checkmark").font(.system(size: 14, weight: .bold)).foregroundStyle(Theme.onBrand)
                        .frame(width: 28, height: 28).background(Theme.brand, in: Circle()).padding(6)
                }
            }
            .clipShape(RoundedRectangle(cornerRadius: 10, style: .continuous))
            .overlay(RoundedRectangle(cornerRadius: 10, style: .continuous)
                .strokeBorder(selected ? Theme.brand : (any ? Theme.borderStrong : Theme.border), lineWidth: selected ? 3 : 1))
        }
        .buttonStyle(PressStyle())
        .accessibilityLabel(InboxRules.name(it)).accessibilityAddTraits(selected ? .isSelected : [])
        .accessibilityHint(selected ? "Tap to leave it out" : "Tap to pick it")
        .accessibilityIdentifier("inbox-tile-\(it.id)")
        .overlay(alignment: .topTrailing) { openButton(it, group: g) }
    }

    private func row(_ it: InboxSnapshot.Item, group g: InboxSnapshot.Group, selected: Bool) -> some View {
        Button { toggle(it, in: g) } label: {
            HStack(alignment: .center, spacing: 12) {
                ZStack {
                    Circle().fill(selected ? Theme.brand : Theme.surface3).frame(width: 40, height: 40)
                    Image(systemName: selected ? "checkmark" : Self.icon(it)).foregroundStyle(selected ? Theme.onBrand : Theme.muted)
                }
                VStack(alignment: .leading, spacing: 2) {
                    Text(InboxRules.name(it)).themeFont(16, .semibold).lineLimit(1)
                    if it.kind == "voice" || it.kind == "file", let w = it.words { Text(w).themeFont(15).foregroundStyle(Theme.muted).lineLimit(2) }
                    else if let d = InboxRules.details(it.meta, voice: it.kind == "voice").first { Text(d).themeFont(14).foregroundStyle(Theme.muted) }
                }
                Spacer(minLength: 44)
            }
            .padding(10).frame(maxWidth: .infinity, alignment: .leading)
            .overlay(RoundedRectangle(cornerRadius: 10, style: .continuous).strokeBorder(selected ? Theme.brand : Theme.border, lineWidth: selected ? 2 : 1))
        }
        .buttonStyle(PressStyle())
        .accessibilityLabel(InboxRules.name(it)).accessibilityAddTraits(selected ? .isSelected : [])
        .accessibilityIdentifier("inbox-row-\(it.id)")
        .overlay(alignment: .trailing) { openButton(it, group: g).padding(.trailing, 4) }
    }

    private func openButton(_ it: InboxSnapshot.Item, group g: InboxSnapshot.Group) -> some View {
        Button { opened = Opened(item: it, group: g) } label: {
            Image(systemName: "arrow.up.left.and.arrow.down.right").font(.system(size: 13, weight: .semibold)).foregroundStyle(Theme.text)
                .frame(width: 32, height: 32).background(Theme.bg.opacity(0.85), in: RoundedRectangle(cornerRadius: 8, style: .continuous))
                .frame(width: 44, height: 44).contentShape(Rectangle())
        }
        .buttonStyle(PressStyle())
        .accessibilityLabel("Open " + InboxRules.name(it)).accessibilityIdentifier("inbox-open-\(it.id)")
    }

    @ViewBuilder private func proposal(_ g: InboxSnapshot.Group) -> some View {
        if let p = g.proposal {
            VStack(alignment: .leading, spacing: 6) {
                if let t = p.ticket {
                    (Text(t.key.map { $0 + " " } ?? "").foregroundStyle(Theme.brand) + Text(t.title)).themeFont(19, .semibold)
                        .fixedSize(horizontal: false, vertical: true)
                    if let sure = InboxRules.sure(p) {
                        HStack(spacing: 10) {
                            ProgressView(value: Double(p.sure ?? 0), total: 100).tint(Theme.brand).frame(width: 110)
                            Text(sure).themeFont(15).foregroundStyle(Theme.muted)
                        }.accessibilityElement(children: .combine)
                    }
                } else {
                    Text("Proposed: New ticket").themeFont(17, .semibold)
                }
                Text(p.why).themeFont(15).foregroundStyle(Theme.muted).fixedSize(horizontal: false, vertical: true)
            }
        } else {
            Text(g.items.allSatisfy { $0.kind == "picture" } ? "A picture without words gives orch nothing to go on." : "orch has not proposed a ticket for this yet.")
                .themeFont(15).foregroundStyle(Theme.muted)
        }
    }

    private func actions(_ g: InboxSnapshot.Group, ws: String, items: [String]) -> some View {
        let main = InboxRules.main(g)
        let suggestion = Self.suggestedTitle(g)
        return VStack(spacing: 10) {
            if let main, let t = g.proposal?.ticket {
                Button { put(items, on: t, ws: ws, batch: g.batch) } label: { Text(main).multilineTextAlignment(.center) }
                    .buttonStyle(PrimaryButtonStyle()).accessibilityIdentifier("inbox-main-\(g.batch)")
            } else if main != nil {
                Button { choosing = Choice(kind: .new, items: items, suggestion: suggestion) } label: { Text("New ticket") }
                    .buttonStyle(PrimaryButtonStyle()).accessibilityIdentifier("inbox-main-\(g.batch)")
            } else {
                Button { choosing = Choice(kind: .other, items: items, suggestion: suggestion) } label: { Text("Put on…") }
                    .buttonStyle(PrimaryButtonStyle()).accessibilityIdentifier("inbox-main-\(g.batch)")
            }
            HStack(spacing: 10) {
                if g.proposal != nil || main == nil {
                    Button("Other ticket") { choosing = Choice(kind: .other, items: items, suggestion: suggestion) }
                        .buttonStyle(SecondaryButtonStyle()).accessibilityIdentifier("inbox-other-\(g.batch)")
                }
                if main != "New ticket" {
                    Button("New ticket") { choosing = Choice(kind: .new, items: items, suggestion: suggestion) }
                        .buttonStyle(SecondaryButtonStyle()).accessibilityIdentifier("inbox-new-\(g.batch)")
                }
                Menu { deleteButton(items, ws: ws, batch: g.batch) } label: { moreIcon }
                .accessibilityLabel("More").accessibilityIdentifier("inbox-more-\(g.batch)")
            }
        }
    }

    private var moreIcon: some View {
        Image(systemName: "ellipsis").font(.system(size: 18, weight: .semibold)).foregroundStyle(Theme.text)
            .frame(width: 46, height: 46).overlay(Circle().stroke(Theme.borderStrong))
    }

    private func deleteButton(_ items: [String], ws: String, batch: String) -> some View {
        Button(role: .destructive) {
            model.chooseInbox(InboxAction(do: .delete, items: items), workspace: ws, words: items.count == 1 ? "Deleted" : "Deleted \(items.count)")
            picked[batch] = nil
        } label: { Label(items.count == 1 ? "Delete" : "Delete \(items.count)", systemImage: "trash") }
    }

    private func put(_ items: [String], on t: InboxSnapshot.TicketRef, ws: String, batch: String?) {
        let n = items.count
        model.chooseInbox(InboxAction(do: .put, items: items, ticket: t.id), workspace: ws,
                          words: "Put \(n == 1 ? "" : "\(n) ")on " + t.label, target: t)
        if let batch { picked[batch] = nil } else { picked = [:] }
    }

    private func putRow(_ it: InboxSnapshot.Item, group g: InboxSnapshot.Group) -> some View {
        HStack(spacing: 12) {
            InboxPicture(item: it, group: g).frame(width: 52, height: 52).clipShape(RoundedRectangle(cornerRadius: 8, style: .continuous))
            VStack(alignment: .leading, spacing: 2) {
                Text(InboxRules.name(it)).themeFont(16, .semibold).lineLimit(1)
                if let on = InboxRules.onTicket(it) { Text(on).themeFont(14).foregroundStyle(Theme.muted) }
            }
            Spacer(minLength: 0)
            Label("In the workspace", systemImage: "checkmark").labelStyle(.titleAndIcon).themeFont(12).foregroundStyle(Theme.brand)
        }
        .padding(12)
        .accessibilityElement(children: .combine).accessibilityIdentifier("inbox-put-\(it.id)")
    }

    // MARK: Bars above the tab bar

    /// The picked items that still wait; nil as well when the computer put them away meanwhile (ORCH-6362).
    private var pickedNow: (String, InboxSnapshot.Group, [String])? {
        guard let ws = workspace, let first = picked.first, let g = model.inboxView(ws)?.groups.first(where: { $0.batch == first.key }) else { return nil }
        let items = g.items.filter { $0.waiting && first.value.contains($0.id) }.map(\.id)
        return items.isEmpty ? nil : (ws, g, items)
    }

    @ViewBuilder private var bottomBar: some View {
        if let (ws, g, items) = pickedNow {
            let batch = g.batch
            let suggestion = Self.suggestedTitle(g)
            VStack(alignment: .leading, spacing: 4) {
                HStack(spacing: 10) {
                    Text(InboxRules.pickedWords(items.count, for: g.proposal?.ticket)).themeFont(13).foregroundStyle(Theme.muted)
                        .lineLimit(typeSize.isAccessibilitySize ? 3 : 1).accessibilityIdentifier("inbox-bar-words")
                    Spacer(minLength: 0)
                    // what the card offers for a whole drop stays possible for a part of it
                    Menu {
                        if InboxRules.barMain(g) != .new {
                            Button { choosing = Choice(kind: .new, items: items, suggestion: suggestion) } label: { Label("New ticket", systemImage: "plus") }
                        }
                        deleteButton(items, ws: ws, batch: batch)
                    } label: {
                        Image(systemName: "ellipsis").themeFont(16, .semibold).foregroundStyle(Theme.text).frame(width: 46, height: 44).contentShape(Rectangle())
                    }.accessibilityLabel("More").accessibilityIdentifier("inbox-bar-more")
                }
                HStack(spacing: 10) {
                    switch InboxRules.barMain(g) {
                    case .put(let t):
                        Button(InboxRules.barWords(count: items.count, target: t)) { put(items, on: t, ws: ws, batch: batch) }
                            .buttonStyle(PrimaryButtonStyle()).accessibilityIdentifier("inbox-bar-put")
                    case .new:
                        Button("New ticket") { choosing = Choice(kind: .new, items: items, suggestion: suggestion) }
                            .buttonStyle(PrimaryButtonStyle()).accessibilityIdentifier("inbox-bar-new")
                    case .choose:
                        Button(InboxRules.barWords(count: items.count, target: nil)) { choosing = Choice(kind: .other, items: items, suggestion: suggestion) }
                            .buttonStyle(PrimaryButtonStyle()).accessibilityIdentifier("inbox-bar-put")
                    }
                    if InboxRules.barMain(g) != .choose {
                        Button("Other ticket") { choosing = Choice(kind: .other, items: items, suggestion: suggestion) }
                            .buttonStyle(SecondaryButtonStyle()).accessibilityIdentifier("inbox-bar-other")
                    }
                    Button { picked = [:] } label: {
                        Image(systemName: "xmark").font(.system(size: 17, weight: .semibold)).frame(width: 46, height: 46)
                            .overlay(Circle().stroke(Theme.borderStrong))
                    }
                    .buttonStyle(PressStyle()).accessibilityLabel("Clear the selection").accessibilityIdentifier("inbox-bar-clear")
                }
            }
            .padding(12).background(Theme.surface2, in: RoundedRectangle(cornerRadius: Theme.Radius.l, style: .continuous))
            .overlay(RoundedRectangle(cornerRadius: Theme.Radius.l, style: .continuous).stroke(Theme.border))
            .padding(.horizontal, 12).padding(.bottom, 8)
        } else {
            TimelineView(.periodic(from: .now, by: 1)) { ctx in doneBar(now: ctx.date) }
        }
    }

    @ViewBuilder private func doneBar(now: Date) -> some View {
        if let ws = workspace, let p = model.inboxPending.last(where: { p in
            p.workspace == ws && p.action.do != .load && p.phase != .refused
                && (p.phase == .chosen || p.phase == .sending || p.phase == .failed || now.timeIntervalSince(p.at) < 8)
                && model.inboxSnapshots[ws].flatMap { InboxRules.answer($0.view, clientId: p.clientId) } == nil
        }) {
            HStack(spacing: 12) {
                VStack(alignment: .leading, spacing: 2) {
                    Text(p.words).themeFont(17, .semibold).lineLimit(2)
                    Text(p.phase == .failed ? "Not sent. Try again." : Self.resultLine(p)).themeFont(14).foregroundStyle(p.phase == .failed ? Theme.warn : Theme.muted)
                }
                Spacer(minLength: 0)
                if p.phase == .failed {
                    Button("Try again") { Task { await model.sendInbox(p.clientId) } }.buttonStyle(SecondaryButtonStyle()).frame(width: 120)
                } else if p.canUndo {
                    Button("Undo") { model.undoInbox(p.clientId) }.buttonStyle(SecondaryButtonStyle()).frame(width: 100)
                        .accessibilityIdentifier("inbox-undo")
                }
            }
            .padding(14).background(Theme.surface2, in: RoundedRectangle(cornerRadius: Theme.Radius.l, style: .continuous))
            .overlay(RoundedRectangle(cornerRadius: Theme.Radius.l, style: .continuous).stroke(Theme.border))
            .padding(.horizontal, 12).padding(.bottom, 8)
            .accessibilityElement(children: .contain).accessibilityIdentifier("inbox-done-bar")
        }
    }

    private static func resultLine(_ p: InboxPending) -> String {
        let n = p.action.items?.count ?? 0
        if p.phase == .chosen || p.phase == .sending { return "Sending…" }   // not there yet: never said before it is true
        switch p.action.do {
        case .put, .new: return "One note with \(n) item\(n == 1 ? "" : "s") · In the workspace"
        case .delete: return "In the bin for 7 days"
        default: return "In the workspace"
        }
    }

    // MARK: Sheets

    @ViewBuilder private func choiceSheet(_ c: Choice) -> some View {
        if let ws = workspace {
            switch c.kind {
            case .other:
                InboxTicketPicker(tickets: model.inboxTickets(ws)) { t in
                    choosing = nil
                    put(c.items, on: t, ws: ws, batch: nil)
                }
                .presentationDetents([.medium, .large])
            case .new:
                InboxNewTicketSheet(suggestion: c.suggestion, count: c.items.count) { title in
                    choosing = nil
                    let words = "New ticket" + (title.isEmpty ? "" : ": " + title)
                    model.chooseInbox(InboxAction(do: .new, items: c.items, title: title.isEmpty ? nil : String(title.prefix(120))), workspace: ws, words: words)
                    picked = [:]
                }
                .presentationDetents([.height(280)])
            }
        }
    }

    // MARK: Small parts

    static func suggestedTitle(_ g: InboxSnapshot.Group) -> String {
        g.items.first { $0.kind == "text" }?.words.map { String($0.prefix(80)) } ?? InboxRules.title(g.items.filter(\.waiting))
    }

    static func icon(_ it: InboxSnapshot.Item) -> String {
        switch it.kind { case "voice": "mic"; case "text": "text.alignleft"; case "picture": "photo"; default: it.secret == true ? "lock" : "doc" }
    }

    static func time(_ iso: String) -> String {
        guard let d = ISO8601DateFormatter().date(from: iso) else { return "" }
        let f = DateFormatter()
        f.dateFormat = Calendar.current.isDateInToday(d) ? "HH:mm" : "d MMM HH:mm"
        return f.string(from: d)
    }

    static func uti(_ mime: String, name: String) -> String {
        if let t = UTType(mimeType: mime) { return t.identifier }
        if let t = UTType(filenameExtension: (name as NSString).pathExtension) { return t.identifier }
        return "public.data"
    }
}

/// One item's picture: the workspace's preview (a relay blob), else this phone's own preview of what it sent, else a tile
/// with its kind.
struct InboxPicture: View {
    let item: InboxSnapshot.Item
    let group: InboxSnapshot.Group
    var body: some View {
        if let t = item.thumb {
            BlobImage(id: t.blobId)
        } else if item.kind == "picture", group.mine == true, let name = item.name,
                  let img = UIImage(contentsOfFile: AppModel.inboxThumbURL(batch: group.batch, name: name).path) {
            Image(uiImage: img).resizable().scaledToFill()
        } else {
            ZStack {
                Theme.surface3
                VStack(spacing: 6) {
                    Image(systemName: InboxScreen.icon(item)).font(.system(size: 24)).foregroundStyle(Theme.muted)
                    Text(InboxRules.name(item)).themeFont(11).foregroundStyle(Theme.muted).lineLimit(2).multilineTextAlignment(.center).padding(.horizontal, 4)
                }.dynamicTypeSize(...DynamicTypeSize.accessibility1)   // a third of the screen: larger, a word broke in the middle
            }
        }
    }
}

/// An item opened: the picture big, then Time, Place and Camera (owner 11 Dec: metadata is kept and shown), its words.
struct InboxItemSheet: View {
    let item: InboxSnapshot.Item
    let group: InboxSnapshot.Group
    let workspace: String
    @Environment(\.dismiss) private var dismiss
    var body: some View {
        NavigationStack {
            ScrollView {
                VStack(alignment: .leading, spacing: 14) {
                    if item.kind == "picture" {
                        InboxPicture(item: item, group: group).aspectRatio(contentMode: .fit).frame(maxWidth: .infinity, minHeight: 240)
                            .clipShape(RoundedRectangle(cornerRadius: 12, style: .continuous))
                    }
                    Text(InboxRules.name(item)).themeFont(20, .semibold)
                    let details = InboxRules.details(item.meta, voice: item.kind == "voice")
                    if !details.isEmpty {
                        VStack(alignment: .leading, spacing: 6) {
                            ForEach(details, id: \.self) { Text($0).themeFont(15).foregroundStyle(Theme.muted) }
                        }.accessibilityIdentifier("inbox-item-details")
                    }
                    Text([InboxScreen.time(group.cameAt), InboxRules.from(group)].joined(separator: " · ")).themeFont(15).foregroundStyle(Theme.muted)
                    if let w = item.words, item.kind != "picture" { Text(w).themeFont(16).textSelection(.enabled) }
                    if item.kind == "file" || item.secret == true {
                        Text("Open it on the computer, in the Inbox.").themeFont(14).foregroundStyle(Theme.muted)
                    }
                    if let on = InboxRules.onTicket(item) { Text(on).themeFont(15, .semibold).foregroundStyle(Theme.brand) }
                }
                .padding(16)
            }
            .background(Theme.bg.ignoresSafeArea())
            .safeAreaInset(edge: .top, spacing: 0) {
                HStack { Spacer(); ShellCloseButton { dismiss() } }.padding(.horizontal, 16).padding(.top, 12).background(Theme.bg)
            }
        }
        .presentationDetents([.large])
        .accessibilityIdentifier("inbox-item-sheet")
    }
}

/// Other ticket: the open tickets this phone knows, newest work first, with a search.
struct InboxTicketPicker: View {
    let tickets: [InboxSnapshot.TicketRef]
    let onPick: (InboxSnapshot.TicketRef) -> Void
    @Environment(\.dismiss) private var dismiss
    @State private var query = ""
    private var shown: [InboxSnapshot.TicketRef] {
        let words = SearchWords(query)
        return words.isEmpty ? Array(tickets.prefix(30)) : tickets.filter { words.match($0.label) }
    }
    var body: some View {
        NavigationStack {
            List(shown, id: \.id) { t in
                Button { onPick(t) } label: {
                    HStack(spacing: 8) {
                        if let k = t.key { Text(k).themeFont(15, .semibold).foregroundStyle(Theme.brand) }
                        Text(t.title).themeFont(15).foregroundStyle(Theme.text).lineLimit(2)
                    }.frame(minHeight: 44)
                }
                .listRowBackground(Theme.surface)
                .accessibilityIdentifier("inbox-pick-\(t.id)")
            }
            .overlay { if shown.isEmpty { Text("No open ticket found").themeFont(15).foregroundStyle(Theme.muted) } }
            .scrollContentBackground(.hidden).background(Theme.bg)
            .searchable(text: $query, prompt: "Find a ticket")
            .navigationTitle("Put on").navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .topBarTrailing) {
                    Button { dismiss() } label: { Image(systemName: "xmark") }.accessibilityLabel("Close")
                }
            }
        }
    }
}

/// New ticket: its title, proposed from the drop; the person may change it.
struct InboxNewTicketSheet: View {
    let suggestion: String
    let count: Int
    let onMake: (String) -> Void
    @State private var title = ""
    @FocusState private var focused: Bool
    @Environment(\.dismiss) private var dismiss
    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            HStack { Text("New ticket").themeFont(20, .semibold); Spacer(); ShellCloseButton { dismiss() } }
            Text(count == 1 ? "Made from 1 item." : "Made from \(count) items, as one note.").themeFont(15).foregroundStyle(Theme.muted)
            TextField("Title", text: $title, axis: .vertical).lineLimit(1...3).themeFont(17)
                .padding(12).background(Theme.surface2, in: RoundedRectangle(cornerRadius: 10, style: .continuous))
                .focused($focused).accessibilityIdentifier("inbox-new-title")
            Button("Make the ticket") { onMake(title.trimmingCharacters(in: .whitespacesAndNewlines).components(separatedBy: .newlines).joined(separator: " ")) }
                .buttonStyle(PrimaryButtonStyle()).accessibilityIdentifier("inbox-new-make")
        }
        .padding(20)
        .background(Theme.bg.ignoresSafeArea())
        .onAppear { title = suggestion; focused = true }
    }
}

/// "+" → Voice note: record, then it goes to the Inbox like a shared voice memo.
struct InboxVoiceSheet: View {
    let onDone: (URL?, Int) -> Void
    @State private var voice = ShareVoice()
    @State private var dir = FileManager.default.temporaryDirectory.appendingPathComponent("inbox-voice-" + UUID().uuidString, isDirectory: true)
    @Environment(\.dismiss) private var dismiss
    var body: some View {
        VStack(spacing: 18) {
            Text("Voice note").themeFont(20, .semibold)
            switch voice.phase {
            case .unavailable:
                Text("orch may not use the microphone. Allow it in Settings.").themeFont(15).foregroundStyle(Theme.muted).multilineTextAlignment(.center)
            case .recording:
                Text(String(format: "%d:%02d", voice.seconds / 60, voice.seconds % 60)).themeFont(28, .semibold, design: .monospaced)
                Button("Stop") { voice.stop() }.buttonStyle(PrimaryButtonStyle()).accessibilityIdentifier("inbox-voice-stop")
            case .recorded:
                Text(String(format: "%d:%02d recorded", voice.seconds / 60, voice.seconds % 60)).themeFont(17)
                Button("Put in the Inbox") { onDone(voice.url, voice.seconds) }.buttonStyle(PrimaryButtonStyle()).accessibilityIdentifier("inbox-voice-send")
                Button("Record again") { voice.discard() }.buttonStyle(SecondaryButtonStyle())
            case .idle:
                Button {
                    try? FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
                    Task { await voice.start(in: dir) }
                } label: { Label("Record", systemImage: "mic.fill") }
                    .buttonStyle(PrimaryButtonStyle()).accessibilityIdentifier("inbox-voice-record")
            }
        }
        .padding(20).frame(maxWidth: .infinity, maxHeight: .infinity).background(Theme.bg.ignoresSafeArea())
        .overlay(alignment: .topTrailing) { ShellCloseButton { dismiss() }.padding(12) }
        .onDisappear { if voice.phase == .recording { voice.discard() } }
    }
}
