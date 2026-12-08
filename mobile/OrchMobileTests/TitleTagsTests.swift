import XCTest
@testable import OrchMobile

final class TitleTagsTests: XCTestCase {
    func testHidesTestRunTagsAndStamps() {
        XCTAssertEqual(TitleTags.clean("[R] Fix the invoice export"), "Fix the invoice export")
        XCTAssertEqual(TitleTags.clean("[E2E][R] Fix it [0722]"), "Fix it")
        XCTAssertEqual(TitleTags.clean("Plan trip [2026-11-12T10:00Z]"), "Plan trip")
        XCTAssertEqual(TitleTags.clean("Plan [Q3] budget"), "Plan [Q3] budget")
    }
    func testTitleThatIsOnlyTagsStaysAsItIs() { XCTAssertEqual(TitleTags.clean("[R]"), "[R]") }
    /// ORCH-3434: a title without "[" skips both regexes, with the same result; a tagged title is remembered.
    func testPlainTitlesSkipTheRegexWithTheSameResult() {
        XCTAssertEqual(TitleTags.clean("  Fix the invoice export \n"), "Fix the invoice export")
        XCTAssertEqual(TitleTags.clean("   "), "   ", "only spaces stays as it is, as before")
        XCTAssertEqual(TitleTags.clean("Plan (Q3) budget 2026-11-12"), "Plan (Q3) budget 2026-11-12")
        for _ in 0..<3 { XCTAssertEqual(TitleTags.clean("[R] Fix it [0722]"), "Fix it", "the remembered result is the same") }
    }
}
