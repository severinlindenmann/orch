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
