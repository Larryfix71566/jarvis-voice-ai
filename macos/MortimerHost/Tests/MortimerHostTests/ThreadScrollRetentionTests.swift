import XCTest
import SwiftUI
import AppKit
import JarvisKit
@testable import MortimerHost

/// Interface cleanup Phase 3, plan §6.3: "Focus and scroll position are kept
/// when the orb moves and when other work finishes." Focus is covered by
/// `InterfaceCleanupPhase3StageTests`; these cover the reader's place in a
/// thread long enough to scroll, on the rendered stage.
@MainActor
final class ThreadScrollRetentionTests: XCTestCase {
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
        let row = try entry(index)
        return (index % 2 == 0 ? "You: " : "Mortimer: ") + row.text
    }

    private struct Fixture {
        let view: NSView
        let window: NSWindow
        let conversation: ConversationStore
        let runs: AgentRunStore
    }

    private func stage(rows: Int, width: CGFloat) throws -> Fixture {
        _ = NSApplication.shared
        NSApplication.shared.accessibilitySetValue(true,
            forAttribute: NSAccessibility.Attribute(rawValue: "AXEnhancedUserInterface"))
        let conversation = ConversationStore()
        conversation.set(try (0..<rows).map(entry))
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
        RunLoop.main.run(until: Date().addingTimeInterval(0.6))
        return Fixture(view: view, window: window, conversation: conversation, runs: runs)
    }

    private func settle(_ fixture: Fixture, _ seconds: TimeInterval = 0.5) {
        fixture.view.layoutSubtreeIfNeeded()
        RunLoop.main.run(until: Date().addingTimeInterval(seconds))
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

    private func scrollable(_ scroll: NSScrollView) -> CGFloat {
        (scroll.documentView?.frame.height ?? 0) - scroll.contentView.bounds.height
    }

    /// Where a reader who scrolled up would be: well away from both ends.
    private func scrollUp(_ fixture: Fixture) throws -> NSScrollView {
        let scroll = try XCTUnwrap(threadScroll(in: fixture.view), "the stage has a scrolling thread")
        let range = scrollable(scroll)
        XCTAssertGreaterThan(range, 600, "the fixture thread must be long enough to scroll")
        let target = (range * 0.4).rounded()
        scroll.contentView.scroll(to: NSPoint(x: 0, y: target))
        scroll.reflectScrolledClipView(scroll.contentView)
        settle(fixture)
        XCTAssertEqual(offset(scroll), target, accuracy: 2, "the fixture's own scroll must hold before anything is tested")
        return scroll
    }

    /// Screen frames of the thread's rows, by accessibility label.
    private func rowFrames(in view: NSView, rows: Int) throws -> [Int: NSRect] {
        var wanted: [String: Int] = [:]
        for index in 0..<rows { wanted[try label(index)] = index }
        var frames: [Int: NSRect] = [:]
        var seen = Set<ObjectIdentifier>()
        func visit(_ value: Any) {
            guard let object = value as? NSObject, seen.insert(ObjectIdentifier(object)).inserted else { return }
            let selector = NSSelectorFromString("accessibilityLabel")
            if object.responds(to: selector),
               let text = object.perform(selector)?.takeUnretainedValue() as? String,
               let index = wanted[text], frames[index] == nil,
               let frame = object.value(forKey: "accessibilityFrame") as? NSValue {
                frames[index] = frame.rectValue
            }
            let children = NSSelectorFromString("accessibilityChildren")
            if object.responds(to: children), let values = object.perform(children)?.takeUnretainedValue() as? [Any] {
                values.forEach(visit)
            }
        }
        visit(view)
        return frames
    }

    private func viewport(_ scroll: NSScrollView, in window: NSWindow) -> NSRect {
        window.convertToScreen(scroll.convert(scroll.bounds, to: nil))
    }

    /// The rows wholly inside the viewport, top first.
    private func rowsInView(_ fixture: Fixture, scroll: NSScrollView, rows: Int) throws -> [Int] {
        let visible = viewport(scroll, in: fixture.window)
        return try rowFrames(in: fixture.view, rows: rows)
            .filter { $0.value.height > 0 && visible.insetBy(dx: -4, dy: -1).contains($0.value) }
            .sorted { $0.value.maxY > $1.value.maxY }
            .map(\.key)
    }

    private func message(_ json: String) throws -> AppMessage {
        try XCTUnwrap(try AppMessage.decode(frame: Data(json.utf8)))
    }

    // MARK: Other work finishes

    func testReaderKeepsTheirPlaceWhileOtherWorkStartsAndFinishes() throws {
        let rows = 60
        let fixture = try stage(rows: rows, width: 1280)
        defer { closeRenderingFixtureWindow(fixture.window) }
        let scroll = try scrollUp(fixture)
        let place = offset(scroll)
        let reading = try rowsInView(fixture, scroll: scroll, rows: rows)
        XCTAssertGreaterThanOrEqual(reading.count, 3, "several rows are in view: \(reading)")

        fixture.runs.apply(try message("""
        {"type":"agent","name":"analyst","display_name":"Analyst","state":"working","run_id":"a1","task":"compare"}
        """))
        settle(fixture)
        XCTAssertEqual(offset(scroll), place, accuracy: 1, "work starting must not move a reader who scrolled up")

        fixture.runs.apply(try message("""
        {"type":"agent","state":"done","name":"analyst","display_name":"Analyst","run_id":"a1","ok":true}
        """))
        settle(fixture)
        XCTAssertEqual(offset(scroll), place, accuracy: 1, "work finishing must not move a reader who scrolled up")
        XCTAssertEqual(try rowsInView(fixture, scroll: scroll, rows: rows), reading)
    }

    // MARK: The orb moves

    /// Narrowing the window moves the orb from the side rail to the strip
    /// under the thread. The rows the reader had in view must still be there.
    func testReaderKeepsTheirPlaceWhenTheOrbMovesFromTheRailToTheBottom() throws {
        let rows = 60
        let fixture = try stage(rows: rows, width: 1280)
        defer { closeRenderingFixtureWindow(fixture.window) }
        let scroll = try scrollUp(fixture)
        let reading = try rowsInView(fixture, scroll: scroll, rows: rows)
        let anchor = try XCTUnwrap(reading.first, "a row is at the top of the reader's view")
        let orbLabel = "Microphone — tap to toggle, hold to talk"
        func orbFrame() throws -> NSRect {
            var found: NSRect?
            var seen = Set<ObjectIdentifier>()
            func visit(_ value: Any) {
                guard found == nil, let object = value as? NSObject,
                      seen.insert(ObjectIdentifier(object)).inserted else { return }
                let selector = NSSelectorFromString("accessibilityLabel")
                if object.responds(to: selector),
                   object.perform(selector)?.takeUnretainedValue() as? String == orbLabel,
                   let frame = object.value(forKey: "accessibilityFrame") as? NSValue { found = frame.rectValue; return }
                let children = NSSelectorFromString("accessibilityChildren")
                if object.responds(to: children), let values = object.perform(children)?.takeUnretainedValue() as? [Any] {
                    values.forEach(visit)
                }
            }
            visit(fixture.view)
            return try XCTUnwrap(found, "the orb is on the stage")
        }
        let railOrb = try orbFrame()
        let stageBefore = fixture.window.convertToScreen(fixture.view.convert(fixture.view.bounds, to: nil))
        XCTAssertGreaterThan(railOrb.minY, stageBefore.midY - 1, "at 1280 the orb is in the rail, in the upper half: \(railOrb)")

        // Below AdaptiveLayoutMetrics.minimumRailStageWidth: the bottom layout.
        let narrow: CGFloat = 700
        XCTAssertLessThan(Double(narrow), AdaptiveLayoutMetrics.minimumRailStageWidth)
        fixture.window.setFrame(NSRect(x: fixture.window.frame.minX, y: fixture.window.frame.minY,
                                       width: narrow, height: 700), display: true)
        fixture.view.frame = NSRect(x: 0, y: 0, width: narrow, height: 700)
        fixture.window.layoutIfNeeded()
        settle(fixture, 0.8)

        let stageAfter = fixture.window.convertToScreen(fixture.view.convert(fixture.view.bounds, to: nil))
        let bottomOrb = try orbFrame()
        XCTAssertLessThan(bottomOrb.maxY, stageAfter.midY + 1, "at \(narrow) the orb is in the bottom strip: \(bottomOrb)")

        let after = try XCTUnwrap(threadScroll(in: fixture.view), "the thread is still on the stage")
        let still = try rowsInView(fixture, scroll: after, rows: rows)
        XCTAssertTrue(still.contains(anchor),
                      "row \(anchor) was at the top of the reader's view before the orb moved; in view now: \(still)")
        XCTAssertLessThan(offset(after), scrollable(after) - 200,
                          "the thread must not have jumped to its end: offset \(offset(after)) of \(scrollable(after))")
    }
}
