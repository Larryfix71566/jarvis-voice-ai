import XCTest
import JarvisKit
@testable import MortimerHost

/// WS-27: the one image a protected result may show, and nothing near it.
final class ProtectedBitcoinChartTests: XCTestCase {
    private static let address = "http://127.0.0.1:7861/api/graph/bitcoin/image.png"

    private func payload(_ changes: [String: Any?] = [:]) throws -> DisplayPayload {
        var fields: [String: Any] = [
            "kind": "image", "title": "Bitcoin daily close", "body": "No fresh call.",
            "images": [Self.address], "basemap_images": [String](), "surface": "window",
            "tool": "bitcoin_chart", "data_policy": "local_only",
        ]
        for (key, value) in changes { fields[key] = value }
        return try JSONDecoder().decode(DisplayPayload.self, from: JSONSerialization.data(withJSONObject: fields))
    }

    func testTheExactPrivateChartIsShown() throws {
        let chart = try payload()
        XCTAssertTrue(chart.isProtectedLocal)
        XCTAssertEqual(ProtectedBitcoinChart.url(chart)?.absoluteString, Self.address)
    }

    func testAnyOtherPayloadIsRefused() throws {
        let changes: [[String: Any?]] = [
            ["data_policy": nil], ["data_policy": "approved_external"], ["data_policy": "confidential"],
            ["tool": "protected_result"], ["tool": nil], ["kind": "markdown"],
            ["images": [String]()], ["images": nil], ["images": [Self.address, Self.address]],
            ["basemap_images": ["http://127.0.0.1:7861/api/graph/bitcoin/image.png"]],
        ]
        for change in changes {
            XCTAssertNil(ProtectedBitcoinChart.url(try payload(change)), "\(change)")
        }
    }

    func testAnyOtherAddressIsRefused() throws {
        for address in [
            "https://example.org/api/graph/bitcoin/image.png",
            "http://127.0.0.1.example.org:7861/api/graph/bitcoin/image.png",
            "http://127.0.0.1@example.org:7861/api/graph/bitcoin/image.png",
            "http://user@127.0.0.1:7861/api/graph/bitcoin/image.png",
            "http://localhost:7861/api/graph/bitcoin/image.png",
            "http://127.0.0.1/api/graph/bitcoin/image.png",
            "http://127.0.0.1:7861/api/graph/memory/image.png",
            "http://127.0.0.1:7861/api/graph/bitcoin/image.svg",
            "http://127.0.0.1:7861/api/graph/memory/../bitcoin/image.png",
            "http://127.0.0.1:7861/api/graph/%62itcoin/image.png",
            Self.address + "?token=secret", Self.address + "#part",
            "file:///api/graph/bitcoin/image.png", "",
        ] {
            XCTAssertNil(ProtectedBitcoinChart.url(try payload(["images": [address]])), address)
        }
    }
}
