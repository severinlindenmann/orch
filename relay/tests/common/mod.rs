#![allow(dead_code)]
use orch_relay::push::FakePusher;
use orch_relay::state::{App, AppState, Config};
use rand::Rng;
use serde_json::{json, Value};
use std::future::IntoFuture;
use std::sync::Arc;

static PERSON_N: std::sync::atomic::AtomicUsize = std::sync::atomic::AtomicUsize::new(1);

pub const ADMIN: &str = "admin-token-for-tests-0123456789abcdef";

pub struct T {
    pub base: String,
    pub admin: String,
    pub app: AppState,
    pub push: Arc<FakePusher>,
    /// Stand-in for our transcription service, already in the app (nothing is set up until a test saves it).
    pub svc: Arc<orch_relay::transcribe::FakeOwnService>,
    pub http: reqwest::Client,
    pub dir: tempfile::TempDir,
}

pub struct Ws {
    pub id: String,
    pub token: String,
}

async fn bind() -> tokio::net::TcpListener {
    loop {
        let p = rand::thread_rng().gen_range(18000..19000);
        if let Ok(l) = tokio::net::TcpListener::bind(("127.0.0.1", p)).await {
            return l;
        }
    }
}

pub async fn start() -> T {
    start_in(tempfile::tempdir().unwrap()).await
}

/// A relay on a data folder that may hold the data of an earlier one.
async fn start_in(dir: tempfile::TempDir) -> T {
    let (pl, al) = (bind().await, bind().await);
    let base = format!("http://{}", pl.local_addr().unwrap());
    let admin = format!("http://{}", al.local_addr().unwrap());
    let cfg = Config {
        public_listen: String::new(),
        admin_listen: String::new(),
        data_dir: dir.path().to_path_buf(),
        master_key_file: dir.path().join("master.key"),
        admin_token: ADMIN.into(),
        public_url: "https://relay.test".into(),
        install_ref: "develop".into(),
        apns: None,
        update_note: dir.path().join("update-note.json"),
    };
    let push = Arc::new(FakePusher::default());
    let app = App::new(cfg, [7u8; 32], push.clone()).unwrap();
    let svc = Arc::new(orch_relay::transcribe::FakeOwnService::default());
    *app.own_service.lock().unwrap() = svc.clone();
    tokio::spawn(
        axum::serve(
            pl,
            orch_relay::api::router(app.clone())
                .into_make_service_with_connect_info::<std::net::SocketAddr>(),
        )
        .into_future(),
    );
    tokio::spawn(axum::serve(al, orch_relay::admin::router(app.clone())).into_future());
    T {
        base,
        admin,
        app,
        push,
        svc,
        http: reqwest::Client::new(),
        dir,
    }
}

pub fn mid() -> String {
    orch_relay::util::rand_id("m_", 16)
}

impl T {
    /// The relay starts again on the same data, as after an update.
    pub async fn restart(self) -> T {
        start_in(self.dir).await
    }

    /// Turn a paired phone into an old browser link (ORCH-1197 kind `browser`; since ORCH-4140 the admin makes no
    /// new ones), with the Web app on for the workspaces it reaches, so it keeps them.
    pub fn as_old_browser(&self, id: &str) {
        let c = self.app.db.lock().unwrap();
        c.execute(
            "UPDATE phones SET kind='browser', grant_ws=workspaces WHERE id=?1",
            [id],
        )
        .unwrap();
        c.execute(
            "UPDATE workspaces SET web_app=1 WHERE id IN (SELECT j.value FROM phones p, json_each(p.workspaces) j WHERE p.id=?1)",
            [id],
        )
        .unwrap();
    }

    /// Save our transcription service straight in the database (the shared credential `orch-transcription`).
    pub fn save_transcription_service(&self) {
        orch_relay::shared::put_item(
            &self.app.db.lock().unwrap(),
            &self.app.key,
            "credentials",
            orch_relay::shared::MEETING_SERVICE,
            &json!({"url": "http://transcription.example:8104", "token": format!("ort_{}", "a".repeat(43))}),
        )
        .unwrap();
    }

    pub async fn admin_json(&self, method: &str, path: &str, body: Option<Value>) -> (u16, Value) {
        let m = reqwest::Method::from_bytes(method.as_bytes()).unwrap();
        let mut r = self
            .http
            .request(m, format!("{}{}", self.admin, path))
            .header("X-Orch-Admin", ADMIN);
        if let Some(b) = body {
            r = r.json(&b);
        }
        let resp = r.send().await.unwrap();
        let s = resp.status().as_u16();
        (s, resp.json().await.unwrap_or(Value::Null))
    }

    pub async fn add_ws(&self, name: &str) -> Ws {
        let (s, v) = self
            .admin_json(
                "POST",
                "/admin/api/workspaces",
                Some(json!({"name": name, "description": "d", "tags": ["x"]})),
            )
            .await;
        assert_eq!(s, 201, "{v}");
        Ws {
            id: v["id"].as_str().unwrap().into(),
            token: v["token"].as_str().unwrap().into(),
        }
    }

    pub async fn rules(&self, rules: Value) {
        let (s, v) = self
            .admin_json("PUT", "/admin/api/rules", Some(json!({"rules": rules})))
            .await;
        assert_eq!(s, 200, "{v}");
        // tests start from an empty inbox: drop the refresh-hints the rule change made
        self.app
            .db
            .lock()
            .unwrap()
            .execute("DELETE FROM messages WHERE type='refresh-hint'", [])
            .unwrap();
    }

    pub async fn call(
        &self,
        w: &Ws,
        method: &str,
        path: &str,
        body: Option<Value>,
    ) -> (u16, Value) {
        let m = reqwest::Method::from_bytes(method.as_bytes()).unwrap();
        let mut r = self
            .http
            .request(m, format!("{}{}", self.base, path))
            .header("X-Orch-Workspace", &w.id)
            .header("Authorization", format!("Bearer {}", w.token));
        if let Some(b) = body {
            r = r.json(&b);
        }
        let resp = r.send().await.unwrap();
        let s = resp.status().as_u16();
        (s, resp.json().await.unwrap_or(Value::Null))
    }

    pub async fn send(&self, from: &Ws, to: &str, typ: &str, body: Value) -> (u16, Value) {
        let m = json!({"schema": "orch.msg/1", "id": mid(), "from": from.id, "to": to, "type": typ,
            "created_at": "2026-11-04T10:00:00Z", "ticket": "t_7k3f9q", "body": body});
        self.call(from, "POST", "/v1/messages", Some(m)).await
    }

    pub async fn inbox(&self, w: &Ws) -> Vec<Value> {
        self.call(w, "GET", "/v1/inbox", None).await.1["items"]
            .as_array()
            .unwrap()
            .clone()
    }

    /// A new person (unique name) with a member right on each workspace id. Returns the person id.
    pub async fn add_person_on(&self, ws: &[&str]) -> String {
        let n = PERSON_N.fetch_add(1, std::sync::atomic::Ordering::Relaxed);
        let rights: serde_json::Map<String, Value> = ws
            .iter()
            .map(|w| (w.to_string(), json!("member")))
            .collect();
        let (s, v) = self
            .admin_json(
                "POST",
                "/admin/api/people",
                Some(json!({"name": format!("Person {n}"), "workspaces": rights})),
            )
            .await;
        assert_eq!(s, 201, "{v}");
        v["id"].as_str().unwrap().to_string()
    }

    /// ORCH-4504: a phone belongs to a person. The admin makes a new person with a right on each workspace id, and
    /// they pass the sign-in page on a phone called `name`. Returns the one-time code the app exchanges.
    pub async fn phone_code(&self, ws: &[&str], name: &str) -> String {
        let person = self.add_person_on(ws).await;
        self.code_for(&person, name)
    }

    /// The same for a person who is there: what the sign-in page leaves behind (tests/phone_signin.rs walks the page).
    pub fn code_for(&self, person: &str, name: &str) -> String {
        use base64::Engine;
        use sha2::Digest;
        let (code, flow) = (
            orch_relay::util::rand_token("sc_", 32),
            orch_relay::util::rand_id("sf_", 24),
        );
        let challenge = base64::engine::general_purpose::URL_SAFE_NO_PAD
            .encode(sha2::Sha256::digest(VERIFIER.as_bytes()));
        let c = self.app.db.lock().unwrap();
        c.execute(
            "INSERT INTO phone_flows(flow,name) VALUES(?1,?2)",
            [&flow, name],
        )
        .unwrap();
        c.execute(
            "INSERT INTO signin_codes(hash,flow,workspace,person,amr,nonce,challenge,expires_at)
             VALUES(?1,?2,?3,?4,'[\"pwd\",\"otp\"]','n',?5,?6)",
            rusqlite::params![
                orch_relay::util::token_hash(&code),
                flow,
                orch_relay::phonesignin::PHONE_FLOW,
                person,
                challenge,
                orch_relay::util::now() + 600
            ],
        )
        .unwrap();
        code
    }

    /// The app exchanges its code (`extra`: `public_key`, `msg`). Returns (status, reply).
    pub async fn phone_signin(&self, code: &str, extra: Value) -> (u16, Value) {
        let mut body = json!({"code": code, "code_verifier": VERIFIER});
        for (k, v) in extra.as_object().into_iter().flatten() {
            body[k] = v.clone();
        }
        let r = self
            .http
            .post(format!("{}/v1/phone/signin/token", self.base))
            .json(&body)
            .send()
            .await
            .unwrap();
        (r.status().as_u16(), r.json().await.unwrap_or(Value::Null))
    }

    /// The person a phone belongs to.
    pub fn person_of(&self, phone: &str) -> String {
        let c = self.app.db.lock().unwrap();
        c.query_row("SELECT person_id FROM phones WHERE id=?1", [phone], |r| {
            r.get(0)
        })
        .unwrap()
    }

    /// Admin gives a person exactly these member rights (the phone follows).
    pub async fn set_rights(&self, person: &str, ws: &[&str]) {
        let rights: serde_json::Map<String, Value> = ws
            .iter()
            .map(|w| (w.to_string(), json!("member")))
            .collect();
        let (s, v) = self
            .admin_json(
                "PATCH",
                &format!("/admin/api/people/{person}"),
                Some(json!({ "workspaces": rights })),
            )
            .await;
        assert_eq!(s, 200, "{v}");
    }

    /// A person with a right on each workspace signs in on a phone. Returns (phone id, token).
    pub async fn pair_phone(&self, ws: &[&Ws]) -> (String, String) {
        let ids: Vec<&str> = ws.iter().map(|w| w.id.as_str()).collect();
        let code = self.phone_code(&ids, "Test iPhone").await;
        let (s, v) = self.phone_signin(&code, json!({})).await;
        assert_eq!(s, 201, "{v}");
        phone_of(&v)
    }

    pub async fn phone(
        &self,
        p: &(String, String),
        method: &str,
        path: &str,
        body: Option<Value>,
    ) -> (u16, Value) {
        let m = reqwest::Method::from_bytes(method.as_bytes()).unwrap();
        let mut r = self
            .http
            .request(m, format!("{}{}", self.base, path))
            .header("X-Orch-Phone", &p.0)
            .header("Authorization", format!("Bearer {}", p.1));
        if let Some(b) = body {
            r = r.json(&b);
        }
        let resp = r.send().await.unwrap();
        let s = resp.status().as_u16();
        (s, resp.json().await.unwrap_or(Value::Null))
    }
}

/// The PKCE verifier of every phone sign-in of the tests.
pub const VERIFIER: &str = "vvvvvvvvvvvvvvvvvvvvvvvvvvvvvvvvvvvvvvvvvvv";

/// (phone id, token) of a phone's sign-in reply.
pub fn phone_of(v: &Value) -> (String, String) {
    (
        v["phone_id"].as_str().unwrap().into(),
        v["token"].as_str().unwrap().into(),
    )
}

pub fn rule(from: &Ws, to: &Ws, flags: [bool; 4]) -> Value {
    json!({"from": from.id, "to": to.id, "text": flags[0], "files": flags[1], "delegate": flags[2], "start": flags[3]})
}
