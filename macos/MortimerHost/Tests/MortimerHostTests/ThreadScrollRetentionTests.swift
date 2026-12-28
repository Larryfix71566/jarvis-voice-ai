import XCTest
import SwiftUI
import AppKit
import JarvisKit
@testable import MortimerHost

/// Interface cleanup Phase 3, plan §6.3: "Focus and scroll position are kept
/// when the orb moves and when other work finishes." Focus is covered by
/// `InterfaceCleanupPhase3StageTests`. These cover the reader's place in a
/// thread long enough to scroll, on the rendered stage, after a real
/// scroll-wheel event.
///
/// What is held here: a new turn, other work starting and finishing, and a
/// width change inside one layout. What is NOT held, and so is not tested
/// here (measured on the Mac, 12-27, log
/// `docs/roadmap-log/2026-12-28-ws-37-unwritten-tests.md`): the stage builds
/// a new thread, at its newest turn, when the orb moves between the side
/// rail and the bottom strip, when the first result arrives, and when
/// "Expand voice" is toggled. The orb's move from the centre happens only
/// from an empty thread, where there is no place to keep.
@MainActor
final class ThreadScrollRetentionTests: XCTestCase {
    private static let rows = 60

    private func client() -> JarvisClient {
        JarvisClient(config: JarvisConfig(botURL: URL(string: "http://127.0.0.1:7860")!,
            adminURL: URL(string: "http://127.0.0.1:7861")!,
            wakeWordURL: URL(string: "ws://127.0.0.1:7862/ws")!, token: "synthetic"))
    }

    private func entry(_ index: Int) throws -> ConversationEntry {
        let user = index % 2 == 0
        let text = user ? "Question \(index) about the harbour tide tables and the ferry times"
                        : "Answer \(index): the tide turns before noon and the first ferry leaves at seven"
        return try JSONDecoder().decode(ConversationEntry.self, from: JSONSerialization.data(withJSONObject:
            ["id": "row-\(index)", "role": user ? "user" : "assistant", "text": text, "createdAt": 1000.0 + Double(index)]))
    }

    private func label(_ index: Int) throws -> String {
        (index % 2 == 0 ? "You: " : "Mortimer: ") + (try entry(index)).text
    }

    private struct Fixture {
        let view: NSView
        let window: NSWindow
        let conversation: ConversationStore
        let runs: AgentRunStore
    }

    private func stage(width: CGFloat) throws -> Fixture {
        _ = NSApplication.shared
        NSApplication.shared.accessibilitySetValue(true,
            forAttribute: NSAccessibility.Attribute(rawValue: "AXEnhancedUserInterface"))
        let conversation = ConversationStore()
        conversation.set(try (0..<Self.rows).map(entry))
        let runs = AgentRunStore()
        let view = NSHostingView(rootView: AdaptiveStageView(voiceState: .offline, wideWindow: true)
            .environment(WorkspaceStore()).environment(conversation).environment(runs)
            .environment(ConsoleNoticeState()).environment(DisplayResultStore())
            .environment(ShareCoordinator()).environment(DisplayWindowStore()).environment(DrawerState())
            .environmentObject(client()).environment(\.mortimerReduceMotion, true)
            .foregroundStyle(AppTheme.text).background(AppTheme.bg).preferredColorScheme(.dark))
        view.frame = NSRect(x: 0, y: 0, width: width, height: 700)
        let window = NSWindow(contentRect: view.frame, styleMask: [.borderless], backing: .buffered, defer: false)
        window.isReleasedWhenClosed = false; window.contentView = view; window.orderFrontRegardless()
        window.layoutIfNeeded(); view.layoutSubtreeIfNeeded()
        return Fixture(view: view, window: window, conversation: conversation, runs: runs)
    }

    private func settle(_ fixture: Fixture, milliseconds: Int = 600) async throws {
        fixture.view.layoutSubtreeIfNeeded()
        try await Task.sleep(for: .milliseconds(milliseconds))
    }

    /// The thread's scroll view: the tallest scrolling document on the stage.
    private func threadScroll(in view: NSView) -> NSScrollView? {
        var best: NSScrollView?
        func visit(_ node: NSView) {
            if let scroll = node as? NSScrollView, let document = scroll.documentView,
               document.frame.height > (best?.documentView?.frame.height ?? 0) { best = scroll }
            node.subviews.forEach(visit)
        }
        visit(view)
        return best
    }

    private func offset(_ scroll: NSScrollView) -> CGFloat { scroll.contentView.bounds.origin.y }

    private func distanceFromEnd(_ scroll: NSScrollView) -> CGFloat {
        (scroll.documentView?.frame.height ?? 0) - scroll.contentView.bounds.height - offset(scroll)
    }

    /// Scrolls up as a reader does, with scroll-wheel events. Moving the clip
    /// view directly is not seen by the thread as the reader leaving the end
    /// (measured on the Mac, 12-27), so it cannot stand in for the gesture.
    private func wheelUp(_ fixture: Fixture) async throws -> NSScrollView {
        try await settle(fixture, milliseconds: 700)
        let scroll = try XCTUnwrap(threadScroll(in: fixture.view), "the stage has a scrolling thread")
        XCTAssertLessThanOrEqual(distanceFromEnd(scroll), 26, "the thread starts at its newest turn")
        for _ in 0..<6 {
            let wheel = try XCTUnwrap(CGEvent(scrollWheelEvent2Source: nil, units: .line, wheelCount: 1,
                                              wheel1: 12, wheel2: 0, wheel3: 0), "could not make a scroll-wheel event")
            scroll.scrollWheel(with: try XCTUnwrap(NSEvent(cgEvent: wheel)))
            try await Task.sleep(for: .milliseconds(60))
        }
        try await settle(fixture, milliseconds: 400)
        XCTAssertGreaterThan(distanceFromEnd(scroll), 300, "the wheel must have taken the reader well above the end")
        XCTAssertGreaterThan(offset(scroll), 300, "and not to the very top")
        return scroll
    }

    private func labels(in view: NSView) -> [String: NSRect] {
        var frames: [String: NSRect] = [:]
        var seen = Set<ObjectIdentifier>()
        func visit(_ value: Any) {
            guard let object = value as? NSObject, seen.insert(ObjectIdentifier(object)).inserted else { return }
            let selector = NSSelectorFromString("accessibilityLabel")
            if object.responds(to: selector),
               let text = object.perform(selector)?.takeUnretainedValue() as? String, !text.isEmpty, frames[text] == nil,
               let frame = object.value(forKey: "accessibilityFrame") as? NSValue {
                frames[text] = frame.rectValue
            }
            let children = NSSelectorFromString("accessibilityChildren")
            if object.responds(to: children), let values = object.perform(children)?.takeUnretainedValue() as? [Any] {
                values.forEach(visit)
            }
        }
        visit(view)
        return frames
    }

    /// The thread rows wholly inside the viewport, top first.
    private func rowsInView(_ fixture: Fixture, scroll: NSScrollView) throws -> [Int] {
        let visible = fixture.window.convertToScreen(scroll.convert(scroll.bounds, to: nil))
        let frames = labels(in: fixture.view)
        var found: [(index: Int, top: CGFloat)] = []
        for index in 0..<Self.rows {
            guard let frame = frames[try label(index)], frame.height > 0,
                  visible.insetBy(dx: -4, dy: -1).contains(frame) else { continue }
            found.append((index, frame.maxY))
        }
        return found.sorted { $0.top > $1.top }.map(\.index)
    }

    private func message(_ json: String) throws -> AppMessage {
        try XCTUnwrap(try AppMessage.decode(frame: Data(json.utf8)))
    }

    // MARK: A new turn, and other work starting and finishing

    func testReaderKeepsTheirPlaceThroughANewTurnAndOtherWorkStartingAndFinishing() async throws {
        let fixture = try stage(width: 1280)
        defer { closeRenderingFixtureWindow(fixture.window) }
        let scroll = try await wheelUp(fixture)
        let place = offset(scroll)
        let reading = try rowsInView(fixture, scroll: scroll)
        XCTAssertGreaterThanOrEqual(reading.count, 3, "several rows are in view: \(reading)")

        fixture.conversation.set(try (0...Self.rows).map(entry))
        try await settle(fixture)
        XCTAssertEqual(offset(scroll), place, accuracy: 1, "a new turn must not move a reader who scrolled up")
        XCTAssertNotNil(labels(in: fixture.view)["Show 1 new conversation turns"],
                        "the new turn is counted for the reader instead")

        fixture.runs.apply(try message("""
        {"type":"agent","name":"analyst","display_name":"Analyst","state":"working","run_id":"a1","task":"compare"}
        """))
        try await settle(fixture)
        XCTAssertEqual(offset(scroll), place, accuracy: 1, "work starting must not move a reader who scrolled up")

        fixture.runs.apply(try message("""
        {"type":"agent","state":"done","name":"analyst","display_name":"Analyst","run_id":"a1","ok":true}
        """))
        try await settle(fixture)
        XCTAssertEqual(offset(scroll), place, accuracy: 1, "work finishing must not move a reader who scrolled up")
        XCTAssertTrue(threadScroll(in: fixture.view) === scroll, "the thread was not rebuilt")
        XCTAssertEqual(try rowsInView(fixture, scroll: scroll), reading)
        XCTAssertNotNil(labels(in: fixture.view)["Show 1 new conversation turns"])
    }

    // MARK: The stage changes width inside one layout

    /// Opening or resizing the drawer changes the stage's width. While the
    /// orb stays in the side rail the thread must stay where the reader was.
    func testReaderKeepsTheirPlaceWhenTheStageChangesWidthWithTheOrbInTheRail() async throws {
        let fixture = try stage(width: 1280)
        defer { closeRenderingFixtureWindow(fixture.window) }
        let scroll = try await wheelUp(fixture)
        let place = offset(scroll)
        let anchor = try XCTUnwrap(try rowsInView(fixture, scroll: scroll).first, "a row is at the top of the view")

        for width: CGFloat in [1000, 1280] {
            XCTAssertGreaterThanOrEqual(Double(width), AdaptiveLayoutMetrics.minimumRailStageWidth)
            fixture.window.setFrame(NSRect(x: fixture.window.frame.minX, y: fixture.window.frame.minY,
                                           width: width, height: 700), display: true)
            fixture.view.frame = NSRect(x: 0, y: 0, width: width, height: 700)
            fixture.window.layoutIfNeeded()
            try await settle(fixture, milliseconds: 800)
            XCTAssertTrue(threadScroll(in: fixture.view) === scroll, "width \(width): the thread was not rebuilt")
            XCTAssertEqual(offset(scroll), place, accuracy: 1, "width \(width): the reader's place")
            XCTAssertTrue(try rowsInView(fixture, scroll: scroll).contains(anchor),
                          "width \(width): row \(anchor) was at the top of the reader's view")
        }
    }
}
