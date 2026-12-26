#if DEBUG
import Foundation

/// ORCH-5929 (measuring only, `-mockBig YES -mockReal YES`): the data a computer sends for a copy of real tickets,
/// every word replaced (`real_shape.json`). Sizes, structure, links and file kinds are the real ones. Three tickets get
/// fixed names for the tests: the newest open one, an old finished one, and one with a file or link of every kind.
enum MockReal {
    struct Row: Decodable {
        var ticket, status, at, title, text: String
        var key: String
        var view: TicketSnapshot
    }
    struct Ask: Decodable { var ticket, key, id, title, text, at, status: String; var options: [String] }
    struct Links: Decodable { var text: String; var urls: [String] }
    struct File: Decodable { var tickets: [Row]; var questions: [Ask]; var links: [Links] }

    static let newTicket = "t_realnew", oldTicket = "t_realold", filesTicket = "t_realfiles"
    static let webLink = "https://example.com/reports/loremipsum/dolorsit-amet?view=full&week=44&sort=amount#totals"
    static let pullLink = "https://github.com/severinlindenmann/orch/pull/6844"
    static var workspace: String { MockRelay.pilatus }

    static let file: File = load()
    static var clip: Data { Bundle.main.url(forResource: "real_clip", withExtension: "mp4").flatMap { try? Data(contentsOf: $0) } ?? Data() }

    private static func load() -> File {
        guard let url = Bundle.main.url(forResource: "real_shape", withExtension: "json"), let data = try? Data(contentsOf: url) else { fatalError("real_shape.json is missing") }
        do {
            var f = try JSONCoding.decoder.decode(File.self, from: data)
            f.tickets.sort { $0.at > $1.at }
            guard let new = f.tickets.firstIndex(where: { $0.status == "active" }), let old = f.tickets.lastIndex(where: { $0.status == "done" }),
                  let richest = f.tickets.indices.filter({ $0 != new && $0 != old && f.tickets[$0].status == "waiting" })
                      .max(by: { f.tickets[$0].view.attachments.count < f.tickets[$1].view.attachments.count }) else { fatalError("the sample has no such tickets") }
            var files = f.tickets[richest]
            files.ticket = filesTicket; files.key = "ORCH-9001"; files.title = "Files of every kind"; files.view.title = files.title
            files.at = V2.now(Date().addingTimeInterval(-600))
            files.view.attachments.insert(.init(kind: "link", title: "Report page", url: webLink, at: files.at), at: 0)
            files.view.attachments.insert(.init(kind: "pr", title: "PR 6844", url: pullLink, at: files.at), at: 0)
            let rows: [(String, Int, String)] = [("clip.mp4", clipSize, "local"), ("clip.webm", 40_000, "unreadable"), ("sound.wav", 16_044, "local"),
                                                 ("offer.pdf", 24_000, "local"), ("notes.txt", 60, "local"), ("run.log", 60, "local"),
                                                 ("stand.png", 9_000, "local")]
            files.view.away = rows.map { TicketSnapshot.AwayFile(name: $0.0, size: $0.1, at: files.at, why: $0.2) }
            files.view.filesTotal = rows.count + files.view.attachments.count
            f.tickets[new].ticket = newTicket; f.tickets[new].key = "ORCH-9002"; f.tickets[new].at = V2.now(Date())
            f.tickets[old].ticket = oldTicket; f.tickets[old].key = "ORCH-9003"
            f.tickets.append(files)
            return f
        } catch { fatalError("real_shape.json does not decode: \(error)") }
    }
    private static var clipSize: Int { clip.count }

    static func updates() -> [TicketUpdate] {
        file.tickets.enumerated().map { n, r in
            TicketUpdate(id: String(format: "m_realupd%06d", n), workspace: workspace, workspaceName: "Pilatus Workspace", ticket: r.ticket,
                         kind: r.status == "review" || r.status == "done" ? "result" : r.status == "active" ? "working" : "note",
                         title: r.title, text: r.text, replyTo: nil, at: r.at, key: r.key, ticketView: r.view)
        }
    }

    /// The open questions, and one "look at the result" for every ticket in review, as the computer asks them.
    static func questions() -> [Question] {
        var asks: [(ticket: String, key: String, title: String, text: String, options: [String], at: String, review: Bool)] =
            file.questions.map { ($0.ticket, $0.key, $0.title, $0.text, $0.options, $0.at, false) }
        asks += file.tickets.filter { $0.status == "review" }.map { ($0.ticket, $0.key, $0.title, "Is this done?", ["accept", "changes"], $0.at, true) }
        return asks.enumerated().map { i, q in
            Question(message: QuestionMessage(schema: "orch.msg/1", id: String(format: "m_realask%08d", i), from: workspace, to: "phones", type: "question",
                                              createdAt: q.at, ticket: q.ticket,
                                              body: QuestionBody(questionId: "q1", title: q.title, text: q.text, options: q.options,
                                                                 recommended: q.review ? nil : q.options.first, review: q.review ? true : nil),
                                              key: q.key), workspaceName: "Pilatus Workspace")
        }
    }

    /// Three lines of the helper in the ticket with the files: a web link, a pull request link and a ticket key.
    static func messages() -> [PhoneMessage] {
        let words = ["The report is here:\n\n" + webLink, "The change is here:\n\n" + pullLink, "The first part was done in ORCH-9003."]
        return words.enumerated().map { i, text in
            PhoneMessage(message: TextMessage(id: String(format: "m_real%012d", i), from: workspace, to: "phones", type: "text",
                                              createdAt: V2.now(Date().addingTimeInterval(Double(i - 300))), ticket: filesTicket,
                                              body: TextBody(text: text, by: "Helper"), key: "ORCH-9001"),
                         workspaceName: "Pilatus Workspace", deliveredAt: nil, clientId: nil)
        }
    }
}
#endif
