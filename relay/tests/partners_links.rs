//! Relay partners part 4 (ORCH-3386, contracts/relay-partners.md section 10) on two throwaway relays: a workspace
//! sends a text to a linked workspace of a partner, which reads it in its inbox; without a link, with a one-sided
//! link, or with a link that is off, paused or in the other direction nothing passes, on either relay.
mod partner_relays;
use ed25519_dalek::SigningKey;
use orch_relay::{fed, fedlinks, partners};
use partner_relays::*;
use serde_json::{json, Value};

/// Two connected relays with a workspace each, not linked.
async fn pair() -> (Relay, Relay, String, String) {
    let (a, b) = (relay().await, relay().await);
    let (ia, ib) = connect(&a, &b).await;
    a.add_ws(WS_A, "Sales");
    b.add_ws(WS_B, "Procurement");
    (a, b, ia, ib)
}

async fn linked_pair() -> (Relay, Relay, String, String, String) {
    let (a, b) = (relay().await, relay().await);
    let (ia, ib) = linked(&a, &b).await;
    let l = a.links(&ia).await[0]["id"].as_str().unwrap().to_string();
    (a, b, ia, ib, l)
}

/// Deliver one item of relay A to B without A's own checks (a partner relay that ignores the rules); the item result.
async fn push_raw(a: &Relay, b: &Relay, n: u32, to_ws: &str, env: Value) -> (String, String) {
    let it = sealed_env(a, b, &item_id(n), &b.keys().box_public, "text", to_ws, env);
    let bd = body(a, b, vec![it]);
    let s = sign_call(&a.signer(), None, b, &bd, now_s());
    let (st, _, ans) = post(b, &s, &bd).await;
    if st != 200 {
        return (st.to_string(), code(&ans));
    }
    let v: Value = serde_json::from_slice(&ans).unwrap();
    let r = &v["results"][0];
    (
        r["result"].as_str().unwrap().into(),
        r["error"].as_str().unwrap_or("").into(),
    )
}

fn good_env(n: u32) -> Value {
    seal_msg(&ws_key(WS_A), &signed_text(&msg_id(n), WS_A, WS_B, "hi"))
}

fn refused(c: &str) -> (String, String) {
    ("refused".into(), c.into())
}

async fn entry(r: &Relay, ws: &str) -> Option<Value> {
    let (s, v) = r.ws_call(ws, "GET", "/v1/refresh", None).await;
    assert_eq!(s, 200, "{v}");
    v["workspaces"]["workspaces"]
        .as_array()
        .unwrap()
        .iter()
        .find(|w| !w["partner"].is_null())
        .cloned()
}

#[tokio::test]
async fn a_linked_workspace_sends_a_text_and_gets_an_answer_back() {
    let (a, b, ia, _, _) = linked_pair().await;
    // each side's directory names the other company's workspace, for texts only
    let e = entry(&a, WS_A).await.expect("B's workspace is listed on A");
    assert_eq!(e["id"], WS_B);
    let partner = e["partner"]["name"].as_str().unwrap();
    assert_eq!(e["name"], format!("{partner} · Procurement"));
    assert_eq!(e["partner"]["relay_id"], b.relay_id());
    let can = json!({"text": true, "files": false, "delegate": false, "start": false});
    assert_eq!((&e["can_send"], &e["accepts_from"]), (&can, &can));
    assert_eq!(
        e["signing_key"]["key_id"],
        orch_relay::msgsig::key_id(ws_key(WS_B).verifying_key().as_bytes())
    );

    let (s, v, id) = a.send(WS_A, WS_B, SECRET_TEXT).await;
    assert_eq!(s, 201, "{v}");
    drained(&a).await;
    let got = b.inbox(WS_B).await;
    assert_eq!(got.len(), 1);
    assert_eq!((&got[0]["id"], &got[0]["from"]), (&json!(id), &json!(WS_A)));
    assert_eq!(got[0]["body"]["text"], SECRET_TEXT);
    assert!(
        got[0]["envelope"].is_object(),
        "the signature travels along"
    );
    // and the other way
    let (s, _, back) = b.send(WS_B, WS_A, "Thanks").await;
    assert_eq!(s, 201);
    drained(&b).await;
    assert!(a.has(WS_A, &back).await);
    // the page of the partner shows the link as live both ways
    let l = &a.links(&ia).await[0];
    assert_eq!(l["state"], "live");
    assert_eq!(
        (&l["passes_out"], &l["passes_in"]),
        (&json!(true), &json!(true))
    );
}

#[tokio::test]
async fn without_a_link_nothing_passes_on_either_relay() {
    let (a, b, _, _) = pair().await;
    // A refuses its own workspace, with the same answer as for any unknown id
    let (s, v, _) = a.send(WS_A, WS_B, "hi").await;
    let (s2, v2, _) = a.send(WS_A, "ws_zzzzzzzzzz", "hi").await;
    assert_eq!((s, &v), (404, &v2));
    assert_eq!(s2, 404);
    assert!(entry(&a, WS_A).await.is_none());
    // and B refuses A's relay when it sends anyway; also for a workspace that does not exist (the same answer)
    assert_eq!(
        push_raw(&a, &b, 1, WS_B, good_env(1)).await,
        refused("no_link")
    );
    assert_eq!(
        push_raw(&a, &b, 2, "ws_zzzzzzzzzz", good_env(2)).await,
        refused("no_link")
    );
    assert!(b.inbox(WS_B).await.is_empty());
}

#[tokio::test]
async fn a_one_sided_link_is_refused_until_the_other_admin_answers() {
    let (a, b, ia, ib) = pair().await;
    let l = a.link(&ia, None, WS_A, true, true).await;
    assert_eq!(
        (&l["told"], &l["state"]),
        (&json!(true), &json!("waiting_them"))
    );
    let id = l["id"].as_str().unwrap().to_string();
    assert_eq!(
        (
            b.only().await["offers"].clone(),
            a.only().await["offers"].clone()
        ),
        (json!(1), json!(0))
    );
    let offer = &b.links(&ib).await[0];
    assert_eq!(
        (&offer["state"], &offer["theirs"]["name"]),
        (&json!("offer"), &json!("Sales"))
    );
    assert_eq!(a.send(WS_A, WS_B, "hi").await.0, 404);
    assert_eq!(
        push_raw(&a, &b, 1, WS_B, good_env(1)).await,
        refused("no_link")
    );
    assert!(entry(&a, WS_A).await.is_none() && entry(&b, WS_B).await.is_none());

    // B lets its workspace only send: A may not
    b.link(&ib, Some(&id), WS_B, true, false).await;
    assert_eq!(b.only().await["offers"], 0);
    let (s, v, _) = a.send(WS_A, WS_B, "hi").await;
    assert_eq!(
        (s, v["error"].as_str().unwrap()),
        (403, "not_allowed"),
        "{v}"
    );
    assert_eq!(
        push_raw(&a, &b, 2, WS_B, good_env(2)).await,
        refused("no_link")
    );
    let (s, _, back) = b.send(WS_B, WS_A, "news").await;
    assert_eq!(s, 201);
    drained(&b).await;
    assert!(a.has(WS_A, &back).await);
    let l = &a.links(&ia).await[0];
    assert_eq!(
        (&l["passes_out"], &l["passes_in"]),
        (&json!(false), &json!(true))
    );
    assert!(b.inbox(WS_B).await.is_empty());

    // B lets texts in too: now it goes
    b.link(&ib, Some(&id), "", true, true).await;
    assert_eq!(a.send(WS_A, WS_B, "hi").await.0, 201);
}

#[tokio::test]
async fn a_declined_offer_leaves_nothing() {
    let (a, b, ia, ib) = pair().await;
    let l = a.link(&ia, None, WS_A, true, true).await;
    let v = b.link(&ib, l["id"].as_str(), "", false, false).await;
    assert_eq!(v["told"], true, "{v}");
    assert!(b.links(&ib).await.is_empty());
    assert_eq!(a.links(&ia).await[0]["state"], "declined");
    assert_eq!(a.send(WS_A, WS_B, "hi").await.0, 404);
}

#[tokio::test]
async fn off_counts_at_once_also_while_the_partner_does_not_know() {
    let (a, b, ia, ib, l) = linked_pair().await;
    // B switches off while A cannot be reached: A still thinks the link is on
    a.down().await;
    let v = b.link(&ib, Some(&l), "", false, false).await;
    assert_eq!((&v["told"], &v["state"]), (&json!(false), &json!("off")));
    a.up().await;
    let (s, _, id) = a.send(WS_A, WS_B, "late").await;
    assert_eq!(s, 201, "A does not know yet");
    drained(&a).await;
    assert!(b.inbox(WS_B).await.is_empty());
    // the sender is told, with the message it is about
    let told = a.inbox(WS_A).await;
    assert_eq!(told.len(), 1, "{told:?}");
    assert_eq!(told[0]["type"], "control");
    assert_eq!(told[0]["from"], "admin");
    assert_eq!(told[0]["reply_to"], id.as_str());
    assert_eq!(
        told[0]["body"],
        json!({"control": "partner_failed", "why": "no_link"})
    );
    // B tells A again later
    fedlinks::retry(&b.app).await;
    assert_eq!(a.links(&ia).await[0]["state"], "off_them");
    assert_eq!(a.send(WS_A, WS_B, "hi").await.0, 403);
    assert_eq!(b.send(WS_B, WS_A, "hi").await.0, 403);
}

#[tokio::test]
async fn a_waiting_text_stops_when_our_admin_switches_off_and_waits_when_theirs_does() {
    let (a, b, ia, ib, l) = linked_pair().await;
    b.down().await;
    let (_, _, one) = a.send(WS_A, WS_B, "one").await;
    tried(&a).await;
    a.link(&ia, Some(&l), "", false, false).await;
    drained(&a).await;
    let told = a.inbox(WS_A).await;
    assert_eq!(
        (&told[0]["reply_to"], &told[0]["body"]["why"]),
        (&json!(one), &json!("link_off"))
    );
    assert!(a.log().iter().any(|x| x["result"] == "stopped"));

    // on again; now B's side goes off while a text waits: it stays and goes out when B is back on
    b.up().await;
    // the same while our own pause holds the text
    a.link(&ia, Some(&l), "", true, true).await;
    b.sql("UPDATE partners SET paused_us=1");
    let (_, _, held) = a.send(WS_A, WS_B, "held").await;
    tried(&a).await;
    a.sql("UPDATE partners SET paused_us=1");
    a.link(&ia, Some(&l), "", false, false).await;
    drained(&a).await;
    assert!(a
        .inbox(WS_A)
        .await
        .iter()
        .any(|m| m["reply_to"] == held.as_str()));
    a.sql("UPDATE partners SET paused_us=0");
    a.link(&ia, Some(&l), "", true, true).await;
    b.sql("UPDATE partners SET paused_us=1");
    let (s, _, two) = a.send(WS_A, WS_B, "two").await;
    assert_eq!(s, 201);
    tried(&a).await;
    b.sql("UPDATE partners SET paused_us=0");
    b.link(&ib, Some(&l), "", true, false).await;
    a.sql("UPDATE fed_outbox SET next_at=0");
    fed::push_due(&a.app).await;
    assert_eq!(
        a.count("SELECT COUNT(*) FROM fed_outbox WHERE state='waiting'"),
        1
    );
    b.link(&ib, Some(&l), "", true, true).await;
    a.sql("UPDATE fed_outbox SET next_at=0");
    fed::push_due(&a.app).await;
    drained(&a).await;
    assert!(b.has(WS_B, &two).await);
}

#[tokio::test]
async fn a_partner_relay_cannot_forge_replay_or_misaddress() {
    let (a, b, _, _, _) = linked_pair().await;
    let k = ws_key(WS_A);
    let sg = |n: u32, f: &dyn Fn(&mut Value)| {
        let mut m = signed_text(&msg_id(n), WS_A, WS_B, "hi");
        f(&mut m);
        m
    };
    // signed by another key: neither a stranger's nor the receiving workspace's own
    for key in [SigningKey::from_bytes(&[3u8; 32]), ws_key(WS_B)] {
        let r = push_raw(&a, &b, 1, WS_B, seal_msg(&key, &sg(1, &|_| {}))).await;
        assert_eq!(r.0, "refused");
        assert!(
            ["unknown_key", "bad_signature"].contains(&r.1.as_str()),
            "{r:?}"
        );
    }
    // signed for another receiver, or as another sender
    let to_other = seal_msg(&k, &sg(2, &|m| m["to"] = "ws_cccccccccc".into()));
    assert_eq!(
        push_raw(&a, &b, 2, WS_B, to_other).await,
        refused("wrong_address")
    );
    let as_other = seal_msg(&k, &sg(3, &|m| m["from"] = "ws_cccccccccc".into()));
    assert_eq!(
        push_raw(&a, &b, 3, WS_B, as_other).await,
        refused("wrong_sender")
    );
    // too old, though the relay wraps it freshly
    let old = seal_msg(
        &k,
        &sg(4, &|m| {
            m["created_ms"] = (now_ms() - fed::ITEM_MAX_AGE_MS - 1000).into()
        }),
    );
    assert_eq!(push_raw(&a, &b, 4, WS_B, old).await, refused("too_old"));
    // only plain texts: no phone actions, no other type, no update without its ticket
    let action = seal_msg(&k, &sg(5, &|m| m["body"]["command"] = json!({"x": 1})));
    assert_eq!(
        push_raw(&a, &b, 5, WS_B, action).await,
        refused("not_allowed")
    );
    let kind = seal_msg(&k, &sg(6, &|m| m["type"] = "allow".into()));
    assert_eq!(push_raw(&a, &b, 6, WS_B, kind).await.0, "refused");
    let upd = seal_msg(
        &k,
        &sg(7, &|m| m["body"]["update"] = json!({"kind": "result"})),
    );
    assert_eq!(push_raw(&a, &b, 7, WS_B, upd).await, refused("not_allowed"));
    let line = seal_msg(
        &k,
        &sg(11, &|m| {
            m["body"]["ticket_line"] = json!({"id": "t_7k3f9q", "title": "x"})
        }),
    );
    assert_eq!(
        push_raw(&a, &b, 11, WS_B, line).await,
        refused("not_allowed")
    );
    assert!(b.inbox(WS_B).await.is_empty());
    // the same message in a new item is stored once; other bytes under its id are refused
    let m = sg(8, &|_| {});
    assert_eq!(
        push_raw(&a, &b, 8, WS_B, seal_msg(&k, &m)).await.0,
        "accepted"
    );
    assert_eq!(
        push_raw(&a, &b, 9, WS_B, seal_msg(&k, &m)).await.0,
        "duplicate"
    );
    let again = seal_msg(&k, &sg(8, &|m| m["body"]["text"] = "other".into()));
    assert_eq!(push_raw(&a, &b, 10, WS_B, again).await, refused("replayed"));
    assert_eq!(b.inbox(WS_B).await.len(), 1);
}

#[tokio::test]
async fn only_signed_plain_texts_go_to_a_partner() {
    let (a, _, _, _, _) = linked_pair().await;
    let send = |f: &dyn Fn(&mut Value), sign: bool| {
        let id = orch_relay::util::rand_id("m_", 16);
        let mut s = signed_text(&id, WS_A, WS_B, "hi");
        f(&mut s);
        let mut m = json!({"schema": "orch.msg/1", "id": id, "from": WS_A, "to": WS_B, "type": s["type"],
            "created_at": orch_relay::util::fmt_time(now_s()), "body": s["body"]});
        if sign {
            m["envelope"] = seal_msg(&ws_key(WS_A), &s);
        }
        m
    };
    let q = send(
        &|m| {
            m["type"] = "question".into();
            m["body"] = json!({"text": "?", "options": ["a", "b"]});
        },
        true,
    );
    let (s, v) = a.ws_call(WS_A, "POST", "/v1/messages", Some(q)).await;
    assert!(s == 403 || s == 422, "{s} {v}");
    let (s, v) = a
        .ws_call(WS_A, "POST", "/v1/messages", Some(send(&|_| {}, false)))
        .await;
    assert!(s >= 400, "unsigned: {v}");
    let (s, v) = a
        .ws_call(WS_A, "POST", "/v1/messages", Some(send(&|_| {}, true)))
        .await;
    assert_eq!(s, 201, "{v}");
}

/// A link statement of relay A as a hostile or broken partner could send it.
fn stmt(a: &Relay, b: &Relay, over: Value) -> Value {
    let c = a.app.db.lock().unwrap();
    let conn: String = c
        .query_row("SELECT conn_id FROM partners", [], |r| r.get(0))
        .unwrap();
    drop(c);
    let key = base64::Engine::encode(
        &base64::engine::general_purpose::URL_SAFE_NO_PAD,
        ws_key("x").verifying_key().as_bytes(),
    );
    let mut v = json!({"v": 1, "type": "relay-link", "conn_id": conn, "from_relay": a.relay_id(),
        "to_relay": b.relay_id(), "link_id": "fl_aaaaaaaaaaaaaaaaaaaa", "ver": 5, "ws": "ws_dddddddddd",
        "ws_name": "Shop", "ws_key": key, "peer_ws": "", "send": "text", "recv": "text", "created_ms": now_ms()});
    for (k, x) in over.as_object().unwrap() {
        v[k] = x.clone();
    }
    let bytes = partners::compact(&fedlinks::LINK_FIELDS, &v);
    let sig = ed25519_dalek::Signer::sign(
        &a.signer(),
        &orch_relay::relaycard::signature_input("relay-link", &bytes),
    );
    let b64 =
        |b: &[u8]| base64::Engine::encode(&base64::engine::general_purpose::URL_SAFE_NO_PAD, b);
    json!({"link": b64(&bytes), "sig": b64(&sig.to_bytes())})
}

async fn say(a: &Relay, b: &Relay, over: Value) -> (u16, String) {
    let (s, v) = b.fed(fedlinks::LINK_PATH, &stmt(a, b, over)).await;
    (s, v["error"].as_str().unwrap_or("").into())
}

#[tokio::test]
async fn link_statements_only_move_forward_and_never_change_the_workspaces() {
    let (a, b, _, ib) = pair().await;
    let is = |s: u16, c: &str| (s, c.to_string());
    assert_eq!(say(&a, &b, json!({})).await, is(200, ""));
    assert_eq!(
        say(&a, &b, json!({})).await,
        is(200, ""),
        "its answer was lost"
    );
    assert_eq!(say(&a, &b, json!({"send": ""})).await, is(409, "stale"));
    assert_eq!(say(&a, &b, json!({"ver": 4})).await, is(409, "stale"));
    assert_eq!(
        say(&a, &b, json!({"ver": 6, "ws": "ws_eeeeeeeeee"})).await,
        is(409, "fixed")
    );
    assert_eq!(
        say(&a, &b, json!({"ver": 6, "peer_ws": WS_B})).await,
        is(409, "fixed")
    );
    assert_eq!(
        say(&a, &b, json!({"ver": now_ms() + 3_600_000})).await,
        is(422, "bad_field"),
        "a number ahead of its time would freeze the link"
    );
    for bad in [
        json!({"send": "files"}),
        json!({"ws_name": " x"}),
        json!({"ws_key": "AAAA"}),
        json!({"link_id": "fl_x"}),
    ] {
        assert_eq!(
            say(&a, &b, bad.clone()).await,
            is(422, "bad_field"),
            "{bad}"
        );
    }
    let new = "fl_bbbbbbbbbbbbbbbbbbbb";
    assert_eq!(
        say(&a, &b, json!({"link_id": new, "peer_ws": WS_B})).await,
        is(409, "unknown_link")
    );
    // the offer is taken back, then an older on arrives late: it stays off
    assert_eq!(
        say(&a, &b, json!({"ver": 9, "send": "", "recv": ""})).await,
        is(200, "")
    );
    assert_eq!(say(&a, &b, json!({"ver": 8})).await, is(409, "stale"));
    assert!(b.links(&ib).await.is_empty());
    // many offers: 20 without an answer
    for n in 0..19 {
        let id = format!("fl_{n:0>20}");
        assert_eq!(say(&a, &b, json!({"link_id": id})).await, is(200, ""));
    }
    assert_eq!(
        say(&a, &b, json!({"link_id": new})).await,
        is(409, "too_many")
    );
}

#[tokio::test]
async fn a_partner_cannot_take_the_id_of_a_workspace_here_or_of_another_partner() {
    let (a, b, _, ib) = pair().await;
    // it offers a workspace with the id of one of ours: the admin cannot answer it
    assert_eq!(say(&a, &b, json!({"ws": WS_B})).await.0, 200);
    let l = b.links(&ib).await[0]["id"].as_str().unwrap().to_string();
    b.add_ws("ws_ffffffffff", "Other");
    let (s, v) = b
        .call(
            "POST",
            &format!("/partners/{ib}/links/{l}"),
            Some(json!({"workspace": "ws_ffffffffff", "send": true, "receive": true})),
        )
        .await;
    assert_eq!(s, 409, "{v}");
    // the same workspace over two partners: only the first one answered
    let c = relay().await;
    let inv = b.invite("Third").await;
    assert_eq!(c.accept(inv["text"].as_str().unwrap()).await.0, 201);
    let ic = b
        .list()
        .await
        .iter()
        .find(|p| p["id"] != ib.as_str())
        .unwrap()["id"]
        .as_str()
        .unwrap()
        .to_string();
    let cb = c.only().await["id"].as_str().unwrap().to_string();
    b.act(&ic, "confirm").await;
    c.act(&cb, "confirm").await;
    let two = "fl_cccccccccccccccccccc";
    assert_eq!(say(&a, &b, json!({"link_id": two})).await.0, 200);
    b.link(&ib, Some(two), WS_B, true, true).await;
    assert_eq!(
        say(&c, &b, json!({"link_id": two})).await.0,
        200,
        "an offer reserves nothing"
    );
    let (s, v) = b
        .call(
            "POST",
            &format!("/partners/{ic}/links/{two}"),
            Some(json!({"workspace": WS_B, "send": true, "receive": true})),
        )
        .await;
    assert_eq!(s, 409, "{v}");
}

#[tokio::test]
async fn a_link_waits_for_a_new_link_when_our_workspace_has_a_new_key() {
    let (a, _, ia, _, _) = linked_pair().await;
    let k = SigningKey::from_bytes(&[5u8; 32]).verifying_key();
    let k = base64::Engine::encode(
        &base64::engine::general_purpose::URL_SAFE_NO_PAD,
        k.as_bytes(),
    );
    a.app
        .db
        .lock()
        .unwrap()
        .execute("UPDATE workspaces SET sign_key=?1", [k])
        .unwrap();
    assert_eq!(a.links(&ia).await[0]["state"], "key_changed");
    assert_eq!(a.send(WS_A, WS_B, "hi").await.0 / 100, 4);
}

#[tokio::test]
async fn the_days_limit_of_a_link_answers_busy() {
    let (a, b, _, ib, l) = linked_pair().await;
    b.sql(&format!(
        "WITH RECURSIVE n(i) AS (SELECT 1 UNION ALL SELECT i+1 FROM n WHERE i<{})
         INSERT INTO fed_inbox(id,partner_id,relay_id,from_addr,to_addr,type,created_ms,received_at,size,body,link)
         SELECT 'x'||i,'{ib}','r','','','text',0,strftime('%s','now'),1,x'','{l}' FROM n",
        fedlinks::TEXTS_PER_LINK_DAY
    ));
    assert_eq!(push_raw(&a, &b, 1, WS_B, good_env(1)).await.0, "busy");
}

#[tokio::test]
async fn the_clean_up_of_gone_workspaces_keeps_a_partners_texts_and_opens_no_replay() {
    let (a, b, _, _, _) = linked_pair().await;
    assert_eq!(push_raw(&a, &b, 1, WS_B, good_env(1)).await.0, "accepted");
    let (s, v) = b
        .call("POST", "/cleanup", Some(json!({"dry_run": false})))
        .await;
    assert_eq!(s, 200, "{v}");
    assert!(b.has(WS_B, &msg_id(1)).await);
    // even with the message itself gone, its bytes in a new item are not taken a second time
    let env = b.inbox(WS_B).await[0]["envelope"].clone();
    b.sql("DELETE FROM messages");
    assert_eq!(push_raw(&a, &b, 2, WS_B, env).await.0, "duplicate");
}
