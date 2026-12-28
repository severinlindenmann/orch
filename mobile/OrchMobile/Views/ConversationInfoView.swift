import SwiftUI
import ImageIO
import UIKit

@MainActor
struct ConversationInfoView: View {
    let conversation: ConversationID
    /// The "Media, links and files" screen (one tap from Chat info, draft A screens 23-25).
    var mediaOnly = false

    @Environment(AppModel.self) private var model
    @Environment(\.openURL) private var openURL
    @Environment(\.openRoute) private var openRoute
    /// The chosen kind; nil = all of them, newest first (ORCH-6362).
    @State private var selection: InfoGroup?
    @State private var expandedResults: [String: Bool] = [:]
    @State private var viewer: ArtifactItem?
    @State private var preview: InfoPreview?
    @State private var previewFolder: URL?
    @State private var loadingFile = false
    @State private var addShown = false
    @State private var fileError: String?

    /// `all`: opens with everything in one list, newest first (the button in a ticket's chat).
    init(conversation: ConversationID, mediaOnly: Bool = false, all: Bool = false) {
        self.conversation = conversation; self.mediaOnly = mediaOnly
        _selection = State(initialValue: all ? nil : .photos)
    }

    private var workspaceName: String {
        model.workspace(conversation.workspace).map(WorkspaceAlias.name(for:)) ?? "Workspace"
    }

    private var topic: TopicSummary? {
        model.workspaceSummaries.first { $0.id == conversation.workspace }?
            .topics.first { $0.id == conversation }
    }

    private var ticket: Ticket? {
        guard let id = conversation.ticket else { return nil }
        return model.ticket(conversation.workspace, id)
    }

    private var title: String {
        if case .general = conversation { return workspaceName }
        let name = topic?.title ?? ticket?.displayTitle ?? "Getting started…"
        return name
    }

    private var summary: String {
        if case .general = conversation { return "Your ongoing chat with your helper" }
        let status = topic?.status.label ?? ticket.map { TopicStatus($0).label } ?? "Working"
        let snapshot = ticket?.view
        let done = snapshot?.done ?? snapshot.flatMap { $0.checklist.isEmpty ? nil : $0.checklist.filter(\.done).count }
        return done.map { "\($0) tasks complete - \(status)" } ?? status
    }

    private var refs: [TicketRef] { ticket?.view?.refs ?? [] }

    var body: some View {
        let shared = model.sharedFiles(conversation)
        let counts = shared.counts
        let shown = InfoGroup.visible(counts: counts)
        ScrollView {
            VStack(alignment: .leading, spacing: 24) {
                if mediaOnly {
                    if let current = InfoGroup.current(selection ?? .photos, visible: shown) {
                        // one kind only: the same list either way, so no tabs
                        let everything = selection == nil && !shared.all.isEmpty
                        if InfoGroup.showsTabs(shown) { segments(shown, counts: counts, total: shared.all.count, current: everything ? nil : current) }
                        if everything { allContent(shared.all) }
                        else if current == .links { referenceContent(shared.references, links: shared.links) }
                        else { content(shared.entries(in: current), group: current) }
                    } else {
                        Text("Nothing shared yet.").themeFont(15).foregroundStyle(Theme.muted)
                    }
                } else {
                    header
                    pinRow
                    mediaCard(shared)
                    resultsSection
                    membersSection
                    whoMaySection
                    HStack(spacing: 6) {
                        Image(systemName: "lock").accessibilityHidden(true)
                        Text("Only people in this chat can open what is shared here.")
                    }.themeFont(13).foregroundStyle(Theme.muted).frame(maxWidth: .infinity).accessibilityElement(children: .combine)
                        .accessibilityIdentifier("info-private-line")
                }
            }
            .padding(16).padding(.top, 8)
        }
        .foregroundStyle(Theme.text).background(Theme.bg)
        .navigationTitle(mediaOnly ? SharedFiles.screen : "Chat info").navigationBarTitleDisplayMode(.inline)
        .toolbarBackground(Theme.bg, for: .navigationBar)
        .toolbarBackground(.visible, for: .navigationBar)
        .tint(Theme.brand).preferredColorScheme(.dark)
        .fullScreenCover(item: $viewer) { ArtifactViewer(item: $0) }
        .sheet(item: $preview, onDismiss: clearPreview) { QuickLookPreview(url: $0.url) }
        .alert("Unable to open file", isPresented: Binding(
            get: { fileError != nil }, set: { if !$0 { fileError = nil } }
        )) {
            Button("OK", role: .cancel) { fileError = nil }
        } message: { Text(fileError ?? "Please try again.") }
    }

    /// Pins the ticket to the top of the Tickets tab (ORCH-5923). A chat without a ticket has nothing to pin, and a
    /// Space's chat is in its Space, never a ticket row (ORCH-4228).
    @ViewBuilder private var pinRow: some View {
        if let id = conversation.ticket, !model.isSpaceChat(conversation.workspace, id) {
            let pinned = model.isPinned(conversation.workspace, id)
            Button { model.togglePin(conversation.workspace, id) } label: {
                HStack(spacing: 14) {
                    Image(systemName: pinned ? "pin.slash" : "pin").themeFont(18).dynamicTypeSize(...DynamicTypeSize.xxxLarge).frame(width: 36, height: 36)
                        .background(Theme.surface3, in: RoundedRectangle(cornerRadius: Theme.Radius.s, style: .continuous)).accessibilityHidden(true)
                    Text(pinned ? TicketTabRules.unpin : TicketTabRules.pin).themeFont(17)
                    Spacer(minLength: 4)
                }.padding(.horizontal, 14).frame(minHeight: 56).contentShape(Rectangle())
                    .background(Theme.surface2, in: RoundedRectangle(cornerRadius: Theme.Radius.m, style: .continuous))
            }.buttonStyle(PressStyle()).foregroundStyle(Theme.text).accessibilityIdentifier("info-pin")
        }
    }

    /// "Media, links and files · 10 ›" with the newest four as tiles; the count comes from what was shared, never from text.
    @ViewBuilder private func mediaCard(_ shared: SharedFiles) -> some View {
        let total = shared.all.count
        NavigationLink { ConversationInfoView(conversation: conversation, mediaOnly: true) } label: {
            VStack(spacing: 0) {
                HStack(spacing: 14) {
                    Image(systemName: "photo.on.rectangle").themeFont(18).dynamicTypeSize(...DynamicTypeSize.xxxLarge).foregroundStyle(Theme.text).frame(width: 36, height: 36)
                        .background(Theme.surface3, in: RoundedRectangle(cornerRadius: Theme.Radius.s, style: .continuous)).accessibilityHidden(true)
                    Text(SharedFiles.screen).themeFont(17)
                    Spacer(minLength: 4)
                    Text("\(total)").themeFont(17).foregroundStyle(Theme.muted)
                    Image(systemName: "chevron.right").themeFont(14, .semibold).foregroundStyle(Theme.muted).accessibilityHidden(true)
                }.padding(.horizontal, 14).frame(minHeight: 56)
                let tiles = InfoGrouping.tiles(shared.entries)
                if !tiles.isEmpty {
                    Rectangle().fill(Theme.border).frame(height: 1)
                    HStack(spacing: 8) {
                        ForEach(tiles) { entry in
                            Group {
                                if entry.group == .photos { InfoThumbnail(blobID: entry.item.blobId) }
                                else {
                                    VStack(spacing: 6) {
                                        Image(systemName: entry.group == .links ? "link" : "doc").themeFont(20)
                                        Text(entry.group == .links ? "Link" : entry.kindLabel).themeFont(13).lineLimit(1)
                                    }.foregroundStyle(Theme.muted).frame(maxWidth: .infinity, maxHeight: .infinity)
                                        .background(Theme.surface3, in: RoundedRectangle(cornerRadius: Theme.Radius.s, style: .continuous))
                                }
                            }.frame(maxWidth: .infinity).aspectRatio(1, contentMode: .fit)
                                .clipShape(RoundedRectangle(cornerRadius: Theme.Radius.s, style: .continuous))
                        }
                        ForEach(0..<max(0, 4 - tiles.count), id: \.self) { _ in Color.clear.frame(maxWidth: .infinity).aspectRatio(1, contentMode: .fit) }
                    }.padding(14).accessibilityHidden(true)
                }
            }.background(Theme.surface2, in: RoundedRectangle(cornerRadius: Theme.Radius.m, style: .continuous))
        }.buttonStyle(PressStyle()).foregroundStyle(Theme.text)
            .accessibilityLabel(SharedFiles.screen).accessibilityValue("\(total)").accessibilityIdentifier("info-media")
    }

    private var members: [InfoMember] {
        let group = conversation.ticket.flatMap { TeamChatRules.group(in: model.groups.groups, workspace: conversation.workspace, ticket: $0) }
        return InfoMember.list(host: conversation.workspace, hostName: workspaceName, team: group?.members ?? [])
    }

    /// "2 in this chat": the workspaces (whose helpers answer here) and you.
    @ViewBuilder private var membersSection: some View {
        let list = members
        VStack(alignment: .leading, spacing: 8) {
            Text("\(list.count + 1) in this chat").themeFont(15).foregroundStyle(Theme.muted).padding(.leading, 12)
                .accessibilityAddTraits(.isHeader)
            VStack(spacing: 0) {
                ForEach(list) { m in
                    memberRow(name: m.name, line: "Workspace · its helper answers here", tag: m.startedHere ? "started here" : nil,
                              icon: model.workspace(m.id)?.icon, color: model.workspace(m.id)?.color)
                    Rectangle().fill(Theme.border).frame(height: 0.5).padding(.leading, 70)
                }
                memberRow(name: "You", line: "Person · that is you", tag: nil, icon: nil, color: nil)
                if let id = conversation.ticket, !model.isSpaceChat(conversation.workspace, id) {
                    Rectangle().fill(Theme.border).frame(height: 0.5).padding(.leading, 70)
                    Button { addShown = true } label: {
                        HStack(spacing: 14) {
                            Image(systemName: "plus").themeFont(18).dynamicTypeSize(...DynamicTypeSize.xxxLarge).frame(width: 44, height: 44).background(Theme.surface3, in: Circle()).accessibilityHidden(true)
                            Text("Add to this chat").themeFont(17)
                            Spacer(minLength: 4)
                        }.foregroundStyle(Theme.brand).padding(.horizontal, 14).padding(.vertical, 10).contentShape(Rectangle())
                    }.buttonStyle(PressStyle()).accessibilityIdentifier("info-add")
                        .sheet(isPresented: $addShown) {
                            AddToChatSheet(workspace: conversation.workspace, ticket: id, workspaceName: workspaceName).presentationDetents([.medium, .large])
                        }
                }
            }.background(Theme.surface2, in: RoundedRectangle(cornerRadius: Theme.Radius.m, style: .continuous))
        }.accessibilityElement(children: .contain).accessibilityIdentifier("info-members")
    }

    private func memberRow(name: String, line: String, tag: String?, icon: String?, color: String?) -> some View {
        HStack(spacing: 14) {
            WorkspaceBadge(name: name, icon: icon, color: color, size: 44)
            VStack(alignment: .leading, spacing: 2) {
                HStack {
                    Text(name).themeFont(17, .semibold)
                    Spacer(minLength: 4)
                    if let tag { Text(tag).themeFont(14).foregroundStyle(Theme.muted) }
                }
                Text(line).themeFont(15).foregroundStyle(Theme.muted)
            }
        }.padding(.horizontal, 14).padding(.vertical, 10).accessibilityElement(children: .combine)
    }

    /// "Who may do what here" (message standard §5.5, §9; ORCH-2600): every Always this workspace told its phones that
    /// counts in this chat, each with Take back; the other members ask first (owner 11 Dec: no money line).
    @ViewBuilder private var whoMaySection: some View {
        let grants = model.v2.grants(for: conversation.workspace, ticket: conversation.ticket)
        let withGrant = Set(grants.map(\.sender))
        let asking = members.filter { !withGrant.contains($0.id) }
        if !grants.isEmpty || !asking.isEmpty {
        VStack(alignment: .leading, spacing: 8) {
            Text("Who may do what here").themeFont(15).foregroundStyle(Theme.muted).padding(.leading, 12).accessibilityAddTraits(.isHeader)
            VStack(spacing: 0) {
                ForEach(grants) { g in
                    grantRow(g)
                    if g.id != grants.last?.id || !asking.isEmpty { Rectangle().fill(Theme.border).frame(height: 0.5).padding(.leading, 54) }
                }
                ForEach(asking) { m in
                    HStack(spacing: 12) {
                        WorkspaceBadge(name: m.name, icon: model.workspace(m.id)?.icon, color: model.workspace(m.id)?.color, size: 28)
                        (Text(m.name).fontWeight(.semibold) + Text(" asks you before it starts something here, unless you answered Always").foregroundColor(Theme.muted))
                            .themeFont(15).fixedSize(horizontal: false, vertical: true)
                        Spacer(minLength: 0)
                    }.padding(.horizontal, 14).padding(.vertical, 12).accessibilityElement(children: .combine)
                    if m.id != asking.last?.id { Rectangle().fill(Theme.border).frame(height: 0.5).padding(.leading, 54) }
                }
            }.background(Theme.surface2, in: RoundedRectangle(cornerRadius: Theme.Radius.m, style: .continuous))
        }.accessibilityElement(children: .contain).accessibilityIdentifier("info-who-may")
        }
    }

    /// One Always: "Reports may make tickets anywhere in this workspace without asking" · Take back.
    private func grantRow(_ g: GrantItem) -> some View {
        let name = model.senderName(g.sender)
        let taking = model.v2Pending[g.id] != nil
        return HStack(spacing: 12) {
            if g.sender.hasPrefix("ph_") {
                Image(systemName: "iphone").themeFont(13).frame(width: 28, height: 28).background(Theme.surface3, in: Circle()).accessibilityHidden(true)
            } else {
                WorkspaceBadge(name: name, icon: model.workspace(g.sender)?.icon, color: model.workspace(g.sender)?.color, size: 28)
            }
            Text(V2Words.grantLine(g, senderName: name)).themeFont(15).fixedSize(horizontal: false, vertical: true)
                .accessibilityIdentifier("grant-line-\(g.id)")
            Spacer(minLength: 4)
            if taking {
                Text("Taking back…").themeFont(15).foregroundStyle(Theme.muted).accessibilityIdentifier("grant-taking-\(g.id)")
            } else {
                Button("Take back") { Task { await model.takeBack(g) } }
                    .themeFont(15, .semibold).foregroundStyle(Theme.brand).frame(minHeight: 44)
                    .buttonStyle(.plain).accessibilityIdentifier("grant-take-back-\(g.id)")
                    .accessibilityLabel("Take back: \(V2Words.grantLine(g, senderName: name))")
            }
        }.padding(.horizontal, 14).padding(.vertical, 8).accessibilityElement(children: .contain)
    }

    @ViewBuilder private var resultsSection: some View {
        let results = ticket?.view?.results ?? []
        if !results.isEmpty {
            VStack(alignment: .leading, spacing: 12) {
                Text("Results").themeFont(15, .semibold).accessibilityAddTraits(.isHeader)
                ForEach(results) { result in
                    let expanded = expandedResults[result.id] ?? (result.id == results.first?.id)
                    VStack(alignment: .leading, spacing: 12) {
                        Button { expandedResults[result.id] = !expanded } label: {
                            HStack(alignment: .top) {
                                VStack(alignment: .leading, spacing: 4) {
                                    Text(verbatim: [result.label, ShellTime.short(result.at)].filter { !$0.isEmpty }.joined(separator: " · ")).themeFont(11).foregroundStyle(Theme.muted)
                                    if let title = result.title { Text(verbatim: title).themeFont(15, .semibold) }
                                }
                                Spacer(minLength: 0)
                                Image(systemName: expanded ? "chevron.up" : "chevron.down").foregroundStyle(Theme.muted)
                            }.frame(maxWidth: .infinity, alignment: .leading).contentShape(Rectangle())
                        }
                        .buttonStyle(.plain)
                        .accessibilityIdentifier("results-card-\(result.id)")
                        .accessibilityValue(expanded ? "Expanded" : "Collapsed")
                        if expanded {
                            BlocksView(result: result.doc, fromLabel: result.label, showsSourceLabel: false, showsTitle: result.title == nil, fileAttachment: { name in
                                TicketResult.attachment(named: name, in: ticket?.view?.attachments ?? [])
                            }, onOpenAttachment: { attachment in
                                viewer = ArtifactItem(attachment, in: conversation)
                            })
                        }
                    }.padding(14).themeCard(fill: Theme.surface2)
                }
            }
        }
    }

    @ViewBuilder private var header: some View {
        VStack(spacing: 8) {
            if let ticket {
                WorkspaceBadge(name: ticket.displayTitle, size: 100, id: "info-\(conversation.workspace)")
                Text(ticket.displayTitle).themeFont(24, .bold).multilineTextAlignment(.center).accessibilityAddTraits(.isHeader)
                Text([ticket.key, workspaceName].compactMap { $0 }.joined(separator: " · ")).themeFont(16).foregroundStyle(Theme.muted)
                Text(InfoHeaderRules.status(ticket, away: model.away(ticket.workspace, now: MinuteClock.shared.now) != nil)).themeFont(15).foregroundStyle(Theme.muted).accessibilityIdentifier("info-summary")
                if let due = TicketDue.words(ticket.view?.due, status: ticket.view?.status) {
                    Text(due).themeFont(13).foregroundStyle(Theme.muted).accessibilityIdentifier("info-due")
                }
            } else {
                WorkspaceBadge(name: workspaceName, icon: model.workspace(conversation.workspace)?.icon,
                               color: model.workspace(conversation.workspace)?.color, size: 100, id: "info-\(conversation.workspace)")
                Text(title).themeFont(24, .bold).multilineTextAlignment(.center).accessibilityAddTraits(.isHeader)
                Text(summary).themeFont(15).foregroundStyle(Theme.muted).accessibilityIdentifier("info-summary")
            }
        }.frame(maxWidth: .infinity).padding(.bottom, 4)
    }

    /// One row of short tabs. They share the width
    /// when they fit; with large text the same row scrolls sideways instead of wrapping a label onto two lines.
    private func segments(_ groups: [InfoGroup], counts: [InfoGroup: Int], total: Int, current: InfoGroup?) -> some View {
        let tabs: [InfoGroup?] = [nil] + groups.map { $0 }
        return ViewThatFits(in: .horizontal) {
            HStack(spacing: 4) { ForEach(tabs, id: \.self) { tabButton($0, count: $0.map { counts[$0] ?? 0 } ?? total, fill: true, current: current) } }
            ScrollViewReader { reader in
                ScrollView(.horizontal, showsIndicators: false) {
                    HStack(spacing: 4) { ForEach(tabs, id: \.self) { tabButton($0, count: $0.map { counts[$0] ?? 0 } ?? total, fill: false, current: current).id($0) } }
                }
                .onAppear { reader.scrollTo(current, anchor: .center) }   // the selected filter is always in view
                .onChange(of: selection) { _, new in withAnimation(Motion.smooth) { reader.scrollTo(new, anchor: .center) } }
            }
        }
        .overlay(alignment: .bottom) { Rectangle().fill(Theme.border).frame(height: 1) }
    }

    private func tabButton(_ group: InfoGroup?, count: Int, fill: Bool, current: InfoGroup?) -> some View {
        let label = group?.tabLabel(count: count) ?? "All (\(count))"
        return Button { selection = group } label: {
            HStack(spacing: 5) {
                Text(label).themeFont(13, .semibold).lineLimit(1).fixedSize()
            }
            .foregroundStyle(current == group ? Theme.brand : Theme.muted)
            .padding(.horizontal, 10).frame(maxWidth: fill ? .infinity : nil, minHeight: 44)
            .contentShape(Rectangle())
            .overlay(alignment: .bottom) {
                Rectangle().fill(current == group ? Theme.brand : .clear).frame(height: 2)
            }
        }
        .buttonStyle(.plain)
        .accessibilityLabel(label)
        .accessibilityAddTraits(current == group ? .isSelected : [])
        .accessibilityIdentifier("info-tab-\(group?.rawValue ?? "all")")
    }

    @ViewBuilder private func content(_ selected: [InfoEntry], group: InfoGroup) -> some View {
        let onComputer = away(in: group)
        VStack(spacing: 12) {
            if group == .photos { photoGrid(selected, away: onComputer) } else {
                listContent(selected, group: group)
                awayRows(onComputer)
            }
            if onComputer.contains(where: \.canFetch) { fetchLine(group == .photos ? "picture" : "file") }
        }
    }

    private func fetchLine(_ what: String) -> some View {
        Text("Tap a name: the phone fetches that one \(what) from your computer and opens it.")
            .themeFont(13).foregroundStyle(Theme.muted).multilineTextAlignment(.center)
            .frame(maxWidth: .infinity).padding(.top, 4).accessibilityIdentifier("info-fetch-line")
    }

    /// Everything in one list, newest first; what the ticket points at without a time stands at the end.
    private func allContent(_ all: [SharedFiles.Item]) -> some View {
        LazyVStack(spacing: 12) {
            ForEach(all) { item in
                switch item {
                case .entry(let entry): entryButton(entry)
                case .away(_, let file): awayRow(file)
                case .reference(let row): referenceRow(row).accessibilityIdentifier("info-ref-\(row.id)")
                }
            }
            if all.contains(where: { if case .away(_, let f) = $0 { f.canFetch } else { false } }) { fetchLine("file") }
        }
    }

    private func away(in group: InfoGroup) -> [TicketSnapshot.AwayFile] { InfoGrouping.away(in: group, from: ticket?.view?.away ?? []) }
    private func isFetching(_ f: TicketSnapshot.AwayFile) -> Bool {
        conversation.ticket.map { model.isFetching(f, workspace: conversation.workspace, ticket: $0) } ?? false
    }
    private func fetch(_ f: TicketSnapshot.AwayFile) { viewer = ArtifactItem(f, in: conversation) }

    /// Pictures that are here as tiles, then the ones a tap fetches: a dashed tile with the name.
    private func photoGrid(_ here: [InfoEntry], away: [TicketSnapshot.AwayFile]) -> some View {
        LazyVGrid(columns: Array(repeating: GridItem(.flexible(), spacing: 8), count: 3), spacing: 8) {
            ForEach(here) { entry in
                Button { viewer = entry.item } label: { InfoThumbnail(blobID: entry.item.blobId) }
                    .buttonStyle(.plain)
                    .accessibilityLabel("Open photo, \(entry.item.title)")
                    .accessibilityIdentifier("info-item-\(entry.id)")
            }
            ForEach(Array(away.enumerated()), id: \.offset) { _, f in
                let busy = isFetching(f)
                Button { fetch(f) } label: {
                    Color.clear.aspectRatio(1, contentMode: .fit)
                        .overlay {
                            VStack(spacing: 8) {
                                if busy { ProgressView().tint(Theme.brand) }
                                else { Image(systemName: "arrow.down").themeFont(18, .semibold).foregroundStyle(Theme.brand) }
                                Text(f.name).themeFont(13).foregroundStyle(Theme.muted).lineLimit(2).truncationMode(.middle)
                                    .multilineTextAlignment(.center)
                            }.padding(8)
                        }
                        .overlay(RoundedRectangle(cornerRadius: Theme.Radius.s, style: .continuous)
                            .strokeBorder(Theme.border, style: StrokeStyle(lineWidth: 1, dash: [4, 4])))
                        .contentShape(Rectangle())
                }
                .buttonStyle(PressStyle())
                .accessibilityLabel(busy ? "Fetching \(f.name)" : "Fetch and open \(f.name)")
                .accessibilityIdentifier("info-away-\(f.name)")
            }
        }
    }

    /// Files that are only on the computer: a tap fetches one and opens it (ORCH-5925); one that stays there says why.
    @ViewBuilder private func awayRows(_ away: [TicketSnapshot.AwayFile]) -> some View {
        LazyVStack(spacing: 12) {
            ForEach(Array(away.enumerated()), id: \.offset) { _, f in awayRow(f) }
        }
    }

    @ViewBuilder private func awayRow(_ f: TicketSnapshot.AwayFile) -> some View {
        if f.canFetch {
            let busy = isFetching(f)
            Button { fetch(f) } label: {
                fileCard(f.name, detail: [f.size.map(FileFace.size), "on the computer"].compactMap { $0 }.joined(separator: " · ")) {
                    if busy { ProgressView().tint(Theme.brand) }
                    else { Image(systemName: "arrow.down").themeFont(16, .semibold).foregroundStyle(Theme.brand) }
                }
            }
            .buttonStyle(PressStyle())
            .accessibilityLabel(busy ? "Fetching \(f.name)" : "Fetch and open \(f.name)")
            .accessibilityIdentifier("info-away-\(f.name)")
        } else {
            fileCard(f.name, detail: FileFetch.why(f.why) ?? FileFetch.why("size") ?? "") { EmptyView() }
                .accessibilityElement(children: .combine)
                .accessibilityIdentifier("info-away-\(f.name)")
        }
    }

    @ViewBuilder private func listContent(_ selected: [InfoEntry], group: InfoGroup) -> some View {
        if selected.isEmpty {
            EmptyView()
        } else {
            LazyVStack(spacing: 12) {
                ForEach(selected) { entry in entryButton(entry, as: group) }
            }
        }
    }

    /// One shared thing as a row; `group`: the list it stands in (a PDF of the ticket is a file and a preview).
    private func entryButton(_ entry: InfoEntry, as group: InfoGroup? = nil) -> some View {
        Button { open(entry) } label: {
            switch group ?? entry.group {
            case .photos:
                HStack(spacing: 12) {
                    InfoThumbnail(blobID: entry.item.blobId).frame(width: 56, height: 56)
                    Text(entry.item.title).themeFont(16, .semibold).lineLimit(2).truncationMode(.middle).multilineTextAlignment(.leading)
                    Spacer(minLength: 0)
                }.padding(14).background(Theme.surface2, in: RoundedRectangle(cornerRadius: Theme.Radius.m, style: .continuous)).contentShape(Rectangle())
            case .files:
                let name = entry.item.name ?? entry.item.title
                fileCard(entry.item.title, name: name, detail: FileFace.detail(name: name, mime: entry.item.mime, size: entry.size)) {
                    Text(FileFace.action(name: name, mime: entry.item.mime)).themeFont(15).foregroundStyle(Theme.brand)
                }
            case .artifacts: artifactCard(entry)
            case .links: row(entry)
            }
        }
        .buttonStyle(.plain)
        .disabled(loadingFile)
        .accessibilityLabel("Open \(entry.item.title), \(entry.kindLabel)")
        .accessibilityIdentifier("info-item-\(entry.id)")
    }

    @ViewBuilder private func referenceContent(_ rows: [RefRow], links: [InfoEntry]) -> some View {
        if rows.isEmpty && links.isEmpty {
            Text("Nothing shared yet.").themeFont(15).foregroundStyle(Theme.muted)
                .frame(maxWidth: .infinity).padding(.vertical, 32)
        } else {
            LazyVStack(spacing: 12) {
                ForEach(rows) { row in
                    referenceRow(row).accessibilityIdentifier("info-ref-\(row.id)")
                }
                ForEach(links) { entry in
                    Button { open(entry) } label: { row(entry) }
                        .buttonStyle(.plain)
                        .accessibilityIdentifier("info-item-\(entry.id)")
                }
            }
        }
    }

    @ViewBuilder private func referenceRow(_ row: RefRow) -> some View {
        switch row {
        case .link(_, let title, let host, let url):
            Button { openURL(url) } label: {
                referenceLabel(title, detail: host, symbol: "link")
            }.buttonStyle(.plain)
        case .ticket(let id, let label, let known):
            Button {
                if known, let target = refs.enumerated().first(where: { "ref\($0.offset)" == id })?.element.ticket {
                    let route = ChatRoute.ticket(workspace: conversation.workspace, ticket: target)
                    if let openRoute { openRoute(route) } else { model.path.append(route) }
                }
            } label: {
                referenceLabel(label, symbol: "arrow.turn.down.right", chevron: true)
            }.buttonStyle(.plain).disabled(!known).opacity(known ? 1 : 0.5)
        case .artifact(_, let name, let item):
            if let item {
                Button { viewer = item } label: {
                    artifactCard(item, title: item.title, kindLabel: item.kind == .pdf ? "PDF" : "Preview")
                }.buttonStyle(.plain)
            } else {
                artifactCard(nil, title: name, kindLabel: "Preview").opacity(0.5)
            }
        case .file(_, let text):
            DisclosureGroup("Details") { Text(text).font(.system(size: 15, design: .monospaced)) }
                .frame(maxWidth: .infinity, minHeight: 44, alignment: .leading).padding(16)
                .background(Theme.surface2, in: RoundedRectangle(cornerRadius: Theme.Radius.m, style: .continuous))
        }
    }

    private func referenceLabel(_ title: String, detail: String? = nil, symbol: String, chevron: Bool = false) -> some View {
        HStack(spacing: 12) {
            Image(systemName: symbol).themeFont(22).foregroundStyle(Theme.brand).accessibilityHidden(true)
            VStack(alignment: .leading, spacing: 4) {
                Text(title).themeFont(16, .medium)
                if let detail { Text(detail).themeFont(13).foregroundStyle(Theme.muted) }
            }.multilineTextAlignment(.leading)
            Spacer(minLength: 0)
            if chevron { ShellChevron() }
        }
        .frame(maxWidth: .infinity, minHeight: 44, alignment: .leading).padding(16)
        .background(Theme.surface2, in: RoundedRectangle(cornerRadius: Theme.Radius.m, style: .continuous))
    }

    private func row(_ entry: InfoEntry) -> some View {
        HStack(spacing: 12) {
            Image(systemName: entry.group == .links ? "link" : "doc")
                .themeFont(22).foregroundStyle(Theme.brand).accessibilityHidden(true)
            VStack(alignment: .leading, spacing: 4) {
                Text(entry.item.title).themeFont(16, .medium)
                Text(entry.group == .links ? (entry.item.url?.host ?? "Link") : entry.fileDetail)
                    .themeFont(13).foregroundStyle(Theme.muted)
            }
            Spacer(minLength: 0)
        }
        .frame(maxWidth: .infinity, minHeight: 44, alignment: .leading).padding(16)
        .background(Theme.surface2, in: RoundedRectangle(cornerRadius: Theme.Radius.m, style: .continuous))
    }

    private func artifactCard(_ entry: InfoEntry) -> some View {
        artifactCard(entry.item, title: entry.item.title, kindLabel: entry.kindLabel, fileDetail: entry.fileDetail)
    }

    private func artifactCard(_ item: ArtifactItem?, title: String, kindLabel: String, fileDetail: String? = nil) -> some View {
        let tile = item?.kind == .html ? "HTML" : item?.kind == .pdf ? "PDF" : item?.kind == .image ? "IMG" : kindLabel
        let detail = item?.kind == .html ? (ticket.map { TopicStatus($0).label } ?? "Preview") : item?.kind == .image ? "Preview" : (fileDetail ?? kindLabel)
        return HStack(spacing: 12) {
            Text(tile).themeFont(13).foregroundStyle(Theme.brand)
                .frame(width: 40, height: 48)
                .background(Theme.brand.opacity(0.16), in: RoundedRectangle(cornerRadius: Theme.Radius.s))
                .accessibilityHidden(true)
            VStack(alignment: .leading, spacing: 6) {
                Text(title).themeFont(16, .semibold)
                Text([item?.name, detail].compactMap { $0 }.joined(separator: " · "))
                    .themeFont(13).foregroundStyle(Theme.muted)
            }.frame(maxWidth: .infinity, alignment: .leading)
            if item != nil { ShellChevron() }
        }
        .multilineTextAlignment(.leading).padding(14)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(Theme.surface2, in: RoundedRectangle(cornerRadius: Theme.Radius.m, style: .continuous))
        .overlay(RoundedRectangle(cornerRadius: Theme.Radius.m, style: .continuous).stroke(Theme.border))
    }

    /// One file: its letters, its name, what it is, and at the end what a tap does.
    private func fileCard<End: View>(_ title: String, name: String? = nil, detail: String, @ViewBuilder end: () -> End) -> some View {
        HStack(spacing: 12) {
            FileBadge(name: name ?? title)
            VStack(alignment: .leading, spacing: 4) {
                Text(title).themeFont(16, .semibold).foregroundStyle(Theme.text).lineLimit(2).truncationMode(.middle)
                Text(detail).themeFont(13).foregroundStyle(Theme.muted).fixedSize(horizontal: false, vertical: true)
            }.multilineTextAlignment(.leading).frame(maxWidth: .infinity, alignment: .leading)
            end()
        }
        .padding(14).frame(maxWidth: .infinity, minHeight: 44, alignment: .leading)
        .background(Theme.surface2, in: RoundedRectangle(cornerRadius: Theme.Radius.m, style: .continuous))
        .contentShape(Rectangle())
    }

    private func open(_ entry: InfoEntry) {
        let item = entry.item
        if let url = item.webPage { openURL(url); return }
        switch item.kind {
        case .image, .html, .pdf: viewer = item
        case .link: return   // no web address: nothing to open
        case .file:
            if !ArtifactItem.previewName(item.name ?? item.title).previewable { viewer = item; return }   // share only, never previewed in the app
            guard !loadingFile else { return }
            loadingFile = true
            Task { @MainActor in
                defer { loadingFile = false }
                guard let blobID = item.blobId, let bytes = await model.blob(blobID) else {
                    fileError = "The file could not be downloaded. Please try again."
                    return
                }
                do {
                    let name = ArtifactItem.previewName(item.name ?? item.title).safe
                    guard ArtifactItem.canPreview(fileName: name) else { throw CocoaError(.fileWriteInvalidFileName) }
                    let url = try OpenedFiles.write(bytes, name: name)
                    clearPreview()
                    previewFolder = url.deletingLastPathComponent()
                    preview = InfoPreview(url: url)
                } catch {
                    fileError = "The file could not be prepared for preview. Please try again."
                }
            }
        }
    }

    private func clearPreview() {
        if let folder = previewFolder { try? FileManager.default.removeItem(at: folder) }
        previewFolder = nil
    }
}

enum InfoGroup: String, CaseIterable, Identifiable {
    case photos, files, links, artifacts
    var id: String { rawValue }
    /// Plain words: "References" became "Links", "Artifacts" became "Previews" ("Results" is the section above).
    var title: String {
        switch self { case .photos: "Photos"; case .files: "Files"; case .links: "Links"; case .artifacts: "Previews" }
    }
    func tabLabel(count: Int) -> String { count > 0 ? "\(title) (\(count))" : title }
    /// Only filters that have something in them, in the fixed order.
    static func visible(counts: [InfoGroup: Int]) -> [InfoGroup] { allCases.filter { (counts[$0] ?? 0) > 0 } }
    /// The chosen filter if it still has content, else the first one that has; nil hides the whole Shared list.
    /// A single filter needs no tabs.
    static func showsTabs(_ visible: [InfoGroup]) -> Bool { visible.count > 1 }
    static func current(_ chosen: InfoGroup, visible: [InfoGroup]) -> InfoGroup? { visible.contains(chosen) ? chosen : visible.first }
    /// "3 of 4 done"; nil (no row) when the topic has no tasks.
    static func progressText(done: Int?, total: Int) -> String? {
        guard total > 0 else { return nil }
        return "\(min(done ?? 0, total)) of \(total) done"
    }
}

struct InfoEntry: Identifiable {
    let item: ArtifactItem
    let group: InfoGroup
    let kind: String
    let size: Int?
    let at: String
    let isTicket: Bool
    var id: String { item.id }
    var kindLabel: String {
        if item.kind == .pdf { return "PDF" }
        if kind == "FILE", let name = item.name {
            let ext = (name as NSString).pathExtension
            if !ext.isEmpty { return ext.uppercased() }
        }
        return kind
    }
    var fileDetail: String {
        guard let size else { return kindLabel }
        return "\(kindLabel) - \(ByteCountFormatter.string(fromByteCount: Int64(size), countStyle: .file))"
    }
}

private struct InfoPreview: Identifiable {
    let url: URL
    var id: URL { url }
}

@MainActor
private struct InfoThumbnail: View {
    let blobID: String?
    @Environment(AppModel.self) private var model
    @State private var image: UIImage?

    var body: some View {
        Color.clear.aspectRatio(1, contentMode: .fit)
            .overlay {
                GeometryReader { geometry in
                    ZStack {
                        Theme.surface2
                        if let image {
                            Image(uiImage: image).resizable().aspectRatio(contentMode: .fit).padding(8)
                                .frame(width: geometry.size.width, height: geometry.size.height)
                        }
                    }
                }
            }
            .clipShape(RoundedRectangle(cornerRadius: Theme.Radius.s, style: .continuous))
            .task(id: blobID) {
                image = nil
                guard let blobID, let data = await model.blob(blobID), !Task.isCancelled else { return }
                image = ThumbnailCache.image(id: blobID, data: data)
            }
    }
}

/// Which attachments of a conversation go into Photos / Files / References / Artifacts, newest first and without duplicates.
enum InfoGrouping {
    /// The newest four shared items for the Chat info card (photos, files and links alike).
    static func tiles(_ all: [InfoEntry]) -> [InfoEntry] { Array(all.sorted { $0.at > $1.at }.prefix(4)) }
    /// Files that are only on the computer: a picture a tap can fetch stands with the photos, everything else (also a
    /// picture that stays there, with its reason) with the files.
    static func away(in group: InfoGroup, from all: [TicketSnapshot.AwayFile]) -> [TicketSnapshot.AwayFile] {
        let picture = { (f: TicketSnapshot.AwayFile) in f.canFetch && FileFace.kind(name: f.name) == .picture }
        switch group { case .photos: return all.filter(picture); case .files: return all.filter { !picture($0) }; default: return [] }
    }
    static func entries(messages: [ConvItem], ticketAttachments: [TicketSnapshot.Attachment], ticketAt: String,
                        conversation: ConversationID) -> [InfoEntry] {
        var result: [InfoEntry] = []
        for message in messages {
            for attachment in message.attachments where attachment.kind != .voice {
                result.append(InfoEntry(item: ArtifactItem(attachment, in: conversation),
                                        group: attachment.kind == .image ? .photos : .files,
                                        kind: attachment.kind == .image ? "IMAGE" : "FILE",
                                        size: attachment.size, at: message.at, isTicket: false))
            }
        }
        for attachment in ticketAttachments {
            let group: InfoGroup
            switch attachment.kind {
            case "image": group = .photos
            case "file": group = .files
            case "link": group = .links
            case "html", "pr", "commit": group = .artifacts
            default: continue
            }
            var item = ArtifactItem(attachment, in: conversation)
            if group == .links, attachment.label == nil { item.title = item.url?.host ?? "Link" }
            result.append(InfoEntry(item: item, group: group, kind: attachment.kind.uppercased(),
                                    size: attachment.size, at: attachment.at ?? ticketAt, isTicket: true))
        }
        return result.sorted {
            if $0.at != $1.at { return $0.at > $1.at }
            if $0.isTicket != $1.isTicket { return $0.isTicket }
            return $0.id < $1.id
        }
    }

    static func entries(in group: InfoGroup, from all: [InfoEntry]) -> [InfoEntry] {
        unique(all.filter { $0.group == group || (group == .artifacts && $0.isTicket && $0.item.kind == .pdf) })
    }

    /// The same file or link only once: the first one stays.
    static func unique(_ all: [InfoEntry]) -> [InfoEntry] {
        var seen = Set<String>()
        return all.filter { entry in
            let keys = [entry.item.blobId.map { "blob:\($0)" },
                        entry.item.artifactId.map { "artifact:\($0)" },
                        entry.item.url.map { "url:\($0.absoluteString)" }, "id:\(entry.id)"].compactMap { $0 }
            let duplicate = keys.contains { seen.contains($0) }
            seen.formUnion(keys)
            return !duplicate
        }
    }
}

/// Everything a chat shared, collected once for the button in the ticket, the card in Chat info and the screen itself
/// (ORCH-6362), so all three name the same number.
struct SharedFiles {
    /// The short button in a ticket, and the name the screen has everywhere (the dashboard says it too).
    static let button = "Files and links", screen = "Media, links and files"
    enum Item: Identifiable {
        case entry(InfoEntry)
        case away(Int, TicketSnapshot.AwayFile)   // only on the computer; the number keeps two of the same name apart
        case reference(RefRow)
        var id: String {
            switch self { case .entry(let e): "e|" + e.id; case .away(let i, let f): "a\(i)|" + f.id; case .reference(let r): "r|" + r.id }
        }
        var at: String { switch self { case .entry(let e): e.at; case .away(_, let f): f.at ?? ""; case .reference: "" } }
    }
    let entries: [InfoEntry]
    /// What the ticket points at and does not stand here already as a file or link: the tabs, the counts and All use the same rows.
    let references: [RefRow]
    let away: [TicketSnapshot.AwayFile]

    init(entries: [InfoEntry], references: [RefRow], away: [TicketSnapshot.AwayFile]) {
        self.entries = InfoGrouping.unique(entries); self.away = away
        let urls = Set(entries.compactMap(\.item.url)), files = Set(entries.flatMap { [$0.item.blobId, $0.item.artifactId] }.compactMap { $0 })
        self.references = references.filter { row in
            switch row {
            case .link(_, _, _, let url): !urls.contains(url)
            case .artifact(_, _, let item): !(item.map { i in [i.blobId, i.artifactId].compactMap { $0 }.contains(where: files.contains) } ?? false)
            case .ticket, .file: true
            }
        }
    }

    func entries(in group: InfoGroup) -> [InfoEntry] { InfoGrouping.entries(in: group, from: entries) }
    var links: [InfoEntry] { entries(in: .links) }
    var counts: [InfoGroup: Int] {
        Dictionary(uniqueKeysWithValues: InfoGroup.allCases.map { g in
            (g, g == .links ? references.count + links.count : entries(in: g).count + InfoGrouping.away(in: g, from: away).count)
        })
    }
    /// All of it once, newest first; what the ticket points at carries no time and comes last.
    var all: [Item] {
        let dated = entries.map(Item.entry) + away.enumerated().map { Item.away($0, $1) }
        return dated.enumerated().sorted { ($0.element.at, $1.offset) > ($1.element.at, $0.offset) }.map(\.element) + references.map(Item.reference)
    }
}

extension AppModel {
    func sharedFiles(_ conversation: ConversationID) -> SharedFiles {
        let ticket = conversation.ticket.flatMap { self.ticket(conversation.workspace, $0) }
        let references = RefRow.rows(ticket?.view?.refs ?? [], lookup: { id in
            self.ticket(conversation.workspace, id).map { (key: $0.key, title: $0.displayTitle) }
        }, attachments: { ticketId, name in
            self.ticket(conversation.workspace, ticketId)?.view?.attachments
                .first { $0.name == name || $0.title == name }
                .map { ArtifactItem($0, in: .topic(workspace: conversation.workspace, ticket: ticketId)) }
        })
        return SharedFiles(entries: InfoGrouping.entries(messages: conversationItems(conversation), ticketAttachments: ticket?.view?.attachments ?? [],
                                                         ticketAt: ticket?.at ?? "", conversation: conversation),
                           references: references, away: ticket?.view?.away ?? [])
    }
}

/// Small decoded thumbnails (<= 300 px) kept in memory for the info grid.
@MainActor
enum ThumbnailCache {
    private static let cache = NSCache<NSString, UIImage>()
    static func image(id: String, data: Data) -> UIImage? {
        if let hit = cache.object(forKey: id as NSString) { return hit }
        guard let src = CGImageSourceCreateWithData(data as CFData, nil) else { return nil }
        let opts: [CFString: Any] = [kCGImageSourceCreateThumbnailFromImageAlways: true, kCGImageSourceCreateThumbnailWithTransform: true,
                                     kCGImageSourceThumbnailMaxPixelSize: 300]
        guard let cg = CGImageSourceCreateThumbnailAtIndex(src, 0, opts as CFDictionary) else { return nil }
        let image = UIImage(cgImage: cg)
        cache.setObject(image, forKey: id as NSString)
        return image
    }
}

/// A workspace in the chat: the ticket's own workspace first ("started here"), then the ones added to it.
struct InfoMember: Identifiable, Equatable {
    let id: String
    let name: String
    let startedHere: Bool

    static func list(host: String, hostName: String, team: [GroupMember]) -> [InfoMember] {
        var out = [InfoMember(id: host, name: hostName, startedHere: true)]
        for m in team where m.ws != host && !out.contains(where: { $0.id == m.ws }) { out.append(InfoMember(id: m.ws, name: m.name, startedHere: false)) }
        return out
    }
}

/// "Helper is working · 3 of 5 done": the status line under the chat title.
enum InfoHeaderRules {
    static func status(_ ticket: Ticket, away: Bool = false) -> String {
        let words = WorkspaceChatsRules.status(TopicSummary(id: .topic(workspace: ticket.workspace, ticket: ticket.ticket ?? ""), title: "", key: nil,
                                                            status: TopicStatus(ticket), lastLine: "", lastAt: nil, unread: 0, isStarting: false, ticket: ticket), away: away).words
        let progress = InfoGroup.progressText(done: ticket.view?.done ?? ticket.view.map { $0.checklist.filter(\.done).count }, total: ticket.view?.totalCount ?? 0)
        return [words, progress].compactMap { $0 }.joined(separator: " · ")
    }
}
