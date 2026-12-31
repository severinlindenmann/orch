import SwiftUI

extension View where Self: Equatable {
    /// Draws this view again only when it is not equal to the last one (ORCH-4238). Used instead of `.equatable()`:
    /// SwiftUI may leave out `==` and compare memory, and does so for the first list after some app starts (seen on iOS
    /// 26.5: `==` never asked, one new message drew all rows, for as long as the list was open).
    func steady() -> some View { Steady(view: self) }
}

/// Compares by itself and hands on the same object while nothing changed: one pointer, the same for every comparison.
private struct Steady<V: View & Equatable>: View {
    let view: V
    @State private var last = Last<V>()

    var body: some View { SteadyBody(kept: last.keep(view)) }
}

private struct SteadyBody<V: View>: View {
    let kept: Kept<V>
    var body: some View { kept.view }
}

private final class Kept<V> {
    let view: V
    init(_ view: V) { self.view = view }
}

/// Belongs to one row. Not observed: it only remembers what the row drew last.
@MainActor private final class Last<V: View & Equatable> {
    private var kept: Kept<V>?
    nonisolated init() {}
    func keep(_ view: V) -> Kept<V> {
        if let kept, kept.view == view { return kept }
        let new = Kept(view)
        kept = new
        return new
    }
}
