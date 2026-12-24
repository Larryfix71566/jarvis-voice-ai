import Foundation
import JarvisKit

/// WS-21 (`docs/plans/MORTIMER_SUPPORTING_DISPLAY_TRANSFER_PLAN.md` D1–D3):
/// the one route by which content reaches the supporting display. Voice
/// (`display_show`, `skill_display_transfer`) and the pointer menus both call
/// `transfer`, which validates the content and the destination before
/// anything opens, and reports success only once the display window is
/// presenting that content on that screen.
///
/// Larry, 10-03, on `63aaeef`: "put the radar on the external monitor"
/// opened an empty supporting display while Mortimer said it was there. The
/// voice command opened the window without assigning content and reported
/// success before the app confirmed anything (Codex's audit, F1/F2).
@MainActor
final class SupportingDisplayCoordinator {
    enum Outcome: Equatable {
        /// The display confirmed it is presenting `title` on `screen`.
        case presented(title: String, screen: String)
        /// The same content was already presented on that screen; nothing
        /// reopened.
        case alreadyShowing(title: String, screen: String)
        /// The result left the display and is open in the main window.
        case returned(title: String)
        /// The result was not on the display; it is open in the main window.
        case alreadyInMain(title: String)
        /// Refused before anything opened.
        case rejected(code: String, reason: String)
        /// Opened but not confirmed (timeout, disconnect, superseded).
        case failed(code: String, reason: String)

        var status: String {
            switch self {
            case .presented, .returned: return "ok"
            case .alreadyShowing, .alreadyInMain: return "noop"
            case .rejected, .failed: return "error"
            }
        }

        var code: String {
            switch self {
            case .presented: return "display_presented"
            case .alreadyShowing: return "already_showing"
            case .returned: return "returned_to_main"
            case .alreadyInMain: return "already_in_main"
            case .rejected(let code, _), .failed(let code, _): return code
            }
        }

        var summary: String {
            switch self {
            case .presented(let title, let screen): return "\(Self.sentence(title)) is now on \(screen)."
            case .alreadyShowing(let title, let screen): return "\(Self.sentence(title)) is already on \(screen)."
            case .returned(let title): return "\(Self.sentence(title)) is back in the main window."
            case .alreadyInMain(let title): return "\(Self.sentence(title)) is already in the main window."
            case .rejected(_, let reason), .failed(_, let reason): return reason
            }
        }

        static func sentence(_ text: String) -> String {
            text.prefix(1).uppercased() + text.dropFirst()
        }

        var succeeded: Bool {
            switch self {
            case .presented, .alreadyShowing, .returned, .alreadyInMain: return true
            case .rejected, .failed: return false
            }
        }
    }

    /// The seams to AppKit and placement, injectable for tests.
    struct Environment {
        var screens: @MainActor () -> [PlacementScreen]
        var windowScreenID: @MainActor (HostWindowKind) -> String?
        var consoleScreenID: @MainActor () -> String?
        var preferredSupportingScreenID: @MainActor () -> String?
        var assignDisplay: @MainActor (String) -> Void
        var openDisplay: @MainActor () -> Void
        var closeDisplay: @MainActor () -> Void
        var pause: @MainActor () async -> Void
        var now: @MainActor () -> TimeInterval
        /// Inside the bot's 5 s wait for a console result.
        var confirmTimeout: TimeInterval = 3.5
        /// Whether the console has the keyboard, and giving it back: a result
        /// that opens by itself must not interrupt typing.
        var consoleHasKeyboard: @MainActor () -> Bool = { false }
        var focusConsole: @MainActor () -> Void = {}
        /// One line per settled transfer, codes only, for reading later.
        var record: @MainActor (String) -> Void = { _ in }

        static func live(placement: WindowPlacement) -> Environment {
            Environment(
                screens: { ScreenPlacement.shared.currentScreens() },
                windowScreenID: { ScreenPlacement.shared.screenID(of: $0) },
                consoleScreenID: { ScreenPlacement.shared.consoleScreenID() },
                preferredSupportingScreenID: { ScreenPlacement.shared.preferredSupportingScreenID },
                assignDisplay: { _ = ScreenPlacement.shared.assignDisplay(to: $0) },
                openDisplay: { placement.openDisplay() },
                closeDisplay: { placement.closeDisplay() },
                pause: { _ = try? await Task.sleep(nanoseconds: 50_000_000) },
                now: { ProcessInfo.processInfo.systemUptime },
                consoleHasKeyboard: { findHostWindow(kind: .console)?.isKeyWindow ?? false },
                focusConsole: { findHostWindow(kind: .console)?.makeKey() },
                record: { WindowProbeView.appendToRepoLog($0) })
        }
    }

    private let workspace: WorkspaceStore
    private let display: DisplayWindowStore
    private let environment: Environment
    private var generation = 0
    /// The accepted transfer still waiting for confirmation, if any. A newer
    /// accepted transfer takes it over; a rejected request never touches it
    /// (Codex review of #171).
    private var pending: Pending?

    /// What a chain of superseding transfers started from, so whichever one
    /// settles last can put it back: the selection before the first one, and
    /// whether the window was already open then.
    private struct Pending {
        let priorSelection: SupportingDisplayContent?
        let windowWasOpen: Bool
    }

    private let notices: ConsoleNoticeState?
    var publishWithoutConsole: (@MainActor () -> Void)?

    init(workspace: WorkspaceStore, display: DisplayWindowStore, environment: Environment,
         notices: ConsoleNoticeState? = nil) {
        self.workspace = workspace
        self.display = display
        self.environment = environment
        self.notices = notices
    }

    // MARK: Transfer

    /// Only a confirmed change should advance the revision observed by ConsoleView.
    /// A refusal while another transfer is pending still owns its own error notice.
    @discardableResult
    func show(_ content: SupportingDisplayContent) -> Task<Void, Never> {
        Task { @MainActor in
            let priorID = notices?.consoleResult?.requestID
            let outcome = await transfer(content, screenID: nil)
            if case .presented = outcome { displayInventoryChanged() }
            notices?.finishPointerDisplayRequest(outcome, replacing: priorID)
        }
    }

    /// The pointer form of `returnToMain`: bring each of these back here.
    @discardableResult
    func bringBack(_ ids: [UUID]) -> Task<Void, Never> {
        Task { @MainActor in
            for id in ids {
                let priorID = notices?.consoleResult?.requestID
                let outcome = await returnToMain(id)
                if case .returned = outcome { displayInventoryChanged() }
                notices?.finishPointerDisplayRequest(outcome, replacing: priorID)
            }
        }
    }

    /// Where a new result opens by default (Larry, 2026-12-22: "by default they
    /// should appear on the external monitor if it is available"): a connected
    /// screen that is neither the Mac's own panel nor the one the console is
    /// on. The display window's screen wins, then the last one used. Nil keeps
    /// the result in the main window.
    func defaultResultScreen() -> PlacementScreen? {
        let consoleID = environment.consoleScreenID()
        let candidates = environment.screens().filter { $0.id != consoleID && !$0.isBuiltIn }
        let preferred = [environment.windowScreenID(.display), environment.preferredSupportingScreenID()]
            .compactMap { $0 }
        return preferred.lazy.compactMap({ id in candidates.first { $0.id == id } }).first ?? candidates.first
    }

    /// Open a newly arrived answer on `screen` through the same validated,
    /// confirmed route as `show`. `settled` gets the outcome, so the router
    /// can fall back to the main window when the display did not confirm.
    @discardableResult
    func present(_ content: SupportingDisplayContent, on screen: PlacementScreen,
                 settled: @escaping @MainActor (Outcome) -> Void) -> Task<Void, Never> {
        Task { @MainActor in
            let priorID = notices?.consoleResult?.requestID
            let hadKeyboard = environment.consoleHasKeyboard()
            let outcome = await transfer(content, screenID: screen.id, reopen: false)
            if hadKeyboard { environment.focusConsole() }
            if case .presented = outcome { displayInventoryChanged() }
            notices?.finishPointerDisplayRequest(outcome, replacing: priorID)
            settled(outcome)
        }
    }

    /// The scene going away is the common edge for Return, manual close and unplug.
    func displayDidDisappear() {
        guard display.isWindowOpen else { return }
        display.setWindowOpen(false)
        displayInventoryChanged()
    }

    private func displayInventoryChanged() {
        workspace.noteConsoleMutation()
        // ConsoleView normally publishes the revision. A supporting window
        // can outlive that view, including when the monitor is unplugged.
        if environment.windowScreenID(.console) == nil { publishWithoutConsole?() }
    }

    /// `reopen` false leaves a window already on the destination where it is
    /// in the window order instead of bringing it forward again.
    func transfer(_ content: SupportingDisplayContent, screenID requested: String?,
                  reopen: Bool = true) async -> Outcome {
        let outcome = await performTransfer(content, screenID: requested, reopen: reopen)
        environment.record("[display transfer] code=\(outcome.code) automatic=\(!reopen) screens=\(environment.screens().count)\n")
        return outcome
    }

    private func performTransfer(_ content: SupportingDisplayContent, screenID requested: String?,
                                 reopen: Bool) async -> Outcome {
        // Steps 1-3 change nothing, so a refused or repeated request leaves a
        // transfer that is still confirming alone.
        // 1. Content: a live result that may leave this window.
        if case .result(let id) = content {
            guard let result = workspace.results.first(where: { $0.id == id }) else {
                return .rejected(code: "result_unavailable",
                                 reason: "That result is no longer open, so nothing was moved.")
            }
            guard !result.payload.isProtectedLocal else {
                return .rejected(code: "protected_result",
                                 reason: "That result stays in the main window on this Mac.")
            }
        }
        let title = Self.title(for: content, in: workspace)

        // 2. Destination: a connected screen the console is not on.
        let screens = environment.screens()
        // Mirrored displays share one placement ID and count once.
        guard Set(screens.map(\.id)).count > 1 else {
            return .rejected(code: "single_screen",
                             reason: "Only one display is connected, so there is no other screen to use.")
        }
        let consoleID = environment.consoleScreenID()
        let destination: PlacementScreen
        if let requested = requested?.trimmingCharacters(in: .whitespacesAndNewlines), !requested.isEmpty {
            guard let screen = screens.first(where: { $0.id == requested }) else {
                return .rejected(code: "screen_unavailable",
                                 reason: "That display isn't connected, so nothing was moved.")
            }
            guard screen.id != consoleID else {
                return .rejected(code: "console_screen",
                                 reason: "That is the screen the console is on; choose the other display.")
            }
            destination = screen
        } else {
            let candidates = screens.filter { $0.id != consoleID }
            let preferred = [environment.windowScreenID(.display), environment.preferredSupportingScreenID()]
                .compactMap { $0 }
            guard let chosen = preferred.lazy.compactMap({ id in candidates.first { $0.id == id } }).first
                    ?? candidates.first else {
                return .rejected(code: "single_screen",
                                 reason: "There is no screen other than the console's to use.")
            }
            destination = chosen
        }
        let screenName = Self.name(of: destination)

        // 3. Reuse: already presented there.
        if isPresented(content), environment.windowScreenID(.display) == destination.id {
            return .alreadyShowing(title: title, screen: screenName)
        }

        // 4. Accept and apply. An accepted transfer takes over any transfer
        // still confirming, and with it the state that chain started from.
        // (A pending chain's prior selection may be nil; it still wins.)
        let priorSelection: SupportingDisplayContent?
        let windowWasOpen: Bool
        if let chain = pending {
            priorSelection = chain.priorSelection
            windowWasOpen = chain.windowWasOpen
        } else {
            priorSelection = workspace.supportingContent
            windowWasOpen = display.isWindowOpen
        }
        guard workspace.sendToDisplay(content) else {
            return .rejected(code: "result_unavailable",
                             reason: "That content can't be shown on the other display.")
        }
        generation += 1
        let mine = generation
        pending = Pending(priorSelection: priorSelection, windowWasOpen: windowWasOpen)
        environment.assignDisplay(destination.id)
        if reopen || !display.isWindowOpen || environment.windowScreenID(.display) != destination.id {
            environment.openDisplay()
        }

        // 5. Confirm.
        let deadline = environment.now() + environment.confirmTimeout
        while true {
            guard mine == generation else {
                // The newer transfer owns the window and the cleanup now.
                return .failed(code: "superseded",
                               reason: "A newer display request replaced this one.")
            }
            if let selected = workspace.supportingContent, selected != content {
                // Something else was put on the display meanwhile. It owns the
                // window now, so this transfer must not close it.
                pending = nil
                return .failed(code: "superseded",
                               reason: "A newer display request replaced this one.")
            }
            if !environment.screens().contains(where: { $0.id == destination.id }) {
                undo(content)
                return .failed(code: "screen_disconnected",
                               reason: "\(Outcome.sentence(screenName)) disconnected before \(title) appeared on it, so it is back in the main window.")
            }
            if isPresented(content), environment.windowScreenID(.display) == destination.id {
                pending = nil
                return .presented(title: title, screen: screenName)
            }
            if environment.now() >= deadline {
                undo(content)
                return .failed(code: "not_confirmed",
                               reason: "The other display didn't confirm it is showing \(title), so it is back in the main window.")
            }
            await environment.pause()
        }
    }

    // MARK: Return

    /// Bring one result back to the main window (Larry, 2026-12-23: "The
    /// weather card didn't move back to the main display when I requested
    /// it"). Voice had only `result_reopen`, which selects the result and
    /// leaves it on the display, so Mortimer reported a move that never
    /// happened. Other results stay on the display; its window closes only
    /// when nothing is left on it. Success means the display no longer shows
    /// the result and the main window has it open.
    func returnToMain(_ id: UUID) async -> Outcome {
        let outcome = await performReturn(id)
        environment.record("[display return] code=\(outcome.code) screens=\(environment.screens().count)\n")
        return outcome
    }

    private func performReturn(_ id: UUID) async -> Outcome {
        guard workspace.results.contains(where: { $0.id == id }) else {
            return .rejected(code: "result_unavailable",
                             reason: "That result is no longer open, so nothing was moved.")
        }
        let content = SupportingDisplayContent.result(id)
        let title = Self.title(for: content, in: workspace)
        let wasOnDisplay = isPresented(content) || workspace.supportingContent == content
        if workspace.supportingContent == content {
            // A transfer of this same result still confirming loses to the return.
            generation += 1
            pending = nil
            workspace.showOriginalDisplayPanels()
        }
        display.removeWorkspaceResult(id)
        if display.isWindowOpen, display.visibleStage(selection: workspace.supportingContent).isEmpty {
            environment.closeDisplay()
        }
        let deadline = environment.now() + environment.confirmTimeout
        while isPresented(content) || (display.isWindowOpen
                && display.visibleStage(selection: workspace.supportingContent).isEmpty) {
            if environment.now() >= deadline {
                return .failed(code: "not_confirmed",
                               reason: "The other display didn't confirm that it closed \(title).")
            }
            await environment.pause()
        }
        workspace.select(id)
        return wasOnDisplay ? .returned(title: title) : .alreadyInMain(title: title)
    }

    /// Where a result that is on the display is, for a voice answer about an
    /// action that only selected it. Nil when the main window shows it.
    func screenName(presenting id: UUID) -> String? {
        guard isPresented(.result(id)) else { return nil }
        let screenID = environment.windowScreenID(.display)
        return environment.screens().first { $0.id == screenID }.map(Self.name(of:)) ?? "the other display"
    }

    /// What the display window renders right now (the main surface's own
    /// locator rule), and that the window is open.
    func isPresented(_ content: SupportingDisplayContent) -> Bool {
        display.isPresented(content, selection: workspace.supportingContent)
    }

    /// A failed transfer must not leave main pointing at an absent window or
    /// an empty window open. It puts back what the chain of transfers started
    /// from: the earlier selection, and a closed window if it was closed.
    private func undo(_ content: SupportingDisplayContent) {
        guard let chain = pending else { return }
        pending = nil
        if workspace.supportingContent == content {
            let restored = chain.priorSelection.map { $0 != content && workspace.sendToDisplay($0) } ?? false
            if !restored { workspace.showOriginalDisplayPanels() }
        }
        if !chain.windowWasOpen { environment.closeDisplay() }
    }

    // MARK: Inventory (plan D6)

    /// The screens, as placement identifies them.
    func screensInventory() -> [JSONValue] {
        let consoleID = environment.consoleScreenID()
        let displayID = display.isWindowOpen ? environment.windowScreenID(.display) : nil
        return environment.screens().prefix(8).enumerated().map { index, screen -> JSONValue in
            .object([
                "id": .string(screen.id),
                "label": .string(screen.name.isEmpty ? "Display \(index + 1)" : screen.name),
                "index": .number(Double(index)),
                "primary": .bool(screen.isMain),
                "is_console": .bool(screen.id == consoleID),
                "is_supporting": .bool(screen.id == displayID),
            ])
        }
    }

    /// The most result IDs one inventory lists.
    static let maxInventoryResultIDs = 6

    /// What the supporting display shows and where it is, read from the
    /// stage the window renders (`DisplayWindowStore.visibleStage`): an app
    /// selection, transport panels, or both (Codex review of #171: a normal
    /// `surface: window` result has no selection and must still be listed).
    /// `content`/`result_id` name the first tile; `result_ids` lists every
    /// listable result. A protected result's ID is never listed.
    func supportingDisplayInventory() -> JSONValue {
        let stage = display.visibleStage(selection: workspace.supportingContent)
        func listable(_ id: UUID?) -> UUID? {
            guard let id, let result = workspace.results.first(where: { $0.id == id }),
                  !result.payload.isProtectedLocal else { return nil }
            return id
        }
        func describe(_ item: DisplayWindowStore.StageItem) -> (kind: String, ids: [UUID]) {
            switch item {
            case .selection(.result(let id)): return ("result", [listable(id)].compactMap { $0 })
            case .selection(.memoryGraph): return ("memory_graph", [])
            case .selection(.skills): return ("skills", [])
            case .selection(.workflows): return ("workflows", [])
            case .selection(.skillDetail): return ("skill_detail", [])
            case .panel(let panel):
                let kind = panel.allPayloads.contains(where: DisplayWindowStore.isMemoryGraphPayload)
                    ? "memory_graph" : "result"
                return (kind, panel.allWorkspaceIDs.compactMap(listable))
            }
        }
        let described = stage.map(describe)
        var resultIDs: [UUID] = []
        for id in described.flatMap({ $0.ids }) where !resultIDs.contains(id) { resultIDs.append(id) }
        let open = display.isWindowOpen
        return .object([
            "open": .bool(open),
            "content": described.first.map { JSONValue.string($0.kind) } ?? .null,
            "result_id": described.first?.ids.first.map { JSONValue.string($0.uuidString) } ?? .null,
            "result_ids": .array(resultIDs.prefix(Self.maxInventoryResultIDs).map { JSONValue.string($0.uuidString) }),
            "tiles": .number(Double(stage.count)),
            "screen_id": open ? (environment.windowScreenID(.display).map(JSONValue.string) ?? .null) : .null,
            "presented": .bool(open && !stage.isEmpty),
        ])
    }

    // MARK: Names

    static func name(of screen: PlacementScreen) -> String {
        screen.name.isEmpty ? "the other display" : screen.name
    }

    static func title(for content: SupportingDisplayContent, in workspace: WorkspaceStore) -> String {
        switch content {
        case .result(let id):
            let title = workspace.results.first(where: { $0.id == id })?.payload.title?
                .trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
            return title.isEmpty ? "the result" : String(title.prefix(80))
        case .memoryGraph: return "the memory graph"
        case .skills: return "Skills"
        case .workflows: return "the workflows"
        case .skillDetail: return "the skill details"
        }
    }

    /// Parse a `display_show` target: a result UUID from the inventory, or
    /// one of the named views.
    static func content(forTarget target: String) -> SupportingDisplayContent? {
        switch target {
        case "memory_graph": return .memoryGraph
        case "skills": return .skills
        case "workflows": return .workflows
        default: return UUID(uuidString: target).map(SupportingDisplayContent.result)
        }
    }
}
