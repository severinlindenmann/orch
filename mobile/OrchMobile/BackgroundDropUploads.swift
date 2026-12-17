#if canImport(UIKit)
import Foundation

/// Send to orch (ORCH-4004, spike finding 3): the shared originals go up in a background URLSession, so iOS finishes a
/// 25 MB video after the person left the app. One task per file (`taskDescription` = "<drop id>/<file>"), one at a
/// time (the relay takes one upload per phone at a time). The relay's answer (blob id, size, SHA-256) is written into the
/// drop's state on the main actor; then the app is asked to send again (`onFinished`), which sends the drop message
/// once every file is up. The same delegate takes the answers of the share extension's own session
/// (`ShareSessions.share`) when iOS wakes the app for it.
final class BackgroundDropUploads: NSObject, URLSessionDataDelegate, @unchecked Sendable {
    static let shared = BackgroundDropUploads()

    private let lock = NSLock()
    private var bodies: [String: Data] = [:]
    private var onFinishedValue: (@Sendable () -> Void)?
    private var sessions: [String: URLSession] = [:]
    /// Called after a file finished (or failed) in a background session.
    var onFinished: (@Sendable () -> Void)? {
        get { lock.withLock { onFinishedValue } }
        set { lock.withLock { onFinishedValue = newValue } }
    }

    /// The session of that name, made once per process (iOS hands its events to the delegate of a session made again).
    func session(_ identifier: String = ShareSessions.app) -> URLSession {
        lock.withLock {
            if let s = sessions[identifier] { return s }
            let s = URLSession(configuration: ShareSessions.configuration(identifier), delegate: self, delegateQueue: nil)
            sessions[identifier] = s
            return s
        }
    }

    /// Start the upload of one file unless it already runs.
    func start(drop: SharedDrop, file: SharedDrop.File, url: URL, credentials c: Credentials) async {
        let name = ShareSessions.describe(drop.id, file.file)
        let s = session()
        let running = await s.allTasks
        guard !running.contains(where: { $0.taskDescription == name && $0.state != .completed }) else { return }
        let pass = ShareUploadPass(relay: c.relay, phoneId: c.phoneId, token: c.token)
        guard let req = pass.uploadRequest(mime: SharedDropSender.mime(file.type), version: URLSessionRelayClient.appVersion) else { return }
        let task = s.uploadTask(with: req, fromFile: url)
        task.taskDescription = name
        task.resume()
    }

    /// iOS woke the app for a session's events (`AppDelegate` keeps the handler and calls it when they are handled).
    func wake(_ identifier: String) { _ = session(identifier) }

    private static func key(_ session: URLSession, _ task: URLSessionTask) -> String {
        "\(session.configuration.identifier ?? "")#\(task.taskIdentifier)"
    }

    // MARK: URLSessionDataDelegate

    func urlSession(_ session: URLSession, dataTask: URLSessionDataTask, didReceive data: Data) {
        let k = Self.key(session, dataTask)
        lock.withLock { bodies[k, default: Data()].append(data) }
    }

    func urlSession(_ session: URLSession, task: URLSessionTask, didCompleteWithError error: Error?) {
        let k = Self.key(session, task)
        let body = lock.withLock { bodies.removeValue(forKey: k) } ?? Data()
        let status = (task.response as? HTTPURLResponse)?.statusCode ?? 0
        let finished = onFinished
        guard let place = ShareSessions.parts(task.taskDescription) else { return }
        let a = ShareSessions.answer(status: status, body: body, failed: error != nil)
        Task { @MainActor in
            // only a stored answer asks for the next step; offline or busy waits for the next load or wake (no loop)
            if Self.record(drop: place.drop, file: place.file, upload: a.upload, refused: a.refused) { finished?() }
        }
    }

    func urlSessionDidFinishEvents(forBackgroundURLSession session: URLSession) {
        let id = session.configuration.identifier ?? ""
        Task { @MainActor in
            await AppDelegate.model?.sendSharedDrops()   // the drop message goes before iOS suspends the app again
            AppDelegate.finishDropEvents(id)
        }
    }

    /// The answer of one upload into the drop's state (the app is the only writer of state.json; on the main actor).
    /// Returns true when it stored something (a blob id, or one more bad try).
    @discardableResult
    @MainActor static func record(drop id: String, file: String, upload: SharedUpload?, refused: Bool,
                                  store: SharedDropStore? = SharedDropStore.shared()) -> Bool {
        guard let store, let drop = store.pending().first(where: { $0.id == id }),
              let f = drop.files.first(where: { $0.file == file }), store.state(id).blobIds[file] == nil else { return false }
        if let upload, upload.sha256 == f.sha256, upload.size == f.size {
            store.update(id) { $0.blobIds[file] = upload.blobId }
            return true
        }
        guard upload != nil || refused else { return false }   // offline or busy: the next load or wake tries again
        store.update(id) { $0.badTries += 1 }   // another SHA-256 than the file, or a clear refusal: "Could not send" after a few
        return true
    }
}
#endif
