import SwiftUI
import XCTest
@testable import OrchMobile

/// ORCH-6572
@MainActor final class ViewerGroundTests: XCTestCase {
    func testAPictureStandsOnTheGroundOfTheApp() {
        let dark = UITraitCollection(userInterfaceStyle: .dark)
        let ground = ImageScrollView(frame: .zero).backgroundColor?.resolvedColor(with: dark).cgColor.components
        XCTAssertEqual(ground, UIColor(Theme.bg).resolvedColor(with: dark).cgColor.components)
    }
}
