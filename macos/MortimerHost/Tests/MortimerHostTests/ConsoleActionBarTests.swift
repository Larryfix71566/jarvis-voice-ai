import XCTest
import SwiftUI
import AppKit
import JarvisKit
@testable import MortimerHost

/// WS-17 (Larry, 2026-09-30): "all buttons on the console line, none below."
/// Since interface cleanup Phase 2 (plan §5.1) that line is the top capsule:
/// `TopBarView` hosts the one control row (`ConsoleActionBar(embedded: true)`)
/// beside Glance, the command menu, Inspect and More. The rendered tests
/// below mount the capsule the way the console does, above the stage, so
/// they fail if a second control row or a second Connect comes back. The
/// stage, the results view and the result pane draw no buttons of their own.
@MainActor
final class ConsoleActionBarTests: XCTestCase {
    private func result(_ title: String) throws -> WorkspaceResult {
        WorkspaceResult(payload: try JSONDecoder().decode(DisplayPayload.self,
            from: Data(#"{"title":"\#(title)","body":"Body of \#(title)","surface":"drawer"}"#.utf8)))
    }

    // MARK: Rules

    func testModeFollowsTheInventoryPrecedence() {
        typealias B = ConsoleActionBar
        XCTAssertEqual(B.mode(conversation: true, skills: true, memory: false, atlas: false, workflows: false), .conversation)
        XCTAssertEqual(B.mode(conversation: false, skills: true, memory: true, atlas: false, workflows: false), .skills)
        XCTAssertEqual(B.mode(conversation: false, skills: false, memory: true, atlas: true, workflows: false), .memory)
        XCTAssertEqual(B.mode(conversation: false, skills: false, memory: false, atlas: true, workflows: false), .atlas)
        XCTAssertEqual(B.mode(conversation: false, skills: false, memory: false, atlas: false, workflows: true), .workflows)
        XCTAssertEqual(B.mode(conversation: false, skills: false, memory: false, atlas: false, workflows: false), .results)
    }

    func testActionsTargetTheChosenSideOfAComparison() throws {
        let a = try result("A"), b = try result("B")
        XCTAssertEqual(ConsoleActionBar.actionTarget(active: a, comparison: nil, side: .b)?.id, a.id,
                       "no comparison: the active result")
        XCTAssertEqual(ConsoleActionBar.actionTarget(active: a, comparison: b, side: .a)?.id, a.id)
        XCTAssertEqual(ConsoleActionBar.actionTarget(active: a, comparison: b, side: .b)?.id, b.id)
        XCTAssertNil(ConsoleActionBar.actionTarget(active: nil, comparison: nil, side: .a))
    }

    func testActionsAppearOnlyWhileAResultIsShown() {
        XCTAssertTrue(ConsoleActionBar.showsActions(mode: .results, hasActiveResult: true))
        XCTAssertFalse(ConsoleActionBar.showsActions(mode: .results, hasActiveResult: false))
        XCTAssertFalse(ConsoleActionBar.showsActions(mode: .conversation, hasActiveResult: true))
        XCTAssertFalse(ConsoleActionBar.showsActions(mode: .atlas, hasActiveResult: true))
    }

    // MARK: Supporting display (Codex review of #147, 10-02)

    /// Layout 2 with no result open (Knowledge Atlas shown): Actions is
    /// hidden, yet memory graph, Skills and Workflows can still be sent to
    /// the supporting display from Knowledge and Tools.
    func testSendToDisplayStaysAvailableWithNoResultOpen() {
        let workspace = WorkspaceStore()
        workspace.openAtlas()
        XCTAssertNil(workspace.activeResult)
        XCTAssertFalse(ConsoleActionBar.showsActions(mode: .atlas, hasActiveResult: false))

        let knowledge = ConsoleActionBar.knowledgeDisplayCommands(windowOpen: false)
        let tools = ConsoleActionBar.toolsDisplayCommands(windowOpen: false)
        XCTAssertEqual(knowledge.map(\.content), [.memoryGraph])
        XCTAssertEqual(tools.map(\.content), [.skills, .workflows])
        for command in knowledge + tools {
            XCTAssertTrue(ConsoleActionBar.apply(command, to: workspace), command.title)
            XCTAssertEqual(workspace.supportingContent, command.content, command.title)
        }
    }

    func testReturnHereAppearsOnlyWhileTheDisplayWindowIsOpen() {
        XCTAssertFalse(ConsoleActionBar.knowledgeDisplayCommands(windowOpen: false).contains { $0.content == nil })
        XCTAssertEqual(ConsoleActionBar.knowledgeDisplayCommands(windowOpen: true).last?.title, "Return display content here")
        XCTAssertEqual(ConsoleActionBar.toolsDisplayCommands(windowOpen: true).last?.title, "Return display content here")
        XCTAssertFalse(ConsoleActionBar.apply(.init(title: "Return display content here", content: nil), to: WorkspaceStore()))
    }

    func testPinnedResultsCanBeSentWithoutOpeningThem() throws {
        let a = try result("A"), b = try result("B")
        let workspace = WorkspaceStore()
        workspace.receive(a); workspace.receive(b)
        XCTAssertTrue(workspace.pin(b.id))
        let commands = ConsoleActionBar.pinnedDisplayCommands(results: workspace.results,
                                                              isPinned: { workspace.pinnedIDs.contains($0) })
        XCTAssertEqual(commands.map(\.content), [.result(b.id)])
        XCTAssertTrue(ConsoleActionBar.apply(commands[0], to: workspace))
        XCTAssertEqual(workspace.supportingContent, .result(b.id))
    }

    // MARK: Rendered

    private func labels(layoutVersion: Int, width: CGFloat, withBar: Bool) throws -> [String] {
        _ = NSApplication.shared
        NSApplication.shared.accessibilitySetValue(true,
            forAttribute: NSAccessibility.Attribute(rawValue: "AXEnhancedUserInterface"))
        let suite = "console-bar-" + UUID().uuidString
        let defaults = try XCTUnwrap(UserDefaults(suiteName: suite))
        defer { defaults.removePersistentDomain(forName: suite) }
        defaults.set(layoutVersion, forKey: "mortimer.interface.layoutVersion")
        let workspace = WorkspaceStore()
        let first = try result("Weather — Folly Beach"), second = try result("Research — Charleston")
        workspace.receive(first); workspace.receive(second)
        workspace.select(first.id)                       // the results view, a result shown
        let client = JarvisClient(config: JarvisConfig(botURL: URL(string: "http://127.0.0.1:7860")!,
            adminURL: URL(string: "http://127.0.0.1:7861")!, wakeWordURL: URL(string: "ws://127.0.0.1:7862/ws")!, token: "synthetic"))
        // The capsule spans the console window, which is never narrower than
        // 900 (ConsoleView); the stage below it is narrower when the drawer
        // is open. `width` is the stage's width.
        let windowWidth = max(width, 900)
        let view = NSHostingView(rootView: VStack(alignment: .leading, spacing: 0) {
                if withBar { TopBarView() }
                AdaptiveStageView(voiceState: .offline, wideWindow: width >= 1000)
                    .frame(width: width)
            }
            .frame(width: windowWidth, alignment: .leading)
            .defaultAppStorage(defaults)
            .environment(workspace).environmentObject(client)
            .environment(AgentRunStore()).environment(DrawerState()).environment(DisplayResultStore())
            .environment(ConversationStore()).environment(ConsoleNoticeState())
            .environment(DisplayWindowStore()).environment(ShareCoordinator())
            .environment(\.mortimerReduceMotion, true)
            .preferredColorScheme(.dark))
        view.frame = NSRect(x: 0, y: 0, width: windowWidth, height: 640)
        let window = NSWindow(contentRect: view.frame, styleMask: [.borderless], backing: .buffered, defer: false)
        window.isReleasedWhenClosed = false; window.contentView = view; window.orderFrontRegardless()
        defer { closeRenderingFixtureWindow(window) }
        window.layoutIfNeeded(); view.layoutSubtreeIfNeeded()
        RunLoop.main.run(until: Date().addingTimeInterval(0.2))
        var found: [String] = []
        var seen = Set<ObjectIdentifier>()
        func visit(_ value: Any) {
            // Each element once, so a label's count is a count of controls.
            guard let object = value as? NSObject, seen.insert(ObjectIdentifier(object)).inserted else { return }
            // A plain SwiftUI Menu is an AXMenuButton whose name is its
            // AXTitle, returned as an NSAttributedString (probe on the Mac,
            // 09-30: title "Knowledge" for every Menu form, label empty).
            // Collect label, title (string or attributed) and identifier.
            var names = Set<String>()
            for selector in ["accessibilityLabel", "accessibilityTitle"] {
                let sel = NSSelectorFromString(selector)
                guard object.responds(to: sel), let raw = object.perform(sel)?.takeUnretainedValue() else { continue }
                let text = (raw as? String) ?? (raw as? NSAttributedString)?.string ?? ""
                if !text.isEmpty, names.insert(text).inserted { found.append(text) }
            }
            // A static text reports its string as its value. Kept apart from
            // the names so that body text never reads as a control.
            let value = NSSelectorFromString("accessibilityValue")
            if object.responds(to: value), let text = object.perform(value)?.takeUnretainedValue() as? String,
               !text.isEmpty { found.append("value:" + text) }
            // One marker for each control that offers to connect, whatever
            // of label and title it reports.
            if !names.isDisjoint(with: ["Connect", "Connect to Mortimer"]) { found.append("control:connect") }
            let ident = NSSelectorFromString("accessibilityIdentifier")
            if object.responds(to: ident), let text = object.perform(ident)?.takeUnretainedValue() as? String,
               !text.isEmpty { found.append("id:" + text) }
            let children = NSSelectorFromString("accessibilityChildren")
            if object.responds(to: children), let values = object.perform(children)?.takeUnretainedValue() as? [Any] {
                values.forEach(visit)
            }
        }
        visit(view)
        return found
    }

    /// Controls that used to sit in rows below the console header.
    private let formerSecondRow = ["Return to workspace", "Knowledge Atlas", "Memory graph", "Skills", "Workflows",
                                   "Pin", "Compare", "Display", "Copy selected result", "Share selected result",
                                   "Export…", "Close Weather — Folly Beach"]

    func testTheCapsuleIsTheOneControlRowAtEveryWidth() throws {
        for width: CGFloat in [520, 1000, 1600, 2560] {
            let found = try labels(layoutVersion: 2, width: width, withBar: true)
            for label in formerSecondRow {
                XCTAssertFalse(found.contains(label), "layout 2 at \(width): \(label) is drawn below the capsule: \(found)")
            }
            for id in ["conversation", "results", "knowledge", "tools", "actions"] {
                XCTAssertEqual(found.filter { $0 == "id:console.\(id)" }.count, 1,
                               "layout 2 at \(width): console.\(id) must be in the capsule exactly once: \(found)")
            }
            // What the capsule carries beside the control row (plan §5.1).
            for name in ["value:MORTIMER", "Glance", "Command menu", "Inspect", "More"] {
                XCTAssertTrue(found.contains(where: { $0 == name || $0.hasPrefix(name + ":") }),
                              "layout 2 at \(width): the capsule has no \(name): \(found)")
            }
            // "One Connect" (plan §5.3): the one beside the orb, none in the capsule.
            XCTAssertEqual(found.filter { $0 == "control:connect" }.count, 1,
                           "layout 2 at \(width): exactly one Connect while offline: \(found)")
            XCTAssertEqual(found.filter { $0 == "id:orb.connect" }.count, 1,
                           "layout 2 at \(width): the one Connect is the one beside the orb: \(found)")
            for name in ["Conversation", "Knowledge", "Tools", "Actions", "Results · 2"] {
                XCTAssertTrue(found.contains(name), "layout 2 at \(width): no accessible name \(name) in the console row: \(found)")
            }
        }
    }

    func testTheStageAloneDrawsNoControlsInLayoutTwo() throws {
        let found = try labels(layoutVersion: 2, width: 1200, withBar: false)
        for label in formerSecondRow + ["Expand voice", "Keep voice compact"] {
            XCTAssertFalse(found.contains(label), "the layout-2 stage draws \(label): \(found)")
        }
    }

    func testRetiredLayoutPreferenceCannotRestoreDuplicateRows() throws {
        let found = try labels(layoutVersion: 1, width: 1600, withBar: false)
        for label in ["Pin", "Close Weather — Folly Beach", "Copy selected result"] {
            XCTAssertFalse(found.contains(label), "retired layout restored \(label): \(found)")
        }
    }
}
