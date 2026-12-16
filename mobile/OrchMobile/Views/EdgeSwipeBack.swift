import SwiftUI
import UIKit
import ObjectiveC

/// ORCH-4236: chats and group rooms draw their own round back button (`navigationBarBackButtonHidden`, a hidden bar in
/// group rooms). UIKit then turns the swipe from the left screen edge off, the most used way back on an iPhone. This puts
/// it back for the screen it sits on: `.edgeSwipeBack()`.
extension View {
    func edgeSwipeBack() -> some View { background(EdgeSwipeBack().frame(width: 0, height: 0).accessibilityHidden(true)) }
}

private struct EdgeSwipeBack: UIViewControllerRepresentable {
    func makeUIViewController(context: Context) -> Probe { Probe() }
    func updateUIViewController(_ controller: Probe, context: Context) {}

    /// An empty child controller: once on screen it finds the navigation controller it was pushed into.
    final class Probe: UIViewController {
        // Checked again on every appear and layout: cheap, and it puts the swipe back if UIKit reset its delegate.
        override func viewWillAppear(_ animated: Bool) { super.viewWillAppear(animated); attach() }
        override func viewDidAppear(_ animated: Bool) { super.viewDidAppear(animated); attach() }
        override func viewDidLayoutSubviews() { super.viewDidLayoutSubviews(); attach() }
        private func attach() { if let nav = navigationController ?? Self.nav(above: view) { EdgeSwipeBackDelegate.attach(to: nav) } }
        /// SwiftUI does not always make this probe a child controller: then the responder chain still leads from its
        /// view up to the navigation controller the screen sits in.
        private static func nav(above view: UIView) -> UINavigationController? {
            var next: UIResponder? = view.next
            while let responder = next {
                if let nav = responder as? UINavigationController { return nav }
                next = responder.next
            }
            return nil
        }
    }
}

/// Takes the place of UIKit's own delegate of the pop gesture, which refuses it while the system back button is hidden.
/// It allows the swipe only when there is a screen to go back to and no push or pop is still moving (a swipe during a
/// transition can leave the stack stuck).
@MainActor final class EdgeSwipeBackDelegate: NSObject, UIGestureRecognizerDelegate {
    private weak var nav: UINavigationController?
    private static var key: UInt8 = 0

    static func attach(to nav: UINavigationController) {
        guard let pop = nav.interactivePopGestureRecognizer else { return }
        pop.isEnabled = true
        if pop.delegate is EdgeSwipeBackDelegate { return }
        let delegate = EdgeSwipeBackDelegate(); delegate.nav = nav
        // The recognizer holds its delegate weakly: the navigation controller keeps ours alive as long as it lives.
        objc_setAssociatedObject(nav, &key, delegate, .OBJC_ASSOCIATION_RETAIN_NONATOMIC)
        pop.delegate = delegate
    }

    /// As UIKit's own delegate does: a scroll view in the screen waits until the edge swipe has said no (at once, when the
    /// finger did not start at the edge), so the chat's scroll does not take a swipe that starts at the edge.
    func gestureRecognizer(_ gestureRecognizer: UIGestureRecognizer,
                           shouldBeRequiredToFailBy otherGestureRecognizer: UIGestureRecognizer) -> Bool {
        otherGestureRecognizer.view is UIScrollView
    }

    func gestureRecognizerShouldBegin(_ gestureRecognizer: UIGestureRecognizer) -> Bool {
        guard let nav else { return false }
        return EdgeSwipeRules.allows(depth: nav.viewControllers.count, transitioning: nav.transitionCoordinator != nil)
    }
}

enum EdgeSwipeRules {
    /// The root screen has nothing to go back to; a swipe while a push or pop still moves is refused.
    static func allows(depth: Int, transitioning: Bool) -> Bool { depth > 1 && !transitioning }
}
