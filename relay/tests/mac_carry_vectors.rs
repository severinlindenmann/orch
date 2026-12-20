//! The relay carries what the Mac and the workspace seal and check end to end (ORCH-4450). It cannot open or
//! recompute them, so this replays the parts it does check against the shared vectors:
//! contracts/vectors/mac-seal-v1.json (sealed form: "OMS1", enc, tag) and
//! contracts/vectors/mac-check-v1.json (the key check round: round id, 32-byte commit and nonces).

use orch_relay::{mac, msgsig};
use serde_json::Value;

fn load(text: &str) -> Value {
    serde_json::from_str(text).unwrap()
}

fn s<'a>(c: &'a Value, k: &str) -> &'a str {
    c[k].as_str().unwrap()
}

#[test]
fn sealed_form_matches_the_relay_checks() {
    let v = load(include_str!("../../contracts/vectors/mac-seal-v1.json"));
    assert_eq!(s(&v["constants"], "magic").as_bytes(), mac::MAGIC);
    assert_eq!(
        mac::SEAL_OVERHEAD,
        4 + v["constants"]["enc_len"].as_u64().unwrap() as usize + 16
    );
    let cases = v["cases"].as_array().unwrap();
    assert!(!cases.is_empty());
    for c in cases {
        let name = s(c, "name");
        let raw = msgsig::b64url_decode_strict(s(c, "sealed"))
            .unwrap_or_else(|| panic!("{name}: base64url"));
        let shape_ok = raw.len() >= mac::SEAL_OVERHEAD + 4 && &raw[..4] == mac::MAGIC;
        if c["opens"].as_bool().unwrap() {
            assert!(
                shape_ok,
                "{name}: the relay would refuse a good sealed form"
            );
            let plain = hex::decode(s(c, "plaintext_hex")).unwrap();
            assert_eq!(
                raw.len(),
                mac::SEAL_OVERHEAD + plain.len(),
                "{name}: sealed length"
            );
            assert!(
                plain.len() <= mac::MAX_PLAIN_FILE,
                "{name}: within the file limit"
            );
        }
        if name == "wrong_magic" {
            assert!(
                !shape_ok,
                "the relay must refuse a sealed form without OMS1"
            );
        }
    }
}

#[test]
fn key_check_round_values_pass_the_relay_checks() {
    let v = load(include_str!("../../contracts/vectors/mac-check-v1.json"));
    let cases = v["cases"].as_array().unwrap();
    assert!(!cases.is_empty());
    for c in cases {
        let name = s(c, "name");
        assert!(mac::valid_mid(s(c, "round_id"), "kr_"), "{name}: round id");
        for k in ["commit", "nm", "nw"] {
            assert_eq!(
                hex::decode(s(c, k)).unwrap().len(),
                32,
                "{name}: {k} is 32 bytes"
            );
        }
        for k in ["code_a", "code_b"] {
            let code = s(c, k);
            assert!(
                code.len() == 6 && code.bytes().all(|b| b.is_ascii_digit()),
                "{name}: {k}"
            );
        }
    }
}
