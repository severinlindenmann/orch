import XCTest
@testable import OrchMobile

/// ORCH-3542 (owner picks D1 + S3): the Start tab. The relay example (`GET /v1/phone/workspaces` with `pins` and
/// `dashboard_url`) decodes; an older relay without them still lists the workspace; only addresses that open are tiles;
/// a shared file with its key opens in the app's own viewer, an app in the in-app browser.
final class StartTests: XCTestCase {
    func testRelayExampleDecodesPinsAndDashboard() throws {
        let ws = try JSONCoding.decoder.decode(ListResponse<Workspace>.self,
                                               from: Example.find("GET", "/v1/phone/workspaces").responseData).items
        XCTAssertEqual(ws[0].dashboardUrl, "https://pilatus.example")
        XCTAssertEqual(ws[0].pins?.map(\.title), ["Board", "Q3 report.pdf"])
        XCTAssertNil(ws[1].dashboardUrl)
        XCTAssertEqual(ws[1].pins, [])
        let rows = StartRules.rows(ws)
        XCTAssertEqual(rows.map(\.id), ws.map(\.id), "the same order as the relay lists them")
        XCTAssertEqual(rows[0].dashboard?.absoluteString, "https://pilatus.example")
        XCTAssertEqual(rows[0].tiles.count, 2)
        XCTAssertEqual(rows[0].tiles[0].open, .browser(URL(string: "https://pub.example/a/board/")!))
        XCTAssertTrue(rows[1].tiles.isEmpty)
    }

    /// ORCH-3999 (owner 11 Dec): only workspaces with a dashboard or a pinned page show on Start.
    func testOnlyWorkspacesWithSomethingToOpenShow() throws {
        let ws = try JSONCoding.decoder.decode(ListResponse<Workspace>.self,
                                               from: Example.find("GET", "/v1/phone/workspaces").responseData).items
        let all = StartRules.rows(ws)
        XCTAssertEqual(StartRules.shown(all).map(\.id), [ws[0].id], "the second has neither")
        let onlyDashboard = StartRow(id: "a", name: "A", icon: nil, color: nil, dashboard: URL(string: "https://a.example"), tiles: [])
        let onlyPin = StartRow(id: "b", name: "B", icon: nil, color: nil, dashboard: nil, tiles: all[0].tiles)
        let nothing = StartRow(id: "c", name: "C", icon: nil, color: nil, dashboard: nil, tiles: [])
        XCTAssertEqual(StartRules.shown([onlyDashboard, nothing, onlyPin]).map(\.id), ["a", "b"])
    }

    func testOlderRelayWithoutStartFieldsStillLists() throws {
        let json = #"{"items":[{"id":"ws_pilatus001","name":"P","description":"","tags":[],"online":true,"last_seen":null,"open_questions":0,"muted_until":null,"icon":null,"color":null}],"next":null}"#
        let ws = try JSONCoding.decoder.decode(ListResponse<Workspace>.self, from: Data(json.utf8)).items
        XCTAssertNil(ws[0].pins)
        XCTAssertNil(ws[0].dashboardUrl)
        let row = StartRules.rows(ws)[0]
        XCTAssertNil(row.dashboard)
        XCTAssertTrue(row.tiles.isEmpty)
    }

    func testOddPinsAreReadAsNone() throws {
        let json = #"{"items":[{"id":"ws_pilatus001","name":"P","description":"","tags":[],"online":true,"last_seen":null,"open_questions":0,"muted_until":null,"icon":null,"color":null,"pins":"x","dashboard_url":5}],"next":null}"#
        let ws = try JSONCoding.decoder.decode(ListResponse<Workspace>.self, from: Data(json.utf8)).items
        XCTAssertNil(ws[0].pins)
        XCTAssertNil(ws[0].dashboardUrl)
    }

    func testDashboardIsAnHttpsOriginOnly() {
        XCTAssertNotNil(StartRules.dashboard("https://work.example.com"))
        XCTAssertNotNil(StartRules.dashboard("https://work.example.com:8443"))
        for bad in ["http://work.example.com", "https://work.example.com/x", "https://u:p@work.example.com",
                    "https://work.example.com?a=1", "https://work.example.com#k", "javascript:alert(1)", "", nil] as [String?] {
            XCTAssertNil(StartRules.dashboard(bad), bad ?? "nil")
        }
    }

    func testTiles() {
        let key = "Kk0123456789abcdefghijklmnopqrstuvwxyzABCDE"
        let file = WorkspacePin(kind: "file", title: "Q3 report", url: "https://pub.example/f/f_q3rep01#k=\(key)")
        XCTAssertEqual(StartRules.tile(file, index: 0, workspace: "ws_a")?.open, .viewer(URL(string: file.url)!))
        // a file without its key opens nowhere in the viewer: the browser shows publish's own page for it
        let cut = WorkspacePin(kind: "file", title: "Cut", url: "https://pub.example/f/f_q3rep01")
        XCTAssertEqual(StartRules.tile(cut, index: 0, workspace: "ws_a")?.open, .browser(URL(string: cut.url)!))
        XCTAssertEqual(StartRules.tile(WorkspacePin(kind: "app", title: " Two\nlines ", url: "https://pub.example/a/b/"),
                                       index: 1, workspace: "ws_a")?.title, "Two lines")
        // ORCH-4420: an app pin with its view token opens in the in-app browser with the token kept whole
        let app = WorkspacePin(kind: "app", title: "Board", url: "https://pub.example/a/board/?token=apv_Ab12Ab12Ab12Ab12Ab12Ab12")
        XCTAssertEqual(StartRules.tile(app, index: 2, workspace: "ws_a")?.open, .browser(URL(string: app.url)!))
        for bad in [WorkspacePin(kind: "link", title: "x", url: "https://pub.example/"),
                    WorkspacePin(kind: "app", title: "x", url: "javascript:alert(1)"),
                    WorkspacePin(kind: "app", title: "x", url: "https://u:p@pub.example/a/b/"),
                    WorkspacePin(kind: "app", title: "  ", url: "https://pub.example/a/b/")] {
            XCTAssertNil(StartRules.tile(bad, index: 0, workspace: "ws_a"), bad.url)
        }
    }

    func testPrivateNetworkHintOnlyWhenADashboardDidNotAnswer() {
        XCTAssertFalse(StartRules.showsPrivateHint([:]))
        XCTAssertFalse(StartRules.showsPrivateHint(["a": .reachable, "b": .checking]))
        XCTAssertTrue(StartRules.showsPrivateHint(["a": .reachable, "b": .unreachable]))
    }

    // MARK: Hide workspaces (ORCH-4525)

    func testHiddenOnesStandApartAndAnOlderRelayOffersNoHide() throws {
        let item = #"{"id":"ws_pilatus001","name":"P","description":"","tags":[],"online":true,"last_seen":null,"open_questions":0,"muted_until":null,"dashboard_url":"https://p.example""#
        func row(_ more: String) throws -> StartRow {
            StartRules.rows([try JSONCoding.decoder.decode(Workspace.self, from: Data((item + more + "}").utf8))])[0]
        }
        let away = try row(#","hidden":true"#), here = try row(#","hidden":false"#), older = try row("")
        XCTAssertEqual(StartRules.listed([away, here, older]), [here, older])
        XCTAssertEqual(StartRules.away([away, here, older]), [away])
        XCTAssertNil(older.hidden, "an older relay: no Hide")
        XCTAssertNil(try row(#","hidden":"yes""#).hidden, "an odd value is read as none")
        let bare = StartRow(id: "c", name: "C", icon: nil, color: nil, dashboard: nil, tiles: [], hidden: true)
        XCTAssertEqual(StartRules.away([bare]), [bare], "also one with nothing to open can be shown again")
        XCTAssertEqual(StartRules.awayTitle(3), "Hidden (3)")
    }

    @MainActor
    func testHideChangesOnTheTapStaysAfterARefreshAndGoesBackWhenTheRelaySaysNo() async throws {
        let dir = FileManager.default.temporaryDirectory.appendingPathComponent("start-hide-\(UUID().uuidString)")
        addTeardownBlock { try? FileManager.default.removeItem(at: dir) }
        let model = AppModel(useMock: true, voiceMode: .scripted, outboxDirectory: dir)
        model.openSampleInvite(); await model.connect(phoneName: "Test phone"); await model.finishSetup(allowNotifications: false)
        let ws = MockRelay.reports
        XCTAssertEqual(model.workspace(ws)?.hidden, false)
        await model.setMute(ws, .forever)

        await model.setHidden(ws, true)
        XCTAssertEqual(model.workspace(ws)?.hidden, true)
        XCTAssertEqual(model.workspace(ws)?.mutedUntil, "forever", "the mute stays as it is")
        await model.refresh()
        XCTAssertEqual(model.workspace(ws)?.hidden, true, "the relay keeps it")

        let mock = try XCTUnwrap(model.mock)
        await mock.setOffline(true)
        await model.setHidden(ws, false)
        XCTAssertEqual(model.workspace(ws)?.hidden, true, "back, the relay could not take it")
        XCTAssertEqual(model.tapProblem?.text, TapRules.hideNotSaved)
        await mock.setOffline(false)
        await model.tapProblem?.retry()
        XCTAssertEqual(model.workspace(ws)?.hidden, false, "Try again sends the same change")
        XCTAssertNil(model.tapProblem)
    }
}
