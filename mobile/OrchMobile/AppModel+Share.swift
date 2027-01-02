import Foundation
#if canImport(UIKit)
import UIKit
#endif

// Send to orch (ORCH-4004): the app's half of the share sheet. It tells the share extension which workspaces and tickets
// there are (and which ticket was open last), sends what the extension saved (originals, in the background), and marks
// a share "In the workspace" once the workspace's ack names it; then the phone's copy of the files goes.

extension AppModel {
    static let shareLastOpenKey = "shareLastOpen"

    /// The ticket the person opened last on this phone, per workspace: the share sheet offers it first.
    func rememberOpenTicket(workspace: String, ticket: String) {
        var all = UserDefaults.standard.dictionary(forKey: Self.shareLastOpenKey) as? [String: String] ?? [:]
        guard all[workspace] != ticket else { return }
        all[workspace] = ticket
        UserDefaults.standard.set(all, forKey: Self.shareLastOpenKey)
        if let c = credentials, mock == nil, let store = SharedDropStore.shared() { store.setContext(shareContext(phone: c.phoneId)) }
    }

    /// What the share sheet shows: the paired workspaces and their open tickets, newest first (ids, keys and titles only).
    func shareContext(phone: String) -> ShareContext {
        let last = UserDefaults.standard.dictionary(forKey: Self.shareLastOpenKey) as? [String: String] ?? [:]
        let known = workspaces.isEmpty ? pairedWorkspaces.map { ($0.id, $0.displayName) } : workspaces.map { ($0.id, OrchMobile.displayName($0.name)) }
        let shown = known.filter { !isHiddenHere($0.0) }   // hidden on this phone (ORCH-6215); all hidden: a share still has a place to go
        return ShareContext(phone: phone, workspaces: (shown.isEmpty ? known : shown).map { id, name in
            let rows = tickets.filter { $0.workspace == id && $0.ticket != nil && $0.status != .done && !isSpaceChat(id, $0.ticket) }
                .sorted { $0.at > $1.at }
                .prefix(ShareContext.maxTickets)
                .map { ShareContext.TicketRow(id: $0.ticket!, key: $0.key, title: String($0.displayTitle.prefix(120))) }
            let open = last[id].flatMap { t in rows.contains { $0.id == t } ? t : nil }
            return ShareContext.Workspace(id: id, name: name, tickets: Array(rows), lastOpen: open)
        })
    }

    /// The workspace's answer to one of this phone's drop messages: its ack text, or nil while none came.
    func dropAnswer(for messageId: String) -> String? {
        if let m = messages.last(where: { !$0.fromPhone && $0.message.replyTo == messageId && $0.message.body.update?.kind == "ack" }) {
            return m.message.body.text
        }
        if let u = ack(for: messageId) { return u.text }
        if let n = v2.notes.values.first(where: { $0.replyTo == messageId && $0.updateKind == "ack" }) {
            return n.raw["body"]?["text"]?.string ?? n.summary
        }
        return nil
    }

    /// After each load: keep the share sheet's lists current, mark what the workspace confirmed, send what waits
    /// (also for a short while after the person leaves the app; big files go on in the background session).
    /// The app group also says which phone is paired (its id only), so the extension saves nothing while signed out.
    func sendSharedDrops() async {
        await restored()   // never hands the share sheet an empty list while the kept one is still being read
        guard let c = credentials, mock == nil, let store = SharedDropStore.shared() else { return }
        store.setPairedPhone(c.phoneId)
        ShareUploadPass.save(ShareUploadPass(relay: c.relay, phoneId: c.phoneId, token: c.token))   // the extension's upload pass
        store.setContext(shareContext(phone: c.phoneId))
        keepInboxThumbs(store)   // ORCH-4005: the Inbox tab's previews of this phone's own pictures
        SharedDropSender.confirm(store) { self.dropAnswer(for: $0) }
        let ids = workspaces.isEmpty ? pairedWorkspaces.map(\.id) : workspaces.map(\.id)
        // ORCH-4240: TestFlight builds, when turned on: the report after a freeze is one more drop
        if PerfLog.enabled { await FreezeReports.queueIfDue(store, workspaces: ids) }
        guard !store.pending().isEmpty else { return }
        guard !sendingDrops else { sendDropsAgain = true; return }
        sendingDrops = true
        defer { sendingDrops = false }
        #if canImport(UIKit)
        let holder = BackgroundTaskHolder()
        holder.id = UIApplication.shared.beginBackgroundTask(withName: "orch-drops") { MainActor.assumeIsolated { holder.end() } }
        defer { holder.end() }
        let uploads = BackgroundDropUploads.shared
        uploads.onFinished = { Task { @MainActor in await AppDelegate.model?.sendSharedDrops() } }
        let upload: SharedDropSender.Upload = { drop, file, url in
            await uploads.start(drop: drop, file: file, url: url, credentials: c)
            return nil   // the answer comes through the session's delegate
        }
        #else
        let upload: SharedDropSender.Upload? = nil
        #endif
        var passes = 0
        repeat {
            sendDropsAgain = false
            passes += 1
            let r = await SharedDropSender.send(store, as: c.phoneId, using: relayClient, workspaces: ids, upload: upload,
                                                words: { [weak self] url in await self?.dropWords(url) ?? .later }, key: PhoneKey.current())
            if !r.sent.isEmpty { await reloadMessages() }   // the ack may already be there
        } while sendDropsAgain && passes < 3
        keepInboxThumbs(store)   // ORCH-4005: the Inbox tab's previews of this phone's own pictures
        SharedDropSender.confirm(store) { self.dropAnswer(for: $0) }
    }

    /// One voice note of a drop to words, like every other voice message (ORCH-7056). Cut off in the background: later.
    func dropWords(_ url: URL) async -> DropWords.Heard {
        if let s = DropWords.seconds(url), s > DropWords.maxSeconds + 5 { return .note(DropWords.tooLong) }
        var t = await voiceTranscriber().transcribe(file: url, swissGerman: settings.swissGerman, corrected: nil)
        if t.failed {   // once more: the words are kept as they are from here on
            try? await Task.sleep(for: .seconds(3))
            t = await voiceTranscriber().transcribe(file: url, swissGerman: settings.swissGerman, corrected: nil)
        }
        #if canImport(UIKit)
        if t.failed || t.missing, UIApplication.shared.applicationState == .background { return .later }
        #endif
        if t.failed { return .note(DropWords.failed) }
        let said = t.text.trimmingCharacters(in: .whitespacesAndNewlines)
        return .note(said.isEmpty ? DropWords.silent : .init(text: said, spoken: true))
    }
}
