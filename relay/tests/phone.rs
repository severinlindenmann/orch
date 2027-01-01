mod common;
use common::*;
use serde_json::json;

async fn question(t: &T, from: &Ws, text: &str, qid: &str) -> String {
    let m = json!({"schema": "orch.msg/1", "id": mid(), "from": from.id, "to": "phones", "type": "question", "ticket": "t_7k3f9q",
        "created_at": "2026-11-04T10:00:00Z", "body": {"question_id": qid, "text": text, "options": ["DATE", "TIMESTAMP"], "recommended": null}});
    let (s, v) = t.call(from, "POST", "/v1/messages", Some(m)).await;
    assert_eq!(s, 201, "{v}");
    v["id"].as_str().unwrap().to_string()
}

#[tokio::test]
async fn phone_pair_once_workspaces_and_signout() {
    let t = start().await;
    let (a, b) = (t.add_ws("A").await, t.add_ws("B").await);
    let code = t.phone_code(&[&a.id], "My iPhone").await;
    let (s, pv) = t.phone_signin(&code, json!({})).await;
    assert_eq!(s, 201, "{pv}");
    assert_eq!(pv["workspaces"], json!([{"id": a.id, "name": "A"}]));
    let (s, _) = t.phone_signin(&code, json!({})).await;
    assert_eq!(s, 400, "one use only");
    let p = phone_of(&pv);
    let (s, w) = t.phone(&p, "GET", "/v1/phone/workspaces", None).await;
    assert_eq!(s, 200);
    assert_eq!(w["items"].as_array().unwrap().len(), 1);
    assert_eq!(w["items"][0]["open_questions"], 0);
    // phone token does not work on workspace routes and vice versa
    let r = t
        .http
        .get(format!("{}/v1/whoami", t.base))
        .header("X-Orch-Workspace", &a.id)
        .header("Authorization", format!("Bearer {}", p.1))
        .send()
        .await
        .unwrap();
    assert_eq!(r.status(), 401);
    assert_eq!(
        t.phone(
            &(a.id.clone(), a.token.clone()),
            "GET",
            "/v1/phone/workspaces",
            None
        )
        .await
        .0,
        401
    );
    // may not send to B
    assert_eq!(
        t.phone(
            &p,
            "POST",
            "/v1/phone/send",
            Some(json!({"client_id": "506c7836-7437-445a-9d9b-d89cfa9280b1", "to": b.id, "text": "x"}))
        )
        .await
        .0,
        403
    );
    let (s, v) = t
        .phone(
            &p,
            "POST",
            "/v1/phone/send",
            Some(json!({"client_id": "16d0f8ca-8ef5-4fe0-85f9-a49c4b36b2f0", "to": a.id, "text": "Book the train", "ticket": null})),
        )
        .await;
    assert_eq!(s, 201, "{v}");
    let items = t.inbox(&a).await;
    // pairing sent A a refresh-hint (its phone list changed), then the phone's text
    assert_eq!(items[0]["type"], "refresh-hint");
    let m = &items[1];
    assert_eq!(
        (
            m["from"].as_str(),
            m["type"].as_str(),
            m["body"]["text"].as_str()
        ),
        (Some(p.0.as_str()), Some("text"), Some("Book the train"))
    );
    assert_eq!(t.phone(&p, "POST", "/v1/phone/signout", None).await.0, 204);
    assert_eq!(
        t.phone(&p, "GET", "/v1/phone/workspaces", None).await.0,
        401
    );
}

#[tokio::test]
async fn phone_question_push_answer_first_wins() {
    let t = start().await;
    let (a, b) = (t.add_ws("Pilatus Workspace").await, t.add_ws("Other").await);
    let p = t.pair_phone(&[&a]).await;
    let p2 = t.pair_phone(&[&a, &b]).await;
    assert_eq!(
        t.phone(
            &p,
            "POST",
            "/v1/phone/push",
            Some(json!({"apns_token": "abcdef0123000000000000000000000000000000000000000000000000000000", "sandbox": true}))
        )
        .await
        .0,
        204
    );
    let long = "x".repeat(300);
    let qid = question(&t, &a, &long, "q1").await;
    {
        let sent = t.push.sent.lock().unwrap();
        assert_eq!(sent.len(), 1);
        assert_eq!(
            (sent[0].0, sent[0].1.as_str()),
            (
                true,
                "abcdef0123000000000000000000000000000000000000000000000000000000"
            )
        );
        let pl = &sent[0].2;
        assert_eq!(pl["aps"]["alert"]["title"], "Pilatus Workspace");
        assert_eq!(pl["aps"]["alert"]["body"].as_str().unwrap().len(), 120);
        // the phone's notification extension checks the text before it is shown (ORCH-1296)
        assert_eq!(pl["aps"]["mutable-content"], 1);
        assert_eq!(
            (pl["message_id"].as_str(), pl["workspace"].as_str()),
            (Some(qid.as_str()), Some(a.id.as_str()))
        );
    }
    // a question from B is invisible to the first phone
    question(&t, &b, "other?", "q1").await;
    let (_, qs) = t.phone(&p, "GET", "/v1/phone/questions", None).await;
    assert_eq!(qs["items"].as_array().unwrap().len(), 1);
    assert_eq!(qs["items"][0]["workspace_name"], "Pilatus Workspace");
    assert_eq!(
        t.phone(&p2, "GET", "/v1/phone/questions", None).await.1["items"]
            .as_array()
            .unwrap()
            .len(),
        2
    );
    assert_eq!(
        t.phone(&p, "GET", "/v1/phone/workspaces", None).await.1["items"][0]["open_questions"],
        1
    );
    // answer
    let (s, v) = t
        .phone(
            &p,
            "POST",
            "/v1/phone/answer",
            Some(json!({"client_id": "89844c7d-c056-4358-96fa-0029ddda285e", "question_message_id": qid, "answer": "TIMESTAMP"})),
        )
        .await;
    assert_eq!(s, 201, "{v}");
    let (s, v) = t
        .phone(
            &p2,
            "POST",
            "/v1/phone/answer",
            Some(json!({"client_id": "caff3c95-72c7-41aa-9eaf-dfbdf8c28d86", "question_message_id": qid, "answer": "DATE"})),
        )
        .await;
    assert_eq!((s, v["error"].as_str()), (409, Some("already_answered")));
    assert_eq!(
        v["message"],
        "This question was already answered: TIMESTAMP."
    );
    let inbox = t.inbox(&a).await;
    let ans = inbox.iter().find(|m| m["type"] == "answer").unwrap();
    assert_eq!(ans["reply_to"], qid.as_str());
    assert_eq!(ans["ticket"], "t_7k3f9q");
    assert_eq!(ans["body"]["question_id"], "q1");
    assert_eq!(ans["body"]["answered_by"], "human:Test iPhone");
    assert_eq!(ans["from"], p.0.as_str());
    assert_eq!(
        t.phone(&p, "GET", "/v1/phone/questions", None).await.1["items"]
            .as_array()
            .unwrap()
            .len(),
        0
    );
    // answering a question of a workspace the phone cannot reach
    let bq = question(&t, &b, "again?", "q2").await;
    assert_eq!(
        t.phone(
            &p,
            "POST",
            "/v1/phone/answer",
            Some(json!({"client_id": "13ef7789-cc8e-4925-8274-ff257cda9365", "question_message_id": bq, "answer": "x"}))
        )
        .await
        .0,
        404
    );
}

/// ORCH-6954: phone codes and invitation links are gone. The admin cannot make one, and an app from before reads what
/// to do instead, whatever it sends.
#[tokio::test]
async fn phone_codes_are_gone() {
    let t = start().await;
    let a = t.add_ws("A").await;
    let person = t.add_person_on(&[&a.id]).await;
    let (s, v) = t
        .admin_json(
            "POST",
            "/admin/api/phones",
            Some(json!({"name": "P", "person": person})),
        )
        .await;
    assert_eq!(s, 405, "{v}");
    let (_, l) = t.admin_json("GET", "/admin/api/phones", None).await;
    assert_eq!(l["items"], json!([]));
    for path in ["/v1/phone/pair", "/v1/phone/invitations/redeem"] {
        for body in ["{\"code\": \"pc_AAAAAAAAAAAAAAAAAAAAAA\"}", "not json"] {
            let r = t
                .http
                .post(format!("{}{path}", t.base))
                .body(body)
                .send()
                .await
                .unwrap();
            assert_eq!(r.status(), 410, "{path}");
            let v: serde_json::Value = r.json().await.unwrap();
            assert!(v["message"].as_str().unwrap().contains("sign in"), "{v}");
        }
    }
}

/// At the start after the update: what was made for a code and never used goes, every phone in use stays.
#[tokio::test]
async fn unused_phone_codes_go_and_phones_in_use_stay() {
    let t = start().await;
    let a = t.add_ws("A").await;
    let (used, out) = (t.pair_phone(&[&a]).await, t.pair_phone(&[&a]).await);
    t.phone(&out, "POST", "/v1/phone/signout", None).await;
    {
        let c = t.app.db.lock().unwrap();
        c.execute_batch(
            "CREATE TABLE pair_codes(hash TEXT PRIMARY KEY, phone_id TEXT NOT NULL, expires_at INTEGER NOT NULL);
             INSERT INTO pair_codes VALUES('h','ph_unused0001',9999999999);
             INSERT INTO phones(id,name,workspaces,created_at,kind) VALUES('ph_unused0001','X','[]',1,'phone');
             INSERT INTO phones(id,name,workspaces,created_at,kind) VALUES('ph_unused0002','Y','[]',1,'browser');",
        )
        .unwrap();
    }
    drop(orch_relay::state::App::new(t.app.cfg.clone(), [7u8; 32], t.push.clone()).unwrap());
    let c = t.app.db.lock().unwrap();
    let left: Vec<String> = c
        .prepare("SELECT id FROM phones ORDER BY created_at, rowid")
        .unwrap()
        .query_map([], |r| r.get(0))
        .unwrap()
        .collect::<Result<_, _>>()
        .unwrap();
    assert_eq!(left, [used.0, out.0]);
    let codes: i64 = c
        .query_row(
            "SELECT COUNT(*) FROM sqlite_master WHERE name='pair_codes'",
            [],
            |r| r.get(0),
        )
        .unwrap();
    assert_eq!(codes, 0);
}

/// A phone connected with a QR code before the update (ORCH-6954) stays connected: after the relay starts again its old
/// token still works, its workspace still lists it under its person, and it gets a question and answers it.
#[tokio::test]
async fn a_phone_connected_with_a_qr_code_stays_connected_after_the_update() {
    let t = start().await;
    let a = t.add_ws("A").await;
    let p = t.pair_phone(&[&a]).await;
    let person = t.person_of(&p.0);
    {
        // what the QR code pairing left behind: its used code, and no mark of a sign-in
        let c = t.app.db.lock().unwrap();
        c.execute_batch(
            "CREATE TABLE pair_codes(hash TEXT PRIMARY KEY, phone_id TEXT NOT NULL, expires_at INTEGER NOT NULL, used INTEGER NOT NULL DEFAULT 0);",
        )
        .unwrap();
        c.execute("INSERT INTO pair_codes VALUES('h',?1,9999999999,1)", [&p.0])
            .unwrap();
        c.execute("UPDATE phones SET signed_in_gen=NULL WHERE id=?1", [&p.0])
            .unwrap();
    }

    let t = t.restart().await;

    let (s, w) = t.phone(&p, "GET", "/v1/phone/workspaces", None).await;
    assert_eq!(s, 200, "{w}");
    assert_eq!(w["items"][0]["id"], a.id.as_str());
    let (s, r) = t.call(&a, "GET", "/v1/refresh", None).await;
    assert_eq!(s, 200, "{r}");
    let listed = r["workspaces"]["phones"].as_array().unwrap();
    assert_eq!(listed.len(), 1, "{r}");
    assert_eq!(listed[0]["id"], p.0.as_str());
    assert_eq!(listed[0]["person"]["id"], person.as_str());

    let q = question(&t, &a, "Still there?", "q1").await;
    let (_, open) = t.phone(&p, "GET", "/v1/phone/questions", None).await;
    assert_eq!(open["items"].as_array().unwrap().len(), 1, "{open}");
    let (s, v) = t
        .phone(
            &p,
            "POST",
            "/v1/phone/answer",
            Some(json!({"client_id": "5b1f7c52-6a0e-4b53-9a53-0d9f2f0c7a11", "question_message_id": q, "answer": "DATE"})),
        )
        .await;
    assert_eq!(s, 201, "{v}");
    let inbox = t.inbox(&a).await;
    assert!(
        inbox
            .iter()
            .any(|m| m["type"] == "answer" && m["from"] == p.0.as_str()),
        "{inbox:?}"
    );
    let (_, open) = t.phone(&p, "GET", "/v1/phone/questions", None).await;
    assert_eq!(open["items"], json!([]), "the question does not come back");
}

#[tokio::test]
async fn phone_access_edit_and_remove_by_admin() {
    let t = start().await;
    let (a, b) = (t.add_ws("A").await, t.add_ws("B").await);
    let p = t.pair_phone(&[&a, &b]).await;
    assert_eq!(
        t.phone(&p, "GET", "/v1/phone/workspaces", None).await.1["items"]
            .as_array()
            .unwrap()
            .len(),
        2
    );
    t.set_rights(&t.person_of(&p.0), &[&a.id]).await; // ORCH-4504: rights of the phone's person
    assert_eq!(
        t.phone(&p, "GET", "/v1/phone/workspaces", None).await.1["items"]
            .as_array()
            .unwrap()
            .len(),
        1
    );
    assert_eq!(
        t.admin_json("DELETE", &format!("/admin/api/phones/{}", p.0), None)
            .await
            .0,
        204
    );
    assert_eq!(
        t.phone(&p, "GET", "/v1/phone/workspaces", None).await.0,
        401
    );
}

#[tokio::test]
async fn phone_send_validates_ticket() {
    let t = start().await;
    let a = t.add_ws("A").await;
    let p = t.pair_phone(&[&a]).await;
    for bad in ["t_x", "T_ABCDEF", "nope", "t_0123456789abcdefg"] {
        let (s, v) = t
            .phone(
                &p,
                "POST",
                "/v1/phone/send",
                Some(json!({"client_id": "ae0fc0e2-1274-4189-8a8a-81ede0473a22", "to": a.id, "text": "x", "ticket": bad})),
            )
            .await;
        assert_eq!((s, v["error"].as_str()), (422, Some("invalid")), "{bad}");
    }
    assert_eq!(
        t.phone(
            &p,
            "POST",
            "/v1/phone/send",
            Some(json!({"client_id": "ee0e9b92-1964-4cdd-91ae-0ba7baea9b67", "to": a.id, "text": "x", "ticket": "t_abc123"}))
        )
        .await
        .0,
        201
    );
}

#[tokio::test]
async fn phone_dead_apns_token_is_removed() {
    let t = start().await;
    let a = t.add_ws("A").await;
    let p = t.pair_phone(&[&a]).await;
    t.phone(
        &p,
        "POST",
        "/v1/phone/push",
        Some(json!({"apns_token": "abcdef0123000000000000000000000000000000000000000000000000000000", "sandbox": false})),
    )
    .await;
    *t.push.fail.lock().unwrap() = Some(orch_relay::push::PushError {
        message: "apns status=410 apns-id=- reason=Unregistered".into(),
        dead_token: true,
    });
    question(&t, &a, "one?", "q1").await;
    question(&t, &a, "two?", "q2").await;
    // first push failed and dropped the token; the second question sends nothing
    assert_eq!(t.push.sent.lock().unwrap().len(), 1);
}

async fn ws_text(t: &T, from: &Ws, to: &str, text: &str) -> (u16, serde_json::Value) {
    t.send(from, to, "text", json!({"text": text})).await
}

#[tokio::test]
async fn phone_reply_paired_workspace_can_send_to_its_phone() {
    let t = start().await;
    let a = t.add_ws("A").await;
    let p = t.pair_phone(&[&a]).await;
    t.phone(
        &p,
        "POST",
        "/v1/phone/push",
        Some(json!({"apns_token": "abcdef0123000000000000000000000000000000000000000000000000000000", "sandbox": true})),
    )
    .await;
    let (s, _) = t
        .phone(
            &p,
            "POST",
            "/v1/phone/send",
            Some(json!({"client_id": "e630af20-fef5-4bd5-a526-3a3c376a94c3", "to": a.id, "text": "can you answer my phone"})),
        )
        .await;
    assert_eq!(s, 201);
    // A answers the phone directly (no admin rule needed: the pairing is the rule)
    let (s, v) = ws_text(&t, &a, &p.0, "yes, I can").await;
    assert_eq!(s, 201, "{v}");
    // and to all its phones
    let (s, v) = ws_text(&t, &a, "phones", "to every phone").await;
    assert_eq!(s, 201, "{v}");
    let (s, m) = t.phone(&p, "GET", "/v1/phone/messages", None).await;
    assert_eq!(s, 200, "{m}");
    let texts: Vec<&str> = m["items"]
        .as_array()
        .unwrap()
        .iter()
        .map(|x| x["message"]["body"]["text"].as_str().unwrap())
        .collect();
    assert_eq!(
        texts,
        ["to every phone", "yes, I can", "can you answer my phone"],
        "newest first, both directions"
    );
    assert_eq!(m["items"][0]["workspace_name"], "A");
    assert_eq!(
        m["items"][2]["workspace_name"], "A",
        "own message names its workspace"
    );
    // the first text was pushed as a text push (no question message_id); the second came within 10 s
    // of it, so it is stored and readable (above) but not pushed (L2)
    let sent = t.push.sent.lock().unwrap().clone();
    assert_eq!(sent.len(), 1, "{sent:?}");
    assert_eq!(sent[0].2["type"], "text");
    assert_eq!(sent[0].2["aps"]["alert"]["body"], "yes, I can");
    assert!(sent[0].2.get("message_id").is_none());
    assert_eq!(sent[0].2["workspace"], json!(a.id));
}

#[tokio::test]
async fn phone_reply_unpaired_workspace_or_phone_is_refused_plainly() {
    let t = start().await;
    let (a, b) = (t.add_ws("A").await, t.add_ws("B").await);
    let p = t.pair_phone(&[&a]).await;
    // B is not on the phone's list
    let (s, v) = ws_text(&t, &b, &p.0, "hi").await;
    assert_eq!(s, 403, "{v}");
    let msg = v["message"].as_str().unwrap();
    assert!(msg.contains("People") && msg.contains("B"), "{msg}");
    // B's "phones" message reaches no phone of A's
    ws_text(&t, &b, "phones", "b broadcast").await;
    let (_, m) = t.phone(&p, "GET", "/v1/phone/messages", None).await;
    assert_eq!(m["items"].as_array().unwrap().len(), 0, "{m}");
    // unknown phone
    let (s, _) = ws_text(&t, &a, "ph_zzzzzzzzzz", "hi").await;
    assert_eq!(s, 403);
    // only text and questions to a phone
    let (s, v) = t
        .send(&a, &p.0, "delegate", json!({"title": "x", "text": "y"}))
        .await;
    assert_eq!(s, 403, "{v}");
    // signed out: unreachable
    t.phone(&p, "POST", "/v1/phone/signout", None).await;
    let (s, _) = ws_text(&t, &a, &p.0, "still there?").await;
    assert_eq!(s, 403);
}

#[tokio::test]
async fn phone_reply_question_to_one_phone() {
    let t = start().await;
    let a = t.add_ws("A").await;
    let (p1, p2) = (t.pair_phone(&[&a]).await, t.pair_phone(&[&a]).await);
    let m = json!({"schema": "orch.msg/1", "id": mid(), "from": a.id, "to": p1.0, "type": "question", "ticket": "t_7k3f9q",
        "created_at": "2026-11-04T10:00:00Z", "body": {"question_id": "q1", "text": "ok?", "options": ["yes", "no"], "recommended": null}});
    let (s, v) = t.call(&a, "POST", "/v1/messages", Some(m)).await;
    assert_eq!(s, 201, "{v}");
    let qid = v["id"].as_str().unwrap().to_string();
    let (_, q2) = t.phone(&p2, "GET", "/v1/phone/questions", None).await;
    assert_eq!(
        q2["items"].as_array().unwrap().len(),
        0,
        "other phone sees it"
    );
    let (_, q1) = t.phone(&p1, "GET", "/v1/phone/questions", None).await;
    assert_eq!(q1["items"][0]["message"]["id"], json!(qid));
    let (s, _) = t
        .phone(
            &p2,
            "POST",
            "/v1/phone/answer",
            Some(json!({"client_id": "e4b43c69-d851-43ff-88e6-f1f92aee9dfd", "question_message_id": qid, "answer": "no"})),
        )
        .await;
    assert_eq!(s, 404);
    let (s, _) = t
        .phone(
            &p1,
            "POST",
            "/v1/phone/answer",
            Some(json!({"client_id": "261a3f6e-b052-4009-9ff1-17f42c53e689", "question_message_id": qid, "answer": "yes"})),
        )
        .await;
    assert_eq!(s, 201);
}

#[tokio::test]
async fn phone_reply_refresh_lists_reachable_phones() {
    let t = start().await;
    let (a, b) = (t.add_ws("A").await, t.add_ws("B").await);
    let p = t.pair_phone(&[&a]).await;
    // pairing tells A to refresh
    assert!(t
        .inbox(&a)
        .await
        .iter()
        .any(|m| m["type"] == "refresh-hint"));
    let (_, snap) = t.call(&a, "GET", "/v1/refresh", None).await;
    let phones = snap["workspaces"]["phones"].as_array().unwrap();
    assert_eq!(phones.len(), 1, "{snap}");
    assert_eq!(phones[0]["id"], json!(p.0));
    assert_eq!(phones[0]["name"], "Test iPhone");
    assert_eq!(phones[0]["online"], true);
    let (_, snap) = t.call(&b, "GET", "/v1/refresh", None).await;
    assert_eq!(snap["workspaces"]["phones"], json!([]));
    // admin moves the phone to B: both get a hint, lists swap
    t.set_rights(&t.person_of(&p.0), &[&b.id]).await; // ORCH-4504: rights of the phone's person
    assert!(t
        .inbox(&b)
        .await
        .iter()
        .any(|m| m["type"] == "refresh-hint"));
    let (_, snap) = t.call(&a, "GET", "/v1/refresh", None).await;
    assert_eq!(snap["workspaces"]["phones"], json!([]));
    let (s, _) = ws_text(&t, &a, &p.0, "gone?").await;
    assert_eq!(s, 403);
    let (_, snap) = t.call(&b, "GET", "/v1/refresh", None).await;
    assert_eq!(snap["workspaces"]["phones"][0]["id"], json!(p.0));
}

#[tokio::test]
async fn phone_text_push_budget_skips_extra_pushes_but_keeps_texts() {
    let t = start().await;
    let (a, b) = (t.add_ws("A").await, t.add_ws("B").await);
    let p = t.pair_phone(&[&a, &b]).await;
    t.phone(
        &p,
        "POST",
        "/v1/phone/push",
        Some(json!({"apns_token": "abcdef0123000000000000000000000000000000000000000000000000000000", "sandbox": true})),
    )
    .await;
    for i in 0..5 {
        assert_eq!(ws_text(&t, &a, &p.0, &format!("a{i}")).await.0, 201);
    }
    // another workspace has its own budget; questions are never limited
    assert_eq!(ws_text(&t, &b, &p.0, "b0").await.0, 201);
    question(&t, &a, "q?", "q1").await;
    assert_eq!(
        t.push.sent.lock().unwrap().len(),
        3,
        "1 text from A, 1 from B, 1 question"
    );
    let (_, m) = t.phone(&p, "GET", "/v1/phone/messages", None).await;
    assert_eq!(
        m["items"].as_array().unwrap().len(),
        6,
        "every text is stored and readable"
    );
}

#[tokio::test]
async fn own_chat_text_is_stored_but_not_pushed() {
    let t = start().await;
    let a = t.add_ws("A").await;
    let p = t.pair_phone(&[&a]).await;
    t.phone(
        &p,
        "POST",
        "/v1/phone/push",
        Some(json!({"apns_token": "abcdef0123000000000000000000000000000000000000000000000000000000", "sandbox": true})),
    )
    .await;
    let chat = |by: &str, via: &str, text: &str| {
        json!({"schema": "orch.msg/1", "id": mid(), "from": a.id, "to": "phones", "type": "text",
            "created_at": "2026-11-24T10:00:00Z",
            "body": {"text": text, "general": true, "day": "2026-11-24", "by": by, "via": via}})
    };
    let (s, v) = t
        .call(
            &a,
            "POST",
            "/v1/messages",
            Some(chat("you", "dashboard", "Please check the invoice")),
        )
        .await;
    assert_eq!(s, 201, "{v}");
    assert_eq!(
        t.push.sent.lock().unwrap().len(),
        0,
        "the person's own text is not pushed"
    );
    let (s, v) = t
        .call(
            &a,
            "POST",
            "/v1/messages",
            Some(chat(&a.id, "helper", "Done, it is paid.")),
        )
        .await;
    assert_eq!(s, 201, "{v}");
    assert_eq!(
        t.push.sent.lock().unwrap().len(),
        1,
        "the helper's reply still pushes"
    );
    let (_, m) = t.phone(&p, "GET", "/v1/phone/messages", None).await;
    assert_eq!(
        m["items"].as_array().unwrap().len(),
        2,
        "both texts are stored"
    );
}

#[tokio::test]
async fn phone_broadcast_history_starts_at_pairing_and_filters_in_sql() {
    let t = start().await;
    let (a, b) = (t.add_ws("A").await, t.add_ws("B").await);
    // a broadcast from before any phone existed
    assert_eq!(ws_text(&t, &a, "phones", "old broadcast").await.0, 201);
    // stored_at has second resolution: make the old one strictly older
    t.app
        .db
        .lock()
        .unwrap()
        .execute("UPDATE messages SET stored_at=stored_at-5", [])
        .unwrap();
    let p = t.pair_phone(&[&a]).await;
    assert_eq!(ws_text(&t, &a, "phones", "new broadcast").await.0, 201);
    assert_eq!(ws_text(&t, &a, &p.0, "direct").await.0, 201);
    assert_eq!(
        ws_text(&t, &b, "phones", "from a workspace not on the list")
            .await
            .0,
        201
    );
    let (_, m) = t.phone(&p, "GET", "/v1/phone/messages", None).await;
    let texts: Vec<&str> = m["items"]
        .as_array()
        .unwrap()
        .iter()
        .map(|x| x["message"]["body"]["text"].as_str().unwrap())
        .collect();
    assert_eq!(texts, ["direct", "new broadcast"]);
    // paging by cursor still works with the SQL limit
    let (_, m) = t.phone(&p, "GET", "/v1/phone/messages?limit=1", None).await;
    assert_eq!(m["items"].as_array().unwrap().len(), 1);
    assert!(m["next"].is_string());
}

async fn ticket_text(t: &T, ws: &Ws, mid: &str, extra: serde_json::Value) {
    let mut m = json!({"schema": "orch.msg/1", "id": mid, "from": ws.id, "to": "phones", "type": "text",
        "created_at": "2026-11-06T20:14:00Z", "body": {"text": mid}});
    for (k, v) in extra.as_object().unwrap() {
        m[k] = v.clone();
    }
    let (s, v) = t.call(ws, "POST", "/v1/messages", Some(m)).await;
    assert_eq!(s, 201, "{v}");
}

#[tokio::test]
async fn phone_messages_of_one_ticket() {
    let t = start().await;
    let (a, b) = (t.add_ws("A").await, t.add_ws("B").await);
    let p = t.pair_phone(&[&a]).await;
    let phone_text = |text: &str, extra: serde_json::Value| {
        let cid = format!("{:0>8}-7437-445a-9d9b-d89cfa9280b1", text.len()); // one per text
        let mut body = json!({"to": a.id, "text": text, "client_id": cid});
        for (k, v) in extra.as_object().unwrap() {
            body[k] = v.clone();
        }
        let (t, p) = (&t, &p);
        async move {
            let (s, v) = t.phone(p, "POST", "/v1/phone/send", Some(body)).await;
            assert!(s == 200 || s == 201, "{s} {v}");
            v["id"].as_str().unwrap().to_string()
        }
    };
    // the phone's text that began this ticket (no ticket on it), and a General text the ticket later answers
    let first = phone_text("began the ticket", json!({})).await;
    let general = phone_text("general", json!({"general": true})).await;
    let _other = phone_text("another text", json!({})).await;
    ticket_text(
        &t,
        &a,
        "m_old0000000000001",
        json!({"ticket": "t_old001", "reply_to": first}),
    )
    .await;
    ticket_text(
        &t,
        &a,
        "m_old0000000000002",
        json!({"ticket": "t_old001", "reply_to": general}),
    )
    .await;
    phone_text("mine", json!({"ticket": "t_old001"})).await;
    for i in 0..3 {
        ticket_text(
            &t,
            &a,
            &format!("m_new000000000000{i}"),
            json!({"ticket": "t_new001"}),
        )
        .await;
    }
    ticket_text(&t, &b, "m_bbb0000000000001", json!({"ticket": "t_old001"})).await;

    let texts = |v: &serde_json::Value| -> Vec<String> {
        v["items"]
            .as_array()
            .unwrap()
            .iter()
            .map(|x| x["message"]["body"]["text"].as_str().unwrap().to_string())
            .collect()
    };
    let path = format!("/v1/phone/messages?workspace={}&ticket=t_old001", a.id);
    let (s, v) = t.phone(&p, "GET", &path, None).await;
    assert_eq!((s, v["ticket"].as_str()), (200, Some("t_old001")));
    assert_eq!(
        texts(&v),
        [
            "mine",
            "m_old0000000000002",
            "m_old0000000000001",
            "began the ticket"
        ]
    );
    assert!(v["next"].is_null());
    // paged by its own cursor
    let (_, one) = t.phone(&p, "GET", &format!("{path}&limit=3"), None).await;
    let next = one["next"].as_str().unwrap();
    let (_, two) = t
        .phone(&p, "GET", &format!("{path}&limit=3&after={next}"), None)
        .await;
    assert_eq!(texts(&two), ["began the ticket"]);
    // a workspace that is not on the list, a ticket without its workspace, and the list without the filter
    let (s, v) = t
        .phone(
            &p,
            "GET",
            &format!("/v1/phone/messages?workspace={}&ticket=t_old001", b.id),
            None,
        )
        .await;
    assert_eq!((s, texts(&v).len()), (200, 0));
    let (s, _) = t
        .phone(&p, "GET", "/v1/phone/messages?ticket=t_old001", None)
        .await;
    assert_eq!(s, 422);
    let (_, all) = t.phone(&p, "GET", "/v1/phone/messages", None).await;
    assert_eq!(texts(&all).len(), 9);
    assert!(all.get("ticket").is_none());
}

#[tokio::test]
async fn phone_message_queries_use_the_indexes() {
    let t = start().await;
    let c = t.app.db.lock().unwrap();
    let plan_of = |sql: &str, n: usize| -> String {
        let mut st = c.prepare(&format!("EXPLAIN QUERY PLAN {sql}")).unwrap();
        let all: Vec<rusqlite::types::Value> = vec![
            rusqlite::types::Value::Text("ph_x".into()),
            if n == 5 {
                i64::MAX.into()
            } else {
                rusqlite::types::Value::Text("[]".into())
            },
            rusqlite::types::Value::Text("[]".into()),
            0i64.into(),
            50i64.into(),
        ];
        let rows = st
            .query_map(rusqlite::params_from_iter(all.into_iter().take(n)), |r| {
                r.get::<_, String>(3)
            })
            .unwrap();
        rows.map(|r| r.unwrap()).collect::<Vec<_>>().join("\n")
    };
    for (name, plan) in [
        ("messages", plan_of(orch_relay::phone::MESSAGES_SQL, 5)),
        (
            "questions",
            plan_of(orch_relay::phone::OPEN_QUESTIONS_SQL, 2),
        ),
    ] {
        assert!(
            !plan.contains("SCAN m") && !plan.contains("SCAN messages"),
            "{name}: {plan}"
        );
        for line in plan.lines().filter(|l| l.contains("messages")) {
            assert!(
                line.contains("INDEX msg_type_") || line.contains("INDEX msg_reply"),
                "{name}: messages must be read through an index: {line}\n{plan}"
            );
            assert!(
                line.contains("from_addr=")
                    || line.contains("to_addr=")
                    || line.contains("reply_to="),
                "{name}: not just (type=?): {line}\n{plan}"
            );
        }
        // any sort is of the (small) matched rows, never of the main table
    }
    // one ticket's page reads by ticket, id and reply, never the whole table
    let mut st = c
        .prepare(&format!(
            "EXPLAIN QUERY PLAN {}",
            orch_relay::phone::TICKET_MESSAGES_SQL
        ))
        .unwrap();
    let plan = st
        .query_map(
            rusqlite::params!["[]", i64::MAX, "ws_x", 0i64, 50i64, "t_x"],
            |r| r.get::<_, String>(3),
        )
        .unwrap()
        .map(|r| r.unwrap())
        .collect::<Vec<_>>()
        .join("\n");
    assert!(plan.contains("INDEX msg_ticket"), "{plan}");
    assert!(
        !plan.contains("SCAN m") && !plan.contains("SCAN messages"),
        "{plan}"
    );
}

#[tokio::test]
async fn phone_list_with_a_workspace_twice_shows_everything_once() {
    let t = start().await;
    let a = t.add_ws("A").await;
    let p = t.pair_phone(&[&a]).await;
    // the admin saves the same workspace twice: stored once
    t.set_rights(&t.person_of(&p.0), &[&a.id, &a.id]).await; // ORCH-4504: rights of the phone's person
    let (_, l) = t.admin_json("GET", "/admin/api/phones", None).await;
    assert_eq!(l["items"][0]["workspaces"], json!([a.id]));
    // an old row with a repeat (saved before the fix) is read once too
    t.app
        .db
        .lock()
        .unwrap()
        .execute(
            "UPDATE phones SET workspaces=?2 WHERE id=?1",
            rusqlite::params![p.0, json!([a.id, a.id]).to_string()],
        )
        .unwrap();
    question(&t, &a, "q?", "q1").await;
    assert_eq!(ws_text(&t, &a, &p.0, "hi").await.0, 201);
    assert_eq!(
        t.phone(&p, "GET", "/v1/phone/questions", None).await.1["items"]
            .as_array()
            .unwrap()
            .len(),
        1
    );
    assert_eq!(
        t.phone(&p, "GET", "/v1/phone/messages", None).await.1["items"]
            .as_array()
            .unwrap()
            .len(),
        1
    );
    assert_eq!(
        t.phone(&p, "GET", "/v1/phone/workspaces", None).await.1["items"]
            .as_array()
            .unwrap()
            .len(),
        1
    );
}

async fn upd(
    t: &T,
    from: &Ws,
    to: &str,
    ticket: &str,
    kind: &str,
    title: Option<&str>,
    text: &str,
) -> (u16, serde_json::Value) {
    let mut u = json!({"kind": kind});
    if let Some(t) = title {
        u["title"] = t.into();
    }
    let m = json!({"schema": "orch.msg/1", "id": mid(), "from": from.id, "to": to, "type": "text",
        "created_at": "2026-11-05T10:00:00Z", "ticket": ticket, "body": {"text": text, "update": u}});
    t.call(from, "POST", "/v1/messages", Some(m)).await
}

async fn push_on(t: &T, p: &(String, String)) {
    t.phone(
        p,
        "POST",
        "/v1/phone/push",
        Some(json!({"apns_token": "abcdef0123000000000000000000000000000000000000000000000000000000", "sandbox": true})),
    )
    .await;
}

#[tokio::test]
async fn phone_updates_push_only_result_question_failure_stopped() {
    let t = start().await;
    let a = t.add_ws("A").await;
    let p = t.pair_phone(&[&a]).await;
    push_on(&t, &p).await;
    for k in ["ack", "working", "note"] {
        assert_eq!(
            upd(&t, &a, &p.0, "t_aaaaaa", k, Some("Invoice"), "x")
                .await
                .0,
            201
        );
    }
    assert_eq!(t.push.sent.lock().unwrap().len(), 0, "quiet kinds");
    assert_eq!(
        upd(
            &t,
            &a,
            &p.0,
            "t_aaaaaa",
            "result",
            Some("Invoice export"),
            "Done.\nmore"
        )
        .await
        .0,
        201
    );
    {
        let sent = t.push.sent.lock().unwrap();
        assert_eq!(sent.len(), 1, "quiet kinds did not use up the budget");
        assert_eq!(sent[0].2["aps"]["alert"]["body"], "Invoice export: Done.");
    }
    // a finished ticket never uses up the budget of a plain text (ORCH-5808); a second plain text within 10 s is
    // over that budget: stored, not pushed
    assert_eq!(ws_text(&t, &a, &p.0, "hello").await.0, 201);
    assert_eq!(t.push.sent.lock().unwrap().len(), 2);
    assert_eq!(ws_text(&t, &a, &p.0, "again").await.0, 201);
    assert_eq!(t.push.sent.lock().unwrap().len(), 2);
}

#[tokio::test]
async fn phone_updates_grouped_per_ticket_and_one_ticket_paged() {
    let t = start().await;
    let (a, b) = (t.add_ws("A").await, t.add_ws("B").await);
    let p = t.pair_phone(&[&a, &b]).await;
    ws_text(&t, &a, &p.0, "plain, not an update").await;
    let mut ids = vec![];
    for (i, k) in ["ack", "working", "result"].iter().enumerate() {
        let (s, v) = upd(&t, &a, &p.0, "t_aaaaaa", k, Some("One"), &format!("n{i}")).await;
        assert_eq!(s, 201);
        ids.push(v["id"].as_str().unwrap().to_string());
    }
    upd(&t, &a, "phones", "t_bbbbbb", "ack", None, "got it").await;
    upd(
        &t,
        &b,
        &p.0,
        "t_aaaaaa",
        "note",
        None,
        "same ticket id, other ws",
    )
    .await;
    let (s, g) = t.phone(&p, "GET", "/v1/phone/updates", None).await;
    assert_eq!(s, 200, "{g}");
    let items = g["items"].as_array().unwrap();
    assert_eq!(items.len(), 3, "one per (workspace, ticket)");
    assert_eq!(g["next"], json!(null));
    assert_eq!(items[0]["workspace"], json!(b.id));
    assert_eq!(items[0]["workspace_name"], "B");
    assert_eq!(items[2]["id"], json!(ids[2]), "newest of A/t_aaaaaa");
    assert_eq!(items[2]["kind"], "result");
    assert_eq!(items[2]["title"], "One");
    assert_eq!(items[1]["title"], json!(null));
    // title falls back to the newest update that has one
    upd(&t, &a, &p.0, "t_cccccc", "ack", Some("Older title"), "a").await;
    upd(&t, &a, &p.0, "t_cccccc", "result", None, "b").await;
    let (_, g2) = t.phone(&p, "GET", "/v1/phone/updates", None).await;
    assert_eq!(g2["items"][0]["kind"], "result");
    assert_eq!(g2["items"][0]["title"], "Older title");
    // narrowed by workspace
    let (_, g) = t
        .phone(
            &p,
            "GET",
            &format!("/v1/phone/updates?workspace={}", b.id),
            None,
        )
        .await;
    assert_eq!(g["items"].as_array().unwrap().len(), 1);
    // one ticket, paged 2 + 1
    let base = format!(
        "/v1/phone/updates?workspace={}&ticket=t_aaaaaa&limit=2",
        a.id
    );
    let (_, p1) = t.phone(&p, "GET", &base, None).await;
    let i1: Vec<_> = p1["items"]
        .as_array()
        .unwrap()
        .iter()
        .map(|i| i["id"].clone())
        .collect();
    assert_eq!(i1, vec![json!(ids[2]), json!(ids[1])]);
    assert_eq!(p1["next"], json!(ids[1]));
    let (_, p2) = t
        .phone(&p, "GET", &format!("{base}&after={}", ids[1]), None)
        .await;
    assert_eq!(p2["items"].as_array().unwrap().len(), 1);
    assert_eq!(p2["items"][0]["id"], json!(ids[0]));
    assert_eq!(p2["items"][0]["reply_to"], json!(null));
    assert_eq!(p2["next"], json!(null));
    // errors
    let (s, _) = t
        .phone(&p, "GET", "/v1/phone/updates?ticket=t_aaaaaa", None)
        .await;
    assert_eq!(s, 422, "ticket without workspace");
    let (s, _) = t
        .phone(&p, "GET", &format!("{base}&after=m_doesnotexist0000"), None)
        .await;
    assert_eq!(s, 422, "after not in the view");
    // an `after` from another ticket is not in this view either
    let (_, o) = t
        .phone(
            &p,
            "GET",
            &format!("/v1/phone/updates?workspace={}&ticket=t_bbbbbb", a.id),
            None,
        )
        .await;
    let other = o["items"][0]["id"].as_str().unwrap().to_string();
    let (s, _) = t
        .phone(&p, "GET", &format!("{base}&after={other}"), None)
        .await;
    assert_eq!(s, 422);
}

#[tokio::test]
async fn phone_updates_hide_unlisted_workspaces_like_unknown_ones() {
    let t = start().await;
    let (a, b) = (t.add_ws("A").await, t.add_ws("B").await);
    let p = t.pair_phone(&[&a]).await;
    upd(&t, &a, &p.0, "t_aaaaaa", "result", Some("T"), "x").await;
    let q = format!("/v1/phone/updates?workspace={}&ticket=t_aaaaaa", b.id);
    let unknown = "/v1/phone/updates?workspace=ws_unknown0000&ticket=t_aaaaaa";
    let (s1, v1) = t.phone(&p, "GET", &q, None).await;
    let (s2, v2) = t.phone(&p, "GET", unknown, None).await;
    assert_eq!((s1, &v1), (200, &json!({"items": [], "next": null})));
    assert_eq!((s2, v2), (200, v1));
    // removed from the list at read time: disappears at once
    t.set_rights(&t.person_of(&p.0), &[&b.id]).await; // ORCH-4504: rights of the phone's person
    let (_, g) = t.phone(&p, "GET", "/v1/phone/updates", None).await;
    assert_eq!(g["items"], json!([]));
    // no token, no view
    let r = t
        .http
        .get(format!("{}/v1/phone/updates", t.base))
        .send()
        .await
        .unwrap();
    assert_eq!(r.status(), 401);
}

#[tokio::test]
async fn phone_updates_title_rule_is_enforced() {
    let t = start().await;
    let a = t.add_ws("A").await;
    let p = t.pair_phone(&[&a]).await;
    let nfd = "Cafe\u{301}"; // not NFC
    for bad in [
        nfd,
        "   ",
        "two\nlines",
        "zero\u{200b}width",
        "bidi\u{202e}x",
        "zalgo\u{301}\u{302}\u{303}",
        "x\u{fe0f}",
    ] {
        let (s, v) = upd(&t, &a, &p.0, "t_aaaaaa", "note", Some(bad), "x").await;
        assert_eq!(s, 422, "{bad:?}: {v}");
    }
    let long = "x".repeat(121);
    assert_eq!(
        upd(&t, &a, &p.0, "t_aaaaaa", "note", Some(&long), "x")
            .await
            .0,
        422
    );
    assert_eq!(
        upd(
            &t,
            &a,
            &p.0,
            "t_aaaaaa",
            "note",
            Some("Caf\u{e9} Rechnung \u{1f4c4}"),
            "x"
        )
        .await
        .0,
        201
    );
}

#[tokio::test]
async fn phone_updates_scan_is_capped_per_request() {
    let t = start().await;
    // more texts than a workspace may send in a minute (ORCH-4843)
    t.app
        .sends_per_minute
        .store(u32::MAX, std::sync::atomic::Ordering::Relaxed);
    let a = t.add_ws("A").await;
    let p = t.pair_phone(&[&a]).await;
    let (s, old) = upd(&t, &a, &p.0, "t_aaaaaa", "result", Some("Old"), "old").await;
    assert_eq!(s, 201);
    let (_, newer) = upd(&t, &a, &p.0, "t_aaaaaa", "note", Some("Old"), "newer").await;
    for i in 0..2100 {
        assert_eq!(ws_text(&t, &a, &p.0, &format!("n{i}")).await.0, 201);
    }
    // the two updates lie beyond 2000 newer rows: the request stops at the cap instead of walking them
    let (s, g) = t.phone(&p, "GET", "/v1/phone/updates", None).await;
    assert_eq!((s, &g["items"]), (200, &json!([])));
    // `after` is resolved in SQL: the page after `newer` is found without walking the newer rows
    let q = format!(
        "/v1/phone/updates?workspace={}&ticket=t_aaaaaa&after={}",
        a.id,
        newer["id"].as_str().unwrap()
    );
    let (s, v) = t.phone(&p, "GET", &q, None).await;
    assert_eq!(s, 200, "{v}");
    assert_eq!(v["items"][0]["id"], old["id"]);
}

#[tokio::test]
async fn phone_can_is_scoped_to_pairing_and_returned_by_patch() {
    let t = start().await;
    let (ws1, ws2) = (t.add_ws("One").await, t.add_ws("Two").await);
    let a = t.pair_phone(&[&ws1]).await;
    let b = t.pair_phone(&[&ws2]).await;
    let can = json!({"chat": true, "files": true, "tasks": true});
    let denied = json!({"chat": false, "files": false, "tasks": false});
    for (phone, own, other) in [(&a, &ws1, &ws2), (&b, &ws2, &ws1)] {
        let (status, listing) = t.phone(phone, "GET", "/v1/phone/workspaces", None).await;
        assert_eq!(status, 200);
        assert_eq!(listing["items"].as_array().unwrap().len(), 1);
        assert_eq!(listing["items"][0]["id"], own.id);
        assert_eq!(listing["items"][0]["can"], can);
        let (status, item) = t
            .phone(
                phone,
                "PATCH",
                &format!("/v1/phone/workspaces/{}", own.id),
                Some(json!({"muted_until": "forever"})),
            )
            .await;
        assert_eq!(status, 200);
        assert_eq!(item["can"], can);
        for (target, expected) in [(own, 201), (other, 403)] {
            let (status, body) = t
                .phone(
                    phone,
                    "POST",
                    "/v1/phone/send",
                    Some(json!({"to": target.id, "text": "hello"})),
                )
                .await;
            assert_eq!(status, expected, "{body}");
        }
        let c = t.app.db.lock().unwrap();
        assert_eq!(
            orch_relay::store::phone_can(&c, &phone.0, &other.id),
            denied
        );
        assert_eq!(
            orch_relay::store::phone_can(&c, &phone.0, "ws_missing001"),
            denied
        );
    }
    // A stale pairing entry still cannot grant access to a workspace that no longer exists.
    let c = t.app.db.lock().unwrap();
    c.execute("DELETE FROM workspaces WHERE id=?1", [&ws1.id])
        .unwrap();
    assert_eq!(orch_relay::store::phone_can(&c, &a.0, &ws1.id), denied);
    assert_eq!(orch_relay::store::phone_can(&c, &b.0, &ws2.id), can);
}

fn vector(name: &str) -> serde_json::Value {
    let p = format!("{}/../contracts/vectors/{name}", env!("CARGO_MANIFEST_DIR"));
    serde_json::from_str(&std::fs::read_to_string(p).unwrap()).unwrap()
}

/// contracts/vectors/phone-can-v1.json replayed (R9.4): the relay's listing has every field of the paired-phone
/// case and the very same `can`, never one of the refused shapes.
#[tokio::test]
async fn phone_can_vector_matches_the_listing() {
    let vec = vector("phone-can-v1.json");
    let cases = vec["workspaces"].as_array().unwrap();
    let paired =
        &cases.iter().find(|c| c["name"] == "paired-phone").unwrap()["response"]["items"][0];
    let t = start().await;
    let ws = t.add_ws("Pilatus").await;
    let p = t.pair_phone(&[&ws]).await;
    let (status, listing) = t.phone(&p, "GET", "/v1/phone/workspaces", None).await;
    assert_eq!(status, 200, "{listing}");
    let item = &listing["items"][0];
    for k in paired.as_object().unwrap().keys() {
        assert!(item.get(k).is_some(), "{k} missing in {item}");
    }
    assert!(listing.get("next").is_some(), "{listing}");
    assert_eq!(item["can"], paired["can"]);
    for c in cases.iter().filter(|c| c["ok"] == false) {
        let bad = &c["response"]["items"][0];
        assert_ne!(item["can"], bad["can"], "{}", c["name"]);
    }
}

/// contracts/vectors/proposal-question-v1.json replayed (R9.4): every `valid` message is taken (201), every
/// `invalid` one refused (422). Ids are made fresh per case; `from` is the test workspace.
#[tokio::test]
async fn proposal_question_vector_valid_taken_invalid_refused() {
    let vec = vector("proposal-question-v1.json");
    let t = start().await;
    let a = t.add_ws("Pilatus").await;
    let _p = t.pair_phone(&[&a]).await;
    for (set, want) in [("valid", 201), ("invalid", 422)] {
        for c in vec[set].as_array().unwrap() {
            let m = &c["message"];
            let own = m["id"].as_str().unwrap();
            let text = serde_json::to_string(m).unwrap().replace(own, &mid());
            let mut m: serde_json::Value = serde_json::from_str(&text).unwrap();
            m["from"] = json!(a.id);
            let (s, v) = t.call(&a, "POST", "/v1/messages", Some(m)).await;
            assert_eq!(s, want, "{set} {}: {v}", c["name"]);
        }
    }
}

#[tokio::test]
async fn phone_send_is_refused_after_the_workspace_is_deleted() {
    let t = start().await;
    let ws1 = t.add_ws("One").await;
    let a = t.pair_phone(&[&ws1]).await;
    let send = json!({"to": ws1.id, "text": "hello"});
    let (status, body) = t
        .phone(&a, "POST", "/v1/phone/send", Some(send.clone()))
        .await;
    assert_eq!(status, 201, "{body}");
    {
        let c = t.app.db.lock().unwrap();
        c.execute("DELETE FROM workspaces WHERE id=?1", [&ws1.id])
            .unwrap();
    }
    let (status, body) = t.phone(&a, "POST", "/v1/phone/send", Some(send)).await;
    assert_eq!(status, 403, "{body}");
}

#[tokio::test]
async fn review_question_is_stored_listed_and_answerable_but_not_pushed() {
    let t = start().await;
    let a = t.add_ws("A").await;
    let p = t.pair_phone(&[&a]).await;
    push_on(&t, &p).await;
    let m = json!({"schema": "orch.msg/1", "id": mid(), "from": a.id, "to": "phones", "type": "question", "ticket": "t_7k3f9q",
        "created_at": "2026-11-09T10:00:00Z", "body": {"question_id": "review-1", "text": "Is this done?",
        "options": ["accept", "changes"], "recommended": null, "review": true}});
    let (s, v) = t.call(&a, "POST", "/v1/messages", Some(m)).await;
    assert_eq!(s, 201, "{v}");
    assert_eq!(
        t.push.sent.lock().unwrap().len(),
        0,
        "no push for a review question"
    );
    let (_, qs) = t.phone(&p, "GET", "/v1/phone/questions", None).await;
    assert_eq!(qs["items"].as_array().unwrap().len(), 1);
    assert_eq!(qs["items"][0]["message"]["body"]["review"], true);
    // a normal question is still pushed
    question(&t, &a, "DATE?", "q1").await;
    assert_eq!(t.push.sent.lock().unwrap().len(), 1);
}

#[tokio::test]
async fn review_marker_needs_the_review_format() {
    let t = start().await;
    let a = t.add_ws("A").await;
    let _p = t.pair_phone(&[&a]).await;
    for (qid, opts, extra) in [
        ("q1", json!(["accept", "changes"]), json!({})),
        ("review-1", json!(["DATE", "TIMESTAMP"]), json!({})),
        ("review-x", json!(["accept", "changes"]), json!({})),
        (
            "review-1",
            json!(["accept", "changes"]),
            json!({"scope": "x"}),
        ),
    ] {
        let mut body = json!({"question_id": qid, "text": "Is this done?", "options": opts, "recommended": null, "review": true});
        if let Some(sc) = extra.get("scope") {
            body["scope"] = sc.clone();
        }
        let m = json!({"schema": "orch.msg/1", "id": mid(), "from": a.id, "to": "phones", "type": "question", "ticket": "t_7k3f9q",
            "created_at": "2026-11-09T10:00:00Z", "body": body});
        let (s, v) = t.call(&a, "POST", "/v1/messages", Some(m)).await;
        assert_eq!(s, 422, "{qid}: {v}");
    }
}

fn proposal_msg(
    from: &str,
    id: &str,
    qid: &str,
    opts: serde_json::Value,
    extra: serde_json::Value,
) -> serde_json::Value {
    let mut body = json!({"question_id": qid, "title": "Rename field X", "text": "Ready. Shall I make this a ticket?",
        "options": opts, "recommended": null, "proposal": "make_ticket"});
    for (k, v) in extra.as_object().cloned().unwrap_or_default() {
        body[k] = v;
    }
    json!({"schema": "orch.msg/1", "id": id, "from": from, "to": "phones", "type": "question",
        "created_at": "2026-11-09T10:00:00Z", "body": body})
}

#[tokio::test]
async fn proposal_question_is_pushed_ticketless_and_answerable() {
    let t = start().await;
    let a = t.add_ws("A").await;
    let p = t.pair_phone(&[&a]).await;
    push_on(&t, &p).await;
    let id = mid();
    let m = proposal_msg(
        &a.id,
        &id,
        &format!("proposal-{id}"),
        json!(["make", "not_now"]),
        json!({"when": "2026-12-01"}),
    );
    let (s, v) = t.call(&a, "POST", "/v1/messages", Some(m)).await;
    assert_eq!(s, 201, "{v}");
    assert_eq!(
        t.push.sent.lock().unwrap().len(),
        1,
        "pushed like a normal reply"
    );
    let (_, qs) = t.phone(&p, "GET", "/v1/phone/questions", None).await;
    assert_eq!(qs["items"][0]["message"]["body"]["proposal"], "make_ticket");
    let (s, v) = t
        .phone(
            &p,
            "POST",
            "/v1/phone/answer",
            Some(json!({"client_id": "89844c7d-c056-4358-96fa-0029ddda285e", "question_message_id": id, "answer": "make"})),
        )
        .await;
    assert_eq!(s, 201, "{v}");
    // the relay-built answer has no ticket and the copied question_id; a second phone answer is refused
    let inbox = t.inbox(&a).await;
    let ans = inbox
        .iter()
        .find(|m| m["type"] == "answer")
        .unwrap()
        .clone();
    assert!(ans.get("ticket").is_none_or(|x| x.is_null()), "{ans}");
    assert_eq!(ans["body"]["question_id"], format!("proposal-{id}"));
    let (s, v) = t
        .phone(
            &p,
            "POST",
            "/v1/phone/answer",
            Some(json!({"client_id": "caff3c95-72c7-41aa-9eaf-dfbdf8c28d86", "question_message_id": id, "answer": "not_now"})),
        )
        .await;
    assert_eq!((s, v["error"].as_str()), (409, Some("already_answered")));
}

#[tokio::test]
async fn a_workspace_cannot_answer_a_proposal() {
    let t = start().await;
    let a = t.add_ws("A").await;
    let b = t.add_ws("B").await;
    let _p = t.pair_phone(&[&a]).await;
    let id = mid();
    let m = proposal_msg(
        &a.id,
        &id,
        &format!("proposal-{id}"),
        json!(["make", "not_now"]),
        json!({}),
    );
    assert_eq!(t.call(&a, "POST", "/v1/messages", Some(m)).await.0, 201);
    let ans = json!({"schema": "orch.msg/1", "id": mid(), "from": b.id, "to": a.id, "type": "answer", "reply_to": id,
        "created_at": "2026-11-09T10:00:00Z", "body": {"question_id": format!("proposal-{id}"), "answer": "make", "answered_by": "human:x"}});
    let (s, v) = t.call(&b, "POST", "/v1/messages", Some(ans)).await;
    // B neither sent nor got it: as an unknown id (ORCH-4843)
    assert_eq!(s, 404, "{v}");
}

#[tokio::test]
async fn proposal_marker_needs_the_proposal_format() {
    let t = start().await;
    let a = t.add_ws("A").await;
    let _p = t.pair_phone(&[&a]).await;
    let long = "x".repeat(121);
    for case in 0..9 {
        let id = mid();
        let own = format!("proposal-{id}");
        let mut m = proposal_msg(&a.id, &id, &own, json!(["make", "not_now"]), json!({}));
        match case {
            0 => m["body"]["options"] = json!(["make", "not now"]),
            1 => m["body"]["question_id"] = json!(format!("proposal-{}", mid())),
            2 => m["body"]["proposal"] = json!("delete_all"),
            3 => m["body"]["title"] = json!(long),
            4 => m["ticket"] = json!("t_7k3f9q"),
            5 => m["body"]["scope"] = json!("x"),
            6 => m["body"]["proposal"] = json!(null),
            7 => m["body"]["proposal"] = json!(""),
            _ => {
                // the id prefix without the marker
                m["body"].as_object_mut().unwrap().remove("proposal");
            }
        }
        let (s, v) = t.call(&a, "POST", "/v1/messages", Some(m)).await;
        assert_eq!(s, 422, "case {case}: {v}");
    }
}

#[tokio::test]
async fn a_refused_message_id_can_be_used_again_for_the_plain_text() {
    let t = start().await;
    let a = t.add_ws("A").await;
    let _p = t.pair_phone(&[&a]).await;
    let id = mid();
    let mut bad = proposal_msg(
        &a.id,
        &id,
        &format!("proposal-{id}"),
        json!(["make", "not_now"]),
        json!({}),
    );
    bad["body"]["proposal"] = json!("delete_all");
    assert_eq!(t.call(&a, "POST", "/v1/messages", Some(bad)).await.0, 422);
    let text = json!({"schema": "orch.msg/1", "id": id, "from": a.id, "to": "phones", "type": "text",
        "created_at": "2026-11-09T10:00:00Z", "body": {"text": "Ready. Shall I make this a ticket?", "general": true}});
    let (s, v) = t.call(&a, "POST", "/v1/messages", Some(text)).await;
    assert_eq!(s, 201, "{v}");
}

/// ORCH-1162: a workspace cuts a lost phone. `DELETE /v1/phones/<ph_id>` takes the calling workspace off that
/// phone's list: the phone sees none of its questions or texts any more (old ones included) and can't send to it;
/// the phone's other workspaces are untouched. Another workspace, an unknown phone and a second call get the same
/// 404 (no phone id is confirmed); a phone token is refused.
#[tokio::test]
async fn a_workspace_can_take_itself_off_a_phones_list() {
    let t = start().await;
    let (a, b, other) = (
        t.add_ws("A").await,
        t.add_ws("B").await,
        t.add_ws("C").await,
    );
    let p = t.pair_phone(&[&a, &b]).await;
    question(&t, &a, "From A?", "q1").await;
    question(&t, &b, "From B?", "q1").await;
    let (s, v) = t
        .send(&a, "phones", "text", json!({"text": "hello from A"}))
        .await;
    assert_eq!(s, 201, "{v}");
    assert_eq!(question_senders(&t, &p).await.len(), 2);
    let (_, msgs) = t.phone(&p, "GET", "/v1/phone/messages", None).await;
    assert!(
        msgs["items"]
            .as_array()
            .unwrap()
            .iter()
            .any(|m| m["message"]["from"] == a.id),
        "A's text is there before: {msgs}"
    );
    t.app
        .db
        .lock()
        .unwrap()
        .execute("DELETE FROM messages WHERE type='refresh-hint'", [])
        .unwrap();
    let path = format!("/v1/phones/{}", p.0);

    assert_eq!(
        t.call(&other, "DELETE", &path, None).await.0,
        404,
        "a workspace not on the list"
    );
    assert_eq!(
        t.call(&a, "DELETE", "/v1/phones/ph_unknown0001", None)
            .await
            .0,
        404
    );
    assert_eq!(
        t.phone(&p, "DELETE", &path, None).await.0,
        401,
        "a phone token is no workspace"
    );

    assert_eq!(t.call(&a, "DELETE", &path, None).await.0, 204);
    // ORCH-4504: a phone reaches what its person may, so a drop only sticks when the person loses the right
    t.set_rights(&t.person_of(&p.0), &[&b.id]).await;
    assert_eq!(
        question_senders(&t, &p).await,
        vec![b.id.clone()],
        "only B's question is left"
    );
    let (_, msgs) = t.phone(&p, "GET", "/v1/phone/messages", None).await;
    assert!(
        msgs["items"]
            .as_array()
            .unwrap()
            .iter()
            .all(|m| m["message"]["from"] != a.id),
        "A's old text is gone too: {msgs}"
    );
    let (_, ws) = t.phone(&p, "GET", "/v1/phone/workspaces", None).await;
    let ids: Vec<_> = ws["items"]
        .as_array()
        .unwrap()
        .iter()
        .map(|w| w["id"].clone())
        .collect();
    assert_eq!(ids, vec![json!(b.id)]);
    let (s, _) = t
        .phone(
            &p,
            "POST",
            "/v1/phone/send",
            Some(json!({"to": a.id, "text": "still here?"})),
        )
        .await;
    assert_eq!(s, 403, "the phone can't send to A any more");
    assert!(
        t.inbox(&a)
            .await
            .iter()
            .any(|m| m["type"] == "refresh-hint"),
        "A refreshes its phone list"
    );
    assert_eq!(
        t.call(&a, "DELETE", &path, None).await.0,
        404,
        "a second call: already off"
    );
}

async fn question_senders(t: &T, p: &(String, String)) -> Vec<String> {
    t.phone(p, "GET", "/v1/phone/questions", None).await.1["items"]
        .as_array()
        .unwrap()
        .iter()
        .map(|i| i["message"]["from"].as_str().unwrap().to_string())
        .collect()
}

/// ORCH-2846: each workspace card says which of the phone's other workspaces may be added to a chat it hosts:
/// only those the admin lets text it both ways (pair rules), never a one-way rule, an unlinked one or one not on
/// the phone's list.
#[tokio::test]
async fn workspaces_say_who_each_one_talks_with() {
    let t = start().await;
    let (a, b, c, d) = (
        t.add_ws("Pilatus").await,
        t.add_ws("Sales").await,
        t.add_ws("Bank").await,
        t.add_ws("Home").await,
    );
    let off = t.add_ws("Elsewhere").await;
    t.rules(json!([
        rule(&a, &b, [true, false, false, false]),
        rule(&b, &a, [true, false, false, false]),
        rule(&a, &c, [true, true, true, true]), // one way only
        rule(&a, &d, [true, false, false, false]),
        rule(&d, &a, [true, false, false, false]),
        rule(&a, &off, [true, false, false, false]),
        rule(&off, &a, [true, false, false, false]),
    ]))
    .await;
    t.app
        .db
        .lock()
        .unwrap()
        .execute("UPDATE workspaces SET unlinked_at=1 WHERE id=?1", [&d.id])
        .unwrap();
    let p = t.pair_phone(&[&a, &b, &c, &d]).await;
    let (s, v) = t.phone(&p, "GET", "/v1/phone/workspaces", None).await;
    assert_eq!(s, 200, "{v}");
    let talks = |id: &str| {
        v["items"]
            .as_array()
            .unwrap()
            .iter()
            .find(|w| w["id"] == id)
            .map(|w| w["talks_with"].clone())
    };
    assert_eq!(talks(&a.id), Some(json!([b.id])), "{v}");
    assert_eq!(talks(&b.id), Some(json!([a.id])), "{v}");
    assert_eq!(talks(&c.id), Some(json!([])), "one way is not enough: {v}");
}

/// ORCH-3727: a push to Apple that stalls never holds up the workspace's send; the message is stored and the
/// reply comes at once. Two phones are pushed at the same time, not one after the other.
#[tokio::test]
async fn a_stalled_push_does_not_hold_up_the_send() {
    let t = start().await;
    let a = t.add_ws("A").await;
    for (i, p) in [t.pair_phone(&[&a]).await, t.pair_phone(&[&a]).await]
        .iter()
        .enumerate()
    {
        let tok = format!("abcdef012{i}{}", "0".repeat(54));
        let (s, v) = t
            .phone(
                p,
                "POST",
                "/v1/phone/push",
                Some(json!({"apns_token": tok, "sandbox": true})),
            )
            .await;
        assert_eq!(s, 204, "{v}");
    }
    *t.push.delay.lock().unwrap() = Some(std::time::Duration::from_secs(60));
    let started = std::time::Instant::now();
    question(&t, &a, "still there?", "q1").await; // stored: 201
    assert!(
        started.elapsed() < std::time::Duration::from_secs(2),
        "the send waited {:?} for the push",
        started.elapsed()
    );
    assert_eq!(
        t.push.sent.lock().unwrap().len(),
        2,
        "both phones pushed at once"
    );
}
