import SwiftUI
import UIKit
import PhotosUI

/// New topic, built for busy hands (driving, carrying): pick the workspace tile, one huge microphone, Photo / Camera, and
/// "Type instead" for the old text field. With the "Start recording right away" setting the screen opens recording.
struct NewTopicScreen: View {
    @AppStorage("workspaceAliasRevision") private var aliasRevision = 0
    @AppStorage(NewTopicRules.lastWorkspaceKey) private var lastUsed = ""
    var workspaceId: String?
    var asSheet = false
    /// Where the new chat opens. nil = in Workspaces; the Tickets tab opens it in its own stack (ORCH-6217).
    var open: ((ChatRoute) -> Void)? = nil
    @Environment(AppModel.self) private var model
    @Environment(\.dismiss) private var dismiss
    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    private enum Mode { case home, typing, recording }
    @State private var humanReview = true
    @State private var mode = Mode.home
    @State private var selectedId: String?
    @State private var picking = false
    @State private var morePicking = false
    @State private var photosOpen = false
    @State private var photoItems: [PhotosPickerItem] = []
    @State private var cameraOpen = false
    @State private var error: String?
    @State private var success = 0
    @State private var autoStarted = false
    private var ids: [String] { model.workspaceSummaries.map(\.id) }
    private var selected: WorkspaceSummary? {
        model.workspaceSummaries.first { $0.id == selectedId } ?? model.workspaceSummaries.first
    }
    private var noWorkspace: String { model.hiddenWorkspaces.isEmpty ? "Add a workspace first." : WorkspaceSwipeRules.allHidden + " Show one first, at the end of Workspaces." }
    private var name: String { selected.map { WorkspaceAlias.name(for: $0.workspace) } ?? "a workspace" }

    var body: some View {
        let _ = aliasRevision
        Group {
            switch mode {
            case .home: home
            case .typing: typing
            case .recording:
                if let selected {
                    NewTopicVoiceView(workspace: selected, name: name, humanReview: $humanReview, onCancel: { mode = .home },
                                      onFailed: { error = $0; mode = .home }, onSent: { remember(); opened() })
                }
            }
        }
        .background(Theme.bg.ignoresSafeArea()).foregroundStyle(Theme.text)
        .navigationTitle(asSheet || mode != .home ? "" : "New ticket").navigationBarTitleDisplayMode(.inline)
        .presentationBackground(Theme.surface).presentationDragIndicator(.visible)
        .sensoryFeedback(.success, trigger: success)
        .task {
            if selectedId == nil {
                selectedId = NewTopicRules.initialSelection(ids: ids, lastUsed: lastUsed.isEmpty ? nil : lastUsed, opener: workspaceId)
            }
            if !autoStarted, NewTopicRules.opensRecording(autoMic: UserDefaults.standard.bool(forKey: NewTopicRules.autoMicKey), hasWorkspace: selected != nil) {
                autoStarted = true; await startRecording()
            }
        }
        .sheet(isPresented: $picking) { ShellWorkspacePicker(selectedId: selected?.id) { id in choose(id) } }
        .sheet(isPresented: $morePicking) { WorkspaceGridPicker(selectedId: selected?.id) { id in choose(id) } }
        // Photo and Camera open the system picker straight away (no choices sheet in between); the picture is sent as it is.
        .photosPicker(isPresented: $photosOpen, selection: $photoItems, maxSelectionCount: 10, matching: .images, preferredItemEncoding: .current)
        .task(id: photoItems) { await sendPhotos() }
        .fullScreenCover(isPresented: $cameraOpen) {
            MediaCamera { result in
                cameraOpen = false
                if case .success(let data)? = result { Task { await sendPictures(data, name: { _ in "photo.jpg" }) } }
                else if case .failure(let e)? = result { error = e.localizedDescription }
            }.ignoresSafeArea()
        }
    }

    // MARK: Home

    private var home: some View {
        ScrollView {
            VStack(spacing: 20) {
                header
                if ids.count > 1 { tileRow } else if selected != nil { Text("To \(name)").themeFont(17, .semibold).frame(maxWidth: .infinity, alignment: .leading) }
                if selected == nil { Text(noWorkspace).themeFont(15).foregroundStyle(Theme.muted) }
                else {
                    reviewSwitch
                    Button { Task { await startRecording() } } label: {
                        Image(systemName: "mic.fill").font(.system(size: 64)).foregroundStyle(Theme.onBrand)
                            .frame(width: 168, height: 168).background(Theme.brand, in: Circle())
                    }.buttonStyle(PressStyle()).padding(.top, 8)
                        .accessibilityLabel("Talk to \(name)").accessibilityIdentifier("nt-mic")
                    VStack(spacing: 4) {
                        Text("Tap and talk").themeFont(22, .semibold)
                        Text("to \(name)").themeFont(15).foregroundStyle(Theme.muted)
                    }.accessibilityHidden(true)
                    if let error { Text(error).themeFont(14).foregroundStyle(Theme.danger).multilineTextAlignment(.center) }
                    HStack(spacing: 12) {
                        bigButton("Photo", "photo", "nt-photo") { photosOpen = true }
                        if UIImagePickerController.isSourceTypeAvailable(.camera) { bigButton("Camera", "camera", "nt-camera") { cameraOpen = true } }
                    }
                    Button { mode = .typing } label: {
                        Text("Type instead").themeFont(15, .semibold).foregroundStyle(Theme.muted)
                            .frame(minWidth: 120, minHeight: 44).contentShape(Rectangle())
                    }.buttonStyle(PressStyle()).accessibilityIdentifier("nt-type")
                }
            }.padding(16).padding(.top, asSheet ? 8 : 0)
        }
    }
    private var header: some View {
        HStack {
            Text("New ticket").themeFont(22, .semibold).accessibilityAddTraits(.isHeader)
            Spacer()
            if asSheet { ShellCloseButton { dismiss() } }
        }
    }
    private func bigButton(_ title: String, _ icon: String, _ id: String, action: @escaping () -> Void) -> some View {
        Button(action: action) {
            HStack(spacing: 8) { Image(systemName: icon).themeFont(22); Text(title).themeFont(17, .semibold) }
                .frame(maxWidth: .infinity, minHeight: 76).background(Theme.surface3, in: RoundedRectangle(cornerRadius: Theme.Radius.m, style: .continuous))
                .foregroundStyle(Theme.text)
        }.buttonStyle(PressStyle()).accessibilityIdentifier(id)
    }
    private var tileRow: some View {
        let shown = NewTopicRules.tiles(ids: ids, preferred: lastUsed.isEmpty ? workspaceId : lastUsed, selected: selected?.id)
        return VStack(alignment: .leading, spacing: 8) {
            Text("To").themeFont(13, .semibold).foregroundStyle(Theme.muted)
            // Side by side while every word fits; with large letters one under the other, so no name breaks inside a word.
            ViewThatFits(in: .horizontal) {
                HStack(spacing: 8) { tiles(shown, row: false) }
                VStack(spacing: 8) { tiles(shown, row: true) }
            }
        }
    }
    @ViewBuilder private func tiles(_ shown: [String], row: Bool) -> some View {
        ForEach(shown, id: \.self) { id in
            if let summary = model.workspaceSummaries.first(where: { $0.id == id }) { tile(summary, row: row) }
        }
        if NewTopicRules.hasMore(count: ids.count) {
            Button { morePicking = true } label: {
                tileShape(row: row) { Image(systemName: "ellipsis").themeFont(20).frame(width: 40, height: 40) } name: {
                    if row { Text("More").themeFont(13) } else { Text("More").themeFont(13).fixedSize() }
                }.background(Theme.surface2, in: RoundedRectangle(cornerRadius: Theme.Radius.m, style: .continuous))
                    .foregroundStyle(Theme.text)
            }.buttonStyle(PressStyle()).accessibilityIdentifier("nt-more")
        }
    }
    @ViewBuilder private func tileShape<Mark: View, Name: View>(row: Bool, @ViewBuilder mark: () -> Mark, @ViewBuilder name: () -> Name) -> some View {
        if row {
            HStack(spacing: 12) { mark(); name(); Spacer(minLength: 0) }.padding(.horizontal, 12).padding(.vertical, 8)
                .frame(maxWidth: .infinity, minHeight: 56, alignment: .leading)
        } else {
            VStack(spacing: 6) { mark(); name() }.padding(.horizontal, 4).frame(maxWidth: .infinity, minHeight: 88)
        }
    }
    private func tile(_ summary: WorkspaceSummary, row: Bool) -> some View {
        let on = summary.id == selected?.id, label = WorkspaceAlias.name(for: summary.workspace)
        return Button { choose(summary.id) } label: {
            tileShape(row: row) { WorkspaceBadge(name: label, icon: summary.workspace.icon, color: summary.workspace.color, size: 40) } name: {
                if row { Text(label).themeFont(13, .semibold).lineLimit(LargeLetters.lines(label)).minimumScaleFactor(0.5).multilineTextAlignment(.leading) }
                else { WholeWords(text: label, size: 13) }
            }
                .background(on ? Theme.brand.opacity(0.14) : Theme.surface2, in: RoundedRectangle(cornerRadius: Theme.Radius.m, style: .continuous))
                .overlay(RoundedRectangle(cornerRadius: Theme.Radius.m, style: .continuous).stroke(on ? Theme.brand : .clear, lineWidth: 2))
                .foregroundStyle(Theme.text)
        }.buttonStyle(PressStyle()).accessibilityIdentifier("nt-ws-\(summary.id)")
            .accessibilityLabel(label).accessibilityAddTraits(on ? .isSelected : [])
    }
    private func choose(_ id: String) { selectedId = id }

    // MARK: Type instead (today's screen)

    private var typing: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 24) {
                header
                HStack(spacing: 8) {
                    Text("To:").themeFont(15).foregroundStyle(Theme.muted)
                    if model.workspaceSummaries.count > 1 {
                        Button { picking = true } label: { recipientPill }
                            .buttonStyle(PressStyle()).accessibilityLabel("Choose workspace, \(name)").accessibilityIdentifier("workspace-picker")
                    } else { recipientPill }
                }
                reviewSwitch
                Text("Start something with \(name).").themeFont(13).foregroundStyle(Theme.muted)
                if selected == nil { Text(noWorkspace).themeFont(15).foregroundStyle(Theme.muted) }
                ModelMessage()
            }.padding(16).padding(.top, asSheet ? 8 : 0)
        }
        // The field sits on the keyboard, like in a chat (owner 29 Nov: no empty space between the two; draft A screen 15).
        .safeAreaInset(edge: .bottom, spacing: 0) {
            VStack(spacing: 0) {
                Composer(target: selected.map { .newTopic(workspace: $0.id) }, placeholder: "Message…", autoFocus: true,
                         reply: .constant(nil), onSent: { remember(); opened() }, fieldId: "topic-field", sendId: "topic-start", humanReview: humanReview)
                if selected != nil {
                    Button { Task { await startRecording() } } label: {
                        Text("Talk instead").themeFont(15, .semibold).foregroundStyle(Theme.muted)
                            .frame(minWidth: 120, minHeight: 44).contentShape(Rectangle())
                    }.buttonStyle(PressStyle()).accessibilityIdentifier("nt-talk")
                }
            }.padding(.horizontal, 16).padding(.vertical, 8).background(Theme.bg)
        }
    }
    private var reviewSwitch: some View {
        Toggle("I review the result", isOn: $humanReview)
            .themeFont(17).tint(Theme.brand)
            .frame(minHeight: 44)
            .accessibilityIdentifier("nt-human-review")
    }
    private var recipientPill: some View {
        HStack(spacing: 6) {
            Text(name).themeFont(15, .semibold)
            if model.workspaceSummaries.count > 1 { Image(systemName: "chevron.down").themeFont(10).accessibilityHidden(true) }
        }.padding(.horizontal, 16).frame(minHeight: 44).background(Theme.surface3, in: RoundedRectangle(cornerRadius: Theme.Radius.m, style: .continuous)).foregroundStyle(Theme.text)
    }

    // MARK: Recording (NewTopicVoice.swift)

    private func startRecording() async {
        guard selected != nil, mode != .recording else { return }
        error = nil; mode = .recording
    }
    private func sendPhotos() async {
        guard !photoItems.isEmpty else { return }
        let items = photoItems; photoItems = []
        var data: [Data] = []
        for item in items {
            guard let bytes = try? await item.loadTransferable(type: Data.self) else { error = MediaPrep.Problem.notAnImage.localizedDescription; return }
            data.append(bytes)
        }
        await sendPictures(data, name: { "photo-\($0 + 1).jpg" })
    }
    /// Pictures from the system picker or the camera: the topic starts with them, no preview step.
    private func sendPictures(_ data: [Data], name: (Int) -> String) async {
        var prepared: [DraftFile] = []
        do {
            for (i, bytes) in data.enumerated() { prepared.append(try MediaPrep.photoDraft(from: bytes, name: name(i))) }
        } catch {
            for file in prepared { try? FileManager.default.removeItem(at: file.url) }
            self.error = error.localizedDescription; return
        }
        await sendMedia(.files(prepared, caption: nil))
    }
    /// A photo or camera shot from the big buttons: the topic starts with that picture.
    private func sendMedia(_ selection: MediaSelection) async {
        defer { selection.cleanUp() }
        guard let selected else { return }
        var draft: MessageDraft
        switch selection {
        case .files(let files, let caption): draft = MessageDraft(text: caption, files: files, replyTo: nil)
        case .location(let place): draft = MessageDraft(location: place, replyTo: nil)
        }
        draft.humanReview = humanReview
        do {
            try await model.send(draft, to: .newTopic(workspace: selected.id), wait: false)   // ORCH-3540: the picture uploads in the back
            success += 1; remember()
            UIAccessibility.post(notification: .announcement, argument: "Sent to \(name)")
            opened()
        } catch { self.error = error.localizedDescription }
    }
    private func remember() { if let id = selected?.id { lastUsed = id } }
    /// The first message is queued or sent: leave the sheet and open the new chat at once. It shows the sent message; when the
    /// workspace acks, the chat turns into the real topic in place. Back goes to the workspace.
    private func opened() {
        guard let ws = selected?.id else { return }
        let path = NewTopicRules.pathAfterSend(workspace: ws, topics: model.workspaceSummaries.first { $0.id == ws }?.topics ?? [])
        if let open, let chat = path.last { open(chat) } else { model.path = path }
        if asSheet { dismiss() }
    }
}


/// How many lines a name on a full-width row may take: one long word shrinks on its one line, words break between them.
enum LargeLetters {
    static func lines(_ name: String) -> Int {
        let words = name.split(whereSeparator: \.isWhitespace)
        return words.contains { $0.count > 14 } ? 1 : max(1, min(words.count, 3))
    }
}

/// "Send to": every workspace as a big tile, one tap picks and closes.
private struct WorkspaceGridPicker: View {
    let selectedId: String?
    let select: (String) -> Void
    @Environment(AppModel.self) private var model
    @Environment(\.dismiss) private var dismiss
    @Environment(\.dynamicTypeSize) private var letters
    var body: some View {
        VStack(alignment: .leading, spacing: 16) {
            HStack(spacing: 12) {
                Button { dismiss() } label: {
                    Image(systemName: "chevron.left").themeFont(17, .semibold).frame(width: 44, height: 44).background(Theme.surface2, in: Circle())
                }.buttonStyle(PressStyle()).accessibilityLabel("Back").accessibilityIdentifier("nt-pick-back")
                Text("Send to").themeFont(22, .semibold).accessibilityAddTraits(.isHeader)
                Spacer()
            }
            ScrollView {
                LazyVGrid(columns: Array(repeating: GridItem(.flexible(), spacing: 12), count: letters.isAccessibilitySize ? 1 : 2), spacing: 12) {
                    ForEach(model.workspaceSummaries) { summary in
                        let on = summary.id == selectedId, label = WorkspaceAlias.name(for: summary.workspace)
                        Button { select(summary.id); dismiss() } label: {
                            VStack(spacing: 8) {
                                WorkspaceBadge(name: label, icon: summary.workspace.icon, color: summary.workspace.color, size: 48)
                                Text(label).themeFont(15, .semibold).lineLimit(LargeLetters.lines(label)).minimumScaleFactor(0.5).multilineTextAlignment(.center)
                            }.padding(8).frame(maxWidth: .infinity, minHeight: 120)
                                .background(on ? Theme.brand.opacity(0.14) : Theme.surface2, in: RoundedRectangle(cornerRadius: Theme.Radius.m, style: .continuous))
                                .overlay(RoundedRectangle(cornerRadius: Theme.Radius.m, style: .continuous).stroke(on ? Theme.brand : .clear, lineWidth: 2))
                                .foregroundStyle(Theme.text)
                        }.buttonStyle(PressStyle()).accessibilityIdentifier("nt-pick-\(summary.id)")
                            .accessibilityAddTraits(on ? .isSelected : [])
                    }
                }
            }
        }.padding(16).background(Theme.bg.ignoresSafeArea()).foregroundStyle(Theme.text)
            .presentationDetents([.large]).presentationBackground(Theme.surface)
    }
}

private struct ShellWorkspacePicker: View {
    let selectedId: String?
    let select: (String) -> Void
    @Environment(AppModel.self) private var model
    @Environment(\.dismiss) private var dismiss
    @State private var query = ""
    var body: some View {
        NavigationStack {
            List {
                ForEach(model.workspaceSummaries.filter { SearchWords(query).isEmpty || SearchWords(query).match(WorkspaceAlias.name(for: $0.workspace)) }) { summary in
                    Button {
                        select(summary.id); dismiss()
                    } label: {
                        HStack(spacing: 12) {
                            WorkspaceBadge(name: WorkspaceAlias.name(for: summary.workspace), icon: summary.workspace.icon, color: summary.workspace.color, lastSeen: .some(model.lastSeen(of: summary.id)))
                            VStack(alignment: .leading, spacing: 4) {
                                Text(WorkspaceAlias.name(for: summary.workspace)).themeFont(17, .semibold)
                                PresenceLine(lastSeen: model.lastSeen(of: summary.id))
                            }
                            Spacer()
                            if selectedId == summary.id { Image(systemName: "checkmark").foregroundStyle(Theme.brand) }
                        }.frame(minHeight: 44).foregroundStyle(Theme.text)
                    }.accessibilityIdentifier("pick-\(summary.id)").listRowBackground(Theme.surface)
                        .accessibilityAddTraits(selectedId == summary.id ? .isSelected : [])
                }
            }.scrollContentBackground(.hidden).background(Theme.bg)
                .searchable(text: $query, prompt: "Search workspaces").navigationTitle("Choose workspace")
                .navigationBarTitleDisplayMode(.inline)
                .toolbar { ToolbarItem(placement: .topBarTrailing) { Button("Done") { dismiss() } } }
        }
    }
}
