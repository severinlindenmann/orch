//! Replays contracts/vectors/relay-partners-v1.json (contracts/relay-partners.md): the relay card checks, the
//! box key rule, the code (fingerprint) and the one spelling of an origin. ORCH-3383.
use base64::engine::general_purpose::URL_SAFE_NO_PAD;
use base64::Engine;
use orch_relay::msgsig;
use orch_relay::relaycard::{self, Expect};
use serde_json::Value;

fn vectors() -> Value {
    serde_json::from_str(include_str!(
        "../../contracts/vectors/relay-partners-v1.json"
    ))
    .unwrap()
}

#[test]
fn card_cases() {
    let v = vectors();
    let cases = v["cards"].as_array().unwrap();
    assert!(cases.len() > 40);
    for c in cases {
        let name = c["name"].as_str().unwrap();
        let e = &c["expect"];
        let expect = Expect {
            origin: e["origin"].as_str(),
            fingerprint: e["fingerprint"].as_str(),
            relay_id: e["relay_id"].as_str(),
            allow_loopback_http: false,
        };
        let got = relaycard::verify_card(c["body"].as_str().unwrap().as_bytes(), &expect);
        let want = c["result"].as_str().unwrap();
        match got {
            Ok(card) => {
                assert_eq!(want, "ok", "{name}: passed, the vector says {want}");
                // what a partner pins is the exact signed bytes it got
                let outer: Value = serde_json::from_str(c["body"].as_str().unwrap()).unwrap();
                assert_eq!(
                    URL_SAFE_NO_PAD.encode(&card.bytes),
                    outer["card"].as_str().unwrap(),
                    "{name}"
                );
            }
            Err(err) => assert_eq!(err.code(), want, "{name}: {err:?}"),
        }
    }
}

#[test]
fn box_keys() {
    for k in vectors()["box_keys"].as_array().unwrap() {
        let raw = URL_SAFE_NO_PAD.decode(k["key"].as_str().unwrap()).unwrap();
        assert_eq!(
            relaycard::box_key_ok(&raw),
            k["ok"].as_bool().unwrap(),
            "{}",
            k["name"]
        );
    }
    assert!(!relaycard::box_key_ok(&[9u8; 31]));
}

#[test]
fn fingerprints() {
    for f in vectors()["fingerprints"].as_array().unwrap() {
        let raw = URL_SAFE_NO_PAD
            .decode(f["sign_key"].as_str().unwrap())
            .unwrap();
        assert_eq!(
            msgsig::fingerprint(&raw),
            f["fingerprint"].as_str().unwrap()
        );
        assert_eq!(msgsig::key_id(&raw), f["key_id"].as_str().unwrap());
        let fp = msgsig::fingerprint(&raw);
        assert_eq!(fp.split(' ').count(), 8);
        assert!(fp.split(' ').all(|g| g.len() == 4));
    }
}

#[test]
fn origins() {
    for o in vectors()["origins"].as_array().unwrap() {
        assert_eq!(
            relaycard::normalize_origin(o["in"].as_str().unwrap()).as_deref(),
            o["out"].as_str(),
            "{}",
            o["in"]
        );
    }
}

#[test]
fn purposes_and_fields() {
    let v = vectors();
    let p: Vec<&str> = v["purposes"]
        .as_array()
        .unwrap()
        .iter()
        .map(|x| x.as_str().unwrap())
        .collect();
    assert_eq!(p, relaycard::PURPOSES);
    // a relay statement can never pass as a workspace statement: the purposes do not overlap
    assert!(p.iter().all(|x| !msgsig::PURPOSES.contains(x)));
}

/// ORCH-3384: the hello, accept and state statements (contracts/relay-partners.md section 6).
#[test]
fn statements() {
    let v = vectors();
    let cases = v["statements"].as_array().unwrap();
    assert!(cases.len() >= 30);
    for c in cases {
        let name = c["name"].as_str().unwrap();
        let purpose = c["purpose"].as_str().unwrap();
        let fields: Vec<&str> = c["fields"]
            .as_array()
            .unwrap()
            .iter()
            .map(|f| f.as_str().unwrap())
            .collect();
        let want_fields: &[&str] = match purpose {
            "relay-hello" => &orch_relay::partners::HELLO_FIELDS,
            "relay-accept" => &orch_relay::partners::ACCEPT_FIELDS,
            "relay-state" => &orch_relay::partners::STATE_FIELDS,
            "relay-link" => &orch_relay::fedlinks::LINK_FIELDS,
            _ => panic!("{name}: unknown purpose"),
        };
        assert_eq!(fields, want_fields, "{name}");
        let key: [u8; 32] = URL_SAFE_NO_PAD
            .decode(c["key"].as_str().unwrap())
            .unwrap()
            .try_into()
            .unwrap();
        let bytes = URL_SAFE_NO_PAD
            .decode(c["bytes"].as_str().unwrap())
            .unwrap();
        let sig = URL_SAFE_NO_PAD.decode(c["sig"].as_str().unwrap()).unwrap();
        let got =
            orch_relay::partners::read_statement(&bytes, &sig, &key, purpose, purpose, want_fields);
        let want = c["result"].as_str().unwrap();
        match got {
            Ok(_) => assert_eq!(want, "ok", "{name}: passed, the vector says {want}"),
            Err(e) => assert_eq!(e.code(), want, "{name}: {e:?}"),
        }
    }
    // the connection id is the SHA-256 of the hello bytes
    let k = &v["connect"];
    let hb = URL_SAFE_NO_PAD
        .decode(k["hello_bytes"].as_str().unwrap())
        .unwrap();
    use sha2::Digest;
    assert_eq!(
        URL_SAFE_NO_PAD.encode(sha2::Sha256::digest(&hb)),
        k["conn_id"].as_str().unwrap()
    );
}

#[test]
fn invites() {
    for i in vectors()["invites"].as_array().unwrap() {
        let text = i["text"].as_str().unwrap();
        let got = orch_relay::partners::parse_invite(text);
        if i["ok"].as_bool().unwrap() {
            let p = got.unwrap_or_else(|| panic!("refused: {text}"));
            assert_eq!(p.origin, i["origin"].as_str().unwrap());
            assert_eq!(p.relay_id, i["relay_id"].as_str().unwrap());
            assert_eq!(p.fingerprint, i["fingerprint"].as_str().unwrap());
            assert_eq!(p.invite_id, i["invite_id"].as_str().unwrap());
            assert_eq!(p.secret, i["secret"].as_str().unwrap());
        } else {
            assert!(got.is_none(), "passed: {text}");
        }
    }
}

// ------------------------------------------------------------------ ORCH-3385: calls, answers, seals, items

fn fed() -> Value {
    vectors()["fed"].clone()
}

fn b(s: &Value) -> Vec<u8> {
    URL_SAFE_NO_PAD.decode(s.as_str().unwrap()).unwrap()
}

#[test]
fn fed_hpke_matches_rfc9180() {
    let v = &fed()["hpke_rfc9180"];
    let h = |k: &str| hex::decode(v[k].as_str().unwrap()).unwrap();
    let pk: [u8; 32] = h("pkRm").try_into().unwrap();
    let sk: [u8; 32] = h("skRm").try_into().unwrap();
    let (enc, ct) =
        orch_relay::fedwire::seal(&pk, &h("info"), &h("aad"), &h("pt"), Some(&h("ikmE"))).unwrap();
    assert_eq!(enc.to_vec(), h("enc"));
    assert_eq!(ct, h("ct"));
    assert_eq!(
        orch_relay::fedwire::open(&sk, &enc, &h("info"), &h("aad"), &ct).unwrap(),
        h("pt")
    );
}

#[test]
fn fed_seals() {
    use orch_relay::fedwire as w;
    let cases = fed()["seals"].as_array().unwrap().clone();
    assert!(cases.len() >= 8);
    for c in cases {
        let name = c["name"].as_str().unwrap();
        let sk: [u8; 32] = b(&c["box_secret"]).try_into().unwrap();
        let enc: [u8; 32] = b(&c["enc"]).try_into().unwrap();
        let s = |k: &str| c[k].as_str().unwrap();
        let got = w::open(
            &sk,
            &enc,
            &w::item_info(s("from_relay"), s("to_relay"), s("box_key_id")),
            &w::item_aad(s("from_relay"), s("to_relay"), s("id")),
            &b(&c["ct"]),
        );
        match c["result"].as_str().unwrap() {
            "ok" => assert_eq!(got.as_deref(), Some(&b(&c["plain"])[..]), "{name}"),
            _ => assert!(got.is_none(), "{name}: opened"),
        }
    }
}

#[test]
fn fed_items() {
    for c in fed()["items"].as_array().unwrap() {
        let s = |k: &str| c[k].as_str().unwrap();
        let got = orch_relay::fed::read_item(
            &b(&c["plain"]),
            s("id"),
            s("from_relay"),
            s("to_relay"),
            c["now_ms"].as_i64().unwrap(),
        );
        let r = match got {
            Ok(_) => "ok",
            Err(e) => e,
        };
        assert_eq!(r, s("result"), "{}", s("name"));
    }
}

/// The wire format of a signed call, step by step. That the route itself (fed.rs) checks digest, key, clock and nonce
/// in this way is tested over HTTP in partners_deliver.rs (`replayed_old_and_wrongly_signed_calls_are_refused`,
/// `a_body_that_does_not_match_its_signed_digest_is_refused_after_the_signature`).
#[test]
fn fed_calls() {
    use orch_relay::fedwire as w;
    let cases = fed()["calls"].as_array().unwrap().clone();
    for want in ["ok", "bad_digest", "bad_signature", "unknown_key"] {
        assert!(
            cases.iter().any(|c| c["result"] == want),
            "no call case {want}"
        );
    }
    for c in cases {
        let s = |k: &str| c[k].as_str().unwrap();
        let body = b(&c["body"]);
        let key: [u8; 32] = b(&c["key"]).try_into().unwrap();
        let got = if s("content_digest") != w::content_digest(&body) {
            "bad_digest"
        } else {
            match w::read_sig_headers(
                s("signature_input"),
                s("signature"),
                w::CALL_COMPONENTS,
                w::TAG_CALL,
            ) {
                None => "bad_signature",
                Some(h) => {
                    let base = w::call_base(
                        "POST",
                        s("authority"),
                        "/fed/v1/deliver",
                        s("content_digest"),
                        &h.params,
                    );
                    if let Some(want) = c["base"].as_str() {
                        assert_eq!(base, want, "{}: signature base", s("name"));
                    }
                    assert_eq!(h.created, c["created"].as_i64().unwrap());
                    if w::verify_base(&key, &base, &h.sig) {
                        "ok"
                    } else {
                        "unknown_key"
                    }
                }
            }
        };
        assert_eq!(got, s("result"), "{}", s("name"));
    }
}

/// The same for an answer; `fed::answer_ok_for` on real answers is tested in partners_deliver.rs.
#[test]
fn fed_answers() {
    use orch_relay::fedwire as w;
    for c in fed()["answers"].as_array().unwrap() {
        let s = |k: &str| c[k].as_str().unwrap();
        let body = b(&c["body"]);
        let key: [u8; 32] = b(&c["key"]).try_into().unwrap();
        let status = c["status"].as_u64().unwrap() as u16;
        let ok = s("content_digest") == w::content_digest(&body)
            && match w::read_sig_headers(
                s("signature_input"),
                s("signature"),
                w::ANSWER_COMPONENTS,
                w::TAG_ANSWER,
            ) {
                None => false,
                Some(h) => {
                    let base =
                        w::answer_base(status, s("content_digest"), s("call_signature"), &h.params);
                    if let Some(want) = c["base"].as_str() {
                        assert_eq!(base, want, "{}: signature base", s("name"));
                    }
                    w::verify_base(&key, &base, &h.sig)
                }
            };
        assert_eq!(if ok { "ok" } else { "bad" }, s("result"), "{}", s("name"));
    }
}
