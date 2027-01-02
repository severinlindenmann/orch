//! A phone signs in with the person's relay account (ORCH-6954): the only way to add one (the admin's phone code and
//! the invitation link are gone).
//! The same public-client flow as a Mac's (`mac.rs`): `/v1/phone/signin` makes a sign-in page (password, then an
//! authenticator code typed in this sign-in), which goes back to the app only (`orch://signin/back`);
//! `/v1/phone/signin/token` takes the one-time code with its PKCE verifier and answers the phone's token.
//! The phone belongs to that person and reaches what the person may, as every phone (ORCH-4504).

use crate::api::parse_body;
use crate::error::*;
use crate::mac::device_name;
use crate::state::AppState;
use crate::util::*;
use crate::{phonekeys, store};
use axum::body::Bytes;
use axum::extract::{ConnectInfo, State};
use axum::http::{HeaderMap, StatusCode};
use axum::routing::post;
use axum::{Json, Router};
use rusqlite::{params, Connection, OptionalExtension};
use serde_json::{json, Value};
use std::net::SocketAddr;

/// `signin_flows.workspace` of a phone's own sign-in.
pub const PHONE_FLOW: &str = "relay:phone";
/// The only address a phone sign-in goes back to (ASWebAuthenticationSession hands it to the app alone).
pub const CALLBACK: &str = "orch://signin/back";
pub const CALLBACK_SCHEME: &str = "orch:";
/// Sign-in starts per client address per hour.
pub const SIGNINS_PER_HOUR: i64 = 10;
/// Open phone sign-ins in all; a full list drops one (`signin::make_room`).
pub const FLOWS_OPEN: i64 = 500;
/// Phones one person can have signed in this way.
pub const PHONES_PER_PERSON: i64 = 10;

pub fn init(c: &Connection) -> rusqlite::Result<()> {
    c.execute(
        "CREATE TABLE IF NOT EXISTS phone_flows(flow TEXT PRIMARY KEY, name TEXT NOT NULL)",
        [],
    )?;
    // set for a phone that signed in with the account (the person's generation then): a Reset removes it
    store::add_column(c, "phones", "signed_in_gen INTEGER")?;
    Ok(())
}

/// Phone codes are gone (ORCH-6954): their table, and the phones and old browser links a code was made for and never
/// used. They were never signed in, so nothing is theirs. Once at relay start.
pub fn drop_phone_codes(c: &Connection) -> rusqlite::Result<()> {
    c.execute(
        "DELETE FROM phones WHERE kind IN ('phone','browser') AND token_hash IS NULL AND last_seen IS NULL
         AND paired_at IS NULL",
        [],
    )?;
    c.execute("DROP TABLE IF EXISTS pair_codes", [])?;
    Ok(())
}

pub fn router() -> Router<AppState> {
    Router::new()
        .route("/v1/phone/signin", post(start))
        .route("/v1/phone/signin/token", post(token))
}

fn token_chars(v: &Value, min: usize, max: usize) -> Option<String> {
    let s = v.as_str()?;
    (s.len() >= min
        && s.len() <= max
        && s.bytes()
            .all(|b| b.is_ascii_alphanumeric() || b == b'-' || b == b'_'))
    .then(|| s.to_string())
}

/// `POST /v1/phone/signin` (no auth) `{code_challenge, code_challenge_method, state, name}` -> `201 {url, expires}`.
async fn start(
    State(app): State<AppState>,
    peer: Option<ConnectInfo<SocketAddr>>,
    h: HeaderMap,
    body: Bytes,
) -> Res<(StatusCode, Json<Value>)> {
    let v = parse_body(&body)?;
    let state = token_chars(&v["state"], 22, 128)
        .ok_or_else(|| invalid("`state` must be 22 to 128 of A-Z, a-z, 0-9, - and _."))?;
    let challenge = token_chars(&v["code_challenge"], 43, 43)
        .ok_or_else(|| invalid("`code_challenge` must be 43 base64url characters."))?;
    if v["code_challenge_method"] != "S256" {
        return Err(invalid("`code_challenge_method` must be S256."));
    }
    let name = device_name(&v["name"])
        .ok_or_else(|| invalid("`name` must be 1 to 60 printable characters."))?;
    let origin = app.cfg.public_url.trim_end_matches('/').to_string();
    let addr = crate::signin_pages::client_addr(peer.map(|p| p.0), &h);
    let k = format!("phonesignin:{}", crate::signin::addr_key(&addr));
    let c = app.db.lock().unwrap();
    let t = now();
    crate::signin::purge(&c, t);
    if crate::signin::failures(&c, &k, 3600) >= SIGNINS_PER_HOUR {
        return Err(limited(
            "Too many sign-ins started from here. Try again in an hour.",
        ));
    }
    crate::signin::fail(&c, &k);
    crate::signin::make_room(&c, PHONE_FLOW, FLOWS_OPEN, t)?;
    c.execute(
        "DELETE FROM phone_flows WHERE flow NOT IN (SELECT id FROM signin_flows)",
        [],
    )?;
    let id = rand_id("sf_", 24);
    c.execute(
        "INSERT INTO signin_flows(id,workspace,state,nonce,challenge,return_to,created_at,expires_at,site)
         VALUES(?1,?2,?3,?4,?5,?6,?7,?8,?9)",
        params![id, PHONE_FLOW, state, rand_token("", 24), challenge, CALLBACK, t, t + crate::signin::FLOW_SECS,
            addr_site(&addr)],
    )?;
    c.execute(
        "INSERT INTO phone_flows(flow,name) VALUES(?1,?2)",
        params![id, name],
    )?;
    Ok((
        StatusCode::CREATED,
        Json(json!({"url": format!("{origin}/signin/{id}"),
            "expires": fmt_time(t + crate::signin::FLOW_SECS)})),
    ))
}

/// `POST /v1/phone/signin/token` (no auth) `{code, code_verifier, public_key?, msg?}` ->
/// `201 {phone_id, token, name, workspaces, msg, person: {id, name}}`.
async fn token(State(app): State<AppState>, body: Bytes) -> Res<(StatusCode, Json<Value>)> {
    let v = parse_body(&body)?;
    let (Some(code), Some(verifier)) = (v["code"].as_str(), v["code_verifier"].as_str()) else {
        return Err(invalid_grant());
    };
    // checked before the code is spent, as at pairing
    let key = phonekeys::from_pair_request(&v)?;
    let caps = v.get("msg").map(crate::msgv2::parse_caps).transpose()?;
    let c = app.db.lock().unwrap();
    // spent on the first try, whatever goes wrong after
    let row: Option<(String, String, String, String, i64, String)> = c
        .query_row(
            "DELETE FROM signin_codes WHERE hash=?1 RETURNING flow,workspace,person,challenge,expires_at,amr",
            [token_hash(code)],
            |r| Ok((r.get(0)?, r.get(1)?, r.get(2)?, r.get(3)?, r.get(4)?, r.get(5)?)),
        )
        .optional()?;
    let Some((flow, ws, person, challenge, exp, amr)) = row else {
        return Err(invalid_grant());
    };
    let typed_code = serde_json::from_str::<Vec<String>>(&amr)
        .unwrap_or_default()
        .iter()
        .any(|a| a == "otp");
    if ws != PHONE_FLOW
        || exp <= now()
        || !crate::signin::pkce_ok(verifier, &challenge)
        || !typed_code
    {
        return Err(invalid_grant());
    }
    let Some(name): Option<String> = c
        .query_row(
            "DELETE FROM phone_flows WHERE flow=?1 RETURNING name",
            [&flow],
            |r| r.get(0),
        )
        .optional()?
    else {
        return Err(invalid_grant());
    };
    let Some((pname, gen)) = c
        .query_row("SELECT name, gen FROM people WHERE id=?1", [&person], |r| {
            Ok((r.get::<_, String>(0)?, r.get::<_, i64>(1)?))
        })
        .optional()?
    else {
        return Err(invalid_grant());
    };
    if !crate::webapp::devices_on(&c, &person)? {
        return Err(forbidden_code(
            "devices_off",
            "Phones and browsers are off for you. Ask your relay admin.",
        ));
    }
    let tx = c.unchecked_transaction()?;
    // the same app install (its own key) of the same person keeps its id: no pile of dead phones
    let known: Option<String> = match &key {
        Some(k) => tx
            .query_row(
                "SELECT id FROM phones WHERE person_id=?1 AND sign_key=?2 AND kind='phone'",
                params![person, k],
                |r| r.get(0),
            )
            .optional()?,
        None => None,
    };
    let token = rand_token("orn_", 32);
    let t = now();
    let id = match known {
        Some(id) => {
            tx.execute(
                "UPDATE phones SET token_hash=?2, name=?3, last_seen=?4, paired_at=?4, signed_in_gen=?5,
                 idle_warned_at=NULL WHERE id=?1",
                params![id, token_hash(&token), name, t, gen],
            )?;
            id
        }
        None => {
            let have: i64 = tx.query_row(
                "SELECT COUNT(*) FROM phones WHERE person_id=?1 AND kind='phone'",
                [&person],
                |r| r.get(0),
            )?;
            if have >= PHONES_PER_PERSON {
                return Err(forbidden_code(
                    "too_many_phones",
                    "You have too many phones. Ask your relay admin to remove one.",
                ));
            }
            let id = rand_id("ph_", 10);
            tx.execute(
                "INSERT INTO phones(id,name,workspaces,token_hash,created_at,last_seen,paired_at,kind,person_id,
                 signed_in_gen) VALUES(?1,?2,'[]',?3,?4,?4,?4,'phone',?5,?6)",
                params![id, name, token_hash(&token), t, person, gen],
            )?;
            id
        }
    };
    phonekeys::set_on_pair(&tx, &id, key.as_deref())?;
    match &caps {
        Some(caps) => crate::msgv2::set_caps(&tx, &id, caps)?,
        None => crate::msgv2::clear_caps(&tx, &id)?,
    }
    crate::webapp::remember_device(&tx, &id)?;
    // its workspace list is the person's rights (ORCH-4504); hint the ones that now list it
    crate::webapp::sync(&tx, &app.key)?;
    let list = store::phone_workspaces(&tx, &id);
    store::bump_and_hint(&tx, &app.key, &list)?;
    let ws: Vec<Value> = list
        .iter()
        .filter_map(|w| store::ws_name(&tx, w).map(|n| json!({"id": w, "name": n})))
        .collect();
    crate::webapp::history(
        &tx,
        "phone_signin",
        &pname,
        &format!("{pname} signed in a phone: {name}"),
    );
    let reply = json!({"phone_id": id, "token": token, "name": name, "workspaces": ws,
        "msg": crate::msgv2::caps_or_v1(&tx, &id), "person": {"id": person, "name": pname}});
    tx.commit()?;
    app.notify.notify_waiters();
    Ok((StatusCode::CREATED, Json(reply)))
}
