import XCTest

/// Sign-in of the app against a REAL local relay (ORCH-6954), as a person does: the relay's address in the app, then name,
/// password and a code on the relay's own page. `signin` is what the host gives (e2e/lib.py `signin_info`); the code is
/// one of the person's recovery codes, so the test needs no clock. Each call uses up one (`codeAt`).
extension XCTestCase {
    func signInOnRelay(_ app: XCUIApplication, _ signin: [String: Any], codeAt: Int = 0,
                       file: StaticString = #filePath, line: UInt = #line) {
        func say(_ what: String) { XCTFail("sign-in: \(what) missing. Screen: " + String(app.debugDescription.prefix(3000)), file: file, line: line) }
        let text = { (key: String) in signin[key] as? String ?? "" }
        let codes = signin["recovery"] as? [String] ?? []
        guard codes.indices.contains(codeAt) else { return XCTFail("no recovery code from the host: \(signin.keys)", file: file, line: line) }
        let address = app.textFields["signin-address"]
        guard address.waitForExistence(timeout: 30) else { return say("the relay address field") }
        address.tap(); expectKeyboardFocus(address); address.typeText(text("address") + "\n")
        // the relay's page, in the system's sign-in window
        let name = app.webViews.textFields["Name"].firstMatch
        guard name.waitForExistence(timeout: 40) else { return say("the relay's sign-in page") }
        name.tap(); name.typeText(text("name"))
        let password = app.webViews.secureTextFields["Password"].firstMatch
        password.tap(); password.typeText(text("password") + "\n")
        let code = app.webViews.textFields["Code from your authenticator app"].firstMatch
        guard code.waitForExistence(timeout: 30) else { return say("the code page") }
        code.tap(); code.typeText(codes[codeAt] + "\n")
    }

    /// The JSON object a host step answered.
    func hostObject(_ text: String) -> [String: Any] {
        (try? JSONSerialization.jsonObject(with: Data(text.utf8)) as? [String: Any]) ?? [:]
    }
}
