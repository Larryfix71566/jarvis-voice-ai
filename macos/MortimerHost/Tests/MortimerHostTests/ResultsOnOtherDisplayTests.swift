import XCTest
import SwiftUI
import AppKit
import JarvisKit
@testable import MortimerHost

/// Larry, 2026-12-24: "when the results move to the external display we still
/// see an empty window in the main screen, that is not optimal."
@MainActor
final class ResultsOnOtherDisplayTests: XCTestCase {
    private func result(_ title: String) throws -> WorkspaceResult {
        WorkspaceResult(payload: try JSONDecoder().decode(DisplayPayload.self, from:
            JSONSerialization.data(withJSONObject: ["title": title, "body": "Body of \(title)", "surface": "window"])))
    }

    func testAResultOnTheOtherDisplayLeavesTheMainResults() throws {
        let workspace = WorkspaceStore(), display = DisplayWindowStore()
        let weather = try result("Weather"), search = try result("Search")
        workspace.receive(search); workspace.receive(weather)
        XCTAssertEqual(ResultCarouselView.cards(in: workspace, display: display).count, 2)

        XCTAssertTrue(workspace.sendToDisplay(.result(weather.id)))
        XCTAssertEqual(ResultCarouselView.cards(in: workspace, display: display).count, 2,
                       "still here until the other display is showing it")
        display.setWindowOpen(true)
        XCTAssertEqual(ResultCarouselView.cards(in: workspace, display: display).map(\.id), [search.id])
        XCTAssertEqual(AdaptiveStageView.contentAway(workspace: workspace, display: display), [.result(weather.id)])

        display.setWindowOpen(false)
        XCTAssertEqual(ResultCarouselView.cards(in: workspace, display: display).count, 2, "closing brings it back")
        XCTAssertTrue(AdaptiveStageView.contentAway(workspace: workspace, display: display).isEmpty)
    }

    func testTheStripNamesWhatIsAway() {
        XCTAssertEqual(SupportingDisplayStrip.message(titles: ["Weather"]), "Weather is on the other display")
        XCTAssertEqual(SupportingDisplayStrip.message(titles: ["the memory graph", "Weather"]),
                       "The memory graph and Weather are on the other display")
        XCTAssertEqual(SupportingDisplayStrip.message(titles: ["Weather", "B", "C"]),
                       "Weather and 2 more are on the other display")
    }

    /// The real stage: no results panel for a result that is elsewhere.
    func testTheStageGivesTheConversationTheSpace() throws {
        _ = NSApplication.shared
        NSApplication.shared.accessibilitySetValue(true,
            forAttribute: NSAccessibility.Attribute(rawValue: "AXEnhancedUserInterface"))
        let workspace = WorkspaceStore(), display = DisplayWindowStore()
        let weather = try result("Weather")
        workspace.receive(weather); workspace.select(weather.id)
        let client = JarvisClient(config: JarvisConfig(botURL: URL(string: "http://127.0.0.1:7860")!,
            adminURL: URL(string: "http://127.0.0.1:7861")!, wakeWordURL: URL(string: "ws://127.0.0.1:7862/ws")!, token: "synthetic"))
        let conversation = ConversationStore()
        let view = NSHostingView(rootView: AdaptiveStageView(voiceState: .offline, wideWindow: true)
            .environment(workspace).environment(conversation).environment(AgentRunStore())
            .environment(ConsoleNoticeState()).environment(DisplayResultStore())
            .environment(ShareCoordinator()).environment(display).environment(DrawerState())
            .environmentObject(client).environment(\.mortimerReduceMotion, true)
            .foregroundStyle(AppTheme.text).background(AppTheme.bg).preferredColorScheme(.dark))
        view.frame = CGRect(x: 0, y: 0, width: 1280, height: 760)
        let window = NSWindow(contentRect: view.frame, styleMask: [.borderless], backing: .buffered, defer: false)
        window.isReleasedWhenClosed = false
        window.contentView = view
        window.orderFrontRegardless()
        defer { closeRenderingFixtureWindow(window) }
        func text() -> String {
            view.layoutSubtreeIfNeeded()
            RunLoop.main.run(until: Date().addingTimeInterval(0.5))
            var seen = Set<ObjectIdentifier>(), found: [String] = []
            func visit(_ value: Any) {
                guard let object = value as? NSObject, seen.insert(ObjectIdentifier(object)).inserted else { return }
                for name in ["accessibilityLabel", "accessibilityValue", "accessibilityTitle"] {
                    let selector = NSSelectorFromString(name)
                    if object.responds(to: selector),
                       let string = object.perform(selector)?.takeUnretainedValue() as? String { found.append(string) }
                }
                let children = NSSelectorFromString("accessibilityChildren")
                if object.responds(to: children),
                   let items = object.perform(children)?.takeUnretainedValue() as? [Any] { items.forEach(visit) }
            }
            visit(view)
            return found.joined(separator: "\n")
        }
        let before = text()
        XCTAssertTrue(before.contains("Show all results"), before)
        XCTAssertFalse(before.contains("Bring back"), before)
        capture(window, "main-with-result")

        _ = workspace.sendToDisplay(.result(weather.id))
        display.setWindowOpen(true)
        let away = text()
        XCTAssertFalse(away.contains("Show all results"), "no empty results panel: \(away)")
        XCTAssertTrue(away.contains("Weather is on the other display"), away)
        XCTAssertTrue(away.contains("Bring back"), away)
        capture(window, "main-result-away")
    }

    private func capture(_ window: NSWindow, _ name: String) {
        guard let directory = ProcessInfo.processInfo.environment["PROBE_DIR"] else { return }
        let process = Process()
        process.executableURL = URL(fileURLWithPath: "/usr/sbin/screencapture")
        process.arguments = ["-x", "-o", "-l\(window.windowNumber)", "\(directory)/\(name).png"]
        try? process.run(); process.waitUntilExit()
    }
}
