//! Relay partners part 3 (ORCH-3385, contracts/relay-partners.md section 9) on two throwaway relays in one process:
//! a text goes from A to B signed (RFC 9421) and sealed (HPKE); replayed, old, re-signed, wrongly signed and
//! wrongly sealed calls are refused; the same item twice is stored once; the answer is signed and bound to the
//! call; pause holds the outbox; a relay that is down gets the text later; the audit log on both sides.
mod partner_relays;
use ed25519_dalek::SigningKey;
use orch_relay::fed;
use orch_relay::fedwire as w;
use partner_relays::*;
use serde_json::{json, Value};

// ------------------------------------------------------------------ tests

#[tokio::test]
async fn a_text_goes_from_one_relay_to_its_partner_signed_and_sealed_and_both_logs_show_it() {
    let (a, b) = (relay().await, relay().await);
    let (ia, ib) = linked(&a, &b).await;
    let (_, _, id) = a.send(WS_A, WS_B, SECRET_TEXT).await;
    // what waits in the outbox (and goes over the wire) is sealed: the text is nowhere in it
    {
        let c = a.app.db.lock().unwrap();
        let blob: Vec<u8> = c
            .query_row("SELECT item FROM fed_outbox WHERE msg_id=?1", [&id], |r| {
                r.get(0)
            })
            .unwrap();
        assert!(!String::from_utf8_lossy(&blob).contains("Offer"));
    }
    drained(&a).await;
    let got = b.inbox(WS_B).await;
    assert_eq!(got.len(), 1, "{got:?}");
    assert_eq!(got[0]["id"], id.as_str());
    assert_eq!(got[0]["body"]["text"], SECRET_TEXT);
    assert_eq!(
        (&got[0]["from"], &got[0]["to"]),
        (&json!(WS_A), &json!(WS_B))
    );
    // stored at rest sealed with B's master key, and no second copy with the partner's records
    {
        let c = b.app.db.lock().unwrap();
        let blob: Vec<u8> = c
            .query_row("SELECT payload FROM messages WHERE id=?1", [&id], |r| {
                r.get(0)
            })
            .unwrap();
        assert!(!String::from_utf8_lossy(&blob).contains("Offer"));
    }
    assert_eq!(
        b.count("SELECT COALESCE(SUM(LENGTH(body)),0) FROM fed_inbox"),
        0
    );
    // the audit log on both sides: who, to whom, size, result; never the content
    let out = a
        .log()
        .into_iter()
        .find(|l| l["dir"] == "out" && l["type"] == "text")
        .unwrap();
    assert_eq!(out["result"], "delivered");
    assert_eq!(out["to"], format!("{WS_B}@{}", b.relay_id()));
    assert!(out["size"].as_i64().unwrap() > 0);
    let inn = b
        .log()
        .into_iter()
        .find(|l| l["dir"] == "in" && l["type"] == "text")
        .unwrap();
    assert_eq!(inn["result"], "delivered");
    assert_eq!(inn["from"], format!("{WS_A}@{}", a.relay_id()));
    for csv in [a.csv().await, b.csv().await] {
        assert!(
            csv.starts_with("time,partner,direction,what,from,to,size,result,why\n"),
            "{csv}"
        );
        assert!(csv.contains(",\"delivered\","), "{csv}");
        assert!(!csv.contains("Offer"), "the log never holds content");
    }
    // the partner page counts what waits
    let (_, pa) = a.call("GET", &format!("/partners/{ia}"), None).await;
    assert_eq!(pa["items"]["outbox_waiting"], 0);
    let (_, pb) = b.call("GET", &format!("/partners/{ib}"), None).await;
    assert_eq!(pb["items"]["inbox_items"], 1);
    assert!(pb["log"]
        .as_array()
        .unwrap()
        .iter()
        .any(|l| l["type"] == "text" && l["result"] == "delivered"));
}

#[tokio::test]
async fn replayed_old_and_wrongly_signed_calls_are_refused() {
    let (a, b) = (relay().await, relay().await);
    linked(&a, &b).await;
    let bx = b.keys().box_public;
    let ka = a.signer();
    let bd = body(
        &a,
        &b,
        vec![sealed_item(&a, &b, &item_id(1), &bx, "text", WS_B)],
    );

    // a good call, then the very same call again: replay
    let s = sign_call(&ka, None, &b, &bd, now_s());
    let (st, h, ans) = post(&b, &s, &bd).await;
    assert_eq!(st, 200, "{}", String::from_utf8_lossy(&ans));
    // the answer is signed by B and bound to exactly this call
    let hb = to_axum(&h);
    assert!(fed::answer_ok_for(
        &hb,
        200,
        &ans,
        &s.sig_value,
        &b.keys().sign_public
    ));
    let other = sign_call(&ka, None, &b, &bd, now_s());
    assert!(!fed::answer_ok_for(
        &hb,
        200,
        &ans,
        &other.sig_value,
        &b.keys().sign_public
    ));
    assert!(!fed::answer_ok_for(
        &hb,
        200,
        &ans,
        &s.sig_value,
        &a.keys().sign_public
    ));
    let (st, _, ans) = post(&b, &s, &bd).await;
    assert_eq!((st, code(&ans)), (401, "replay".into()));

    // made 6 minutes ago, or 6 minutes ahead: clock
    for created in [now_s() - 360, now_s() + 360] {
        let s = sign_call(&ka, None, &b, &bd, created);
        let (st, _, ans) = post(&b, &s, &bd).await;
        assert_eq!((st, code(&ans)), (401, "clock".into()));
    }

    // signed by a key B does not know, with its own key id or with A's: unknown_key
    let stranger = SigningKey::from_bytes(&[9u8; 32]);
    let a_kid = orch_relay::msgsig::key_id(&a.keys().sign_public);
    for kid in [None, Some(a_kid.as_str())] {
        let s = sign_call(&stranger, kid, &b, &bd, now_s());
        let (st, _, ans) = post(&b, &s, &bd).await;
        assert_eq!((st, code(&ans)), (401, "unknown_key".into()));
    }

    // signed for another relay's address: the signature does not check here
    let digest = w::content_digest(&bd);
    let p = w::params(
        w::CALL_COMPONENTS,
        now_s(),
        &w::new_nonce(),
        &a_kid,
        w::TAG_CALL,
    );
    let sg = w::sign_base(
        &ka,
        &w::call_base(
            "POST",
            "relay.other.example",
            fed::DELIVER_PATH,
            &digest,
            &p,
        ),
    );
    let s = Signed {
        digest,
        input: format!("fed={p}"),
        sig: format!("fed={}", w::sig_value(&sg)),
        sig_value: String::new(),
    };
    let (st, _, ans) = post(&b, &s, &bd).await;
    assert_eq!((st, code(&ans)), (401, "unknown_key".into()));

    // the body changed after signing: bad_digest; digest fixed but not signed again: unknown_key
    let s = sign_call(&ka, None, &b, &bd, now_s());
    let changed = body(
        &a,
        &b,
        vec![sealed_item(&a, &b, &item_id(2), &bx, "text", WS_B)],
    );
    let (st, _, ans) = post(&b, &s, &changed).await;
    assert_eq!((st, code(&ans)), (400, "bad_digest".into()));
    let s2 = Signed {
        digest: w::content_digest(&changed),
        ..s
    };
    let (st, _, ans) = post(&b, &s2, &changed).await;
    assert_eq!((st, code(&ans)), (401, "unknown_key".into()));

    // not signed at all
    let r = reqwest::Client::new()
        .post(format!("{}{}", b.base, fed::DELIVER_PATH))
        .header("content-type", "application/json")
        .header("content-digest", w::content_digest(&bd))
        .body(bd.clone())
        .send()
        .await
        .unwrap();
    assert_eq!(r.status().as_u16(), 401);

    // only the first good call stored anything; B's log shows the refusals
    assert_eq!(b.count("SELECT COUNT(*) FROM fed_inbox"), 1);
    let log = b.log();
    assert!(log.iter().any(|l| l["why"] == "replayed call"), "{log:?}");
    assert!(log.iter().any(|l| l["why"] == "clock"), "{log:?}");
}

#[tokio::test]
async fn wrongly_sealed_misaddressed_and_doubled_items_are_refused_one_by_one() {
    let (a, b) = (relay().await, relay().await);
    linked(&a, &b).await;
    let bx = b.keys().box_public;
    let ka = a.signer();
    let wrong_box = a.keys().box_public; // sealed to A's own box key, not B's
    let items = vec![
        sealed_item(&a, &b, &item_id(1), &bx, "text", WS_B),
        sealed_item(&a, &b, &item_id(2), &wrong_box, "text", WS_B),
        sealed_item(&a, &b, &item_id(3), &bx, "delegate", WS_B),
        sealed_item(&a, &b, &item_id(4), &bx, "text", "ws_bad"),
        sealed_item(&a, &b, &item_id(1), &bx, "text", WS_B),
    ];
    // an item sealed under another id (moved between ids) does not open
    let mut moved = sealed_item(&a, &b, &item_id(5), &bx, "text", WS_B);
    moved["id"] = json!(item_id(6));
    let mut items = items;
    items.push(moved);
    let bd = body(&a, &b, items);
    let s = sign_call(&ka, None, &b, &bd, now_s());
    let (st, _, ans) = post(&b, &s, &bd).await;
    assert_eq!(st, 200);
    let v: Value = serde_json::from_slice(&ans).unwrap();
    let res: Vec<(String, String)> = v["results"]
        .as_array()
        .unwrap()
        .iter()
        .map(|r| {
            (
                r["result"].as_str().unwrap().into(),
                r["error"].as_str().unwrap_or("").into(),
            )
        })
        .collect();
    assert_eq!(
        res,
        vec![
            ("accepted".into(), "".into()),
            ("refused".into(), "bad_seal".into()),
            ("refused".into(), "type_not_allowed".into()),
            ("refused".into(), "wrong_address".into()),
            ("duplicate".into(), "".into()),
            ("refused".into(), "bad_seal".into()),
        ]
    );
    // the same item in a later call is a duplicate too, stored once
    let bd = body(
        &a,
        &b,
        vec![sealed_item(&a, &b, &item_id(1), &bx, "text", WS_B)],
    );
    let s = sign_call(&ka, None, &b, &bd, now_s());
    let (_, _, ans) = post(&b, &s, &bd).await;
    assert_eq!(
        serde_json::from_slice::<Value>(&ans).unwrap()["results"][0]["result"],
        "duplicate"
    );
    assert_eq!(b.count("SELECT COUNT(*) FROM fed_inbox"), 1);

    // a call naming other relays, or too many items, is refused whole (signed)
    let mut v: Value = serde_json::from_slice(&body(
        &a,
        &b,
        vec![sealed_item(&a, &b, &item_id(7), &bx, "text", WS_B)],
    ))
    .unwrap();
    v["to_relay"] = json!("rl_zzzzzzzzzz");
    let bd = v.to_string().into_bytes();
    let s = sign_call(&ka, None, &b, &bd, now_s());
    let (st, h, ans) = post(&b, &s, &bd).await;
    assert_eq!((st, code(&ans)), (422, "wrong_relay".into()));
    assert!(fed::answer_ok_for(
        &to_axum(&h),
        422,
        &ans,
        &s.sig_value,
        &b.keys().sign_public
    ));
    let many: Vec<Value> = (100..151)
        .map(|n| sealed_item(&a, &b, &item_id(n), &bx, "text", WS_B))
        .collect();
    let bd = body(&a, &b, many);
    let s = sign_call(&ka, None, &b, &bd, now_s());
    let (st, _, ans) = post(&b, &s, &bd).await;
    assert_eq!((st, code(&ans)), (422, "too_many".into()));
}

#[tokio::test]
async fn a_pause_holds_the_text_and_try_again_sends_it_after_resume() {
    let (a, b) = (relay().await, relay().await);
    let (ia, ib) = linked(&a, &b).await;
    // B pauses: A cannot queue while it knows, and a call from A is refused (signed) on B
    b.act(&ib, "pause").await;
    assert!(a.send(WS_A, WS_B, SECRET_TEXT).await.0 == 403);
    let bd = body(
        &a,
        &b,
        vec![sealed_item(
            &a,
            &b,
            &item_id(1),
            &b.keys().box_public,
            "text",
            WS_B,
        )],
    );
    let s = sign_call(&a.signer(), None, &b, &bd, now_s());
    let (st, _, ans) = post(&b, &s, &bd).await;
    assert_eq!((st, code(&ans)), (403, "paused".into()));
    b.act(&ib, "resume").await;
    // queued while connected, then B pauses before the push: the item waits and is tried later
    let (_, _, id) = a.send(WS_A, WS_B, SECRET_TEXT).await;
    drained(&a).await;
    b.act(&ib, "pause").await;
    let id2 = {
        // A has not heard of the pause yet if the note were lost: force the row back to unpaused on A
        a.sql("UPDATE partners SET paused_them=0");
        a.send(WS_A, WS_B, SECRET_TEXT).await.2
    };
    tried(&a).await;
    assert_eq!(
        a.count("SELECT COUNT(*) FROM fed_outbox WHERE state='waiting' AND tries=1"),
        1
    );
    b.act(&ib, "resume").await;
    let v = a.act(&ia, "retry").await;
    assert!(v["items"]["outbox_waiting"].as_i64().unwrap() <= 1);
    drained(&a).await;
    assert!(b.has(WS_B, &id).await);
    assert!(b.has(WS_B, &id2).await);
}

#[tokio::test]
async fn a_relay_that_is_down_gets_the_text_when_it_is_back() {
    let (a, b) = (relay().await, relay().await);
    linked(&a, &b).await;
    b.down().await;
    let (_, _, id) = a.send(WS_A, WS_B, SECRET_TEXT).await;
    tried(&a).await;
    let (tries, wait): (i64, i64) = a
        .app
        .db
        .lock()
        .unwrap()
        .query_row(
            "SELECT tries, next_at - strftime('%s','now') FROM fed_outbox WHERE msg_id=?1",
            [&id],
            |r| Ok((r.get(0)?, r.get(1)?)),
        )
        .unwrap();
    assert_eq!(tries, 1);
    assert!(
        (50..=70).contains(&wait),
        "first wait about a minute, got {wait}"
    );
    assert!(a
        .log()
        .iter()
        .any(|l| l["type"] == "deliver" && l["result"] == "failed"));
    // nothing more happens before it is due
    fed::push_due(&a.app).await;
    assert_eq!(a.count("SELECT tries FROM fed_outbox"), 1);
    b.up().await;
    a.sql("UPDATE fed_outbox SET next_at=0");
    fed::push_due(&a.app).await;
    drained(&a).await;
    assert!(b.has(WS_B, &id).await);
}

#[tokio::test]
async fn an_item_past_six_days_is_given_up_and_shown() {
    let (a, b) = (relay().await, relay().await);
    let (ia, _) = linked(&a, &b).await;
    b.down().await;
    let (_, _, id) = a.send(WS_A, WS_B, SECRET_TEXT).await;
    tried(&a).await;
    a.sql(&format!(
        "UPDATE fed_outbox SET next_at=0, created_at=created_at-{}",
        fed::GIVE_UP_S
    ));
    fed::push_due(&a.app).await;
    let st: String = a
        .app
        .db
        .lock()
        .unwrap()
        .query_row("SELECT state FROM fed_outbox WHERE msg_id=?1", [&id], |r| {
            r.get(0)
        })
        .unwrap();
    assert_eq!(st, "told"); // given up, and its sender was told
    let (_, pa) = a.call("GET", &format!("/partners/{ia}"), None).await;
    assert_eq!(pa["items"]["outbox_gave_up"], 1);
    assert!(a.log().iter().any(|l| l["result"] == "gave_up"));
}

#[tokio::test]
async fn texts_for_a_removed_partner_are_dropped_and_its_calls_refused() {
    let (a, b) = (relay().await, relay().await);
    let (ia, ib) = linked(&a, &b).await;
    b.down().await;
    assert_eq!(a.send(WS_A, WS_B, SECRET_TEXT).await.0, 201);
    tried(&a).await;
    a.act(&ia, "remove").await;
    assert_eq!(a.count("SELECT COUNT(*) FROM fed_outbox"), 0);
    assert!(a.log().iter().any(|l| l["result"] == "dropped"));
    // B still thinks A is a partner (it was down); A's routes are closed to it now
    b.up().await;
    let _ = ib;
    let bd = body(
        &b,
        &a,
        vec![sealed_item(
            &b,
            &a,
            &item_id(1),
            &a.keys().box_public,
            "text",
            WS_B,
        )],
    );
    let s = sign_call(&b.signer(), None, &a, &bd, now_s());
    let (st, _, _) = post(&a, &s, &bd).await;
    assert_eq!(st, 404);
}

#[tokio::test]
async fn a_call_full_of_bad_items_writes_only_a_few_log_lines() {
    let (a, b) = (relay().await, relay().await);
    linked(&a, &b).await;
    let wrong_box = a.keys().box_public;
    let items: Vec<Value> = (1..=20)
        .map(|n| sealed_item(&a, &b, &item_id(n), &wrong_box, "text", WS_B))
        .collect();
    let bd = body(&a, &b, items);
    let s = sign_call(&a.signer(), None, &b, &bd, now_s());
    let before = b.log().len();
    let (st, _, _) = post(&b, &s, &bd).await;
    assert_eq!(st, 200);
    let new: Vec<Value> = b.log().into_iter().skip(before).collect();
    assert_eq!(new.len(), fed::LOG_REFUSED_PER_CALL + 1, "{new:?}");
    assert!(new.last().unwrap()["why"]
        .as_str()
        .unwrap()
        .starts_with("15 more items"));
}

#[tokio::test]
async fn texts_held_by_a_pause_are_given_up_after_six_days_too() {
    let (a, b) = (relay().await, relay().await);
    linked(&a, &b).await;
    assert_eq!(a.send(WS_A, WS_B, SECRET_TEXT).await.0, 201);
    // queued, then our own pause holds it before any push got through
    a.sql("UPDATE partners SET paused_us=1");
    a.sql(&format!(
        "UPDATE fed_outbox SET created_at=created_at-{}",
        fed::GIVE_UP_S
    ));
    fed::push_due(&a.app).await;
    assert_eq!(
        a.count("SELECT COUNT(*) FROM fed_outbox WHERE state='told'"),
        1
    );
}

#[tokio::test]
async fn a_body_that_does_not_match_its_signed_digest_is_refused_after_the_signature() {
    let (a, b) = (relay().await, relay().await);
    linked(&a, &b).await;
    let bx = b.keys().box_public;
    let bd = body(
        &a,
        &b,
        vec![sealed_item(&a, &b, &item_id(1), &bx, "text", WS_B)],
    );
    let s = sign_call(&a.signer(), None, &b, &bd, now_s());
    let mut other = bd.clone();
    other.push(b' ');
    let (st, _, ans) = post(&b, &s, &other).await;
    assert_eq!((st, code(&ans)), (400, "bad_digest".into()));
    // the nonce was not used up by it: the right body with the same signature still goes in
    let (st, _, _) = post(&b, &s, &bd).await;
    assert_eq!(st, 200);
}

/// ORCH-4843: a text to a partner under an id another workspace used is refused as such, not with a server error.
#[tokio::test]
async fn a_partner_text_under_another_workspaces_message_id_is_refused() {
    let (a, b) = (relay().await, relay().await);
    linked(&a, &b).await;
    let (s, v, id) = a.send(WS_A, WS_B, SECRET_TEXT).await;
    assert_eq!(s, 201, "{v}");
    a.sql(&format!(
        "UPDATE messages SET from_addr='ws_somebodyel', digest='x' WHERE id='{id}'"
    ));
    let signed = signed_text(&id, WS_A, WS_B, "Other words");
    let m = json!({"schema": "orch.msg/1", "id": id, "from": WS_A, "to": WS_B, "type": "text",
        "created_at": orch_relay::util::fmt_time(orch_relay::util::now()), "body": signed["body"],
        "envelope": seal_msg(&ws_key(WS_A), &signed)});
    let (s, v) = a.ws_call(WS_A, "POST", "/v1/messages", Some(m)).await;
    assert_eq!(s, 409, "{v}");
}
