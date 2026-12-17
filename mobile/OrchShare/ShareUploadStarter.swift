import Foundation

/// The share extension starts the upload of the files it saved (ORCH-4004): a background URLSession that iOS finishes
/// after the extension is gone; then iOS wakes the app, which records the answers and sends the drop message. An upload
/// that ends while the extension still runs is written next to the drop (`.up-<file>.json`) for the app to pick up.
final class ShareUploadStarter: NSObject, URLSessionDataDelegate, @unchecked Sendable {
    private let lock = NSLock()
    private var bodies: [Int: Data] = [:]
    private let store: SharedDropStore
    private var session: URLSession?

    init(store: SharedDropStore) { self.store = store }

    /// Start every file of `drop`. Returns false when it could not (no upload pass): the app uploads when it runs.
    @discardableResult
    func start(_ drop: SharedDrop, pass: ShareUploadPass) -> Bool {
        let version = Bundle.main.infoDictionary?["CFBundleShortVersionString"] as? String
        let s = URLSession(configuration: ShareSessions.configuration(ShareSessions.share(drop.id)), delegate: self, delegateQueue: nil)
        lock.withLock { session = s }
        var started = false
        for f in drop.files {
            guard let req = pass.uploadRequest(mime: ShareSessions.mime(f.type), version: version) else { continue }
            let task = s.uploadTask(with: req, fromFile: store.folder(drop.id).appendingPathComponent(f.file))
            task.taskDescription = ShareSessions.describe(drop.id, f.file)
            task.resume()
            started = true
        }
        s.finishTasksAndInvalidate()   // the tasks go on; this process lets go of the session when they are done
        return started
    }

    func urlSession(_ session: URLSession, dataTask: URLSessionDataTask, didReceive data: Data) {
        lock.withLock { bodies[dataTask.taskIdentifier, default: Data()].append(data) }
    }

    func urlSession(_ session: URLSession, task: URLSessionTask, didCompleteWithError error: Error?) {
        let body = lock.withLock { bodies.removeValue(forKey: task.taskIdentifier) } ?? Data()
        guard let place = ShareSessions.parts(task.taskDescription) else { return }
        let a = ShareSessions.answer(status: (task.response as? HTTPURLResponse)?.statusCode ?? 0, body: body, failed: error != nil)
        if let up = a.upload { store.saveExtensionUpload(up, drop: place.drop, file: place.file) }
    }
}

