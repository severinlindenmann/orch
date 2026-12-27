import XCTest
@testable import OrchMobile

/// ORCH-6362: the rules of the ticket's head, its files, and the lines of Settings.
final class PhoneTicketsSettingsTests: XCTestCase {
    func testOnlyATicketsTitleTakesTwoLines() {
        XCTAssertEqual(ConversationRules.titleLines(ticket: true, false), 2)
        XCTAssertEqual(ConversationRules.titleLines(ticket: true, true), 2)
        for large in [false, true] { XCTAssertEqual(ConversationRules.titleLines(ticket: false, large), ChatsRowRules.titleLines(large), "General and a new ticket stay") }
    }

    // MARK: Files and links

    private let chat = ConversationID.topic(workspace: "ws_1", ticket: "t_1")
    private func files(messages: [ConvItem] = [], attachments: [TicketSnapshot.Attachment] = [], refs: [RefRow] = [], away: [TicketSnapshot.AwayFile] = []) -> SharedFiles {
        SharedFiles(entries: InfoGrouping.entries(messages: messages, ticketAttachments: attachments, ticketAt: "", conversation: chat), references: refs, away: away)
    }
    private func names(_ f: SharedFiles) -> [String] {
        f.all.map { item in
            switch item {
            case .entry(let e): e.item.name ?? e.item.title
            case .away(_, let a): a.name
            case .reference(let r): r.id
            }
        }
    }

    func testAllKindsNewestFirstEachOnce() {
        var message = ConvItem(id: "m1", at: "2026-12-27T08:00:00Z", side: .me)
        message.attachments = [MessageAttachment(blobId: "b_1", kind: .image, name: "a.jpg", size: 10, mime: "image/jpeg"),
                               MessageAttachment(blobId: "b_v", kind: .voice, name: "v.m4a", size: 5, mime: "audio/m4a")]
        let f = files(messages: [message], attachments: [
            .init(kind: "image", blobId: "b_1", name: "a.jpg", size: 10, at: "2026-12-27T08:30:00Z"),   // the message's picture again
            .init(kind: "link", title: "Offer page", url: "https://example.com/offer", at: "2026-12-27T09:00:00Z"),
            .init(kind: "file", blobId: "b_2", name: "old.pdf", size: 10, at: "2026-12-26T09:00:00Z"),
        ], away: [.init(name: "notes.txt", size: 52, at: "2026-12-27T08:45:00Z", why: "local")])
        XCTAssertEqual(names(f), ["Offer page", "notes.txt", "a.jpg", "old.pdf"])
    }

    func testAReferenceStandsOnceAndTheNumbersAgree() throws {
        let offer = try XCTUnwrap(URL(string: "https://example.com/offer")), plan = try XCTUnwrap(URL(string: "https://example.com/plan"))
        let f = files(attachments: [.init(kind: "link", title: "Offer page", url: offer.absoluteString, at: "2026-12-27T09:00:00Z")], refs: [
            .link(id: "same", title: "Offer page", host: "example.com", url: offer), .link(id: "plan", title: "Plan", host: "example.com", url: plan),
            .ticket(id: "known", label: "PIL-12", known: true), .ticket(id: "unknown", label: "Another ticket", known: false),
            .artifact(id: "gone", name: "x.png", item: nil), .file(id: "path", text: "src/a.py:3"),
        ])
        XCTAssertEqual(names(f), ["Offer page", "plan", "known", "unknown", "gone", "path"])
        XCTAssertEqual(f.counts[.links], 6, "Links and All list the same rows")
        XCTAssertEqual(f.all.count, f.counts.values.reduce(0, +))
    }

    func testNothingSharedNoButton() {
        XCTAssertTrue(files().all.isEmpty)
    }

    // MARK: nothing says Working while the computer is not reachable

    func testNoPlaceSaysWorkingWhileTheComputerIsNotReachable() {
        XCTAssertEqual(StopRules.pill(.working, away: true), "Stop"); XCTAssertEqual(StopRules.pill(.working), "Working")
        XCTAssertEqual(StopRules.pill(.stopped, away: true), "Stopped")
        XCTAssertEqual(StopRules.title(.working, at: nil, away: true), TicketStepWords.notReachable)
        XCTAssertEqual(StopRules.title(.waiting, at: nil, away: true), "Will stop when the computer is back.")
        func row(_ s: TopicStatus) -> TopicSummary {
            TopicSummary(id: .topic(workspace: "ws_1", ticket: "t_1"), title: "T", key: "A-1", status: s, lastLine: "", lastAt: nil, unread: 0, isStarting: false, ticket: nil)
        }
        XCTAssertEqual(WorkspaceChatsRules.status(row(.working), away: true).words, TicketStepWords.notReachable)
        XCTAssertEqual(WorkspaceChatsRules.status(row(.review), away: true), WorkspaceChatsRules.status(row(.review)))
    }

    // MARK: Settings

    func testTheWorkspacesLine() {
        func line(_ online: Int, away: [String] = [], offline: Bool = false) -> String {
            SettingsRules.workspacesLine((0..<online).map { (name: "W\($0)", status: offline ? .offline : .online) }
                                         + away.map { (name: $0, status: WorkspaceStatus.notReachable(.unknown)) })
        }
        XCTAssertEqual(SettingsRules.workspaces(9), "9 workspaces"); XCTAssertEqual(SettingsRules.workspaces(1), "1 workspace")
        XCTAssertEqual(line(8, away: ["Home"]), "8 online · Home not reachable")
        XCTAssertEqual(line(6, away: ["Home", "Bank", "Sales"]), "6 online · 3 not reachable")
        XCTAssertEqual(line(9), "All online"); XCTAssertEqual(line(1), "Online")
        XCTAssertEqual(line(0, away: ["Home"]), "Home not reachable")
        XCTAssertEqual(line(3, offline: true), WorkspaceStatus.offline.text(), "the phone itself has no connection: it does not know")
    }
}
