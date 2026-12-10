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
