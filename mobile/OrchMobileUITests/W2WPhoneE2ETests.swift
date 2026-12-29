import XCTest

/// ORCH-2530 flow D: the phone app in the Simulator against a REAL local relay and THREE real test workspaces
/// (Management, Fernscout, Personal: the `MSG-SIM` harness of e2e/scenarios_w2w.py). Runs in CI only
/// (.github/workflows/w2w-phone.yml); skipped unless `TEST_RUNNER_ORCH_E2E_CTL` points at the harness folder.
/// Two more tests walk what a person does every day: a question from its notification and from the list, and a second workspace.
/// Nobody passes a message by hand: a host step is only what a workspace does by itself (an automation pass,
/// `tick`) or what its helper does (hand a task to Fernscout, ask a question). The first test, in order:
///   1. pair the phone with Management (the invitation link),
///   2. the person writes Management; each side accepts the other's key once; the helper's answer shows on the phone,
///   3. a new topic from the phone becomes a ticket; Management's helper hands its task to Fernscout and asks the
///      person a question; the person answers it on the phone,
///   4. Fernscout's result comes back to Management by itself, Management's helper goes on, and the ticket's
///      result shows on the phone.
final class W2WPhoneE2ETests: XCTestCase {
    private let env = ProcessInfo.processInfo.environment
    private var ctl = ""
    private var seq = 0

    override func setUpWithError() throws {
        continueAfterFailure = false
        ctl = env["ORCH_E2E_CTL"] ?? ""
        try XCTSkipUnless(!ctl.isEmpty, "W2W phone e2e: set TEST_RUNNER_ORCH_E2E_CTL to the MSG-SIM harness folder")
    }

    private lazy var info: [String: Any] = {
        let d = (try? Data(contentsOf: URL(fileURLWithPath: ctl + "/info.json"))) ?? Data()
        return (try? JSONSerialization.jsonObject(with: d) as? [String: Any]) ?? [:]
    }()
    private var ws: String { info["ws"] as? String ?? "" }

    /// Runs python in the harness (`e`, `S`, `n`, `ids`, `M`, `F`, `tick()`, `hand_over()` in scope; set `out`).
    @discardableResult
    private func host(_ code: String, file: StaticString = #filePath, line: UInt = #line) -> String {
        seq += 1
        let name = "w\(Int(Date().timeIntervalSince1970 * 1000))_\(seq)"
        try? code.write(toFile: "\(ctl)/\(name).py", atomically: true, encoding: .utf8)
        let outPath = "\(ctl)/\(name).out"
        var waited = 0.0
        while !FileManager.default.fileExists(atPath: outPath) && waited < 300 { usleep(200_000); waited += 0.2 }
        let out = (try? String(contentsOfFile: outPath, encoding: .utf8)) ?? "ERR timeout"
        if out.hasPrefix("ERR") { XCTFail("host step failed: \(out.suffix(600))", file: file, line: line) }
        return out
    }

    private func shot(_ name: String) {
        let dir = env["ORCH_SHOTS"] ?? ""
        guard !dir.isEmpty else { return }
        try? FileManager.default.createDirectory(atPath: dir, withIntermediateDirectories: true)
        try? XCUIScreen.main.screenshot().pngRepresentation.write(to: URL(fileURLWithPath: dir).appendingPathComponent("w2w-\(name).png"))
    }

    private func launch(reset: Bool = false, extra: [String] = []) -> XCUIApplication {
        let app = XCUIApplication()
        app.launchArguments += ["-homeTab", "chats", "-undoSeconds", "3"] + (reset ? ["-resetState", "YES"] : []) + extra
        app.launch()
        return app
    }
    private func el(_ app: XCUIApplication, _ id: String) -> XCUIElement { app.descendants(matching: .any)[id].firstMatch }
    private func text(_ app: XCUIApplication, _ part: String) -> XCUIElement {
        app.descendants(matching: .any).matching(NSPredicate(format: "label CONTAINS[c] %@ OR value CONTAINS[c] %@", part, part)).firstMatch
    }
    private func field(_ app: XCUIApplication, _ id: String) -> XCUIElement {
        app.textViews[id].exists ? app.textViews[id] : app.textFields[id]
    }
    private func must(_ app: XCUIApplication, _ e: XCUIElement, _ what: String, timeout: TimeInterval = 30) {
        if !e.waitForExistence(timeout: timeout) {
            shot("fail-" + what.filter { $0.isLetter || $0.isNumber })
            XCTFail("\(what) missing. Screen: " + String(app.debugDescription.prefix(3000)))
        }
    }
    /// Taps until the field really has the keyboard (a slow Simulator drops the first tap), then types.
    private func focus(_ app: XCUIApplication, _ f: XCUIElement) {
        for _ in 0..<5 {
            f.tap()
            if app.keyboards.firstMatch.waitForExistence(timeout: 3) { return }
            if (f.value(forKey: "hasKeyboardFocus") as? Bool) == true { return }
            sleep(1)
        }
    }
    private func type(_ app: XCUIApplication, _ id: String, _ s: String, send: String = "composer-send") {
        let f = field(app, id)
        must(app, f, "field \(id)"); focus(app, f); f.typeText(s)
        let b = el(app, send)
        must(app, b, "send button \(send)"); b.tap()
    }
    private func scrollTo(_ app: XCUIApplication, _ e: XCUIElement) {
        var n = 0
        while !e.exists && n < 6 { app.swipeUp(); n += 1 }
    }

    func testThePersonWritesAnswersAndGetsTheResultOfAHandedOverTask() {
        // 1. pair with Management. Its own invitation each time: an invitation works once, and on CI a failed
        //    walk gets one more try (the app starts from nothing again).
        let link = host("""
        p = e.rel.admin.call('POST', '/admin/api/people', {'name': 'Simulator phone ' + __import__('uuid').uuid4().hex[:6], 'workspaces': {w: 'member' for w in [ids[M]]}}).json()  # ORCH-4504: a phone belongs to a person
        a = e.rel.admin.call('POST', '/admin/api/phones', {'name': 'Simulator phone', 'person': p['id']})
        assert a.status == 201, a
        out = a.json()['link']
        """)
        XCTAssertTrue(link.contains("code="), "an invitation for the phone: \(link)")
        var app = launch(reset: true)
        must(app, app.buttons["invite-paste"], "paste button")
        app.buttons["invite-paste"].tap()
        let f = app.textFields["invite-field"]
        must(app, f, "invite field"); focus(app, f); f.typeText(link)
        app.buttons["invite-continue"].tap()
        must(app, app.buttons["Connect this phone"], "Connect this phone")
        app.buttons["Connect this phone"].tap()
        must(app, app.buttons["Not now"], "notification step"); app.buttons["Not now"].tap()
        must(app, app.buttons["room-\(ws)"], "Management in Chats")
        shot("01-chats")
        host("""
        e.orch(M, 'relay', 'refresh')
        items = e.rel.admin.call('GET', '/admin/api/phones').json()['items']
        S['ph'] = [p['id'] for p in items if p['paired'] and ids[M] in json.dumps(p.get('workspaces'))][-1]
        out = S['ph']
        """)   // Management learns its phone

        // 2. the person writes Management; the helper's answer comes back
        app.terminate()
        app = launch(extra: ["-open", "general:\(ws)"])   // straight into Management's chat
        must(app, el(app, "composer"), "composer")
        type(app, "composer-field", "W2W hello Management")
        must(app, text(app, "W2W hello Management"), "my bubble")
        sleep(3)
        // Once per phone, on each side, a person's own step (message keys, ORCH-1202; SignedTwoWorkspacesE2ETests
        // checks the fingerprints against what each side shows): Management's person accepts the phone, with
        // the fingerprint its contact list shows; then Management's automation pass: pull, the helper answers.
        let accepted = host("""
        e.orch(M, 'relay', 'inbox')
        e.orch(M, 'relay', 'refresh')
        c = [x for x in json.loads(e.orch(M, 'relay', 'contacts', 'list', '--json')[1]).get('items', []) if x.get('id') == S['ph']]
        assert c and c[0].get('fingerprint'), 'the phone is not in the contact list with its fingerprint: ' + str(c)
        if c[0].get('state') != 'accepted':
            rc, o, err = e.at_terminal(['orch', 'relay', 'contacts', 'accept', S['ph'], '--fingerprint', c[0]['fingerprint']], cwd=str(e.ws(M)), env=e.env)
            assert rc == 0, (o + err)[-300:]
        tick(M)
        out = 'ok'
        """)
        XCTAssertEqual(accepted, "ok", "Management accepted the phone and made its pass")
        // ... and the person on the phone accepts Management, on the card its first message waits behind
        app.terminate()
        app = launch(extra: ["-open", "workspace:\(ws)"])
        // (ORCH-5779: what came through the feed waits like everything else, and the card counts it)
        let card = el(app, "accept-workspace")
        must(app, card, "the Accept card", timeout: 40)
        must(app, text(app, "until you accept"), "the feed's messages wait until Accept", timeout: 60)
        XCTAssertFalse(text(app, "Answer from Management").exists, "nothing of Management shows before Accept")
        shot("02-accept-management")
        card.tap()
        _ = el(app, "accept-fingerprint").waitForNonExistence(timeout: 10)
        if app.buttons["general-\(ws)"].waitForExistence(timeout: 10) { app.buttons["general-\(ws)"].tap() }
        must(app, text(app, "Answer from Management"), "the helper's answer on the phone", timeout: 60)
        shot("03-answer")

        // 3. a new topic becomes a ticket; its task goes to Fernscout; a question comes to the phone
        app.terminate()
        app = launch()
        must(app, app.buttons["new-chat"], "+ in Chats"); app.buttons["new-chat"].tap()
        if app.buttons["nt-type"].waitForExistence(timeout: 10) { app.buttons["nt-type"].tap() }
        if app.buttons["workspace-picker"].waitForExistence(timeout: 3), app.buttons["workspace-picker"].isHittable {
            app.buttons["workspace-picker"].tap()
            if app.buttons["pick-\(ws)"].waitForExistence(timeout: 3) { app.buttons["pick-\(ws)"].tap() }
        }
        let title = "Get the plant list \(Int(Date().timeIntervalSince1970) % 100000)"
        type(app, "topic-field", title, send: "topic-start")
        _ = text(app, "Getting started").waitForExistence(timeout: 30)   // the topic left the phone
        shot("03b-topic-sent")
        XCTAssertFalse(text(app, "Not sent").exists, "the relay took the new topic (a refused one says Not sent)")
        let tid = host("""
        import time
        ts = []
        for k in range(6):  # the text of the phone may still be on its way: a pass, then look
            tick(M)
            ts = [t for t in n.tickets(M) if '\(title)' in json.dumps(t) and not t.get('general')]
            if ts:
                break
            time.sleep(3)
        S['t'] = ts[0]['id'] if len(ts) == 1 else ''
        out = S['t'] or ('none: ' + str(len(ts)) + ' ' + diag())
        """)
        XCTAssertTrue(tid.hasPrefix("t_"), "the topic became exactly one ticket in Management: \(tid)")
        let handed = host("""
        t = S['t']
        e.orch(M, 'check', 'add', t, 'Send the person the plant list', by='agent:e2e')
        mid, ft = hand_over(t, 'Make the plant list', 'List the plants')
        e.orch(M, 'ask', t, 'Send the list to the team too?', '--option', 'Yes', '--option', 'No', '--recommend', 'Yes', '--phone', by='agent:e2e')
        out = ft['id']
        """)
        XCTAssertTrue(handed.hasPrefix("t_"), "Fernscout took the task: \(handed)")
        app.terminate()
        app = launch(extra: ["-open", "topic:\(ws):\(tid)"])   // straight into the ticket's chat
        // the question's Yes: since the relay cut-over (ORCH-2836) a question reaches the phone once, from the feed,
        // as a request card (RequestCardView, `request-option-<id>`); a relay before it gives the older card (`answer-Yes`)
        let older = el(app, "answer-Yes"), fromFeed = el(app, "request-option-yes")
        func yesShown(_ secs: TimeInterval) -> Bool {
            let end = Date().addingTimeInterval(secs)
            while Date() < end { if older.exists || fromFeed.exists { return true }; usleep(500_000) }
            return false
        }
        if !yesShown(40) {   // not there: the way a person takes, the ticket's row in Chats
            shot("04a-no-question-in-topic")   // what the ticket's chat showed instead (a red walk's first clue)
            app.terminate()
            app = launch()
            // chats sit under their workspace, not on Workspaces (M1ShellUITests): open Management's room first
            let room = app.buttons["room-\(ws)"]
            must(app, room, "Management in Chats"); room.tap()
            let row = app.buttons["ticket-\(ws)|\(tid)"]
            _ = row.waitForExistence(timeout: 30); scrollTo(app, row)
            must(app, row, "the ticket's row in Chats", timeout: 10); row.tap()
        }
        if !yesShown(40) { must(app, fromFeed, "the question's Yes", timeout: 1) }
        shot("04-question")
        let feedCard = fromFeed.exists
        (feedCard ? fromFeed : older).tap()
        // answered: the older card turns into `answered-…`; the request card shows where it was answered (or Sending…)
        let answered = app.descendants(matching: .any).matching(NSPredicate(
            format: feedCard ? "identifier IN {'request-state', 'request-sent'}" : "identifier BEGINSWITH 'answered-'")).firstMatch
        must(app, answered, "answered card", timeout: 30); shot("05-answered")
        // a second question, answered in the person's own words on the feed card (ORCH-5780)
        host("""
        e.orch(M, 'ask', S['t'], 'What should the file be called?', '--option', 'plants', '--option', 'list', '--recommend', 'plants', '--phone', by='agent:e2e')
        out = 'ok'
        """)
        let own = app.buttons["request-write-own"]
        must(app, own, "Write your own on the second question", timeout: 60); app.revealWhole(own); own.tap()
        type(app, "composer-field", "Call it garden plants")
        XCTAssertTrue(own.waitForNonExistence(timeout: 30), "answered: the card asks no more")
        must(app, text(app, "Call it garden plants"), "my own words on the card"); shot("05b-own-words")

        // 4. Fernscout's result comes back, Management's helper goes on, the result shows on the phone
        let state = host("""
        import time
        tick(F)
        tick(M)
        for k in range(4):
            time.sleep(2)
            tick(M)
        t = n.ticket(M, S['t'])
        q = t['questions'][0]
        words = t['questions'][1].get('answer')
        back = any(h['text'].startswith('Message from Fernscout: Finished: Make the plant list') for h in t['history'])
        out = json.dumps({'status': t['status'], 'answer': q.get('answer'), 'via': q.get('via'), 'back': back, 'words': words})
        if not back:  # say what each side holds, so the failure can be read from its message
            fts = [x for x in n.tickets(F) if 'plant list' in x.get('title', '')]
            out += ' ' + json.dumps({'M': [h['text'][:140] for h in t['history']][-12:],
                                     'F': [(x['title'], x['status'], [h['text'][:120] for h in x['history']][-8:]) for x in fts],
                                     'F log': [l[:260] for l in n.log(F)][-6:], 'M log': [l[:260] for l in n.log(M)][-6:]})[:5000]
        """)
        XCTAssertTrue(state.contains("\"answer\": \"Yes\"") && state.contains("\"via\": \"phone\""), "the phone's answer is on the ticket: \(state)")
        XCTAssertTrue(state.contains("\"words\": \"Call it garden plants\""), "the person's own words are the second answer: \(state)")
        XCTAssertTrue(state.contains("\"back\": true"), "Fernscout's result came back to Management's ticket: \(state)")
        XCTAssertTrue(state.contains("\"status\": \"review\""), "Management's helper went on to Review: \(state)")
        // the result as the phone words it: the review line, the helper's summary, or the result file's card
        func resultShown(_ secs: TimeInterval) -> Bool {
            let end = Date().addingTimeInterval(secs)
            while Date() < end {
                for part in ["finished 1 task", "Ready for your review", "result.md"] where text(app, part).exists { return true }
                if app.descendants(matching: .any).matching(NSPredicate(format: "identifier BEGINSWITH 'artifact-'")).firstMatch.exists { return true }
                usleep(500_000)
            }
            return false
        }
        if !resultShown(60) {   // a fresh look at the same chat, as when the person opens the app again
            app.terminate()
            app = launch(extra: ["-open", "topic:\(ws):\(tid)"])
        }
        if !resultShown(60) {
            shot("fail-result")
            XCTFail("the ticket's result on the phone missing. Screen: " + String(app.debugDescription.prefix(3000)))
        }
        // ORCH-4159 (e2e r12 #10): the review round reads Accept (the main button) / Ask for changes, never the wire words
        let accept = app.buttons.matching(NSPredicate(format: "label == 'Accept'")).firstMatch
        XCTAssertTrue(accept.waitForExistence(timeout: 30), "the review round's Accept button. Screen: " + String(app.debugDescription.prefix(2000)))
        XCTAssertTrue(app.buttons.matching(NSPredicate(format: "label == 'Ask for changes'")).firstMatch.exists, "the review round's Ask for changes")
        XCTAssertFalse(app.buttons.matching(NSPredicate(format: "label == 'accept'")).firstMatch.exists, "no lowercase wire word")
        shot("06-result")
    }

    // MARK: the daily paths (job m1, 24 Dec): a question as a notification, a question in the list, a second workspace

    /// A phone of its own person that may reach `spaces` (host names M, F, P); returns the person's id. `notify`: the
    /// person allows notifications, so a banner can show.
    private func pair(_ spaces: String, notify: Bool) -> (app: XCUIApplication, person: String) {
        let got = host("""
        p = e.rel.admin.call('POST', '/admin/api/people', {'name': 'Daily phone ' + __import__('uuid').uuid4().hex[:6], 'workspaces': {ids[w]: 'member' for w in [\(spaces)]}}).json()
        a = e.rel.admin.call('POST', '/admin/api/phones', {'name': 'Daily phone', 'person': p['id']})
        assert a.status == 201, a
        S['before'] = [x['id'] for x in e.rel.admin.call('GET', '/admin/api/phones').json()['items'] if x['paired']]
        out = p['id'] + ' ' + a.json()['link']
        """).split(separator: " ", maxSplits: 1).map(String.init)
        guard got.count == 2 else { XCTFail("an invitation for the phone: \(got)"); return (XCUIApplication(), "") }
        let app = launch(reset: true)
        must(app, app.buttons["invite-paste"], "paste button"); app.buttons["invite-paste"].tap()
        let f = app.textFields["invite-field"]
        must(app, f, "invite field"); focus(app, f); f.typeText(got[1])
        app.buttons["invite-continue"].tap()
        must(app, app.buttons["Connect this phone"], "Connect this phone"); app.buttons["Connect this phone"].tap()
        let step = app.buttons[notify ? "Allow notifications" : "Not now"]
        must(app, step, "notification step"); step.tap()
        if notify {   // the system asks once per install; a second try of the test finds it answered
            let ok = springboard.buttons["Allow"]
            if ok.waitForExistence(timeout: 10) { ok.tap() }
        }
        must(app, app.buttons["room-\(ws)"], "Management in Chats")
        host("""
        S['ph'] = [x['id'] for x in e.rel.admin.call('GET', '/admin/api/phones').json()['items'] if x['paired'] and x['id'] not in S['before']][-1]
        out = S['ph']
        """)
        return (app, got[0])
    }
    private var springboard: XCUIApplication { XCUIApplication(bundleIdentifier: "com.apple.springboard") }

    /// The person of workspace `name` (host name) lets this phone in once, by the fingerprint its contact list shows.
    private func letPhoneIn(_ name: String) {
        host("""
        e.orch(\(name), 'relay', 'inbox')
        e.orch(\(name), 'relay', 'refresh')
        c = [x for x in json.loads(e.orch(\(name), 'relay', 'contacts', 'list', '--json')[1]).get('items', []) if x.get('id') == S['ph']]
        assert c and c[0].get('fingerprint'), 'the phone is not in the contact list with its fingerprint: ' + str(c)
        if c[0].get('state') != 'accepted':
            rc, o, err = e.at_terminal(['orch', 'relay', 'contacts', 'accept', S['ph'], '--fingerprint', c[0]['fingerprint']], cwd=str(e.ws(\(name))), env=e.env)
            assert rc == 0, (o + err)[-300:]
        out = 'ok'
        """)
    }

    /// Management's helper asks on a ticket with one open task. Returns the ticket and the question's message id at the relay.
    private func ask(_ title: String, _ question: String) -> (ticket: String, message: String) {
        let got = host("""
        import time
        t = json.loads(e.orch(M, 'ticket', 'new', '\(title)', '--json', by='agent:e2e')[1])['id']
        e.orch(M, 'check', 'add', t, 'Finish it with the answer', by='agent:e2e')
        rc, o, err = e.orch(M, 'ask', t, '\(question)', '--option', 'Yes', '--option', 'No', '--recommend', 'Yes', '--phone', by='agent:e2e')
        assert rc == 0, (o + err)[-300:]
        hit = []
        for k in range(20):
            items = e.rel.admin.call('GET', '/admin/api/messages').json()['items']
            hit = [m for m in items if m.get('kind') == 'request' and m.get('from') == ids[M] and '\(question)' in str(m.get('summary'))]
            if hit:
                break
            time.sleep(1)
        assert hit, 'the question is not at the relay: ' + diag()
        out = t + ' ' + hit[0]['id']
        """).split(separator: " ").map(String.init)
        guard got.count == 2, got[0].hasPrefix("t_"), got[1].hasPrefix("m_") else { XCTFail("question: \(got)"); return ("", "") }
        return (got[0], got[1])
    }

    /// The answer reached the ticket, and Management's helper went on with it by itself: its task is done, the ticket is in Review.
    private func helperGoesOn(_ ticket: String, answer: String) {
        let state = host("""
        import time
        for k in range(6):
            tick(M)
            t = n.ticket(M, '\(ticket)')
            if t['status'] == 'review':
                break
            time.sleep(2)
        tick(M)  # the pass after tells the phone
        q = t['questions'][0]
        out = json.dumps({'status': t['status'], 'answer': q.get('answer'), 'via': q.get('via'), 'done': all(c.get('done') for c in t['checklist'])})
        if t['status'] != 'review':
            out += ' ' + json.dumps({'history': [h['text'][:140] for h in t['history']][-10:], 'log': [l[:260] for l in n.log(M)][-6:]})
        """)
        XCTAssertTrue(state.contains("\"answer\": \"\(answer)\"") && state.contains("\"via\": \"phone\""), "the phone's answer is on the ticket: \(state)")
        XCTAssertTrue(state.contains("\"status\": \"review\"") && state.contains("\"done\": true"), "the helper went on after the answer: \(state)")
    }

    /// A question comes while the app is in the background: the banner, one tap to the question, one tap to answer, and the
    /// helper goes on. Then a second question, found the other way: Workspaces, Management, the ticket's row.
    /// The local relay has no way to Apple, so the harness hands the Simulator the push (simctl) in the relay's form
    /// (phone.rs push_message) with the real message's id. simctl never starts OrchNotify: its check is not covered here.
    func testAQuestionComesAsANotificationAndInTheListAndTheHelperGoesOn() {
        var app = pair("M", notify: true).app
        letPhoneIn("M")
        let run = Int(Date().timeIntervalSince1970) % 100000
        // and the person lets Management in, once per phone: until then its questions wait and do not show (ORCH-5779)
        must(app, app.buttons["room-\(ws)"], "Management in Chats"); app.buttons["room-\(ws)"].tap()
        let accept = el(app, "accept-workspace")
        must(app, accept, "Accept Management on the phone"); accept.tap()
        XCTAssertTrue(accept.waitForNonExistence(timeout: 10), "Management is accepted")

        // 1. from the notification
        XCUIDevice.shared.press(.home)
        XCTAssertTrue(app.wait(for: .runningBackground, timeout: 15) || app.state == .runningBackgroundSuspended, "the app is in the background")
        let words = "Order the pots \(run) now?"
        let first = ask("Order pots \(run)", words)
        host("""
        import subprocess
        f = str(e.tmp / 'push.json')
        key = n.ticket(M, '\(first.ticket)').get('key')
        text = (key + ' \u{00B7} ' if key else '') + '\(words)'
        open(f, 'w', encoding='utf-8').write(json.dumps({'aps': {'alert': {'title': M, 'body': text}, 'sound': 'default'},
            'workspace': ids[M], 'ticket': '\(first.ticket)', 'key': key, 'message_id': '\(first.message)'}))
        r = subprocess.run(['xcrun', 'simctl', 'push', 'booted', 'io.severin.orch', f], capture_output=True, text=True, timeout=60)
        assert r.returncode == 0, r.stderr[-300:]
        out = 'ok'
        """)
        let banner = springboard.descendants(matching: .any).matching(NSPredicate(format: "label CONTAINS %@", words)).firstMatch
        if !banner.waitForExistence(timeout: 30) { shot("fail-banner"); XCTFail("no banner. Screen: " + String(springboard.debugDescription.prefix(3000))) }
        shot("10-banner")
        banner.tap()
        XCTAssertTrue(app.wait(for: .runningForeground, timeout: 20), "the tap opens the app")
        must(app, text(app, words), "the question itself, after the tap on its notification")
        let yes = el(app, "request-option-yes")
        must(app, yes, "its Yes"); shot("11-question-from-banner")
        yes.tap()
        must(app, el(app, "request-sent"), "my answer under the question"); shot("12-answered")
        XCTAssertFalse(yes.exists, "one answer: the buttons are gone")
        helperGoesOn(first.ticket, answer: "Yes")
        must(app, text(app, "Management finished 1 task"), "the helper's result, in the same open chat", timeout: 60)
        shot("13-helper-went-on")

        // 2. from the list, the app opened by its icon
        let second = ask("Water the ferns \(run)", "Water the ferns \(run) today?")
        app.terminate()
        app = launch()
        let room = app.buttons["room-\(ws)"]
        must(app, room, "Management in Chats"); shot("14-list"); room.tap()
        let row = app.buttons["ticket-\(ws)|\(second.ticket)"]
        _ = row.waitForExistence(timeout: 30); scrollTo(app, row)
        must(app, row, "the ticket's row", timeout: 10); shot("15-ticket-row"); row.tap()
        let no = el(app, "request-option-no")
        must(app, no, "the second question's No"); no.tap()
        must(app, el(app, "request-sent"), "my second answer"); shot("16-answered-from-list")
        helperGoesOn(second.ticket, answer: "No")
    }

    /// The person gets a second workspace: the relay admin gives them the right, it shows on the phone without a new
    /// invitation, they write it, its helper answers, and each of the two chats holds its own words only.
    func testThePersonTalksToASecondWorkspace() {
        let paired = pair("M", notify: false), person = paired.person
        var app = paired.app
        letPhoneIn("M")
        let run = Int(Date().timeIntervalSince1970) % 100000
        let other = host("out = ids[F]")
        XCTAssertFalse(app.buttons["room-\(other)"].exists, "Fernscout is not on the phone yet")
        host("""
        r = e.rel.admin.call('PATCH', '/admin/api/people/\(person)', {'workspaces': {ids[M]: 'member', ids[F]: 'member'}})
        assert r.status == 200, r
        out = 'ok'
        """)
        must(app, app.buttons["room-\(other)"], "Fernscout in Chats by itself", timeout: 90)   // the lists are read once a minute while the live stream is up
        shot("20-two-workspaces")

        // write each one, starting with the new one
        func write(_ id: String, _ words: String) {
            app.terminate()
            app = launch()
            must(app, app.buttons["room-\(id)"], "workspace in Chats"); app.buttons["room-\(id)"].tap()
            let accept = el(app, "accept-workspace")   // once per workspace, on the phone
            if accept.waitForExistence(timeout: 10) { accept.tap(); _ = accept.waitForNonExistence(timeout: 10) }
            must(app, app.buttons["general-\(id)"], "General chat"); app.buttons["general-\(id)"].tap()
            type(app, "composer-field", words)
            must(app, text(app, words), "my bubble")
            XCTAssertTrue(el(app, "receipt-sent").waitForExistence(timeout: 20) || el(app, "receipt-delivered").exists, "the relay has it")
        }
        let toF = "Ferns question \(run)", toM = "Plan question \(run)"
        write(other, toF)
        letPhoneIn("F")
        host("tick(F)\nout = 'ok'")
        must(app, text(app, "Answer from Fernscout"), "Fernscout's answer in its open chat", timeout: 60); shot("21-fernscout")
        write(ws, toM)
        host("tick(M)\nout = 'ok'")
        must(app, text(app, "Answer from Management"), "Management's answer in its open chat", timeout: 60); shot("22-management")
        XCTAssertFalse(text(app, toF).exists || text(app, "Answer from Fernscout").exists, "nothing of Fernscout in Management's chat")

        // each workspace got its own words once and not the other's
        let where_ = host("""
        import glob
        def got(w, words):
            return sum(words in json.dumps(json.load(open(f)).get('body', {})) for f in glob.glob(str(e.ws(w)) + '/.orch/inbox/m_*.json'))
        out = json.dumps([got(F, '\(toF)'), got(F, '\(toM)'), got(M, '\(toM)'), got(M, '\(toF)')])
        """)
        XCTAssertEqual(where_, "[1, 0, 1, 0]", "Fernscout's words, Management's at Fernscout, Management's words, Fernscout's at Management")
    }
}
