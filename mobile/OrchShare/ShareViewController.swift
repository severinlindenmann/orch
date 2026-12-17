import SwiftUI
import UIKit

/// The share extension (ORCH-4004, built on the spike ORCH-4003): "Send to orch" from Photos, Files, Voice Memos, Mail
/// and any other app. It copies what was shared as it is (metadata kept, ORCH-3998) into the folder it shares with the
/// app, with where it goes, and starts the upload in the background. The app signs and sends the message to the
/// workspace's Inbox; nothing here reaches a helper until it is on a ticket.
final class ShareViewController: UIViewController {
    private let model = ShareSheetModel()

    override func viewDidLoad() {
        super.viewDidLoad()
        view.backgroundColor = UIColor(Theme.bg)
        model.close = { [weak self] in self?.extensionContext?.completeRequest(returningItems: nil) }
        model.cancelRequest = { [weak self] in
            self?.extensionContext?.cancelRequest(withError: NSError(domain: NSCocoaErrorDomain, code: NSUserCancelledError))
        }
        let host = UIHostingController(rootView: ShareSheetView(model: model))
        addChild(host)
        host.view.translatesAutoresizingMaskIntoConstraints = false
        host.view.backgroundColor = .clear
        view.addSubview(host.view)
        NSLayoutConstraint.activate([
            host.view.topAnchor.constraint(equalTo: view.topAnchor),
            host.view.bottomAnchor.constraint(equalTo: view.bottomAnchor),
            host.view.leadingAnchor.constraint(equalTo: view.leadingAnchor),
            host.view.trailingAnchor.constraint(equalTo: view.trailingAnchor),
        ])
        host.didMove(toParent: self)
        let providers = (extensionContext?.inputItems as? [NSExtensionItem] ?? []).flatMap { $0.attachments ?? [] }
        Task { await model.load(providers) }
    }
}
