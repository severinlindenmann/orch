import XCTest
@testable import OrchMobile

/// ORCH-6741: "Starting ticket…" stood in the field and again in the line under it.
@MainActor final class ComposerLineTests: XCTestCase {
    func testWithoutATargetNothingStandsUnderTheField() {
        XCTAssertNil(Composer.lineUnderField(hasTarget: false, note: nil, hasAudio: false, answering: false))
        XCTAssertNil(Composer.lineUnderField(hasTarget: false, note: "Starting ticket…", hasAudio: false, answering: false))
    }

    func testTheNoteStillStandsThereOnceThereIsATarget() {
        XCTAssertEqual(Composer.lineUnderField(hasTarget: true, note: "Goes to the lead", hasAudio: false, answering: false), "Goes to the lead")
        XCTAssertNil(Composer.lineUnderField(hasTarget: true, note: "Goes to the lead", hasAudio: true, answering: false))
        XCTAssertNil(Composer.lineUnderField(hasTarget: true, note: "Goes to the lead", hasAudio: false, answering: true))
    }
}
