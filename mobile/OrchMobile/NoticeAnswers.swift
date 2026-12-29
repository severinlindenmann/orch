import Foundation
import UserNotifications

/// An answer tapped on a notification (ORCH-5927): it waits here for some seconds, so a tap on "Answered: Friday" takes
/// it back; then it is sent like an answer tapped in the app. Kept on the phone until its outcome is known: when iOS
/// ends the app in between, the next start sends it.
struct HeldAnswer: Codable, Equatable, Sendable {
    /// The workspace's checked question, as it came with the notification.
    let question: JSONValue
    let workspaceName: String?
    let option: String
    var at = Date()
    /// It is on its way: too late to take back.
    var sending = false

    var card: RequestCard { RequestCard(message: V2Message(checked: question, workspaceName: workspaceName)) }
    var id: String { question["id"]?.string ?? "" }

    static let key = "heldAnswers"
    static var all: [String: HeldAnswer] {
        get { UserDefaults.standard.data(forKey: key).flatMap { try? JSONDecoder().decode([String: HeldAnswer].self, from: $0) } ?? [:] }
        set {
            if newValue.isEmpty { UserDefaults.standard.removeObject(forKey: key) }
            else { UserDefaults.standard.set(try? JSONEncoder().encode(newValue), forKey: key) }
        }
    }
}

/// What the notification says after the tap; one per question, each word replaces the one before.
struct AnswerNotice: Equatable, Sendable {
    let title: String
    let body: String
    /// Only the first word lights the screen; the rest changes quietly.
    var quiet = true

    static func answered(_ label: String) -> AnswerNotice { .init(title: "Answered: \(label)", body: "Tap to take it back.", quiet: false) }
    static func sent(_ label: String, workspace: String) -> AnswerNotice { .init(title: "Answered: \(label)", body: "\(workspace) is told.") }
    static func notSent(_ label: String) -> AnswerNotice { .init(title: "Not sent: \(label)", body: "Tap to answer in the app.", quiet: false) }
    static let already = AnswerNotice(title: "This question is closed", body: "Tap to see its answer.")
    static let open = AnswerNotice(title: "Answer this one in the app", body: "Tap to open the question.", quiet: false)

    static func requestId(_ messageId: String) -> String { "orch.answered." + messageId }

    func content(messageId: String, workspace: String) -> UNMutableNotificationContent {
        let c = UNMutableNotificationContent()
        c.title = title; c.body = body
        c.userInfo = ["message_id": messageId, "workspace": workspace]   // a tap opens the question, as on any push
        c.interruptionLevel = quiet ? .passive : .active
        return c
    }
    func post(messageId: String, workspace: String) async {
        let request = UNNotificationRequest(identifier: Self.requestId(messageId), content: content(messageId: messageId, workspace: workspace), trigger: nil)
        try? await UNUserNotificationCenter.current().add(request)
    }
}

/// What a notification showed when an option on it was tapped: its words and whose buttons it had (the category).
struct NoticeWords: Equatable, Sendable { var title: String, subtitle = "", body: String, category: String }

extension AppModel {
    /// The option tapped on a question's notification. `envelope` is the workspace's question that came with it: it is
    /// checked again here, and the notification must have shown exactly its words (a push the extension did not write
    /// may say anything above these buttons, or show another question's). Returns when the answer is sent or taken back.
    func answerFromNotice(messageId id: String, workspace: String, shown: NoticeWords, envelope: Any?, option: String) async {
        let said = noticeSaid
        await restored()
        guard let s = try? MessageSignature.receiverCheckV2(envelope, from: workspace, accepted: trust.accepted(), nowMs: MessageSigner.nowMs(), anyAge: true),
              s["id"]?.string == id, let name = trust.names()[workspace], let words = s["summary"]?.string,
              shown == NoticeWords(title: name, body: PushCheck.line(words, updateTitle: nil, key: PushAnswer.key(s)) ?? "", category: PushAnswer.categoryId(id)), PushAnswer.choices(s).contains(where: { $0.id == option }) else {
            return await said(id, workspace, .open)
        }
        let held = HeldAnswer(question: .object(s.mapValues(FeedCheck.value)), workspaceName: name, option: option)
        let card = v2.requests[id] ?? held.card
        guard card.isOpen, v2Chosen[id] == nil, v2Pending[id] == nil, keptAnswer(to: id)?.isWaiting != true, let picked = held.card.options.first(where: { $0.id == option }) else {
            return await said(id, workspace, .already)
        }
        HeldAnswer.all[id] = held
        setV2Chosen(id, ChosenRequest(card: card, option: picked, hold: Self.seconds(heldDelay)))
        await said(id, workspace, .answered(picked.label))
        // the app may have been asleep for hours: meanwhile it hears whether somebody else answered
        let pull = Task { await self.pullItemsNow() }
        try? await Task.sleep(for: heldDelay)
        _ = pull
        await sendHeld(id)
    }

    /// Ends the wait and sends the answer. Taken back meanwhile, or sent already: nothing happens.
    func sendHeld(_ id: String) async {
        guard var held = HeldAnswer.all[id] else { return }
        // another answer of this phone is already on its way: that one counts, this one is over
        guard v2Pending[id] == nil, keptAnswer(to: id)?.isWaiting != true else { HeldAnswer.all[id] = nil; return }
        let said = noticeSaid, card = v2.requests[id] ?? held.card
        setV2Chosen(id, nil)
        guard card.isOpen, let picked = held.card.options.first(where: { $0.id == held.option }) else {
            HeldAnswer.all[id] = nil
            return await said(id, card.owner, .already)
        }
        held.sending = true; HeldAnswer.all[id] = held
        await answerRequest(card, option: picked, coldStart: true)
        HeldAnswer.all[id] = nil
        if v2Accepted[id] == picked.id { await said(id, card.owner, .sent(picked.label, workspace: senderName(card.owner, named: held.workspaceName))) }
        else if v2Failed[id] == picked.id || (v2.requests[id] ?? card).isOpen { await said(id, card.owner, .notSent(picked.label)) }
        else { await said(id, card.owner, .already) }
    }

    /// The tap on "Answered: Friday" (or Undo in the app). false = nothing to take back any more.
    @discardableResult
    func takeBackHeld(_ id: String) -> Bool {
        guard let held = HeldAnswer.all[id], !held.sending else { return false }
        HeldAnswer.all[id] = nil
        setV2Chosen(id, nil)
        UNUserNotificationCenter.current().removeDeliveredNotifications(withIdentifiers: [AnswerNotice.requestId(id)])
        return true
    }

    /// Answers a stopped app left behind. A tap that started the app takes its answer back first.
    func sendLeftHeld() async {
        let left = HeldAnswer.all.values.filter { v2Chosen[$0.id] == nil && v2Pending[$0.id] == nil }
        guard phase == .ready, !left.isEmpty else { return }
        try? await Task.sleep(for: .seconds(1))
        for h in left where v2Chosen[h.id] == nil { await sendHeld(h.id) }
    }

    private static func seconds(_ d: Duration) -> Double { Double(d.components.seconds) + Double(d.components.attoseconds) / 1e18 }
}

#if DEBUG
/// `-demoAnswerPush YES`: the Simulator starts no notification extension for a local notification, so the app itself runs
/// the extension's check on the demo question and shows the result (ORCH-5927, UI test and pictures).
enum AnswerDemo {
    @MainActor static func post(to model: AppModel) async {
        let id = MockV2.dayQuestionId
        // `-demoHeldSeconds 60`: a slow Simulator reaches the notification after the real 8 seconds are over
        let held = UserDefaults.standard.integer(forKey: "demoHeldSeconds")
        if held > 0 { model.heldDelay = .seconds(held) }
        guard let plain = MockV2.dayPush.message["envelope"].map(FeedCheck.plain) as? [String: Any],
              model.trust.accept(MockRelay.pilatus, key: MockRelay.pilatusKey.publicKey, name: "Pilatus Workspace"),
              (try? await UNUserNotificationCenter.current().requestAuthorization(options: [.alert, .sound])) == true else { return }
        model.feedReread = true   // as after a real Accept: what waited in the feed shows, so a tap finds the question
        await model.refresh()
        let info: [String: Any] = ["message_id": id, "workspace": MockRelay.pilatus, "key": "PIL-13", "envelope": plain]
        let shown = PushCheck.decide(info, title: "Pilatus Workspace", body: "", me: model.phoneId, accepted: model.trust.accepted(),
                                     names: model.trust.names(), nowMs: MessageSigner.nowMs())
        await PushAnswer.register(id, shown.choices)
        let c = UNMutableNotificationContent()
        c.title = shown.title; c.body = shown.body; c.userInfo = info; c.categoryIdentifier = PushAnswer.categoryId(id)
        let trigger = UNTimeIntervalNotificationTrigger(timeInterval: 16, repeats: false)
        try? await UNUserNotificationCenter.current().add(UNNotificationRequest(identifier: "demo-answer", content: c, trigger: trigger))
    }
}
#endif
