//! Signed messages v2 (P-256, a Mac's keys; ORCH-4450): the shared vectors (contracts/vectors/msgsig-v2-p256.json)
//! against the relay's checks: raw signatures, envelopes, signed Mac calls, the sign-in proof and seal statements.

use orch_relay::{mac, macsig};
use serde_json::Value;

fn vectors() -> Value {
    serde_json::from_str(include_str!("../../contracts/vectors/msgsig-v2-p256.json")).unwrap()
}

fn h(s: &Value) -> Vec<u8> {
    hex::decode(s.as_str().unwrap()).unwrap()
}

fn party(v: &Value, name: &str) -> Vec<u8> {
    h(&v["parties"][name]["pub"])
}

#[test]
fn constants_and_parties() {
    let v = vectors();
    assert_eq!(v["constants"]["tag"], "orch-sig-v1");
    assert_eq!(v["constants"]["sig_v"], macsig::SIG_V);
    assert_eq!(v["constants"]["pub_len"], macsig::PUB_LEN);
    assert_eq!(v["constants"]["sig_len"], macsig::SIG_LEN);
    for (name, p) in v["parties"].as_object().unwrap() {
        let pk = h(&p["pub"]);
        assert!(macsig::public_key_ok(&pk), "{name}");
        assert_eq!(macsig::key_id(&pk), p["key_id"].as_str().unwrap(), "{name}");
        assert_eq!(
            macsig::fingerprint(&pk),
            p["fingerprint"].as_str().unwrap(),
            "{name}"
        );
        assert!(macsig::seal_key_ok(&h(&p["pub_uncompressed"])), "{name}");
    }
}

#[test]
fn raw_signatures() {
    for c in vectors()["raw"].as_array().unwrap() {
        let got = macsig::verify_raw(&h(&c["pub"]), &h(&c["msg_hex"]), &h(&c["sig_hex"]));
        assert_eq!(got, c["ok"].as_bool().unwrap(), "{}", c["name"]);
    }
}

#[test]
fn envelopes() {
    let v = vectors();
    for c in v["envelopes"].as_array().unwrap() {
        let pk = party(&v, c["party"].as_str().unwrap());
        let got = match macsig::verify(&c["envelope"], c["purpose"].as_str().unwrap(), &pk) {
            Ok(_) => "ok".to_string(),
            Err(e) => e.code().to_string(),
        };
        assert_eq!(got, c["expect"].as_str().unwrap(), "{}", c["name"]);
    }
}

#[test]
fn signed_mac_calls() {
    let v = vectors();
    for c in v["mac_req"].as_array().unwrap() {
        let name = c["name"].as_str().unwrap();
        let text = mac::call_text(
            c["origin"].as_str().unwrap(),
            c["method"].as_str().unwrap(),
            c["path"].as_str().unwrap(),
            &h(&c["body_hex"]),
            c["time"].as_i64().unwrap(),
        );
        assert_eq!(
            hex::encode(&text),
            c["text_hex"].as_str().unwrap(),
            "{name}"
        );
        let header = c["header"].as_str().unwrap();
        let (t, sig) = header.split_once(',').unwrap();
        assert_eq!(t, format!("t={}", c["time"]), "{name}");
        let sig =
            orch_relay::msgsig::b64url_decode_strict(sig.strip_prefix("sig=").unwrap()).unwrap();
        let got = macsig::verify_raw(&party(&v, c["party"].as_str().unwrap()), &text, &sig);
        assert_eq!(got, c["ok"].as_bool().unwrap(), "{name}");
    }
}

#[test]
fn signin_proofs() {
    let v = vectors();
    for c in v["signin_proof"].as_array().unwrap() {
        let name = c["name"].as_str().unwrap();
        let text = mac::signin_text(
            c["origin"].as_str().unwrap(),
            c["code_challenge"].as_str().unwrap(),
            c["state"].as_str().unwrap(),
        );
        assert_eq!(
            hex::encode(&text),
            c["text_hex"].as_str().unwrap(),
            "{name}"
        );
        let proof = orch_relay::msgsig::b64url_decode_strict(c["proof"].as_str().unwrap()).unwrap();
        let got = macsig::verify_raw(&party(&v, c["party"].as_str().unwrap()), &text, &proof);
        assert_eq!(got, c["ok"].as_bool().unwrap(), "{name}");
    }
}

#[test]
fn seal_statements() {
    let v = vectors();
    for c in v["seal_statements"].as_array().unwrap() {
        let name = c["name"].as_str().unwrap();
        let ok = c["ok"].as_bool().unwrap();
        let p = c["party"].as_str().unwrap();
        let got = if c["signer"] == "mac" {
            mac::mac_statement_ok(&c["envelope"], &party(&v, p), "ph_macdevice01")
        } else {
            let k: [u8; 32] = h(&v["ed25519_parties"][p]["pub"]).try_into().unwrap();
            mac::ws_statement_ok(&c["envelope"], &k, "ws_aaaaaaaaaa")
        };
        assert_eq!(got, ok, "{name}");
    }
}
