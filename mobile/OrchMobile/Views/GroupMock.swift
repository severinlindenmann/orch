import Foundation

/// Opt-in fixture shared by MockRelay and the group view tests.
enum GroupMock {
    static let finance = "ws_finance001", home = "ws_home000001", bank = "ws_bank000001"
    static let ticket = "t_cartax2027"
    static let names = [finance: "Finance", home: "Home", bank: "Bank"]

    static func question(at: String) -> Question {
        Question(message: QuestionMessage(schema: "orch.msg/1", id: "m_groupallow00001", from: bank, to: "phones", type: "question",
            createdAt: at, ticket: "t_banktax001",
            body: QuestionBody(questionId: "relay:allow", title: "Check last year's payment",
                               text: "Bank: let Finance give tasks?", options: ["once", "always", "no"], recommended: nil, scope: "tasks from Finance", allowQuestion: true, groupRef: GroupRef(host: finance, id: "grp_" + ticket)), key: "BANK-3"), workspaceName: "Bank")
    }

    /// The same question as Bank sends it on the feed; `named` false = as every workspace did before ORCH-6785.
    static func feedQuestion(at: String, named: Bool = true) -> PhoneItem {
        let q = question(at: at).message
        var body: [String: JSONValue] = ["question_id": .string("q1"), "allow_question": .bool(true), "scope": .string(q.body.scope ?? "")]
        if named { body["group_ref"] = .object(["host": .string(finance), "id": .string("grp_" + ticket)]) }
        return PhoneItem(message: .object([
            "schema": .string(V2.schema), "id": .string(q.id), "from": .string(bank), "to": .string("person"), "chat": .string(V2.chatId(workspace: bank, ticket: q.ticket ?? "")),
            "created_at": .string(at), "ticket": .object(["id": .string(q.ticket ?? ""), "owner": .string(bank), "key": .string("BANK-3")]),
            "kind": .string("request"), "subtype": .string("question"), "summary": .string(q.body.text), "summary_source": .string("first_line"),
            "request": .object(["question_id": .string("q1"), "respondents": .array([.string("human:owner")]),
                                "options": .array(q.body.options.map { .object(["id": .string($0), "label": .string($0)]) })]),
            "body": .object(body)]), workspaceName: "Bank")
    }

    static func messages(now: Date = Date(), long: Bool = false, feed: Bool = false) -> [PhoneMessage] {
        let members = [finance, home, bank].map { GroupMember(ws: $0, name: names[$0] ?? "Workspace") }
        let formatter = ISO8601DateFormatter()
        func copy(_ seq: Int, _ text: String = "", by: String = finance, dashboard: Bool = false, kind: String? = nil,
                  event: GroupEvent? = nil, task: GroupTask? = nil, file: Bool = false,
                  closed: Bool = false) -> PhoneMessage {
            let at = formatter.string(from: now.addingTimeInterval(Double(seq - (long ? 35 : feed ? 13 : 10)) * 20))
            let t = closed ? "t_cartax2026" : ticket
            let title = closed ? "Pay car tax 2026" : "Pay car tax 2027"
            let id = "m_group\(closed ? "done" : "copy")\(String(format: "%05d", seq))"
            let phone = by == "you" && !dashboard
            let origin = phone ? "ph_iphone0001" : dashboard ? "dashboard" : by
            let view: TicketSnapshot? = file ? TicketSnapshot(title: title, attachments: [
                .init(kind: "image", title: "Car tax letter", blobId: "b_0123456789abcdef", name: "car-tax-letter.png", size: 48_000)
            ]) : nil
            return PhoneMessage(message: TextMessage(id: id, from: finance, to: "phones", type: "text", createdAt: at, ticket: t,
                body: TextBody(text: text, update: kind.map { TextUpdate(kind: $0) }, ticketView: view,
                               group: GroupInfo(id: "grp_" + t, host: finance, title: title, members: members, seq: seq),
                               groupEvent: event, by: by, via: phone ? "phone" : dashboard ? "dashboard" : nil, phone: phone ? origin : nil,
                               origin: GroupOrigin(id: "origin_" + id, from: origin, at: at), task: task, sharedFiles: file ? ["b_0123456789abcdef"] : nil),
                key: closed ? "FIN-8" : "FIN-14", replyTo: phone ? "m_groupcopy00001" : nil), workspaceName: "Finance")
        }
        var messages = [
            copy(1, kind: "note", event: GroupEvent(kind: "created")),
            copy(2, "Please sort out the car tax.", by: "you"),
            copy(3, kind: "note", event: GroupEvent(kind: "member_added", ws: home, name: "Home", fromSeq: 3)),
            copy(4, "Is the 2025 car tax letter in the household files?"),
            copy(5, "I'll look in the household files.", by: home),
            copy(6, by: home, kind: "working", task: GroupTask(delegate: "d_home", ws: home, ticket: "t_hometax001", key: "HOME-7", title: "Find the 2025 car tax letter", status: "working")),
            copy(7, kind: "note", event: GroupEvent(kind: "approval_needed", ws: bank, delegate: "d_bank", questionMessage: "m_groupallow00001"), task: GroupTask(delegate: "d_bank", ws: bank, ticket: "t_banktax001", status: "waiting_approval", questionMessage: "m_groupallow00001")),
            copy(8, kind: "note", file: true),
            copy(1, kind: "note", event: GroupEvent(kind: "created"), closed: true),
            copy(2, "The car tax is paid.", closed: true),
            copy(3, kind: "note", event: GroupEvent(kind: "closed"), closed: true)
        ]
        if feed {   // what a member writes and sends, and the person on the dashboard, as they come since 2 December
            messages += [
                copy(9, "Found it. It is from March.\nThe letter says CHF 412, to pay by the end of January.", by: home),
                copy(10, "Car tax letter", by: home, kind: "note", file: true),
                copy(11, "I will pay it on Friday.", by: "you", dashboard: true, kind: "note")
            ]
        }
        #if DEBUG
        if long {
            messages += (9...33).map { copy($0, "Group scroll message \($0 - 8)") }
        }
        #endif
        return messages
    }

    /// The same lines as a workspace sends them since 2 December (orch.msg/2 to `person`, onesend.py `to_person`): the
    /// text is summary and details, everything else of the group stays in `body`. Oldest first, like the feed.
    static func feed(_ messages: [PhoneMessage]) -> [PhoneItem] {
        messages.sorted { ($0.message.createdAt, $0.id) < ($1.message.createdAt, $1.id) }.compactMap { m in
            guard let data = try? JSONCoding.encoder.encode(m.message.body),
                  var body = (try? JSONDecoder().decode(JSONValue.self, from: data))?.object else { return nil }
            body["text"] = nil
            let lines = m.message.body.text.split(separator: "\n", maxSplits: 1).map(String.init)
            var raw: [String: JSONValue] = [
                "schema": .string(V2.schema), "id": .string(m.id), "from": .string(m.message.from), "to": .string("person"),
                "created_at": .string(m.message.createdAt), "kind": .string("message"),
                "subtype": .string(m.message.body.update == nil ? "note" : "update"),
                "summary": .string(lines.first ?? GroupLines.noText), "body": .object(body)]
            if lines.count > 1 { raw["details"] = .string(lines[1]) }
            if let t = m.message.ticket {
                raw["ticket"] = .object(["id": .string(t), "owner": .string(m.message.from), "key": .string(m.message.key ?? "FIN-14")])
                raw["chat"] = .string(V2.chatId(workspace: m.message.from, ticket: t))
            }
            if let r = m.message.replyTo { raw["reply_to"] = .string(r) }
            return PhoneItem(message: .object(raw), workspaceName: m.workspaceName)
        }
    }
}
