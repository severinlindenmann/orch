import UIKit
import UniformTypeIdentifiers

/// The share extension (spike ORCH-4003): it only copies. Files come as file representations (never loaded into
/// memory whole: a share extension has about 120 MB), are copied into the app group with a small list, and the app
/// sends them when it runs. No network and no keys here.
final class ShareViewController: UIViewController {
    private let label = UILabel()

    override func viewDidLoad() {
        super.viewDidLoad()
        view.backgroundColor = .systemBackground
        label.text = "Saving for orch…"
        label.numberOfLines = 0
        label.textAlignment = .center
        label.translatesAutoresizingMaskIntoConstraints = false
        view.addSubview(label)
        NSLayoutConstraint.activate([
            label.centerXAnchor.constraint(equalTo: view.centerXAnchor),
            label.centerYAnchor.constraint(equalTo: view.centerYAnchor),
            label.leadingAnchor.constraint(greaterThanOrEqualTo: view.leadingAnchor, constant: 24),
        ])
    }

    override func viewDidAppear(_ animated: Bool) {
        super.viewDidAppear(animated)
        Task { await save() }
    }

    private func save() async {
        let providers = (extensionContext?.inputItems as? [NSExtensionItem] ?? []).flatMap { $0.attachments ?? [] }
        guard let store = SharedDropStore.shared() else { return finish("orch could not save this. Open orch once, then try again.") }
        guard store.pairedPhone() != nil else { return finish("Open orch to connect first.") }
        store.clearUnfinished()
        let tmp = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString, isDirectory: true)
        defer { try? FileManager.default.removeItem(at: tmp) }
        do {
            try FileManager.default.createDirectory(at: tmp, withIntermediateDirectories: true)
            var files: [(url: URL, name: String, type: String)] = []
            var words: [String] = []
            for p in providers.prefix(store.maxFiles) {
                if p.hasItemConformingToTypeIdentifier(UTType.url.identifier), !p.hasItemConformingToTypeIdentifier(UTType.fileURL.identifier),
                   let link = try await Self.loadURL(p) {
                    if !words.contains(link) { words.append(link) }   // Safari often sends the link twice
                } else if let type = Self.fileType(p) {
                    files.append(try await Self.loadFile(p, type: type, into: tmp))
                } else if p.hasItemConformingToTypeIdentifier(UTType.plainText.identifier), let text = try await Self.loadText(p),
                          !words.contains(text) {
                    words.append(text)
                }
            }
            try store.write(files: files, text: words.isEmpty ? nil : words.joined(separator: "\n"), moving: true)
            finish("Saved on this phone. It goes to your Inbox the next time you open orch.")
        } catch SharedDropStore.Problem.tooBig(let name) {
            finish("\(name) is too big to send (25 MB at most).")
        } catch {
            finish("orch could not save this. Try again.")
        }
    }

    private func finish(_ text: String) {
        label.text = text
        Task {
            try? await Task.sleep(for: .milliseconds(900))
            extensionContext?.completeRequest(returningItems: nil)
        }
    }

    /// The first registered type that is a file (picture, movie, audio, PDF, any data); plain text and links are words.
    private static func fileType(_ p: NSItemProvider) -> String? {
        p.registeredTypeIdentifiers.first { id in
            guard let t = UTType(id) else { return false }
            return t.conforms(to: .data) && !t.conforms(to: .plainText) && !t.conforms(to: .url)
        } ?? p.registeredTypeIdentifiers.first { UTType($0)?.conforms(to: .fileURL) == true || UTType($0) == .pdf }
    }

    /// iOS hands a temporary file that is gone when the handler returns: copy it first.
    private static func loadFile(_ p: NSItemProvider, type: String, into dir: URL) async throws -> (url: URL, name: String, type: String) {
        let suggested = p.suggestedName
        return try await withCheckedThrowingContinuation { cont in
            _ = p.loadFileRepresentation(forTypeIdentifier: type) { url, error in
                guard let url else { return cont.resume(throwing: error ?? CocoaError(.fileReadUnknown)) }
                var name = suggested ?? url.deletingPathExtension().lastPathComponent
                let ext = url.pathExtension.isEmpty ? (UTType(type)?.preferredFilenameExtension ?? "") : url.pathExtension
                if !ext.isEmpty, !name.lowercased().hasSuffix("." + ext.lowercased()) { name += "." + ext }
                let dest = dir.appendingPathComponent(UUID().uuidString + "-" + SharedDropStore.safeName(name))
                do {
                    try FileManager.default.copyItem(at: url, to: dest)
                    cont.resume(returning: (dest, name, type))
                } catch { cont.resume(throwing: error) }
            }
        }
    }

    private static func loadText(_ p: NSItemProvider) async throws -> String? {
        try await withCheckedThrowingContinuation { cont in
            _ = p.loadObject(ofClass: NSString.self) { obj, error in
                if let error { return cont.resume(throwing: error) }
                cont.resume(returning: (obj as? NSString).map { String($0) })
            }
        }
    }

    private static func loadURL(_ p: NSItemProvider) async throws -> String? {
        try await withCheckedThrowingContinuation { cont in
            _ = p.loadObject(ofClass: NSURL.self) { obj, error in
                if let error { return cont.resume(throwing: error) }
                cont.resume(returning: (obj as? NSURL)?.absoluteString)
            }
        }
    }
}
