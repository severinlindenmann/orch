#if DEBUG
import Foundation

/// Demo Spaces of the Pilatus workspace (`-mockSpaces YES`, ORCH-4228): one with a chat and two questions, one where
/// nothing was said yet. Opt-in keeps the other counts unchanged.
enum SpaceMock {
    static let winter = SpaceRef(id: "s_winter27", name: "Winter launch")
    static let spaces = [
        WorkspaceSpace(id: winter.id, name: winter.name, icon: "⛷️", goal: "Winter tours bookable in the shop by 15 January", ends: "2027-01-15",
                       open: 9, done: 5, working: 3, chat: "t_winterlead"),
        WorkspaceSpace(id: "s_camp2027", name: "Summer camp 2027", icon: "⛺️", goal: "One week in Braunwald for 40 children", open: 4, working: 1,
                       chat: "t_camplead1"),
    ]

    private static func question(_ id: String, ticket: String, key: String, title: String, at: String, text: String, options: [String]) -> Question {
        var body = QuestionBody(questionId: "q1", title: title, text: text, options: options, recommended: options[0])
        body.space = winter
        return Question(message: QuestionMessage(schema: "orch.msg/1", id: id, from: MockRelay.pilatus, to: "phones", type: "question",
                                                 createdAt: at, ticket: ticket, body: body, key: key), workspaceName: "Pilatus Workspace")
    }
    static let questions = [
        question("m_spacepay0000001", ticket: "t_winterpay", key: "PIL-34", title: "Payments in the shop", at: "2026-12-25T10:42:00Z",
                 text: "Which way to pay goes in first? Twint is what Swiss shops expect, Stripe is faster to build.", options: ["Twint first", "Stripe first"]),
        question("m_spacemail000001", ticket: "t_wintermail", key: "PIL-37", title: "Launch mail", at: "2026-12-25T11:05:00Z",
                 text: "Send the launch mail to all 1,240 customers on 10 January?", options: ["Yes", "No"]),
    ]

    private static func line(_ n: Int, _ at: String, _ who: String, _ text: String) -> TicketSnapshot.Line {
        .init(at: "2026-12-25T\(at):00Z", by: who, role: who == "you" ? "person" : "agent", text: text, chat: true,
              messageId: String(format: "m_spaceline%06d", n))
    }
    private static func chat(_ ticket: String, _ title: String, running: Bool, _ lines: [TicketSnapshot.Line]) -> TicketUpdate {
        TicketUpdate(id: "m_spacechat_" + ticket, workspace: MockRelay.pilatus, workspaceName: "Pilatus Workspace", ticket: ticket, kind: "note",
                     title: title, text: "Updated.", replyTo: nil, at: "2026-12-25T11:06:00Z",
                     ticketView: TicketSnapshot(title: title, status: "open", running: running, historyTail: lines))
    }
    static let updates = [
        chat("t_winterlead", winter.name, running: true, [
            line(1, "10:40", "Lead helper", "Three helpers are on it: the shop page, the pictures and the payments."),
            line(2, "10:42", "orch", "PIL-34 Payments in the shop asks: Which way to pay goes in first? Twint is what Swiss shops expect, Stripe is faster to build."),
            line(3, "10:52", "you", "Can you also make the picture page work without internet, for the screen in the shop?"),
            line(4, "10:53", "Lead helper", "Yes. It is small. I send a helper on it as soon as the upload is done."),
            line(5, "11:04", "orch", "PIL-36 Picture page without internet is finished and in Review (4 of 4 steps done)."),
            line(6, "11:05", "orch", "PIL-37 Launch mail asks: Send the launch mail to all 1,240 customers on 10 January?"),
        ]),
        chat("t_camplead1", "Summer camp 2027", running: false, []),
    ]
}
#endif
