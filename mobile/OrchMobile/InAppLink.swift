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
        let look = UserDefaults.standard.string(forKey: "tryLook") ?? "a"   // TRY75
        if look == "a" || look == "d" { vc.preferredBarTintColor = UIColor(Theme.bg) }   // TRY75
        vc.dismissButtonStyle = .done
        if look == "a" || look == "b" { vc.overrideUserInterfaceStyle = .dark }   // TRY75
        //   // the app is always dark: the site name is light on its bar (ORCH-6277)
        vc.modalPresentationStyle = .pageSheet   // the chat stays behind it, a swipe down closes it too
        return vc
    }

    private static func show(_ url: URL) async {
        // a sheet that closes with this same tap goes first: a page on top of it would close with it
        for _ in 0..<20 {
            try? await Task.sleep(for: .milliseconds(50))
            guard let top = top() else { return }
            if top.vc is SFSafariViewController { return }   // a second tap while the page opens
            if !top.closing { top.vc.present(page(url), animated: !UIAccessibility.isReduceMotionEnabled); return }
        }
        await UIApplication.shared.open(url)   // never a dead tap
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
