import XCTest
@testable import OrchMobile

/// ORCH-5778: one message of each kind of address and file a helper sends, so none of them needs a computer again.
/// The texts are the shared cases of contracts/vectors/message-links-v1.json (copied to Fixtures; the sender's test and
/// the relay web app replay the same file; workspace/tests/test_message_links.py checks that the copy is the same).
final class MessageLinksTests: XCTestCase {
    private struct Cases: Decodable { struct Case: Decodable { let name: String; let text: String; let links: [String] }; let cases: [Case] }
    private func cases() throws -> [Cases.Case] {
        let url = try XCTUnwrap(Bundle(for: Self.self).url(forResource: "message-links-v1", withExtension: "json"))
        return try JSONDecoder().decode(Cases.self, from: Data(contentsOf: url)).cases
    }
    private func links(_ s: String) -> [String] { MarkdownBlocks.inline(s).runs.compactMap { $0.link?.absoluteString } }
    private let key = "AAECAwQFBgcICQoLDA0ODxAREhMUFRYXGBkaGxwdHh8"

    func testEveryKindOfAddressIsALinkAndWhole() throws {
        let all = try cases()
        XCTAssertGreaterThan(all.count, 15)
        for c in all { XCTAssertEqual(links(c.text), c.links, c.name) }
    }

    func testTheShortLineOfALongMessageHoldsNoCutAddress() throws {
        for c in try cases() where c.text.count > MessageFold.summaryLimit {
            let short = MessageFold.firstLineSummary(c.text)
            XCTAssertEqual(links(short), [], c.name)
            XCTAssertFalse(short.contains("https://"), c.name)
            XCTAssertTrue(short.hasSuffix("tell me what is missing there:…"), short)
            // this long a message is still shown whole (320 characters); with more text it folds to that short line
            XCTAssertNil(MessageFold.fold(c.text), c.name)
            let longer = c.text + String(repeating: "\nMore words about it.", count: 10)
            XCTAssertEqual(try XCTUnwrap(MessageFold.fold(longer), c.name).summary, short, c.name)
        }
        XCTAssertEqual(MessageFold.firstLineSummary("https://example.com/" + String(repeating: "a", count: 400)), "link…")
        XCTAssertEqual(MessageFold.firstLineSummary("https://example.com/a " + String(repeating: "b", count: 400)).count, 200, "cut as before")
    }

    func testASharedPageAndAFileOpenInTheAppAnyOtherPageInTheBrowser() throws {
        let page = "https://pub.example/f/AbCdEf12#k=\(key)"
        XCTAssertEqual(MessageLinks.viewerId(URL(string: page)!), page)
        XCTAssertEqual(MessageLinks.sharedPage(page)?.kind, .html)
        XCTAssertEqual(MessageLinks.sharedPage(page)?.url?.absoluteString, page)
        XCTAssertEqual(MessageLinks.viewerId(URL(string: "orch-artifact://a1")!), "a1")
        for other in ["https://example.com/a", "https://pub.example/f/AbCdEf12", "http://100.64.0.7:8080/report.html"] {
            XCTAssertNil(MessageLinks.viewerId(URL(string: other)!), other)
            XCTAssertNil(MessageLinks.sharedPage(other), other)
        }
    }

    func testATicketKeyOpensOnlyATicketOfItsWorkspaceThatThePhoneHas() {
        func ticket(_ ws: String, _ id: String, _ key: String) -> Ticket {
            Ticket(id: ws + id, workspace: ws, workspaceName: "W", ticket: id, title: "T", text: "", status: .working, kind: "note",
                   at: "2026-12-24T20:00:00Z", question: nil, key: key)
        }
        let all = [ticket("ws_a", "t_1", "ORCH-12"), ticket("ws_b", "t_2", "PIL-12")]
        XCTAssertEqual(MessageLinks.ticket(key: "ORCH-12", workspace: "ws_a", in: all), "t_1")
        XCTAssertNil(MessageLinks.ticket(key: "PIL-12", workspace: "ws_a", in: all), "a key of another workspace stays words")
        XCTAssertNil(MessageLinks.ticket(key: "ORCH-99", workspace: "ws_a", in: all))
    }

    func testAPullRequestNumberOpensWhenTheTextOrTheTicketHasItsAddress() throws {
        let raw = #"[{"kind":"pr","title":"PR","url":"https://github.com/acme/shop/pull/3601","at":"2026-12-24T20:00:00Z"}]"#
        let files = try JSONDecoder().decode([TicketSnapshot.Attachment].self, from: Data(raw.utf8))
        XCTAssertEqual(MessageLinks.pullRequest(3601, in: "PR 3601 is merged", attachments: files)?.absoluteString, "https://github.com/acme/shop/pull/3601")
        XCTAssertEqual(MessageLinks.pullRequest(7, in: "https://github.com/acme/shop/pull/7", attachments: [])?.absoluteString, "https://github.com/acme/shop/pull/7")
        XCTAssertNil(MessageLinks.pullRequest(360, in: "PR 360", attachments: files))
    }

    /// Every kind of file a helper sends has a place in the app; only an archive goes to Files.
    func testEveryKindOfFileOpensInTheApp() {
        func opens(_ name: String) -> String {
            if FileFace.kind(name: name) == .picture { return "picture" }
            if FileFace.kind(name: name) == .video { return "video" }
            if FileFace.kind(name: name) == .audio { return "audio" }
            if ArtifactItem.isPDF(name: name, mime: nil) { return "pdf" }
            if MediaPrep.mime(forFileName: name).hasPrefix("text/html") { return "page" }
            if FileFace.opensAsText(name: name) { return "text" }
            return ArtifactItem.canPreview(fileName: name) ? "preview" : "share"
        }
        for (name, want) in ["shot.png": "picture", "photo.jpg": "picture", "clip.mp4": "video", "voice.m4a": "audio", "song.mp3": "audio",
                             "offer.pdf": "pdf", "report.html": "page", "notes.md": "text", "run.log": "text", "prices.csv": "preview",
                             "pages.zip": "share"] {
            XCTAssertEqual(opens(name), want, name)
        }
    }
}
