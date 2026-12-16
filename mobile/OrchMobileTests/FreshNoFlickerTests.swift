import XCTest
@testable import OrchMobile

/// ORCH-4237 (iPhone smooth 1c): fresh on return, one refresh and one feed pull at a time, ticket open waits for its
/// answer instead of a 1.5 s poll, and the 2 s undo window.
@MainActor
final class FreshNoFlickerTests: XCTestCase {
    private func pairedModel() -> AppModel {
        let c = Credentials(relay: URL(string: "https://relay.test")!, phoneId: "ph_fresh0001", token: "orn_fresh", phoneName: "Test")
        Keychain.save(c)
        StubProtocol.handler = { _ in (200, Data(#"{"items":[]}"#.utf8)) }
        let m = AppModel(useMock: false, session: StubProtocol.session())
        m.retryDelay = .milliseconds(20)
        return m
    }
    override func tearDown() async throws { Keychain.delete(); StubProtocol.failNext = 0; StubProtocol.latency = 0 }

    private func count(_ path: String) -> Int { StubProtocol.seen.filter { $0.url?.path == path }.count }

    // MARK: single flight

    func testCallsDuringARunShareItAndGetOneMorePass() async {
        let flight = SingleFlight()
        let job: @MainActor @Sendable () async -> Void = { try? await Task.sleep(for: .milliseconds(300)) }
        await withTaskGroup(of: Void.self) { g in
            for _ in 0..<5 { g.addTask { await flight.run(job) } }
        }
        XCTAssertLessThanOrEqual(flight.passes, 2, "five overlapping calls: the run on its way plus at most one more pass")
        XCTAssertFalse(flight.isRunning)
        let n = flight.passes
        // a call while a pass is under way gets one more pass after it (its data must be newer than the call)
        let first = Task { await flight.run(job) }
        try? await Task.sleep(for: .milliseconds(100))
        XCTAssertTrue(flight.isRunning)
        await flight.run(job)
        await first.value
        XCTAssertEqual(flight.passes, n + 2)
    }

    func testOverlappingRefreshesNeverRunAtOnce() async {
        let m = pairedModel()
        StubProtocol.latency = 0.05
        await withTaskGroup(of: Void.self) { g in
            for _ in 0..<5 { g.addTask { await m.refresh(quiet: true) } }
        }
        XCTAssertLessThanOrEqual(count("/v1/phone/updates"), 2, "the poll, a push and pull to refresh share one refresh")
        XCTAssertGreaterThanOrEqual(count("/v1/phone/updates"), 1)
    }

    func testOverlappingFeedPullsNeverRunAtOnce() async {
        let m = pairedModel()
        StubProtocol.latency = 0.05
        await withTaskGroup(of: Void.self) { g in
            for _ in 0..<5 { g.addTask { await m.pullItemsNow() } }
        }
        XCTAssertLessThanOrEqual(count("/v1/feed"), 2, "a ticket opening, a decision and the poll share one pull")
        XCTAssertEqual(m.feedState, true)
    }

    /// The flicker: a pull that took the fold before its requests put that older fold back when it ended, so a card
    /// that came meanwhile vanished until the next pull brought it again.
    func testAPullKeepsWhatCameWhileItRan() async throws {
        let m = pairedModel()
        StubProtocol.latency = 0.3
        let note = try XCTUnwrap(V2Message(PhoneItem(message: .object([
            "schema": .string(V2.schema), "created_at": .string("2026-12-16T10:00:00Z"), "id": .string("m_fresh0000000001"),
            "from": .string(MockRelay.pilatus), "to": .string("person"), "kind": .string("message"),
            "subtype": .string("update"), "summary": .string("Came during the pull")]), cursor: "c1")))
        let pull = Task { await m.pullItemsNow() }
        try await Task.sleep(for: .milliseconds(100))
        var fold = m.v2; fold.apply(note); m.setV2(fold)   // a push or decision while the pull waits for the relay
        await pull.value
        XCTAssertNotNil(m.v2.notes["m_fresh0000000001"], "the card that came during the pull stays")
    }

    func testASignOutDropsWhatARefreshOnItsWayFetched() async throws {
        let m = pairedModel()
        StubProtocol.latency = 0.2
        let before = m.dataGeneration
        let run = Task { await m.refresh(quiet: true) }
        try await Task.sleep(for: .milliseconds(50))
        m.dataGeneration &+= 1   // what reset() does on a sign-out or a new pairing
        await run.value
        XCTAssertNotEqual(m.dataGeneration, before)
        XCTAssertFalse(m.hasLoaded, "what the old pairing's requests brought is not shown after it ended")
    }

    // MARK: fresh on return

    func testTheWatchLoopRefreshesAtOnceNotAfterItsInterval() async throws {
        let m = pairedModel()
        m.watchInMock = true
        let t = Task { await m.watchWhileOpen(every: .seconds(60)) }
        let deadline = Date().addingTimeInterval(5)
        while count("/v1/phone/updates") == 0 && Date() < deadline { try await Task.sleep(for: .milliseconds(20)) }
        t.cancel()
        XCTAssertGreaterThanOrEqual(count("/v1/phone/updates"), 1, "back in the app: fresh at once, not after 10 s")
        XCTAssertNotNil(m.lastRefreshAt)
    }

    func testAReturnRightAfterARefreshDoesNotRefreshAgain() async {
        let m = pairedModel()
        await m.refresh(quiet: true)
        let n = count("/v1/phone/updates")
        await m.refreshIfStale()
        XCTAssertEqual(count("/v1/phone/updates"), n, "the watch loop's first pass just ran")
        m.lastRefreshAt = Date().addingTimeInterval(-30)
        await m.refreshIfStale()
        XCTAssertEqual(count("/v1/phone/updates"), n + 1, "an older one refreshes at once")
    }

    // MARK: waiting for an answer

    func testAWaitEndsWhenTheFoldChanges() async throws {
        let signal = ChangeSignal()
        let start = ContinuousClock.now
        Task { try? await Task.sleep(for: .milliseconds(50)); signal.fire() }
        let fired = await signal.wait(upTo: .seconds(10))
        XCTAssertTrue(fired)
        XCTAssertLessThan(ContinuousClock.now - start, .seconds(5), "the page shows when it comes, not on a timer")
        let none = await signal.wait(upTo: .milliseconds(30))
        XCTAssertFalse(none, "nothing came: the wait ends after its limit")
    }

    func testACancelledWaitEnds() async {
        let signal = ChangeSignal()
        let t = Task { await signal.wait(upTo: .seconds(60)) }
        try? await Task.sleep(for: .milliseconds(30))
        t.cancel()
        let fired = await t.value
        XCTAssertFalse(fired)
    }

    func testANewFoldWakesTheWaiters() async {
        let m = AppModel(useMock: true)
        let waiter = Task { await m.v2Changed.wait(upTo: .seconds(10)) }
        try? await Task.sleep(for: .milliseconds(30))
        var fold = m.v2
        fold.apply(V2Message(PhoneItem(message: .object([
            "schema": .string(V2.schema), "created_at": .string("2026-12-16T10:00:00Z"), "id": .string("m_fresh0000000002"),
            "from": .string(MockRelay.pilatus), "to": .string("person"), "kind": .string("message"),
            "subtype": .string("update"), "summary": .string("New")]), cursor: "c2"))!)
        m.setV2(fold)
        let fired = await waiter.value
        XCTAssertTrue(fired)
    }

    // MARK: undo

    func testTheUndoWindowIsTwoSeconds() {
        UserDefaults.standard.removeObject(forKey: "undoSeconds")
        XCTAssertEqual(AppModel.defaultUndoSeconds, 2, "owner, 15 Dec (ORCH-4230 q1): 5 s held every answer back")
        XCTAssertEqual(AppModel(useMock: true).undoDelay, .seconds(2))
    }
}
