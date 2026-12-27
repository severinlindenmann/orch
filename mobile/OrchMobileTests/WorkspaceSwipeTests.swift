import XCTest
@testable import OrchMobile

/// ORCH-6215: a swipe on a workspace offers Read all and Hide on this phone.
@MainActor
final class WorkspaceSwipeTests: XCTestCase {
    private let pilatus = "ws_pilatus001", reports = "ws_reports001"
    private static let kept = [HiddenWorkspaces.defaultsKey, AppModel.readAllKey, ReadMarks.key, "v2ReadSent", "workspaceAlias"]
    private var dir = URL(fileURLWithPath: "/")

    override func setUp() async throws {
        for k in Self.kept { UserDefaults.standard.removeObject(forKey: k) }
        dir = FileManager.default.temporaryDirectory.appendingPathComponent("workspace-swipe-\(UUID().uuidString)")
    }
    override func tearDown() async throws {
        ReadMarks.flush()
        for k in Self.kept { UserDefaults.standard.removeObject(forKey: k) }
        try? FileManager.default.removeItem(at: dir)
    }

    private func ready() async -> AppModel {
        let model = AppModel(useMock: true, voiceMode: .scripted, outboxDirectory: dir)
        model.readAllDelay = .seconds(600)   // the Undo ends only when a test says so
        model.openSampleInvite(); await model.connect(phoneName: "Test phone"); await model.finishSetup(allowNotifications: false)
        await model.refresh()
        XCTAssertTrue(Set(model.workspaces.map(\.id)).isSuperset(of: [pilatus, reports]), "the sample is loaded")
        return model
    }
    private func until(_ timeout: Double = 5, _ done: () async -> Bool) async {
        let end = Date().addingTimeInterval(timeout)
        while await !done(), Date() < end { try? await Task.sleep(for: .milliseconds(20)) }
    }
    private func text(_ n: Int, _ ws: String, at: Date = Date()) throws -> PhoneMessage {
        let outer: [String: Any] = ["message": ["schema": "orch.msg/1", "id": "m_" + String(format: "%016d", n), "from": ws, "to": "phones", "type": "text",
                                                "created_at": SharedISO.iso.string(from: at), "body": ["text": "zebra line \(n)"]], "workspace_name": "Pilatus"]
        return try JSONCoding.decoder.decode(PhoneMessage.self, from: JSONSerialization.data(withJSONObject: outer))
    }
    private func unread(_ m: AppModel, _ ws: String) -> Int { m.allWorkspaceSummaries.first { $0.id == ws }?.unread ?? -1 }
    private func relayMute(_ m: AppModel, _ ws: String) async -> String? { (try? await m.mock?.workspaces())?.first { $0.id == ws }?.mutedUntil }

    // MARK: Hide

    func testAHiddenWorkspaceIsGoneEverywhereOnThisPhone() async throws {
        let m = await ready()
        m.testMerge([try text(1, pilatus)])
        XCTAssertTrue(m.needsYou.holds.contains { $0.conversation.workspace == pilatus }, "the sample has an open question there")
        XCTAssertTrue(m.recentTickets().contains { $0.workspace == pilatus })
        XCTAssertFalse(ChatBuilder.search("zebra", m.searchData, rows: m.chatRooms).messages.isEmpty)
        let t = try XCTUnwrap(m.recentTickets().first { $0.workspace == pilatus }?.ticket)
        m.togglePin(pilatus, t)

        m.hideHere(pilatus)
        XCTAssertFalse(m.workspaceSummaries.contains { $0.id == pilatus }, "the list")
        XCTAssertFalse(m.needsYou.holds.contains { $0.conversation.workspace == pilatus } || m.needsYou.results.contains { $0.workspace == pilatus }, "Needs you and its badge")
        XCTAssertFalse(m.recentTickets().contains { $0.workspace == pilatus } || m.shownPins.contains { $0.workspace == pilatus }, "Tickets")
        let found = ChatBuilder.search("zebra", m.searchData, rows: m.chatRooms)
        XCTAssertTrue(found.isEmpty, "the search")
        XCTAssertFalse(m.inboxWorkspaces.contains { $0.id == pilatus }, "Inbox")
        XCTAssertEqual(m.hiddenWorkspaces.map(\.id), [pilatus])
        XCTAssertNotNil(m.workspace(pilatus), "nothing is deleted")
        XCTAssertTrue(m.workspaceSummaries.contains { $0.id == reports }, "the others stay")
        await until { await self.relayMute(m, self.pilatus) == "forever" }
        let muted = await relayMute(m, pilatus)
        XCTAssertEqual(muted, "forever", "the relay sends this phone no notification of it")

        m.showHere(pilatus)
        XCTAssertTrue(m.workspaceSummaries.contains { $0.id == pilatus })
        XCTAssertTrue(m.shownPins.contains { $0.workspace == pilatus })
        await until { m.hiddenHere.isEmpty }
        XCTAssertTrue(m.hiddenHere.isEmpty)
        let after = await relayMute(m, pilatus)
        XCTAssertNil(after, "it rings again")
        m.togglePin(pilatus, t)
    }

    /// ORCH-6353: the Tickets page leaves them out, its search finds them on their own.
    func testTheTicketsSearchStillFindsAHiddenWorkspacesTickets() async throws {
        let m = await ready()
        let t = try XCTUnwrap(m.recentTickets().first { $0.workspace == pilatus && $0.key != nil })
        let key = try XCTUnwrap(t.key)
        XCTAssertTrue(m.hiddenTicketHits(key).isEmpty, "nothing hidden")
        m.hideHere(pilatus)
        XCTAssertFalse(m.recentTickets(500).contains { $0.workspace == pilatus })
        XCTAssertFalse(ChatBuilder.search(key, m.searchData, rows: m.chatRooms).chats.contains { $0.ticket.workspace == pilatus })
        XCTAssertTrue(m.hiddenTicketHits(key).contains { $0.ticket.ticket == t.ticket })
        XCTAssertTrue(m.hiddenTicketHits(key).allSatisfy { $0.ticket.workspace == pilatus }, "only the hidden ones")
        m.showHere(pilatus)
        await until { m.hiddenHere.isEmpty }
    }

    func testHideSurvivesARestartAndAnUpdateAndANewMessage() async throws {
        let m = await ready()
        m.hideHere(pilatus)
        let again = await ready()
        XCTAssertTrue(again.isHiddenHere(pilatus), "kept over a restart")
        again.testMerge([try text(2, pilatus)])
        await again.refresh()
        XCTAssertFalse(again.workspaceSummaries.contains { $0.id == pilatus }, "a new message does not bring it back")
        // what another version of the app wrote: an unknown field, a missing one
        let other = try JSONDecoder().decode(HiddenWorkspaces.self, from: Data(#"{"hidden":{"ws_pilatus001":""},"later":[1]}"#.utf8))
        XCTAssertTrue(other.contains(pilatus))
    }

    func testTheMuteFromBeforeComesBack() async {
        let m = await ready()
        await m.setMute(pilatus, .forever)
        m.hideHere(pilatus); m.showHere(pilatus)
        await until { m.hiddenHere.isEmpty }
        var mute = await relayMute(m, pilatus)
        XCTAssertEqual(mute, "forever", "it was muted before: it stays muted")
        await m.setMute(pilatus, .off)
        // hidden, shown and hidden again before the relay heard of it: the silence never counts as the old mute
        var h = HiddenWorkspaces()
        h.hide(pilatus, mutedUntil: nil); h.show(pilatus); h.hide(pilatus, mutedUntil: "forever")
        XCTAssertEqual(h.show(pilatus), "")
        XCTAssertEqual(HiddenWorkspaces.mute("2020-01-01T00:00:00Z"), .off, "a mute that ended meanwhile")
        mute = await relayMute(m, pilatus)
        XCTAssertNil(mute)
    }

    func testWithoutAConnectionTheSilenceFollowsLater() async {
        let m = await ready()
        await m.mock?.setOffline(true)
        m.hideHere(pilatus)
        XCTAssertFalse(m.workspaceSummaries.contains { $0.id == pilatus }, "hidden at once")
        await m.settleHidden()
        await m.mock?.setOffline(false)
        await m.refresh()
        let muted = await relayMute(m, pilatus)
        XCTAssertEqual(muted, "forever")
    }

    func testTheLastWorkspaceHiddenLeavesAWayBack() async {
        let m = await ready()
        for w in m.workspaces { m.hideHere(w.id) }
        XCTAssertTrue(m.workspaceSummaries.isEmpty)
        XCTAssertEqual(m.hiddenWorkspaces.count, m.workspaces.count)
        XCTAssertEqual(m.needsYou.count, 0)
        XCTAssertEqual(m.shareContext(phone: "ph_iphone0001").workspaces.count, m.workspaces.count, "a share still has a place to go")
        XCTAssertEqual(WorkspaceSwipeRules.line(2), "2 hidden on this phone")
        m.showHere(pilatus)
        XCTAssertEqual(m.workspaceSummaries.map(\.id), [pilatus])
    }

    // MARK: Read all

    func testReadAllReadsEveryChatAndUndoTakesItBack() async throws {
        let m = await ready()
        m.testMerge([try text(3, pilatus)])
        let before = unread(m, pilatus), others = unread(m, reports)
        XCTAssertGreaterThan(before, 0)
        XCTAssertTrue(m.readAll(pilatus))
        XCTAssertEqual(unread(m, pilatus), 0)
        XCTAssertEqual(unread(m, reports), others, "only this workspace")
        m.undoReadAll()
        XCTAssertEqual(unread(m, pilatus), before)
        XCTAssertTrue(m.readAllWaiting.isEmpty, "nothing is told")
        XCTAssertTrue(m.readAll(pilatus))
        XCTAssertFalse(m.readAll(pilatus), "nothing unread: no second one")
    }

    func testUndoKeepsWhatAnEarlierReadAllStillHasToTell() async throws {
        let m = await ready(), key = ReadState.generalKey(pilatus)
        m.readAllWaiting = [key: 2]   // an earlier Read all, its Undo over, not told yet (no connection)
        m.testMerge([try text(6, pilatus)])
        XCTAssertTrue(m.readAll(pilatus))
        m.undoReadAll()
        XCTAssertEqual(m.readAllWaiting, [key: 2], "only the second one is taken back")
    }

    func testReadAllStaysReadAfterARestartAndIsToldToTheOtherDevices() async throws {
        let m = await ready(), message = try text(4, pilatus)
        m.testMerge([message])
        XCTAssertTrue(m.readAll(pilatus))
        let waiting = Set(m.readAllWaiting.keys)
        XCTAssertFalse(waiting.isEmpty)
        await m.sendReadAll()
        var sent = await m.mock?.v2Sent.filter { $0["subtype"]?.string == "read" }.count ?? 0
        XCTAssertEqual(sent, 0, "while Undo is there nobody hears of it")
        ReadMarks.flush()

        let again = await ready()   // the app ended before the Undo was over
        again.testMerge([message])
        XCTAssertEqual(unread(again, pilatus), 0, "still read")
        await until { again.readAllWaiting.isEmpty }
        XCTAssertTrue(again.readAllWaiting.isEmpty, "told with the first refresh")
        sent = await again.mock?.v2Sent.filter { $0["subtype"]?.string == "read" && $0["to"]?.string == pilatus }.count ?? 0
        if again.readsV2 { XCTAssertGreaterThan(sent, 0, "the read marks the app shares today") }
    }

    func testAMessageAfterReadAllIsUnreadAgain() async throws {
        let m = await ready()
        XCTAssertTrue(m.readAll(pilatus) || unread(m, pilatus) == 0)
        m.testMerge([try text(5, pilatus, at: Date().addingTimeInterval(60))])
        XCTAssertEqual(unread(m, pilatus), 1)
        m.undoReadAll()
    }

    func testReadAllWithAThousandMessagesStaysUnderASecond() async throws {
        let m = await ready()
        let start = Date().addingTimeInterval(-90_000)
        m.testMerge(try (0..<1000).map { try text(1000 + $0, pilatus, at: start.addingTimeInterval(Double($0) * 60)) })
        XCTAssertGreaterThanOrEqual(unread(m, pilatus), 1000)
        let clock = ContinuousClock()
        let took = clock.measure { _ = m.readAll(pilatus); XCTAssertEqual(unread(m, pilatus), 0) }
        print("READALL 1000 messages: \(took)")
        XCTAssertLessThan(took, .seconds(1))
    }

    func testTheNotificationsOfTheWorkspaceGo() {
        let at = Date()
        let notes = [PushClear.Note(id: "a", workspace: pilatus, ticket: nil, date: at), .init(id: "b", workspace: pilatus, ticket: "t_1", date: at),
                     .init(id: "c", workspace: reports, ticket: nil, date: at)]
        XCTAssertEqual(PushClear.covered(notes, workspace: pilatus), ["a", "b"])
    }
}
