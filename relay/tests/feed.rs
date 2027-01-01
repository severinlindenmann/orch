//! Relay fan-out over HTTP (message-standard.md §12; ORCH-2829 S3, ORCH-2830 S4): one stored row per message, one
//! feed per device (phones and browsers), relay-settled answers and decisions (first wins, owner overrides, nothing
//! moves back), read marks per reader, the live stream with resume, and the auth around all of it.
mod common;
use base64::engine::general_purpose::URL_SAFE_NO_PAD;
use base64::Engine;
use common::*;
use ed25519_dalek::{Signer, SigningKey};
use futures_util::StreamExt;
use orch_relay::msgsig;
use orch_relay::msgv2::ms_params_sha;
use serde_json::{json, Value};

const AT: &str = "2026-12-02T09:00:00Z";
const CONV: &str = "c_secondserver0001";

struct Dev {
    id: String,
    token: String,
    sk: Option<SigningKey>,
}

impl Dev {
    fn auth(&self) -> (String, String) {
        (self.id.clone(), self.token.clone())
    }
}

/// The admin adds a device (`phone` or `browser`), it pairs, with its own key when `seed` is given.
async fn device(t: &T, ws: &[&Ws], kind: &str, seed: Option<u8>) -> Dev {
    let ids: Vec<&str> = ws.iter().map(|w| w.id.as_str()).collect();
    let (s, v) = t
        .phone_code(&ids, json!({"name": format!("My {kind}"), "kind": "phone"}))
        .await;
    assert_eq!(s, 201, "{v}");
    let code = v["link"]
        .as_str()
        .unwrap()
        .split("code=")
        .nth(1)
        .unwrap()
        .to_string();
    let sk = seed.map(|n| SigningKey::from_bytes(&[n; 32]));
    let mut body = json!({"code": code, "name": "dev"});
    if let Some(sk) = &sk {
        body["public_key"] = URL_SAFE_NO_PAD.encode(sk.verifying_key().to_bytes()).into();
    }
    let r = t
        .http
        .post(format!("{}/v1/phone/pair", t.base))
        .json(&body)
        .send()
        .await
        .unwrap();
    assert_eq!(r.status(), 201);
    let v: Value = r.json().await.unwrap();
    if kind == "browser" {
        t.as_old_browser(v["phone_id"].as_str().unwrap());
    }
    Dev {
        id: v["phone_id"].as_str().unwrap().into(),
        token: v["token"].as_str().unwrap().into(),
        sk,
    }
}

fn envelope(sk: &SigningKey, m: &Value) -> Value {
    let signed = serde_json::to_vec(m).unwrap();
    let sig = sk.sign(&msgsig::signature_input("msg", &signed));
    json!({"sig_v": 1, "key_id": msgsig::key_id(&sk.verifying_key().to_bytes()),
        "signed": URL_SAFE_NO_PAD.encode(&signed), "sig": URL_SAFE_NO_PAD.encode(sig.to_bytes())})
}

/// A device write, signed with its own key.
async fn dsend(t: &T, d: &Dev, m: &Value) -> (u16, Value) {
    let mut body = m.clone();
    if let Some(sk) = &d.sk {
        body["envelope"] = envelope(sk, m);
    }
    t.phone(&d.auth(), "POST", "/v1/feed/messages", Some(body))
        .await
}

async fn feed(t: &T, d: &Dev, q: &str) -> Value {
    let (s, v) = t
        .phone(&d.auth(), "GET", &format!("/v1/feed{q}"), None)
        .await;
    assert_eq!(s, 200, "{v}");
    v
}

fn ids(v: &Value) -> Vec<String> {
    v["items"]
        .as_array()
        .unwrap()
        .iter()
        .map(|i| i["message"]["id"].as_str().unwrap().to_string())
        .collect()
}

fn v2(from: &str, to: &str, kind: &str, subtype: &str, extra: Value) -> Value {
    let mut m = json!({"schema": "orch.msg/2", "id": mid(), "from": from, "to": to, "chat": CONV,
        "created_at": AT, "kind": kind, "subtype": subtype});
    for (k, v) in extra.as_object().unwrap() {
        m[k] = v.clone();
    }
    m
}

fn note(from: &Ws, seq: i64) -> Value {
    v2(
        &from.id,
        "person",
        "message",
        "note",
        json!({"summary": format!("Line {seq}"), "seq": seq}),
    )
}

fn request(from: &Ws) -> Value {
    v2(
        &from.id,
        "person",
        "request",
        "question",
        json!({"summary": "Plan ready. Start work?", "seq": 1,
        "request": {"options": [{"id": "start", "label": "Start work"}, {"id": "change", "label": "Change"}],
            "respondents": ["human:owner"], "question_id": "q1"}}),
    )
}

fn answer(d: &Dev, ws: &Ws, item: &Value, opt: &str, cid: &str) -> Value {
    v2(
        &d.id,
        &ws.id,
        "message",
        "answer",
        json!({"reply_to": item["id"], "summary": "Start work",
        "answer": {"option": opt, "label": "Start work", "client_id": cid}}),
    )
}

fn read(d: &str, ws: &str, chat: &str, upto: i64, reader: &str) -> Value {
    let mut m = v2(
        d,
        ws,
        "state",
        "read",
        json!({"state": {"reader": reader, "read_up_to": upto, "at": AT}}),
    );
    m["chat"] = chat.into();
    m
}

async fn post(t: &T, w: &Ws, m: &Value) -> (u16, Value) {
    t.call(w, "POST", "/v1/messages", Some(m.clone())).await
}

fn owner_state(w: &Ws, of: &Value, value: &str, rev: i64) -> Value {
    v2(
        &w.id,
        "person",
        "state",
        "item",
        json!({"reply_to": of["id"],
        "state": {"of": of["id"], "value": value, "where": "workspace", "by": "human:workspace", "rev": rev, "at": AT}}),
    )
}

#[tokio::test]
async fn one_row_reaches_every_device_of_the_person_in_store_order() {
    let t = start().await;
    let a = t.add_ws("Orch Dev").await;
    let fern = t.add_ws("Fernscout").await;
    let phone = device(&t, &[&a], "phone", None).await;
    let browser = device(&t, &[&a], "browser", Some(2)).await;
    let other = device(&t, &[&fern], "phone", None).await;
    let mut sent = vec![];
    for n in 1..=3 {
        let m = note(&a, n);
        let (s, v) = post(&t, &a, &m).await;
        assert_eq!(s, 201, "{v}");
        sent.push(m["id"].as_str().unwrap().to_string());
    }
    // stored once each
    let rows: i64 = t
        .app
        .db
        .lock()
        .unwrap()
        .query_row(
            "SELECT COUNT(*) FROM messages WHERE to_addr='person'",
            [],
            |r| r.get(0),
        )
        .unwrap();
    assert_eq!(rows, 3);
    for d in [&phone, &browser] {
        let p1 = feed(&t, d, "?limit=2").await;
        assert_eq!(ids(&p1), sent[..2].to_vec());
        assert_eq!(p1["more"], true);
        assert_eq!(p1["items"][0]["workspace_name"], "Orch Dev");
        assert_eq!(p1["items"][0]["from_name"], "Orch Dev");
        assert_eq!(p1["items"][0]["message"]["via"]["by"], "workspace");
        let p2 = feed(&t, d, &format!("?after={}", p1["next"].as_str().unwrap())).await;
        assert_eq!(ids(&p2), sent[2..].to_vec());
        assert_eq!(p2["more"], false);
        let end = feed(&t, d, &format!("?after={}", p2["next"].as_str().unwrap())).await;
        assert_eq!(end["items"], json!([]));
        assert_eq!(end["next"], Value::Null);
    }
    // another person's device sees nothing of it, and the sender's own inbox stays empty (its dashboard has it)
    assert_eq!(ids(&feed(&t, &other, "").await), Vec::<String>::new());
    assert!(v2_inbox(&t, &a).await.is_empty());
    // a bad cursor
    let (s, _) = t
        .phone(&phone.auth(), "GET", "/v1/feed?after=@@", None)
        .await;
    assert_eq!(s, 422);
    // a device paired later sees only rows stored since
    let late = device(&t, &[&a], "phone", None).await;
    t.app
        .db
        .lock()
        .unwrap()
        .execute(
            "UPDATE phones SET paired_at=paired_at+10 WHERE id=?1",
            [&late.id],
        )
        .unwrap();
    assert!(ids(&feed(&t, &late, "").await).is_empty());
}

/// ORCH-6634: a new person's first device read "Nothing waits for you" while questions stood open.
#[tokio::test]
async fn a_new_device_gets_the_questions_still_open_and_their_pictures_and_nothing_else_from_before(
) {
    let t = start().await;
    let a = t.add_ws("Studio").await;
    let fern = t.add_ws("Fernscout").await;
    let first = device(&t, &[&a], "phone", None).await;
    let (s, up) = t.call(&a, "POST", "/v1/blobs", None).await;
    assert_eq!(s, 201, "{up}");
    let blob = up["blob_id"].as_str().unwrap().to_string();
    let with_picture = |mut m: Value| {
        m["attachments"] = json!([{"kind": "file", "id": blob, "name": "lamp.jpg",
            "size": up["size"], "sha256": up["sha256"]}]);
        m
    };
    let (open, settled, later) = (with_picture(request(&a)), request(&a), request(&a));
    let (foreign, old_path) = (request(&fern), request(&a));
    for (w, m) in [
        (&a, note(&a, 1)),
        (&a, open.clone()),
        (&a, settled.clone()),
        (&a, later.clone()),
        (&a, old_path.clone()),
        (&fern, foreign),
    ] {
        let (s, v) = post(&t, w, &m).await;
        assert_eq!(s, 201, "{v}");
    }
    let (s, v) = post(&t, &a, &owner_state(&a, &settled, "answered", 1)).await;
    assert_eq!(s, 201, "{v}");
    // read is not settled: it still waits
    let (s, v) = post(&t, &a, &owner_state(&a, &later, "read", 1)).await;
    assert_eq!(s, 201, "{v}");
    {
        // all of it an hour ago
        let c = t.app.db.lock().unwrap();
        c.execute("UPDATE messages SET stored_at=stored_at-3600", [])
            .unwrap();
        c.execute("UPDATE item_state SET at='2026-01-01T00:00:00Z'", [])
            .unwrap();
    }
    // answered by the old path, which kept no item state: settled all the same
    t.app
        .db
        .lock()
        .unwrap()
        .execute(
            "UPDATE messages SET type='m2:message:answer', reply_to=?1 WHERE seq=(SELECT MIN(seq) FROM messages)",
            [old_path["id"].as_str().unwrap()],
        )
        .unwrap();
    let new = device(&t, &[&a], "phone", Some(7)).await;
    let id = |m: &Value| m["id"].as_str().unwrap().to_string();
    assert_eq!(ids(&feed(&t, &new, "").await), [id(&open), id(&later)]);
    let page = feed(&t, &new, "?limit=1").await;
    assert_eq!((ids(&page), &page["more"]), (vec![id(&open)], &json!(true)));
    let path = format!("/v1/phone/blobs/{blob}");
    assert_eq!(
        raw_status(&t, ("X-Orch-Phone", &new.id, &new.token), &path).await,
        200,
        "the picture of an open question"
    );
    // answered now: the question stays with its state, so a state never stands alone
    let mut st = owner_state(&a, &open, "answered", 1);
    st["state"]["at"] = orch_relay::util::fmt_time(orch_relay::util::now() + 5).into();
    let (s, v) = post(&t, &a, &st).await;
    assert_eq!(s, 201, "{v}");
    assert_eq!(
        ids(&feed(&t, &new, "").await),
        [id(&open), id(&later), id(&st)]
    );
    // a device of another workspace's person sees none of it, nor the picture
    let other = device(&t, &[&fern], "phone", None).await;
    assert_eq!(ids(&feed(&t, &other, "").await).len(), 1);
    assert_eq!(
        raw_status(&t, ("X-Orch-Phone", &other.id, &other.token), &path).await,
        404
    );
    // the right to the workspace taken away: nothing, as for every row
    t.set_rights(&t.person_of(&new.id), &[&fern.id]).await;
    assert!(!ids(&feed(&t, &new, "").await).contains(&id(&later)));
    drop(first);
}

#[tokio::test]
async fn a_device_reads_only_its_own_feed() {
    let t = start().await;
    let a = t.add_ws("Orch Dev").await;
    let fern = t.add_ws("Fernscout").await;
    let mine = device(&t, &[&a], "phone", None).await;
    let theirs = device(&t, &[&fern], "phone", None).await;
    post(&t, &a, &note(&a, 1)).await;
    // another device's id with its own token, no token, a workspace token: refused
    let (s, _) = t
        .phone(
            &(mine.id.clone(), theirs.token.clone()),
            "GET",
            "/v1/feed",
            None,
        )
        .await;
    assert_eq!(s, 401);
    let r = t
        .http
        .get(format!("{}/v1/feed", t.base))
        .send()
        .await
        .unwrap();
    assert_eq!(r.status(), 401);
    let (s, _) = t.call(&a, "GET", "/v1/feed", None).await;
    assert_eq!(s, 401);
    // a page on another site cannot use a device token (origin rule)
    let r = t
        .http
        .get(format!("{}/v1/feed", t.base))
        .header("Origin", "https://evil.example")
        .header("X-Orch-Phone", &mine.id)
        .header("Authorization", format!("Bearer {}", mine.token))
        .send()
        .await
        .unwrap();
    assert_eq!(r.status(), 403);
    let r = t
        .http
        .get(format!("{}/v1/feed", t.base))
        .header("Origin", "https://relay.test")
        .header("X-Orch-Phone", &mine.id)
        .header("Authorization", format!("Bearer {}", mine.token))
        .send()
        .await
        .unwrap();
    assert_eq!(r.status(), 200);
    // the list is read at read time: dropping the workspace hides its rows at once
    assert_eq!(ids(&feed(&t, &mine, "").await).len(), 1);
    t.set_rights(&t.person_of(&mine.id), &[&fern.id]).await; // ORCH-4504: rights of the phone's person
    assert!(ids(&feed(&t, &mine, "").await).is_empty());
}

/// ORCH-6736: a group's lines go to `person`, and the reply to a group names one of them. Refused, nothing written in
/// the web app or on the phone reached a group.
#[tokio::test]
async fn a_text_may_name_a_line_the_workspace_sent_to_the_person() {
    let t = start().await;
    let a = t.add_ws("Orch Dev").await;
    let fern = t.add_ws("Fernscout").await;
    let mine = device(&t, &[&a, &fern], "phone", None).await;
    let theirs = device(&t, &[&fern], "phone", None).await;
    t.rules(json!([rule(&a, &fern, [true, false, false, false])]))
        .await;
    let line = note(&a, 1);
    assert_eq!(post(&t, &a, &line).await.0, 201);
    let mut between = note(&a, 2);
    between["to"] = json!(fern.id); // a line between two workspaces is not the person's to name
    assert_eq!(post(&t, &a, &between).await.0, 201);
    let ask = request(&a);
    assert_eq!(post(&t, &a, &ask).await.0, 201);
    let say = |d: &Dev, to: &Ws, id: &Value, n: u8| {
        let who = (d.id.clone(), d.token.clone());
        let body = json!({"to": to.id, "client_id": format!("3d2c1b0a-9e8f-4a7b-8c6d-5e4f3a2b1c0{n}"),
            "ticket": "t_abc123", "text": "On my way", "reply_to": id});
        let t = &t;
        async move { t.phone(&who, "POST", "/v1/phone/send", Some(body)).await }
    };
    let (s, sent) = say(&mine, &a, &line["id"], 1).await;
    assert_eq!(s, 201, "{sent}");
    let got = t.inbox(&a).await;
    let m = got
        .iter()
        .find(|m| m["id"] == sent["id"])
        .expect("in the inbox");
    assert_eq!(m["reply_to"], line["id"]);
    // not another workspace's line, not one between workspaces, not a question, not an unknown id
    assert_eq!(say(&mine, &fern, &line["id"], 2).await.0, 422);
    assert_eq!(say(&mine, &a, &between["id"], 3).await.0, 422);
    assert_eq!(say(&mine, &a, &ask["id"], 4).await.0, 422);
    assert_eq!(say(&mine, &a, &json!("m_aaaaaaaaaaaaaaaa"), 5).await.0, 422);
    // a device without the workspace on its list may not write there at all
    assert_eq!(say(&theirs, &a, &line["id"], 6).await.0, 403);
}

/// ORCH-5034: nothing is stored for an unlinked workspace (ORCH-2798), so a device's answer to its request is
/// refused: not stored, not settled.
#[tokio::test]
async fn an_unlinked_workspace_gets_no_answer_from_a_device() {
    let t = start().await;
    let a = t.add_ws("Orch Dev").await;
    let phone = device(&t, &[&a], "phone", Some(1)).await;
    let q = request(&a);
    assert_eq!(post(&t, &a, &q).await.0, 201);
    // what the idle sweep does to a workspace that stayed silent past its limit
    t.app
        .db
        .lock()
        .unwrap()
        .execute(
            "UPDATE workspaces SET token_hash='', unlinked_at=1, idle_warned_at=NULL WHERE id=?1",
            [&a.id],
        )
        .unwrap();
    let to_a = || -> i64 {
        let c = t.app.db.lock().unwrap();
        c.query_row(
            "SELECT COUNT(*) FROM messages WHERE to_addr=?1",
            [&a.id],
            |r| r.get(0),
        )
        .unwrap()
    };
    let before = to_a();
    let (s, v) = dsend(
        &t,
        &phone,
        &answer(
            &phone,
            &a,
            &q,
            "start",
            "0b0c3f5e-6f3a-4d2b-9c41-2f0a8e7d6c5b",
        ),
    )
    .await;
    assert_eq!(s, 403, "{v}");
    assert!(v.to_string().contains("unlinked"), "{v}");
    assert_eq!(to_a(), before, "nothing is stored for it");
    let settled: i64 = t
        .app
        .db
        .lock()
        .unwrap()
        .query_row("SELECT COUNT(*) FROM item_state", [], |r| r.get(0))
        .unwrap();
    assert_eq!(settled, 0, "nothing is settled");
}

#[tokio::test]
async fn the_relay_settles_at_once_and_fans_out_first_wins() {
    let t = start().await;
    let a = t.add_ws("Orch Dev").await;
    let phone = device(&t, &[&a], "phone", Some(1)).await;
    let browser = device(&t, &[&a], "browser", Some(2)).await;
    let q = request(&a);
    assert_eq!(post(&t, &a, &q).await.0, 201);
    let first = answer(
        &browser,
        &a,
        &q,
        "start",
        "11111111-1111-4111-8111-111111111111",
    );
    let (s, v) = dsend(&t, &browser, &first).await;
    assert_eq!(s, 201, "{v}");
    assert_eq!(v["settled"]["value"], "answered");
    assert_eq!(v["settled"]["rev"], 1);
    assert_eq!(v["settled"]["where"], "browser");
    // the phone comes second
    let (s, v) = dsend(
        &t,
        &phone,
        &answer(
            &phone,
            &a,
            &q,
            "change",
            "22222222-2222-4222-8222-222222222222",
        ),
    )
    .await;
    assert_eq!(s, 409, "{v}");
    assert_eq!(v["error"], "already_answered");
    assert_eq!(v["settled"]["where"], "browser");
    // a retry of the winner: the first result again; other content under its client id: conflict
    let (s, v) = dsend(&t, &browser, &first).await;
    assert_eq!(s, 200, "{v}");
    assert_eq!(v["duplicate"], true);
    let mut other = first.clone();
    other["id"] = mid().into();
    other["answer"]["option"] = "change".into();
    assert_eq!(dsend(&t, &browser, &other).await.0, 409);
    // the owner's inbox: the signed answer (for its re-check) and the relay's state, labelled by `relay`
    let inbox = t.inbox(&a).await;
    let ans = inbox
        .iter()
        .find(|m| m["subtype"] == "answer")
        .expect("answer in the owner's inbox");
    assert!(ans["envelope"]["sig"].is_string());
    assert_eq!(ans["answer"]["by"], format!("human:{}", browser.id));
    assert_eq!(ans["via"]["verified"], true);
    let st = inbox
        .iter()
        .find(|m| m["kind"] == "state")
        .expect("relay state in the owner's inbox");
    assert_eq!(st["from"], a.id);
    assert_eq!(st["relay"]["settled"], true);
    assert_eq!(st["state"]["value"], "answered");
    assert_eq!(st["state"]["by"], format!("human:{}", browser.id));
    // every device of the person sees the answer and the settled state
    for d in [&phone, &browser] {
        let f = feed(&t, d, "").await;
        let kinds: Vec<String> = f["items"]
            .as_array()
            .unwrap()
            .iter()
            .map(|i| {
                format!(
                    "{}:{}",
                    i["message"]["kind"].as_str().unwrap(),
                    i["message"]["subtype"].as_str().unwrap()
                )
            })
            .collect();
        assert_eq!(kinds, ["request:question", "message:answer", "state:item"]);
    }
}

#[tokio::test]
async fn a_race_of_devices_settles_exactly_once() {
    let t = start().await;
    let a = t.add_ws("Orch Dev").await;
    let mut devs = vec![];
    for n in 0..6u8 {
        devs.push(
            device(
                &t,
                &[&a],
                if n % 2 == 0 { "phone" } else { "browser" },
                Some(10 + n),
            )
            .await,
        );
    }
    let q = request(&a);
    assert_eq!(post(&t, &a, &q).await.0, 201);
    let auths: Vec<(String, String)> = devs.iter().map(Dev::auth).collect();
    let writes: Vec<_> = devs
        .iter()
        .zip(&auths)
        .enumerate()
        .map(|(i, (d, au))| {
            let m = answer(
                d,
                &a,
                &q,
                "start",
                &format!("33333333-3333-4333-8333-33333333333{i}"),
            );
            let mut body = m.clone();
            body["envelope"] = envelope(d.sk.as_ref().unwrap(), &m);
            t.phone(au, "POST", "/v1/feed/messages", Some(body))
        })
        .collect();
    let got = futures_util::future::join_all(writes).await;
    let won = got.iter().filter(|(s, _)| *s == 201).count();
    let lost = got
        .iter()
        .filter(|(s, v)| *s == 409 && v["error"] == "already_answered")
        .count();
    assert_eq!((won, lost), (1, 5), "{got:?}");
    let states: i64 = t
        .app
        .db
        .lock()
        .unwrap()
        .query_row(
            "SELECT COUNT(*) FROM messages WHERE type='m2:state:item'",
            [],
            |r| r.get(0),
        )
        .unwrap();
    assert_eq!(states, 1);
}

#[tokio::test]
async fn the_owner_overrides_with_a_higher_rev_and_nothing_moves_back() {
    let t = start().await;
    let a = t.add_ws("Orch Dev").await;
    let phone = device(&t, &[&a], "phone", Some(1)).await;
    let q = request(&a);
    post(&t, &a, &q).await;
    assert_eq!(
        dsend(
            &t,
            &phone,
            &answer(
                &phone,
                &a,
                &q,
                "start",
                "44444444-4444-4444-8444-444444444444"
            )
        )
        .await
        .0,
        201
    );
    // the same rev as the relay's: refused, the owner must go above it
    let (s, v) = post(&t, &a, &owner_state(&a, &q, "expired", 1)).await;
    assert_eq!(s, 409, "{v}");
    // the owner's check disagreed: its own value with a higher rev wins and is fanned out
    let over = owner_state(&a, &q, "expired", 2);
    let (s, v) = post(&t, &a, &over).await;
    assert_eq!(s, 201, "{v}");
    let f = feed(&t, &phone, "").await;
    let last = f["items"].as_array().unwrap().last().unwrap();
    assert_eq!(last["message"]["id"], over["id"]);
    assert!(last["message"].get("relay").is_none());
    // never back to open, never over the owner's settled value
    assert_eq!(post(&t, &a, &owner_state(&a, &q, "open", 3)).await.0, 409);
    let (s, v) = dsend(
        &t,
        &phone,
        &answer(
            &phone,
            &a,
            &q,
            "change",
            "55555555-5555-4555-8555-555555555555",
        ),
    )
    .await;
    assert_eq!(s, 409, "{v}");
    assert_eq!(v["settled"]["value"], "expired");
    // only the item's owner writes its state; for a workspace that never had the item it does not exist (ORCH-4843)
    let b = t.add_ws("Other").await;
    let mut st = owner_state(&b, &q, "answered", 9);
    st["chat"] = "c_otherchat0000001".into();
    let (s, v) = post(&t, &b, &st).await;
    assert_eq!(s, 404, "{v}");
}

#[tokio::test]
async fn a_command_decided_in_the_browser_reaches_both_workspaces() {
    let t = start().await;
    let a = t.add_ws("Orch Dev").await;
    let mgmt = t.add_ws("Management").await;
    t.rules(json!([
        rule(&mgmt, &a, [true, false, true, true]),
        rule(&a, &mgmt, [true, false, false, false])
    ]))
    .await;
    let (s, v) = t
        .call(
            &a,
            "PATCH",
            "/v1/me",
            Some(json!({"msg": {"versions": [1, 2], "actions": ["make_ticket", "start_ticket"]}})),
        )
        .await;
    assert_eq!(s, 200, "{v}");
    let browser = device(&t, &[&a], "browser", Some(2)).await;
    let mut cmd = v2(
        &mgmt.id,
        &a.id,
        "command",
        "start_ticket",
        json!({"summary": "Management asks to start: Test",
        "command": {"target": a.id, "title": "Test", "task": "Run the test", "limits": {"money": false}}}),
    );
    let sha = ms_params_sha(&cmd);
    cmd["command"]["params_sha256"] = sha.clone().into();
    let (s, v) = post(&t, &mgmt, &cmd).await;
    assert_eq!(s, 201, "{v}");
    // the card shows on the target's devices, naming who asks (ORCH-2854) even when the sender is not on the
    // device's list
    let card = feed(&t, &browser, "").await;
    assert_eq!(ids(&card), vec![cmd["id"].as_str().unwrap().to_string()]);
    assert_eq!(card["items"][0]["workspace_name"], "Orch Dev");
    assert_eq!(card["items"][0]["from_name"], "Management");
    let dec = |choice: &str, cid: &str| {
        v2(
            &browser.id,
            &a.id,
            "message",
            "decision",
            json!({"reply_to": cmd["id"],
        "summary": "Allowed once", "decision": {"choice": choice, "params_sha256": sha, "client_id": cid}}),
        )
    };
    let (s, v) = dsend(
        &t,
        &browser,
        &dec("allow_once", "66666666-6666-4666-8666-666666666666"),
    )
    .await;
    assert_eq!(s, 201, "{v}");
    assert_eq!(v["settled"]["value"], "allowed");
    let (s, v) = dsend(
        &t,
        &browser,
        &dec("no", "77777777-7777-4777-8777-777777777777"),
    )
    .await;
    assert_eq!((s, v["error"].as_str()), (409, Some("already_decided")));
    // a device's own write names no sender workspace
    let all = feed(&t, &browser, "").await;
    let mine: Vec<&Value> = all["items"]
        .as_array()
        .unwrap()
        .iter()
        .filter(|i| i["message"]["from"] == browser.id.as_str())
        .collect();
    assert!(!mine.is_empty(), "{all}");
    assert!(mine.iter().all(|i| i.get("from_name").is_none()), "{all}");
    // the relay's state goes to the owner (target) and the command's sender
    for w in [&a, &mgmt] {
        let inbox = t.inbox(w).await;
        assert!(
            inbox.iter().any(|m| m["kind"] == "state"
                && m["relay"]["settled"] == true
                && m["state"]["value"] == "allowed"),
            "{}: {inbox:?}",
            w.id
        );
    }
}

#[tokio::test]
async fn device_writes_are_signed_by_the_devices_own_key() {
    let t = start().await;
    let a = t.add_ws("Orch Dev").await;
    let fern = t.add_ws("Fernscout").await;
    let nokey = device(&t, &[&a], "browser", None).await;
    let keyed = device(&t, &[&a], "browser", Some(3)).await;
    let q = request(&a);
    post(&t, &a, &q).await;
    // read-only device
    let (s, v) = dsend(
        &t,
        &nokey,
        &answer(
            &nokey,
            &a,
            &q,
            "start",
            "88888888-8888-4888-8888-888888888888",
        ),
    )
    .await;
    assert_eq!((s, v["error"].as_str()), (403, Some("no_key")), "{v}");
    let m = answer(
        &keyed,
        &a,
        &q,
        "start",
        "99999999-9999-4999-8999-999999999999",
    );
    // no envelope, another key, other words than signed
    let (s, v) = t
        .phone(&keyed.auth(), "POST", "/v1/feed/messages", Some(m.clone()))
        .await;
    assert_eq!((s, v["error"].as_str()), (422, Some("bad_signature")));
    let mut body = m.clone();
    body["envelope"] = envelope(&SigningKey::from_bytes(&[99; 32]), &m);
    let (s, v) = t
        .phone(&keyed.auth(), "POST", "/v1/feed/messages", Some(body))
        .await;
    assert_eq!((s, v["error"].as_str()), (422, Some("bad_signature")));
    let mut body = m.clone();
    body["envelope"] = envelope(keyed.sk.as_ref().unwrap(), &m);
    body["answer"]["option"] = "change".into();
    let (s, v) = t
        .phone(&keyed.auth(), "POST", "/v1/feed/messages", Some(body))
        .await;
    assert_eq!((s, v["error"].as_str()), (422, Some("signed_mismatch")));
    // provenance is the relay's alone, from every sender
    for bad in [json!({"settled": true, "at": AT})] {
        let mut m2 = m.clone();
        m2["relay"] = bad.clone();
        assert_eq!(dsend(&t, &keyed, &m2).await.0, 422);
        let mut n = note(&a, 1);
        n["relay"] = bad.clone();
        assert_eq!(post(&t, &a, &n).await.0, 422);
        let mut old = n.clone();
        old["to"] = fern.id.clone().into();
        assert_eq!(post(&t, &a, &old).await.0, 422);
    }
    // a workspace not on the list; to person from a device
    let mut far = m.clone();
    far["to"] = fern.id.clone().into();
    assert_eq!(dsend(&t, &keyed, &far).await.0, 403);
    let mut person = m.clone();
    person["to"] = "person".into();
    assert_eq!(dsend(&t, &keyed, &person).await.0, 422);
    // a request one workspace sent to another is not the device's to answer
    t.rules(json!([
        rule(&a, &fern, [true, false, false, false]),
        rule(&fern, &a, [true, false, false, false])
    ]))
    .await;
    let (s, v) = t
        .call(
            &fern,
            "PATCH",
            "/v1/me",
            Some(json!({"msg": {"versions": [1, 2]}})),
        )
        .await;
    assert_eq!(s, 200, "{v}");
    let mut between = request(&a);
    between["to"] = fern.id.clone().into();
    assert_eq!(post(&t, &a, &between).await.0, 201);
    let (s, v) = dsend(
        &t,
        &keyed,
        &answer(
            &keyed,
            &a,
            &between,
            "start",
            "abababab-abab-4bab-8bab-abababababab",
        ),
    )
    .await;
    assert_eq!(s, 403, "{v}");
    // the honest write still works
    assert_eq!(dsend(&t, &keyed, &m).await.0, 201);
}

#[tokio::test]
async fn read_marks_belong_to_the_signed_in_reader() {
    let t = start().await;
    let a = t.add_ws("Orch Dev").await;
    let fern = t.add_ws("Fernscout").await;
    let phone = device(&t, &[&a], "phone", Some(1)).await;
    let browser = device(&t, &[&a], "browser", Some(2)).await;
    let outsider = device(&t, &[&fern], "phone", Some(4)).await;
    for n in 1..=3 {
        post(&t, &a, &note(&a, n)).await;
    }
    let (s, v) = dsend(
        &t,
        &phone,
        &read(&phone.id, &a.id, CONV, 2, "human:someone_else"),
    )
    .await;
    assert_eq!((s, v["read_up_to"].as_i64()), (201, Some(2)), "{v}");
    // lower: kept; beyond the last line: refused
    let (s, v) = dsend(
        &t,
        &phone,
        &read(&phone.id, &a.id, CONV, 1, "human:whoever"),
    )
    .await;
    assert_eq!((s, v["kept"].as_bool()), (200, Some(true)), "{v}");
    assert_eq!(
        dsend(
            &t,
            &phone,
            &read(&phone.id, &a.id, CONV, 9, "human:whoever")
        )
        .await
        .0,
        422
    );
    // the browser is its own reader: a lower mark still moves
    assert_eq!(
        dsend(
            &t,
            &browser,
            &read(&browser.id, &a.id, CONV, 1, "human:whoever")
        )
        .await
        .0,
        201
    );
    // the workspace moves only its dashboard's mark
    assert_eq!(
        post(&t, &a, &read(&a.id, "person", CONV, 3, "human:workspace"))
            .await
            .0,
        201
    );
    assert_eq!(
        post(
            &t,
            &a,
            &read(&a.id, "person", CONV, 3, &format!("human:{}", phone.id))
        )
        .await
        .0,
        403
    );
    let marks: Vec<(String, i64)> = {
        let c = t.app.db.lock().unwrap();
        let mut st = c
            .prepare("SELECT reader, read_up_to FROM read_marks ORDER BY reader")
            .unwrap();
        st.query_map([], |r| Ok((r.get(0)?, r.get(1)?)))
            .unwrap()
            .map(Result::unwrap)
            .collect()
    };
    let mut want = vec![
        (format!("human:{}", browser.id), 1),
        (format!("human:{}", phone.id), 2),
        (format!("{}/human:workspace", a.id), 3),
    ];
    want.sort();
    assert_eq!(marks, want);
    // the stored mark names the device's person, whatever it wrote, and reaches the other devices
    let f = feed(&t, &browser, "").await;
    let reads: Vec<&Value> = f["items"]
        .as_array()
        .unwrap()
        .iter()
        .filter(|i| i["message"]["subtype"] == "read")
        .map(|i| &i["message"])
        .collect();
    assert_eq!(reads.len(), 3);
    assert_eq!(reads[0]["state"]["reader"], format!("human:{}", phone.id));
    // an unknown chat, and a chat of a workspace not on the device's list
    assert_eq!(
        dsend(
            &t,
            &phone,
            &read(&phone.id, &a.id, "c_unknownchat00001", 1, "human:whoever")
        )
        .await
        .0,
        404
    );
    let mut far = read(&outsider.id, &fern.id, CONV, 1, "human:whoever");
    far["to"] = fern.id.clone().into();
    assert_eq!(dsend(&t, &outsider, &far).await.0, 403);
}

/// ORCH-3140: a chat nobody registered is each workspace's own. Another workspace that writes rows under the same
/// chat id joins nothing: its `seq` never counts for the first one's marks, and many of them push nobody out.
#[tokio::test]
async fn rows_of_other_workspaces_under_the_same_chat_id_change_nothing() {
    let t = start().await;
    let a = t.add_ws("Orch Dev").await;
    let phone = device(&t, &[&a], "phone", Some(1)).await;
    for n in 1..=3 {
        post(&t, &a, &note(&a, n)).await;
    }
    let mut others = vec![];
    for n in 0..17 {
        let w = t.add_ws(&format!("Other {n}")).await;
        assert_eq!(post(&t, &w, &note(&w, 50)).await.0, 201);
        others.push(w);
    }
    // the first workspace and its phone are still in their chat, and its last line is still 3
    let mark = |upto| read(&phone.id, &a.id, CONV, upto, "human:x");
    assert_eq!(dsend(&t, &phone, &mark(9)).await.0, 422);
    assert_eq!(dsend(&t, &phone, &mark(3)).await.0, 201);
    let ws_mark = |w: &Ws, upto| read(&w.id, "person", CONV, upto, "human:workspace");
    assert_eq!(post(&t, &a, &ws_mark(&a, 9)).await.0, 422);
    assert_eq!(post(&t, &a, &ws_mark(&a, 3)).await.0, 201);
    // another one marks only its own rows
    let o = &others[0];
    assert_eq!(post(&t, o, &ws_mark(o, 50)).await.0, 201);
    assert_eq!(post(&t, o, &ws_mark(o, 51)).await.0, 422);
    // a device of another workspace reads none of it; a workspace with no row there is not in the chat
    let far = device(&t, &[o], "phone", Some(2)).await;
    assert_eq!(
        dsend(&t, &far, &read(&far.id, &a.id, CONV, 1, "human:x"))
            .await
            .0,
        403
    );
    let late = t.add_ws("Late").await;
    assert_eq!(post(&t, &late, &ws_mark(&late, 1)).await.0, 403);
}

/// ORCH-3140: the older route takes no envelope, so a device with a key gets nothing through it with its token
/// alone; a device paired before keys keeps it.
#[tokio::test]
async fn the_older_unsigned_route_refuses_a_device_that_has_a_key() {
    let t = start().await;
    let a = t.add_ws("Orch Dev").await;
    let keyed = device(&t, &[&a], "phone", Some(1)).await;
    let old = device(&t, &[&a], "phone", None).await;
    for n in 1..=2 {
        post(&t, &a, &note(&a, n)).await;
    }
    let mark = |d: &Dev| read(&d.id, &a.id, CONV, 1, "human:x");
    let (s, v) = t
        .phone(
            &keyed.auth(),
            "POST",
            "/v1/phone/messages",
            Some(mark(&keyed)),
        )
        .await;
    assert_eq!((s, v["error"].as_str()), (403, Some("not_allowed")), "{v}");
    assert!(
        v["message"].as_str().unwrap().contains("/v1/feed/messages"),
        "{v}"
    );
    let stored: i64 = t
        .app
        .db
        .lock()
        .unwrap()
        .query_row(
            "SELECT COUNT(*) FROM messages WHERE from_addr=?1",
            [&keyed.id],
            |r| r.get(0),
        )
        .unwrap();
    assert_eq!(stored, 0);
    // signed, the same mark is taken
    assert_eq!(dsend(&t, &keyed, &mark(&keyed)).await.0, 201);
    let (s, v) = t
        .phone(&old.auth(), "POST", "/v1/phone/messages", Some(mark(&old)))
        .await;
    // past the key check: this workspace has not said it reads the new format, which is all that stops it here
    assert_eq!((s, v["error"].as_str()), (422, Some("needs_update")), "{v}");
}

#[tokio::test]
async fn a_group_chat_is_registered_by_its_host_and_fans_out() {
    let t = start().await;
    let a = t.add_ws("Orch Dev").await;
    let b = t.add_ws("Management").await;
    let c3 = t.add_ws("Lonely").await;
    t.rules(json!([
        rule(&a, &b, [true, false, false, false]),
        rule(&b, &a, [true, false, false, false])
    ]))
    .await;
    let chat = orch_relay::fanout::ms_chat_id(&a.id, "t_nm391q");
    assert_eq!(put_chat(&t, &b, &chat, json!([a.id, b.id])).await.0, 403);
    assert_eq!(put_chat(&t, &a, &chat, json!([a.id])).await.0, 422);
    assert_eq!(
        put_chat(&t, &a, &chat, json!([a.id, b.id, b.id])).await.0,
        422
    );
    assert_eq!(put_chat(&t, &a, &chat, json!([a.id, c3.id])).await.0, 403);
    let (s, v) = put_chat(&t, &a, &chat, json!([a.id, b.id])).await;
    assert_eq!(s, 200, "{v}");
    assert_eq!(v["host"], a.id);
    let bphone = device(&t, &[&b], "phone", None).await;
    let mut m = note(&a, 1);
    m["to"] = chat.clone().into();
    m["chat"] = chat.clone().into();
    assert_eq!(post(&t, &a, &m).await.0, 201);
    // the member's inbox and the member's devices
    let inbox = v2_inbox(&t, &b).await;
    assert_eq!(inbox.len(), 1);
    assert_eq!(inbox[0]["id"], m["id"]);
    assert_eq!(
        ids(&feed(&t, &bphone, "").await),
        vec![m["id"].as_str().unwrap().to_string()]
    );
    let (s, _) = t
        .call(&b, "POST", "/v1/inbox/ack", Some(json!({"ids": [m["id"]]})))
        .await;
    assert_eq!(s, 204);
    assert!(v2_inbox(&t, &b).await.is_empty());
    // a member's own line goes to the host only; a stranger is refused
    let mut back = note(&b, 2);
    back["to"] = chat.clone().into();
    back["chat"] = chat.clone().into();
    back.as_object_mut().unwrap().remove("seq");
    assert_eq!(post(&t, &b, &back).await.0, 201);
    assert_eq!(
        t.inbox(&a)
            .await
            .iter()
            .filter(|x| x["id"] == back["id"])
            .count(),
        1
    );
    assert_eq!(ids(&feed(&t, &bphone, "").await).len(), 1);
    let mut stranger = back.clone();
    stranger["id"] = mid().into();
    stranger["from"] = c3.id.clone().into();
    assert_eq!(post(&t, &c3, &stranger).await.0, 403);
    // to a chat other than its own
    let mut wrong = note(&a, 3);
    wrong["to"] = chat.clone().into();
    assert_eq!(post(&t, &a, &wrong).await.0, 422);
}

/// The inbox without the relay's refresh-hints (pairing a device sends one).
async fn v2_inbox(t: &T, w: &Ws) -> Vec<Value> {
    t.inbox(w)
        .await
        .into_iter()
        .filter(|m| m["schema"] == "orch.msg/2")
        .collect()
}

async fn put_chat(t: &T, w: &Ws, chat: &str, members: Value) -> (u16, Value) {
    t.call(
        w,
        "PUT",
        &format!("/v1/chats/{chat}"),
        Some(json!({"ticket": "t_nm391q", "members": members})),
    )
    .await
}

async fn next_event(
    s: &mut (impl futures_util::Stream<Item = reqwest::Result<axum::body::Bytes>> + Unpin),
    buf: &mut String,
) -> Value {
    loop {
        if let Some(end) = buf.find("\n\n") {
            let block: String = buf.drain(..end + 2).collect();
            if let Some(d) = block.lines().find_map(|l| l.strip_prefix("data:")) {
                return serde_json::from_str(d.trim()).unwrap();
            }
            continue;
        }
        let chunk = tokio::time::timeout(std::time::Duration::from_secs(5), s.next())
            .await
            .expect("an event within 5 s")
            .unwrap()
            .unwrap();
        buf.push_str(&String::from_utf8_lossy(&chunk));
    }
}

#[tokio::test]
async fn the_live_stream_resumes_after_last_event_id() {
    let t = start().await;
    let a = t.add_ws("Orch Dev").await;
    let browser = device(&t, &[&a], "browser", Some(2)).await;
    let (one, two) = (note(&a, 1), note(&a, 2));
    post(&t, &a, &one).await;
    post(&t, &a, &two).await;
    let first = feed(&t, &browser, "?limit=1").await;
    let open = |last: Option<String>| {
        let mut r = t
            .http
            .get(format!("{}/v1/feed/live", t.base))
            .header("X-Orch-Phone", &browser.id)
            .header("Authorization", format!("Bearer {}", browser.token))
            .header("Origin", "https://relay.test");
        if let Some(l) = last {
            r = r.header("Last-Event-ID", l);
        }
        r.send()
    };
    let r = open(first["next"].as_str().map(str::to_string))
        .await
        .unwrap();
    assert_eq!(r.status(), 200);
    let mut s = r.bytes_stream();
    let mut buf = String::new();
    // resume: only what came after the cursor, then live
    assert_eq!(
        next_event(&mut s, &mut buf).await["message"]["id"],
        two["id"]
    );
    let three = note(&a, 3);
    post(&t, &a, &three).await;
    let ev = next_event(&mut s, &mut buf).await;
    assert_eq!(ev["message"]["id"], three["id"]);
    assert_eq!(ev["workspace_name"], "Orch Dev");
    // two streams per device at most
    let second = open(None).await.unwrap();
    assert_eq!(second.status(), 200);
    let third = open(None).await.unwrap();
    assert_eq!(third.status(), 429);
    // signing out closes the stream
    let (st, _) = t
        .phone(&browser.auth(), "POST", "/v1/phone/signout", None)
        .await;
    assert_eq!(st, 204);
    post(&t, &a, &note(&a, 4)).await;
    let ended = tokio::time::timeout(std::time::Duration::from_secs(5), async {
        while let Some(Ok(_)) = s.next().await {}
    })
    .await;
    assert!(ended.is_ok(), "the stream ends when the device is cut");
}

/// ORCH-4939: an old-format message is no feed item, but the open stream says at once that something came; not for a
/// workspace that is not on the device's list, nor for a new-format item (that one is the event itself).
#[tokio::test]
async fn the_live_stream_says_when_an_old_format_message_came() {
    let t = start().await;
    let a = t.add_ws("Orch Dev").await;
    let other = t.add_ws("Board room").await;
    let browser = device(&t, &[&a], "browser", Some(2)).await;
    let old = |w: &Ws, n: i64| {
        json!({"schema": "orch.msg/1", "id": format!("m_{n:016}"), "from": w.id, "to": "phones", "type": "text",
            "created_at": "2026-12-22T09:00:00Z", "body": {"text": "Hello"}})
    };
    assert_eq!(post(&t, &a, &old(&a, 1)).await.0, 201); // before the stream: the page has read it
    let r = t
        .http
        .get(format!("{}/v1/feed/live", t.base))
        .header("X-Orch-Phone", &browser.id)
        .header("Authorization", format!("Bearer {}", browser.token))
        .header("Origin", "https://relay.test")
        .send()
        .await
        .unwrap();
    assert_eq!(r.status(), 200);
    let mut s = r.bytes_stream();
    let mut buf = String::new();
    assert_eq!(post(&t, &other, &old(&other, 2)).await.0, 201);
    let one = note(&a, 1);
    post(&t, &a, &one).await;
    // the first event is the new-format item: nothing was said about the two before it
    assert_eq!(
        next_event(&mut s, &mut buf).await["message"]["id"],
        one["id"]
    );
    assert_eq!(post(&t, &a, &old(&a, 3)).await.0, 201);
    let block = tokio::time::timeout(std::time::Duration::from_secs(2), async {
        while !buf.contains("\n\n") {
            buf.push_str(&String::from_utf8_lossy(&s.next().await.unwrap().unwrap()));
        }
        buf.clone()
    })
    .await
    .expect("said within 2 s");
    assert!(block.contains("event: changed"), "{block}");
    assert!(!block.contains("id:"), "the cursor stays: {block}");
}

#[test]
fn the_schema_change_runs_twice_without_harm() {
    let dir = tempfile::tempdir().unwrap();
    let c = rusqlite::Connection::open(dir.path().join("relay.db")).unwrap();
    orch_relay::store::init(&c).unwrap();
    c.execute(
        "INSERT INTO read_marks(reader,chat,read_up_to,at) VALUES('r','c',3,1)",
        [],
    )
    .unwrap();
    orch_relay::store::init(&c).unwrap();
    let n: i64 = c
        .query_row("SELECT read_up_to FROM read_marks", [], |r| r.get(0))
        .unwrap();
    assert_eq!(n, 3);
    let cols: i64 = c
        .query_row(
            "SELECT COUNT(*) FROM pragma_table_info('messages') WHERE name IN ('chat','chat_seq')",
            [],
            |r| r.get(0),
        )
        .unwrap();
    assert_eq!(cols, 2);
}

#[tokio::test]
async fn a_chat_reaches_only_its_current_members() {
    let t = start().await;
    let a = t.add_ws("Orch Dev").await;
    let b = t.add_ws("Management").await;
    let c3 = t.add_ws("Outsider").await;
    t.rules(json!([
        rule(&a, &b, [true, false, false, false]),
        rule(&b, &a, [true, false, false, false])
    ]))
    .await;
    let chat = orch_relay::fanout::ms_chat_id(&a.id, "t_nm391q");
    assert_eq!(put_chat(&t, &a, &chat, json!([a.id, b.id])).await.0, 200);
    // an outsider naming the chat on its own items reaches no member through it
    let mut q = request(&c3);
    q["chat"] = chat.clone().into();
    assert_eq!(post(&t, &c3, &q).await.0, 201);
    let mut st = owner_state(&c3, &q, "expired", 1);
    st["chat"] = chat.clone().into();
    assert_eq!(post(&t, &c3, &st).await.0, 201);
    assert!(v2_inbox(&t, &b).await.is_empty());
    assert!(v2_inbox(&t, &a).await.is_empty());
    assert_eq!(
        post(
            &t,
            &c3,
            &read(&c3.id, "person", &chat, 1, "human:workspace")
        )
        .await
        .0,
        403
    );
    // a member whose talk rule is taken away is out at once
    t.rules(json!([rule(&a, &b, [true, false, false, false])]))
        .await;
    let mut m = note(&a, 1);
    m["to"] = chat.clone().into();
    m["chat"] = chat.clone().into();
    assert_eq!(post(&t, &a, &m).await.0, 201);
    assert!(v2_inbox(&t, &b).await.is_empty());
    let mut back = note(&b, 2);
    back["to"] = chat.clone().into();
    back["chat"] = chat.clone().into();
    assert_eq!(post(&t, &b, &back).await.0, 403);
}

/// A workspace learns from the relay itself that it serves §12 (relay-api.md "What the relay serves"). Since the
/// cut-over (ORCH-2836) it always does: there is no admin switch any more, and both reads carry the same words.
#[tokio::test]
async fn whoami_and_refresh_always_say_the_relay_serves_fanout() {
    let t = start().await;
    let w = t.add_ws("Serves").await;
    let (s, me) = t.call(&w, "GET", "/v1/whoami", None).await;
    assert_eq!(
        (s, &me["serves"]),
        (
            200,
            &json!([
                "fanout",
                "chat_seq",
                "push_copy",
                "stop_ticket",
                "push_group"
            ])
        )
    );
    let (s, snap) = t.call(&w, "GET", "/v1/refresh", None).await;
    assert_eq!(
        (s, &snap["serves"]),
        (
            200,
            &json!([
                "fanout",
                "chat_seq",
                "push_copy",
                "stop_ticket",
                "push_group"
            ])
        )
    );
    let (s, _) = t
        .admin_json("PUT", "/admin/api/fanout", Some(json!({"on": false})))
        .await;
    assert_eq!(s, 404, "the cut-over switch is gone");
}

/// The cut-over (ORCH-2836): with every workspace on the one send path, an item to `person` is what tells the
/// person's phones. A request or a message is pushed with its summary alone (§4.6), once per phone; a state never
/// is (§6.1); a phone of another workspace hears nothing.
#[tokio::test]
async fn an_item_to_the_person_is_pushed_to_their_phones() {
    let t = start().await;
    let (a, b) = (t.add_ws("Pushes").await, t.add_ws("Other").await);
    let mine = device(&t, &[&a], "phone", Some(31)).await;
    let other = device(&t, &[&b], "phone", Some(32)).await;
    for (d, tok) in [(&mine, "ab"), (&other, "cd")] {
        let body = json!({"apns_token": tok.repeat(32), "sandbox": true});
        let (s, _) = t
            .phone(&d.auth(), "POST", "/v1/phone/push", Some(body))
            .await;
        assert_eq!(s, 204);
    }
    let mut req = request(&a);
    req["details"] = "the secret part".into();
    assert_eq!(post(&t, &a, &req).await.0, 201);
    assert_eq!(post(&t, &a, &owner_state(&a, &req, "read", 2)).await.0, 201);
    let sent = t.push.sent.lock().unwrap().clone();
    assert_eq!(sent.len(), 1, "{sent:?}");
    assert_eq!(
        sent[0].1,
        "ab".repeat(32),
        "only the phone of the sending workspace"
    );
    assert_eq!(sent[0].2["message_id"], req["id"]);
    let all = sent[0].2.to_string();
    assert!(
        all.contains("Plan ready. Start work?") && !all.contains("secret part"),
        "{all}"
    );
}

/// One event, one notification (relay-api.md "Push"): a ticket that enters Review sends its "Ready for your review"
/// text and then the review question. The question is silent when that text reached the phone, and is the
/// notification when the text was over the text budget: always exactly one, never none.
#[tokio::test]
async fn a_ticket_in_review_is_pushed_once_never_twice_and_never_not_at_all() {
    let t = start().await;
    let a = t.add_ws("Reviews").await;
    let mine = device(&t, &[&a], "phone", Some(33)).await;
    let body = json!({"apns_token": "ab".repeat(32), "sandbox": true});
    let (s, _) = t
        .phone(&mine.auth(), "POST", "/v1/phone/push", Some(body))
        .await;
    assert_eq!(s, 204);
    let ready = |n: i64| {
        let mut m = note(&a, n);
        m["subtype"] = "update".into();
        m["body"] = json!({"update": {"kind": "result"}});
        m["summary"] = "Ready for your review: Order the pots".into();
        m["ticket"] = json!({"id": "t_pots01", "owner": a.id});
        m
    };
    let review = || {
        let mut q = request(&a);
        q["subtype"] = "review".into();
        q["request"].as_object_mut().unwrap().remove("question_id");
        q["body"] = json!({"question_id": "review-1", "review": true, "round": 1});
        q["ticket"] = json!({"id": "t_pots01", "owner": a.id});
        q
    };
    let text = ready(1);
    assert_eq!(post(&t, &a, &text).await.0, 201);
    assert_eq!(post(&t, &a, &review()).await.0, 201);
    {
        let sent = t.push.sent.lock().unwrap();
        assert_eq!(sent.len(), 1, "one ticket in Review, two pushes: {sent:?}");
        assert_eq!(sent[0].2["text_id"], text["id"]);
    }
    // a second round at once: its text is over the budget (1 text per 10 s), so the question is the push
    assert_eq!(post(&t, &a, &ready(2)).await.0, 201);
    let q = review();
    assert_eq!(post(&t, &a, &q).await.0, 201);
    let sent = t.push.sent.lock().unwrap();
    assert_eq!(
        sent.len(),
        2,
        "no push at all for the second round: {sent:?}"
    );
    assert_eq!(sent[1].2["message_id"], q["id"]);
}

/// ORCH-5808: "Done" texts have a text budget of their own, so a run of them never silences a text that waits for
/// the person. Over that budget a "Done" text stays silent, and it never takes the place of another one.
#[tokio::test]
async fn done_texts_never_use_up_the_budget_of_a_text_that_needs_the_person() {
    let t = start().await;
    let a = t.add_ws("Finishes").await;
    let mine = device(&t, &[&a], "phone", Some(35)).await;
    let body = json!({"apns_token": "ab".repeat(32), "sandbox": true});
    let (s, _) = t
        .phone(&mine.auth(), "POST", "/v1/phone/push", Some(body))
        .await;
    assert_eq!(s, 204);
    let done = |n: i64| {
        let mut m = note(&a, n);
        m["subtype"] = "update".into();
        m["body"] = json!({"update": {"kind": "result"}});
        m["summary"] = "Done: Order the pots".into();
        m
    };
    let (first, second) = (done(1), done(2));
    assert_eq!(post(&t, &a, &first).await.0, 201);
    assert_eq!(post(&t, &a, &second).await.0, 201);
    let mut waits = note(&a, 3);
    waits["summary"] = "PIL-7 waits for your check.".into();
    assert_eq!(post(&t, &a, &waits).await.0, 201);
    let sent = t.push.sent.lock().unwrap();
    let ids: Vec<&Value> = sent.iter().map(|p| &p.2["text_id"]).collect();
    assert_eq!(
        ids,
        [&first["id"], &waits["id"]],
        "the second Done text is over its budget, the one that waits is not"
    );
}

/// What orch says back about an answer the person just gave ("Got it") is never pushed, on the one feed too.
#[tokio::test]
async fn the_reply_to_the_persons_own_answer_is_not_pushed() {
    let t = start().await;
    let a = t.add_ws("Replies").await;
    let mine = device(&t, &[&a], "phone", Some(34)).await;
    let body = json!({"apns_token": "ab".repeat(32), "sandbox": true});
    let (s, _) = t
        .phone(&mine.auth(), "POST", "/v1/phone/push", Some(body))
        .await;
    assert_eq!(s, 204);
    for (i, (field, v)) in [
        ("review_result", json!({"result": "applied"})),
        (
            "proposal_result",
            json!({"result": "decided", "answer": "make"}),
        ),
    ]
    .into_iter()
    .enumerate()
    {
        let mut m = note(&a, i as i64 + 1);
        m["summary"] = "Got it".into();
        m["body"] = json!({field: v});
        let (s, v) = post(&t, &a, &m).await;
        assert_eq!(s, 201, "{v}");
        let sent = t.push.sent.lock().unwrap();
        assert!(sent.is_empty(), "{field} was pushed: {sent:?}");
    }
}

/// Read-aloud and mute after the cut-over (ORCH-2836): a workspace text with a speak hint now lives only in the
/// feed (to `person`), and `GET /v1/phone/speech/<id>` still finds it there (summary plus details, the hint's
/// language) for a device of that workspace, never for another one. A muted workspace sends that phone no push,
/// and the text is still stored in its feed (relay-api.md "Muted").
#[tokio::test]
async fn a_person_text_is_read_aloud_and_a_muted_one_is_still_in_the_feed() {
    let t = start().await;
    let (a, b) = (t.add_ws("Speaks").await, t.add_ws("Other").await);
    let mine = device(&t, &[&a], "phone", Some(41)).await;
    let other = device(&t, &[&b], "phone", Some(42)).await;
    let sp = std::sync::Arc::new(orch_relay::speech::FakeSpeaker::default());
    *t.app.speaker.lock().unwrap() = sp.clone();
    {
        let c = t.app.db.lock().unwrap();
        orch_relay::transcribe::set_key(&c, &t.app.key, "dg_secret_key_ABCD1234").unwrap();
    }
    let mut m = note(&a, 1);
    m["summary"] = "Bericht fertig.".into();
    m["details"] = "Alles gut.".into();
    m["body"] = json!({"speak": {"lang": "de"}});
    assert_eq!(post(&t, &a, &m).await.0, 201);
    let path = format!("/v1/phone/speech/{}", m["id"].as_str().unwrap());
    let r = t
        .http
        .get(format!("{}{path}", t.base))
        .header("X-Orch-Phone", &mine.id)
        .header("Authorization", format!("Bearer {}", mine.token))
        .send()
        .await
        .unwrap();
    assert_eq!(r.status().as_u16(), 200);
    assert_eq!(r.bytes().await.unwrap().as_ref(), b"ID3fake-mp3");
    {
        let calls = sp.calls.lock().unwrap();
        assert_eq!(
            calls[0].1, "Bericht fertig. Alles gut.",
            "summary plus details"
        );
        assert_eq!(calls[0].2, "aura-2-julius-de");
    }
    assert_eq!(t.phone(&other.auth(), "GET", &path, None).await.0, 404);
    // a note without a speak hint is read only with the setting `always`
    let plain = note(&a, 2);
    assert_eq!(post(&t, &a, &plain).await.0, 201);
    let pp = format!("/v1/phone/speech/{}", plain["id"].as_str().unwrap());
    assert_eq!(t.phone(&mine.auth(), "GET", &pp, None).await.0, 404);

    // mute: no push from the muted workspace, the text is still in the feed
    let body = json!({"apns_token": "ef".repeat(32), "sandbox": true});
    let (s, _) = t
        .phone(&mine.auth(), "POST", "/v1/phone/push", Some(body))
        .await;
    assert_eq!(s, 204);
    let ws_path = format!("/v1/phone/workspaces/{}", a.id);
    let forever = Some(json!({"muted_until": "forever"}));
    assert_eq!(
        t.phone(&mine.auth(), "PATCH", &ws_path, forever).await.0,
        200
    );
    let muted = note(&a, 3);
    assert_eq!(post(&t, &a, &muted).await.0, 201);
    assert!(t.push.sent.lock().unwrap().is_empty(), "pushed while muted");
    let listed = ids(&feed(&t, &mine, "").await);
    assert!(
        listed.contains(&muted["id"].as_str().unwrap().to_string()),
        "{listed:?}"
    );
    let off = Some(json!({"muted_until": null}));
    assert_eq!(t.phone(&mine.auth(), "PATCH", &ws_path, off).await.0, 200);
    assert_eq!(post(&t, &a, &note(&a, 4)).await.0, 201);
    assert_eq!(t.push.sent.lock().unwrap().len(), 1, "pushed once unmuted");
}

/// Mobile mode is gone (§12.8, ORCH-2836): an old workspace's heartbeat and an old phone's "turn off" hear
/// `410 gone`, and nothing reaches the workspace's inbox; the phone's workspace card no longer names it.
#[tokio::test]
async fn mobile_mode_routes_are_gone() {
    let t = start().await;
    for path in ["/v1/heartbeat", "/v1/phone/control"] {
        let r = t
            .http
            .post(format!("{}{path}", t.base))
            .send()
            .await
            .unwrap();
        assert_eq!(r.status(), 401);
    }
    let a = t.add_ws("Old").await;
    let p = t.pair_phone(&[&a]).await;
    let hb = json!({"mobile_mode": {"on": true, "since": AT, "ends_at": AT, "machine": "Mac"}});
    let (s, v) = t.call(&a, "POST", "/v1/heartbeat", Some(hb)).await;
    assert_eq!((s, v["error"].as_str()), (410, Some("gone")), "{v}");
    let off = json!({"to": a.id, "control": "mobile_mode_off"});
    let (s, v) = t.phone(&p, "POST", "/v1/phone/control", Some(off)).await;
    assert_eq!((s, v["error"].as_str()), (410, Some("gone")), "{v}");
    assert!(!t.inbox(&a).await.iter().any(|m| m["type"] == "control"));
    let (s, cards) = t.phone(&p, "GET", "/v1/phone/workspaces", None).await;
    assert_eq!(s, 200);
    assert!(!cards.to_string().contains("mobile_mode"), "{cards}");
}

/// ORCH-3186 (message-standard.md §12.11): the workspace hosts its chats and numbers each item it sends to `person`,
/// outside the signed bytes. The relay keeps that `seq` (the feed hands it out, the browser counts the item as unread)
/// and takes a device's read mark up to it. Any other field on top of the signed bytes, or a `seq` on a state, is
/// still refused, and a signed item without `seq` (an older workspace) still goes in.
#[tokio::test]
async fn a_signed_note_keeps_the_hosts_seq_and_a_read_mark_up_to_it_is_taken() {
    let t = start().await;
    let a = t.add_ws("Orch Dev").await;
    let k = SigningKey::from_bytes(&[41; 32]);
    let (s, v) = t
        .call(
            &a,
            "PUT",
            "/v1/me/signing-key",
            Some(json!({"alg": "ed25519", "public_key": URL_SAFE_NO_PAD.encode(k.verifying_key().as_bytes())})),
        )
        .await;
    assert_eq!(s, 201, "{v}");
    let browser = device(&t, &[&a], "browser", Some(42)).await;
    let (s, me) = t.call(&a, "GET", "/v1/whoami", None).await;
    assert_eq!(
        (s, &me["serves"]),
        (
            200,
            &json!([
                "fanout",
                "chat_seq",
                "push_copy",
                "stop_ticket",
                "push_group"
            ])
        )
    );
    // the item signed without `seq`, the host's `seq` on top
    let signed_note = |seq: i64| {
        let mut m = note(&a, seq);
        let n = m.as_object_mut().unwrap().remove("seq").unwrap();
        let mut out = m.clone();
        out["envelope"] = envelope(&k, &m);
        out["seq"] = n;
        out
    };
    let older = {
        let mut m = note(&a, 0);
        m.as_object_mut().unwrap().remove("seq");
        let mut out = m.clone();
        out["envelope"] = envelope(&k, &m);
        out
    };
    let (s, v) = post(&t, &a, &older).await;
    assert_eq!(s, 201, "an item without seq still goes in: {v}");
    let first = signed_note(1);
    let (s, v) = post(&t, &a, &first).await;
    assert_eq!(s, 201, "{v}");
    let (s, v) = post(&t, &a, &first).await;
    assert_eq!(
        (s, v["duplicate"].as_bool()),
        (200, Some(true)),
        "a retry: {v}"
    );
    assert_eq!(post(&t, &a, &signed_note(2)).await.0, 201);
    let items = feed(&t, &browser, "").await;
    let seqs: Vec<Option<i64>> = items["items"]
        .as_array()
        .unwrap()
        .iter()
        .map(|i| i["message"]["seq"].as_i64())
        .collect();
    assert_eq!(seqs, vec![None, Some(1), Some(2)], "{items}");
    // the browser's read mark up to the last seq is taken (no 422), beyond it refused
    let (s, v) = dsend(&t, &browser, &read(&browser.id, &a.id, CONV, 2, "human:me")).await;
    assert_eq!((s, v["read_up_to"].as_i64()), (201, Some(2)), "{v}");
    let (s, _) = dsend(&t, &browser, &read(&browser.id, &a.id, CONV, 3, "human:me")).await;
    assert_eq!(s, 422);
    // only `seq` may come on top, never on a state, and only a whole number
    let mut other = signed_note(3);
    other["lang"] = "de".into();
    let (s, v) = post(&t, &a, &other).await;
    assert_eq!(
        (s, v["error"].as_str()),
        (422, Some("signed_mismatch")),
        "{v}"
    );
    let bad = {
        let mut m = signed_note(4);
        m["seq"] = json!(0);
        m
    };
    assert_eq!(post(&t, &a, &bad).await.0, 422);
    let st = {
        let m = v2(
            &a.id,
            "person",
            "state",
            "read",
            json!({"state": {"reader": "human:workspace", "read_up_to": 1, "at": AT}}),
        );
        let mut out = m.clone();
        out["envelope"] = envelope(&k, &m);
        out["seq"] = json!(5);
        out
    };
    assert_eq!(post(&t, &a, &st).await.0, 422);
}

#[tokio::test]
async fn a_failed_grant_store_leaves_no_grant_record() {
    let t = start().await;
    let a = t.add_ws("Owner").await;
    let b = t.add_ws("Sender").await;
    let m = v2(
        &a.id,
        "person",
        "state",
        "grant",
        json!({"state": {"at": AT, "grant": {
            "id": "g_a1a1a1a1a1a1", "receiver": a.id, "sender": b.id, "action": "start_ticket",
            "scope": {"of": "workspace"}, "created_at": AT, "created_by": "human:owner"
        }}}),
    );
    {
        let c = t.app.db.lock().unwrap();
        c.execute_batch("CREATE TRIGGER fail_message BEFORE INSERT ON messages BEGIN SELECT RAISE(FAIL, 'test storage failure'); END;").unwrap();
    }
    let (status, body) = post(&t, &a, &m).await;
    assert_eq!(status, 500, "{body}");
    {
        let c = t.app.db.lock().unwrap();
        let count: i64 = c
            .query_row("SELECT COUNT(*) FROM msg_grants", [], |r| r.get(0))
            .unwrap();
        assert_eq!(count, 0);
        c.execute_batch("DROP TRIGGER fail_message").unwrap();
    }
    assert_eq!(post(&t, &a, &m).await.0, 201);
    let c = t.app.db.lock().unwrap();
    let count: i64 = c
        .query_row("SELECT COUNT(*) FROM msg_grants", [], |r| r.get(0))
        .unwrap();
    assert_eq!(count, 1);
}

async fn raw_status(t: &T, who: (&str, &str, &str), path: &str) -> u16 {
    t.http
        .get(format!("{}{}", t.base, path))
        .header(who.0, who.1)
        .header("Authorization", format!("Bearer {}", who.2))
        .send()
        .await
        .unwrap()
        .status()
        .as_u16()
}

/// ORCH-3726: a relay file in a v2 message's attachments is readable by whoever the message reaches, and a phone's
/// own upload sent that way is kept as long as the message (not purged after 24 hours as an unsent upload).
#[tokio::test]
async fn files_of_a_v2_message_reach_its_receivers_and_a_phones_upload_stays() {
    let t = start().await;
    let (a, b, c) = (
        t.add_ws("Management").await,
        t.add_ws("Orch Dev").await,
        t.add_ws("Other").await,
    );
    t.rules(json!([rule(&a, &b, [true, true, false, false])]))
        .await;
    for w in [&a, &b] {
        let (s, v) = t
            .call(w, "PATCH", "/v1/me", Some(json!({"msg": {"versions": [1, 2],
                "actions": ["message", "files", "request", "open_chat", "make_ticket", "start_ticket"]}})))
            .await;
        assert_eq!(s, 200, "{v}");
    }
    // workspace to workspace
    let (s, up) = t.call(&a, "POST", "/v1/blobs", None).await;
    assert_eq!(s, 201, "{up}");
    let blob = up["blob_id"].as_str().unwrap().to_string();
    let m = v2(
        &a.id,
        &b.id,
        "message",
        "file",
        json!({"summary": "The plan", "attachments": [{"kind": "file", "id": blob, "name": "plan.pdf",
            "size": up["size"], "sha256": up["sha256"]}]}),
    );
    let (s, v) = post(&t, &a, &m).await;
    assert_eq!(s, 201, "{v}");
    let path = format!("/v1/blobs/{blob}");
    assert_eq!(
        raw_status(&t, ("X-Orch-Workspace", &b.id, &b.token), &path).await,
        200,
        "the receiver opens it"
    );
    assert_eq!(
        raw_status(&t, ("X-Orch-Workspace", &c.id, &c.token), &path).await,
        404,
        "nobody else"
    );

    // a workspace item to the person: its devices open the file
    let d = device(&t, &[&b], "phone", Some(9)).await;
    let (s, up2) = t.call(&b, "POST", "/v1/blobs", None).await;
    assert_eq!(s, 201);
    let blob2 = up2["blob_id"].as_str().unwrap().to_string();
    let mut item = note(&b, 1);
    item["attachments"] = json!([{"kind": "file", "id": blob2, "name": "photo.jpg",
        "size": up2["size"], "sha256": up2["sha256"]}]);
    let (s, v) = post(&t, &b, &item).await;
    assert_eq!(s, 201, "{v}");
    let ppath = format!("/v1/phone/blobs/{blob2}");
    assert_eq!(
        raw_status(&t, ("X-Orch-Phone", &d.id, &d.token), &ppath).await,
        200,
        "the person's phone opens it"
    );
    let other = device(&t, &[&c], "phone", Some(10)).await;
    assert_eq!(
        raw_status(&t, ("X-Orch-Phone", &other.id, &other.token), &ppath).await,
        404
    );

    // a phone's own upload in its v2 message: the workspace opens it, and it outlives the 24-hour upload purge
    let r = t
        .http
        .post(format!("{}/v1/phone/blobs", t.base))
        .header("X-Orch-Phone", &d.id)
        .header("Authorization", format!("Bearer {}", d.token))
        .header("Content-Type", "image/jpeg")
        .body(vec![1u8, 2, 3])
        .send()
        .await
        .unwrap();
    assert_eq!(r.status(), 201);
    let up3: Value = r.json().await.unwrap();
    let blob3 = up3["blob_id"].as_str().unwrap().to_string();
    let pm = v2(
        &d.id,
        &b.id,
        "message",
        "note",
        json!({"summary": "Photo of the shelf", "attachments": [{"kind": "image", "id": blob3,
            "name": "shelf.jpg", "size": up3["size"], "sha256": up3["sha256"]}]}),
    );
    let (s, v) = dsend(&t, &d, &pm).await;
    assert_eq!(s, 201, "{v}");
    let wpath = format!("/v1/blobs/{blob3}");
    assert_eq!(
        raw_status(&t, ("X-Orch-Workspace", &b.id, &b.token), &wpath).await,
        200
    );
    {
        let c = t.app.db.lock().unwrap();
        orch_relay::store::purge(
            &c,
            &t.app.key,
            t.dir.path(),
            orch_relay::util::now() + 25 * 3600,
        )
        .unwrap();
    }
    assert_eq!(
        raw_status(&t, ("X-Orch-Workspace", &b.id, &b.token), &wpath).await,
        200,
        "kept past 24 h"
    );
}

/// ORCH-5928 (message-standard.md §5.7): only a person's device stops a helper, only where the workspace says it
/// can; the ticket view names the run.
#[tokio::test]
async fn a_device_stops_a_helper_and_nobody_else_does() {
    let t = start().await;
    let a = t.add_ws("Orch Dev").await;
    let b = t.add_ws("Management").await;
    t.rules(json!([rule(&b, &a, [true, true, true, true])]))
        .await;
    let d = device(&t, &[&a], "phone", Some(7)).await;
    let stop = |from: &str| {
        let mut m = v2(
            from,
            &a.id,
            "command",
            "stop_ticket",
            json!({"summary": "Stop the helper", "ticket": {"id": "t_aaaaaa", "owner": a.id},
                "command": {"target": a.id, "title": "Stop the helper", "task": "",
                    "ticket": {"id": "t_aaaaaa", "owner": a.id}, "run": "r_abc123"}}),
        );
        m["command"]["params_sha256"] = ms_params_sha(&m).into();
        m
    };
    let says = |actions: Value| json!({"msg": {"versions": [1, 2], "actions": actions}});
    let six = json!([
        "message",
        "files",
        "request",
        "open_chat",
        "make_ticket",
        "start_ticket"
    ]);
    let (s, v) = t.call(&a, "PATCH", "/v1/me", Some(says(six))).await;
    assert_eq!(s, 200, "{v}");
    // a workspace of an older version never gets a command it does not know
    let (s, v) = dsend(&t, &d, &stop(&d.id)).await;
    assert_eq!((s, v["error"].as_str()), (422, Some("needs_update")), "{v}");
    let seven = json!([
        "message",
        "files",
        "request",
        "open_chat",
        "make_ticket",
        "start_ticket",
        "stop_ticket"
    ]);
    let (s, v) = t.call(&a, "PATCH", "/v1/me", Some(says(seven))).await;
    assert_eq!(s, 200, "{v}");
    let cmd = stop(&d.id);
    let (s, v) = dsend(&t, &d, &cmd).await;
    assert_eq!(s, 201, "{v}");
    // the same Stop again is the same message
    let (s, _) = dsend(&t, &d, &cmd).await;
    assert_eq!(s, 200);
    let got: Vec<Value> = t
        .inbox(&a)
        .await
        .into_iter()
        .filter(|m| m["subtype"] == "stop_ticket")
        .collect();
    assert_eq!(got.len(), 1);
    assert_eq!(got[0]["command"]["run"], "r_abc123");
    assert_eq!(got[0]["via"]["person"], format!("human:{}", d.id));
    // the run is part of the check: another run under the same check is refused
    let mut other = stop(&d.id);
    other["command"]["run"] = "r_other1".into();
    assert!(dsend(&t, &d, &other).await.0 >= 400);
    // another workspace never stops a helper, whatever its rule allows
    let (s, v) = post(&t, &b, &stop(&b.id)).await;
    assert!(s == 403 || s == 422, "{s} {v}");
    assert_eq!(
        t.inbox(&a)
            .await
            .iter()
            .filter(|m| m["subtype"] == "stop_ticket")
            .count(),
        1
    );
    // the workspace names the run it could stop
    let view = v2(
        &a.id,
        "person",
        "state",
        "ticket",
        json!({"ticket": {"id": "t_aaaaaa", "owner": a.id}, "state": {"rev": 1, "at": AT, "ticket_view": {
            "title": "Photos", "status": "active", "light": true, "running": true,
            "run": {"id": "r_abc123", "since": AT, "doing": "Renames photos"}}}}),
    );
    let (s, v) = post(&t, &a, &view).await;
    assert_eq!(s, 201, "{v}");
}
