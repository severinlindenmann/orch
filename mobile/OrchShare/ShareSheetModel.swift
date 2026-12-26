import Foundation
import UIKit
import UniformTypeIdentifiers

/// The state of the "Send to orch" sheet: what was shared (copied into a temporary folder first), where it goes, the
/// typed line and the voice note. Send saves it all into the app group as one drop and starts its upload.
@MainActor @Observable
final class ShareSheetModel {
    enum Phase: Equatable { case loading, ready, problem(String), done(String) }

    private(set) var phase: Phase = .loading
    private(set) var items: [SharedItem] = []
    private(set) var thumbnails: [UUID: UIImage] = [:]
    private(set) var words: [String] = []
    private(set) var meta: String?
    private(set) var context: ShareContext?
    var workspaceId: String? { didSet { if oldValue != workspaceId { target = .inbox; picked = nil } } }
    var target: ShareSheetRules.Target = .inbox
    /// A ticket chosen in "Other ticket" (shown at the top of Where to).
    var picked: ShareContext.TicketRow?
    var line = ""
    let voice = ShareVoice()
    /// The first drop says once that nothing is read by a helper until it is on a ticket.
    private(set) var showFirstNote = false

    @ObservationIgnored private let store: SharedDropStore?
    @ObservationIgnored private let tmp: URL
    @ObservationIgnored private var starter: ShareUploadStarter?
    @ObservationIgnored var close: (@MainActor () -> Void)?
    @ObservationIgnored var cancelRequest: (@MainActor () -> Void)?
    private static let seenKey = "orchShareSeenFirstNote"

    init(store: SharedDropStore? = SharedDropStore.shared()) {
        self.store = store
        tmp = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString, isDirectory: true)
        try? FileManager.default.createDirectory(at: tmp, withIntermediateDirectories: true)
        context = store?.context()
        workspaceId = ShareSheetRules.initialWorkspace(context?.workspaces.map(\.id) ?? [], last: store?.lastWorkspace())
        showFirstNote = !(UserDefaults(suiteName: SharedDropStore.appGroup)?.bool(forKey: Self.seenKey) ?? false)
    }

    var workspace: ShareContext.Workspace? { context?.workspaces.first { $0.id == workspaceId } }
    var workspaces: [ShareContext.Workspace] { context?.workspaces ?? [] }
    /// The ticket row offered first: the one picked in Other ticket, else the one open last on this phone.
    var firstTicket: (row: ShareContext.TicketRow, note: String)? {
        if let picked { return (picked, ShareSheetRules.pickedNote) }
        guard let ws = workspace, let id = ws.lastOpen, let row = ws.tickets.first(where: { $0.id == id }) else { return nil }
        return (row, ShareSheetRules.lastOpenNote)
    }
    var kinds: [ShareSheetRules.Kind] {
        items.map(\.kind) + (voice.phase == .recorded ? [.voice] : []) + words.map { $0.hasPrefix("http") ? .link : .text }
    }
    var canSend: Bool {
        phase == .ready && voice.phase != .recording && (!items.isEmpty || !words.isEmpty || voice.phase == .recorded
            || !line.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
    }
    var tmpFolder: URL { tmp }
    var maxFiles: Int { store?.maxFiles ?? 0 }
    var voiceFits: Bool { ShareSheetRules.voiceFits(files: items.count, most: maxFiles) }

    func choose(_ row: ShareContext.TicketRow) { picked = row; target = .ticket(id: row.id, label: row.label) }

    /// Copy what was shared, then show it. Files over the limits or that never come end in a plain problem line.
    func load(_ providers: [NSItemProvider]) async {
        guard let store else { return phase = .problem(ShareSheetRules.noWorkspace) }
        guard store.pairedPhone() != nil, context?.workspaces.isEmpty == false else { return phase = .problem(ShareSheetRules.notPaired) }
        store.clearUnfinished()
        var files: [SharedItem] = []
        do {
            for p in providers {
                if p.hasItemConformingToTypeIdentifier(UTType.url.identifier), !p.hasItemConformingToTypeIdentifier(UTType.fileURL.identifier) {
                    if let link = await ShareLoad.link(p), !words.contains(link) { words.append(link) }   // Safari often sends it twice
                } else if let type = ShareLoad.fileType(p) {
                    guard files.count < store.maxFiles else { return phase = .problem("At most \(store.maxFiles) files at once.") }
                    let item = try await ShareLoad.file(p, type: type, into: tmp)
                    let size = (try? FileManager.default.attributesOfItem(atPath: item.url.path)[.size] as? Int) ?? 0
                    guard size <= store.maxFileBytes else { return phase = .problem("\(item.name) is too big to send (25 MB at most).") }
                    files.append(item)
                } else if p.hasItemConformingToTypeIdentifier(UTType.plainText.identifier), let text = await ShareLoad.text(p), !words.contains(text) {
                    words.append(text)
                }
            }
        } catch ShareLoad.Problem.stuck {
            return phase = .problem("A file did not arrive from the other app. Try again.")
        } catch {
            return phase = .problem("orch could not read this. Try again.")
        }
        items = files
        phase = items.isEmpty && words.isEmpty ? .problem("There is nothing orch can keep in this.") : .ready
        for item in items.prefix(3) { thumbnails[item.id] = await ShareLoad.thumbnail(item) }
        if let first = items.first(where: { $0.kind == .photo }), let facts = ShareLoad.facts(first) {
            meta = ShareSheetRules.metaLine(taken: facts.taken, place: nil, camera: facts.camera)
            if let lat = facts.lat, let lon = facts.lon, let place = await ShareLoad.place(lat: lat, lon: lon) {
                meta = ShareSheetRules.metaLine(taken: facts.taken, place: place, camera: facts.camera)
            }
        }
    }

    /// Save it as one drop in the app group and start its upload; the sheet closes after a short "On its way" line.
    func send() {
        guard canSend, let store, let ws = workspaceId else { return }
        voice.stop()
        var files = items.map { (url: $0.url, name: $0.name, type: $0.type) }
        var voiceIndex: [Int: Int] = [:]
        if voice.phase == .recorded, let url = voice.url {   // the sheet offers no recording without room for it (voiceFits)
            voiceIndex[files.count] = voice.seconds
            files.append((url: url, name: "Voice note.m4a", type: UTType.mpeg4Audio.identifier))
        }
        let typed = line.trimmingCharacters(in: .whitespacesAndNewlines)
        let text = ([typed] + words).filter { !$0.isEmpty }.joined(separator: "\n")
        let pass = ShareUploadPass.read().flatMap { $0.phoneId == store.pairedPhone() ? $0 : nil }
        do {
            let drop = try store.write(files: files, text: text.isEmpty ? nil : text, moving: true, workspace: ws, ticket: target.ticketId,
                                       ticketLabel: target.ticketLabel, voice: voiceIndex,
                                       extensionUpload: pass != nil)
            store.setLastWorkspace(ws)
            UserDefaults(suiteName: SharedDropStore.appGroup)?.set(true, forKey: Self.seenKey)
            if let pass, !drop.files.isEmpty {
                let s = ShareUploadStarter(store: store)
                s.start(drop, pass: pass)
                starter = s
            }
            finish(ShareSheetRules.saved(target))
        } catch SharedDropStore.Problem.tooBig(let name) {
            phase = .problem("\(name) is too big to send (25 MB at most).")
        } catch SharedDropStore.Problem.notPaired {
            phase = .problem(ShareSheetRules.notPaired)
        } catch {
            phase = .problem("orch could not save this. Try again.")
        }
    }

    func cancel() {
        voice.discard()
        cleanUp()
        cancelRequest?()
    }

    private func finish(_ words: String) {
        phase = .done(words)
        Task {
            try? await Task.sleep(for: .milliseconds(1100))
            cleanUp()
            close?()
        }
    }

    private func cleanUp() { try? FileManager.default.removeItem(at: tmp) }
}
