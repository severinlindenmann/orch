//! Message standard v2: the shared cases (contracts/vectors/message-standard-v1.json) against the relay's rules
//! (src/msgv2.rs). Every list in the file is replayed; a new list in the file fails `every_list_is_replayed`.

use orch_relay::msgv2::*;
use serde_json::{json, Value};

fn vectors() -> Value {
    serde_json::from_str(include_str!(
        "../../contracts/vectors/message-standard-v1.json"
    ))
    .unwrap()
}

fn cases(name: &str) -> Vec<Value> {
    vectors()[name].as_array().unwrap().clone()
}

fn label(c: &Value) -> String {
    c["name"].as_str().unwrap_or("?").to_string()
}

#[test]
fn every_list_is_replayed() {
    let known = [
        "about",
        "now",
        "valid",
        "invalid",
        "summary",
        "fallback",
        "authorize",
        "decide",
        "fold",
        "read",
        "runs",
        "route",
        "state_writer",
        "answer",
        "limits",
        "down",
        "up",
    ];
    for k in vectors().as_object().unwrap().keys() {
        assert!(
            known.contains(&k.as_str()),
            "new vector list {k}: replay it here"
        );
    }
}

#[test]
fn valid_messages_pass() {
    for c in cases("valid") {
        let m = &c["message"];
        assert_eq!(validate_schema(m), Ok(()), "valid {}", label(&c));
        assert_eq!(ms_limits(m), "ok", "valid {} limits", label(&c));
        if let Some(sm) = m["summary"].as_str() {
            assert_eq!(ms_summary(Some(sm)), "ok", "valid {} summary", label(&c));
        }
        if m["kind"] == "command" {
            assert_eq!(
                m["command"]["params_sha256"],
                ms_params_sha(m),
                "valid {} params",
                label(&c)
            );
        }
    }
}

#[test]
fn invalid_messages_are_refused() {
    for c in cases("invalid") {
        assert!(
            validate_schema(&c["message"]).is_err(),
            "invalid {} is refused",
            label(&c)
        );
    }
}

#[test]
fn limits() {
    for c in cases("limits") {
        assert_eq!(
            ms_limits(&c["message"]),
            c["result"],
            "limits {}",
            label(&c)
        );
    }
}

#[test]
fn summary_rule() {
    for c in cases("summary") {
        let t = c["text"].as_str();
        assert_eq!(ms_summary(t), c["result"], "summary {}", label(&c));
        assert_eq!(
            summary_error(t).is_none(),
            c["result"] == "ok",
            "summary {} words",
            label(&c)
        );
    }
}

#[test]
fn fallback_summary() {
    for c in cases("fallback") {
        assert_eq!(
            ms_fallback_summary(c["text"].as_str().unwrap()),
            c["summary"],
            "fallback {}",
            label(&c)
        );
    }
}

#[test]
fn authorize() {
    for c in cases("authorize") {
        assert_eq!(ms_authorize(&c), c["result"], "authorize {}", label(&c));
    }
}

#[test]
fn state_writer() {
    for c in cases("state_writer") {
        assert_eq!(
            ms_state_writer(&c),
            c["result"],
            "state_writer {}",
            label(&c)
        );
    }
}

#[test]
fn decide() {
    for c in cases("decide") {
        assert_eq!(ms_decide(&c), c["result"], "decide {}", label(&c));
    }
}

#[test]
fn answer() {
    for c in cases("answer") {
        assert_eq!(ms_answer(&c), c["result"], "answer {}", label(&c));
    }
}

#[test]
fn fold() {
    for c in cases("fold") {
        let got = ms_fold(c["events"].as_array().unwrap());
        for (k, v) in c["result"].as_object().unwrap() {
            assert_eq!(&got[k], v, "fold {} {k}", label(&c));
        }
    }
}

#[test]
fn read_marks() {
    for c in cases("read") {
        let got = ms_read(
            c["marks"].as_array().unwrap(),
            c["last_seq"].as_i64().unwrap(),
        );
        assert_eq!(Value::Object(got), c["result"], "read {}", label(&c));
    }
}

#[test]
fn runs() {
    for c in cases("runs") {
        let got = match ms_runs(c["deliveries"].as_array().unwrap()) {
            Some(n) => json!(n),
            None => json!("conflict"),
        };
        assert_eq!(got, c["result"], "runs {}", label(&c));
    }
}

#[test]
fn route() {
    for c in cases("route") {
        assert_eq!(ms_route(&c), c["result"], "route {}", label(&c));
    }
}

#[test]
fn down_translation() {
    for c in cases("down") {
        let got = ms_down(&c["message"]);
        assert_eq!(
            got.clone().unwrap_or(Value::Null),
            c["v1"],
            "down {}",
            label(&c)
        );
        if let Some(v1) = got {
            assert_eq!(
                orch_relay::rules::validate_schema(&v1),
                Ok(()),
                "down {} is a valid orch.msg/1",
                label(&c)
            );
        }
    }
}

#[test]
fn up_translation() {
    for c in cases("up") {
        let got = ms_up(&c["v1"]).unwrap_or(Value::Null);
        assert_eq!(got, c["v2"], "up {}", label(&c));
        if !got.is_null() {
            assert_eq!(
                validate_schema(&got),
                Ok(()),
                "up {} is a valid orch.msg/2",
                label(&c)
            );
        }
    }
}
