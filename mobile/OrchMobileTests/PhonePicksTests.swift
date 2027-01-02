import XCTest
@testable import OrchMobile

/// ORCH-3434 part 2, the owner's phone picks of 8 Dec: answers show at once with Undo (A), haptics on actions only,
/// the next message right after Send, voice bubble at once, bell and switches change on the tap, filters for many
/// workspaces (B).
@MainActor
final class PhonePicksTests: XCTestCase {
    private func ready() async -> AppModel {
        let dir = FileManager.default.temporaryDirectory.appendingPathComponent("phone-picks-\(UUID().uuidString)")
        addTeardownBlock { try? FileManager.default.removeItem(at: dir) }
        let model = AppModel(useMock: true, voiceMode: .scripted, outboxDirectory: dir)
        await model.signIn(address: AppModel.demoAddress, phoneName: "Test phone"); await model.finishSetup(allowNotifications: false)
        return model
    }

    private func until(_ timeout: Double = 3, _ done: () -> Bool) async {
        let end = Date().addingTimeInterval(timeout)
        while !done(), Date() < end { try? await Task.sleep(for: .milliseconds(20)) }
    }

    // MARK: Answers, pick A

    func testTheCardShowsTheTappedAnswerAndNoneAfterARefusal() {
        typealias R = QuestionCardRules
        XCTAssertEqual(R.shownAnswer(pending: "DATE", queued: nil, refused: false), "DATE", "Answered on the tap, in the undo window")
        XCTAssertEqual(R.shownAnswer(pending: nil, queued: "DATE", refused: false), "DATE", "on its way")
        XCTAssertNil(R.shownAnswer(pending: nil, queued: "DATE", refused: true), "refused: the card is open again")
        XCTAssertNil(R.shownAnswer(pending: nil, queued: nil, refused: false))
        XCTAssertEqual(R.notSent + " · " + R.tryAgain, "Not sent · Try again")
    }

    func testLeavingTheAppSendsAChosenAnswerAtOnce() async throws {
        let model = await ready()
        model.undoDelay = .seconds(600)   // only leaving the app can send it in this test
        let q = try XCTUnwrap(model.questions.first { !$0.isAllow && !$0.message.body.options.isEmpty })
        let option = q.message.body.options[0]
        model.chooseAnswer(q, option)
        XCTAssertEqual(model.answerStatus(q), .undo)
        model.sendChosenAnswersNow()
        await until { model.answers[q.id] != nil }
        XCTAssertEqual(model.answers[q.id], option, "sent without waiting for the undo window")
        XCTAssertNil(model.pendingAnswers[q.id])
        model.sendChosenAnswersNow()   // nothing left: a second call sends nothing twice
        XCTAssertEqual(model.outbox.items.filter { $0.kind == .answer && $0.questionMessageId == q.id && $0.isWaiting }.count, 0)
    }

    func testAPermissionAlsoGoesAtOnceWhenTheAppLeaves() async throws {
        let model = await ready()
        model.undoDelay = .seconds(600)
        guard let q = model.questions.first(where: { $0.isAllow }) else { return }   // the sample has none: nothing to check
        model.chooseAnswer(q, q.message.body.options[0])
        model.sendChosenAnswersNow()
        await until { model.answers[q.id] != nil }
        XCTAssertNil(model.pendingAnswers[q.id], "no Face ID on the phone (ORCH-3696): an Allow leaves with the others")
    }

    func testChoosingAgainAfterARefusalDropsTheRefusedAnswer() async throws {
        let model = await ready()
        let q = MockRelayTestsFixtures.question   // not on the relay: refused
        await model.answer(q, with: "DATE")
        guard case .failed? = model.answerStatus(q) else { return XCTFail("expected Not sent") }
        XCTAssertNil(model.queuedAnswers[q.id], "a refused answer is not 'on its way': the card is open again")
        model.chooseAnswer(q, "TIMESTAMP")
        XCTAssertEqual(model.pendingAnswers[q.id], "TIMESTAMP")
        XCTAssertFalse(model.outbox.items.contains { $0.questionMessageId == q.id && $0.failure != nil }, "the refused copy is gone")
        model.undoAnswer(q)
    }

    // MARK: Haptics, actions only

    func testHapticsFollowTheOwnersList() async throws {
        let model = await ready()
        let q = try XCTUnwrap(model.questions.first { !$0.isAllow && !$0.message.body.options.isEmpty })
        let ws = try XCTUnwrap(model.workspaces.first).id
        func counts() -> [Haptic: Int] { Dictionary(uniqueKeysWithValues: Haptic.allCases.map { ($0, model.hapticCount($0)) }) }

        var before = counts()
        model.markRead(.general(workspace: ws))
        XCTAssertEqual(counts(), before, "opening a chat stays silent")

        model.chooseAnswer(q, q.message.body.options[0])
        XCTAssertEqual(model.hapticCount(.light), before[.light]! + 1, "an answer: light")
        model.undoAnswer(q)
        XCTAssertEqual(model.hapticCount(.light), before[.light]! + 2, "Undo: light")

        before = counts()
        await model.setMute(ws, .forever)
        XCTAssertEqual(model.hapticCount(.tick), before[.tick]! + 1, "the bell: tick")
        await model.setMute(ws, .off)

        before = counts()
        model.archiveChat(.general(workspace: ws))
        XCTAssertEqual(counts(), before, "General chat is always there: no Archive, no haptic (ORCH-6216)")
        let ticket = try XCTUnwrap(model.allWorkspaceSummaries.flatMap(\.topics).first).id
        model.archiveChat(ticket)
        XCTAssertEqual(model.hapticCount(.firm), before[.firm]! + 1, "Archive: firm")
        model.moveBack(ticket)

        XCTAssertEqual(Haptic.allCases.count, 5, "five fixed haptics")
    }

    // MARK: Bell and switches change on the tap

    func testTheBellChangesOnTheTapAndGoesBackWhenTheServerSaysNo() async throws {
        let model = await ready()
        let ws = try XCTUnwrap(model.workspaces.first).id
        let mock = try XCTUnwrap(model.mock)
        await mock.setOffline(true)
        let task = Task { await model.setMute(ws, .forever) }
        await until(1) { model.workspace(ws)?.mutedUntil == "forever" }
        XCTAssertEqual(model.workspace(ws)?.mutedUntil, "forever", "muted on the tap, before the server answered")
        let errors = model.hapticCount(.error)
        await task.value
        XCTAssertNil(model.workspace(ws)?.mutedUntil, "back, the server could not take it")
        XCTAssertEqual(model.tapProblem?.text, TapRules.muteNotSaved)
        XCTAssertEqual(model.hapticCount(.error), errors + 1)

        await mock.setOffline(false)
        await model.tapProblem?.retry()
        XCTAssertEqual(model.workspace(ws)?.mutedUntil, "forever", "Try again sends the same change")
        XCTAssertNil(model.tapProblem)
    }

    func testASwitchChangesOnTheTapAndGoesBackWhenTheServerSaysNo() async throws {
        let model = await ready()
        let mock = try XCTUnwrap(model.mock)
        let was = model.settings.swissGerman
        await mock.setOffline(true)
        let task = Task { await model.updateSettings(SettingsPatch(swissGerman: !was)) }
        await until(1) { model.settings.swissGerman != was }
        XCTAssertEqual(model.settings.swissGerman, !was, "the switch moves on the tap")
        await task.value
        XCTAssertEqual(model.settings.swissGerman, was, "and goes back on a no")
        XCTAssertEqual(model.tapProblem?.text, TapRules.settingNotSaved)
    }

    /// ORCH-5517: the switches are not locked while a change is on its way. Tap A (slow), tap B (saved), A refused:
    /// only A goes back; B stays as the relay stored it.
    func testARefusedSwitchTakesBackOnlyItself() async throws {
        let model = await ready()
        let mock = try XCTUnwrap(model.mock)
        let was = model.settings.swissGerman
        let slow = SettingsPatch(swissGerman: !was)
        await mock.refuseSettingsSlowly(slow)
        let first = Task { await model.updateSettings(slow) }
        await until(1) { model.settings.swissGerman != was }
        await model.updateSettings(SettingsPatch(speak: .never))
        XCTAssertEqual(model.settings.speak, .never, "the second change is saved while the first is on its way")
        await first.value
        XCTAssertEqual(model.settings.swissGerman, was, "the refused switch goes back")
        XCTAssertEqual(model.settings.speak, .never, "the saved one stays")
        XCTAssertEqual(model.tapProblem?.text, TapRules.settingNotSaved)
    }

    /// #6358, 1: tap on (slow), tap off, both refused. It ended on "on" although the relay never took it.
    func testTwoRefusedChangesOfOneSettingEndOnWhatTheRelayHas() async throws {
        let model = await ready()
        let mock = try XCTUnwrap(model.mock)
        let was = model.settings.swissGerman
        let there = SettingsPatch(swissGerman: !was), back = SettingsPatch(swissGerman: was)
        await mock.refuseSettingsSlowly(there, back)
        let first = Task { await model.updateSettings(there) }
        await until(1) { model.settings.swissGerman != was }
        let second = Task { await model.updateSettings(back) }
        await until(1) { model.settings.swissGerman == was }
        await first.value; await second.value
        XCTAssertEqual(model.settings.swissGerman, was, "the relay never took a change")
    }

    /// #6358, 2: the answer to one change says nothing about another that is still on its way.
    func testAnAnswerDoesNotMoveAChangeStillOnItsWay() async throws {
        let model = await ready()
        let mock = try XCTUnwrap(model.mock)
        let was = model.settings.swissGerman
        let slow = SettingsPatch(swissGerman: !was)
        await mock.saveSettingsSlowly(slow)
        let first = Task { await model.updateSettings(slow) }
        await until(1) { model.settings.swissGerman != was }
        await model.updateSettings(SettingsPatch(speak: .never))
        XCTAssertEqual(model.settings.swissGerman, !was, "still on its way: it does not jump back")
        await first.value
        XCTAssertEqual(model.settings.swissGerman, !was)
        XCTAssertEqual(model.settings.speak, .never)
    }

    /// #6358, 3: a refused Mute all put the whole settings back, a change saved meanwhile too.
    func testARefusedMuteAllTakesBackOnlyItself() async throws {
        let model = await ready()
        let mock = try XCTUnwrap(model.mock)
        await mock.refuseMuteAllSlowly()
        let first = Task { await model.muteAll(.forever) }
        await until(1) { model.isMutedAll() }
        await model.updateSettings(SettingsPatch(speak: .never))
        XCTAssertTrue(model.isMutedAll(), "the answer to the other change does not unmute")
        await first.value
        XCTAssertFalse(model.isMutedAll(), "the refused mute goes back")
        XCTAssertEqual(model.settings.speak, .never, "the saved change stays")
        XCTAssertEqual(model.tapProblem?.text, TapRules.muteNotSaved)
    }

    func testTheSettingsLineKeepsEveryChangeApart() {
        var line = SettingsLine()
        let on = line.tap { $0.swissGerman = true }, cap = line.tap { $0.ttsCapUsd = 30 }
        XCTAssertTrue(line.shown.swissGerman); XCTAssertEqual(line.shown.ttsCapUsd, 30)
        // the second is answered first; the first one's answer was written before it and still has the old cap
        var both = PhoneSettings(); both.ttsCapUsd = 30; both.swissGerman = true
        XCTAssertTrue(line.saved(cap, whole: both))
        var early = PhoneSettings(); early.swissGerman = true
        XCTAssertTrue(line.saved(on, whole: early))
        XCTAssertEqual(line.shown, both, "an answer that comes late undoes nothing")

        let off = line.tap { $0.swissGerman = false }
        line.read(early)
        XCTAssertFalse(line.shown.swissGerman, "a read does not move a change on its way")
        XCTAssertTrue(line.refused(off))
        XCTAssertEqual(line.shown, early, "refused: what the relay said last")

        let old = line.tap { $0.speak = .never }
        line = SettingsLine()   // signed out
        XCTAssertFalse(line.saved(old, whole: both)); XCTAssertFalse(line.refused(old))
        XCTAssertEqual(line.shown, PhoneSettings(), "an answer for the old pairing shows nothing")
    }

    func testTapRulesApplyAPatchAndAGroupMute() {
        var s = PhoneSettings(); s.speak = .auto
        let out = TapRules.applied(SettingsPatch(speak: .never, ttsCapUsd: 20), to: s)
        XCTAssertEqual(out.speak, .never); XCTAssertEqual(out.ttsCapUsd, 20); XCTAssertEqual(out.swissGerman, s.swissGerman)
        let key = GroupKey(host: "ws_a", id: "grp_1")
        let muted = TapRules.groupMutes([], key: key, mute: .forever)
        XCTAssertEqual(muted.map(\.key), [key])
        XCTAssertEqual(TapRules.groupMutes(muted, key: key, mute: .off), [], "unmute removes it")
    }

    // MARK: Send: the field is free on the tap; voice shows at once

    func testAPlainMessageFreesTheFieldButAnAnswerOrANewTopicWaits() {
        XCTAssertTrue(ComposerRules.freesFieldOnSend(target: .general(workspace: "ws_a"), answering: false))
        XCTAssertTrue(ComposerRules.freesFieldOnSend(target: .topic(workspace: "ws_a", ticket: "t_1"), answering: false))
        XCTAssertFalse(ComposerRules.freesFieldOnSend(target: .topic(workspace: "ws_a", ticket: "t_1"), answering: true))
        XCTAssertFalse(ComposerRules.freesFieldOnSend(target: .newTopic(workspace: "ws_a"), answering: false))
    }

    func testAVoiceMemoShowsAtOnceAndItsWordsFillIn() async throws {
        let model = await ready()
        let ws = try XCTUnwrap(model.workspaces.first).id
        let file = FileManager.default.temporaryDirectory.appendingPathComponent("memo-\(UUID().uuidString).m4a")
        try Data("scripted-audio".utf8).write(to: file)
        addTeardownBlock { try? FileManager.default.removeItem(at: file) }
        let mock = try XCTUnwrap(model.mock)
        await mock.setOffline(true)   // writing it down waits: the bubble must already be there
        let item = try await model.sendVoiceAtOnce(VoiceSegment(url: file, duration: 2.5), replyTo: nil, to: .general(workspace: ws))
        let queued = try XCTUnwrap(model.outbox.item(clientId: item.clientId))
        XCTAssertTrue(queued.isWritingDown, "shown at once, not sent before its words are in")
        let bubble = model.conversationItems(.general(workspace: ws)).first { $0.clientId == item.clientId }
        XCTAssertEqual(bubble?.writingDown, true, "the bubble says it is being written down")

        await mock.setOffline(false)
        await model.writeDown(item.clientId)
        await until { model.outbox.item(clientId: item.clientId)?.isWritingDown != true }
        XCTAssertNotEqual(model.outbox.item(clientId: item.clientId)?.isWritingDown, true, "the words filled in")
    }

    func testAFlushSkipsAMemoWhoseWordsAreNotInYet() async throws {
        let dir = FileManager.default.temporaryDirectory.appendingPathComponent("outbox-writing-\(UUID().uuidString)")
        addTeardownBlock { try? FileManager.default.removeItem(at: dir) }
        let file = dir.appendingPathComponent("in.m4a")
        try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
        try Data("scripted-audio".utf8).write(to: file)
        let outbox = Outbox(directory: dir.appendingPathComponent("box"), phone: "ph_iphone0001")
        let voice = DraftVoice(url: file, duration: 2, transcript: "", lang: "en", langSource: .setting, writing: true)
        let item = try outbox.enqueue(MessageDraft(voice: voice), to: .general(workspace: "ws_pilatus001"))
        XCTAssertEqual(outbox.item(clientId: item.clientId)?.voice?.writing, true)
        let events = await outbox.flush(using: MockRelay())
        XCTAssertTrue(events.isEmpty, "nothing sent while the words are being written down")
        XCTAssertTrue(outbox.fillTranscript(item.clientId, transcript: "Hello", lang: "en", langSource: .detected))
        XCTAssertNil(outbox.item(clientId: item.clientId)?.voice?.writing)
        XCTAssertEqual(outbox.item(clientId: item.clientId)?.voice?.transcript, "Hello")
    }

    // MARK: Many workspaces, pick B

    private func summary(_ id: String, name: String? = nil, unread: Int = 0, open: Int = 0, at: String) -> WorkspaceSummary {
        WorkspaceSummary(workspace: Workspace(id: id, name: name ?? id, description: nil, tags: [], online: true, lastSeen: nil, openQuestions: open),
                         presence: .unknown,
                         general: ConversationSummary(id: .general(workspace: id), lastLine: "hi", lastAt: at, unread: unread),
                         topics: [], openQuestions: open)
    }

    func testSlimRowsFromSixWorkspaces() {
        XCTAssertFalse(WorkspacesListRules.isMany(5), "five or fewer: the list looks as before")
        XCTAssertTrue(WorkspacesListRules.isMany(6))
    }

    func testSearchFindsWorkspacesByTheNameTheListShows() {
        let all = [summary("ws_a", name: "Zürich Büro", at: "2026-12-08T10:00:00Z"), summary("ws_b", name: "Marketing", at: "2026-12-08T11:00:00Z")]
        let alias = ["ws_b": "Sales DACH"]
        func name(_ s: WorkspaceSummary) -> String { alias[s.id] ?? s.workspace.name }
        XCTAssertEqual(WorkspacesListRules.named("zurich", all, name: name).map(\.id), ["ws_a"], "case and accent blind")
        XCTAssertEqual(WorkspacesListRules.named("sales", all, name: name).map(\.id), ["ws_b"], "the phone's own name for it")
        XCTAssertEqual(WorkspacesListRules.named("  ", all, name: name), [])
        XCTAssertEqual(WorkspacesListRules.searchPlaceholder, "Search workspaces, chats, messages")
    }

    // MARK: Top bar, pick A

    func testHeaderActionsSit44PointsApart() {
        XCTAssertEqual(HeaderGroup.pitch, 44)
        XCTAssertGreaterThanOrEqual(HeaderGroup.buttonSize, 44, "each stays a full finger target")
    }
}
