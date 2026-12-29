import XCTest
@testable import OrchMobile

/// The Inbox tab (ORCH-4005, contracts/vectors/inbox-phone-v1.json): the drop cards' words, the one main button that
/// names the ticket, the strip, the requests the phone sends and the pending actions shown over the view.
final class InboxPhoneTests: XCTestCase {
    private func vector() throws -> [String: Any] {
        let root = URL(fileURLWithPath: #filePath).deletingLastPathComponent().deletingLastPathComponent().deletingLastPathComponent()
        let data = try Data(contentsOf: root.appendingPathComponent("contracts/vectors/inbox-phone-v1.json"))
        return try XCTUnwrap(JSONSerialization.jsonObject(with: data) as? [String: Any])
    }

    private func view(_ json: Any) throws -> InboxSnapshot {
        try JSONCoding.decoder.decode(InboxSnapshot.self, from: JSONSerialization.data(withJSONObject: json))
    }

    private func fullView() throws -> InboxSnapshot {
        let e = try XCTUnwrap((vector()["phone"] as? [[String: Any]])?.first)
        return try view(XCTUnwrap(e["view"]))
    }

    func testEveryPhoneVector() throws {
        let entries = try XCTUnwrap(vector()["phone"] as? [[String: Any]])
        XCTAssertFalse(entries.isEmpty)
        for e in entries {
            let name = e["name"] as? String ?? "?"
            let v = try view(XCTUnwrap(e["view"]))
            XCTAssertEqual(InboxRules.strip(v), e["strip"] as? String, name)
            let groups = try XCTUnwrap(e["groups"] as? [[String: Any]])
            XCTAssertEqual(v.groups.map(\.batch), groups.compactMap { $0["batch"] as? String }, name)
            for (g, want) in zip(v.groups, groups) {
                let waiting = g.items.filter(\.waiting)
                XCTAssertEqual(InboxRules.title(g.items), want["title"] as? String, "\(name) \(g.batch)")
                XCTAssertEqual(InboxRules.from(g), want["from"] as? String, "\(name) \(g.batch)")
                XCTAssertEqual(InboxRules.main(g), want["main"] as? String, "\(name) \(g.batch)")
                XCTAssertEqual(InboxRules.sure(g.proposal), want["sure"] as? String, "\(name) \(g.batch)")
                XCTAssertEqual(waiting.count, want["waiting"] as? Int, "\(name) \(g.batch)")
            }
        }
    }

    func testEveryValidMessageDecodesAsQuietInbox() throws {
        let valid = try XCTUnwrap(vector()["valid"] as? [[String: Any]])
        for e in valid {
            let m = try JSONCoding.decoder.decode(TextMessage.self, from: JSONSerialization.data(withJSONObject: XCTUnwrap(e["message"])))
            XCTAssertTrue(m.body.isInbox, e["name"] as? String ?? "?")
            XCTAssertTrue(m.body.isSilentResult, e["name"] as? String ?? "?")
            XCTAssertTrue(m.body.inbox != nil || m.body.inboxView != nil)
        }
    }

    func testMainButtonCountsTheSelection() throws {
        var g = try XCTUnwrap(fullView().groups.first)
        g.items.append(.init(id: "m_ib00000000000011", kind: "picture", where: "waiting"))
        g.items.append(.init(id: "m_ib00000000000012", kind: "picture", where: "waiting"))
        XCTAssertEqual(InboxRules.main(g), "Put all 4 on ORCH-412 Kitchen offer Meier")
        XCTAssertEqual(InboxRules.selectedWords(3, of: 4), "3 of 4 selected")
        XCTAssertEqual(InboxRules.barWords(count: 3, target: g.proposal?.ticket), "Put 3 on ORCH-412")
    }

    /// ORCH-6362: with items picked only the bar has buttons, and it names the ticket.
    func testTheBarNamesTheTicketAndKeepsTheRightGreenButton() throws {
        var g = try XCTUnwrap(fullView().groups.first)
        let ticket = try XCTUnwrap(g.proposal?.ticket)
        XCTAssertEqual(InboxRules.pickedWords(2, for: ticket), "2 picked, for ORCH-412 Kitchen offer Meier")
        XCTAssertEqual(InboxRules.barMain(g), .put(ticket))
        g.proposal?.ticket = nil
        XCTAssertEqual(InboxRules.barMain(g), .new, "orch proposes a new ticket")
        g.proposal = nil
        XCTAssertEqual(InboxRules.barMain(g), .choose)
        XCTAssertEqual(InboxRules.pickedWords(1, for: nil), "1 picked")
    }

    func testOpenedItemShowsTimePlaceAndCamera() throws {
        let it = try XCTUnwrap(fullView().groups.first?.items.first)
        XCTAssertEqual(InboxRules.details(it.meta), ["Taken 17 Dec 2026 13:40", "Zürich", "iPhone 17"])
        XCTAssertEqual(InboxRules.name(it), "IMG_4101")
    }

    func testASecretItemShowsNoNameOrWords() throws {
        let it = try XCTUnwrap(fullView().groups[1].items.last)
        XCTAssertEqual(InboxRules.name(it), "A file with a password or key")
        XCTAssertNil(it.words)
        XCTAssertNil(it.thumb)
    }

    func testPendingPutShowsAtOnceAndGoesWhenTheWorkspaceAnswers() throws {
        let v = try fullView()
        let t = InboxSnapshot.TicketRef(id: "t_kitch412", key: "ORCH-412", title: "Kitchen offer Meier")
        var p = InboxPending(workspace: "ws_pilatus001", action: InboxAction(do: .put, items: ["m_ib00000000000001"], ticket: t.id), words: "Put on ORCH-412", target: t)
        let shown = InboxRules.overlay(v, [p])
        XCTAssertEqual(shown.waiting, v.waiting - 1)
        XCTAssertEqual(shown.groups.first?.items.first?.ticket?.key, "ORCH-412")
        // the view names it in done: the overlay steps back, the view is the truth
        p.clientId = "3f2b8c1e-4a5d-4e6f-8a9b-0c1d2e3f4a61"
        XCTAssertEqual(InboxRules.overlay(v, [p]).waiting, v.waiting)
        XCTAssertEqual(InboxRules.answer(v, clientId: p.clientId)?.ticket?.key, "ORCH-412")
        // a failed send is not shown as done
        var failed = InboxPending(workspace: "ws_pilatus001", action: InboxAction(do: .delete, items: ["m_ib00000000000003"]), words: "Deleted")
        failed.phase = .failed
        XCTAssertEqual(InboxRules.overlay(v, [failed]).waiting, v.waiting)
        failed.phase = .chosen
        XCTAssertEqual(InboxRules.overlay(v, [failed]).waiting, v.waiting - 1)
        failed.phase = .refused
        XCTAssertEqual(InboxRules.overlay(v, [failed]).waiting, v.waiting)   // a no puts it back at once
        failed.phase = .sending
        XCTAssertFalse(failed.canUndo)   // never Undo while it is on its way
        failed.phase = .sent
        XCTAssertTrue(failed.canUndo)
    }

    func testNewestViewWins() throws {
        let v = try fullView()
        var older = v; older.rev = v.rev - 1
        var later = v; later.at = "2026-12-17T14:05:00Z"; later.rev = 1   // a workspace restarted its count
        XCTAssertTrue(InboxRules.newer(v, than: older))
        XCTAssertFalse(InboxRules.newer(older, than: v))
        XCTAssertTrue(InboxRules.newer(later, than: v))
        XCTAssertTrue(InboxRules.newer(v, than: nil))
    }

    func testActionsTheRelayWouldRefuseAreNotValid() {
        let id = "m_ib00000000000001"
        XCTAssertTrue(InboxAction(do: .put, items: [id], ticket: "t_kitch412").isValid)
        XCTAssertFalse(InboxAction(do: .put, items: [id]).isValid)                              // put names a ticket
        XCTAssertFalse(InboxAction(do: .delete, items: [id], ticket: "t_kitch412").isValid)     // only put does
        XCTAssertFalse(InboxAction(do: .back, items: []).isValid)
        XCTAssertFalse(InboxAction(do: .back, items: [id, id]).isValid)
        XCTAssertFalse(InboxAction(do: .new, items: [id], title: "two\nlines").isValid)
        XCTAssertTrue(InboxAction(do: .new, items: [id], title: "Kitchen offer Meier").isValid)
        XCTAssertTrue(InboxAction(do: .load).isValid)
        XCTAssertFalse(InboxAction(do: .load, items: [id]).isValid)
        XCTAssertFalse(InboxAction(do: .back, items: (0..<41).map { String(format: "m_ib%014d", $0) }).isValid)
    }

    func testInboxRequestIsGeneralWithNothingElse() throws {
        var r = SendRequest(to: "ws_pilatus001", clientId: "3f2b8c1e-4a5d-4e6f-8a9b-0c1d2e3f4a5b", general: true)
        r.inbox = InboxAction(do: .put, items: ["m_ib00000000000001"], ticket: "t_kitch412")
        XCTAssertNoThrow(try r.validate())
        let json = try XCTUnwrap(JSONSerialization.jsonObject(with: JSONCoding.encoder.encode(r)) as? [String: Any])
        XCTAssertEqual((json["inbox"] as? [String: Any])?["do"] as? String, "put")
        var withText = r; withText.text = "hello"
        XCTAssertThrowsError(try withText.validate())
        var notGeneral = r; notGeneral.general = nil
        XCTAssertThrowsError(try notGeneral.validate())
        var bad = r; bad.inbox = InboxAction(do: .put, items: ["m_ib00000000000001"])
        XCTAssertThrowsError(try bad.validate())
    }

    func testABatchIsNamedLikeTheWorkspaceNamesIt() {
        // workspace inbox_drop.from_phone: "b_" + sha256(message id)[:16]
        XCTAssertEqual(InboxRules.batch(ofMessage: "m_dr00000000000001").count, 18)
        XCTAssertTrue(InboxRules.batch(ofMessage: "m_dr00000000000001").hasPrefix("b_"))
    }

    @MainActor
    func testDemoInboxPutOnTheProposedTicketWithUndo() async throws {
        let mock = MockRelay()
        await mock.dropIntoInbox(files: ["Kitchen.heic"], text: nil, workspace: MockRelay.pilatus)
        let list = try await mock.messages(after: nil, limit: nil)
        let note = try XCTUnwrap(list.items.last { $0.message.body.inboxView != nil })
        let v = try XCTUnwrap(note.message.body.inboxView)
        XCTAssertEqual(v.groups.first?.mine, true)
        let g = try XCTUnwrap(v.groups.first { $0.proposal?.ticket != nil })
        var r = SendRequest(to: MockRelay.pilatus, clientId: UUID().uuidString.lowercased(), general: true)
        r.inbox = InboxAction(do: .put, items: g.items.filter(\.waiting).map(\.id), ticket: g.proposal?.ticket?.id)
        _ = try await mock.send(r)
        let later = try await mock.messages(after: nil, limit: nil)
        let after = try XCTUnwrap(later.items.last { $0.message.body.inboxView != nil }?.message.body.inboxView)
        XCTAssertEqual(InboxRules.answer(after, clientId: r.clientId)?.ok, true)
        XCTAssertTrue(after.groups.first { $0.batch == g.batch }?.items.allSatisfy { !$0.waiting } ?? false)
    }
}
