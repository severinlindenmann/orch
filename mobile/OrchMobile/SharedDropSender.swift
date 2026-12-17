import Foundation
import UniformTypeIdentifiers

/// The app's half of the share spike (ORCH-4003): every finished drop in the app group goes up as blobs through the
/// existing `POST /v1/phone/blobs`, byte for byte. The drop stays on the phone ("the phone keeps its copy until the
/// workspace confirms"); the message that hands the blobs to the workspace Inbox (kind `drop`) comes with ORCH-4004.
enum SharedDropSender {
    struct Result: Sendable, Equatable {
        var sent: [String] = []
        var waiting: [String] = []
    }

    static func send(_ store: SharedDropStore, as phone: String, using client: any RelayAPI, now: Date = Date()) async -> Result {
        var result = Result()
        for drop in store.pending() {
            guard drop.phone == phone else { store.remove(drop.id); continue }   // saved under another pairing
            var state = store.state(drop.id)
            guard state.sentAt == nil else { continue }
            var complete = true
            for f in drop.files where state.blobIds[f.file] == nil {
                let url = store.folder(drop.id).appendingPathComponent(f.file)
                guard let up = try? await client.uploadBlob(file: url, contentType: mime(f.type)), up.sha256 == f.sha256 else {
                    complete = false
                    break   // the next start tries again; blobs already up are kept in the state
                }
                state.blobIds[f.file] = up.blobId
                try? store.save(state, for: drop.id)
            }
            if complete {
                state.sentAt = ISO8601DateFormatter().string(from: now)
                try? store.save(state, for: drop.id)
                result.sent.append(drop.id)
            } else {
                result.waiting.append(drop.id)
            }
        }
        return result
    }

    static func mime(_ type: String) -> String { UTType(type)?.preferredMIMEType ?? "application/octet-stream" }
}
