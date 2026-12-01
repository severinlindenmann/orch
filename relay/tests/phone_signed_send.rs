//! What a phone sends, signed (ORCH-1204, contracts/msgsig.md): the relay checks the envelope against the key the
//! phone sent at pairing, refuses a changed, foreign or mismatched message, keeps the signed id and hands the
//! envelope to the workspace unchanged.
mod common;
use base64::engine::general_purpose::URL_SAFE_NO_PAD;
use base64::Engine;
use common::*;
use ed25519_dalek::{Signer, SigningKey};
use serde_json::{json, Value};

fn key(seed: u8) -> SigningKey {
    SigningKey::from_bytes(&[seed; 32])
}

fn pk(k: &SigningKey) -> String {
    URL_SAFE_NO_PAD.encode(k.verifying_key().to_bytes())
}

async fn pair_with_key(t: &T, ws: &Ws, k: Option<&SigningKey>) -> (String, String) {
    let (_, v) = t
        .admin_json(
            "POST",
            "/admin/api/phones",
            Some(json!({"name": "P", "workspaces": [ws.id]})),
        )
        .await;
    let code = v["link"]
        .as_str()
        .unwrap()
        .split("code=")
        .nth(1)
        .unwrap()
        .to_string();
    let mut body = json!({"code": code, "name": "Test iPhone"});
    if let Some(k) = k {
        body["public_key"] = pk(k).into();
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
    (
        v["phone_id"].as_str().unwrap().into(),
        v["token"].as_str().unwrap().into(),
    )
}

fn signed_bytes(m: &Value) -> Vec<u8> {
    serde_json::to_vec(m).unwrap()
}

fn envelope(k: &SigningKey, signed: &[u8]) -> Value {
    let mut input = b"orch-sig-v1\0msg\0".to_vec();
    input.extend_from_slice(signed);
    let sig = k.sign(&input);
    json!({"sig_v": 1, "key_id": orch_relay::msgsig::key_id(&k.verifying_key().to_bytes()),
        "signed": URL_SAFE_NO_PAD.encode(signed), "sig": URL_SAFE_NO_PAD.encode(sig.to_bytes())})
}

fn now_ms() -> i64 {
    (std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .unwrap()
        .as_millis()) as i64
}

fn msg(id: &str, from: &str, to: &str, text: &str, cid: &str) -> Value {
    json!({"v": 1, "id": id, "from": from, "to": to, "type": "text", "created_ms": now_ms(), "origin": "person",
        "body": {"client_id": cid, "text": text}})
}

const CID: &str = "0b0c3f5e-6f3a-4d2b-9c41-2f0a8e7d6c5b";

fn request(to: &str, text: &str, env: Value) -> Value {
    json!({"to": to, "client_id": CID, "text": text, "envelope": env})
}

#[tokio::test]
async fn a_signed_send_keeps_its_id_and_reaches_the_workspace_unchanged() {
    let t = start().await;
    let a = t.add_ws("A").await;
    let k = key(7);
    let p = pair_with_key(&t, &a, Some(&k)).await;
    let id = "m_aaaaaaaaaaaaaaa1";
    let bytes = signed_bytes(&msg(id, &p.0, &a.id, "Hallo", CID));
    let env = envelope(&k, &bytes);
    let (s, v) = t
        .phone(
            &p,
            "POST",
            "/v1/phone/send",
            Some(request(&a.id, "Hallo", env.clone())),
        )
        .await;
    assert_eq!(s, 201, "{v}");
    assert_eq!(v["id"], id);
    let inbox = t.inbox(&a).await;
    let m = inbox.iter().find(|m| m["id"] == id).expect("in the inbox");
    assert_eq!(m["envelope"], env, "handed over unchanged");
    // The phone's own feed carries it too (the phone rebuilds and checks from it).
    let (_, feed) = t.phone(&p, "GET", "/v1/phone/messages", None).await;
    let mine = feed["items"]
        .as_array()
        .unwrap()
        .iter()
        .find(|i| i["message"]["id"] == id)
        .expect("in the feed");
    assert_eq!(mine["message"]["envelope"], env);
    assert_eq!(m["body"]["text"], "Hallo");
    // The same bytes again: a duplicate, not a second message.
    let (s, v) = t
        .phone(
            &p,
            "POST",
            "/v1/phone/send",
            Some(request(&a.id, "Hallo", env)),
        )
        .await;
    assert_eq!(s, 200, "{v}");
    assert_eq!(v["duplicate"], true);
}

#[tokio::test]
async fn a_changed_foreign_or_mismatched_send_is_refused() {
    let t = start().await;
    let a = t.add_ws("A").await;
    let k = key(7);
    let p = pair_with_key(&t, &a, Some(&k)).await;
    let cid2 = "1b0c3f5e-6f3a-4d2b-9c41-2f0a8e7d6c5b";
    let send = |text: &str, env: Value, cid: &str| json!({"to": a.id, "client_id": cid, "text": text, "envelope": env});

    // One byte changed after signing.
    let mut bytes = signed_bytes(&msg("m_aaaaaaaaaaaaaaa2", &p.0, &a.id, "Pay 10", cid2));
    let env_ok = envelope(&k, &bytes);
    let i = bytes.iter().position(|b| *b == b'1').unwrap();
    bytes[i] = b'9';
    let mut env = env_ok.clone();
    env["signed"] = URL_SAFE_NO_PAD.encode(&bytes).into();
    let (s, v) = t
        .phone(
            &p,
            "POST",
            "/v1/phone/send",
            Some(send("Pay 90", env, cid2)),
        )
        .await;
    assert_eq!(
        (s, v["error"].as_str()),
        (422, Some("bad_signature")),
        "{v}"
    );

    // Signed by another key.
    let other = key(9);
    let bytes = signed_bytes(&msg("m_aaaaaaaaaaaaaaa3", &p.0, &a.id, "Hi", cid2));
    let (s, v) = t
        .phone(
            &p,
            "POST",
            "/v1/phone/send",
            Some(send("Hi", envelope(&other, &bytes), cid2)),
        )
        .await;
    assert_eq!((s, v["error"].as_str()), (422, Some("unknown_key")), "{v}");

    // The request says other words than the signed bytes.
    let bytes = signed_bytes(&msg("m_aaaaaaaaaaaaaaa4", &p.0, &a.id, "Hi", cid2));
    let (s, v) = t
        .phone(
            &p,
            "POST",
            "/v1/phone/send",
            Some(send("Bye", envelope(&k, &bytes), cid2)),
        )
        .await;
    assert_eq!(
        (s, v["error"].as_str()),
        (422, Some("signed_mismatch")),
        "{v}"
    );

    // Signed as another sender.
    let bytes = signed_bytes(&msg(
        "m_aaaaaaaaaaaaaaa5",
        "ph_zzzzzzzzzz",
        &a.id,
        "Hi",
        cid2,
    ));
    let (s, v) = t
        .phone(
            &p,
            "POST",
            "/v1/phone/send",
            Some(send("Hi", envelope(&k, &bytes), cid2)),
        )
        .await;
    assert_eq!(s, 403, "{v}");

    // Nothing of these reached the workspace.
    assert!(t.inbox(&a).await.iter().all(|m| m["from"] != p.0.as_str()));

    // The same id with other bytes: a replay.
    let bytes = signed_bytes(&msg("m_aaaaaaaaaaaaaaa6", &p.0, &a.id, "One", cid2));
    assert_eq!(
        t.phone(
            &p,
            "POST",
            "/v1/phone/send",
            Some(send("One", envelope(&k, &bytes), cid2))
        )
        .await
        .0,
        201
    );
    let cid3 = "2b0c3f5e-6f3a-4d2b-9c41-2f0a8e7d6c5b";
    let bytes = signed_bytes(&msg("m_aaaaaaaaaaaaaaa6", &p.0, &a.id, "Two", cid3));
    let (s, v) = t
        .phone(
            &p,
            "POST",
            "/v1/phone/send",
            Some(send("Two", envelope(&k, &bytes), cid3)),
        )
        .await;
    assert_eq!((s, v["error"].as_str()), (409, Some("replayed")), "{v}");
}

#[tokio::test]
async fn a_phone_without_a_key_cannot_send_signed_but_may_still_send_unsigned() {
    let t = start().await;
    let a = t.add_ws("A").await;
    let p = pair_with_key(&t, &a, None).await;
    let k = key(7);
    let bytes = signed_bytes(&msg("m_aaaaaaaaaaaaaaa7", &p.0, &a.id, "Hi", CID));
    let (s, v) = t
        .phone(
            &p,
            "POST",
            "/v1/phone/send",
            Some(request(&a.id, "Hi", envelope(&k, &bytes))),
        )
        .await;
    assert_eq!((s, v["error"].as_str()), (422, Some("unknown_key")), "{v}");
    let (s, v) = t
        .phone(
            &p,
            "POST",
            "/v1/phone/send",
            Some(json!({"to": a.id, "client_id": CID, "text": "Hi"})),
        )
        .await;
    assert_eq!(s, 201, "until the hard cut: {v}");
}

#[tokio::test]
async fn a_signed_send_with_a_team_choice_must_sign_the_team_choice() {
    let t = start().await;
    let a = t.add_ws("A").await;
    let k = key(7);
    let p = pair_with_key(&t, &a, Some(&k)).await;
    let team = json!({"add": "ws_sales00001", "mentions": ["ws_bank000001"]});
    let mut m = msg("m_aaaaaaaaaaaaaab1", &p.0, &a.id, "Add Sales", CID);
    m["ticket"] = "t_7k3f9q".into();
    m["body"]["team"] = team.clone();
    let mut req = request(&a.id, "Add Sales", envelope(&k, &signed_bytes(&m)));
    req["ticket"] = "t_7k3f9q".into();
    req["team"] = team.clone();
    let (s, v) = t
        .phone(&p, "POST", "/v1/phone/send", Some(req.clone()))
        .await;
    assert_eq!(s, 201, "{v}");
    assert_eq!(v["team"], json!(true), "{v}");
    let inbox = t.inbox(&a).await;
    let got = inbox
        .iter()
        .find(|x| x["id"] == "m_aaaaaaaaaaaaaab1")
        .expect("in the inbox");
    assert_eq!(got["body"]["team"], team);

    // The request names a team choice the signed bytes do not carry.
    let cid2 = "3b0c3f5e-6f3a-4d2b-9c41-2f0a8e7d6c5b";
    let mut m = msg("m_aaaaaaaaaaaaaab2", &p.0, &a.id, "Add Sales", cid2);
    m["ticket"] = "t_7k3f9q".into();
    let mut req = request(&a.id, "Add Sales", envelope(&k, &signed_bytes(&m)));
    req["client_id"] = cid2.into();
    req["ticket"] = "t_7k3f9q".into();
    req["team"] = team;
    let (s, v) = t.phone(&p, "POST", "/v1/phone/send", Some(req)).await;
    assert_eq!(
        (s, v["error"].as_str()),
        (422, Some("signed_mismatch")),
        "{v}"
    );
}

// ---- outside review (ORCH-1206) --------------------------------------------------------------------------------------

#[tokio::test]
async fn signed_only_refuses_an_unsigned_phone_send() {
    let t = start().await;
    let a = t.add_ws("A").await;
    let p = pair_with_key(&t, &a, Some(&key(7))).await;
    let (s, _) = t
        .admin_json(
            "PUT",
            "/admin/api/signing-keys/settings",
            Some(json!({"require_signed": true})),
        )
        .await;
    assert_eq!(s, 200);
    let unsigned = json!({"to": a.id, "client_id": CID, "text": "Hi"});
    let (s, v) = t
        .phone(&p, "POST", "/v1/phone/send", Some(unsigned.clone()))
        .await;
    assert_eq!(
        (s, v["error"].as_str()),
        (422, Some("missing_signature")),
        "{v}"
    );
    let (s, _) = t
        .admin_json(
            "PUT",
            "/admin/api/signing-keys/settings",
            Some(json!({"require_signed": false})),
        )
        .await;
    assert_eq!(s, 200);
    let (s, v) = t.phone(&p, "POST", "/v1/phone/send", Some(unsigned)).await;
    assert_eq!(s, 201, "switch off again: {v}");
}

#[tokio::test]
async fn a_retry_that_says_something_else_is_a_mismatch_not_a_duplicate() {
    let t = start().await;
    let a = t.add_ws("A").await;
    let b = t.add_ws("B").await;
    let k = key(7);
    let (_, v) = t
        .admin_json(
            "POST",
            "/admin/api/phones",
            Some(json!({"name": "P", "workspaces": [a.id, b.id]})),
        )
        .await;
    let code = v["link"].as_str().unwrap().split("code=").nth(1).unwrap();
    let r = t
        .http
        .post(format!("{}/v1/phone/pair", t.base))
        .json(&json!({"code": code, "name": "P", "public_key": pk(&k)}))
        .send()
        .await
        .unwrap();
    let v: Value = r.json().await.unwrap();
    let p: (String, String) = (
        v["phone_id"].as_str().unwrap().into(),
        v["token"].as_str().unwrap().into(),
    );
    let bytes = signed_bytes(&msg("m_aaaaaaaaaaaaaab1", &p.0, &a.id, "Hallo", CID));
    let env = envelope(&k, &bytes);
    let (s, v) = t
        .phone(
            &p,
            "POST",
            "/v1/phone/send",
            Some(request(&a.id, "Hallo", env.clone())),
        )
        .await;
    assert_eq!(s, 201, "{v}");
    // the same client id is answered as a duplicate before any check (nothing new is stored); another client id
    // with the stored envelope must still say what the signed bytes say
    let other = "1c2d3e4f-5a6b-4c7d-8e9f-0a1b2c3d4e5f";
    for req in [
        json!({"to": a.id, "client_id": other, "text": "Hallo", "envelope": env.clone()}),
        json!({"to": b.id, "client_id": other, "text": "Hallo", "envelope": env}),
    ] {
        let (s, v) = t.phone(&p, "POST", "/v1/phone/send", Some(req)).await;
        assert_eq!(
            (s, v["error"].as_str()),
            (422, Some("signed_mismatch")),
            "{v}"
        );
    }
}

#[tokio::test]
async fn one_file_named_twice_never_stands_for_two_signed_files() {
    use sha2::{Digest, Sha256};
    let t = start().await;
    let a = t.add_ws("A").await;
    let k = key(7);
    let p = pair_with_key(&t, &a, Some(&k)).await;
    let mut ids = vec![];
    for fill in [1u8, 2u8] {
        let bytes = vec![fill; 100];
        let r = t
            .http
            .post(format!("{}/v1/phone/blobs", t.base))
            .header("X-Orch-Phone", &p.0)
            .header("Authorization", format!("Bearer {}", p.1))
            .header("Content-Type", "image/jpeg")
            .body(bytes.clone())
            .send()
            .await
            .unwrap();
        assert_eq!(r.status(), 201);
        let v: Value = r.json().await.unwrap();
        ids.push((
            v["blob_id"].as_str().unwrap().to_string(),
            hex::encode(Sha256::digest(&bytes)),
        ));
    }
    let att = |b: &str| json!({"blob_id": b, "kind": "image", "name": "a.jpg", "size": 100, "mime": "image/jpeg"});
    let twice = json!([att(&ids[0].0), att(&ids[0].0)]);
    let mut m = msg("m_aaaaaaaaaaaaaab2", &p.0, &a.id, "x", CID);
    m["body"] = json!({"client_id": CID, "attachments": twice});
    m["files"] = json!(ids
        .iter()
        .map(|(b, sha)| json!({"blob_id": b, "size": 100, "sha256": sha}))
        .collect::<Vec<_>>());
    let env = envelope(&k, &signed_bytes(&m));
    let (s, v) = t
        .phone(
            &p,
            "POST",
            "/v1/phone/send",
            Some(json!({"to": a.id, "client_id": CID, "attachments": twice, "envelope": env})),
        )
        .await;
    assert_eq!(
        (s, v["error"].as_str()),
        (422, Some("signed_mismatch")),
        "{v}"
    );
}

/// ORCH-2536: an orch.msg/2 message from a phone cannot carry an envelope yet, so none is taken while "signed only"
/// is on (the same hard cut as an unsigned text).
#[tokio::test]
async fn signed_only_refuses_a_phone_v2_message() {
    let t = start().await;
    let a = t.add_ws("Orch Dev").await;
    let p = t.pair_phone(&[&a]).await;
    let (s, _) = t
        .admin_json(
            "PUT",
            "/admin/api/signing-keys/settings",
            Some(json!({"require_signed": true})),
        )
        .await;
    assert_eq!(s, 200);
    let mut m = json!({"schema": "orch.msg/2", "id": mid(), "from": p.0, "to": a.id, "chat": "c_secondserver0001",
        "created_at": "2026-11-30T09:00:00Z", "kind": "command", "subtype": "open_chat", "summary": "New chat",
        "command": {"target": a.id, "title": "New chat", "task": ""}});
    let sha = orch_relay::msgv2::ms_params_sha(&m);
    m["command"]["params_sha256"] = sha.into();
    let (s, v) = t.phone(&p, "POST", "/v1/phone/messages", Some(m)).await;
    assert_eq!((s, v["error"].as_str()), (403, Some("not_allowed")), "{v}");
}

// ---- ORCH-2517: numbers that are not whole (contracts/msgsig.md, Numbers with a fraction) ------------------------

async fn signed_only(t: &T, on: bool) {
    let (s, _) = t
        .admin_json(
            "PUT",
            "/admin/api/signing-keys/settings",
            Some(json!({"require_signed": on})),
        )
        .await;
    assert_eq!(s, 200);
}

/// The signed message for a send whose body is `body` (the request's own fields, as the relay copies them).
fn signed_msg(id: &str, from: &str, to: &str, ticket: Option<&str>, body: &Value) -> Value {
    let mut m = json!({"v": 1, "id": id, "from": from, "to": to, "type": "text", "created_ms": now_ms(),
        "origin": "person", "body": body});
    if let Some(t) = ticket {
        m["ticket"] = t.into();
    }
    m
}

/// The request for `body` (which holds `client_id` like every phone body) with `env`.
fn request_for(to: &str, ticket: Option<&str>, body: &Value, env: Option<Value>) -> Value {
    let mut r = body.clone();
    r["to"] = to.into();
    if let Some(t) = ticket {
        r["ticket"] = t.into();
    }
    if let Some(e) = env {
        r["envelope"] = e;
    }
    r
}

async fn upload(t: &T, p: &(String, String), bytes: &[u8]) -> (String, String) {
    use sha2::{Digest, Sha256};
    let r = t
        .http
        .post(format!("{}/v1/phone/blobs", t.base))
        .header("X-Orch-Phone", &p.0)
        .header("Authorization", format!("Bearer {}", p.1))
        .header("Content-Type", "audio/m4a")
        .body(bytes.to_vec())
        .send()
        .await
        .unwrap();
    assert_eq!(r.status(), 201);
    let v: Value = r.json().await.unwrap();
    (
        v["blob_id"].as_str().unwrap().to_string(),
        hex::encode(Sha256::digest(bytes)),
    )
}

const TICKET: &str = "t_q3sum1";

fn pin_body(cid: &str, anchor: Value) -> Value {
    json!({"client_id": cid, "feedback": {"artifact_id": "a_74db4d487faf", "artifact_rev": "f_0123456789abcdef",
        "verdict": "changes", "pins": [{"n": 1, "anchor": anchor, "text": "Wrong total here."}]}})
}

#[tokio::test]
async fn signed_only_takes_a_location_a_timed_recording_and_a_pinned_comment_in_whole_numbers() {
    let t = start().await;
    let a = t.add_ws("A").await;
    let k = key(7);
    let p = pair_with_key(&t, &a, Some(&k)).await;
    let (blob, sha) = upload(&t, &p, &[9u8; 64]).await;
    signed_only(&t, true).await;
    let cids = [
        "11111111-1111-4111-8111-111111111111",
        "22222222-2222-4222-8222-222222222222",
        "33333333-3333-4333-8333-333333333333",
    ];
    let location = json!({"client_id": cids[0], "location": {"lat_e6": 47050200, "lon_e6": -8309300,
        "label": "Luzern Bahnhof", "accuracy_m": 12}});
    let recording = json!({"client_id": cids[1], "attachments": [{"blob_id": blob, "kind": "voice",
        "name": "voice.m4a", "size": 64, "mime": "audio/m4a", "duration": 7}]});
    let pinned = pin_body(
        cids[2],
        json!({"type": "pdf", "page": 2, "x_e6": 420000, "y_e6": 180000}),
    );
    let files = json!([{"blob_id": blob, "size": 64, "sha256": sha}]);
    for (n, (body, ticket, files)) in [
        (&location, None, None),
        (&recording, Some(TICKET), Some(&files)),
        (&pinned, Some(TICKET), None),
    ]
    .into_iter()
    .enumerate()
    {
        let id = format!("m_aaaaaaaaaaaaaac{n}");
        let mut m = signed_msg(&id, &p.0, &a.id, ticket, body);
        if let Some(f) = files {
            m["files"] = f.clone();
        }
        let env = envelope(&k, &signed_bytes(&m));
        let (s, v) = t
            .phone(
                &p,
                "POST",
                "/v1/phone/send",
                Some(request_for(&a.id, ticket, body, Some(env.clone()))),
            )
            .await;
        assert_eq!(s, 201, "case {n}: {v}");
        assert_eq!(v["id"], id.as_str());
        let inbox = t.inbox(&a).await;
        let got = inbox
            .iter()
            .find(|m| m["id"] == id.as_str())
            .expect("in the inbox");
        assert_eq!(got["envelope"], env, "case {n}: handed over unchanged");
        assert_eq!(&got["body"], body, "case {n}: the body is the signed one");
    }
}

/// (what, signed body or none = unsigned, request body, ticket, with the file list, expected error)
type Case = (
    &'static str,
    Option<Value>,
    Value,
    Option<&'static str>,
    bool,
    &'static str,
);

#[tokio::test]
async fn signed_only_refuses_the_older_forms_and_every_changed_whole_number() {
    let t = start().await;
    let a = t.add_ws("A").await;
    let k = key(7);
    let p = pair_with_key(&t, &a, Some(&k)).await;
    let (blob, sha) = upload(&t, &p, &[9u8; 64]).await;
    signed_only(&t, true).await;
    let cid = "44444444-4444-4444-8444-444444444444";
    let loc = |l: Value| json!({"client_id": cid, "location": l});
    let rec = |d: Value| {
        json!({"client_id": cid, "attachments": [{"blob_id": blob, "kind": "voice", "name": "voice.m4a",
            "size": 64, "mime": "audio/m4a", "duration": d}]})
    };
    let files = json!([{"blob_id": blob, "size": 64, "sha256": sha}]);
    let whole = json!({"lat_e6": 47050200, "lon_e6": 8309300});
    let degrees = json!({"lat": 47.0502, "lon": 8.3093});
    let spot = json!({"type": "image", "x_e6": 420000, "y_e6": 180000});
    let cases: Vec<Case> = vec![
        (
            "degrees, unsigned",
            None,
            loc(degrees.clone()),
            None,
            false,
            "missing_signature",
        ),
        (
            "whole numbers, unsigned",
            None,
            loc(whole.clone()),
            None,
            false,
            "missing_signature",
        ),
        (
            "degrees in the signed bytes",
            Some(loc(degrees.clone())),
            loc(degrees.clone()),
            None,
            false,
            "bad_json",
        ),
        (
            "signed whole, sent as degrees",
            Some(loc(whole.clone())),
            loc(degrees.clone()),
            None,
            false,
            "signed_mismatch",
        ),
        (
            "one millionth moved",
            Some(loc(whole.clone())),
            loc(json!({"lat_e6": 47050201, "lon_e6": 8309300})),
            None,
            false,
            "signed_mismatch",
        ),
        (
            "the sign flipped",
            Some(loc(whole.clone())),
            loc(json!({"lat_e6": 47050200, "lon_e6": -8309300})),
            None,
            false,
            "signed_mismatch",
        ),
        (
            "accuracy added after signing",
            Some(loc(whole.clone())),
            loc(json!({"lat_e6": 47050200, "lon_e6": 8309300, "accuracy_m": 5})),
            None,
            false,
            "signed_mismatch",
        ),
        (
            "both forms in one location",
            Some(loc(whole.clone())),
            loc(json!({"lat_e6": 47050200, "lon_e6": 8309300, "lat": 47.0502, "lon": 8.3093})),
            None,
            false,
            "invalid",
        ),
        (
            "recording length, unsigned",
            None,
            rec(json!(7)),
            Some(TICKET),
            false,
            "missing_signature",
        ),
        (
            "recording length with a fraction in the signed bytes",
            Some(rec(json!(7.4))),
            rec(json!(7.4)),
            Some(TICKET),
            true,
            "bad_json",
        ),
        (
            "signed 7 seconds, sent 7.4",
            Some(rec(json!(7))),
            rec(json!(7.4)),
            Some(TICKET),
            true,
            "signed_mismatch",
        ),
        (
            "signed 7 seconds, sent 8",
            Some(rec(json!(7))),
            rec(json!(8)),
            Some(TICKET),
            true,
            "signed_mismatch",
        ),
        (
            "pin, unsigned",
            None,
            pin_body(cid, spot.clone()),
            Some(TICKET),
            false,
            "missing_signature",
        ),
        (
            "pin as a fraction in the signed bytes",
            Some(pin_body(
                cid,
                json!({"type": "image", "x": 0.42, "y": 0.18}),
            )),
            pin_body(cid, json!({"type": "image", "x": 0.42, "y": 0.18})),
            Some(TICKET),
            false,
            "bad_json",
        ),
        (
            "pin moved after signing",
            Some(pin_body(cid, spot.clone())),
            pin_body(
                cid,
                json!({"type": "image", "x_e6": 420000, "y_e6": 180001}),
            ),
            Some(TICKET),
            false,
            "signed_mismatch",
        ),
        (
            "signed spot, sent as a fraction",
            Some(pin_body(cid, spot.clone())),
            pin_body(cid, json!({"type": "image", "x": 0.42, "y": 0.18})),
            Some(TICKET),
            false,
            "signed_mismatch",
        ),
    ];
    for (n, (what, signed, req, ticket, with_files, want)) in cases.into_iter().enumerate() {
        let env = signed.map(|b| {
            let mut m = signed_msg(&format!("m_aaaaaaaaaaaaab{n:02}"), &p.0, &a.id, ticket, &b);
            if with_files {
                m["files"] = files.clone();
            }
            envelope(&k, &signed_bytes(&m))
        });
        let (s, v) = t
            .phone(
                &p,
                "POST",
                "/v1/phone/send",
                Some(request_for(&a.id, ticket, &req, env)),
            )
            .await;
        assert_eq!((s, v["error"].as_str()), (422, Some(want)), "{what}: {v}");
    }
    let inbox = t.inbox(&a).await;
    assert!(
        !inbox.iter().any(|m| m["from"] == p.0.as_str()),
        "nothing refused reaches the workspace: {inbox:?}"
    );
    // With signed only off the older forms still go through, unsigned (phones before this change).
    signed_only(&t, false).await;
    let (s, v) = t
        .phone(
            &p,
            "POST",
            "/v1/phone/send",
            Some(request_for(&a.id, None, &loc(degrees), None)),
        )
        .await;
    assert_eq!(s, 201, "{v}");
}
