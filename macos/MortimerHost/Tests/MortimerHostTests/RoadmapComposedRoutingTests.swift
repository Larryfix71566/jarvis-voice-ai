import XCTest
import JarvisKit
@testable import MortimerHost

/// WS-17: a roadmap result reaches the interactive `RoadmapView` whether or
/// not the composer attached a layout to it. The envelope built here is the
/// shape `jarvis/bot/compose.py` emits for a roadmap small enough to compose
/// (pinned on the Python side by `tests/unit/test_roadmap_composed_payload.py`):
/// the legacy `roadmap` field, an answer identity, and a layout holding the
/// composer's header and one roadmap block.
@MainActor
final class RoadmapComposedRoutingTests: XCTestCase {
    private let answerID = "00000000-0000-4000-8000-000000000001"

    private func snapshot() -> [String: Any] {
        let card: [String: Any] = [
            "id": "WS-01", "title": "WS-01 — Interface WS-01", "status": "landed foundation; acceptance open",
            "lifecycle": "landed", "owner": "claude",
            "fields": ["Owner": "claude", "Status": "landed foundation; acceptance open", "Implemented by": "claude",
                       "Next step": "", "Scope": "interface"],
            "details": "DETAIL-WS-01 source details",
            "checklist": [["text": "Larry · after deployment, verify display", "checked": false, "section": "Acceptance to close"]]]
        let log: [String: Any] = ["path": "docs/roadmap-log/WS-01.md", "date": "2026-10-11", "rows": ["WS-01"],
                                  "sha256": String(repeating: "c", count: 64), "title": "Dated WS-01"]
        return ["schema": "mortimer.roadmap.v1", "provenance": [
            "path": "ROADMAP.md", "repository_id": String(repeating: "d", count: 64), "revision": String(repeating: "a", count: 40),
            "sha256": String(repeating: "b", count: 64), "read_at": "2026-10-17T18:00:00Z", "dirty": false, "source_kind": "local_checkout"],
            "cards": [card], "logs": [log], "issues": []]
    }

    private var header: [String: Any] {
        ["id": "h", "type": "header", "title": "Project roadmap", "summary": "", "agents": [["name": "Developer"]]]
    }
    private var roadmapBlock: [String: Any] {
        ["id": "r1.w", "type": "roadmap", "roadmap": snapshot(), "roadmap_timezone": "America/New_York",
         "source": ["tool": "repo_read_file", "run_id": "r1", "agent": "Developer"]]
    }
    private var textBlock: [String: Any] {
        ["id": "t", "type": "text", "format": "plain", "text": "Something that is not the roadmap."]
    }

    private func layout(_ template: String, _ blocks: [[String: Any]]) -> [String: Any] {
        ["version": 1, "revision": 1, "template": template, "title": "Project roadmap", "summary": "",
         "complete": true, "blocks": blocks]
    }

    /// `blocks: nil` is the roadmap as it arrives without a layout.
    private func roadmapPayload(blocks: [[String: Any]]?, policy: String? = nil) throws -> DisplayPayload {
        var value: [String: Any] = ["kind": "markdown", "title": "Project roadmap", "body": "", "tool": "repo_read_file",
                                    "surface": "window", "roadmap_timezone": "America/New_York", "roadmap": snapshot()]
        if let policy { value["data_policy"] = policy }
        if let blocks {
            value["answer_id"] = answerID
            value["answer_revision"] = 1
            value["layout"] = layout("roadmap", blocks)
        }
        return try JSONDecoder().decode(DisplayPayload.self, from: JSONSerialization.data(withJSONObject: value))
    }

    func testRoadmapWithoutALayoutIsInteractive() throws {
        let payload = try roadmapPayload(blocks: nil)
        XCTAssertNotNil(payload.roadmap)
        XCTAssertNil(payload.layout)
        XCTAssertTrue(payload.isInteractiveRoadmap)
        XCTAssertNil(payload.composedLayoutForPane)
    }

    func testRoadmapWithTheComposersRoadmapOnlyLayoutIsStillInteractive() throws {
        let payload = try roadmapPayload(blocks: [header, roadmapBlock])
        XCTAssertNotNil(payload.roadmap)
        // The fixture has to decode with its layout, or this test proves nothing.
        let composed = try XCTUnwrap(payload.layout)
        XCTAssertEqual(composed.blocks.map(\.type), [.header, .roadmap])
        XCTAssertTrue(payload.isInteractiveRoadmap)
        XCTAssertNil(payload.composedLayoutForPane, "the pane keeps the headline, the mode picker and RoadmapView")
    }

    func testALayoutWithOtherContentKeepsTheComposedRenderer() throws {
        let payload = try roadmapPayload(blocks: [header, roadmapBlock, textBlock])
        let composed = try XCTUnwrap(payload.layout)
        XCTAssertEqual(composed.blocks.count, 3)
        XCTAssertFalse(payload.isInteractiveRoadmap)
        XCTAssertEqual(payload.composedLayoutForPane, composed)
    }

    func testAComposedAnswerThatIsNotARoadmapIsUntouched() throws {
        let value: [String: Any] = ["kind": "markdown", "title": "Research", "body": "Legacy fallback", "tool": "web_search",
                                    "surface": "window", "answer_id": answerID, "answer_revision": 1,
                                    "layout": layout("notice", [header, textBlock])]
        let payload = try JSONDecoder().decode(DisplayPayload.self, from: JSONSerialization.data(withJSONObject: value))
        let composed = try XCTUnwrap(payload.layout)
        XCTAssertNil(payload.roadmap)
        XCTAssertFalse(payload.isInteractiveRoadmap)
        XCTAssertEqual(payload.composedLayoutForPane, composed)
    }

    func testAProtectedLocalRoadmapIsNeverInteractive() throws {
        let payload = try roadmapPayload(blocks: [header, roadmapBlock], policy: "local_only")
        XCTAssertTrue(payload.isProtectedLocal)
        XCTAssertNil(payload.layout, "a protected result never carries a composed layout")
        XCTAssertFalse(payload.isInteractiveRoadmap)
        XCTAssertNil(payload.composedLayoutForPane)
    }
}
