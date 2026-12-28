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
/// Held inside one thread view: a new turn, other work starting and
/// finishing, and a width change inside one layout.
///
/// Held across a rebuild (`ThreadReadingPlace`): the stage builds a new
/// thread view when the orb moves between the side rail and the bottom
/// strip, when the first result arrives, and when "Expand voice" is toggled.
/// Before that fix each of these took a reader who had scrolled up to the
/// newest turn with no "new" count (measured on the Mac, 12-27, log
/// `docs/roadmap-log/2026-12-28-ws-37-unwritten-tests.md`). The rows change
/// height when the thread changes width, so those tests compare the row at
/// the top of the view, not the offset in points.
///
/// The orb's move from the centre happens only from an empty thread, where
/// there is no place to keep.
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
        let workspace: WorkspaceStore
        let defaults: UserDefaults
        let suite: String
    }

    private func stage(width: CGFloat, workspace given: WorkspaceStore? = nil) throws -> Fixture {
        let workspace = given ?? WorkspaceStore()
        _ = NSApplication.shared
        NSApplication.shared.accessibilitySetValue(true,
            forAttribute: NSAccessibility.Attribute(rawValue: "AXEnhancedUserInterface"))
        let conversation = ConversationStore()
        conversation.set(try (0..<Self.rows).map(entry))
        let runs = AgentRunStore()
        // A private store for "Expand voice", so Larry's own setting is neither read nor changed.
        let suite = "thread-scroll-retention-" + UUID().uuidString
        let defaults = try XCTUnwrap(UserDefaults(suiteName: suite))
        defaults.set(true, forKey: "mortimer.interface.compactConversation")
        let view = NSHostingView(rootView: AdaptiveStageView(voiceState: .offline, wideWindow: true)
            .defaultAppStorage(defaults)
            .environment(workspace).environment(conversation).environment(runs)
            .environment(ConsoleNoticeState()).environment(DisplayResultStore())
            .environment(ShareCoordinator()).environment(DisplayWindowStore()).environment(DrawerState())
            .environmentObject(client()).environment(\.mortimerReduceMotion, true)
            .foregroundStyle(AppTheme.text).background(AppTheme.bg).preferredColorScheme(.dark))
        view.frame = NSRect(x: 0, y: 0, width: width, height: 700)
        let window = NSWindow(contentRect: view.frame, styleMask: [.borderless], backing: .buffered, defer: false)
        window.isReleasedWhenClosed = false; window.contentView = view; window.orderFrontRegardless()
        window.layoutIfNeeded(); view.layoutSubtreeIfNeeded()
        return Fixture(view: view, window: window, conversation: conversation, runs: runs,
                       workspace: workspace, defaults: defaults, suite: suite)
    }

    private func close(_ fixture: Fixture) {
        closeRenderingFixtureWindow(fixture.window)
        fixture.defaults.removePersistentDomain(forName: fixture.suite)
    }

    private func resize(_ fixture: Fixture, width: CGFloat) async throws {
        fixture.window.setFrame(NSRect(x: fixture.window.frame.minX, y: fixture.window.frame.minY,
                                       width: width, height: 700), display: true)
        fixture.view.frame = NSRect(x: 0, y: 0, width: width, height: 700)
        fixture.window.layoutIfNeeded()
        try await settle(fixture, milliseconds: 800)
    }

    private func result(_ title: String) throws -> WorkspaceResult {
        WorkspaceResult(payload: try JSONDecoder().decode(DisplayPayload.self,
            from: JSONSerialization.data(withJSONObject: ["title": title, "body": "\(title): high water at 11:40.", "surface": "drawer"])))
    }

    private func wheel(_ scroll: NSScrollView, lines: Int32, times: Int) async throws {
        for _ in 0..<times {
            let event = try XCTUnwrap(CGEvent(scrollWheelEvent2Source: nil, units: .line, wheelCount: 1,
                                              wheel1: lines, wheel2: 0, wheel3: 0), "could not make a scroll-wheel event")
            scroll.scrollWheel(with: try XCTUnwrap(NSEvent(cgEvent: event)))
            try await Task.sleep(for: .milliseconds(60))
        }
    }

    private struct Reading {
        let top: Int
        let rows: [Int]
    }

    /// The reader's place by content: the first row wholly in view.
    private func readingPlace(_ fixture: Fixture, _ context: String) throws -> (scroll: NSScrollView, place: Reading) {
        let scroll = try XCTUnwrap(threadScroll(in: fixture.view), "\(context): the stage has a scrolling thread")
        let rows = try rowsInView(fixture, scroll: scroll)
        return (scroll, Reading(top: try XCTUnwrap(rows.first, "\(context): a thread row is in view"), rows: rows))
    }

    /// After the stage rebuilt or resized the thread: the same row is still at
    /// the top of the view (one row either way, for a row that lands on the
    /// edge at its new height) and the reader was not taken to the newest turn.
    @discardableResult
    private func assertPlaceKept(_ fixture: Fixture, was: Reading, new: Int,
                                 _ context: String, line: UInt = #line) throws -> NSScrollView {
        let now = try readingPlace(fixture, context)
        XCTAssertLessThanOrEqual(abs(now.place.top - was.top), 1,
            "\(context): row \(was.top) was at the top of the reader's view; now \(now.place.rows)", line: line)
        XCTAssertGreaterThan(distanceFromEnd(now.scroll), 100,
            "\(context): the reader must not be taken to the newest turn", line: line)
        let frames = labels(in: fixture.view)
        if new > 0 {
            XCTAssertNotNil(frames["Show \(new) new conversation turns"],
                "\(context): \(new) new turn(s) stay counted for the reader", line: line)
        }
        return now.scroll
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
        try await wheel(scroll, lines: 12, times: 6)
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
        defer { close(fixture) }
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
        defer { close(fixture) }
        let scroll = try await wheelUp(fixture)
        let place = offset(scroll)
        let anchor = try XCTUnwrap(try rowsInView(fixture, scroll: scroll).first, "a row is at the top of the view")

        for width: CGFloat in [1000, 1280] {
            XCTAssertGreaterThanOrEqual(Double(width), AdaptiveLayoutMetrics.minimumRailStageWidth)
            try await resize(fixture, width: width)
            XCTAssertTrue(threadScroll(in: fixture.view) === scroll, "width \(width): the thread was not rebuilt")
            XCTAssertEqual(offset(scroll), place, accuracy: 1, "width \(width): the reader's place")
            XCTAssertTrue(try rowsInView(fixture, scroll: scroll).contains(anchor),
                          "width \(width): row \(anchor) was at the top of the reader's view")
        }
    }

    // MARK: The stage rebuilds the thread

    /// Opening the drawer in a narrow window, or narrowing the window, moves
    /// the orb from the side rail to the bottom strip. That is a new thread
    /// view; the reader's place and their "new" count go with them.
    func testReaderKeepsTheirPlaceWhenTheOrbMovesBetweenTheRailAndTheBottomStrip() async throws {
        let fixture = try stage(width: 1280)
        defer { close(fixture) }
        _ = try await wheelUp(fixture)
        fixture.conversation.set(try (0...Self.rows).map(entry))
        try await settle(fixture)
        let was = try readingPlace(fixture, "before").place
        XCTAssertNotNil(labels(in: fixture.view)["Show 1 new conversation turns"])

        XCTAssertLessThan(700, AdaptiveLayoutMetrics.minimumRailStageWidth)
        try await resize(fixture, width: 700)
        try assertPlaceKept(fixture, was: was, new: 1, "orb to the bottom strip")

        // The rebuilt thread goes on counting, not following.
        fixture.conversation.set(try (0...(Self.rows + 1)).map(entry))
        try await settle(fixture)
        try assertPlaceKept(fixture, was: was, new: 2, "a turn after the move")

        try await resize(fixture, width: 1280)
        try assertPlaceKept(fixture, was: was, new: 2, "orb back to the rail")
    }

    func testReaderKeepsTheirPlaceWhenTheFirstResultArrivesBesideTheThread() async throws {
        let fixture = try stage(width: 1280)
        defer { close(fixture) }
        let alone = try await wheelUp(fixture)
        let was = try readingPlace(fixture, "before").place
        let widthAlone = alone.frame.width

        fixture.workspace.receive(try result("Tide table"))
        try await settle(fixture, milliseconds: 800)
        let beside = try assertPlaceKept(fixture, was: was, new: 0, "first result")
        XCTAssertLessThan(beside.frame.width, widthAlone - 100,
                          "the result must really have taken room beside the thread")
    }

    func testReaderKeepsTheirPlaceWhenVoiceIsExpandedAndMadeCompactAgain() async throws {
        let fixture = try stage(width: 1280)
        defer { close(fixture) }
        _ = try await wheelUp(fixture)
        let was = try readingPlace(fixture, "before").place

        fixture.defaults.set(false, forKey: "mortimer.interface.compactConversation")
        try await settle(fixture, milliseconds: 800)
        let expanded = try assertPlaceKept(fixture, was: was, new: 0, "voice expanded")

        fixture.defaults.set(true, forKey: "mortimer.interface.compactConversation")
        try await settle(fixture, milliseconds: 800)
        let compact = try assertPlaceKept(fixture, was: was, new: 0, "voice compact again")
        XCTAssertFalse(compact === expanded, "this test must cross a rebuild, or it proves nothing")
    }

    /// The restored place is where the reader is, not a lock: scrolling down
    /// to the end of the rebuilt thread follows new turns again.
    func testScrollingBackToTheEndOfARebuiltThreadFollowsNewTurnsAgain() async throws {
        let fixture = try stage(width: 1280)
        defer { close(fixture) }
        _ = try await wheelUp(fixture)
        let was = try readingPlace(fixture, "before").place
        try await resize(fixture, width: 700)
        let rebuilt = try assertPlaceKept(fixture, was: was, new: 0, "orb to the bottom strip")

        try await wheel(rebuilt, lines: -12, times: 14)
        try await settle(fixture, milliseconds: 400)
        XCTAssertLessThanOrEqual(distanceFromEnd(rebuilt), 26, "the wheel took the reader back to the end")

        fixture.conversation.set(try (0...Self.rows).map(entry))
        try await settle(fixture)
        let scroll = try XCTUnwrap(threadScroll(in: fixture.view))
        XCTAssertLessThanOrEqual(distanceFromEnd(scroll), 26, "a reader at the end follows the new turn")
        XCTAssertNil(labels(in: fixture.view)["Show 1 new conversation turns"], "and it is not counted as unseen")
    }

    /// The other half of the fix: a reader at the newest turn stays there
    /// through every rebuild, and goes on following.
    func testAReaderAtTheNewestTurnStaysThereThroughEveryRebuild() async throws {
        let fixture = try stage(width: 1280)
        defer { close(fixture) }
        try await settle(fixture, milliseconds: 700)
        func assertAtEnd(_ context: String) throws {
            let scroll = try XCTUnwrap(threadScroll(in: fixture.view), context)
            XCTAssertLessThanOrEqual(distanceFromEnd(scroll), 26, "\(context): still at the newest turn")
            XCTAssertTrue(try rowsInView(fixture, scroll: scroll).contains(Self.rows - 1), "\(context): the newest row is in view")
        }
        try assertAtEnd("start")
        try await resize(fixture, width: 700)
        try assertAtEnd("orb to the bottom strip")
        try await resize(fixture, width: 1280)
        try assertAtEnd("orb back to the rail")
        fixture.defaults.set(false, forKey: "mortimer.interface.compactConversation")
        try await settle(fixture, milliseconds: 800)
        try assertAtEnd("voice expanded")
        fixture.defaults.set(true, forKey: "mortimer.interface.compactConversation")
        try await settle(fixture, milliseconds: 800)
        try assertAtEnd("voice compact again")
        fixture.workspace.receive(try result("Tide table"))
        try await settle(fixture, milliseconds: 800)
        try assertAtEnd("first result")

        fixture.conversation.set(try (0...Self.rows).map(entry))
        try await settle(fixture)
        let scroll = try XCTUnwrap(threadScroll(in: fixture.view))
        XCTAssertLessThanOrEqual(distanceFromEnd(scroll), 26, "a new turn is followed")
        XCTAssertNil(labels(in: fixture.view)["Show 1 new conversation turns"])
    }

    /// A full view in the thread's place (here a comparison) is leaving the
    /// conversation, not a rearrangement of it. Coming back opens at the
    /// newest turn, as it did before the place was kept.
    func testComingBackFromAFullViewOpensAtTheNewestTurn() async throws {
        let workspace = WorkspaceStore()
        let first = try result("Tide table"), second = try result("Ferry times")
        workspace.receive(first); workspace.receive(second)
        let fixture = try stage(width: 1280, workspace: workspace)
        defer { close(fixture) }
        _ = try await wheelUp(fixture)

        workspace.select(first.id)
        XCTAssertTrue(workspace.compare(with: second.id), "the comparison must open")
        try await settle(fixture, milliseconds: 800)
        XCTAssertNil(try labels(in: fixture.view)[label(Self.rows - 1)], "the comparison has the thread's place")

        XCTAssertTrue(workspace.compare(with: nil))
        try await settle(fixture, milliseconds: 800)
        let scroll = try XCTUnwrap(threadScroll(in: fixture.view), "the thread is back")
        XCTAssertLessThanOrEqual(distanceFromEnd(scroll), 26, "back from a full view: the newest turn")
    }

    // MARK: The place itself

    func testTheAnchorIsTheTopRowInViewAndHowFarDownItTheViewStarts() throws {
        let frames = ["a": CGRect(x: 0, y: 0, width: 600, height: 40),
                      "b": CGRect(x: 0, y: 40, width: 600, height: 100),
                      "c": CGRect(x: 0, y: 140, width: 600, height: 40)]
        let anchor = try XCTUnwrap(ConversationThread.readingAnchor(frames: frames, offset: 65, height: 300))
        XCTAssertEqual(anchor.id, "b")
        XCTAssertEqual(anchor.fraction, 0.25, accuracy: 0.001)
        XCTAssertEqual(ConversationThread.readingAnchor(frames: frames, offset: 40, height: 300)?.id, "b",
                       "a row ending exactly at the top edge is not in view")
        XCTAssertNil(ConversationThread.readingAnchor(frames: frames, offset: 500, height: 300))
        XCTAssertNil(ConversationThread.readingAnchor(frames: frames, offset: 65, height: 0))
    }

    func testTheRestoredOffsetFollowsTheRowToItsNewHeightAndStaysInsideTheContent() {
        // The same row, twice as tall after the thread narrowed.
        let taller = CGRect(x: 0, y: 500, width: 300, height: 200)
        XCTAssertEqual(ConversationThread.readingOffset(anchor: taller, fraction: 0.25,
                                                        contentHeight: 3000, viewportHeight: 400), 550)
        XCTAssertEqual(ConversationThread.readingOffset(anchor: taller, fraction: 0.25,
                                                        contentHeight: 800, viewportHeight: 400), 400,
                       "never past the end")
        XCTAssertEqual(ConversationThread.readingOffset(anchor: CGRect(x: 0, y: -30, width: 300, height: 20),
                                                        fraction: 0, contentHeight: 800, viewportHeight: 400), 0,
                       "never before the start")
    }

    func testOnlyTheThreadOnScreenWritesThePlace() {
        var follow = ConversationThread.Follow()
        follow.scrolled(atBottom: false)
        let saved = ThreadReadingPlace.Saved(follow: follow, anchorID: "row-30", fraction: 0.5, itemIDs: ["row-30"])
        let place = ThreadReadingPlace()
        let old = UUID(), new = UUID()
        place.record(saved, by: old)
        XCTAssertNil(place.saved, "a thread that has not appeared does not write")
        place.claim(old); place.record(saved, by: old)
        XCTAssertEqual(place.saved, saved)
        place.claim(new); place.record(nil, by: old)
        XCTAssertEqual(place.saved, saved, "the thread being removed cannot erase the place its replacement starts from")
        place.record(nil, by: new)
        XCTAssertNil(place.saved, "a reader back at the newest turn has no place to keep")
        place.record(saved, by: new); place.clear()
        XCTAssertNil(place.saved)
    }
}
