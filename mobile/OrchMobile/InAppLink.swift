import SafariServices
import SwiftUI
import UIKit

/// ORCH-5926: a web address tapped anywhere in the app opens in a page over what the person was reading. Done brings back
/// the same line; the Safari button of that page is one tap away. RootView sets it for the whole app; a text with its own
/// links (files, shared pages) hands every other address here.
@MainActor
enum InAppLink {
    static let action = OpenURLAction { follow($0) }

    /// Only web addresses: a phone number, a mail address or a map stays with the system.
    static func opensInApp(_ url: URL) -> Bool { SafeLink.url(url.absoluteString) != nil }

    static func follow(_ url: URL) -> OpenURLAction.Result {
        guard opensInApp(url) else { return .systemAction }
        Task { await show(url) }
        return .handled
    }

    static func page(_ url: URL) -> SFSafariViewController {
        let vc = SFSafariViewController(url: url)
        vc.preferredControlTintColor = UIColor(Theme.brand)
        // From iOS 26 on the bar takes its colour from the page; with one of our own the site name was black on dark (ORCH-6277)
        if #unavailable(iOS 26.0) { vc.preferredBarTintColor = UIColor(Theme.bg) }
        vc.dismissButtonStyle = .done
        vc.modalPresentationStyle = .pageSheet   // the chat stays behind it, a swipe down closes it too
        return vc
    }

    private static func show(_ url: URL) async {
        // a sheet that closes with this same tap goes first: a page on top of it would close with it
        for _ in 0..<20 {
            try? await Task.sleep(for: .milliseconds(50))
            guard let top = top() else { return }
            if top.vc is SFSafariViewController { return }   // a second tap while the page opens
            if !top.closing {
                let vc = page(url)
                top.vc.present(vc, animated: !UIAccessibility.isReduceMotionEnabled)
                if #available(iOS 26.0, *) { Task { await redrawName(vc) } }
                return
            }
        }
        await UIApplication.shared.open(url)   // never a dead tap
    }

    /// ORCH-6590: iOS 26 picks the colour of the site name from the page and does not pick again when a slow page turns
    /// dark after a white first moment. A changed safe area makes it pick again; one point for a moment is enough.
    private static func redrawName(_ vc: SFSafariViewController) async {
        for wait in [1, 1, 1, 2, 3, 4] {   // after 1, 2, 3, 5, 8 and 12 seconds
            try? await Task.sleep(for: .seconds(wait))
            if vc.presentingViewController == nil { return }
            vc.additionalSafeAreaInsets.top = 1
            try? await Task.sleep(for: .milliseconds(100))
            vc.additionalSafeAreaInsets.top = 0
        }
    }

    /// The view on top of everything, and whether something is just closing.
    private static func top() -> (vc: UIViewController, closing: Bool)? {
        let scenes = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }
        let scene = scenes.first { $0.activationState == .foregroundActive } ?? scenes.first
        guard var vc = (scene?.keyWindow ?? scene?.windows.first)?.rootViewController else { return nil }
        while let next = vc.presentedViewController {
            if next.isBeingDismissed { return (vc, true) }
            vc = next
        }
        return (vc, vc.isBeingDismissed || vc.isBeingPresented)
    }
}
