import Foundation
import Observation

/// How far an upload or a download is (ORCH-3434): the ring on a picture that is sending, the bar on a file card that
/// is loading. Keyed by the file's path on the phone (upload) or the blob id (download). A tap on the ring cancels.
@MainActor @Observable
final class TransferProgress {
    static let shared = TransferProgress()
    private(set) var fractions: [String: Double] = [:]
    @ObservationIgnored private var tasks: [String: URLSessionTask] = [:]

    func fraction(_ key: String) -> Double? { fractions[key] }

    /// Only steps of 2 % (and the end) redraw: a 25 MB file never floods the screen with updates.
    func set(_ key: String, _ value: Double) {
        let f = TransferMath.clamp(value)
        if let old = fractions[key], !TransferMath.worthShowing(old: old, new: f) { return }
        fractions[key] = f
    }
    func attach(_ key: String, task: URLSessionTask) { tasks[key] = task; if fractions[key] == nil { fractions[key] = 0 } }
    func end(_ key: String) { fractions[key] = nil; tasks[key] = nil }
    /// Stops the transfer under `key` (the request ends with a cancel error; the caller cleans up).
    func cancel(_ key: String) { tasks[key]?.cancel(); end(key) }
}

enum TransferMath {
    static func clamp(_ v: Double) -> Double { v.isFinite ? min(1, max(0, v)) : 0 }
    static func worthShowing(old: Double, new: Double) -> Bool { new >= 1 || new < old || new - old >= 0.02 }
    /// "40%": whole percent, never above 100.
    static func percent(_ f: Double) -> String { "\(Int((clamp(f) * 100).rounded(.down)))%" }
}

/// The task delegate of a phone upload: reports the bytes sent and keeps the relay's redirect rule (RelayRedirects).
final class UploadWatch: NSObject, URLSessionTaskDelegate, Sendable {
    let key: String
    init(key: String) { self.key = key }

    func urlSession(_ session: URLSession, didCreateTask task: URLSessionTask) {
        let key = key
        nonisolated(unsafe) let task = task
        Task { @MainActor in TransferProgress.shared.attach(key, task: task) }
    }
    func urlSession(_ session: URLSession, task: URLSessionTask, didSendBodyData bytesSent: Int64, totalBytesSent: Int64,
                    totalBytesExpectedToSend: Int64) {
        guard totalBytesExpectedToSend > 0 else { return }
        let key = key, f = Double(totalBytesSent) / Double(totalBytesExpectedToSend)
        Task { @MainActor in TransferProgress.shared.set(key, f) }
    }
    func urlSession(_ session: URLSession, task: URLSessionTask, willPerformHTTPRedirection response: HTTPURLResponse,
                    newRequest request: URLRequest) async -> URLRequest? {
        RelayRedirects.allows(from: task.originalRequest?.url, to: request.url) ? request : nil
    }
}
