import SwiftUI
import UIKit
import AVFoundation

struct ReplyPreview: Equatable {
    let messageId: String
    let title: String
    let quote: String
    var answering: Question? = nil
    /// A question from the feed answered in the person's own words (ORCH-5780).
    var request: RequestCard? = nil
    /// The question this text answers, on either card; nil = a plain message or reply.
    var answersId: String? { answering?.id ?? request?.id }
    /// "Change" on an answer to another workspace opens with the drafted answer in the field (ORCH-6261).
    var startText: String {
        if let q = answering, q.message.body.requestCard?.isAnswer == true { return WorkspaceRequestCard.draft(in: q.message.body.text) }
        if let r = request, r.workspaceRequest?.isAnswer == true { return r.details }
        return ""
    }

    static func == (lhs: Self, rhs: Self) -> Bool {
        lhs.messageId == rhs.messageId && lhs.title == rhs.title && lhs.quote == rhs.quote
            && lhs.answersId == rhs.answersId
    }
}

struct Composer: View {
    let target: SendTarget?
    var placeholder: String
    var note: String?
    /// The workspace whose computer reads what is sent here: while it is not reachable a line above says since when.
    var computer: String?
    var autoFocus: Bool
    @Binding var reply: ReplyPreview?
    var currentReviewId: String?
    var onSent: (() -> Void)?
    /// Accessibility ids of the text field and send button (the New topic screen keeps its older ids).
    var fieldId = "composer-field"
    var sendId = "composer-send"
    var humanReview: Bool?
    var groupKey: GroupKey?
    var unavailableText: String
    /// Who can be tagged with @ here (ticket chats with more than one workspace, group chats). Empty = no picker.
    var mentionables: [Mentionable] = []
    @State private var tagged: [String] = []
    /// ORCH-3550: the typed text holds a password or token; the sheet asks before anything is sent.
    @State private var keyAsk: KeyAsk?
    /// The key the person chose to keep, sent with the next message that still names it (`[key <name>]`); memory only.
    @State private var keptKey: KeptKey?
    @Environment(AppModel.self) private var model
    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    @Environment(\.dynamicTypeSize) private var typeSize
    @FocusState private var focused: Bool
    @State private var text = ""
    @State private var savedDraft: String?
    /// The attach sheet waits for the keyboard to be gone.
    @State private var attachWaiting = false
    /// Pictures and files that go with an answer in own words (ORCH-6291).
    @State private var answerFiles: [DraftFile]
    /// How far left the finger has slid while holding the microphone (0 ... -90, the point that cancels).
    @State private var slide: CGFloat = 0
    @State private var error: String?
    @State private var micError = false
    @State private var attaching = false
    @State private var busy = false
    @State private var success = 0
    @State private var cancellation = 0
    @State private var recorder: VoiceRecorder?
    @State private var segments: [VoiceSegment] = []
    @State private var locked = false
    @State private var holding = false
    @State private var cancelledHold = false
    @State private var starting = false
    @State private var recordingGeneration = UUID()
    @State private var holdTask: Task<Void, Never>?
    @State private var pressedAt: Date?
    @State private var hintTask: Task<Void, Never>?
    @State private var hint = false
    @State private var player: AVAudioPlayer?
    @State private var playing = false
    @State private var playhead = 0.0
    @State private var playbackTask: Task<Void, Never>?
    private func draftKey(_ target: SendTarget) -> DraftStore.Key { DraftStore.Key(target: target, group: groupKey) }

    init(target: SendTarget?, placeholder: String = "Message…", note: String? = nil, autoFocus: Bool = false,
         reply: Binding<ReplyPreview?>, currentReviewId: String? = nil, onSent: (() -> Void)? = nil,
         fieldId: String = "composer-field", sendId: String = "composer-send", groupKey: GroupKey? = nil,
         unavailableText: String = "Starting ticket…", humanReview: Bool? = nil, mentionables: [Mentionable] = [],
         answerFiles: [DraftFile] = [], computer: String? = nil) {
        self.computer = computer
        _answerFiles = State(initialValue: answerFiles)
        self.humanReview = humanReview; self.mentionables = mentionables
        self.groupKey = groupKey; self.unavailableText = unavailableText
        self.fieldId = fieldId; self.sendId = sendId
        self.target = target; self.placeholder = placeholder; self.note = note; self.autoFocus = autoFocus
        _reply = reply; self.currentReviewId = currentReviewId; self.onSent = onSent
    }
    private var isAnswering: Bool { reply?.answersId != nil }
    private var showMic: Bool { !isAnswering && answerFiles.isEmpty && !locked && segments.isEmpty && text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty }
    private var recording: Bool { recorder?.isRecording == true }
    private var hasAudio: Bool { recording || starting || !segments.isEmpty }
    private var duration: Double { segments.reduce(0) { $0 + $1.duration } + (recorder?.finished.reduce(0) { $0 + $1.duration } ?? 0) + (recorder?.elapsed ?? 0) }

    var body: some View {
        VStack(spacing: 4) {
            if let computer, target != nil {
                WhenAway(workspace: computer) { presence in
                    Text(TicketStepWords.waits(presence, now: MinuteClock.shared.now)).themeFont(13).foregroundStyle(Theme.warn)
                        .fixedSize(horizontal: false, vertical: true).frame(maxWidth: .infinity, alignment: .leading)
                        .padding(.horizontal, 10).padding(.vertical, 4).accessibilityIdentifier("composer-away")
                } here: { EmptyView() }
            }
            if let error {
                HStack {
                    Text(error).themeFont(13).foregroundStyle(Theme.danger).accessibilityIdentifier("composer-error")
                    if micError && !isAnswering { Button("Try again") { Task { await startRecording(lock: true) } }.themeFont(13, .semibold).frame(minHeight: 44).accessibilityIdentifier("composer-retry") }
                }
            }
            if let reply {
                HStack(spacing: 8) {
                    Rectangle().fill(Theme.brand).frame(width: 3)
                    VStack(alignment: .leading, spacing: 2) {
                        Text(reply.title).themeFont(13, .semibold).foregroundStyle(Theme.brand)
                        if !reply.quote.isEmpty { Text(reply.quote).themeFont(13).foregroundStyle(Theme.muted).lineLimit(1) }
                    }
                    Spacer(minLength: 0)
                    control("xmark", "Cancel reply", "reply-close") { dropAnswerFiles(); self.reply = nil }
                }.fixedSize(horizontal: false, vertical: true).padding(.horizontal, 12)
            }
            if !answerFiles.isEmpty { answerFileRow }
            if !isAnswering, let query = MentionRules.query(text) {
                let shown = MentionRules.matches(mentionables, query: query)
                if !shown.isEmpty { mentionPicker(shown) }
            }
            if hint { Text("Too short. Tap and talk a little longer.").themeFont(13).foregroundStyle(Theme.muted) }
            ZStack(alignment: .bottomTrailing) {
                if !isAnswering && (hasAudio || busy && !segments.isEmpty) { recordingRow } else { composeRow }
                // Keep the gesture's view alive when the bar switches to recording.
                mic.opacity(showMic ? 1 : 0).scaleEffect(showMic || reduceMotion ? 1 : 0.5).allowsHitTesting(showMic)
                    .animation(Motion.quick(reduceMotion), value: showMic)
                    .offset(x: recording && !locked && !reduceMotion ? slide : 0)
                    .accessibilityHidden(!showMic)
                    .overlay(alignment: .top) {
                        if recording && !locked {
                            VStack(spacing: 8) { Image(systemName: "lock"); Image(systemName: "arrow.up") }
                                .themeFont(16).foregroundStyle(Theme.brand).frame(width: 44, height: 65)
                                .background(Theme.surface3, in: Capsule(style: .continuous)).offset(y: -77).accessibilityHidden(true)
                        }
                    }
            }
            if isAnswering, let length = AnswerFiles.counter(text, names: answerFiles.map(\.name),
                                                             card: reply?.request?.workspaceRequest ?? reply?.answering?.message.body.requestCard) {
                Text(length.words).themeFont(13).foregroundStyle(length.over ? Theme.warn : Theme.muted).accessibilityIdentifier("answer-length")
            }
            if let note = Self.lineUnderField(hasTarget: target != nil, note: note, hasAudio: hasAudio, answering: isAnswering) {
                let line = Text(note).themeFont(13).foregroundStyle(Theme.muted).accessibilityIdentifier("composer-note")
                if let computer { WhenAway(workspace: computer) { _ in EmptyView() } here: { line } } else { line }
            }
        }.padding(.horizontal, 8).padding(.vertical, 8)
            .frame(maxWidth: .infinity)
            .background(Theme.surface)
            .overlay(alignment: .top) { Rectangle().fill(Theme.border).frame(height: 0.5) }
            .accessibilityElement(children: .contain).accessibilityIdentifier("composer")
            .foregroundStyle(Theme.text).tint(Theme.brand)
            .onChange(of: cancellation) { _, _ in model.haptic(.warning) }
            .animation(Motion.smooth(reduceMotion), value: hasAudio)
            .task { text = target.flatMap { model.drafts[draftKey($0)] } ?? ""; if autoFocus && target != nil { focused = true } }
            .onChange(of: reply?.answersId) { _, id in
                if id != nil {
                    dropAnswerFiles()
                    if savedDraft == nil { savedDraft = text }
                    text = reply?.startText ?? ""
                    holding = false; holdTask?.cancel(); hintTask?.cancel(); hint = false
                    if recording || starting { discard() }
                    attaching = false; focused = true
                } else {
                    restoreDraft()
                }
            }
            .onChange(of: text) { _, value in
                if !isAnswering, savedDraft == nil, let target { model.drafts[draftKey(target)] = value }
            }
            // an answer with files that did not get there: its words are back (ORCH-6312)
            .onChange(of: model.wordsBackTick) { _, _ in
                guard let target, let words = model.drafts[draftKey(target)] else { return }
                if !isAnswering, savedDraft == nil { text = words } else { savedDraft = words }
            }
            .onChange(of: target) { _, new in
                let draft = new.flatMap { model.drafts[draftKey($0)] } ?? ""
                dropAnswerFiles()
                if isAnswering {
                    savedDraft = draft; reply = nil; restoreDraft()
                }
                text = draft; discard()
            }
            .onChange(of: currentReviewId) { _, id in
                // Not while our own send runs: sendText handles its own outcome (our answer closes the question too).
                if !busy, let q = reply?.answering, q.isReview, q.id != id {
                    // nil = no open review any more (answered elsewhere or left Review); else a newer round replaced it.
                    endAnsweringClosed(message: id == nil ? "This review is closed." : "This review was updated.")
                }
            }
            .onChange(of: model.answerTick) { _, _ in
                if !busy, let q = reply?.answering, !q.isReview, !Self.isOpen(q, in: model) { endAnsweringClosed() }
            }
            // Answered on the dashboard or another phone: the question leaves the open list, answering mode ends.
            .onChange(of: model.questions.map(\.id)) { _, _ in
                if !busy, let q = reply?.answering, !q.isReview, !Self.isOpen(q, in: model) { endAnsweringClosed() }
            }
            .onChange(of: recorder?.error) { _, value in if let value { error = value; micError = true; collect() } }
            .onDisappear { holding = false; holdTask?.cancel(); hintTask?.cancel(); discard() }
            .onReceive(NotificationCenter.default.publisher(for: UIResponder.keyboardDidHideNotification)) { _ in attachNow() }
            // back in the text field before the keyboard was gone: the sheet is not wanted any more
            .onChange(of: focused) { _, now in if now { attachWaiting = false } }
            .sheet(isPresented: $attaching) {
                MediaPicker(forAnswer: isAnswering) { selection in Task { await sendMedia(selection) } }
                    .tint(Theme.brand)
            }
            .sheet(item: $keyAsk) { ask in
                KeyAskSheet(ask: ask, workspaceName: target.flatMap { model.workspace($0.workspace)?.name } ?? "your workspace",
                            onKeep: { value, name in
                                text = KeyHints.keeping(value, as: name, in: text)
                                keptKey = KeptKey(name: name, value: value)
                                keyAsk = nil
                                Task { await sendText() }
                            },
                            onRemove: { values in
                                text = KeyHints.removing(values, from: text)
                                keyAsk = nil
                                Task { await sendText() }
                            })
            }
    }
    /// The quiet line under the field. Without a target the field itself says why (unavailableText), so there is no
    /// second line with the same words (ORCH-6741).
    static func lineUnderField(hasTarget: Bool, note: String?, hasAudio: Bool, answering: Bool) -> String? {
        hasTarget && !hasAudio && !answering ? note : nil
    }
    private var nothingToSend: Bool { text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty && answerFiles.isEmpty }
    /// The files that go with the answer, each with its own remove button.
    private var answerFileRow: some View {
        ScrollView(.horizontal, showsIndicators: false) {
            HStack(spacing: 8) {
                ForEach(answerFiles, id: \.url) { file in
                    HStack(spacing: 4) {
                        Image(systemName: file.kind == .image ? "photo" : "doc").foregroundStyle(Theme.muted).accessibilityHidden(true)
                        Text(verbatim: file.name).lineLimit(1).truncationMode(.middle).frame(maxWidth: 180).fixedSize(horizontal: true, vertical: false)
                        Button {
                            MediaSelection.files([file], caption: nil).cleanUp()
                            answerFiles.removeAll { $0.url == file.url }
                        } label: { Image(systemName: "xmark").frame(width: 44, height: 44).contentShape(Rectangle()) }
                            .buttonStyle(.plain).foregroundStyle(Theme.muted).disabled(busy).accessibilityLabel("Remove \(file.name)")
                    }.themeFont(14).padding(.leading, 12).background(Theme.surface2, in: Capsule())
                }
            }.padding(.horizontal, 12)
        }.fixedSize(horizontal: false, vertical: true)
            .accessibilityElement(children: .contain).accessibilityIdentifier("answer-files")
    }
    private func dropAnswerFiles() {
        MediaSelection.files(answerFiles, caption: nil).cleanUp()
        answerFiles = []
    }
    /// The answer with its files is handed over whole (ORCH-6312): the outbox keeps both, so closing the app or tapping
    /// another question takes nothing away. The card shows how far it is.
    private func handedOver(_ files: [DraftFile]) {
        MediaSelection.files(files, caption: nil).cleanUp()   // the outbox has its own copies
        answerFiles.removeAll { f in files.contains { $0.url == f.url } }
    }
    /// No sheet while the keyboard is still closing: the two moving at once made the composer jump.
    private func openAttach() {
        guard focused else { attaching = true; return }
        attachWaiting = true; focused = false
        // The keyboard slides out in a quarter of a second, but says so late (and a hardware keyboard never does): do not
        // wait for its word longer than the slide takes.
        Task { try? await Task.sleep(for: .milliseconds(260)); attachNow() }
    }
    private func attachNow() {
        guard attachWaiting else { return }
        attachWaiting = false; attaching = true
    }
    private var composeRow: some View {
        HStack(alignment: .bottom, spacing: 8) {
            control("plus", "Attach", "composer-attach") { openAttach() }.disabled(target == nil || busy || isAnswering && (groupKey != nil || answerFiles.count >= AnswerFiles.most))
            TextField(target == nil ? unavailableText : (reply?.answering?.isReview == true || reply?.request?.isReview == true ? "What should change?" : placeholder), text: $text, axis: .vertical)
                .themeFont(17).lineLimit(1...5).padding(.horizontal, 12).padding(.vertical, 10)
                .background(Theme.surface, in: RoundedRectangle(cornerRadius: Theme.Radius.xl - 8, style: .continuous))
                .overlay(RoundedRectangle(cornerRadius: Theme.Radius.xl - 8, style: .continuous).stroke(Theme.borderStrong))
                // ORCH-4236: never disabled while an answer sends (a disabled field drops focus and the keyboard closes and
                // reopens); Send stays off until it is through.
                .focused($focused).disabled(target == nil).accessibilityIdentifier(fieldId)
            ZStack {
                if nothingToSend { Color.clear.frame(width: 44, height: 44) }
                else {
                    control("arrow.up", "Send message", sendId, filled: true) { Task { await sendText() } }.disabled(busy || target == nil)
                        .transition(.scale(scale: 0.5).combined(with: .opacity))
                }
            }.animation(Motion.quick(reduceMotion), value: nothingToSend)
        }
        // a feed question answered in the browser, expired or taken back meanwhile: answering mode ends (as for the older card)
        .onChange(of: reply?.request.map { Self.isOpen($0, in: model) }) { _, open in
            if !busy, open == false { endAnsweringClosed() }
        }
    }
    private var mic: some View {
        Image(systemName: "mic").themeFont(20).dynamicTypeSize(...DynamicTypeSize.xxxLarge).foregroundStyle(Theme.onBrand).frame(width: 44, height: 44)
            .background(Theme.brand, in: Circle()).contentShape(Circle()).opacity(target == nil ? 0.4 : 1)
            // ORCH-4236 (owner q2, 15 Dec): recording starts on the touch, no wait. A short tap keeps it going hands-free
            // (the recording row's Send, where the mic was, stops and sends it); a hold sends on release; slide left
            // cancels, slide up locks.
            // In screen coordinates: the button moves with the finger, its own coordinates would move along.
            .gesture(DragGesture(minimumDistance: 0, coordinateSpace: .global).onChanged { value in
                guard target != nil, !busy else { return }
                if !holding {
                    holding = true; cancelledHold = false; pressedAt = Date()
                    holdTask = Task { await startRecording(lock: false) }
                }
                slide = cancelledHold || locked ? 0 : max(-90, min(0, value.translation.width))
                if value.translation.width < -90 && !cancelledHold { cancelledHold = true; holdTask?.cancel(); discard(); cancellation += 1 }
                else if value.translation.height < -60, recording || starting { locked = true }
            }.onEnded { value in
                let wasRecording = recording
                // A tap: keep recording hands-free. Set before `holding` drops, so a microphone still starting keeps going.
                if holding, !locked, !cancelledHold, ComposerRules.isTap(seconds: Date().timeIntervalSince(pressedAt ?? Date()), moved: value.translation) {
                    locked = true
                }
                holding = false; pressedAt = nil
                withAnimation(Motion.quick(reduceMotion)) { slide = 0 }
                if locked || cancelledHold { return }
                if wasRecording { Task { await sendRecording() } }
            })
            .accessibilityLabel("Record voice message").accessibilityAddTraits(.isButton)
            .accessibilityIdentifier("composer-mic")
            .accessibilityAction(named: "Record voice message") { toggleAccessibleRecording() }
            .accessibilityAction { toggleAccessibleRecording() }
    }
    private var recordingRow: some View {
        VStack(spacing: 4) {
            if locked && recording { ScreenStaysOnChip().padding(.bottom, 4) }
            if busy { Text("Writing it down…").themeFont(13).foregroundStyle(Theme.muted) }
            let layout = typeSize.isAccessibilitySize ? AnyLayout(VStackLayout(spacing: 4)) : AnyLayout(HStackLayout(spacing: 4))
            layout {
                if locked || !recording { control("trash", "Discard recording", "rec-trash") { discard(); cancellation += 1 }.disabled(busy) }
                else { Circle().fill(Theme.danger).frame(width: 12, height: 12).accessibilityLabel("Recording") }
                Text(clock(duration)).themeFont(13).monospacedDigit()
                if recording {
                    waveform
                    if !locked {
                        Text("‹ Slide to cancel").themeFont(13).foregroundStyle(Theme.muted)
                            .offset(x: reduceMotion ? 0 : slide)
                            .opacity(max(0, 1 + Double(slide) / 40))   // gone before it reaches the sound bars
                    }
                } else if !segments.isEmpty {
                    control(playing ? "pause.fill" : "play.fill", playing ? "Pause preview" : "Play preview", "rec-play") { togglePlayback() }
                    Slider(value: $playhead, in: 0...max(segments.first?.duration ?? 0, 0.01), onEditingChanged: { _ in player?.currentTime = playhead })
                        .accessibilityLabel("Recording position").accessibilityIdentifier("rec-scrub")
                }
                if locked || !recording {
                    if recording { control("pause", "Pause recording", "rec-pause") { collect() } }
                    else { control("mic", "Resume recording", "rec-resume") { Task { await startRecording(lock: true) } }.disabled(busy) }
                    control("arrow.up", "Send recording", "rec-send", filled: true) { Task { await sendRecording() } }.disabled(busy || starting)
                } else {
                    Color.clear.frame(width: 44, height: 44)
                }
            }
        }.transition(.move(edge: .bottom).combined(with: .opacity))
            // The hold gesture is not reachable with VoiceOver / Switch Control: the recording row offers the same choices.
            .accessibilityAction(named: "Cancel recording") { discard(); cancellation += 1 }
            .accessibilityActions { if recording && !locked { Button("Lock recording") { locked = true } } }
    }
    private var waveform: some View {
        HStack(spacing: 3) {
            ForEach(Array((recorder?.levels ?? []).enumerated()), id: \.offset) { _, level in
                Capsule(style: .continuous).fill(Theme.muted).frame(width: 3, height: 4 + 22 * level)
            }
        }.frame(maxWidth: .infinity, minHeight: 28).animation(reduceMotion ? nil : .linear(duration: 0.08), value: recorder?.levels).accessibilityHidden(true)
    }
    private func control(_ symbol: String, _ label: String, _ id: String, filled: Bool = false, action: @escaping () -> Void) -> some View {
        Button(action: action) { Image(systemName: symbol).themeFont(20).dynamicTypeSize(...DynamicTypeSize.xxxLarge).frame(width: 44, height: 44)
            .foregroundStyle(filled ? Theme.onBrand : Theme.brand).background(filled ? Theme.brand : .clear, in: Circle()) }
            .buttonStyle(PressStyle()).accessibilityLabel(label).accessibilityIdentifier(id)
    }
    private func clock(_ seconds: Double) -> String { clockText(seconds) }
    /// Typing "@" lists the members (draft A screen 77): "Tagging a workspace gives it a task".
    private func mentionPicker(_ shown: [Mentionable]) -> some View {
        VStack(alignment: .leading, spacing: 0) {
            if shown.contains(where: { $0.isWorkspace }) {
                Text("Tagging a workspace gives it a task").themeFont(13).foregroundStyle(Theme.muted)
                    .padding(.horizontal, 12).padding(.vertical, 8)
            }
            ForEach(shown) { m in
                Button {
                    text = MentionRules.insert(m, into: text)
                    if m.isWorkspace, !tagged.contains(m.id) { tagged.append(m.id) }
                } label: {
                    HStack(spacing: 12) {
                        WorkspaceBadge(name: m.name, icon: m.icon, color: m.color, size: 32)
                        Text(m.name).themeFont(17, .semibold)
                        Spacer(minLength: 4)
                        Text(m.isWorkspace ? "Workspace" : "Person").themeFont(14).foregroundStyle(Theme.muted)
                    }.padding(.horizontal, 12).frame(minHeight: 48).contentShape(Rectangle())
                }.buttonStyle(PressStyle()).foregroundStyle(Theme.text).accessibilityIdentifier("mention-\(m.id)")
                    .accessibilityHint(m.isWorkspace ? "Gives them a task" : "")
                if m.id != shown.last?.id { Rectangle().fill(Theme.border).frame(height: 0.5).padding(.leading, 56) }
            }
        }.accessibilityElement(children: .contain).accessibilityIdentifier("mention-picker")
    }
    private func dispatch(_ draft: MessageDraft, to target: SendTarget) async throws {
        var draft = draft
        draft.humanReview = humanReview
        if let groupKey { try await model.sendGroup(draft, key: groupKey) }
        // ORCH-3540: a new topic is handed over once it is saved on the phone; it leaves in the back
        else { try await model.send(draft, to: target, wait: !ComposerRules.handsOverAtOnce(target)) }
    }
    private func sendText() async {
        guard let target, !busy else { return }
        let trimmedText = text.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !nothingToSend else { return }
        if let ask = ComposerRules.keyAsk(text, target: target, answering: isAnswering,
                                          workspaceKeepsKeys: groupKey == nil && model.v2.keepsKeys?.contains(target.workspace) == true) {
            focused = false; keyAsk = ask; return
        }
        if ComposerRules.freesFieldOnSend(target: target, answering: isAnswering) { await sendFreely(target); return }
        model.haptic(isAnswering ? .light : .firm)
        busy = true; error = nil; micError = false
        defer { busy = false }
        if let card = reply?.request { await sendOwnWords(trimmedText, to: card, target: target); return }
        do {
            if let q = reply?.answering {
                if q.isReview && q.id != currentReviewId {
                    endAnsweringClosed(message: currentReviewId == nil ? "This review is closed." : "This review was updated."); return
                }
                if q.isReview && ReviewRules.isReservedAnswer(trimmedText) {
                    error = "Write what should change."; return
                }
                // Closed meanwhile (answered here, elsewhere, or an option is being sent): keep what was typed, say why.
                if !Self.isOpen(q, in: model) || model.pendingAnswers[q.id] != nil || model.queuedAnswers[q.id] != nil {
                    endAnsweringClosed(sending: model.pendingAnswers[q.id] != nil || model.queuedAnswers[q.id] != nil); return
                }
                let typed = text
                let files = answerFiles
                let words = String(String.UnicodeScalarView(
                    WorkspaceRequestCard.ownWords(AnswerFiles.words(trimmedText, names: files.map(\.name)), card: q.message.body.requestCard).unicodeScalars.prefix(2000)))
                if files.isEmpty {
                    await model.answer(q, with: words)
                    if model.answers[q.id] == nil && model.queuedAnswers[q.id] == nil {
                        error = "Your answer was not sent. Try again."
                        return
                    }
                } else {
                    try await model.answerWithFiles(files, to: q.id, question: q, answer: words, typed: trimmedText, in: target)
                    handedOver(files)
                }
                if reply?.answering?.id == q.id {
                    // The field stayed open while the answer went out: what was typed meanwhile stays, else the draft comes back.
                    if !ComposerRules.keepsTypedAfterAnswer(sent: typed, now: text) { text = "" }
                    else { savedDraft = nil; model.drafts[draftKey(target)] = text }
                    reply = nil; restoreDraft()
                }
            } else {
                let sent = text
                let replyTo = reply?.messageId, quoted = reply
                text = ""; model.drafts[draftKey(target)] = nil; reply = nil
                var draft = MessageDraft(text: sent, replyTo: replyTo)
                draft.keptKey = takeKept(for: sent)
                let wasTagged = tagged
                draft.mentions = MentionRules.kept(tagged, in: sent, mentionables: mentionables)
                tagged = []
                do { try await dispatch(draft, to: target) }
                catch {
                    if tagged.isEmpty { tagged = wasTagged }   // Send again keeps who was tagged
                    if keptKey == nil { keptKey = draft.keptKey }
                    // Never overwrite what was typed meanwhile. The quote comes back too, so Send again is the same message.
                    if text.isEmpty { text = sent; model.drafts[draftKey(target)] = sent; if reply == nil { reply = quoted } }
                    throw error
                }
            }
            success += 1; onSent?()
        } catch { self.error = error.localizedDescription }
    }
    /// Own words to a feed question: settled by the relay at once. Not taken: the words stay in the field.
    private func sendOwnWords(_ words: String, to card: RequestCard, target: SendTarget) async {
        let sending = model.v2Chosen[card.id] != nil || model.v2Pending[card.id] != nil || model.keptAnswer(to: card.id)?.isWaiting == true
        guard Self.isOpen(card, in: model), !sending else { endAnsweringClosed(sending: sending); return }
        let typed = text
        let files = answerFiles
        let own = String(String.UnicodeScalarView(
            WorkspaceRequestCard.ownWords(AnswerFiles.words(words, names: files.map(\.name)), card: card.workspaceRequest).unicodeScalars.prefix(2000)))
        if files.isEmpty {
            await model.answerRequest(card, option: .own(own))
            guard model.v2Accepted[card.id] != nil else {
                guard Self.isOpen(card, in: model) else { endAnsweringClosed(); return }
                model.setV2Answer(card.id, failed: .some(nil))   // the words are here in the field, not on the card
                error = "Your answer was not sent. Try again."
                return
            }
        } else {
            do { try await model.answerRequest(card, words: own, typed: words, files: files, in: target); handedOver(files) }
            catch { self.error = error.localizedDescription; return }
        }
        if reply?.request?.id == card.id {
            if !ComposerRules.keepsTypedAfterAnswer(sent: typed, now: text) { text = "" }
            else { savedDraft = nil; model.drafts[draftKey(target)] = text }
            reply = nil; restoreDraft()
        }
        success += 1; onSent?()
    }
    static func isOpen(_ card: RequestCard, in model: AppModel) -> Bool { model.v2.requests[card.id]?.isOpen == true }

    /// Type the next message right after Send (ORCH-3434): the field is empty and free on the tap, the bubble shows at
    /// once with its marks (Sending, Sent, Delivered; a refused one says "Not sent · Try again" on the bubble). Only a
    /// draft the phone could not even keep comes back into the field (when nothing new was typed meanwhile).
    private func sendFreely(_ target: SendTarget) async {
        error = nil; micError = false
        let sent = text
        let replyTo = reply?.messageId, quoted = reply
        let files = answerFiles   // left from an answer whose question closed meanwhile
        text = ""; model.drafts[draftKey(target)] = nil; reply = nil; answerFiles = []
        guard !sent.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty || !files.isEmpty else { return }
        var draft = MessageDraft(text: sent, files: files, replyTo: replyTo)
        draft.keptKey = takeKept(for: sent)
        let wasTagged = tagged
        draft.mentions = MentionRules.kept(tagged, in: sent, mentionables: mentionables)
        tagged = []
        model.haptic(.firm); onSent?()
        do { try await dispatch(draft, to: target); MediaSelection.files(files, caption: nil).cleanUp() }
        catch {
            if answerFiles.isEmpty { answerFiles = files }
            if tagged.isEmpty { tagged = wasTagged }
            if keptKey == nil { keptKey = draft.keptKey }
            if text.isEmpty { text = sent; model.drafts[draftKey(target)] = sent; if reply == nil { reply = quoted } }
            self.error = error.localizedDescription
        }
    }
    /// ORCH-3550: the kept key goes with this text only while the text still names it; else it is forgotten.
    private func takeKept(for sent: String) -> KeptKey? {
        defer { keptKey = nil }
        guard let k = keptKey, sent.contains("[key \(k.name)]"), groupKey == nil, let target,
              model.v2.keepsKeys?.contains(target.workspace) == true else { return nil }
        return k
    }
    /// A free-text answer goes only to a question that is still open: listed by the relay and not answered on this phone.
    static func isOpen(_ q: Question, in model: AppModel) -> Bool {
        model.answers[q.id] == nil && model.questions.contains { $0.id == q.id }
    }
    /// The one way answering mode ends because the question closed (answered here, on the dashboard or another phone, or an
    /// option is being sent). Typed answer text is never dropped or silently re-targeted: with text, it stays in the field,
    /// the chip goes and the person is told why (the next Send is then a plain message they can see coming); without text
    /// the conversation draft comes back.
    private func endAnsweringClosed(sending: Bool = false, message: String? = nil) {
        if text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty && answerFiles.isEmpty {
            reply = nil; restoreDraft()
        } else {
            savedDraft = nil; reply = nil
            error = message ?? (sending ? "Your chosen answer is being sent." : "This question is already answered.")
        }
    }
    private func restoreDraft() {
        guard let savedDraft else { return }
        text = savedDraft; self.savedDraft = nil
    }
    /// A photo, file or place from the "+" sheet: goes through the outbox like any message; the picker's temp files are removed after.
    private func sendMedia(_ selection: MediaSelection) async {
        if isAnswering, case .files(let files, _) = selection {   // they wait beside the words until Send
            let room = max(0, AnswerFiles.most - answerFiles.count)
            answerFiles += files.prefix(room)
            if files.count > room {
                MediaSelection.files(Array(files.dropFirst(room)), caption: nil).cleanUp()
                error = "At most \(AnswerFiles.most) files go with one answer."
            }
            focused = true
            return
        }
        defer { selection.cleanUp() }
        guard let target, !isAnswering else { return }
        let draft: MessageDraft
        switch selection {
        case .files(let files, let caption): draft = MessageDraft(text: caption, files: files, replyTo: reply?.messageId)
        case .location(let place): draft = MessageDraft(location: place, replyTo: reply?.messageId)
        }
        model.haptic(.firm)
        do { try await dispatch(draft, to: target); reply = nil; success += 1; onSent?() }
        catch { self.error = error.localizedDescription; micError = false }
    }
    private func startRecording(lock: Bool) async {
        guard !isAnswering, target != nil, !recording, !starting, !busy else { return }
        // `|| locked`: a tap may end before this runs and has already asked to keep recording.
        stopPlayback(); error = nil; micError = false; starting = true; locked = lock || locked
        model.haptic(.firm)
        let generation = UUID(); recordingGeneration = generation
        let r = model.makeVoiceRecorder(); recorder = r
        do {
            try await r.start()
            // `locked`, not `lock`: a hold that turned into a tap (or slid up) while the microphone started keeps recording.
            if Task.isCancelled || recordingGeneration != generation || (!locked && !holding) { r.cancel(); if recordingGeneration == generation { recorder = nil } }
        } catch {
            self.error = r.error?.replacingOccurrences(of: "Settings to record.", with: "Settings to dictate.") ?? "Could not start the microphone."
            micError = true; r.cancel(); recorder = nil; locked = false   // the mic shows again for another try
        }
        starting = false
    }
    private func collect() {
        if let recorder { segments += recorder.stop(); self.recorder = nil }
        locked = true
    }
    private func sendRecording() async {
        guard !isAnswering, let target, !busy else { return }
        collect()
        guard segments.reduce(0, { $0 + $1.duration }) >= 1 else {
            discard()   // too short to be a memo: say so instead of dropping it silently (the same hint as a plain tap)
            hint = true; hintTask?.cancel()
            hintTask = Task { try? await Task.sleep(for: .seconds(2)); if !Task.isCancelled { hint = false } }
            return
        }
        stopPlayback(); busy = true; error = nil; micError = false
        defer { busy = false }
        let replyId = reply?.messageId
        model.haptic(.firm)
        do {
            while let segment = segments.first {
                if groupKey == nil {
                    // ORCH-3434: the bubble shows at once, its words fill in once written down (the outbox keeps a copy)
                    try await model.sendVoiceAtOnce(segment, replyTo: replyId, to: target)
                } else {
                    let draft = await model.voiceDraft(for: segment)
                    try await dispatch(MessageDraft(voice: draft, replyTo: replyId), to: target)
                }
                segments.removeFirst(); try? FileManager.default.removeItem(at: segment.url)
            }
            locked = false; reply = nil; success += 1; onSent?()
        } catch { self.error = error.localizedDescription }
    }
    private func discard() {
        guard !busy else { return }
        recordingGeneration = UUID()
        stopPlayback(); recorder?.cancel(); recorder = nil
        for segment in segments { try? FileManager.default.removeItem(at: segment.url) }
        segments = []; locked = false
    }
    private func toggleAccessibleRecording() {
        guard !isAnswering, target != nil, !busy else { return }
        Task { if recording { await sendRecording() } else { await startRecording(lock: true) } }
    }
    private func stopPlayback() { playbackTask?.cancel(); player?.stop(); player = nil; playing = false; playhead = 0 }
    private func togglePlayback() {
        if playing { player?.pause(); playing = false; playbackTask?.cancel(); return }
        guard let first = segments.first else { return }
        do {
            if player == nil { AudioSession.playback(); player = try AVAudioPlayer(contentsOf: first.url) }
            if playhead >= first.duration { playhead = 0 }
            player?.currentTime = playhead; playing = player?.play() == true
            playbackTask = Task {
                while !Task.isCancelled, playing {
                    try? await Task.sleep(for: .milliseconds(100))
                    guard !Task.isCancelled else { return }
                    playhead = player?.currentTime ?? 0; playing = player?.isPlaying == true
                }
            }
        } catch { self.error = "Could not play the recording." }
    }
}

/// Pictures and files that go with an answer in own words (ORCH-6291).
enum AnswerFiles {
    /// As many as one message takes (relay-api.md `attachments`).
    static let most = 10
    private static func seeLine(_ names: [String]) -> String {
        "See " + names.prefix(most).map { String($0.split(whereSeparator: \.isNewline).joined(separator: " ").prefix(80)) }.joined(separator: ", ")
    }
    /// How many characters of the typed words go out: an answer holds 2000, less what the file names and a card's own
    /// first words take.
    static func room(names: [String], card: WorkspaceRequestCard?) -> Int {
        let files = names.isEmpty ? 2000 : 1990 - seeLine(names).unicodeScalars.count
        return min(files, 2000 - WorkspaceRequestCard.ownWords("", card: card).unicodeScalars.count)
    }
    /// The line under the field, from 200 characters before the end; past it, it says what is left out (ORCH-6572).
    static func counter(_ typed: String, names: [String], card: WorkspaceRequestCard?) -> (words: String, over: Bool)? {
        let count = typed.trimmingCharacters(in: .whitespacesAndNewlines).unicodeScalars.count, limit = room(names: names, card: card)
        guard count > limit - 200 else { return nil }
        guard count > limit else { return ("\(count)/\(limit)", false) }
        return ("\(count)/\(limit) · only the first \(limit) characters are sent", true)
    }
    /// The answer with the names of its files, so the helper knows what belongs to it. An answer is at most 2000 characters
    /// and never empty: files alone answer as "See plan.pdf".
    static func words(_ typed: String, names: [String]) -> String {
        guard !names.isEmpty else { return typed }
        let see = seeLine(names)
        guard !typed.isEmpty else { return see }
        return String(String.UnicodeScalarView(typed.unicodeScalars.prefix(1990 - see.unicodeScalars.count))) + "\n" + see
    }
}

/// What the composer does on Send (ORCH-3434).
enum ComposerRules {
    /// ORCH-3550: typed text (never an answer to a question) that holds a password or token opens the key sheet before
    /// Send. Keep is offered only when the workspace can keep the value out of its files; until it says so, only Remove.
    static func keyAsk(_ text: String, target: SendTarget, answering: Bool, workspaceKeepsKeys: Bool = false) -> KeyAsk? {
        guard !answering else { return nil }
        let found = KeyHints.find(text)
        if found == .none { return nil }
        return KeyAsk(found: found, canKeep: workspaceKeepsKeys, forTicket: target.ticket != nil)
    }
    /// A new topic does not wait for the relay (ORCH-3540): saved on the phone is enough to open its placeholder and go on.
    static func handsOverAtOnce(_ target: SendTarget) -> Bool {
        if case .newTopic = target { return true }
        return false
    }
    /// A plain message in an open chat leaves the field free at once. An answer to a question waits for its outcome (it
    /// may close the question); a new topic opens its chat once it is saved on the phone (ORCH-3540).
    /// ORCH-4236: a press of the mic shorter than this (and without a slide) is a tap: recording goes on hands-free.
    static let tapSeconds = 0.35
    static func isTap(seconds: Double, moved: CGSize) -> Bool {
        seconds < tapSeconds && abs(moved.width) < 30 && abs(moved.height) < 30
    }
    /// ORCH-4236: the field stays open while an answer sends. Typed text that differs from what was sent was written
    /// meanwhile and stays in the field; otherwise the field empties and the conversation draft comes back.
    static func keepsTypedAfterAnswer(sent: String, now: String) -> Bool {
        let fresh = now.trimmingCharacters(in: .whitespacesAndNewlines)
        return !fresh.isEmpty && fresh != sent.trimmingCharacters(in: .whitespacesAndNewlines)
    }
    static func freesFieldOnSend(target: SendTarget, answering: Bool) -> Bool {
        if answering { return false }
        if case .newTopic = target { return false }
        return true
    }
}

/// A member that can be tagged with @: a workspace (a tag gives it a task) or a person.
struct Mentionable: Identifiable, Equatable {
    let id: String
    let name: String
    var icon: String? = nil
    var color: String? = nil
    var isWorkspace: Bool { id.hasPrefix("ws_") }
}

/// The @ picker's rules: the word being typed, matching names, inserting the name, and which tags survive edits.
enum MentionRules {
    /// "please ask @Man" -> "Man"; nil when the last word does not start with @.
    static func query(_ text: String) -> String? {
        guard let at = text.lastIndex(of: "@") else { return nil }
        if at != text.startIndex, let before = text[..<at].last, !before.isWhitespace { return nil }
        let q = String(text[text.index(after: at)...])
        return q.contains(where: { $0.isNewline }) || q.count > 30 || q.hasSuffix(" ") ? nil : q
    }

    static func matches(_ all: [Mentionable], query: String) -> [Mentionable] {
        let q = query.lowercased()
        return all.filter { q.isEmpty || $0.name.lowercased().hasPrefix(q) || $0.name.lowercased().contains(" " + q) }
    }

    static func insert(_ m: Mentionable, into text: String) -> String {
        guard let at = text.lastIndex(of: "@") else { return text + "@\(m.name) " }
        return String(text[..<at]) + "@\(m.name) "
    }

    /// Workspace ids still named as "@Name" in the text that is sent (a tag deleted while typing is dropped).
    static func kept(_ tagged: [String], in text: String, mentionables: [Mentionable]) -> [String] {
        tagged.filter { id in
            guard let m = mentionables.first(where: { $0.id == id }) else { return false }
            // "@Ann" must stand alone: "@Anna" or "@Annex" is not a tag of Ann.
            let pattern = "@" + NSRegularExpression.escapedPattern(for: m.name) + "(?![\\p{L}\\p{N}_-])"
            return text.range(of: pattern, options: .regularExpression) != nil
        }
    }
}

/// "Screen stays on while you talk" (owner 29 Nov, draft A screen 29): shown while a recording keeps the phone awake.
struct ScreenStaysOnChip: View {
    var body: some View {
        Label("Screen stays on while you talk", systemImage: "sun.max").labelStyle(.titleAndIcon)
            .themeFont(15, .semibold).foregroundStyle(Theme.warn)
            .padding(.horizontal, 16).padding(.vertical, 8).background(Theme.warn.opacity(0.14), in: Capsule())
            .accessibilityIdentifier("screen-stays-on")
    }
}
