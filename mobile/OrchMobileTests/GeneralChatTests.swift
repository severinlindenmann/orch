import XCTest
@testable import OrchMobile

/// A relay that lists its messages 100 at a time. Its page is made on the URL loading thread, so no closure of the
/// main-actor test runs there.
private final class PagedRelay: @unchecked Sendable {
    private struct Page: Encodable { let items: [PhoneMessage]; let next: String? }
    var all: [PhoneMessage] = [], asked = 0
    func page(_ r: URLRequest) -> Data {
        asked += 1
        var after = 0
        for q in URLComponents(url: r.url!, resolvingAgainstBaseURL: false)?.queryItems ?? [] where q.name == "after" {
            if let v = q.value, v.hasPrefix("c") { after = Int(v.dropFirst()) ?? 0 }
        }
        let end = min(after + 100, all.count)
        return try! JSONCoding.encoder.encode(Page(items: Array(all[after..<end]), next: end < all.count ? "c\(end)" : nil))
    }
}

/// General chat (ORCH-6216): only its old messages are archived, nothing that still matters; it opens with its newest
/// messages and grows upwards; the state under a text is true; what the phone keeps has no hole.
@MainActor
final class GeneralChatTests: XCTestCase {
    private let ws = "ws_a", me = "ph_1", chat = "g:ws_a"
    private let now = SharedISO.iso.date(from: "2026-11-20T12:00:00Z")!

    private func item(_ id: String, _ at: String, _ side: ConvItem.Side = .them, receipt: Receipt? = nil) -> ConvItem {
        var i = ConvItem(id: id, at: at, side: side, text: id); i.receipt = receipt ?? (side == .me ? .delivered : nil); return i
    }
    private func text(_ id: String, from: String, at: String, ticket: String? = nil, body: TextBody, replyTo: String? = nil, delivered: String? = nil) -> PhoneMessage {
        PhoneMessage(message: TextMessage(id: id, from: from, to: from == me ? ws : me, type: "text", createdAt: at, ticket: ticket, body: body, replyTo: replyTo),
                     workspaceName: "A", deliveredAt: delivered)
    }
    private func shown(_ w: GeneralWindow, _ items: [ConvItem], days: Int = 3, today: String = "2026-11-20", now: Date? = nil,
                       open: Set<String> = [], read: String = "2026-12-01T00:00:00Z") -> GeneralWindow.Slice {
        w.slice(items, chat: chat, days: days, today: today, now: now ?? self.now, openQuestions: open, read: ReadState(seen: [chat: read]))
    }

    // MARK: the archive

    func testExactlyThreeDaysIsArchivedAndASecondLessIsNot() {
        let items = [item("old", "2026-11-17T11:59:59Z"), item("exactly", "2026-11-17T12:00:00Z"), item("younger", "2026-11-17T12:00:01Z"), item("new", "2026-11-20T11:00:00Z")]
        let s = shown(GeneralWindow(), items)
        XCTAssertEqual(s.items.map(\.id), ["younger", "new"]); XCTAssertEqual(s.archived, 2)
        XCTAssertEqual(shown(GeneralWindow(), items, days: 7).items.count, 4)
        XCTAssertEqual(shown(GeneralWindow(), items, days: 0).archived, 0, "off: everything stays in the chat")
        for days in ArchiveStore.dayChoices {
            let at = SharedISO.iso.string(from: now.addingTimeInterval(-Double(days) * 86_400))
            XCTAssertTrue(GeneralArchive.isOld(at, GeneralArchive.cutoff(days: days, now: now)!), "\(days) days")
        }
        XCTAssertTrue(GeneralArchive.isOld("2026-11-17T12:00:00.400Z", GeneralArchive.cutoff(days: 3, now: now)!), "parts of a second do not matter")
    }

    /// Winter time began on 25 Oct 2026 in Zurich: three days stay 72 hours. And a phone whose clock was wrong for a
    /// while loses nothing, because nothing about the archive is stored.
    func testClockChanges() {
        let after = SharedISO.iso.date(from: "2026-10-26T11:00:00Z")!   // 12:00 in Zurich, three days before it was 13:00
        XCTAssertEqual(GeneralArchive.cutoff(days: 3, now: after), "2026-10-23T11:00:00Z")
        let items = [item("a", "2026-11-19T12:00:00Z"), item("b", "2026-11-20T11:00:00Z")], w = GeneralWindow()
        XCTAssertEqual(shown(w, items, today: "2027-11-20", now: now.addingTimeInterval(365 * 86_400)).items, [], "a clock a year ahead")
        XCTAssertEqual(shown(w, items).items.map(\.id), ["a", "b"], "set right again: all there")
        XCTAssertEqual(shown(w, items, today: "2025-11-20", now: now.addingTimeInterval(-365 * 86_400)).items.map(\.id), ["a", "b"], "a clock behind archives nothing")
    }

    func testOpenQuestionsUnsentAndUnreadAreNeverArchived() {
        let old = "2026-11-01T10:00:00Z"
        var question = item("q_open", old), answered = item("q_done", old)
        question.kind = .question; answered.kind = .question
        let items = [question, answered, item("queued", old, .me, receipt: .queued), item("failed", old, .me, receipt: .failed("no")),
                     item("sent", old, .me, receipt: .sent), item("delivered", old, .me), item("read", old, .me, receipt: .read),
                     item("seen", old), item("unseen", "2026-11-02T10:00:00Z"), item("new", "2026-11-20T10:00:00Z")]
        let s = shown(GeneralWindow(), items, open: ["q_open"], read: "2026-11-01T12:00:00Z")
        XCTAssertEqual(s.items.map(\.id), ["q_open", "queued", "failed", "sent", "unseen", "new"])
        XCTAssertEqual(s.archived, 4)
    }

    func testNothingGoesAwayWhileThePersonReads() {
        let old = "2026-11-02T10:00:00Z", w = GeneralWindow()
        var question = item("q", old); question.kind = .question
        let items = [question, item("unseen", old), item("edge", "2026-11-17T12:00:30Z")]
        XCTAssertEqual(shown(w, items, open: ["q"], read: "").items.count, 3)
        // opening marks it read, the question is answered, a minute passes: all stay until the chat is opened again
        let later = now.addingTimeInterval(60)
        XCTAssertEqual(shown(w, items, now: later).items.count, 3)
        XCTAssertEqual(shown(GeneralWindow(), items, now: later).items.count, 0, "the next time they are archived")
    }

    func testGeneralItselfIsNeverArchived() {
        var a = ArchiveStore(); a.autoDays = 3
        a.archive(chat, lastAt: "2026-11-01T10:00:00Z")   // what an older app stored
        XCTAssertFalse(a.isArchived(key: chat, status: nil, lastAt: "2026-11-01T10:00:00Z", muted: true, now: now))
        XCTAssertFalse(ArchiveStore.canDelete(nil))
    }

    func testOlderMessagesListsTheArchiveAndASearchReadsAllDays() {
        let days = ChatDay.split([item("a", "2026-11-10T10:00:00Z"), item("b", "2026-11-19T10:00:00Z")], today: "2026-11-20").past
        let cutoff = GeneralArchive.cutoff(days: 3, now: now)
        XCTAssertEqual(ChatHistoryView.listed(days, cutoff: cutoff, searching: false).map(\.day), ["2026-11-10"])
        XCTAssertEqual(ChatHistoryView.listed(days, cutoff: cutoff, searching: true).count, 2)
        XCTAssertEqual(ChatHistoryView.listed(days, cutoff: nil, searching: false).count, 2)
    }

    func testTheMessagesOfOneDay() {
        var stamped = item("stamped", "2026-11-20T10:00:00Z"); stamped.day = "2026-11-09"
        let items = (0..<96).map { item("m\($0)", SharedISO.iso.string(from: now.addingTimeInterval(Double($0 - 95) * 3600))) } + [stamped]
        for day in Set(items.map { ChatDay.key(of: $0) }) {
            XCTAssertEqual(ChatDay.items(items, on: day), items.filter { ChatDay.key(of: $0) == day }, day)
        }
    }

    // MARK: opening and scrolling back

    func testOpensWithTheNewestAndGrowsUpwards() {
        var items = (0..<5_000).map { item("m\($0)", SharedISO.iso.string(from: now.addingTimeInterval(Double($0 - 5_000) * 60))) }
        let w = GeneralWindow()
        var s = shown(w, items, days: 0)
        XCTAssertEqual(s.items.count, GeneralWindow.opening); XCTAssertEqual(s.items.last?.id, "m4999"); XCTAssertTrue(s.more)
        items.append(item("new", "2026-11-20T12:00:00Z"))
        s = shown(w, items, days: 0)
        XCTAssertEqual(s.items.first?.id, "m4976", "a new message moves nothing at the top")
        XCTAssertEqual(w.grow(), "m4976", "the row that keeps the place")
        XCTAssertEqual(shown(w, items, days: 0).items.first?.id, "m4916")
        XCTAssertTrue(w.reach("m100")); XCTAssertEqual(shown(w, items, days: 0).items.first?.id, "m100", "a question far up can be shown")
        XCTAssertFalse(w.reach("nothing"))
        while w.grow() != nil {}
        s = shown(w, items, days: 0)
        XCTAssertFalse(s.more); XCTAssertEqual(s.items.count, 5_001)
    }

    func testTheRelayIsAskedOnlyForWhatTheChatShows() {
        func loads(_ archived: Int, more: Bool = false, hole: Bool = false, failed: Bool = false) -> Bool {
            ConversationRules.generalLoadsOlder(hasOlder: true, failed: failed, moreHere: more, archived: archived, hole: hole)
        }
        XCTAssertTrue(loads(0)); XCTAssertFalse(loads(3), "the archive starts here"); XCTAssertTrue(loads(3, hole: true))
        XCTAssertFalse(loads(0, more: true)); XCTAssertFalse(loads(0, failed: true))
    }

    // MARK: the state under a text

    func testGotItIsDeliveredAndOnlyAHelperReads() throws {
        var d = ConversationInputs()
        let g = ConversationID.general(workspace: ws)
        d.messages = [text("m1", from: me, at: "2026-11-20T10:00:00Z", body: TextBody(text: "hello", general: true))]
        func state() -> Receipt? { ConversationBuilder.items(g, d).first { $0.id == "m1" }?.receipt }
        XCTAssertEqual(state(), .sent)
        d.messages.append(text("a1", from: ws, at: "2026-11-20T10:00:02Z", body: TextBody(text: "Got it", update: TextUpdate(kind: "ack"), general: true), replyTo: "m1"))
        XCTAssertEqual(state(), .delivered, "the computer has it, no helper read it yet")
        XCTAssertFalse(ConversationRules.generalWorking(ConversationBuilder.items(g, d), now: SharedISO.iso.date(from: "2026-11-20T10:00:05Z")!), "nobody is thinking yet")
        d.messages.append(text("w1", from: ws, at: "2026-11-20T10:00:09Z", body: TextBody(text: "Working on it", update: TextUpdate(kind: "working"), general: true), replyTo: "m1"))
        XCTAssertEqual(state(), .started)
        XCTAssertTrue(ConversationRules.generalWorking(ConversationBuilder.items(g, d), now: SharedISO.iso.date(from: "2026-11-20T10:00:15Z")!))
        d.messages.append(text("r1", from: ws, at: "2026-11-20T10:00:30Z", body: TextBody(text: "Hi!", general: true), replyTo: "m1"))
        XCTAssertEqual(state(), .read)
        // a text sent while the helper answered the first one was not read by that answer
        d.messages.append(text("m2", from: me, at: "2026-11-20T10:00:20Z", body: TextBody(text: "and this?", general: true), delivered: "2026-11-20T10:00:21Z"))
        let items = ConversationRules.markingNewestOwn(ConversationRules.endingGeneralReceipts(ConversationBuilder.items(g, d), now: now))
        XCTAssertEqual(items.first { $0.id == "m2" }?.receipt, .delivered)
        XCTAssertEqual(items.filter(\.receiptWord).map(\.id), ["m2"], "the newest own text says its state in a word")
    }

    /// ORCH-6737: a text the workspace did not accept was not read by anybody, and a new ticket it refused stands in
    /// General next to the reason, never as "Starting topic…".
    func testATextTheWorkspaceDidNotAcceptIsNotReadAndStartsNothing() {
        let g = ConversationID.general(workspace: ws), why = "The workspace did not accept it: Pixel is not tied to a person yet."
        var d = ConversationInputs()
        d.messages = [text("m1", from: me, at: "2026-11-20T10:00:00Z", body: TextBody(text: "hello", general: true), delivered: "2026-11-20T10:00:01Z"),
                      text("n1", from: me, at: "2026-11-20T10:01:00Z", body: TextBody(text: "Book a room"), delivered: "2026-11-20T10:01:01Z")]
        XCTAssertFalse(ConversationBuilder.items(g, d).contains { $0.id == "n1" }, "a new topic until the workspace answers")
        d.messages.append(text("r1", from: ws, at: "2026-11-20T10:00:02Z", body: TextBody(text: why, general: true), replyTo: "m1"))
        d.messages.append(text("r2", from: ws, at: "2026-11-20T10:01:02Z", body: TextBody(text: why, general: true), replyTo: "n1"))
        let items = ConversationBuilder.items(g, d)
        XCTAssertEqual(items.first { $0.id == "m1" }?.receipt, .delivered)
        XCTAssertTrue(items.contains { $0.id == "n1" }, "next to the reason")
        XCTAssertEqual(items.filter { $0.text == why }.count, 2)
    }

    // MARK: what the phone keeps

    func testGeneralIsKeptHoweverMuchTheTicketsWrote() {
        let tickets = (0..<700).map { text("t\($0)", from: ws, at: SharedISO.iso.string(from: now.addingTimeInterval(-Double($0))), ticket: "t_1", body: TextBody(text: "x")) }
        let general = (0..<900).map { text("g\($0)", from: ws, at: SharedISO.iso.string(from: now.addingTimeInterval(-1_000 - Double($0) * 60)), body: TextBody(text: "x", general: true)) }
        let kept = LocalSnapshot.kept(tickets + general)
        XCTAssertEqual(kept.count, LocalSnapshot.messageLimit + LocalSnapshot.generalLimit)
        XCTAssertEqual(kept.last?.id, "g\(LocalSnapshot.generalLimit - 1)", "its newest ones, without a gap")
        XCTAssertEqual(LocalSnapshot.kept(tickets + general, wholeTo: tickets[9].message.createdAt).count, 10, "nothing below a hole is kept")
        let many = (0..<9).flatMap { w in (0..<600).map { n -> PhoneMessage in
            PhoneMessage(message: TextMessage(id: "w\(w)g\(n)", from: "ws_\(w)", to: me, type: "text", createdAt: SharedISO.iso.string(from: now.addingTimeInterval(-Double(n))), ticket: nil,
                                              body: TextBody(text: "x", general: true)), workspaceName: "W") } }
        XCTAssertLessThanOrEqual(LocalSnapshot.kept(many).count, LocalSnapshot.generalTotal + LocalSnapshot.messageLimit)
    }

    /// Away for 350 messages: one refresh reads on until it meets what the phone had, so no message is missing in the middle.
    func testAfterALongTimeAwayTheHoleIsClosed() async throws {
        let relay = PagedRelay()
        func messages(_ n: Int) -> [PhoneMessage] {
            (0..<n).reversed().map { text("m\($0)", from: ws, at: SharedISO.iso.string(from: now.addingTimeInterval(Double($0) * 60)), body: TextBody(text: "x", general: true)) }
        }
        let dir = FileManager.default.temporaryDirectory.appendingPathComponent("hole-\(UUID().uuidString)"), name = "hole-\(UUID().uuidString)"
        let defaults = UserDefaults(suiteName: name)!
        defaults.set(true, forKey: AppModel.installedMarkerKey); defaults.set(false, forKey: AppModel.signedOnlyKey)
        Keychain.save(Credentials(relay: URL(string: "https://relay.test")!, phoneId: me, token: "orn_hole", phoneName: "T"))
        defer { Keychain.delete(); StubProtocol.handler = nil; try? FileManager.default.removeItem(at: dir); defaults.removePersistentDomain(forName: name) }
        StubProtocol.handler = { r in
            guard r.url?.path == "/v1/phone/messages" else { return (200, Data(#"{"items":[]}"#.utf8)) }
            return (200, relay.page(r))
        }
        let m = AppModel(useMock: false, session: StubProtocol.session(), voiceMode: .scripted, outboxDirectory: dir, speechCache: dir.appendingPathComponent("sp"),
                         systemAudioControls: false, defaults: defaults)
        relay.all = messages(50); await m.reloadMessages()
        XCTAssertEqual(m.messages.count, 50)
        relay.all = messages(400); relay.asked = 0; await m.reloadMessages()
        XCTAssertEqual(m.messages.count, 400, "nothing is missing in between"); XCTAssertNil(m.messagesWholeTo)
        XCTAssertEqual(relay.asked, 4)
        relay.asked = 0; await m.reloadMessages()
        XCTAssertEqual(relay.asked, 1, "a normal look is one page")
        // far longer away: a limited number of pages, and the phone knows the list is whole only down to there
        relay.all = messages(2_000); relay.asked = 0; await m.reloadMessages()
        XCTAssertEqual(relay.asked, 1 + AppModel.gapPages)
        XCTAssertEqual(m.messagesWholeTo, m.messages[599].message.createdAt)
        while m.messagesWholeTo != nil { await m.loadOlderMessages() }
        XCTAssertEqual(m.messages.count, 2_000)
    }
}
