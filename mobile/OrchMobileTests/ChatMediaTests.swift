import XCTest
@testable import OrchMobile

/// ORCH-3434 (accepted 8 Dec): pictures in a grid, video and voice in the chat, file cards with kind and size, helper
/// text formatted like the workspace chat, upload and download progress.
final class ChatMediaTests: XCTestCase {
    // MARK: picture grid

    func testGridLikeEveryMessenger() {
        XCTAssertEqual(MediaGrid.rows(count: 0), [])
        XCTAssertEqual(MediaGrid.rows(count: 1), [[0]])
        XCTAssertEqual(MediaGrid.rows(count: 2), [[0, 1]])
        XCTAssertEqual(MediaGrid.rows(count: 3), [[0], [1, 2]])
        XCTAssertEqual(MediaGrid.rows(count: 4), [[0, 1], [2, 3]])
        XCTAssertEqual(MediaGrid.rows(count: 9), [[0, 1], [2, 3]], "never more than four tiles")
        XCTAssertEqual(MediaGrid.more(count: 4), 0)
        XCTAssertEqual(MediaGrid.more(count: 6), 2, "the fourth tile says +2")
        XCTAssertGreaterThan(MediaGrid.rowHeight(count: 1), MediaGrid.rowHeight(count: 4), "one picture alone is taller")
    }

    // MARK: file cards

    func testFileCardSaysKindAndSizeBeforeTheTap() {
        XCTAssertEqual(FileFace.kind(name: "export.py"), .code)
        XCTAssertEqual(FileFace.badge("export.py"), "PY")
        XCTAssertEqual(FileFace.subtitle(name: "export.py", size: 4096), "Code · 4 KB · opens in the app")
        XCTAssertEqual(FileFace.kind(name: "report-q3.pdf"), .pdf)
        XCTAssertTrue(FileFace.subtitle(name: "report-q3.pdf", size: 1_800_000).hasPrefix("PDF · "))
        XCTAssertFalse(FileFace.subtitle(name: "report-q3.pdf", size: 1_800_000).contains("opens in the app"))
        XCTAssertEqual(FileFace.kind(name: "raw-data.zip"), .archive)
        XCTAssertEqual(FileFace.badge("raw-data.zip"), "ZIP")
        XCTAssertEqual(FileFace.badge("no-extension"), "FILE")
        XCTAssertEqual(FileFace.badge("weird.verylongext"), "FILE")
        XCTAssertEqual(FileFace.badge("Dockerfile"), "DOCK")
        XCTAssertEqual(FileFace.kind(name: "blob", mime: "video/mp4"), .video)
        XCTAssertEqual(FileFace.kind(name: "notes.unknown", mime: "text/plain"), .text)
    }

    func testDownloadShowsHowFarItIs() {
        XCTAssertEqual(FileFace.subtitle(name: "raw-data.zip", size: 38 * 1_000_000, downloading: 0.4).components(separatedBy: " · ").last, "Downloading 40%")
        XCTAssertEqual(TransferMath.percent(0.999), "99%", "never 100 % before it is done")
        XCTAssertEqual(TransferMath.percent(1.7), "100%")
        XCTAssertEqual(TransferMath.percent(.nan), "0%")
        XCTAssertTrue(TransferMath.worthShowing(old: 0.1, new: 0.13))
        XCTAssertFalse(TransferMath.worthShowing(old: 0.1, new: 0.11), "small steps do not redraw")
        XCTAssertTrue(TransferMath.worthShowing(old: 0.99, new: 1), "the end always shows")
    }

    @MainActor func testProgressRegistryKeepsStepsAndEnds() {
        let p = TransferProgress()
        p.set("b_x", 0.1); p.set("b_x", 0.105)
        XCTAssertEqual(p.fraction("b_x"), 0.1)
        p.set("b_x", 0.5)
        XCTAssertEqual(p.fraction("b_x"), 0.5)
        p.end("b_x")
        XCTAssertNil(p.fraction("b_x"))
        p.set("b_y", 0.3); p.cancel("b_y")
        XCTAssertNil(p.fraction("b_y"), "a cancelled transfer leaves no bar behind")
    }

    // MARK: code and text open in the app

    func testCodeAndTextOpenInTheAppOthersDoNot() {
        XCTAssertTrue(FileFace.opensAsText(name: "export.py"))
        XCTAssertTrue(FileFace.opensAsText(name: "README.md"))
        XCTAssertTrue(FileFace.opensAsText(name: "config.yaml"))
        XCTAssertFalse(FileFace.opensAsText(name: "data.csv"), "a table keeps the table preview")
        XCTAssertFalse(FileFace.opensAsText(name: "page.html"), "a web page is never drawn as text here")
        XCTAssertFalse(FileFace.opensAsText(name: "raw-data.zip"))
        XCTAssertEqual(FileFace.text(of: Data("print(1)\n".utf8)), "print(1)\n")
        XCTAssertNil(FileFace.text(of: Data([0xff, 0xfe, 0x00, 0x01])), "not UTF-8: shared, not shown")
        XCTAssertNil(FileFace.text(of: Data("a\u{0}b".utf8)), "binary with a NUL is no text")
        XCTAssertNil(FileFace.text(of: Data(count: FileFace.maxTextBytes + 1)))
    }

    // MARK: voice and video play in the chat

    func testVoiceAndVideoAreRecognisedFromTheMessage() {
        let voice = MessageAttachment(blobId: "b_0123456789abcdef", kind: .voice, name: "note.m4a", size: 1000, mime: "audio/mp4", duration: 42)
        let audioFile = MessageAttachment(blobId: "b_0123456789abcdef", kind: .file, name: "memo.mp3", size: 1000, mime: "audio/mpeg")
        let video = MessageAttachment(blobId: "b_0123456789abcdef", kind: .file, name: "clip.mov", size: 1000, mime: "video/quicktime", duration: 24)
        let pdf = MessageAttachment(blobId: "b_0123456789abcdef", kind: .file, name: "a.pdf", size: 1000, mime: "application/pdf")
        let photo = MessageAttachment(blobId: "b_0123456789abcdef", kind: .image, name: "p.jpg", size: 1000, mime: "image/jpeg")
        XCTAssertTrue(FileFace.isVoice(voice)); XCTAssertTrue(FileFace.isVoice(audioFile))
        XCTAssertTrue(FileFace.isVideo(video)); XCTAssertFalse(FileFace.isVideo(pdf))
        XCTAssertTrue(FileFace.isPicture(photo)); XCTAssertFalse(FileFace.playsInline(pdf))
        let unsafe = MessageAttachment(blobId: "../etc/passwd", kind: .file, name: "clip.mp4", size: 1, mime: "video/mp4")
        XCTAssertFalse(FileFace.isVideo(unsafe), "an id that is not a blob id never plays")
        XCTAssertEqual(MediaClock.text(24), "0:24")
        XCTAssertEqual(MediaClock.text(3725), "1:02:05")
        XCTAssertNil(MediaClock.text(0))
    }

    func testVideoFileNameNeverComesFromTheWorkspace() {
        XCTAssertEqual(FileFace.videoFileName(blobId: "b_0123456789abcdef", name: "clip.MOV"), "b_0123456789abcdef.mov")
        XCTAssertEqual(FileFace.videoFileName(blobId: "b_0123456789abcdef", name: "../../evil.sh"), "b_0123456789abcdef.mp4")
        XCTAssertNil(FileFace.videoFileName(blobId: "../x", name: "clip.mp4"), "path parts in the id: nothing is written")
        XCTAssertNil(FileFace.videoFileName(blobId: "a/b", name: "clip.mp4"))
    }

    func testSendButtonNamesWhatIsSent() {
        XCTAssertEqual(MediaPickerWords.send(photos: 1, videos: 0), "Send photo")
        XCTAssertEqual(MediaPickerWords.send(photos: 3, videos: 0), "Send 3 photos")
        XCTAssertEqual(MediaPickerWords.send(photos: 0, videos: 1), "Send video")
        XCTAssertEqual(MediaPickerWords.send(photos: 2, videos: 1), "Send 3")
    }

    // MARK: helper text reads like the workspace chat

    func testListsAndCodeAreDrawnAsBlocks() {
        XCTAssertTrue(MarkdownBlocks.isRich("**Draft is ready.** Two things left:\n- subject line `Winter sale`\n- picture for the header"))
        XCTAssertTrue(MarkdownBlocks.isRich("- one item"))
        XCTAssertTrue(MarkdownBlocks.isRich("Run:\n```\nmake\n```"))
        XCTAssertFalse(MarkdownBlocks.isRich("Done, **nothing** for you."))
        XCTAssertFalse(MarkdownBlocks.isRich("Line one\nLine two"))
    }

    func testBoldAndCodeLoseTheirMarks() {
        let s = String(MarkdownBlocks.inline("**Draft is ready.** Use `Winter sale`").characters)
        XCTAssertEqual(s, "Draft is ready. Use Winter sale")
    }

    func testBareAddressIsALinkThatShowsWhereItGoes() {
        let s = MarkdownBlocks.inline("Preview: https://pages.example.com/p/8fk2")
        let link = s.runs.compactMap(\.link).first
        XCTAssertEqual(link?.host, "pages.example.com")
        XCTAssertEqual(String(s.characters), "Preview: https://pages.example.com/p/8fk2", "the address is its own label: no host added")
        let www = MarkdownBlocks.inline("see www.example.com today")
        XCTAssertEqual(www.runs.compactMap(\.link).first?.host, "www.example.com")
    }

    func testAddressInCodeStaysCodeAndAppLinksStayDead() {
        let code = MarkdownBlocks.inline("`curl https://example.com`")
        XCTAssertTrue(code.runs.compactMap(\.link).isEmpty, "code is never a link")
        let app = MarkdownBlocks.inline("open tel:+41000 or orch://pair?code=1")
        XCTAssertFalse(app.runs.compactMap(\.link).contains { ["tel", "orch"].contains($0.scheme ?? "") })
    }

    func testNamedTicketFileStillOpensInTheViewer() throws {
        let file = TicketSnapshot.Attachment(kind: "file", name: "report.pdf", artifactId: "a_aaaaaaaaaaaa")
        let s = MarkdownBlocks.inline("**See** report.pdf", attachments: [file])
        let link = try XCTUnwrap(s.runs.compactMap(\.link).first)
        XCTAssertEqual(ArtifactMentions.attachmentId(from: link), "a_aaaaaaaaaaaa")
    }
}
