import Foundation
import Observation
import JarvisKit

/// App-scope drawer state — the "same setter voice and click both call"
/// (C5). The tab strip's buttons and UICommandRouter both mutate THIS,
/// so voice and click can never diverge.
@MainActor
@Observable
final class DrawerState {
    /// The eight load-bearing tab keys (SideDrawer.tsx TAB_KEYS) —
    /// ui_control.py's TAB_ALIASES resolves server-side, so the client
    /// only ever receives one of these. "costs" added 2026-09-01
    /// (MORTIMER_OPTIMIZATION_PLAN.md Phase 0 step 9) — kept in lockstep
    /// with jarvis/bot/ui_control.py's UI_TABS in the same commit.
    static let tabKeys = ["repo", "edit", "memory", "runs", "agents", "output", "transcript", "costs", "voice"]
    static let tabLabels: [String: String] = [
        "repo": "Repo", "edit": "Edit", "memory": "Memory", "runs": "Runs",
        "agents": "Agents", "output": "Output", "transcript": "Log", "costs": "Costs",
        "voice": "Voice",
    ]

    /// Set once the WS-37 reset of the saved open state has run.
    static let openResetKey = "mortimer.drawer.openResetWS37"

    var activeTab: String = "repo" {
        didSet { persist(activeTab, forKey: "mortimer.drawer.tab") }
    }
    /// Whether the drawer is popped out as its own window (vs docked in
    /// the console). DP6's popped-state, owned here.
    var isPoppedOut = false
    /// Whether the docked drawer is visible in the console.
    var isOpen = false {
        didSet {
            persist(String(isOpen), forKey: "mortimer.drawer.open")
            if isOpen && activeTab == "output" { outputDot = false }
        }
    }
    /// D12/D13 — the docked drawer's width, drag-resizable and persisted
    /// (SideDrawer.tsx mortimer.drawer.width; same key name carried over).
    var width: Double = AppTuning.drawerDefaultWidth {
        didSet { persist(String(width), forKey: "mortimer.drawer.width") }
    }
    /// D31/WS-37 — a drawer-routed result arrived while the Output tab was
    /// not on screen (drawer closed, or open on another tab). Set by
    /// AppMessageRouter, which never opens the drawer itself; cleared the
    /// moment the Output tab is actually viewed. The topbar toggle and the Output tab's strip dot both
    /// render from this one flag.
    var outputDot = false
    /// Interface cleanup Phase 3: the run (AgentRun.id) the working line asked
    /// Inspect to show. Session-local, not persisted. Only focusRun sets it.
    private(set) var focusedRunID: Int?
    /// Bumped by focusRun so a mounted Agents tab scrolls to the current run.
    private(set) var runFocusRequest = 0
    @ObservationIgnored private var runFocusHandled = 0
    /// Monotonic request token for voice/keyboard tab-strip scrolling. The
    /// strip consumes this event without changing the selected tab.
    private(set) var tabScrollRequest = 0
    private(set) var tabScrollDirection: Int = 0

    /// Set once at app start; lets the docked drawer's own pop-out
    /// button call the same WindowPlacement.popOutDrawer() the voice
    /// command uses (C5 — one setter for click and voice).
    @ObservationIgnored var placementRef: WindowPlacement?
    /// WS-21 D1: the one route to the supporting display, for the menus.
    @ObservationIgnored var supportingDisplayRef: SupportingDisplayCoordinator?

    init() {
        // Persisted prefs (App.tsx D13): validated reads, defaults on
        // anything missing or out of range.
        let d = UserDefaults.standard
        if let tab = d.string(forKey: "mortimer.drawer.tab"), Self.tabKeys.contains(tab) {
            activeTab = tab
        }
        if d.bool(forKey: Self.openResetKey) {
            isOpen = d.string(forKey: "mortimer.drawer.open") == "true"
        } else {
            // WS-37 one-time reset: before this build a drawer-routed result
            // opened the drawer by itself and that open state was saved, so a
            // saved "true" may not be the user's choice. Start closed once;
            // from here on only the user opens it, and that choice is kept.
            d.set(true, forKey: Self.openResetKey)
            d.removeObject(forKey: "mortimer.drawer.open")
        }
        let storedWidth = d.double(forKey: "mortimer.drawer.width")
        if storedWidth >= AppTuning.drawerMinWidth {
            width = min(storedWidth, AppTuning.drawerMaxWidthCap)
        }
    }

    private func persist(_ value: String, forKey key: String) {
        UserDefaults.standard.set(value, forKey: key)
    }

    func setTab(_ key: String) {
        guard Self.tabKeys.contains(key) else { return }
        activeTab = key
        if key == "output" { outputDot = false }
    }

    /// The working line's one action: show the Agents tab on this run and
    /// make the drawer visible. Called only from a click, never from a message.
    func focusRun(_ id: Int?) {
        focusedRunID = id
        runFocusRequest &+= 1
        setTab("agents")
        if isPoppedOut { placementRef?.popOutDrawer() } else { isOpen = true }
    }

    /// One-shot: true once per focusRun call.
    func consumeRunFocusScroll() -> Bool {
        guard runFocusHandled != runFocusRequest else { return false }
        runFocusHandled = runFocusRequest
        return true
    }

    @discardableResult
    func scrollTabs(_ direction: String) -> Bool {
        let delta: Int
        switch direction.lowercased() {
        case "left", "back": delta = -1
        case "right", "forward": delta = 1
        default: return false
        }
        tabScrollDirection = delta
        tabScrollRequest &+= 1
        return true
    }

    /// SideDrawer.tsx clampDrawerWidth — [300, min(720, 60% of the
    /// window)], evaluated at drag time.
    static func clampWidth(_ px: Double, windowWidth: Double) -> Double {
        let maxWidth = min(AppTuning.drawerMaxWidthCap, windowWidth * AppTuning.drawerMaxWidthFraction)
        return min(maxWidth, max(AppTuning.drawerMinWidth, px))
    }
}

/// Transient console notices (App.tsx's auto-fading chip pattern):
/// speaker-gate "voice not recognized" (F4) — brief, ambient, no
/// interaction required. Auto-clears after noticeFadeSeconds.
@MainActor
@Observable
final class ConsoleNoticeState {
    private(set) var speakerGateNotice: String?
    private var clearTask: Task<Void, Never>?
    /// 2026-09-05 — "audio output moved to AirPods, Mortimer's voice did
    /// not follow" (JarvisClient.audioOutputChange). NOT auto-fading: it
    /// carries an action (Reconnect) and stays until the user acts,
    /// dismisses it, or the session reconnects on its own.
    private(set) var audioOutputNotice: String?

    func showSpeakerGateNotice(_ text: String) {
        speakerGateNotice = text
        clearTask?.cancel()
        clearTask = Task { [weak self] in
            try? await Task.sleep(nanoseconds: UInt64(AppTuning.noticeFadeSeconds * 1_000_000_000))
            guard !Task.isCancelled else { return }
            self?.speakerGateNotice = nil
        }
    }

    func showAudioOutputNotice(_ text: String) {
        audioOutputNotice = text
    }

    func clearAudioOutputNotice() {
        audioOutputNotice = nil
    }

    /// 2026-09-05 — "Mic set to MacBook Air … " when connect() repointed the
    /// input to dodge the AirPods 24 kHz-mic slowdown (JarvisClient.
    /// audioInputChange). Informational — the fix already happened — so it
    /// AUTO-FADES like the speaker-gate chip, no action.
    private(set) var audioInputNotice: String?
    private var inputClearTask: Task<Void, Never>?
    /// Last bounded Command Console acknowledgement. Keeping the response in
    /// app state lets voice and pointer paths surface the same truthful result
    /// without treating transport receipt as completion.
    private(set) var consoleResult: ConsoleResult?
    /// Presentation toggles are app state so pointer and voice requests
    /// produce the same visible console configuration.
    var captionExpanded = true
    var statusOpen = true

    // Only a pointer failure owns a notice that a later pointer success may clear.
    @ObservationIgnored private var pointerErrorID: UUID?

    func showConsoleResult(_ result: ConsoleResult) {
        pointerErrorID = nil
        consoleResult = result
    }

    func finishPointerDisplayRequest(_ outcome: SupportingDisplayCoordinator.Outcome, replacing priorID: UUID?) {
        guard consoleResult?.requestID == priorID, outcome.code != "superseded" else { return }
        if outcome.succeeded {
            guard let priorID, pointerErrorID == priorID else { return }
            consoleResult = nil
            pointerErrorID = nil
        } else {
            let result = ConsoleResult(sessionID: UUID(), generation: UUID(), requestID: UUID(),
                                       status: outcome.status, code: outcome.code, summary: outcome.summary)
            consoleResult = result
            pointerErrorID = result.requestID
        }
    }

    func showAudioInputNotice(_ text: String) {
        audioInputNotice = text
        inputClearTask?.cancel()
        inputClearTask = Task { [weak self] in
            try? await Task.sleep(nanoseconds: UInt64(AppTuning.noticeFadeSeconds * 2 * 1_000_000_000))
            guard !Task.isCancelled else { return }
            self?.audioInputNotice = nil
        }
    }

    /// Where Mortimer runs ("Voice on this Mac · hearing and thinking in the
    /// cloud"), from the bot's voice/routes message. The bot sends it on every
    /// connect, so this is the "on connect and on change" news line under the
    /// orb; the ring itself stays. Informational, so it fades.
    private(set) var routeNotice: String?
    private var routeClearTask: Task<Void, Never>?

    func showRouteNotice(_ text: String, seconds: Double = VoiceRouteTuning.newsSeconds) {
        routeNotice = text
        routeClearTask?.cancel()
        routeClearTask = Task { [weak self] in
            try? await Task.sleep(nanoseconds: UInt64(seconds * 1_000_000_000))
            guard !Task.isCancelled else { return }
            self?.routeNotice = nil
        }
    }

    func clearRouteNotice() {
        routeClearTask?.cancel()
        routeNotice = nil
    }
}

/// Console overlay state — the floating on-stage panel showing the
/// newest drawer-routed result (the web's floating DisplayPanel).
/// `overlay_dismiss`'s owner (P15).
@MainActor
@Observable
final class ConsoleOverlayState {
    var isVisible = true
    func dismiss() { isVisible = false }
    func show() { isVisible = true }
}

/// The window-open/close actions the router needs. SwiftUI's
/// openWindow/dismissWindow are @Environment values only views can read,
/// so ConsoleView installs them here on appear; tests install spies.
@MainActor
final class WindowActions {
    var open: (String) -> Void = { _ in }
    var dismiss: (String) -> Void = { _ in }
    var openPanel: (ConsolePanel) -> Void = { _ in }
    var dismissPanel: (ConsolePanel) -> Void = { _ in }
    var dismissAllPanels: () -> Void = {}
    var openContentPanel: (ContentPanelID) -> Void = { _ in }
    var dismissContentPanel: (ContentPanelID) -> Void = { _ in }
    var dismissAllContentPanels: () -> Void = {}
}

/// APP plan §3 P15 / review F2, §5 step 5 — the second messageStream()
/// consumer. Applies the EIGHT non-MicControls UI_ACTIONS through the
/// exact same setters the target views' own buttons call. The three
/// MicControls actions (mic_mute/wake_on/wake_off) are owned by
/// JarvisClient itself (CORE N11) and are deliberately NOT handled here
/// (§7.3 testMicActionsNotDoubleHandled).
///
/// A command that changes nothing is a no-op — this router never replies
/// on the client's behalf; the bot's own ui/noop TTS is how "that changed
/// nothing" is communicated (ui_control.py:13).
@MainActor
final class UICommandRouter {
    private var task: Task<Void, Never>?

    let drawer: DrawerState
    let overlay: ConsoleOverlayState
    let windows: WindowActions
    let placement: WindowPlacement
    /// Optional (defaulted for the §7.3 tests' existing constructor
    /// calls): lets overlay_dismiss close the topmost in-console display
    /// panel, the web's exact semantics (DisplayPanel.tsx:351-358).
    let displayWindow: DisplayWindowStore?
    /// WS-15: where the weather-map actions go (the app-wide channel; tests
    /// pass their own).
    let weatherMap: WeatherMapCommands
    /// WS-21 D4: what the supporting display would show. With it, an empty
    /// `display_popout` says so instead of opening an empty window.
    let workspace: WorkspaceStore?
    /// Sends a `ui/noop` reason; the bot speaks it verbatim.
    var sendNoop: (@MainActor (String) -> Void)?

    init(drawer: DrawerState, overlay: ConsoleOverlayState, windows: WindowActions,
         placement: WindowPlacement, displayWindow: DisplayWindowStore? = nil,
         weatherMap: WeatherMapCommands = .shared, workspace: WorkspaceStore? = nil) {
        self.weatherMap = weatherMap
        self.workspace = workspace
        self.drawer = drawer
        self.overlay = overlay
        self.windows = windows
        self.placement = placement
        self.displayWindow = displayWindow
    }

    func start(client: JarvisClient) {
        guard task == nil else { return }
        if sendNoop == nil {
            sendNoop = { [weak client] reason in
                guard let message = ClientMessage.noop(reason) else { return }
                client?.send(message)
            }
        }
        task = Task {
            for await message in client.messageStream() {
                if case .ui(let command) = message {
                    handle(command)
                }
            }
        }
    }

    func stop() {
        task?.cancel()
        task = nil
    }

    /// True when the supporting display would render nothing.
    private var displayIsEmpty: Bool {
        guard let displayWindow, let workspace else { return false }
        let selection = workspace.supportingContent
        return displayWindow.stagePanels(selection: selection).isEmpty
            && displayWindow.supplementalContent(selection) == nil
            && !displayWindow.panels.contains(where: \.pinned)
    }

    /// P15's dispatch table, verbatim. Internal (not private) so §7.3
    /// can drive it directly without a live stream.
    func handle(_ command: UICommand) {
        switch command.action {
        case "drawer_tab":
            if let tab = command.tab { drawer.setTab(tab) }
        case "drawer_open":
            if let tab = command.tab { drawer.setTab(tab) }
            if drawer.isPoppedOut {
                // already its own window — nothing to open
            } else if !drawer.isOpen {
                drawer.isOpen = true
            }
        case "drawer_close":
            if drawer.isPoppedOut {
                windows.dismiss("drawer")
                drawer.isPoppedOut = false
            } else {
                drawer.isOpen = false
            }
        case "drawer_popout":
            placement.popOutDrawer()
        case "drawer_popin":
            windows.dismiss("drawer")
            drawer.isPoppedOut = false
            drawer.isOpen = true
        case "display_popout":
            // WS-21 D4 (Larry, 10-03: an empty display while Mortimer said
            // the radar was there): this opens the supporting display as it
            // is. Content goes there through `display_show`, which confirms.
            // With nothing to show, say so rather than open an empty window.
            if displayIsEmpty {
                sendNoop?("Nothing is on the other display yet. Ask me to show a specific result there.")
            } else {
                placement.openDisplay()
            }
        case "display_close":
            windows.dismiss("display")
        case let action where WeatherMapCommands.actions.contains(action):
            // WS-15: the weather card's map (zoom, reset, radar loop, style).
            weatherMap.send(action, miles: command.miles, place: command.place)
        case "overlay_dismiss":
            overlay.dismiss()
            // The web's semantics: dismiss closes the most recent
            // in-page panel when the display window isn't showing them
            // (DisplayPanel.tsx:351-358).
            if let displayWindow, !displayWindow.isWindowOpen,
               let top = displayWindow.panels.last {
                displayWindow.close(id: top.id)
            }
        default:
            // mic_mute/wake_on/wake_off are JarvisClient's (CORE N11) —
            // never double-handled here. Unknown actions are ignored.
            break
        }
    }
}
