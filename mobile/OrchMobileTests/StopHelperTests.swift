@testable import OrchMobile
import SwiftUI
import XCTest

/// ORCH-5928: a working helper is stopped and continued from the phone, also when its computer is off for a while.
@MainActor
final class StopHelperTests: XCTestCase {
    private var dir: URL!
    private var savedKeyStore = PhoneKey.store
    private let keys = ["chatRead", "v2ReadSent", "v2ClientIds", "v2KeptCommands"]
    private let ws = MockRelay.pilatus, tid = MockV2.runTicket
    override func setUp() async throws {
        Keychain.delete(); dir = FileManager.default.temporaryDirectory.appendingPathComponent("stop-" + UUID().uuidString)
        savedKeyStore = PhoneKey.store; PhoneKey.store = .memory()
        for k in keys { UserDefaults.standard.removeObject(forKey: k) }
    }
    override func tearDown() async throws {
        Keychain.delete(); try? FileManager.default.removeItem(at: dir); PhoneKey.store = savedKeyStore
        for k in keys { UserDefaults.standard.removeObject(forKey: k) }
    }
    private func paired() async throws -> (AppModel, MockRelay) {
        let m = AppModel(useMock: true, voiceMode: .scripted, outboxDirectory: dir, speechCache: dir.appendingPathComponent("sp"), systemAudioControls: false)
        await m.signIn(address: AppModel.demoAddress, phoneName: "T"); await m.finishSetup(allowNotifications: false)
        let mock = try XCTUnwrap(m.mock)
        await mock.seedV2([MockV2.running(at: "2026-12-24T14:02:00Z")]); await mock.setFeedOn(true)
        m.feedState = nil; m.feedCursor = nil; m.v2Missing = false
        await m.refresh()
        return (m, mock)
    }
    private func stops(_ mock: MockRelay) async -> [JSONValue] { await mock.feedSent.filter { $0["subtype"]?.string == "stop_ticket" } }

    /// The shared cases of the web app (contracts/vectors/web-app-rules-v1.json `stopView`).
    func testTheSharedCases() throws {
        let root = URL(fileURLWithPath: #filePath).deletingLastPathComponent().deletingLastPathComponent().deletingLastPathComponent()
        let v = try JSONDecoder().decode(JSONValue.self, from: Data(contentsOf: root.appendingPathComponent("contracts/vectors/web-app-rules-v1.json")))
        let cases = (v["cases"]?.array ?? []).filter { $0["fn"]?.string == "stopView" }
        XCTAssertGreaterThanOrEqual(cases.count, 17)
        for c in cases {
            let a = c["args"]?.array ?? [], cmd = a[1].object
            let last = cmd.map { StopRules.Last(run: $0["run"]?.string ?? "", state: $0["state"]?.string ?? "", age: Double($0["age"]?.int ?? 0)) }
            let got = StopRules.show(run: a[0]["id"]?.string, last: last, online: a[2]["online"] == .bool(true), later: a[2]["later"] == .bool(true), closed: a[2]["closed"] == .bool(true), ran: a[2]["ran"]?.string)
            XCTAssertEqual(got?.rawValue, c["want"]?.string, c["why"]?.string ?? "")
        }
    }

    func testTheWords() {
        let run = TicketSnapshot.Run(id: "r_abc123", since: nil, doing: "Renames photos")
        XCTAssertEqual(StopRules.line(.working, run: run, since: "14:02", workspace: "Pilatus", reason: nil), "Renames photos · since 14:02 · on Pilatus")
        XCTAssertEqual(StopRules.title(.stopped, at: "14:03"), "Stopped at 14:03")
        XCTAssertEqual(StopRules.line(.stopped, run: nil, since: nil, workspace: "Pilatus", reason: nil), "What is done stays done.")
        XCTAssertEqual(StopRules.title(.waiting, at: nil), "Will stop when the computer is back.")
        XCTAssertEqual(StopRules.line(.again, run: run, since: nil, workspace: "P", reason: "You may only read here"), "You may only read here")
    }

    /// The message as the contract wants it (vectors message-standard-v1.json, "stop"); the run is part of the check.
    func testTheWire() {
        let m = V2Build.stopCommand(workspace: ws, ticket: tid, ticketKey: "PIL-58", run: "r_abc123", phone: "ph_iphone0001")
        XCTAssertEqual(m["chat"]?.string, V2.chatId(workspace: ws, ticket: tid), "the ticket's own chat")
        XCTAssertEqual(m["command"]?["run"]?.string, "r_abc123")
        let cmd = m["command"]?.object ?? [:]
        XCTAssertEqual(cmd["params_sha256"]?.string, V2.paramsSha(subtype: "stop_ticket", chat: m["chat"]?.string ?? "", command: cmd))
        var other = cmd; other["run"] = .string("r_other1")
        XCTAssertNotEqual(cmd["params_sha256"]?.string, V2.paramsSha(subtype: "stop_ticket", chat: m["chat"]?.string ?? "", command: other))
    }

    func testALightPageTakesTheRunAway() throws {
        let full = TicketSnapshot(title: "A", running: true)
        var with = full; with.run = .init(id: "r_abc123")
        XCTAssertNil(TicketSnapshot(title: "A", running: false, light: true).overlaid(on: with).run)
        var light = TicketSnapshot(title: "A", light: true); light.run = .init(id: "r_new001")
        XCTAssertEqual(light.overlaid(on: full).run?.id, "r_new001")
        let kept = try JSONCoding.decoder.decode(TicketSnapshot.self, from: JSONEncoder().encode(with))
        XCTAssertEqual(kept.run?.id, "r_abc123", "kept over a restart")
    }

    func testStopThenContinue() async throws {
        let (m, mock) = try await paired()
        XCTAssertEqual(m.ticket(ws, tid)?.view?.run?.id, MockV2.runId)
        await m.stopHelper(workspace: ws, ticket: tid)
        let sent = await stops(mock)
        XCTAssertEqual(sent.count, 1)
        XCTAssertEqual(sent.first?["command"]?["run"]?.string, MockV2.runId)
        XCTAssertEqual(m.lastStop(workspace: ws, ticket: tid)?.state, "started")
        let items = m.conversationItems(.topic(workspace: ws, ticket: tid))
        XCTAssertFalse(items.contains { $0.kind == .command }, "a Stop is no card in the chat")
        try await Task.sleep(for: .milliseconds(2300)); await m.refresh()
        XCTAssertEqual(m.lastStop(workspace: ws, ticket: tid)?.state, "finished")
        XCTAssertNil(m.ticket(ws, tid)?.view?.run)
        await m.continueHelper(workspace: ws, ticket: tid)
        XCTAssertTrue(m.conversationItems(.topic(workspace: ws, ticket: tid)).contains { $0.side == .me && $0.text == "Continue" })
    }

    func testWithoutALiveConnectionThePhoneLooksItself() async throws {
        let (m, _) = try await paired()
        await m.stopHelper(workspace: ws, ticket: tid)
        await m.followStop(workspace: ws, ticket: tid, after: [.milliseconds(500), .milliseconds(2300), .seconds(60)])
        XCTAssertEqual(m.lastStop(workspace: ws, ticket: tid)?.state, "finished", "and it does not wait for the third look")
    }

    func testWithoutAConnectionTheSameStopGoesOutLater() async throws {
        let (m, mock) = try await paired()
        await mock.setOffline(true)
        await m.stopHelper(workspace: ws, ticket: tid)
        let none = await stops(mock)
        XCTAssertEqual(none.count, 0)
        XCTAssertEqual(m.lastStop(workspace: ws, ticket: tid)?.run, MockV2.runId, "the phone still says it stops")
        await mock.setOffline(false)
        await m.flushKept()
        let sent = await stops(mock)
        XCTAssertEqual(sent.count, 1)
        XCTAssertEqual(sent.first?["id"]?.string, m.v2.commands.values.first { $0.isStop }?.id, "the very same message")
    }

    func testAnOlderWorkspaceNamesNoRunAndGetsNoStop() async throws {
        let (m, mock) = try await paired()
        await mock.appendV2(MockV2.page(from: ws, ticket: tid, view: ["title": .string("Rename the product photos"), "status": .string("active"), "running": .bool(true)], rev: 5))
        await m.refresh()
        XCTAssertEqual(m.ticket(ws, tid)?.view?.running, true)
        XCTAssertNil(m.ticket(ws, tid)?.view?.run)
        await m.stopHelper(workspace: ws, ticket: tid)
        let sent = await stops(mock)
        XCTAssertTrue(sent.isEmpty)
    }

    /// The header with its pill at the two phone widths, and the sheet in each state: nothing is cut (pictures kept).
    func testItFitsAt390And430() async throws {
        let (m, _) = try await paired()
        let id = ConversationID.topic(workspace: ws, ticket: tid)
        for (width, height) in [(390.0, 844.0), (430.0, 932.0)] {
            let pill = UIHostingController(rootView: StopPill(ticket: try XCTUnwrap(m.ticket(ws, tid)), ticketId: tid, items: []) {}.environment(m))
            let fit = pill.sizeThatFits(in: CGSize(width: 400, height: 100))
            XCTAssertGreaterThanOrEqual(fit.height, 44); XCTAssertLessThan(fit.width, 120, "leaves the title its room")
            try await picture("ticket-\(Int(width))", width, height, NavigationStack { ConversationView(id: id) }.environment(m).environment(HiddenQuestions()))
            for (name, last) in [("working", nil), ("stopping", "started"), ("stopped", "finished"), ("not-stopped", "refused")] as [(String, String?)] {
                let (one, mock) = try await paired()
                if let last {
                    let msg = V2Build.stopCommand(workspace: ws, ticket: tid, ticketKey: nil, run: MockV2.runId, phone: "ph_iphone0001")
                    one.remember(msg)
                    await mock.appendV2(MockV2.item(of: msg["id"]?.string ?? "", from: ws, value: last, rev: 9, where_: "phone", by: nil,
                                                    reason: last == "refused" ? "This phone may only read here" : nil))
                    await one.refresh()
                }
                let sheet = StopSheet(ticket: try XCTUnwrap(one.ticket(ws, tid)), ticketId: tid, workspaceName: "Pilatus Workspace", items: [])
                    .background(Theme.surface).environment(one)
                try await picture("sheet-\(name)-\(Int(width))", width, 220, sheet)
            }
        }
    }
    /// How many different colours a small copy of the picture has: a black one has one.
    private func colours(_ image: UIImage) throws -> Int {
        let side = 64
        let c = try XCTUnwrap(CGContext(data: nil, width: side, height: side, bitsPerComponent: 8, bytesPerRow: side * 4, space: CGColorSpaceCreateDeviceRGB(),
                                        bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue))
        c.draw(try XCTUnwrap(image.cgImage), in: CGRect(x: 0, y: 0, width: side, height: side))
        let px = UnsafeRawBufferPointer(start: try XCTUnwrap(c.data), count: side * side * 4)
        return Set(stride(from: 0, to: px.count, by: 4).map { [px[$0], px[$0 + 1], px[$0 + 2]] }).count
    }
    private func picture(_ name: String, _ width: Double, _ height: Double, _ view: some View) async throws {
        // a window without the app's scene is never drawn: its picture is black
        let scene = try XCTUnwrap(UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first)
        let w = UIWindow(windowScene: scene); w.frame = CGRect(x: 0, y: 0, width: width, height: height)
        w.overrideUserInterfaceStyle = .dark
        w.rootViewController = UIHostingController(rootView: view.preferredColorScheme(.dark))
        w.makeKeyAndVisible(); defer { w.isHidden = true }
        try await Task.sleep(for: .milliseconds(700))
        let image = UIGraphicsImageRenderer(bounds: w.bounds).image { _ in w.drawHierarchy(in: w.bounds, afterScreenUpdates: true) }
        XCTAssertGreaterThan(try colours(image), 3, "\(name): the picture is empty")
        let a = XCTAttachment(image: image); a.name = "stop-" + name; a.lifetime = .keepAlways; add(a)
    }
}
