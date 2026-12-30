//! Network reach, the relay part (ORCH-5234, contracts/reach-link.md): joining with a code, signed calls, only the own
//! workspace's requests, one answer each, the log, the hint, sealed files and removal.
mod common;
use base64::engine::general_purpose::URL_SAFE_NO_PAD as B64URL;
use base64::Engine;
use common::*;
use ed25519_dalek::Signer as _;
use p256::ecdsa::signature::RandomizedSigner;
use serde_json::{json, Value};
use sha2::{Digest, Sha256};

const ORIGIN: &str = "https://relay.test";

fn now() -> i64 {
    orch_relay::util::now()
}

fn b64(b: &[u8]) -> String {
    B64URL.encode(b)
}

fn mid(prefix: &str) -> String {
    const C: &[u8] = b"0123456789ABCDEFGHJKMNPQRSTVWXYZ";
    let r = orch_relay::util::rand_token("", 32);
    let s: String = Sha256::digest(r.as_bytes())[..26]
        .iter()
        .map(|b| C[(*b % 32) as usize] as char)
        .collect();
    format!("{prefix}{s}")
}

fn sealed_bytes(n: usize) -> Vec<u8> {
    let mut v = b"OMS1".to_vec();
    v.extend(std::iter::repeat_n(7u8, 65 + 16 + 4 + n));
    v
}

fn inline() -> Value {
    json!({"inline": b64(&sealed_bytes(20))})
}

struct Side {
    w: Ws,
    key: ed25519_dalek::SigningKey,
}

impl Side {
    async fn new(t: &T, name: &str) -> Side {
        let w = t.add_ws(name).await;
        let key = ed25519_dalek::SigningKey::from_bytes(&Sha256::digest(name.as_bytes()).into());
        let body = json!({"alg": "ed25519", "public_key": b64(key.verifying_key().as_bytes())});
        let (s, v) = t.call(&w, "PUT", "/v1/me/signing-key", Some(body)).await;
        assert_eq!(s, 201, "{v}");
        Side { w, key }
    }

    fn env(&self, signed: &Value) -> Value {
        let signed = serde_json::to_vec(signed).unwrap();
        let sig = self
            .key
            .sign(&orch_relay::msgsig::signature_input("msg", &signed));
        json!({"envelope": {"sig_v": 1, "key_id": orch_relay::msgsig::key_id(self.key.verifying_key().as_bytes()),
            "signed": b64(&signed), "sig": b64(&sig.to_bytes())}})
    }

    fn body(&self, to: &str, action: &str) -> Value {
        let at = now() * 1000;
        json!({"v": 1, "id": mid("rq_"), "from": self.w.id, "to": to, "type": "reach", "action": action,
            "created_ms": at, "expires_ms": at + 120_000, "sealed": inline()})
    }

    async fn send(&self, t: &T, body: &Value) -> (u16, Value) {
        t.call(&self.w, "POST", "/v1/reach/requests", Some(self.env(body)))
            .await
    }

    async fn results(&self, t: &T) -> Vec<Value> {
        let (s, v) = t.call(&self.w, "GET", "/v1/reach/results", None).await;
        assert_eq!(s, 200, "{v}");
        v["items"].as_array().unwrap().clone()
    }

    async fn code(&self, t: &T) -> String {
        let (s, v) = t.call(&self.w, "POST", "/v1/reach/codes", None).await;
        assert_eq!(s, 201, "{v}");
        v["code"].as_str().unwrap().into()
    }
}

struct Computer {
    key: p256::ecdsa::SigningKey,
    id: String,
    token: String,
}

impl Computer {
    fn new() -> Computer {
        Computer {
            key: p256::ecdsa::SigningKey::random(&mut rand::rngs::OsRng),
            id: String::new(),
            token: String::new(),
        }
    }

    fn sign(&self, data: &[u8]) -> Vec<u8> {
        let s: p256::ecdsa::Signature = self.key.sign_with_rng(&mut rand::rngs::OsRng, data);
        s.normalize_s().unwrap_or(s).to_bytes().to_vec()
    }

    fn pub33(&self) -> Vec<u8> {
        self.key
            .verifying_key()
            .to_encoded_point(true)
            .as_bytes()
            .to_vec()
    }

    async fn join(&mut self, t: &T, code: &str, origin: &str) -> (u16, Value) {
        let proof = self.sign(&orch_relay::reach::join_text(
            origin,
            code,
            "Muster AG server",
        ));
        let r = reqwest::Client::new()
            .post(format!("{}/v1/reach/computer/join", t.base))
            .json(&json!({"code": code, "name": "Muster AG server", "sign_key": b64(&self.pub33()), "proof": b64(&proof)}))
            .send()
            .await
            .unwrap();
        let s = r.status().as_u16();
        let v: Value = r.json().await.unwrap();
        if s == 201 {
            self.id = v["computer"].as_str().unwrap().into();
            self.token = v["token"].as_str().unwrap().into();
        }
        (s, v)
    }

    fn req(&self, t: &T, method: &str, path: &str, body: &[u8]) -> reqwest::RequestBuilder {
        let at = now();
        let sig = self.sign(&orch_relay::mac::call_text(ORIGIN, method, path, body, at));
        reqwest::Client::new()
            .request(
                reqwest::Method::from_bytes(method.as_bytes()).unwrap(),
                format!("{}{path}", t.base),
            )
            .header("X-Orch-Computer", &self.id)
            .header("Authorization", format!("Bearer {}", self.token))
            .header("X-Orch-Mac-Sig", format!("t={at},sig={}", b64(&sig)))
            .body(body.to_vec())
    }

    async fn call(&self, t: &T, method: &str, path: &str, body: Option<Value>) -> (u16, Value) {
        let b = body
            .map(|b| serde_json::to_vec(&b).unwrap())
            .unwrap_or_default();
        let r = self.req(t, method, path, &b).send().await.unwrap();
        let s = r.status().as_u16();
        (s, r.json().await.unwrap_or(Value::Null))
    }

    async fn waiting(&self, t: &T) -> Vec<Value> {
        let (s, v) = self
            .call(t, "GET", "/v1/reach/computer/requests", None)
            .await;
        assert_eq!(s, 200, "{v}");
        v["items"].as_array().unwrap().clone()
    }

    fn env(&self, purpose: &str, signed: &Value) -> Value {
        self.env_of(purpose, &serde_json::to_vec(signed).unwrap())
    }

    fn env_of(&self, purpose: &str, signed: &[u8]) -> Value {
        let sig = self.sign(&orch_relay::macsig::signature_input(purpose, signed));
        json!({"envelope": {"sig_v": 2, "key_id": orch_relay::macsig::key_id(&self.pub33()),
            "signed": b64(signed), "sig": b64(&sig)}})
    }

    async fn answer(&self, t: &T, ws: &str, reply_to: &str, more: Value) -> (u16, Value) {
        let mut m = json!({"v": 1, "id": mid("ra_"), "from": self.id, "to": ws, "type": "reach_result",
            "reply_to": reply_to, "status": "done", "created_ms": now() * 1000});
        for (k, v) in more.as_object().unwrap() {
            m[k] = v.clone();
        }
        self.call(
            t,
            "POST",
            "/v1/reach/computer/results",
            Some(self.env("msg", &m)),
        )
        .await
    }
}

async fn joined(t: &T, s: &Side) -> Computer {
    let mut c = Computer::new();
    let (code, v) = c.join(t, &s.code(t).await, ORIGIN).await;
    assert_eq!(code, 201, "{v}");
    assert_eq!(v["workspace"]["id"], s.w.id);
    c
}

#[tokio::test]
async fn a_code_joins_one_computer_to_its_workspace_and_opens_nothing_else() {
    let t = start().await;
    let a = Side::new(&t, "Pilatus").await;
    let code = a.code(&t).await;
    let mut c = Computer::new();
    // the proof is for this relay only
    assert_eq!(
        c.join(&t, &code, "https://other.test").await.1["error"],
        "bad_proof"
    );
    assert_eq!(c.join(&t, &code, ORIGIN).await.0, 201);
    let again = Computer::new().join(&t, &code, ORIGIN).await;
    assert_eq!(again.0, 410, "a code counts once: {}", again.1);
    // the same key never joins twice
    let second = a.code(&t).await;
    let mut same = Computer::new();
    same.key = c.key.clone();
    assert_eq!(
        same.join(&t, &second, ORIGIN).await.1["error"],
        "wrong_kind"
    );
    // an old code
    t.app
        .db
        .lock()
        .unwrap()
        .execute("UPDATE reach_codes SET created_at=created_at-1801", [])
        .unwrap();
    assert_eq!(Computer::new().join(&t, &second, ORIGIN).await.0, 410);
    // removed before anyone joined: the code is gone too
    let (_, v) = t.call(&a.w, "POST", "/v1/reach/codes", None).await;
    let path = format!("/v1/reach/computers/{}", v["computer"].as_str().unwrap());
    assert_eq!(t.call(&a.w, "DELETE", &path, None).await.0, 404);
    let third = v["code"].as_str().unwrap();
    assert_eq!(Computer::new().join(&t, third, ORIGIN).await.0, 410);
    // its token is no phone's, no Mac's and no workspace's
    for path in ["/v1/phone/workspaces", "/v1/computer/places", "/v1/whoami"] {
        assert_eq!(c.call(&t, "GET", path, None).await.0, 401, "{path}");
    }
    let (s, v) = c.call(&t, "GET", "/v1/reach/computer/place", None).await;
    assert_eq!((s, &v["name"]), (200, &json!("Pilatus")));
    let (_, v) = t.call(&a.w, "GET", "/v1/reach/computers", None).await;
    assert_eq!(v["items"][0]["name"], "Muster AG server");
    assert_eq!(v["items"][0]["online"], true);
    assert!(!v.to_string().contains(&c.token));
}

#[tokio::test]
async fn every_call_of_the_computer_is_signed_once_and_by_its_own_key() {
    let t = start().await;
    let a = Side::new(&t, "Pilatus").await;
    let c = joined(&t, &a).await;
    let path = "/v1/reach/computer/place";
    let r = c.req(&t, "GET", path, b"").build().unwrap();
    let again = r.try_clone().unwrap();
    let http = reqwest::Client::new();
    assert_eq!(http.execute(r).await.unwrap().status(), 200);
    assert_eq!(http.execute(again).await.unwrap().status(), 409);
    let plain = http
        .get(format!("{}{path}", t.base))
        .header("X-Orch-Computer", &c.id)
        .header("Authorization", format!("Bearer {}", c.token));
    assert!(plain.send().await.unwrap().status().is_client_error());
    let mut thief = Computer::new();
    (thief.id, thief.token) = (c.id.clone(), c.token.clone());
    assert!(thief.call(&t, "GET", path, None).await.0 >= 400);
}

#[tokio::test]
async fn a_request_goes_there_once_its_answer_comes_back_once_and_both_are_logged() {
    let t = start().await;
    let a = Side::new(&t, "Pilatus").await;
    let c = joined(&t, &a).await;
    let m = a.body(&c.id, "reach.run");
    let rid = m["id"].as_str().unwrap();
    assert_eq!(a.send(&t, &m).await.0, 201);
    assert_eq!(a.send(&t, &m).await.1["status"], "duplicate");
    let mut other = m.clone();
    other["sealed"] = json!({"inline": b64(&sealed_bytes(21))});
    assert_eq!(a.send(&t, &other).await.1["error"], "replayed");
    let got = c.waiting(&t).await;
    assert_eq!((got.len(), &got[0]["id"]), (1, &m["id"]));
    let ack = json!({"id": rid});
    let (s, _) = c
        .call(&t, "POST", "/v1/reach/computer/ack", Some(ack))
        .await;
    assert_eq!(s, 200);
    assert!(
        c.waiting(&t).await.is_empty(),
        "taken: not handed out again"
    );
    // shapes the contract does not know
    for bad in [
        json!({"status": "refused"}),
        json!({"status": "refused", "reason": "nope"}),
        json!({"reason": "off"}),
        json!({"status": "cancelled", "reason": "off", "sealed": inline()}),
        json!({"extra": 1}),
        json!({"from": "ph_aaaaaaaaaa"}),
    ] {
        assert!(
            c.answer(&t, &a.w.id, rid, bad.clone()).await.0 >= 400,
            "{bad}"
        );
    }
    let (s, v) = c
        .answer(&t, &a.w.id, rid, json!({"sealed": inline()}))
        .await;
    assert_eq!(s, 201, "{v}");
    let (s, v) = c.answer(&t, &a.w.id, rid, json!({})).await;
    assert_eq!((s, &v["error"]), (409, &json!("no_request")));
    let got = a.results(&t).await;
    assert_eq!(got.len(), 1);
    let ids = json!({"ids": [got[0]["id"]]});
    t.call(&a.w, "POST", "/v1/reach/results/ack", Some(ids))
        .await;
    assert!(a.results(&t).await.is_empty());
    let (_, v) = t.call(&a.w, "GET", "/v1/reach/log", None).await;
    let l = &v["items"][0];
    assert_eq!(
        (&l["id"], &l["status"], &l["action"]),
        (&m["id"], &json!("done"), &json!("reach.run"))
    );
    assert!(l["back"].as_i64().unwrap() > 0 && l["size"].as_i64().unwrap() > 0);
    // the message is gone after a day, its line in the log is not: the id never works again
    t.app
        .db
        .lock()
        .unwrap()
        .execute("DELETE FROM mac_msgs WHERE id=?1", [rid])
        .unwrap();
    assert_eq!(a.send(&t, &m).await.1["error"], "replayed");
    assert!(c.waiting(&t).await.is_empty());
}

#[tokio::test]
async fn only_the_own_workspace_reaches_a_computer_and_no_mac_message_does() {
    let t = start().await;
    let a = Side::new(&t, "Pilatus").await;
    let b = Side::new(&t, "Rigi").await;
    let c = joined(&t, &a).await;
    let (s, v) = b.send(&t, &b.body(&c.id, "reach.run")).await;
    assert_eq!((s, &v["error"]), (403, &json!("not_reachable")));
    let (_, v) = t.call(&b.w, "GET", "/v1/reach/computers", None).await;
    assert_eq!(v["items"], json!([]));
    let path = format!("/v1/reach/computers/{}", c.id);
    assert_eq!(t.call(&b.w, "DELETE", &path, None).await.0, 404);
    // one workspace's name in another's envelope
    let mut m = a.body(&c.id, "reach.run");
    m["from"] = json!(b.w.id);
    assert_eq!(a.send(&t, &m).await.0, 403);
    // a request of the other job
    let mut m = a.body(&c.id, "mac.status");
    (m["type"], m["id"]) = (json!("mac"), json!(mid("mq_")));
    let (s, v) = t
        .call(&a.w, "POST", "/v1/mac/requests", Some(a.env(&m)))
        .await;
    assert_eq!((s, &v["error"]), (403, &json!("wrong_kind")));
    // an answer to another workspace
    let m = a.body(&c.id, "reach.run");
    a.send(&t, &m).await;
    let (s, _) = c
        .answer(&t, &b.w.id, m["id"].as_str().unwrap(), json!({}))
        .await;
    assert_eq!(s, 403);
    assert!(b.results(&t).await.is_empty());
    // nothing of it is on the Mac's own list of results
    c.answer(&t, &a.w.id, m["id"].as_str().unwrap(), json!({}))
        .await;
    let (_, v) = t.call(&a.w, "GET", "/v1/mac/results", None).await;
    assert_eq!(v["items"], json!([]));
}

#[tokio::test]
async fn a_request_nobody_took_ends_after_two_minutes_with_a_hint() {
    let t = start().await;
    let a = Side::new(&t, "Pilatus").await;
    let c = joined(&t, &a).await;
    let mut long = a.body(&c.id, "reach.run");
    long["expires_ms"] = json!(long["created_ms"].as_i64().unwrap() + 120_001);
    assert_eq!(a.send(&t, &long).await.0, 422);
    let m = a.body(&c.id, "reach.run");
    a.send(&t, &m).await;
    t.app
        .db
        .lock()
        .unwrap()
        .execute("UPDATE mac_msgs SET expires_ms=1", [])
        .unwrap();
    assert!(c.waiting(&t).await.is_empty());
    let got = a.results(&t).await;
    assert_eq!(
        (&got[0]["relay"], &got[0]["reply_to"]),
        (&json!(true), &m["id"])
    );
    let ack = json!({"id": m["id"]});
    let (s, _) = c
        .call(&t, "POST", "/v1/reach/computer/ack", Some(ack))
        .await;
    assert_eq!(s, 410);
    let (_, v) = t.call(&a.w, "GET", "/v1/reach/log", None).await;
    assert_eq!(v["items"][0]["status"], "not_delivered");
}

#[tokio::test]
async fn the_key_check_goes_both_ways_and_a_sealed_file_only_to_its_workspace() {
    let t = start().await;
    let a = Side::new(&t, "Pilatus").await;
    let b = Side::new(&t, "Rigi").await;
    let c = joined(&t, &a).await;
    let at = now() * 1000;
    let step = json!({"v": 1, "id": mid("rk_"), "from": c.id, "to": a.w.id, "type": "reach_check",
        "round": mid("kr_"), "step": "commit", "value": b64(&[5u8; 32]), "created_ms": at});
    let path = "/v1/reach/computer/results";
    let (s, v) = c.call(&t, "POST", path, Some(c.env("msg", &step))).await;
    assert_eq!(s, 201, "{v}");
    assert_eq!(a.results(&t).await[0]["id"], step["id"]);
    let mut back = step.clone();
    (back["id"], back["from"], back["to"]) = (json!(mid("rk_")), json!(a.w.id), json!(c.id));
    (back["step"], back["expires_ms"]) = (json!("nonce"), json!(at + 120_000));
    assert_eq!(a.send(&t, &back).await.0, 201);
    assert_eq!(c.waiting(&t).await[0]["id"], back["id"]);
    // a step of the other side's is refused
    back["step"] = json!("reveal");
    back["id"] = json!(mid("rk_"));
    assert_eq!(a.send(&t, &back).await.0, 422);

    let m = a.body(&c.id, "reach.run");
    a.send(&t, &m).await;
    let data = sealed_bytes(100_000);
    let r = c.req(&t, "POST", "/v1/reach/computer/blobs", &data);
    let r = r.send().await.unwrap();
    assert_eq!(r.status(), 201);
    let up: Value = r.json().await.unwrap();
    let get = |s: &Side| {
        t.http
            .get(format!(
                "{}/v1/reach/blobs/{}",
                t.base,
                up["blob_id"].as_str().unwrap()
            ))
            .header("X-Orch-Workspace", &s.w.id)
            .header("Authorization", format!("Bearer {}", s.w.token))
            .send()
    };
    assert_eq!(get(&a).await.unwrap().status(), 404, "no message names it");
    let (s, v) = c
        .answer(
            &t,
            &a.w.id,
            m["id"].as_str().unwrap(),
            json!({"sealed": up}),
        )
        .await;
    assert_eq!(s, 201, "{v}");
    assert_eq!(get(&b).await.unwrap().status(), 404);
    assert_eq!(get(&a).await.unwrap().bytes().await.unwrap().to_vec(), data);
}

#[tokio::test]
async fn a_computer_cannot_fill_the_relay_with_key_check_steps() {
    let t = start().await;
    let a = Side::new(&t, "Pilatus").await;
    let c = joined(&t, &a).await;
    let path = "/v1/reach/computer/results";
    let step = || {
        json!({"v": 1, "id": mid("rk_"), "from": c.id, "to": a.w.id, "type": "reach_check",
            "round": mid("kr_"), "step": "commit", "value": b64(&[5u8; 32]), "created_ms": now() * 1000})
    };
    // blanks around the fields are not stored
    let mut padded = serde_json::to_vec(&step()).unwrap();
    padded.splice(1..1, vec![b' '; 2000]);
    let (s, v) = c
        .call(&t, "POST", path, Some(c.env_of("msg", &padded)))
        .await;
    assert_eq!((s, v["error"].as_str()), (422, Some("bad_field")), "{v}");

    let first = step();
    assert_eq!(
        c.call(&t, "POST", path, Some(c.env("msg", &first))).await.0,
        201
    );
    for _ in 1..20 {
        assert_eq!(
            c.call(&t, "POST", path, Some(c.env("msg", &step())))
                .await
                .0,
            201
        );
    }
    let (s, v) = c.call(&t, "POST", path, Some(c.env("msg", &step()))).await;
    assert_eq!((s, v["error"].as_str()), (429, Some("rate_limited")), "{v}");
    // the same bytes again are no new step
    assert_eq!(
        c.call(&t, "POST", path, Some(c.env("msg", &first))).await.0,
        200
    );
    // a minute later the ones that wait still count
    let sql = |q: &str| t.app.db.lock().unwrap().execute(q, []).unwrap();
    sql("UPDATE mac_counts SET at=at-61");
    assert_eq!(
        c.call(&t, "POST", path, Some(c.env("msg", &step())))
            .await
            .0,
        429
    );
    sql("DELETE FROM mac_msgs WHERE kind='rcheck'");
    assert_eq!(
        c.call(&t, "POST", path, Some(c.env("msg", &step())))
            .await
            .0,
        201
    );
    // the workspace's own steps and the answers to its requests are not held back
    let m = a.body(&c.id, "reach.run");
    assert_eq!(a.send(&t, &m).await.0, 201);
    let (s, v) = c
        .answer(&t, &a.w.id, m["id"].as_str().unwrap(), json!({}))
        .await;
    assert_eq!(s, 201, "{v}");
}

#[tokio::test]
async fn a_removed_computer_is_out_at_once_and_the_log_stays() {
    let t = start().await;
    let a = Side::new(&t, "Pilatus").await;
    let c = joined(&t, &a).await;
    a.send(&t, &a.body(&c.id, "reach.run")).await;
    let (_, v) = t.admin_json("GET", "/admin/api/reach", None).await;
    assert_eq!(
        (
            v["computers"].as_array().unwrap().len(),
            v["log"].as_array().unwrap().len()
        ),
        (1, 1)
    );
    // it waits for work while it is removed
    let wait = c.call(&t, "GET", "/v1/reach/computer/requests?wait=20", None);
    c.call(
        &t,
        "POST",
        "/v1/reach/computer/ack",
        Some(json!({"id": c.waiting(&t).await[0]["id"]})),
    )
    .await;
    let path = format!("/v1/reach/computers/{}", c.id);
    let (w, d) = tokio::join!(wait, async {
        tokio::time::sleep(std::time::Duration::from_millis(300)).await;
        t.call(&a.w, "DELETE", &path, None).await
    });
    assert_eq!((w.0, d.0), (401, 200));
    let (s, _) = a.send(&t, &a.body(&c.id, "reach.run")).await;
    assert_eq!(s, 403);
    let (_, v) = t.admin_json("GET", "/admin/api/reach", None).await;
    assert_eq!(
        (
            v["computers"].as_array().unwrap().len(),
            v["log"].as_array().unwrap().len()
        ),
        (0, 1)
    );
    // the computer's own way out, and the admin's
    let c = joined(&t, &a).await;
    let (s, _) = c
        .call(&t, "POST", "/v1/reach/computer/leave", Some(json!({})))
        .await;
    assert_eq!(s, 200);
    let c = joined(&t, &a).await;
    let path = format!("/admin/api/reach/{}", c.id);
    assert_eq!(t.admin_json("DELETE", &path, None).await.0, 200);
    assert_eq!(
        c.call(&t, "GET", "/v1/reach/computer/place", None).await.0,
        401
    );
}

#[tokio::test]
async fn the_switch_there_is_shown_to_its_workspace_with_the_time_of_the_change() {
    let t = start().await;
    let a = Side::new(&t, "Pilatus").await;
    let c = joined(&t, &a).await;
    let path = "/v1/reach/computer/switch";
    let shown = || async {
        let (_, v) = t.call(&a.w, "GET", "/v1/reach/computers", None).await;
        v["items"][0]["switch"].clone()
    };
    assert_eq!(shown().await, Value::Null, "nothing told yet");
    assert_eq!(
        c.call(&t, "PUT", path, Some(json!({"on": true}))).await.0,
        200
    );
    assert_eq!(shown().await["on"], true);
    // the same again keeps the time, a change moves it
    let age = "UPDATE reach_computers SET switched_at=switched_at-600";
    t.app.db.lock().unwrap().execute(age, []).unwrap();
    let old = shown().await["since"].clone();
    c.call(&t, "PUT", path, Some(json!({"on": true}))).await;
    assert_eq!(shown().await["since"], old);
    c.call(&t, "PUT", path, Some(json!({"on": false}))).await;
    let off = shown().await;
    assert_eq!(off["on"], false);
    assert_ne!(off["since"], old);
    for wrong in [json!({}), json!({"on": "yes"})] {
        assert_eq!(c.call(&t, "PUT", path, Some(wrong)).await.0, 422);
    }
    // only the computer itself says it
    assert_eq!(
        t.call(&a.w, "PUT", path, Some(json!({"on": true}))).await.0,
        401
    );
}
