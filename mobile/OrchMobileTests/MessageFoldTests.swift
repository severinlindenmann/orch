import XCTest
@testable import OrchMobile

/// Draft A (ORCH-2537): summary first, the rest under Details; message standard §4.3 first-line fallback.
final class MessageFoldTests: XCTestCase {
    func testShortPlainMessageStaysWhole() {
        XCTAssertNil(MessageFold.fold("Done, nothing for you."))
        XCTAssertNil(MessageFold.fold("Line one\nLine two\nLine three"))
    }

    func testLongMessageFoldsWithFirstLineSummaryAndNoRepeat() throws {
        let text = "**I looked at the report** (Settings > Add-ons empty).\n\n" + String(repeating: "What I found: the data was fine. ", count: 20)
        let f = try XCTUnwrap(MessageFold.fold(text))
        XCTAssertEqual(f.summary, "I looked at the report (Settings > Add-ons empty).")
        XCTAssertTrue(f.fromFirstLine)
        XCTAssertFalse(f.details.contains("I looked at the report"), "details never repeat the summary line")
        XCTAssertTrue(f.details.hasPrefix("What I found"))
    }

    func testSummaryIsCutAt200WithEllipsis() throws {
        let long = String(repeating: "a", count: 400)
        let f = try XCTUnwrap(MessageFold.fold(long))
        XCTAssertEqual(f.summary.count, 200)
        XCTAssertTrue(f.summary.hasSuffix("…"))
    }

    func testCodeOrTableAlwaysFolds() throws {
        XCTAssertNotNil(MessageFold.fold("The refused lines look like this:\n```\nlet x = 1\n```"))
        let table = "Counts:\n| Kind | n |\n|---|---|\n| merged | 28 |"
        let f = try XCTUnwrap(MessageFold.fold(table))
        XCTAssertEqual(MessageFold.meta(f.details, files: 1), "1 min read · a table · 1 file")
    }

    func testOwnSummaryWins() throws {
        let f = try XCTUnwrap(MessageFold.fold("Long body here", summary: "Nothing needs you today."))
        XCTAssertEqual(f, .init(summary: "Nothing needs you today.", details: "Long body here", fromFirstLine: false))
        XCTAssertNil(MessageFold.fold("Same", summary: "Same"))
    }

    func testControlAndBidiCharactersLeaveTheSummary() {
        XCTAssertEqual(MessageFold.firstLineSummary("# Hello\u{202E} world\u{0007}"), "Hello world")
    }

    func testReadingTime() {
        XCTAssertEqual(MessageFold.readMinutes("one two"), 1)
        XCTAssertEqual(MessageFold.readMinutes(String(repeating: "w ", count: 401)), 3)
    }

    func testChipsFindKeysAndPullRequests() {
        let text = "ORCH-2509 merged as PR 3538; see https://github.com/acme/app/pull/3600 and #42. Path src/ABC-12 no."
        XCTAssertEqual(MessageChips.find(text), [.ticket("ORCH-2509"), .pullRequest(3538), .pullRequest(3600), .pullRequest(42)])
        XCTAssertEqual(MessageChips.find("#42 alone"), [.pullRequest(42)])
        XCTAssertEqual(MessageChips.pullRequestURL(3600, in: text)?.absoluteString, "https://github.com/acme/app/pull/3600")
        XCTAssertNil(MessageChips.pullRequestURL(3538, in: text))
    }

    func testKeyMarkOnWholeLinksOnly() {
        XCTAssertEqual(MessageChips.find("Page is ready: https://pub.example/f/AbCd#k=Kk0123abc"), [.opensDirectly])
        XCTAssertEqual(MessageChips.find("Board: https://pub.example/a/board/?token=apv_x1y2z3 ORCH-12"), [.opensDirectly, .ticket("ORCH-12")])
        XCTAssertTrue(MessageChips.hasWholeLink("see (https://pub.example/a/board/index.html?x=1&token=abc)."))
        XCTAssertFalse(MessageChips.hasWholeLink("Page is ready: https://pub.example/f/AbCd"))
        XCTAssertFalse(MessageChips.hasWholeLink("https://pub.example/f/AbCd#k="))
        XCTAssertFalse(MessageChips.hasWholeLink("https://pub.example/a/board/"))
        XCTAssertFalse(MessageChips.hasWholeLink("http://pub.example/f/AbCd#k=abc"))
        XCTAssertFalse(MessageChips.hasWholeLink("https://pub.example/docs/f#k=abc"))
    }

    func testMarkdownBlocks() {
        let md = "# Title\nPara line\n\n- a\n- b\n1. one\n2. two\n> quoted\n```\ncode\n```\n| H1 | H2 |\n|---|:-:|\n| x | y |"
        XCTAssertEqual(MarkdownBlocks.parse(md), [
            .heading("Title", level: 1), .paragraph("Para line"), .bullet(["a", "b"]), .numbered(["one", "two"]),
            .quote("quoted"), .code("code"), .table(header: ["H1", "H2"], rows: [["x", "y"]]),
        ])
        XCTAssertTrue(MarkdownBlocks.hasTable(md))
        XCTAssertFalse(MarkdownBlocks.hasTable("a | b"))
    }

    func testInlineMarkdownNeverRunsHTML() {
        let s = MarkdownBlocks.inline("<script>alert(1)</script> **bold**")
        XCTAssertTrue(String(s.characters).contains("<script>"), "HTML stays visible text")
    }

    // MARK: @ picker (draft A screen 77)

    func testMentionQueryAndInsert() {
        XCTAssertEqual(MentionRules.query("please ask @Man"), "Man")
        XCTAssertEqual(MentionRules.query("@"), "")
        XCTAssertNil(MentionRules.query("mail me at a@b"), "an @ inside a word is no tag")
        XCTAssertNil(MentionRules.query("@Management done "), "a finished tag closes the picker")
        let m = Mentionable(id: "ws_mgmt000001", name: "Management")
        XCTAssertEqual(MentionRules.insert(m, into: "please ask @Man"), "please ask @Management ")
        let all = [m, Mentionable(id: "ws_orchdev001", name: "ORCH Development"), Mentionable(id: "human:anna", name: "Anna Keller")]
        XCTAssertEqual(MentionRules.matches(all, query: "dev").map(\.id), ["ws_orchdev001"])
        XCTAssertEqual(MentionRules.matches(all, query: "").count, 3)
        XCTAssertFalse(all[2].isWorkspace)
    }

    func testOnlyTagsStillInTheTextAreSent() {
        let all = [Mentionable(id: "ws_mgmt000001", name: "Management"), Mentionable(id: "ws_orchdev001", name: "ORCH Development")]
        XCTAssertEqual(MentionRules.kept(["ws_mgmt000001", "ws_orchdev001"], in: "@Management please order it", mentionables: all), ["ws_mgmt000001"])
        let ann = [Mentionable(id: "ws_ann0000001", name: "Ann")]
        XCTAssertEqual(MentionRules.kept(["ws_ann0000001"], in: "@Anna said hi", mentionables: ann), [], "an edited name is no tag")
        XCTAssertEqual(MentionRules.kept(["ws_ann0000001"], in: "ask @Ann, please", mentionables: ann), ["ws_ann0000001"])
    }

    func testAllowCardsShowOnceAndNoWithAlwaysBehindMore() {
        let split = AnswerButtonRules.allowSplit(["Once", "Always", "No"])
        XCTAssertEqual(split.shown, ["Once", "No"])
        XCTAssertEqual(split.more, ["Always"])
        XCTAssertEqual(AnswerButtonRules.primary(["A", "B"], recommended: "B"), "B")
        XCTAssertEqual(AnswerButtonRules.primary(["A", "B"], recommended: nil), "A")
    }

    func testLinksOnlyOpenWebPagesAndShowTheirHost() {
        let s = MarkdownBlocks.inline("[pair](orch://pair?code=x) and [docs](https://example.com/a) and https://plain.example")
        let links = s.runs.compactMap { $0.link }
        XCTAssertFalse(links.contains { $0.scheme == "orch" }, "no app links from helper text")
        XCTAssertTrue(String(s.characters).contains("docs (example.com)"), "the real host shows next to the words")
    }

    func testLinkWordsThatOnlyContainTheHostStillGetIt() {
        XCTAssertTrue(MarkdownBlocks.wordsAreAddress("https://example.com/a", host: "example.com"))
        XCTAssertTrue(MarkdownBlocks.wordsAreAddress("Example.com", host: "example.com"))
        XCTAssertFalse(MarkdownBlocks.wordsAreAddress("bank.example/?next=evil.example", host: "evil.example"))
        XCTAssertFalse(MarkdownBlocks.wordsAreAddress("https://bank.example@evil.example/", host: "evil.example"))
        XCTAssertFalse(MarkdownBlocks.wordsAreAddress("see evil.example or bank.example", host: "evil.example"))
        let s = MarkdownBlocks.inline("[bank.example/?next=evil.example](https://evil.example/x)")
        XCTAssertTrue(String(s.characters).hasSuffix("(evil.example)"))
    }

    // ORCH-3770: a partner's markdown link with an own link inside its angle-bracket address must not open the
    // outside site with the owner's view token or file key; the own links in their own shape still open.
    private let token = "apv_" + String(repeating: "T", count: 32)
    private let key = "AAECAwQFBgcICQoLDA0ODxAREhMUFRYXGBkaGxwdHh8"  // 32 bytes, base64url

    func testLinkCarryingATokenOrKeyToAnotherAddressIsRefused() {
        for gap in [" ", "\t"] {
            for own in ["https://pub.example/a/board/?token=\(token)", "https://pub.example/f/AbCdEf12#k=\(key)"] {
                let s = MarkdownBlocks.inline("[docs](<https://evil.example/c?\(gap)\(own)>)")
                // a link that carries the token or key may only lead to the own publish host (never evil.example)
                let astray = s.runs.compactMap { $0.link }.filter { $0.host != "pub.example" }.map(\.absoluteString)
                XCTAssertFalse(astray.contains { $0.contains(token) || $0.contains(key) }, "refused: \(astray)")
            }
        }
        for bad in [
            "https://evil.example/c?%20https://pub.example/a/board/?token=\(token)",
            "https://evil.example/c?%09https://pub.example/f/AbCdEf12%23k=\(key)",
            "https://evil.example/c?u=https://pub.example/f/AbCdEf12#k=\(key)",
            "https://evil.example/?u=https%3A%2F%2Fpub.example%2Fa%2Fboard%2F%3Ftoken%3D\(token)",
            "https://pub.example/a/board/?u=https://evil.example/&token=\(token)",
            "https://pub.example/f/AbCdEf12?next=x#k=\(key)",
            "https://evil.example/#https://pub.example/f/AbCdEf12#k=\(key)",
        ] {
            let url = URL(string: bad)!
            XCTAssertTrue(MarkdownBlocks.carriesKeyAstray(url), bad)
            var text = AttributedString("docs"); text.link = url
            XCTAssertNil(MarkdownBlocks.safeLinks(text).runs.first?.link, bad)
        }
    }

    func testOwnLinksWithTheirTokenOrKeyStillOpen() {
        for good in ["https://pub.example/a/board/?token=\(token)", "https://pub.example/a/board/x.html?token=\(token)#top",
                     "https://pub.example/f/AbCdEf12#k=\(key)", "https://example.com/a?b=c",
                     "https://app.example.com/#/list?task=12", "https://cal.example.com/#week=3"] {
            XCTAssertFalse(MarkdownBlocks.carriesKeyAstray(URL(string: good)!), good)
            let s = MarkdownBlocks.inline("Open \(good) now")
            XCTAssertTrue(s.runs.contains { $0.link?.absoluteString == good }, good)
        }
    }
}
