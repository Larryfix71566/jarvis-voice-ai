import XCTest
@testable import JarvisKit
@testable import MortimerHost

/// WS-21 (Larry, 2026-12-22): "I am unable to move any of the results to the
/// external monitor. by default they should appear on the external monitor if
/// it is available". Through the real AppMessageRouter and the real transfer
/// coordinator, with only AppKit's screens and window faked.
private final class MonitorTransport: RTVITransport {
    weak var delegate: RTVITransportDelegate?
    func connect(config: JarvisConfig) async throws {}
    func disconnect() async {}
    var sent: [[String: Any]] = []
    func send(_ data: Data) throws {
        if let frame = try JSONSerialization.jsonObject(with: data) as? [String: Any] { sent.append(frame) }
    }
    func setMicEnabled(_ enabled: Bool) {}
    func emit(_ data: [String: Any]) throws {
        let frame = try JSONSerialization.data(withJSONObject: [
            "id": UUID().uuidString, "label": "rtvi-ai", "type": "server-message", "data": data])
        delegate?.transport(didReceiveFrame: frame)
    }
}

@MainActor
final class ExternalMonitorArrivalTests: XCTestCase {
    private static let builtIn = PlacementScreen(id: "BUILTIN", visibleFrame: CGRect(x: 0, y: 0, width: 1512, height: 945),
                                                 isMain: true, name: "Built-in Retina Display", isBuiltIn: true)
    private static let samsung = PlacementScreen(id: "SAMSUNG", visibleFrame: CGRect(x: 1512, y: 0, width: 3440, height: 1415),
                                                 name: "C34H89x")

    private final class Monitor {
        var screens: [PlacementScreen]
        var console: String
        var displayScreen: String?
        var assigned: [String] = []
        var opened = 0
        var closed = 0
        var clock: TimeInterval = 0
        var presents = true
        var keyboard = false
        var focused = 0
        var recorded: [String] = []
        init(screens: [PlacementScreen], console: String) { self.screens = screens; self.console = console }
    }

    private struct Fixture {
        let monitor: Monitor
        let transport: MonitorTransport
        let workspace: WorkspaceStore
        let display: DisplayWindowStore
        let coordinator: SupportingDisplayCoordinator
        let router: AppMessageRouter
        let session = UUID(), generation = UUID()
    }

    private func fixture(screens: [PlacementScreen]? = nil, console: String = "BUILTIN") throws -> Fixture {
        let transport = MonitorTransport()
        let client = JarvisClient(config: JarvisConfig(
            botURL: URL(string: "http://127.0.0.1:7860")!, adminURL: URL(string: "http://127.0.0.1:7861")!,
            wakeWordURL: URL(string: "ws://127.0.0.1:7862/ws")!, token: nil), stubTransport: transport)
        let workspace = WorkspaceStore()
        workspace.quietArrivals = true
        let display = DisplayWindowStore()
        let monitor = Monitor(screens: screens ?? [Self.builtIn, Self.samsung], console: console)
        let environment = SupportingDisplayCoordinator.Environment(
            screens: { monitor.screens },
            windowScreenID: { kind in
                switch kind {
                case .display: return display.isWindowOpen ? monitor.displayScreen : nil
                case .console: return monitor.console
                case .drawer: return nil
                }
            },
            consoleScreenID: { monitor.console },
            preferredSupportingScreenID: { nil },
            assignDisplay: { monitor.assigned.append($0) },
            openDisplay: {
                monitor.opened += 1
                guard monitor.presents else { return }
                display.setWindowOpen(true)
                monitor.displayScreen = monitor.assigned.last
            },
            closeDisplay: { monitor.closed += 1; display.setWindowOpen(false) },
            pause: { monitor.clock += 0.25; await Task.yield() },
            now: { monitor.clock },
            confirmTimeout: 3.5,
            consoleHasKeyboard: { monitor.keyboard },
            focusConsole: { monitor.focused += 1 },
            record: { monitor.recorded.append($0) })
        let supporting = SupportingDisplayCoordinator(workspace: workspace, display: display, environment: environment)
        let drawer = DrawerState()
        let console = ConsoleActionCoordinator(
            workspace: workspace, display: display,
            placement: WindowPlacement(drawer: drawer, windows: WindowActions()),
            drawer: drawer, client: client, supportingDisplay: supporting,
            screens: { monitor.screens })
        let router = AppMessageRouter()
        router.start(client: client, agentRuns: AgentRunStore(), displayResults: DisplayResultStore(),
                     displayWindow: display, workspace: workspace, conversation: ConversationStore(),
                     drawer: drawer, consoleCoordinator: console)
        let f = Fixture(monitor: monitor, transport: transport, workspace: workspace, display: display,
                        coordinator: supporting, router: router)
        try transport.emit(["type": "console/hello", "version": 1, "session_id": f.session.uuidString,
                            "generation": f.generation.uuidString, "actions": [], "input_types": []])
        return f
    }

    private func settle() async { for _ in 0..<400 { await Task.yield() } }

    private func ask(_ f: Fixture, sequence: Int = 1) async throws -> UUID {
        let id = UUID(), stamp = "input-\(sequence)"
        try f.transport.emit(["type": "user-transcription", "data": ["text": "Show me", "final": true,
            "timestamp": stamp, "user_id": "synthetic-user"]])
        try f.transport.emit(["type": "console/turn", "version": 1, "session_id": f.session.uuidString,
            "generation": f.generation.uuidString, "request_id": id.uuidString, "sequence": sequence,
            "state": "started", "input_timestamp": stamp, "input_user_id": "synthetic-user"])
        await settle()
        return id
    }

    private func deliver(_ f: Fixture, _ payload: [String: Any], answering origin: UUID?) async throws -> WorkspaceResult {
        var payload = payload
        if let origin { payload["origin_request_id"] = origin.uuidString }
        try f.transport.emit(["type": "display", "display": payload])
        await settle()
        return try XCTUnwrap(f.workspace.results.last)
    }

    private let weather: [String: Any] = [
        "kind": "weather", "title": "Weather", "surface": "window", "tool": "weather_report",
        "weather": ["schema": 1, "place": ["label": "Folly Beach", "source": "device", "approximate": false],
                    "units": "imperial", "now": ["temp": "82°", "condition": "Sunny", "symbol": "sun.max"],
                    "alerts": [], "summary": "Sunny", "attribution": "NWS"]]
    private func search(_ title: String = "Search", surface: String = "window") -> [String: Any] {
        ["kind": "markdown", "title": title, "body": "Results for \(title)", "surface": surface, "tool": "web_search"]
    }

    private func assertOnMonitor(_ f: Fixture, _ id: UUID, line: UInt = #line) {
        XCTAssertTrue(f.coordinator.isPresented(.result(id)), "the monitor renders it", line: line)
        XCTAssertEqual(f.monitor.displayScreen, "SAMSUNG", line: line)
        XCTAssertTrue(f.workspace.showsConversation, "the conversation stays in the main window", line: line)
        XCTAssertFalse(f.workspace.unreadIDs.contains(id), "it has been shown", line: line)
        XCTAssertTrue(f.workspace.containsResult(id), "its card is still in the thread", line: line)
    }

    // MARK: Opens there by default

    func testEveryKindOfAnswerOpensOnTheExternalMonitor() async throws {
        for payload in [weather, search(), search("Drawer", surface: "drawer")] {
            let f = try fixture()
            let result = try await deliver(f, payload, answering: try await ask(f))
            assertOnMonitor(f, result.id)
            XCTAssertEqual(f.monitor.assigned, ["SAMSUNG"])
            XCTAssertEqual(f.monitor.opened, 1)
            XCTAssertEqual(f.monitor.recorded.count, 1)
            XCTAssertTrue(f.monitor.recorded[0].contains("code=display_presented automatic=true"))
            f.router.stop()
        }
    }

    func testASecondAnswerToTheSameRequestReplacesTheFirstWithoutReopening() async throws {
        let f = try fixture()
        defer { f.router.stop() }
        let origin = try await ask(f)
        let first = try await deliver(f, weather, answering: origin)
        let second = try await deliver(f, search("Radar"), answering: origin)
        assertOnMonitor(f, second.id)
        XCTAssertTrue(f.workspace.containsResult(first.id))
        XCTAssertEqual(f.monitor.opened, 1, "the open window is reused, not brought forward again")
        XCTAssertEqual(f.monitor.closed, 0)
    }

    func testTwoAnswersArrivingTogetherLeaveTheNewestOpen() async throws {
        let f = try fixture()
        defer { f.router.stop() }
        let origin = try await ask(f)
        for payload in [search("One"), search("Two")] {
            var payload = payload
            payload["origin_request_id"] = origin.uuidString
            try f.transport.emit(["type": "display", "display": payload])
        }
        await settle()
        let newest = try XCTUnwrap(f.workspace.results.last)
        XCTAssertEqual(f.workspace.results.count, 2)
        assertOnMonitor(f, newest.id)
        XCTAssertTrue(f.display.isWindowOpen)
        XCTAssertEqual(f.monitor.closed, 0)
    }

    func testTypingKeepsTheKeyboard() async throws {
        let f = try fixture()
        defer { f.router.stop() }
        f.monitor.keyboard = true
        _ = try await deliver(f, search(), answering: try await ask(f))
        XCTAssertEqual(f.monitor.focused, 1)
    }

    // MARK: Falls back to the main window

    func testWithNoExternalMonitorTheMainWindowIsUsed() async throws {
        for payload in [weather, search()] {
            let f = try fixture(screens: [Self.builtIn])
            let result = try await deliver(f, payload, answering: try await ask(f))
            XCTAssertFalse(f.workspace.showsConversation)
            XCTAssertEqual(f.workspace.activeID, result.id)
            XCTAssertEqual(f.monitor.opened, 0)
            f.router.stop()
        }
    }

    func testAMonitorThatNeverConfirmsFallsBackToTheMainWindow() async throws {
        for payload in [weather, search(), search("Drawer", surface: "drawer")] {
            let f = try fixture()
            f.monitor.presents = false
            let result = try await deliver(f, payload, answering: try await ask(f))
            XCTAssertFalse(f.workspace.showsConversation, "the answer is not lost")
            XCTAssertEqual(f.workspace.activeID, result.id)
            XCTAssertNil(f.workspace.supportingContent)
            f.router.stop()
        }
    }

    func testTheConsoleOnTheMonitorDoesNotSendResultsToTheMacsOwnPanel() async throws {
        let f = try fixture(console: "SAMSUNG")
        defer { f.router.stop() }
        XCTAssertNil(f.coordinator.defaultResultScreen())
        let result = try await deliver(f, search(), answering: try await ask(f))
        XCTAssertEqual(f.workspace.activeID, result.id)
        XCTAssertEqual(f.monitor.opened, 0)
    }

    // MARK: What must not open there by itself

    func testAProtectedLocalAnswerNeverLeavesTheMainWindow() async throws {
        let f = try fixture()
        defer { f.router.stop() }
        var payload = search("Balance")
        payload["data_policy"] = "local_only"
        let result = try await deliver(f, payload, answering: try await ask(f))
        XCTAssertEqual(f.workspace.activeID, result.id)
        XCTAssertNil(f.workspace.supportingContent)
        XCTAssertEqual(f.monitor.opened, 0)
    }

    func testABackgroundOrUnrelatedResultStaysACard() async throws {
        let f = try fixture()
        defer { f.router.stop() }
        let origin = try await ask(f)
        var research = search("Research")
        research["tool"] = "research_report"
        for (payload, answering) in [(research, UUID?.some(origin)), (search(), nil), (weather, UUID())] {
            let result = try await deliver(f, payload, answering: answering)
            XCTAssertTrue(f.workspace.unreadIDs.contains(result.id))
        }
        XCTAssertEqual(f.monitor.opened, 0)
        XCTAssertTrue(f.workspace.showsConversation)
    }

    // MARK: Bringing a result back by voice

    /// Sends one voice console action and returns the app's reply.
    private func act(_ f: Fixture, _ action: String, _ target: UUID) async throws -> [String: Any] {
        let id = UUID()
        try f.transport.emit(["type": "console/request", "version": 1, "session_id": f.session.uuidString,
            "generation": f.generation.uuidString, "request_id": id.uuidString,
            "revision": f.workspace.consoleRevision, "action": action, "target": target.uuidString, "args": [:]])
        await settle()
        return try XCTUnwrap(f.transport.sent.last {
            $0["type"] as? String == "console/result"
                && ($0["request_id"] as? String)?.caseInsensitiveCompare(id.uuidString) == .orderedSame
        }, "no reply to \(action)")
    }

    /// Larry's session of 2026-12-23, 13:27: "Can you bring the weather back
    /// to the main screen?" ran `result_reopen`, the app answered "applied"
    /// and Mortimer said it was back while the monitor still showed it.
    func testReopenSaysTheResultIsStillOnTheMonitorAndReturnBringsItBack() async throws {
        let f = try fixture()
        defer { f.router.stop() }
        let origin = try await ask(f)
        let result = try await deliver(f, weather, answering: origin)
        assertOnMonitor(f, result.id)

        let reopened = try await act(f, "result_reopen", result.id)
        XCTAssertTrue(f.coordinator.isPresented(.result(result.id)))
        let said = try XCTUnwrap(reopened["summary"] as? String)
        XCTAssertTrue(said.contains("still on C34H89x"), said)
        XCTAssertLessThanOrEqual(said.count, 240)

        let returned = try await act(f, "display_return", result.id)
        XCTAssertEqual(returned["status"] as? String, "ok")
        XCTAssertEqual(returned["summary"] as? String, "Weather is back in the main window.")
        XCTAssertFalse(f.coordinator.isPresented(.result(result.id)))
        XCTAssertEqual(f.monitor.closed, 1)
        XCTAssertEqual(f.workspace.activeID, result.id)

        let again = try await act(f, "result_reopen", result.id)
        XCTAssertEqual(again["summary"] as? String, "Console action applied.")
    }

    // MARK: Card button

    func testTheCardButtonNamesTheMonitor() throws {
        XCTAssertEqual(ResultCarouselView.displayButtonTitle(screenName: "C34H89x"), "Show on C34H89x")
        XCTAssertEqual(ResultCarouselView.displayButtonTitle(screenName: ""), "Show on display")
        XCTAssertEqual(ResultCarouselView.displayButtonTitle(screenName: nil), "Show on display")
        let f = try fixture()
        defer { f.router.stop() }
        XCTAssertEqual(f.coordinator.defaultResultScreen()?.name, "C34H89x")
    }
}
