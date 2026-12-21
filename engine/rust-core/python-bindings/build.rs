fn main() {
    // PyO3 extension modules on macOS leave Python C-API symbols undefined
    // and resolve them at import time from the hosting interpreter.
    if std::env::var("CARGO_CFG_TARGET_OS").as_deref() == Ok("macos") {
        println!("cargo:rustc-cdylib-link-arg=-undefined");
        println!("cargo:rustc-cdylib-link-arg=dynamic_lookup");
    }
}
