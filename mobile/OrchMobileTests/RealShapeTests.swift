import SwiftUI
import XCTest
@testable import OrchMobile

/// ORCH-5929: times, the Needs you list and every link, with tickets shaped like real ones (`MockReal`).
/// Prints "REAL ..." lines; the numbers are reported, not asserted.
@MainActor
final class RealShapeTests: XCTestCase {
    private var window: UIWindow?
    private var dirs: [URL] = []

    override func setUp() async throws {
        for k in ["mockBig", "mockReal"] { UserDefaults.standard.set(true, forKey: k) }
        UserDefaults.standard.set(1, forKey: "mockLatencyMs"); UserDefaults.standard.set(false, forKey: AppModel.signedOnlyKey)
    }
    override func tearDown() async throws {
        window?.isHidden = true; window = nil
        for k in ["mockBig", "mockReal", "mockLatencyMs", AppModel.signedOnlyKey] { UserDefaults.standard.removeObject(forKey: k) }
        Keychain.delete()
        for d in dirs { try? FileManager.default.removeItem(at: d) }
        dirs = []
    }

    private func loaded() async throws -> AppModel {
        Keychain.save(Credentials(relay: URL(string: "https://relay.test")!, phoneId: "ph_iphone0001", token: "orn_walk", phoneName: "Test"))
        let dir = FileManager.default.temporaryDirectory.appendingPathComponent("real-\(UUID().uuidString)")
        try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true); dirs.append(dir)
        let m = AppModel(useMock: true, outboxDirectory: dir, speechCache: dir.appendingPathComponent("sp"), systemAudioControls: false)
        await m.refresh()
        for _ in 0..<60 where m.hasOlderMessages { await m.loadOlderMessages() }
        return m
    }

    private func firstPicture(_ name: String, _ m: AppModel, _ view: () -> some View) throws {
        let scene = try XCTUnwrap(UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first)
        var values: [Double] = []
        for _ in 0..<5 {
            let w = UIWindow(windowScene: scene); w.frame = CGRect(x: 0, y: 0, width: 390, height: 844); window = w
            let t = ContinuousClock().measure {
                w.rootViewController = UIHostingController(rootView: AnyView(view().environment(m).environment(HiddenQuestions())))
                w.makeKeyAndVisible(); w.layoutIfNeeded(); CATransaction.flush()
            }.components
            values.append(Double(t.seconds) * 1000 + Double(t.attoseconds) / 1e15)
            w.isHidden = true; w.rootViewController = nil
        }
        print(String(format: "REAL %@ %.1f", name, values.sorted()[2]))
    }

    func testTimesAndTheList() async throws {
        let m = try await loaded()
        print("REAL tickets_in_app \(m.updates.count) sample \(MockReal.file.tickets.count)")
        try firstPicture("needs_you", m) { NeedsYouView() }
        try firstPicture("tickets", m) { TicketsView() }
        for (name, t) in [("new_ticket", MockReal.newTicket), ("old_ticket", MockReal.oldTicket), ("files_ticket", MockReal.filesTicket)] {
            try firstPicture(name, m) { NavigationStack { ConversationView(id: .topic(workspace: MockReal.workspace, ticket: t)) } }
        }
        let list = m.needsYou
        let status = Dictionary(MockReal.file.tickets.map { ($0.ticket, $0.status) }, uniquingKeysWith: { a, _ in a })
        print("REAL needs_you holds \(list.holds.count) results \(list.results.count)")
        for h in list.holds { print("REAL holds_status \(h.conversation.ticket.flatMap { status[$0] } ?? "?")") }
        for r in list.results { print("REAL result_status \(status[r.ticket] ?? "?")") }
        let open = MockReal.file.tickets.filter { $0.status != "done" }
        print("REAL open_in_sample \(open.count) waiting \(open.filter { $0.status == "waiting" }.count) review \(open.filter { $0.status == "review" }.count) questions \(MockReal.file.questions.count)")
        print("REAL recent_tickets \(m.recentTickets(1000).count)")
    }

    /// Every address a helper wrote in the real tickets, drawn the way a message draws it: is it a link, and whole?
    func testEveryLinkIsWholeAndCanBeTapped() {
        func inline(_ s: String) -> [String] { MarkdownBlocks.inline(s).runs.compactMap { $0.link?.absoluteString } }
        func links(_ text: String) -> [String] {
            MarkdownBlocks.parse(text).flatMap { block -> [String] in
                switch block {
                case .heading(let s, _), .paragraph(let s), .quote(let s): return inline(s)
                case .bullet(let l), .numbered(let l): return l.flatMap(inline)
                case .table(let h, let rows): return (h + rows.flatMap { $0 }).flatMap(inline)
                case .code: return []
                }
            }
        }
        var total = 0, whole = 0, inCode = 0, cut = 0, none = 0, samples = 0
        for entry in MockReal.file.links {
            let found = links(entry.text).map { $0.removingPercentEncoding ?? $0 }
            for url in entry.urls {
                total += 1
                let want = url.removingPercentEncoding ?? url
                if found.contains(want) { whole += 1; continue }
                let parts = entry.text.components(separatedBy: url)
                let code = parts.first.map { $0.filter { $0 == "`" }.count % 2 == 1 } ?? false
                if code { inCode += 1; continue }
                let short = found.contains { want.hasPrefix($0) || $0.hasPrefix(want) }
                if short { cut += 1 } else { none += 1 }
                if samples < 25 {
                    samples += 1
                    let at = entry.text.range(of: url)!
                    let before = entry.text[..<at.lowerBound].suffix(30), after = entry.text[at.upperBound...].prefix(30)
                    print("REAL link_miss \(short ? "cut" : "no_link") «\(before)[\(url)]\(after)» got \(found.filter { want.hasPrefix($0) || $0.hasPrefix(want) })".replacingOccurrences(of: "\n", with: "⏎"))
                }
            }
        }
        print("REAL links total \(total) whole \(whole) in_code \(inCode) cut_or_longer \(cut) no_link \(none)")
        XCTAssertGreaterThan(total, 100)
    }
}
