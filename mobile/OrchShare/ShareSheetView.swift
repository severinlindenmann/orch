import SwiftUI

/// "Send to orch" (look M, owner's pick on ORCH-3997: draft A's share sheet): what was shared with time, place and
/// camera; the workspace (remembered); a line or a voice note; Where to (the ticket open last, Inbox only, Other
/// ticket); one main button that names where it goes.
struct ShareSheetView: View {
    @Bindable var model: ShareSheetModel

    var body: some View {
        NavigationStack {
            VStack(spacing: 0) {
                header
                switch model.phase {
                case .loading:
                    Spacer()
                    ProgressView().tint(Theme.muted)
                    Text("Getting it ready…").themeFont(15).foregroundStyle(Theme.muted).padding(.top, 8)
                    Spacer()
                case .problem(let words):
                    Spacer()
                    Text(words).themeFont(17).foregroundStyle(Theme.text).multilineTextAlignment(.center).padding(24)
                        .accessibilityIdentifier("share.problem")
                    Spacer()
                case .done(let words):
                    Spacer()
                    Image(systemName: "checkmark.circle.fill").font(.system(size: 40)).foregroundStyle(Theme.brand)
                    Text(words).themeFont(17, .semibold).foregroundStyle(Theme.text).multilineTextAlignment(.center).padding(16)
                        .accessibilityIdentifier("share.done")
                    Spacer()
                case .ready:
                    form
                }
            }
            .background(Theme.bg.ignoresSafeArea())
            .toolbar(.hidden, for: .navigationBar)
        }
        .preferredColorScheme(.dark)
    }

    private var header: some View {
        ZStack {
            Text(ShareSheetRules.title).themeFont(17, .semibold).foregroundStyle(Theme.text)
            HStack {
                Button("Cancel") { model.cancel() }.themeFont(17).foregroundStyle(Theme.brand)
                    .accessibilityIdentifier("share.cancel")
                Spacer()
            }
        }
        .padding(.horizontal, 16).padding(.vertical, 14)
    }

    private var form: some View {
        VStack(spacing: 0) {
            ScrollView {
                VStack(alignment: .leading, spacing: 14) {
                    shared
                    if model.workspaces.count > 1 { workspacePicker } else if let ws = model.workspace { workspaceRow(ws.name, chevron: false) }
                    lineAndVoice
                    Text("Where to").themeFont(15).foregroundStyle(Theme.muted).padding(.top, 4)
                    whereTo
                    if model.showFirstNote, model.target == .inbox {
                        Text(ShareSheetRules.firstDropNote).themeFont(14).foregroundStyle(Theme.muted)
                    }
                    Text(ShareSheetRules.footer(model.target, kinds: model.kinds)).themeFont(14).foregroundStyle(Theme.muted)
                }
                .padding(.horizontal, 16).padding(.bottom, 12)
            }
            Button { model.send() } label: {
                Text(ShareSheetRules.sendTitle(model.target)).themeFont(17, .semibold).lineLimit(1).truncationMode(.tail)
                    .frame(maxWidth: .infinity, minHeight: 52)
                    .foregroundStyle(Theme.onBrand)
                    .background(Theme.brand.opacity(model.canSend ? 1 : 0.45), in: RoundedRectangle(cornerRadius: Theme.Radius.m, style: .continuous))
            }
            .disabled(!model.canSend)
            .accessibilityIdentifier("share.send")
            .padding(.horizontal, 16).padding(.bottom, 12)
        }
    }

    /// Up to three tiles, then "3 photos" and the first picture's time, place and camera.
    private var shared: some View {
        HStack(spacing: 10) {
            ForEach(model.items.prefix(3)) { item in
                Group {
                    if let img = model.thumbnails[item.id] {
                        Image(uiImage: img).resizable().scaledToFill()
                    } else {
                        Image(systemName: Self.symbol(item.kind)).font(.system(size: 22)).foregroundStyle(Theme.muted)
                            .frame(maxWidth: .infinity, maxHeight: .infinity).background(Theme.surface3)
                    }
                }
                .frame(width: 56, height: 56)
                .clipShape(RoundedRectangle(cornerRadius: Theme.Radius.s, style: .continuous))
                .accessibilityHidden(true)
            }
            VStack(alignment: .leading, spacing: 2) {
                Text(ShareSheetRules.summary(model.kinds)).themeFont(17).foregroundStyle(Theme.text)
                if let meta = model.meta { Text(meta).themeFont(15).foregroundStyle(Theme.muted).lineLimit(2) }
                else if let w = model.words.first, model.items.isEmpty { Text(w).themeFont(15).foregroundStyle(Theme.muted).lineLimit(2) }
            }
            Spacer(minLength: 0)
        }
        .padding(.vertical, 4)
    }

    private var workspacePicker: some View {
        Menu {
            ForEach(model.workspaces) { ws in Button(ws.name) { model.workspaceId = ws.id } }
        } label: { workspaceRow(model.workspace?.name ?? "", chevron: true) }
        .accessibilityIdentifier("share.workspace")
    }

    private func workspaceRow(_ name: String, chevron: Bool) -> some View {
        HStack {
            Text("Workspace").themeFont(17).foregroundStyle(Theme.muted)
            Spacer()
            Text(name).themeFont(17, .semibold).foregroundStyle(Theme.text).lineLimit(1)
            if chevron { Image(systemName: "chevron.down").foregroundStyle(Theme.muted) }
        }
        .padding(.horizontal, 16).frame(minHeight: 52)
        .themeCard(fill: Theme.surface, border: Theme.borderStrong)
    }

    private var lineAndVoice: some View {
        HStack(spacing: 10) {
            TextField("", text: $model.line, prompt: Text("Add a line").foregroundStyle(Theme.muted), axis: .vertical)
                .lineLimit(1...4).themeFont(17).foregroundStyle(Theme.text)
                .padding(.horizontal, 14).frame(minHeight: 52)
                .themeCard(fill: Theme.surface, border: Theme.borderStrong)
                .accessibilityIdentifier("share.line")
            voiceButton
        }
    }

    @ViewBuilder private var voiceButton: some View {
        let v = model.voice
        Button {
            switch v.phase {
            case .idle: Task { await v.start(in: model.tmpFolder) }
            case .recording: v.stop()
            case .recorded: v.discard()
            case .unavailable: break
            }
        } label: {
            HStack(spacing: 8) {
                switch v.phase {
                case .idle where !model.voiceFits:
                    Text(ShareSheetRules.voiceFull(most: model.maxFiles)).foregroundStyle(Theme.muted)
                case .idle:
                    Image(systemName: "mic").foregroundStyle(Theme.brand)
                    Text("Record a voice note")
                case .recording:
                    Image(systemName: "stop.circle.fill").foregroundStyle(Theme.danger)
                    Text("Stop \(ShareSheetRules.clock(v.seconds))")
                case .recorded:
                    Image(systemName: "waveform").foregroundStyle(Theme.brand)
                    Text("Voice note \(ShareSheetRules.clock(v.seconds))")
                    Image(systemName: "xmark").foregroundStyle(Theme.muted).accessibilityLabel("Remove the voice note")
                case .unavailable:
                    Text("No microphone here: type a line").foregroundStyle(Theme.muted)
                }
            }
            .themeFont(17).foregroundStyle(Theme.text).lineLimit(1).minimumScaleFactor(0.8)
            .padding(.horizontal, 14).frame(minHeight: 52)
            .themeCard(fill: Theme.surface, border: Theme.borderStrong)
        }
        .buttonStyle(.plain)
        .disabled(v.phase == .unavailable || (v.phase == .idle && !model.voiceFits))
        .accessibilityIdentifier("share.voice")
    }

    private var whereTo: some View {
        VStack(spacing: 0) {
            if let first = model.firstTicket {
                option(title: first.row.label, note: first.note, on: model.target.ticketId == first.row.id) {
                    model.target = .ticket(id: first.row.id, label: first.row.label)
                }
                Divider().overlay(Theme.border)
            }
            option(title: ShareSheetRules.inboxTitle, note: ShareSheetRules.inboxNote, on: model.target == .inbox) { model.target = .inbox }
                .accessibilityIdentifier("share.inbox")
            Divider().overlay(Theme.border)
            NavigationLink {
                TicketPicker(model: model)
            } label: {
                HStack {
                    Text(ShareSheetRules.otherTicket).themeFont(17, .semibold).foregroundStyle(Theme.text)
                    Spacer()
                    Image(systemName: "chevron.right").foregroundStyle(Theme.muted)
                }
                .padding(.leading, 62).padding(.trailing, 16).frame(minHeight: 56)
            }
            .disabled(model.workspace?.tickets.isEmpty ?? true)
            .accessibilityIdentifier("share.other")
        }
        .themeCard(fill: Theme.surface, border: Theme.border)
    }

    private func option(title: String, note: String, on: Bool, pick: @escaping () -> Void) -> some View {
        Button(action: pick) {
            HStack(alignment: .top, spacing: 14) {
                Image(systemName: on ? "largecircle.fill.circle" : "circle").font(.system(size: 24))
                    .foregroundStyle(on ? Theme.brand : Theme.borderStrong).padding(.top, 2)
                VStack(alignment: .leading, spacing: 2) {
                    Text(title).themeFont(17, .semibold).foregroundStyle(Theme.text).lineLimit(2)
                    Text(note).themeFont(15).foregroundStyle(Theme.muted)
                }
                Spacer(minLength: 0)
            }
            .padding(.horizontal, 16).padding(.vertical, 12).contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .accessibilityAddTraits(on ? .isSelected : [])
    }

    static func symbol(_ kind: ShareSheetRules.Kind) -> String {
        switch kind {
        case .photo: "photo"
        case .video: "film"
        case .voice: "waveform"
        case .pdf: "doc.richtext"
        case .file: "doc"
        case .link: "link"
        case .text: "text.alignleft"
        }
    }
}

/// "Other ticket": the workspace's open tickets, newest first, with a search field.
private struct TicketPicker: View {
    @Bindable var model: ShareSheetModel
    @State private var query = ""
    @Environment(\.dismiss) private var dismiss

    var body: some View {
        List(ShareSheetRules.search(model.workspace?.tickets ?? [], query)) { row in
            Button {
                model.choose(row)
                dismiss()
            } label: {
                VStack(alignment: .leading, spacing: 2) {
                    if let key = row.key { Text(key).themeFont(14, .semibold).foregroundStyle(Theme.brand) }
                    Text(row.title).themeFont(17).foregroundStyle(Theme.text).lineLimit(2)
                }
            }
            .listRowBackground(Theme.surface)
        }
        .scrollContentBackground(.hidden)
        .background(Theme.bg)
        .searchable(text: $query, placement: .navigationBarDrawer(displayMode: .always), prompt: "Find a ticket")
        .navigationTitle(ShareSheetRules.otherTicket)
        .navigationBarTitleDisplayMode(.inline)
        .toolbar(.visible, for: .navigationBar)
    }
}
