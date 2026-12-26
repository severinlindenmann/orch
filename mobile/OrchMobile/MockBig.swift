#if DEBUG
import Foundation

/// A phone after months of use (`-mockBig YES`, ORCH-6217): 6 workspaces, 300 open tickets, 5,000 messages (400 of them
/// in one chat), 8 questions and one computer that is off. The walk through the app and its times
/// (PhoneWalkUITests, WalkTimesTests) run on it; opt-in, so every other count of the demo stays as it is.
enum MockBig {
    static let ticketsPerWorkspace = 50, messageCount = 5_000
    /// How many messages the long chat has (a time test asks for fewer to compare, ORCH-6289).
    static var longChatCount: Int { let n = UserDefaults.standard.integer(forKey: "mockBigLong"); return n > 0 ? n : 400 }
    static let off = "ws_home000001"
    static let names: [(id: String, name: String, prefix: String)] = [
        (MockRelay.pilatus, "Pilatus Workspace", "PIL"), (MockRelay.reports, "Reports", "RGS"), ("ws_sales00001", "Sales", "SAL"),
        ("ws_bank000001", "Bank", "BNK"), ("ws_studio0001", "Studio", "STU"), (off, "Home", "HOM"),
    ]
    /// The chat with 400 messages, the ticket with every kind of file and link, and one of two months ago.
    static let longChat = ticket(0, 0), filesTicket = ticket(0, 1), oldTicket = ticket(2, 48)
    static let oldTitle = title(2, 48)

    static func ticket(_ w: Int, _ n: Int) -> String { String(format: "t_big%d%03d", w, n) }
    static func key(_ w: Int, _ n: Int) -> String { "\(names[w].prefix)-\(100 + n)" }
    static func title(_ w: Int, _ n: Int) -> String {
        let what = ["Car tax letter", "Spring fair offer", "Price list for dealers", "Photos for the start page", "Monthly numbers", "Invoice to the printer",
                    "Reply to the customer in Bern", "New opening hours", "Slides for the board", "Order for the team lunch"][n % 10]
        let part = ["first draft", "check the amounts", "ask for a second offer", "translate into French", "send to everybody who asked last year"][n / 10]
        return "\(what): \(part)"
    }
    private static func iso(_ minutesAgo: Int, _ now: Date) -> String { V2.now(now.addingTimeInterval(Double(-minutesAgo) * 60)) }
    /// Ticket 0 is minutes old, ticket 49 about two months.
    private static func age(_ w: Int, _ n: Int) -> Int { 3 + w + n * n * 36 }

    static func text(_ n: Int) -> String {
        switch n % 5 {
        case 0: "The amounts are in, number \(n) of the list was wrong and is right now."
        case 1: "Done with part \(n):\n\n- **three offers** compared\n- the cheapest is 4% under last year\n- see https://example.com/offers/\(n)\n\nNext: the letter."
        case 2: "Yes, please."
        case 3: "I looked at \(key(0, n % 50)) for this. It has the same address, so I took it from there."
        default: "Can you make it a bit shorter and leave out the part about delivery? The customer knows that already."
        }
    }

    static func updates(now: Date = Date()) -> [TicketUpdate] {
        names.indices.flatMap { w in (0..<ticketsPerWorkspace).map { n in
            let done = n % 5
            var view = TicketSnapshot(title: title(w, n), status: n % 7 == 3 ? "review" : "open", summary: "The offer is compared, the letter is next.",
                                      checklist: ["Read what is there", "Compare the offers", "Write the letter", "Check the amounts", "Send it"]
                                          .enumerated().map { .init(text: $1, done: $0 < done) },
                                      running: n % 9 == 0, started: true)
            if w == 0, n == 1 {
                view.attachments = [
                    .init(kind: "image", title: "Chart of the offers", blobId: "b_chart", name: "offers.png", size: 4_000, at: iso(20, now)),
                    .init(kind: "link", title: "Offer page", url: "https://example.com/offer", at: iso(21, now)),
                    .init(kind: "pr", title: "PR 6798", url: "https://github.com/example/shop/pull/6798", at: iso(22, now)),
                ]
                view.away = [("offer-spring-fair.pdf", 48_000), ("walk-through.wav", 16_044), ("notes.txt", 52), ("stand.png", 9_000)]
                    .map { .init(name: $0.0, size: $0.1, at: iso(25, now), why: "local") }
                view.filesTotal = 5
            }
            return TicketUpdate(id: String(format: "m_bigupd%d%06d", w, n), workspace: names[w].id, workspaceName: names[w].name, ticket: ticket(w, n),
                                kind: n % 9 == 0 ? "working" : "result", title: title(w, n), text: "The offer is compared.", replyTo: nil,
                                at: iso(age(w, n), now), key: key(w, n), ticketView: view)
        } }
    }

    static func messages(now: Date = Date()) -> [PhoneMessage] {
        let longCount = longChatCount
        return (0..<messageCount).map { i in
            let long = i < longCount
            let w = long ? 0 : i % names.count, n = long ? 0 : (i / names.count) % ticketsPerWorkspace
            let turn = i + i / 300, mine = turn % 5 == 2 || turn % 5 == 4, ws = names[w]
            let at = iso(long ? 4 + i * 3 : age(w, n) + 1 + (i / 300) * 7, now)
            let words = i == 606   // the newest one of the files ticket
                ? "The stand is in offer-spring-fair.pdf, the change is in PR 6798 and \(key(0, 5)) has the prices." : text(turn)
            let client = mine ? "big-\(i)" : nil
            return PhoneMessage(message: TextMessage(id: String(format: "m_big%012d", i), from: mine ? "ph_iphone0001" : ws.id, to: mine ? ws.id : "phones",
                                                     type: "text", createdAt: at, ticket: n == 49 ? nil : ticket(w, n),   // the last ones are General
                                                     body: TextBody(text: words, clientId: client, by: mine ? nil : "Helper"), key: n == 49 ? nil : key(w, n)),
                                workspaceName: ws.name, deliveredAt: mine ? at : nil, clientId: client)
        }
    }

    static func questions(now: Date = Date()) -> [Question] {
        let asks: [(Int, Int, String, [String])] = [
            (0, 0, "Which of the two offers do we take? The first is cheaper, the second is here on Friday.", ["The cheaper one", "The one on Friday"]),
            (1, 2, "Send the price list to all 240 dealers today?", ["Yes", "No"]),
            (2, 1, "The hall wants a deposit of 400 francs. Pay it now?", ["Pay now", "Ask for an invoice"]),
            (3, 4, "Two payments have no receipt. Leave them out of the monthly numbers?", ["Leave them out", "Keep them"]),
            (4, 3, "Which picture goes on the start page?", ["The bridge", "The team"]),
            (4, 7, "Do the new opening hours start in January or in February?", ["January", "February"]),
            (2, 6, "The customer in Bern asks for 10% off. What do I answer?", ["Offer 5%", "Say no kindly"]),
            (0, 8, "How many slides may the board get?", ["Ten", "Twenty"]),
        ]
        return asks.enumerated().map { i, q in
            Question(message: QuestionMessage(schema: "orch.msg/1", id: String(format: "m_bigask%09d", i), from: names[q.0].id, to: "phones", type: "question",
                                              createdAt: iso(age(q.0, q.1) - 1, now), ticket: ticket(q.0, q.1),   // asked after the ticket's last news, else it is over
                                              body: QuestionBody(questionId: "q1", title: title(q.0, q.1), text: q.2, options: q.3, recommended: q.3[0]),
                                              key: key(q.0, q.1)), workspaceName: names[q.0].name)
        }
    }

    static func workspaces(open: (String) -> Int, now: Date = Date()) -> [Workspace] {
        names.map { w in
            Workspace(id: w.id, name: w.name, description: "", tags: [], online: w.id != off, lastSeen: iso(w.id == off ? 190 : 0, now), openQuestions: open(w.id))
        }
    }
}
#endif
