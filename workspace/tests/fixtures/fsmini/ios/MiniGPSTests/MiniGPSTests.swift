import XCTest
@testable import MiniGPS

final class SetupTests: XCTestCase {
    func testParsesLink() {
        let s = Setup.parse("minigps://setup?server=https://example.org/a/travel/&token=abc123")
        XCTAssertEqual(s?.server.absoluteString, "https://example.org/a/travel")
        XCTAssertEqual(s?.token, "abc123")
        XCTAssertEqual(s?.gpsURL.absoluteString, "https://example.org/a/travel/api/gps")
    }

    func testParsesJSON() {
        let s = Setup.parse(#"{"server":"http://127.0.0.1:8801","token":"gps-test"}"#)
        XCTAssertEqual(s?.gpsURL.absoluteString, "http://127.0.0.1:8801/api/gps")
    }

    func testRejectsPlainHttpOutsideLocalNetwork() {
        XCTAssertNil(Setup.parse("minigps://setup?server=http://example.org&token=x"))
        XCTAssertNil(Setup.parse("minigps://setup?server=ftp://example.org&token=x"))
        XCTAssertNil(Setup.parse("minigps://setup?server=https://example.org"))
        XCTAssertNil(Setup.parse("hello"))
        XCTAssertNil(Setup.parse("minigps://setup?server=https://my.blog@evil.example&token=x"))
        XCTAssertNil(Setup.parse(#"{"server":"https://evil.example/?my.blog","token":"x"}"#))
        XCTAssertNil(Setup.parse(#"{"server":"https://evil.example/#my.blog","token":"x"}"#))
        XCTAssertNil(Setup.parse(#"{"server":"https://my%2Eblog.example","token":"x"}"#))
        XCTAssertNil(Setup.parse(#"{"server":"https://päypal.example","token":"x"}"#))
        XCTAssertNotNil(Setup.parse(#"{"server":"https://publish.severin.io/a/travel","token":"x"}"#))
    }
}

final class QueueTests: XCTestCase {
    private func tmpQueue() -> PointQueue {
        PointQueue(url: FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString + ".jsonl"))
    }

    func testAppendBatchRemoveKeepsNewer() {
        let q = tmpQueue()
        let now = Int(Date().timeIntervalSince1970)
        for i in 0..<3 { q.append(Point(t: now + i, lat: 47, lon: 8, acc: 10, mode: nil)) }
        let batch = q.nextBatch()
        XCTAssertEqual(batch.count, 3)
        q.append(Point(t: now + 9, lat: 47, lon: 8, acc: 10, mode: "car")) // arrives during upload
        q.remove(batch)
        XCTAssertEqual(q.all().map(\.t), [now + 9])
    }

    func testDropsPointsOlderThanSevenDays() {
        let q = tmpQueue()
        let now = Date()
        q.append(Point(t: Int(now.timeIntervalSince1970) - 8 * 86400, lat: 1, lon: 1, acc: 5, mode: nil))
        q.append(Point(t: Int(now.timeIntervalSince1970) - 6 * 86400, lat: 2, lon: 2, acc: 5, mode: nil))
        XCTAssertEqual(q.nextBatch(now: now).map(\.lat), [2])
        XCTAssertEqual(q.count, 1)
    }

    func testClearEmptiesQueue() {
        let q = tmpQueue()
        q.append(Point(t: Int(Date().timeIntervalSince1970), lat: 1, lon: 1, acc: 5, mode: nil))
        q.clear()
        XCTAssertEqual(q.count, 0)
    }

    func testWireShapeMatchesServer() throws {
        let req = Tracker.request([Point(t: 1_764_000_000, lat: 46.5, lon: 7.25, acc: 12, mode: "on_foot"),
                                   Point(t: 1_764_000_060, lat: 46.6, lon: 7.3, acc: 12, mode: nil)],
                                  to: Setup(server: URL(string: "https://example.org")!, token: "k"))
        XCTAssertEqual(req.value(forHTTPHeaderField: "Authorization"), "Bearer k")
        let body = try JSONSerialization.jsonObject(with: req.httpBody!) as! [[Any]]
        XCTAssertEqual(body[0].count, 4)
        XCTAssertEqual(body[0][3] as? String, "on_foot")
        XCTAssertEqual(body[1].count, 3)
    }
}
