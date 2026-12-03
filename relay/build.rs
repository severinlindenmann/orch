fn main() {
    println!("cargo:rerun-if-env-changed=ORCH_RELEASE");
}
