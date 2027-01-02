import XCTest
@testable import OrchMobile

/// A card whose review_result is "changed" goes back to the front of the waiting list (P4b item 6).
@MainActor
final class ReviewChangedTests: XCTestCase {
    func testChangedResultPutsTheCardBackInFront() async throws {
        let d = UserDefaults.standard
        d.set(true, forKey: "mockReviewStack"); d.set("changed", forKey: "mockReviewResult")
        defer { d.removeObject(forKey: "mockReviewStack"); d.removeObject(forKey: "mockReviewResult") }
        let model = AppModel(useMock: true, voiceMode: .scripted)
        await model.signIn(address: AppModel.demoAddress, phoneName: "T"); await model.finishSetup(allowNotifications: false)
        let q = MockReviewStack.questions[0]
        let item = try XCTUnwrap(ReviewStackRules.item(for: q))
        let v = try XCTUnwrap(ReviewStackRules.verdict(item, .ok))
        try await model.submitVerdict(item, v)
        await model.refresh()
        let pending = Set(model.outbox.items.compactMap { $0.verdict != nil ? $0.questionMessageId : nil })
        let changed = ReviewStackRules.changedIds(questions: Array(model.questionLog.values), messages: model.messages, pending: pending)
        XCTAssertTrue(pending.isEmpty, "the result closes the answer: \(pending)")
        XCTAssertEqual(changed, [q.id])
        let stack = ReviewStackRules.stack(questions: model.questions + model.questionLog.values.filter { changed.contains($0.id) }, answers: model.answers, pending: pending, changed: changed)
        XCTAssertEqual(stack.first?.id, q.id)
    }

    // "An older result does not close a fresh answer" is in PhoneReadBugs2Tests
    // (testAnOlderResultDoesNotCloseAStoredAnswerAndANewerOneDoes): the copy that stood here reconciled an answer the
    // relay had never stored, which `reconcile` never looks at, so it passed whatever the rule did.
}
