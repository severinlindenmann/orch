import Foundation
#if canImport(UIKit)
import UIKit
import ImageIO
import UniformTypeIdentifiers
#endif

// The Inbox tab (ORCH-4005): the workspace's Inbox as its newest `inbox_view` shows it, with this phone's own drops that
// are still on the phone on top, and the person's actions (Put on, Other ticket, New ticket, Delete, Undo) sent with
// `body.inbox` when their undo window ends.

extension AppModel {
    /// The newest Inbox view each workspace sent this phone, and when it arrived here.
    var inboxSnapshots: [String: (view: InboxSnapshot, receivedAt: String)] {
        var out: [String: (view: InboxSnapshot, receivedAt: String)] = [:]
        for pm in messages where !pm.fromPhone {
            guard let v = pm.message.body.inboxView else { continue }
            let ws = pm.workspaceId
            if InboxRules.newer(v, than: out[ws]?.view) { out[ws] = (v, pm.message.createdAt) }
        }
        return out
    }

    /// The workspaces the Inbox tab offers: those that sent a view first, then the other paired ones.
    var inboxWorkspaces: [(id: String, name: String)] {
        let known = workspaces.isEmpty ? pairedWorkspaces.map { ($0.id, $0.displayName) } : workspaces.map { ($0.id, OrchMobile.displayName($0.name)) }
        let have = inboxSnapshots
        return known.filter { !isHiddenHere($0.0) }.sorted { (have[$0.0] != nil ? 0 : 1, $0.1) < (have[$1.0] != nil ? 0 : 1, $1.1) }.map { (id: $0.0, name: $0.1) }
    }

    /// The view of one workspace as the person should see it now (their chosen actions shown as done).
    func inboxView(_ workspace: String) -> InboxSnapshot? {
        guard let v = inboxSnapshots[workspace]?.view else { return nil }
        return InboxRules.overlay(v, inboxPending.filter { $0.workspace == workspace })
    }

    /// Waiting items over every workspace: the tab's badge.
    var inboxWaitingCount: Int {
        inboxSnapshots.reduce(0) { n, e in isHiddenHere(e.key) ? n : n + InboxRules.overlay(e.value.view, inboxPending.filter { $0.workspace == e.key }).waiting }
    }

    /// The open tickets of a workspace the phone knows (newest work first), for Other ticket.
    func inboxTickets(_ workspace: String) -> [InboxSnapshot.TicketRef] {
        tickets.filter { $0.workspace == workspace && $0.ticket != nil && $0.status != .done }
            .sorted { $0.at > $1.at }
            .map { InboxSnapshot.TicketRef(id: $0.ticket!, key: $0.key, title: $0.displayTitle) }
    }

    // MARK: Actions

    /// Choose an action: it shows at once with Undo and is sent when the window ends (or at once in the background).
    func chooseInbox(_ action: InboxAction, workspace: String, words: String, target: InboxSnapshot.TicketRef? = nil) {
        guard action.isValid else { return }
        let p = InboxPending(workspace: workspace, action: action, words: words, target: target)
        inboxPending.append(p)
        haptic(action.do == .delete ? .warning : .light)
        inboxTimers[p.clientId] = Task { [weak self, undoDelay] in
            try? await Task.sleep(for: undoDelay)
            guard !Task.isCancelled else { return }
            await self?.sendInbox(p.clientId)
        }
    }

    /// Undo inside the window: nothing was sent. A put that was sent already is taken back with `back`, a sent
    /// delete with `restore`.
    func undoInbox(_ clientId: String) {
        guard let i = inboxPending.firstIndex(where: { $0.clientId == clientId }) else { return }
        let p = inboxPending[i]
        guard p.phase != .sending else { return }   // on its way: Undo comes back once it arrived (never a race)
        haptic(.light)
        if p.phase == .chosen || p.phase == .failed || p.phase == .refused {
            inboxTimers[clientId]?.cancel(); inboxTimers[clientId] = nil
            inboxPending.remove(at: i)
            return
        }
        inboxPending.remove(at: i)
        let items = p.action.items ?? []
        switch p.action.do {
        case .put, .new: chooseInboxNow(InboxAction(do: .back, items: items), workspace: p.workspace, words: "Taken back into the Inbox")
        case .delete: chooseInboxNow(InboxAction(do: .restore, items: items), workspace: p.workspace, words: "Back in the Inbox")
        default: break
        }
    }

    /// An action with no undo window of its own (the Undo of a sent action, the strip's Undo).
    func chooseInboxNow(_ action: InboxAction, workspace: String, words: String) {
        guard action.isValid else { return }
        let p = InboxPending(workspace: workspace, action: action, words: words)
        inboxPending.append(p)
        Task { await sendInbox(p.clientId) }
    }

    /// The app leaves the screen: every chosen action goes now (like chosen answers).
    func sendChosenInboxNow() {
        let ids = inboxPending.filter { $0.phase == .chosen }.map(\.clientId)
        guard !ids.isEmpty else { return }
        for id in ids { inboxTimers[id]?.cancel(); inboxTimers[id] = nil }
        #if canImport(UIKit)
        let holder = BackgroundTaskHolder()
        holder.id = UIApplication.shared.beginBackgroundTask(withName: "orch-inbox") { MainActor.assumeIsolated { holder.end() } }
        #endif
        Task { [weak self] in
            for id in ids { await self?.sendInbox(id) }
            #if canImport(UIKit)
            holder.end()
            #endif
        }
    }

    /// `POST /v1/phone/send` with `inbox` (with the envelope like every send). A lost answer is tried again with the same client_id.
    func sendInbox(_ clientId: String) async {
        guard let i = inboxPending.firstIndex(where: { $0.clientId == clientId }),
              inboxPending[i].phase == .chosen || inboxPending[i].phase == .failed else { return }
        inboxTimers[clientId] = nil
        inboxPending[i].phase = .sending
        let p = inboxPending[i]
        var request = SendRequest(to: p.workspace, clientId: p.clientId, general: true)
        request.inbox = p.action
        do {
            try request.validate()
            request.envelope = MessageSigner.envelope(forText: request, phoneId: credentials?.phoneId)
            _ = try await relayClient.send(request)
            if let j = inboxPending.firstIndex(where: { $0.clientId == clientId }) { inboxPending[j].phase = .sent; inboxPending[j].at = Date() }
            await refresh(quiet: true)
        } catch {
            if let j = inboxPending.firstIndex(where: { $0.clientId == clientId }) { inboxPending[j].phase = .failed }
            haptic(.error)
        }
        tidyInboxPending()
    }

    /// Drop pending actions the workspace did (its `done` names them ok) or that waited too long; one it refused
    /// stays, with its words, until the person closes it.
    func tidyInboxPending(now: Date = Date()) {
        let views = inboxSnapshots
        for i in inboxPending.indices where inboxPending[i].phase != .refused {
            if let a = InboxRules.answer(views[inboxPending[i].workspace]?.view, clientId: inboxPending[i].clientId), !a.ok {
                inboxPending[i].phase = .refused
                inboxPending[i].refusal = a.words ?? "Not done."
            }
        }
        inboxPending.removeAll { p in
            if p.phase == .refused { return false }
            if InboxRules.answer(views[p.workspace]?.view, clientId: p.clientId) != nil { return true }
            return p.phase == .sent && now.timeIntervalSince(p.at) > InboxRules.pendingWait
        }
    }

    /// The workspace's no to an action on these items (shown on that drop's card only).
    func inboxRefusal(_ workspace: String, items: Set<String>) -> InboxPending? {
        inboxPending.last { $0.workspace == workspace && $0.phase == .refused && !items.isDisjoint(with: $0.action.items ?? []) }
    }

    func closeInboxRefusal(_ clientId: String) { inboxPending.removeAll { $0.clientId == clientId } }

    /// Opening the tab: ask each workspace for a fresh view when this phone's is older than a minute.
    func loadInboxIfOld(now: Date = Date()) async {
        let views = inboxSnapshots
        for ws in inboxWorkspaces.map(\.id) {
            let at = views[ws].flatMap { ISO8601DateFormatter().date(from: $0.receivedAt) }
            if let at, now.timeIntervalSince(at) < InboxRules.loadAfter { continue }
            if let asked = inboxLoadAsked[ws], now.timeIntervalSince(asked) < InboxRules.loadAfter { continue }
            inboxLoadAsked[ws] = now
            var request = SendRequest(to: ws, clientId: UUID().uuidString.lowercased(), general: true)
            request.inbox = InboxAction(do: .load)
            guard (try? request.validate()) != nil else { continue }
            request.envelope = MessageSigner.envelope(forText: request, phoneId: credentials?.phoneId)
            _ = try? await relayClient.send(request)
        }
        await refresh(quiet: true)
    }

    // MARK: This phone's own drops

    /// What this phone shared that is not yet confirmed by the workspace ("On this phone"), newest first.
    var inboxLocalDrops: [(drop: SharedDrop, state: SharedDropState)] {
        guard mock == nil, let store = SharedDropStore.shared() else { return [] }
        return Array(store.all().map { (drop: $0, state: store.state($0.id)) }.filter { $0.state.confirmedAt == nil }.reversed())
    }

    /// The "+": files from the gallery, camera or files, or a voice note, saved like a share with "Inbox only"; the app
    /// sends them in the background.
    @discardableResult
    func dropIntoInbox(files: [(url: URL, name: String, type: String)], text: String?, workspace: String, voice: [Int: Int] = [:]) -> Bool {
        guard credentials != nil else { return false }
        if let mock {
            let names = files.map(\.name)
            Task { await mock.dropIntoInbox(files: names, text: text, workspace: workspace); await refresh(quiet: true) }
            return true
        }
        guard let store = SharedDropStore.shared() else { return false }
        do {
            try store.write(files: files, text: text, moving: true, workspace: workspace, voice: voice)
        } catch {
            message = "Could not keep that for the Inbox. Try again."
            return false
        }
        haptic(.firm)
        Task { await sendSharedDrops() }
        return true
    }

    // MARK: Previews of this phone's own pictures

    /// Folder of small previews this phone made of its own shared pictures (orch has no image library on the computer,
    /// and an iPhone photo is HEIC): Caches/inbox-thumbs/<group>/<name>.jpg.
    static var inboxThumbRoot: URL {
        FileManager.default.urls(for: .cachesDirectory, in: .userDomainMask)[0].appendingPathComponent("inbox-thumbs", isDirectory: true)
    }
    static func inboxThumbURL(batch: String, name: String) -> URL {
        inboxThumbRoot.appendingPathComponent(batch, isDirectory: true).appendingPathComponent(SharedDropStore.safeName(name) + ".jpg")
    }

    /// Before the phone lets go of a sent drop's files: keep a small preview of each picture (at most 600 px).
    func keepInboxThumbs(_ store: SharedDropStore) {
        #if canImport(UIKit)
        let fm = FileManager.default
        for d in store.all() {
            let st = store.state(d.id)
            guard let mid = st.messageId, st.confirmedAt == nil else { continue }
            let batch = InboxRules.batch(ofMessage: mid)
            for f in d.files where UTType(f.type)?.conforms(to: .image) == true {
                let out = Self.inboxThumbURL(batch: batch, name: f.name)
                guard !fm.fileExists(atPath: out.path) else { continue }
                let src = store.folder(d.id).appendingPathComponent(f.file)
                guard let s = CGImageSourceCreateWithURL(src as CFURL, nil),
                      let cg = CGImageSourceCreateThumbnailAtIndex(s, 0, [kCGImageSourceCreateThumbnailFromImageAlways: true,
                                                                         kCGImageSourceCreateThumbnailWithTransform: true,
                                                                         kCGImageSourceThumbnailMaxPixelSize: 600] as CFDictionary),
                      let jpg = UIImage(cgImage: cg).jpegData(compressionQuality: 0.7) else { continue }
                try? fm.createDirectory(at: out.deletingLastPathComponent(), withIntermediateDirectories: true)
                try? jpg.write(to: out, options: [.atomic, .completeFileProtectionUntilFirstUserAuthentication])
            }
        }
        // previews older than the Inbox keeps a put item's copy (7 days) plus a margin go
        if let names = try? fm.contentsOfDirectory(at: Self.inboxThumbRoot, includingPropertiesForKeys: [.contentModificationDateKey]) {
            for u in names {
                let at = (try? u.resourceValues(forKeys: [.contentModificationDateKey]))?.contentModificationDate ?? Date()
                if Date().timeIntervalSince(at) > 14 * 86400 { try? fm.removeItem(at: u) }
            }
        }
        #endif
    }
}
