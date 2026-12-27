import SwiftUI
import WebKit

/// A finished result on Needs you (ORCH-5922). With one picture or page it is checked right here (ORCH-6361): the file
/// is on the card, Accept and Ask for changes under it. Every other result opens its ticket.
struct ResultCard: View {
    let result: NeedsYouRules.Result
    /// One of the first results: its file is loaded and shown.
    let shows: Bool
    let onOpen: () -> Void
    let onAskChanges: (ReplyPreview) -> Void
    var onRead: (() -> Void)? = nil
    @Environment(AppModel.self) private var model
    @AppStorage("workspaceAliasRevision") private var aliasRevision = 0
    @State private var shown = Seen()
    @State private var opened: String?
    @State private var viewing: ArtifactItem?

    /// What the card shows of which file: news of an earlier file say nothing about this one.
    private struct Seen: Equatable { var stamp = ""; var how = ResultLook.Shown.loading }

    private var name: String { model.workspace(result.workspace).map { WorkspaceAlias.name(for: $0) } ?? "Workspace" }
    private var look: ResultLook? { shows ? model.resultLook(workspace: result.workspace, ticket: result.ticket) : nil }
    private var request: RequestCard? { model.v2.requests[result.id] }
    private var question: Question? { model.questions.first { $0.id == result.id } }
    /// Accepted here: since when, while it can be undone.
    private var held: Date? { model.pendingAnswerAt[result.id] ?? model.v2Chosen[result.id]?.at }
    private var onItsWay: Bool { model.queuedAnswers[result.id] != nil || model.v2Pending[result.id] != nil }
    private var notSent: Bool {
        if model.v2Failed[result.id] != nil { return true }
        if let question, case .failed? = model.answerStatus(question) { return true }
        return false
    }

    var body: some View {
        let _ = aliasRevision
        let look = look
        VStack(alignment: .leading, spacing: 8) {
            heading
            if let look {
                ResultPreview(look: look, onShown: { shown = Seen(stamp: look.stamp, how: $0) }) { viewing = look.item }.id(look.stamp)
            }
            if let held { undo(since: held) }
            else if onItsWay { accepted }
            else { buttons(look) }
            if let onRead, held == nil, !onItsWay { MarkReadButton(id: result.id, read: onRead) }
        }
        .cardFrame(waits: false)
        .accessibilityElement(children: .contain)
        .fullScreenCover(item: $viewing) { item in
            ArtifactViewer(item: item) { seen in if seen == look?.item { opened = look?.stamp } }
        }
        // the light row of a ticket names no files: its computer is asked for the page, as when the ticket is opened
        .task(id: "\(result.id)|\(shows)") {
            guard shows, !model.hasFullPage(workspace: result.workspace, ticket: result.ticket) else { return }
            await model.loadTicket(workspace: result.workspace, ticket: result.ticket, opened: false)
        }
    }

    private var heading: some View {
        Button(action: onOpen) {
            VStack(alignment: .leading, spacing: 4) {
                HStack(spacing: 6) {
                    Text(NeedsYouRules.place("Result", workspace: name, key: result.key, time: ShellTime.short(result.at)))
                        .themeFont(13).foregroundStyle(Theme.muted)
                    Spacer(minLength: 0)
                    ShellChevron()
                }
                Text(result.title).themeFont(17, .semibold).foregroundStyle(Theme.text).fixedSize(horizontal: false, vertical: true)
                if let words { Text(words).themeFont(15).foregroundStyle(Theme.muted).lineLimit(3) }
            }.multilineTextAlignment(.leading).frame(maxWidth: .infinity, minHeight: 44, alignment: .leading).contentShape(Rectangle())
        }.buttonStyle(PressStyle()).accessibilityElement(children: .combine).accessibilityIdentifier("needs-open-\(result.id)")
    }
    /// What the helper says about it, in its own words.
    private var words: String? {
        let ticket = model.ticket(result.workspace, result.ticket)
        return [ticket?.view?.summary, ticket?.kind == "result" ? ticket?.text : nil].lazy.compactMap { $0?.trimmingCharacters(in: .whitespacesAndNewlines) }
            .first { !$0.isEmpty && $0 != result.title }
    }

    @ViewBuilder private func buttons(_ look: ResultLook?) -> some View {
        if notSent {
            Text(NeedsYouRules.notSent).themeFont(13).foregroundStyle(Theme.danger).accessibilityIdentifier("needs-not-sent-\(result.id)")
        }
        let how = look.map { shown.stamp == $0.stamp ? shown.how : .loading } ?? .failed
        switch ResultLook.button(shown: how, opened: look != nil && opened == look?.stamp) {
        case .open:
            Button(NeedsYouRules.openResult, action: onOpen).buttonStyle(ChoiceButtonStyle(primary: true))
                .accessibilityIdentifier("needs-result-\(result.id)")
        case .look:
            ChoiceRow {
                Button(NeedsYouRules.openFull) { viewing = look?.item }.buttonStyle(ChoiceButtonStyle(primary: true))
                    .accessibilityIdentifier("needs-full-\(result.id)")
                askChanges
            }
        case .accept:
            ChoiceRow {
                Button("Accept") { if let look { model.acceptResult(result, seen: look.stamp) } }.buttonStyle(ChoiceButtonStyle(primary: true))
                    .accessibilityIdentifier("needs-accept-\(result.id)")
                askChanges
            }
        }
    }
    private var askChanges: some View {
        Button("Ask for changes") {
            if let request { onAskChanges(ReplyPreview(messageId: request.id, title: "Changes:", quote: "", request: request)) }
            else if let question { onAskChanges(ReplyPreview(messageId: question.id, title: "Changes:", quote: "", answering: question)) }
            else { onOpen() }
        }.buttonStyle(ChoiceButtonStyle()).accessibilityIdentifier("needs-changes-\(result.id)")
    }

    private var accepted: some View {
        Label("Accepted", systemImage: "checkmark").themeFont(15, .semibold).foregroundStyle(Theme.brand)
            .frame(minHeight: 44).accessibilityIdentifier("needs-accepted-\(result.id)")
    }
    private func undo(since: Date) -> some View {
        VStack(alignment: .leading, spacing: 0) {
            accepted
            UndoCountdown(answer: "Accept", seconds: model.v2Chosen[result.id]?.hold ?? model.acceptHold, start: since, undoId: "undo-\(result.id)") {
                if let question, model.pendingAnswers[result.id] != nil { model.undoAnswer(question) } else { model.undoRequest(result.id) }
            }
        }
    }
}

/// The picture or page of a result at the card's width: all of it, or its start when it is longer than the card. A tap
/// opens it in full.
private struct ResultPreview: View {
    let look: ResultLook
    let onShown: (ResultLook.Shown) -> Void
    let onOpen: () -> Void
    @Environment(AppModel.self) private var model
    @Environment(\.artifactLoader) private var loader
    @State private var content = Content.loading
    @State private var ratio = 0.6
    /// The page's store of comments: none are made on a card.
    @State private var store = PinStore()

    private enum Content { case loading, failed, picture(UIImage), page(ArtifactSurfaceContent) }

    var body: some View {
        if case .failed = content { EmptyView() } else {
            Color.clear.aspectRatio(1 / ratio, contentMode: .fit)
                .overlay(alignment: .top) { surface }
                .background(Theme.surface3)
                .clipShape(RoundedRectangle(cornerRadius: Theme.Radius.m, style: .continuous))
                .overlay { RoundedRectangle(cornerRadius: Theme.Radius.m, style: .continuous).strokeBorder(Theme.border, lineWidth: 1) }
                .overlay {
                    Button(action: onOpen) { Color.clear.contentShape(Rectangle()) }.buttonStyle(.plain)
                        .accessibilityLabel(look.item.title).accessibilityHint("Opens it in full")
                        .accessibilityIdentifier("needs-preview-\(look.item.id)")
                }
                .task(id: model.connection == .unreachable) { await load() }
        }
    }

    @ViewBuilder private var surface: some View {
        switch content {
        case .loading: ProgressView().tint(Theme.muted).frame(maxWidth: .infinity, maxHeight: .infinity)
        case .failed: EmptyView()
        case .picture(let image): Image(uiImage: image).resizable().scaledToFill().accessibilityHidden(true)
        case .page(let page):
            HTMLSurface(content: page, commentMode: false, store: store, onFailure: { _ in fail() }, onFinished: measure)
                .allowsHitTesting(false).accessibilityHidden(true)
        }
    }

    private func fail() { content = .failed; onShown(.failed) }
    private func fits(_ fit: (ratio: Double, whole: Bool)) { ratio = fit.ratio; onShown(fit.whole ? .whole : .start) }

    private func show(_ data: Data, picture: Bool, name: String) async {
        guard data.count <= ResultLook.maxBytes else { return fail() }
        if picture {
            guard let image = await Thumbnail.decoded(id: look.stamp, data: data, maxPixel: 1600), image.size.width > 0 else { return fail() }
            content = .picture(image); fits(ResultLook.fit(height: image.size.height, width: image.size.width))
        } else {
            guard let html = String(data: data, encoding: .utf8) else { return fail() }
            page(.page(html: html, name: name))
        }
    }
    private func page(_ published: PublishContent) { ratio = ResultLook.maxHeight; content = .page(.publish(published)) }

    private func load() async {
        guard case .loading = content else { return }
        let item = look.item, name = item.name ?? item.title
        if let id = item.blobId {
            var data = await loader.blob?(id)
            if data == nil { data = await model.blob(id) }
            guard !Task.isCancelled else { return }
            guard let data else { return fail() }
            await show(data, picture: item.kind == .image, name: name)
        } else if let url = item.url, let link = PublishLink(url) {
            let published = try? await loader.publish(link)
            guard !Task.isCancelled else { return }
            switch published {
            case .file(let file)? where file.type.hasPrefix("image/"): await show(file.bytes, picture: true, name: file.name)
            case .page?, .bundle?: if let published { page(published) }
            default: fail()
            }
        } else { fail() }
    }

    /// Fonts and pictures of the page settle a moment after it is there.
    private func measure(_ view: WKWebView) {
        Task { @MainActor in
            try? await Task.sleep(for: .milliseconds(400))
            let value = try? await view.evaluateJavaScript(ResultLook.measure, contentWorld: AnchorScript.world)
            fits(ResultLook.measured(value))
        }
    }
}
