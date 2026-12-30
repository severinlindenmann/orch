import Foundation
#if canImport(UIKit)
import UIKit
#endif

/// An Accept tapped on Needs you (ORCH-6361): it can be undone for 5 seconds and is sent only then. It is kept on the
/// phone from the tap until it is on its way: when the app is closed in between, the next start sends it.
struct HeldAccept: Codable, Equatable, Sendable, Identifiable {
    let id: String
    let workspace: String
    let ticket: String
    /// What the person saw (`ResultLook.stamp`): another file by now is not what was accepted.
    let seen: String
    var question: Question? = nil
    var request: RequestCard? = nil
    var at = Date()

    static let word = "accept"
    static let changed = "The result changed after you accepted it. Look at it again."
    static let closed = "This result is no longer open, so your Accept was not sent."

    static let key = "heldAccepts"
    static var all: [String: HeldAccept] {
        get { UserDefaults.standard.data(forKey: key).flatMap { try? JSONDecoder().decode([String: HeldAccept].self, from: $0) } ?? [:] }
        set {
            if newValue.isEmpty { UserDefaults.standard.removeObject(forKey: key) }
            else { UserDefaults.standard.set(try? JSONEncoder().encode(newValue), forKey: key) }
        }
    }

    /// Seconds left to undo. A clock set back meanwhile never makes it wait longer than the whole time.
    func left(of hold: Double, now: Date = Date()) -> Double { min(hold, max(0, hold - now.timeIntervalSince(at))) }

    enum Check: Equatable { case send, already, closed, changed }
    /// `answering`: this phone has an answer to it already; `open`: the newest open round of the ticket; `stamp`: its file now.
    static func check(_ held: HeldAccept, answering: Bool, open: String?, stamp: String?) -> Check {
        if answering { return .already }
        guard let open else { return .closed }
        return open == held.id && stamp == held.seen ? .send : .changed
    }
}

extension AppModel {
    /// The result of this ticket that is open now, by the list's own rule (also one of a hidden workspace: it was accepted).
    private func openResult(_ workspace: String, _ ticket: String) -> NeedsYouRules.Result? {
        NeedsYouRules.results(questions: questions.filter { $0.message.from == workspace && $0.message.ticket == ticket }, answers: answers,
                              requests: v2.requests.values.filter { $0.owner == workspace && $0.message.ticketId == ticket },
                              answered: Set(v2Accepted.keys), known: [workspace]) { _, _ in nil }.first
    }
    private func lookStamp(_ r: NeedsYouRules.Result) -> String? { resultLook(workspace: r.workspace, ticket: r.ticket, asked: r.at)?.stamp }
    /// This phone answers the result already (it waits in the outbox, is on its way, or the relay has it).
    private func answersAlready(_ id: String) -> Bool {
        answers[id] != nil || queuedAnswers[id] != nil || sendingAnswers.contains(id) || v2Pending[id] != nil || v2Accepted[id] != nil || waitsForConnection(id)
            || keptAnswer(to: id)?.isWaiting == true
    }

    /// Accept on the card. `seen`: the stamp of the file the person had in front of them.
    func acceptResult(_ result: NeedsYouRules.Result, seen: String) {
        guard HeldAccept.all[result.id] == nil, pendingAnswers[result.id] == nil, v2Chosen[result.id] == nil, !answersAlready(result.id) else { return }
        guard let open = openResult(result.workspace, result.ticket), open.id == result.id, lookStamp(open) == seen else { showProblem(HeldAccept.changed); return }
        var held = HeldAccept(id: result.id, workspace: result.workspace, ticket: result.ticket, seen: seen)
        held.question = questions.first { $0.id == result.id }
        if held.question == nil { held.request = v2.requests[result.id] }
        guard held.question != nil || held.request != nil else { return }
        setV2Answer(result.id, accepted: .some(nil), failed: .some(nil))
        HeldAccept.all[held.id] = held
        haptic(.light)
        waitForAccept(held)
    }

    /// Undo (the card's, or the ticket chat's own).
    func takeBackAccept(_ id: String) {
        guard HeldAccept.all[id] != nil else { return }
        HeldAccept.all[id] = nil; dropKeptAnswer(to: id)
        acceptTimers[id]?.cancel(); acceptTimers[id] = nil
        holdPending(id, nil); setV2Chosen(id, nil)
    }

    /// Shows the Accept as chosen, waits out what is left of its 5 seconds, then sends it. iOS is asked for the time to do
    /// so when the person leaves the app meanwhile; what does not get it is sent at the next start.
    private func waitForAccept(_ held: HeldAccept) {
        if held.question != nil { holdPending(held.id, HeldAccept.word, at: held.at) }
        else if let card = held.request, let option = card.options.first(where: { $0.label == HeldAccept.word }) {
            setV2Chosen(held.id, ChosenRequest(card: card, option: option, at: held.at, hold: acceptHold))
        }
        #if canImport(UIKit)
        let holder = BackgroundTaskHolder()
        holder.id = UIApplication.shared.beginBackgroundTask(withName: "orch-accept") { MainActor.assumeIsolated { holder.end() } }
        #endif
        let left = held.left(of: acceptHold)
        acceptTimers[held.id] = Task { [weak self] in
            #if canImport(UIKit)
            defer { holder.end() }
            #endif
            let pull = Task { await self?.pullItemsNow() }   // hears whether the result changed or was answered meanwhile
            try? await Task.sleep(for: .seconds(left))
            _ = pull
            guard !Task.isCancelled else { return }
            await self?.sendAccept(held.id)
        }
    }

    /// An Accept that waited for a connection: another round or another file by now is not what was accepted. One that is no
    /// longer open may be this very message, taken by the relay already: the relay says so.
    func acceptIsStale(_ id: String) -> Bool {
        guard let held = HeldAccept.all[id], let open = openResult(held.workspace, held.ticket) else { return false }
        return HeldAccept.check(held, answering: false, open: open.id, stamp: lookStamp(open)) == .changed
    }

    func sendAccept(_ id: String) async {
        guard let held = HeldAccept.all[id], !waitsForConnection(id) else { return }
        acceptTimers[id] = nil
        let open = openResult(held.workspace, held.ticket)
        let check = HeldAccept.check(held, answering: answersAlready(id), open: open?.id, stamp: open.flatMap(lookStamp))
        guard check == .send else {
            HeldAccept.all[id] = nil; holdPending(id, nil); setV2Chosen(id, nil)
            if check == .changed { showProblem(HeldAccept.changed) } else if check == .closed { showProblem(HeldAccept.closed) }
            return
        }
        if let q = held.question {
            // from here the outbox keeps it, with one client_id for every try; forgotten here only once that is on the disk
            await answer(q, with: HeldAccept.word) { clientId in
                holdPending(id, nil)
                if await outbox.waitUntilSaved(clientId) { HeldAccept.all[id] = nil }
            }
            holdPending(id, nil)
            if answersAlready(id) { HeldAccept.all[id] = nil }
        } else if let card = v2.requests[id] ?? held.request, let option = card.options.first(where: { $0.label == HeldAccept.word }) {
            setV2Chosen(id, nil)
            await answerRequest(card, option: option, coldStart: true, keeps: true)
            // sent, or refused with a word on the screen; one that waits for a connection keeps what the person saw
            if !waitsForConnection(id) { HeldAccept.all[id] = nil }
        } else { HeldAccept.all[id] = nil; holdPending(id, nil) }
    }

    /// What a closed app left behind. One still in its 5 seconds can be undone; the others go once the phone has heard
    /// what is open now (without a connection it knows only what it kept).
    func resumeAccepts() async {
        guard phase == .ready, !HeldAccept.all.isEmpty else { return }
        await restored()
        for held in HeldAccept.all.values where held.left(of: acceptHold) > 0 && acceptTimers[held.id] == nil && !waitsForConnection(held.id) { waitForAccept(held) }
        let due = HeldAccept.all.values.filter { acceptTimers[$0.id] == nil }.sorted { ($0.at, $0.id) < ($1.at, $1.id) }
        guard !due.isEmpty else { return }
        await refresh()
        for held in due where acceptTimers[held.id] == nil { await sendAccept(held.id) }
    }
}
