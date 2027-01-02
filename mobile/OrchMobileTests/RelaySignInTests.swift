import XCTest
@testable import OrchMobile

final class RelaySignInTests: XCTestCase {
    func testAddressIsReducedToASafeOrigin() {
        XCTAssertEqual(RelaySignIn.address(" relay.example.com ")?.absoluteString, "https://relay.example.com")
        XCTAssertEqual(RelaySignIn.address("https://relay.example.com:8443/app?x=1#y")?.absoluteString, "https://relay.example.com:8443")
        XCTAssertNil(RelaySignIn.address("http://relay.example.com"))
        XCTAssertNil(RelaySignIn.address("https://me@relay.example.com"))
        XCTAssertNil(RelaySignIn.address(""))
    }

    /// RFC 7636, appendix B.
    func testChallengeIsS256OfTheVerifier() {
        XCTAssertEqual(RelaySignIn.challenge("dBjftJeZ4CVP-mB92K27uhbUJU1p1r_wW1gFWFOEjXk"), "E9Melhoa2OwvFrEMTJguCHaoeK1t8URWbuGJSstw-cM")
        XCTAssertEqual(RelaySignIn.secret().count, 43)
        XCTAssertNotEqual(RelaySignIn.secret(), RelaySignIn.secret())
    }

    func testOnlyTheWayBackOfThisSignInGivesACode() {
        func code(_ s: String) -> String? { RelaySignIn.code(from: URL(string: s)!, state: "abc") }
        XCTAssertEqual(code("orch://signin/back?code=sc_1&state=abc"), "sc_1")
        XCTAssertNil(code("orch://signin/back?code=sc_1&state=other"))
        XCTAssertNil(code("orch://pair?code=sc_1&state=abc"))
        XCTAssertNil(code("orch://signin/back?state=abc"))
    }

    /// The phone's token goes only over https, or to this device itself (the Simulator's local relay).
    func testRelayMustBeHttpsOrThisDevice() {
        for bad in ["http://relay.severin.io", "http://192.168.1.20:8080", "http://mac.local", "ftp://a.io"] {
            XCTAssertFalse(RelayURL.isSafe(URL(string: bad)!), bad)
        }
        for good in ["http://127.0.0.1:8080", "HTTPS://relay.severin.io"] { XCTAssertTrue(RelayURL.isSafe(URL(string: good)!), good) }
    }
}
