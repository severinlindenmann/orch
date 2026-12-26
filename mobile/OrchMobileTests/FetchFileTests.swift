import SafariServices
import XCTest
@testable import OrchMobile

/// ORCH-5924/5925: a tap on the name of a file that is only on the computer fetches that one file and opens it.
/// ORCH-5926: a web address opens over the chat.
final class FetchFileTests: XCTestCase {
    private typealias Away = TicketSnapshot.AwayFile
    private let at = "2026-12-09T09:00:00Z"

    // MARK: the request

    func testTheAskNamesOneFileOfOneTicketAndNothingElse() throws {
        var r = SendRequest(to: "ws_pilatus001", clientId: "3d2c1b0a-9e8f-4a7b-8c6d-5e4f3a2b1c0d", ticket: "t_q3sum1")
        r.load = true; r.loadFile = .init(name: "menu-open.jpg", at: at)
        XCTAssertNoThrow(try r.validate())
        let wire = try XCTUnwrap(JSONSerialization.jsonObject(with: JSONCoding.encoder.encode(r)) as? [String: Any])
        XCTAssertEqual(wire["load_file"] as? [String: String], ["name": "menu-open.jpg", "at": at])
        XCTAssertEqual(Set(wire.keys), ["to", "client_id", "ticket", "load", "load_file"])
        XCTAssertTrue(MessageSigner.sendBodyKeys.contains("load_file"), "covered by the message key, as the relay stores it")
        r.load = nil; r.text = "hi"
        XCTAssertThrowsError(try r.validate(), "never on an ordinary message")
        r.load = true; r.text = nil; r.loadFile = .init(name: "")
        XCTAssertThrowsError(try r.validate())
    }

    // MARK: the answer

    private func file(_ name: String, id: String, at: String? = nil) -> TicketSnapshot.Attachment {
        .init(kind: "image", title: name, blobId: "b_" + id, name: name, size: 1, at: at ?? self.at, artifactId: "a_" + id, rev: "r")
    }
    private func page(_ files: [TicketSnapshot.Attachment], _ away: [Away] = []) -> TicketSnapshot {
        var v = TicketSnapshot(attachments: files); v.away = away; v.filesTotal = files.count + away.count; return v
    }

    func testOnlyTheTappedFileIsTheAnswer() {
        let row = Away(name: "a.png", at: at, why: "local"), old = file("a.png", id: "old", at: "2026-12-08T09:00:00Z")
        XCTAssertNil(FileFetch.answer(page([old], [row]), for: row, had: [old.id]), "a file of the same name that was here before is not it")
        XCTAssertNil(FileFetch.answer(page([file("b.png", id: "b")], [row]), for: row, had: []))
        let new = file("a.png", id: "new")
        XCTAssertEqual(FileFetch.answer(page([new, old]), for: row, had: [old.id]), .came(new))
        XCTAssertNil(FileFetch.answer(nil, for: row, had: []))
    }

    func testTheReasonsAFileStaysOnTheComputer() {
        let row = Away(name: "a.txt", at: at, why: "local")
        for why in ["secret", "size", "unreadable"] {
            XCTAssertEqual(FileFetch.answer(page([], [Away(name: "a.txt", at: at, why: why)]), for: row, had: []), .refused(FileFetch.why(why)!), why)
        }
        XCTAssertEqual(FileFetch.last(page([], [row]), for: row), "This computer needs a newer orch to send it.")
        XCTAssertEqual(FileFetch.last(page([]), for: row), "This file is no longer on the ticket.")
        XCTAssertFalse(Away(name: "a", why: "secret").canFetch)
        XCTAssertFalse(Away(name: "a", why: "unreadable").canFetch)
        XCTAssertFalse(Away(name: "a", size: SendRequest.maxBlobBytes + 1, why: "local").canFetch)
        for why in ["local", "kind", "count", "size"] { XCTAssertTrue(Away(name: "a", why: why).canFetch, why) }
    }

    // MARK: the screen

    func testPicturesStandWithThePhotosEverythingElseWithTheFiles() {
        let rows = MockRelay.awayRows()
        XCTAssertEqual(InfoGrouping.away(in: .photos, from: rows).map(\.name), ["start-page-390.png", "menu-open.jpg", "basket-3-items.png"])
        XCTAssertEqual(InfoGrouping.away(in: .files, from: rows).count, 6)
        XCTAssertEqual(InfoGrouping.away(in: .files, from: [Away(name: "a.png", why: "secret")]).count, 1, "a picture that stays says why, with the files")
        XCTAssertTrue(InfoGrouping.away(in: .links, from: rows).isEmpty)
    }

    func testEveryKindSaysWhatATapDoes() {
        for (name, action) in [("a.pdf", "Open"), ("a.mp4", "Play"), ("a.mov", "Play"), ("a.m4v", "Play"), ("a.m4a", "Play"), ("a.mp3", "Play"),
                               ("a.wav", "Play"), ("a.txt", "Open"), ("a.md", "Open"), ("a.csv", "Open"),
                               ("a.xlsx", "Share"), ("a.docx", "Share"), ("a.zip", "Share"), ("a.ogg", "Share")] {
            XCTAssertEqual(FileFace.action(name: name), action, name)
        }
        XCTAssertTrue(FileFace.detail(name: "a.xlsx", size: 18_000).hasSuffix(" · opens in another app"))
        XCTAssertTrue(FileFace.detail(name: "a.pdf", size: 18_000).hasSuffix(" · PDF"))
        XCTAssertEqual(ArtifactItem(Away(name: "a.JPG", why: "local"), in: nil).kind, .image)
        XCTAssertEqual(ArtifactItem(Away(name: "a.pdf", why: "local"), in: nil).kind, .pdf)
        XCTAssertEqual(ArtifactItem(Away(name: "a.mp4", why: "local"), in: nil).kind, .file)
    }

    func testANameInAMessageIsTappableAlsoWhenItsFileIsOnTheComputer() {
        let away = Away(name: "menu-open.jpg", at: at, why: "local"), kept = Away(name: "logins.txt", at: at, why: "secret")
        let view = page([file("a.png", id: "a")], [away, kept])
        let found = ArtifactMentions.mentions(in: "See shots/menu-open.jpg, a.png and logins.txt.", attachments: view.tappable)
        XCTAssertEqual(found.map(\.attachmentId), [away.id, "a_a"])
    }

    // MARK: against the mock relay

    @MainActor
    private func mockModel() async throws -> (AppModel, MockRelay) {
        Keychain.delete()
        let dir = FileManager.default.temporaryDirectory.appendingPathComponent("fetch-\(UUID().uuidString)").appendingPathComponent("outbox")
        addTeardownBlock { Keychain.delete(); try? FileManager.default.removeItem(at: dir.deletingLastPathComponent()) }
        let m = AppModel(useMock: true, session: StubProtocol.session(), voiceMode: .scripted, outboxDirectory: dir,
                         speechCache: dir.appendingPathComponent("sp"), systemAudioControls: false)
        m.openSampleInvite(); await m.connect(phoneName: "T"); await m.finishSetup(allowNotifications: false)   // unpaired, nothing refreshes
        let mock = try XCTUnwrap(m.mock)
        await mock.seedAwayFiles()
        await m.refresh()
        return (m, mock)
    }

    /// Nothing is asked before a tap; every kind comes with its bytes after one, and only the tapped one.
    @MainActor
    func testATapFetchesThatOneFileOfEveryKind() async throws {
        let (m, mock) = try await mockModel()
        let before = await mock.requests.filter { $0.loadFile != nil }.count
        XCTAssertEqual(before, 0)
        for name in ["start-page-390.png", "menu-open.jpg", "offer-spring-fair.pdf", "price-table-walk.wav", "notes.txt", "prices-2027.xlsx"] {
            let row = try XCTUnwrap(m.ticket(MockRelay.pilatus, "t_q3sum1")?.view?.away.first { $0.name == name }, name)
            let came = try await m.fetchFile(row, workspace: MockRelay.pilatus, ticket: "t_q3sum1")
            XCTAssertEqual(came.name, name)
            let bytes = await m.blob(try XCTUnwrap(came.blobId))
            XCTAssertEqual(bytes?.count, came.size, name)
            XCTAssertFalse(m.isFetching(row, workspace: MockRelay.pilatus, ticket: "t_q3sum1"))
        }
        let asked = await mock.requests.compactMap(\.loadFile?.name)
        XCTAssertEqual(asked.count, 6, "one ask per tap")
        XCTAssertEqual(m.ticket(MockRelay.pilatus, "t_q3sum1")?.view?.away.map(\.name), ["basket-3-items.png", "full-recording.mp4", "logins.txt"])
    }

    // MARK: against a relay that is not the demo

    @MainActor
    private func paired(status: Int = 200) -> AppModel {
        Keychain.save(Credentials(relay: URL(string: "https://relay.test")!, phoneId: "ph_fetch0001", token: "orn_fetch", phoneName: "Test"))
        StubProtocol.handler = { r in
            r.url?.path == "/v1/phone/send"
                ? (status, Data((status == 200 ? #"{"id":"m_fetch000000001"}"# : #"{"error":{"code":"invalid","message":"x"}}"#).utf8))
                : (200, Data(#"{"items":[]}"#.utf8))
        }
        return AppModel(useMock: false, session: StubProtocol.session())
    }
    private func words(_ e: Error) -> String { (e as? FileFetch.Failed)?.words ?? "\(e)" }

    @MainActor
    func testAnOlderRelayAndASilentComputerSaySo() async throws {
        defer { Keychain.delete(); StubProtocol.handler = nil }
        let row = Away(name: "a.png", at: at, why: "local")
        do { _ = try await paired(status: 422).fetchFile(row, workspace: "ws_pilatus001", ticket: "t_fetch01"); XCTFail("no file") }
        catch { XCTAssertEqual(words(error), "Your server needs an update to send single files.") }
        do { _ = try await paired().fetchFile(row, workspace: "ws_pilatus001", ticket: "t_fetch01", wait: .milliseconds(300)); XCTFail("no file") }
        catch { XCTAssertEqual(words(error), FileFetch.silent) }
    }

    private func item(_ rev: Int, files: String, away: String, list: Bool = true) throws -> V2Message {
        let view = #"{"title":"T","status":"active","running":false,"checklist":[{"text":"S","done":false}],"done":0,"total":1,"history_tail":[],"attachments":[\#(files)]"#
            + (list ? #","away":[\#(away)],"files_total":2}"# : "}")
        let ws = "ws_pilatus001", t = "t_fetch01"
        let raw = #"{"schema":"orch.msg/2","id":"m_fe\#(String(format: "%014d", rev))","from":"\#(ws)","to":"person","chat":"\#(V2.chatId(workspace: ws, ticket: t))","created_at":"\#(at)","kind":"state","subtype":"ticket","ticket":{"id":"\#(t)","owner":"\#(ws)"},"state":{"rev":\#(rev),"at":"\#(at)","ticket_view":\#(view)}}"#
        return try XCTUnwrap(V2Message(PhoneItem(message: JSONDecoder().decode(JSONValue.self, from: Data(raw.utf8)))))
    }

    /// A result that comes in between is not the answer; the page with the file is.
    @MainActor
    func testThePageWithTheFileEndsTheWaitAnOrdinaryPageDoesNot() async throws {
        defer { Keychain.delete(); StubProtocol.handler = nil }
        let m = paired(), row = Away(name: "a.png", at: at, why: "local"), wire = #"{"name":"a.png","at":"\#(at)","why":"local"}"#
        func apply(_ v: V2Message) { var f = m.v2; f.apply(v); m.setV2(f) }
        apply(try item(1, files: "", away: wire))
        let ask = Task { try await m.fetchFile(row, workspace: "ws_pilatus001", ticket: "t_fetch01", wait: .seconds(20), grace: .milliseconds(200)) }
        try await Task.sleep(for: .milliseconds(400))
        XCTAssertTrue(m.isFetching(row, workspace: "ws_pilatus001", ticket: "t_fetch01"))
        apply(try item(2, files: "", away: "", list: false))
        try await Task.sleep(for: .milliseconds(700))
        XCTAssertTrue(m.isFetching(row, workspace: "ws_pilatus001", ticket: "t_fetch01"), "still waiting")
        apply(try item(3, files: #"{"kind":"image","title":"a.png","blob_id":"b_aaaaaaaaaaaaaaaa","name":"a.png","size":1,"at":"\#(at)","id":"a_000000000009"}"#, away: ""))
        let came = try await ask.value
        XCTAssertEqual(came.blobId, "b_aaaaaaaaaaaaaaaa")
    }

    /// An older orch answers with the page alone: after a moment the person reads why.
    @MainActor
    func testAnOlderOrchOnTheComputerSaysSo() async throws {
        defer { Keychain.delete(); StubProtocol.handler = nil }
        let m = paired(), row = Away(name: "a.png", at: at, why: "local"), wire = #"{"name":"a.png","at":"\#(at)","why":"local"}"#
        func apply(_ v: V2Message) { var f = m.v2; f.apply(v); m.setV2(f) }
        apply(try item(1, files: "", away: wire))
        let ask = Task { try await m.fetchFile(row, workspace: "ws_pilatus001", ticket: "t_fetch01", wait: .seconds(20), grace: .milliseconds(200)) }
        try await Task.sleep(for: .milliseconds(400))
        apply(try item(2, files: "", away: wire))
        do { _ = try await ask.value; XCTFail("no file") } catch { XCTAssertEqual(words(error), "This computer needs a newer orch to send it.") }
    }

    // MARK: links over the chat (ORCH-5926)

    @MainActor
    func testWebAddressesOpenInTheAppOthersInTheSystem() throws {
        for web in ["https://example.com/a?b=c#d", "http://100.64.0.7:8080/report.html"] { XCTAssertTrue(InAppLink.opensInApp(URL(string: web)!), web) }
        for other in ["tel:123", "mailto:a@example.com", "orch-artifact://a1", "https:"] { XCTAssertFalse(InAppLink.opensInApp(URL(string: other)!), other) }
        let page = InAppLink.page(URL(string: "https://example.com/a")!)
        XCTAssertEqual(page.dismissButtonStyle, .done)
        XCTAssertEqual(page.modalPresentationStyle, .pageSheet)
        XCTAssertEqual(page.overrideUserInterfaceStyle, .dark, "the site name is light on the dark bar (ORCH-6277)")
    }

    func testAnAppOrAnyWebsiteOpensAsAPageASharedPageInTheViewer() {
        let key = "AAECAwQFBgcICQoLDA0ODxAREhMUFRYXGBkaGxwdHh8"
        func item(_ kind: ArtifactItem.Kind, _ url: String) -> ArtifactItem { ArtifactItem(id: "x", title: "x", kind: kind, url: URL(string: url)) }
        XCTAssertNotNil(item(.link, "https://example.com/a").webPage)
        XCTAssertNotNil(item(.html, "https://example.com/app").webPage)
        XCTAssertNil(item(.html, "https://pub.example/f/AbCdEf12#k=\(key)").webPage)
        XCTAssertNil(item(.html, "https://pub.example/f/AbCdEf12").webPage, "a shared file without its key says so in the viewer")
        XCTAssertNil(item(.link, "tel:123").webPage)
    }
}
