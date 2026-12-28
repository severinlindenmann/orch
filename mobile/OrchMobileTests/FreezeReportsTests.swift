import XCTest
@testable import OrchMobile

/// ORCH-4240: the opt-in report after a freeze: off until turned on, only after a freeze, at most once a day, and only to
/// the workspace the person picked.
@MainActor
final class FreezeReportsTests: XCTestCase {
    private let ws = "ws_freeze0001", now = Date(timeIntervalSince1970: 1_800_000_000)
    private var folder: URL!
    private var defaults: UserDefaults!
    private var suite = ""

    override func setUp() async throws {
        folder = FileManager.default.temporaryDirectory.appendingPathComponent("freeze-\(UUID().uuidString)")
        try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
        suite = "freeze-\(UUID().uuidString)"
        defaults = UserDefaults(suiteName: suite)
    }

    override func tearDown() async throws {
        defaults.removePersistentDomain(forName: suite)
        try? FileManager.default.removeItem(at: folder)
    }

    private func store() -> SharedDropStore {
        let s = SharedDropStore(root: folder.appendingPathComponent("drops"))
        s.setPairedPhone("ph_freeze01")
        return s
    }

    private func queue(_ s: SharedDropStore, at: Date, freeze: Date?, workspaces: [String]? = nil) async -> Bool {
        let file = folder.appendingPathComponent("orch-smoothness-\(UUID().uuidString).json")
        try? Data(#"{"report":"orch iPhone smoothness"}"#.utf8).write(to: file)
        return await FreezeReports.queueIfDue(s, workspaces: workspaces ?? [ws], defaults: defaults, now: at,
                                              freeze: { freeze }, report: { file })
    }

    func testNothingIsSentUntilThePersonTurnsItOn() async {
        let s = store()
        let sent = await queue(s, at: now, freeze: now)
        XCTAssertFalse(sent)
        XCTAssertTrue(s.all().isEmpty)
    }

    func testAFreezeSendsOneReportToThePickedWorkspaceAtMostOnceADay() async throws {
        defaults.set(ws, forKey: FreezeReports.toKey)
        let s = store()
        let none = await queue(s, at: now, freeze: nil)
        XCTAssertFalse(none, "no freeze, no report")
        let first = await queue(s, at: now, freeze: now.addingTimeInterval(-60))
        XCTAssertTrue(first)
        let drop = try XCTUnwrap(s.all().first)
        XCTAssertEqual(drop.workspace, ws)
        XCTAssertNil(drop.ticket, "to the Inbox")
        XCTAssertEqual(drop.files.count, 1)
        XCTAssertEqual(SharedDropSender.target(drop, [ws, "ws_other00001"]), ws)

        let sameDay = await queue(s, at: now.addingTimeInterval(3600), freeze: now.addingTimeInterval(3500))
        XCTAssertFalse(sameDay, "once a day")
        let quietDay = await queue(s, at: now.addingTimeInterval(90_000), freeze: now.addingTimeInterval(-60))
        XCTAssertFalse(quietDay, "no new freeze since the last report")
        let nextDay = await queue(s, at: now.addingTimeInterval(90_000), freeze: now.addingTimeInterval(3500))
        XCTAssertTrue(nextDay, "the freeze of yesterday afternoon goes today")
        XCTAssertEqual(s.all().count, 2)
    }

    func testAWorkspaceThatIsGoneGetsNothingAndNoOtherOneDoes() async {
        defaults.set(ws, forKey: FreezeReports.toKey)
        let s = store()
        let sent = await queue(s, at: now, freeze: now, workspaces: ["ws_other00001"])
        XCTAssertFalse(sent)
        XCTAssertTrue(s.all().isEmpty)
    }

    func testAReportThatCouldNotBeMadeIsTriedAgain() async {
        defaults.set(ws, forKey: FreezeReports.toKey)
        let s = store()
        let freeze = now
        let failed = await FreezeReports.queueIfDue(s, workspaces: [ws], defaults: defaults, now: now,
                                                    freeze: { freeze }, report: { nil })
        XCTAssertFalse(failed)
        let again = await queue(s, at: now.addingTimeInterval(60), freeze: freeze)
        XCTAssertTrue(again)
    }

    func testSignOutTurnsItOff() {
        defaults.set(ws, forKey: FreezeReports.toKey)
        defaults.set(now, forKey: FreezeReports.sentKey)
        FreezeReports.clear(defaults)
        XCTAssertNil(defaults.string(forKey: FreezeReports.toKey))
        XCTAssertNil(defaults.object(forKey: FreezeReports.sentKey))
    }

    func testOnlyAnAppleReportWithAHangCounts() {
        XCTAssertTrue(MetricInbox.namesAHang(Data(#"{"hangDiagnostics":[{}],"timeStampEnd":"x"}"#.utf8)))
        XCTAssertFalse(MetricInbox.namesAHang(Data(#"{"crashDiagnostics":[{}]}"#.utf8)))
        XCTAssertFalse(MetricInbox.namesAHang(Data("not json".utf8)))
    }

    func testAHangIsRememberedAndAHitchIsNot() async {
        let at = Date().addingTimeInterval(86_400)   // later than anything the logger of the test host saw itself
        PerfLog.shared.note(gap: 0.05, frame: 1.0 / 60, now: at)
        let hitch = await PerfLog.shared.lastFreeze()
        XCTAssertNotEqual(hitch, at)
        PerfLog.shared.note(gap: 0.3, frame: 1.0 / 60, now: at)
        let hang = await PerfLog.shared.lastFreeze()
        XCTAssertEqual(hang, at)
    }
}
