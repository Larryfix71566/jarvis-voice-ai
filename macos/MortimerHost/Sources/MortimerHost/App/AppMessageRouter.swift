import Foundation
import Combine
import JarvisKit

/// APP plan §3 P8/P14, §5 step 5 — the ONE messageStream() consumer that
/// feeds the stores (the native form of the web's single-listener rule,
/// agentRuns.ts D10). Started at app scope, before any tab view exists,
/// so no message is missed while a tab is unmounted (§11 item 6).
///
/// Dispatch: agent*/capability → AgentRunStore; display → split by
/// payload.surface (window → DisplayWindowStore, drawer → the Output
/// tab's DisplayResultStore — the decoder already defaults nil/unknown
/// to .drawer, CORE N7); voice*/speakerGate stay with their owners
/// (JarvisClient publishes voices/currentVoice itself); ui belongs to
/// UICommandRouter and MicControls' owner (JarvisClient), never here.
@MainActor
final class AppMessageRouter {
    private var task: Task<Void, Never>?
    private var transcriptSink: AnyCancellable?
    private let runClock = ArrivalRunClock()
    private let currentRequests = CurrentRequestArrivals()
    private var stateSink: AnyCancellable?
    private var audioOutputSink: AnyCancellable?
    private var audioInputSink: AnyCancellable?
    private var lastState: JarvisClient.ConnectionState = .offline
    // Phase 2 D4 (D-L6): answers the bot's location/request for this session.
    private let locator = DeviceLocator()
    // 2026-11-19: posts the device's fix to the sidecar on connect and every
    // 30 minutes, so the weather chip names the device's city.
    private var connectLocation: ConnectLocationReporter?

    func start(
        client: JarvisClient,
        agentRuns: AgentRunStore,
        displayResults: DisplayResultStore,
        displayWindow: DisplayWindowStore,
        workspace: WorkspaceStore? = nil,
        conversation: ConversationStore? = nil,
        drawer: DrawerState? = nil,
        attachments: AttachmentStore? = nil,
        notices: ConsoleNoticeState? = nil,
        consoleCoordinator: ConsoleActionCoordinator? = nil
    ) {
        guard task == nil else { return }
        let connectLocation = ConnectLocationReporter(
            fix: { [locator = self.locator] in await locator.connectFix() },
            report: { lat, lon, label in
                _ = try? await client.admin.reportDeviceLocation(lat: lat, lon: lon, label: label)
            })
        self.connectLocation = connectLocation
        locator.onAuthorizationAllowed = { [weak connectLocation] in _ = connectLocation?.refreshNow() }
        // ConversationStore mirrors JarvisClient.transcript (P8/P16) —
        // now live: JarvisClient aggregates the bot's own RTVI
        // user-transcription / bot-llm-text frames (2026-08-30).
        // C5: the transcript has exactly one live surface. Retired stored
        // preferences cannot recreate result cards or second-screen captions.
        transcriptSink = client.$transcript.sink { entries in
            conversation?.set(entries)
        }
        // E3 sound hooks on connection transitions: boot on
        // connecting → live (OrbField.tsx:95), fail on an error state
        // (App.tsx:209 — the error banner has a voice too).
        stateSink = client.$state.sink { [weak self, weak client] next in
            Task { @MainActor in
                guard let self else { return }
                let prev = self.lastState
                self.lastState = next
                if case .connecting = prev, case .connected = next { Sounds.play(.boot) }
                if case .failed = next { Sounds.play(.fail) }
                if next == .offline || next == .connecting { self.currentRequests.reset() }
                if next == .offline { self.connectLocation?.stop() }
                if case .failed = next { self.connectLocation?.stop() }
                if case .failed = next { self.currentRequests.reset() }
                // A reconnect (ours or the user's) makes the audio-output
                // notice moot — playout re-opens on the current device.
                if case .connecting = next { notices?.clearAudioOutputNotice() }
                // The route line belongs to one session; the next connect
                // brings its own. The bot's message can arrive while the
                // line still says "Connecting", so the few seconds of news
                // start again once the session is live.
                if next != .connected {
                    notices?.clearRouteNotice()
                } else if prev != .connected, let summary = client?.voiceRoutes?.summary, !summary.isEmpty {
                    notices?.showRouteNotice(summary)
                }
            }
        }
        #if os(macOS)
        // 2026-09-05 — default output device changed under a live session
        // (AirPods). JarvisClient only publishes; the line with the
        // Reconnect action is OrbStatusLine's (AdaptiveStageView).
        audioOutputSink = client.$audioOutputChange.sink { change in
            Task { @MainActor in
                guard let change else { return }
                Sounds.play(.tick)
                notices?.showAudioOutputNotice(change.noticeText)
            }
        }
        // 2026-09-05 — connect() repointed the default input to a
        // rate-matching mic (AirPods 24 kHz-mic fix). Informational chip.
        audioInputSink = client.$audioInputChange.sink { change in
            Task { @MainActor in
                guard let change else { return }
                notices?.showAudioInputNotice(change.noticeText)
            }
        }
        #endif
        // Register the stream synchronously before returning from start().
        // Creating it inside Task leaves a scheduling gap where an immediate
        // transport event can be delivered before any continuation exists.
        let messageStream = client.messageStream()
        let locator = self.locator
        let runClock = self.runClock
        let currentRequests = self.currentRequests
        // Larry, 2026-12-22: an answer opens on the external monitor when one
        // is available. Nil (no monitor, or a protected result) keeps the
        // main-window route. If the display does not confirm, the same answer
        // opens in the main window instead, while it is still the current one.
        // Every answer to the current request opens there, the newest in
        // front; "first answer wins" only protects the conversation, which
        // the other monitor does not cover.
        let externalScreen: @MainActor (UUID?, String?, DisplayPayload) -> PlacementScreen? = { origin, tool, payload in
            guard !payload.isProtectedLocal, currentRequests.isCurrent(origin, tool: tool) else { return nil }
            return consoleCoordinator?.supportingDisplay?.defaultResultScreen()
        }
        let openExternally: @MainActor (SupportingDisplayContent, UUID, PlacementScreen, UUID?, String?) -> Void = {
            content, ownerID, screen, origin, tool in
            consoleCoordinator?.supportingDisplay?.present(content, on: screen) { outcome in
                if outcome.succeeded {
                    workspace?.noteShownOnDisplay(ownerID)
                    currentRequests.didPresent(origin, resultID: ownerID)
                } else if outcome.code != "superseded", let workspace,
                          currentRequests.canPresent(origin, tool: tool) {
                    if case .memoryGraph = content {
                        workspace.openMemoryGraph()
                    } else {
                        Self.presentRequestedMainFallback(ownerID, in: workspace, display: displayWindow)
                    }
                    currentRequests.didPresent(origin, resultID: ownerID)
                }
                consoleCoordinator?.publishInventory()
            }
        }
        task = Task {
            for await message in messageStream {
                switch message {
                case .agentWorking, .agentDone, .agentTool, .agentActivity, .capability:
                    // E3: delegation tick / outcome tones (OrbField.tsx:125-127).
                    if case .agentWorking(let working) = message {
                        Sounds.play(.tick)
                        runClock.recordStart(working.runId, at: Date())
                    }
                    if case .agentDone(let done) = message { Sounds.play(done.ok ? .done : .fail) }
                    agentRuns.apply(message)
                case .voiceCatalog:
                    // The bot sends voice/catalog on every connect, so the
                    // channel is open: announce that this client can answer
                    // location requests (the bot never asks otherwise).
                    locator.start()
                    client.send(.locationHello(LocationHello(authorization: locator.authorization)))
                    // The chip's fix, once per connect and then on a timer
                    // (ConnectLocationReporter); nothing when not allowed.
                    connectLocation.start()
                case .locationRequest(let request):
                    locator.answer(request) { result in
                        client.send(.locationResult(result))
                        guard result.ok, let lat = result.lat, let lon = result.lon else { return }
                        Task { _ = try? await client.admin.reportDeviceLocation(
                            lat: lat, lon: lon, label: result.label ?? "") }
                    }
                case .consoleResult(let result):
                    if consoleCoordinator?.acceptRoadmapReply(result) == true { break }
                    // Acknowledgement is retained for the shared console
                    // surface. It is deliberately not converted to an
                    // optimistic UI mutation; the coordinator applies state
                    // only after validating the same request locally.
                    notices?.showConsoleResult(result)
                case .consoleHello(let hello):
                    if client.consoleSessionID != hello.sessionID || client.consoleGeneration != hello.generation {
                        currentRequests.reset()
                    }
                    // Capability negotiation is explicit. The client echoes
                    // only the bounded operations it understands and never
                    // treats a server advertisement as user authority.
                    client.send(.consoleReady(sessionID: hello.sessionID,
                                               generation: hello.generation,
                                               actions: hello.actions,
                                               inputTypes: hello.inputTypes))
                    client.setConsoleIdentity(sessionID: hello.sessionID, generation: hello.generation,
                                               inputProfile: hello.inputProfile)
                    consoleCoordinator?.publishInventory()
                case .consoleRequest(let request):
                    // A voice-issued console_action arrives as the same
                    // versioned request used by pointer controls. Execute it
                    // through the app-scoped coordinator and acknowledge the
                    // actual local outcome; no view has a second dispatcher.
                    guard client.consoleSessionID == request.sessionID,
                          client.consoleGeneration == request.generation else {
                        let stale = ConsoleResult(
                            sessionID: request.sessionID, generation: request.generation,
                            requestID: request.requestID, status: "error",
                            code: "stale_session",
                            summary: "This console session is no longer current.")
                        notices?.showConsoleResult(stale)
                        client.send(.consoleResult(stale))
                        break
                    }
                    guard let consoleCoordinator else { break }
                    if request.action == .roadmapControl && request.args["operation"] == .string("refresh") {
                        Task { @MainActor in
                            let outcome = await consoleCoordinator.refreshRoadmap(request)
                            let ok = outcome == .applied
                            client.send(.consoleResult(ConsoleResult(sessionID: request.sessionID,
                                generation: request.generation, requestID: request.requestID,
                                status: ok ? "ok" : "error", code: ok ? "applied" : "not_confirmed",
                                summary: ok ? "Roadmap refreshed from the local repository; filters and placement preserved." : "Roadmap refresh was not confirmed; previous snapshot retained.")))
                        }
                        break
                    }
                    if request.action == .weatherReuse {
                        let runID = request.args["run_id"]?.stringValue
                        let now = Date()
                        let origin = request.args["origin_request_id"]?.stringValue.flatMap(UUID.init(uuidString:))
                        let answers = currentRequests.canPresent(origin, tool: request.args["tool"]?.stringValue)
                        let external = request.target.flatMap(UUID.init(uuidString:))
                            .flatMap { id in workspace?.results.first { $0.id == id } }
                            .flatMap { externalScreen(origin, request.args["tool"]?.stringValue, $0.payload) }
                        let answersOnMain = external == nil && (request.target.flatMap(UUID.init(uuidString:)).map {
                            Self.canSelectMainAnswer(answers, ownerID: $0, in: workspace, display: displayWindow)
                        } ?? false)
                        if let result = consoleCoordinator.executeWeatherReuse(request, now: now,
                            answersCurrentRequest: answersOnMain) {
                            if answers || external != nil, result.status == "ok", result.code == "cache_hit",
                               let id = request.target.flatMap(UUID.init(uuidString:)), let workspace,
                               let retained = workspace.results.first(where: { $0.id == id }),
                               let fetchedAt = result.data?["ts"]?.doubleValue {
                                if let external {
                                    openExternally(.result(id), id, external, origin,
                                                   request.args["tool"]?.stringValue)
                                } else {
                                    Self.presentRequestedMainFallback(id, in: workspace, display: displayWindow)
                                }
                                let presentation = Self.arrivalPresentation(of: .result(id), ownerID: id,
                                    in: workspace, display: displayWindow)
                                if presentation.main || presentation.supporting {
                                    currentRequests.didPresent(origin, resultID: id)
                                }
                                if presentation.main {
                                    conversation?.recordCachedResult(retained, fetchedAt: fetchedAt,
                                        requestID: origin ?? request.requestID, runID: runID, now: now)
                                }
                            }
                            client.send(.consoleResult(result))
                            consoleCoordinator.publishInventory()
                        }
                        break
                    }
                    if ConsoleActionCoordinator.isDisplayTransfer(request.action) {
                        // WS-21 D3: a display transfer is acknowledged only
                        // once the supporting display confirms it is showing
                        // the content on the intended screen, or with the
                        // reason it is not. It runs in its own task so other
                        // messages are not held while it waits.
                        Task { @MainActor in
                            let transfer = await consoleCoordinator.executeTransfer(request)
                            let result = ConsoleResult(sessionID: request.sessionID,
                                                       generation: request.generation,
                                                       requestID: request.requestID,
                                                       status: transfer.status, code: transfer.code,
                                                       summary: transfer.summary)
                            notices?.showConsoleResult(result)
                            client.send(.consoleResult(result))
                            consoleCoordinator.publishInventory()
                        }
                        break
                    }
                    let outcome = consoleCoordinator.execute(request)
                    let status: String
                    let code: String
                    let summary: String
                    var choices: [ConsoleChoice]?
                    switch outcome {
                    case .applied:
                        status = "ok"; code = "applied"
                        if request.action == .roadmapControl, let id = request.target.flatMap(UUID.init(uuidString:)),
                           let item = workspace?.results.first(where: { $0.id == id }), let snapshot = item.payload.roadmap {
                            let view = item.roadmapFilter.project(snapshot, timezone: item.payload.roadmapTimezone)
                            summary = "Roadmap: \(view.cards.count) of \(view.total) workstreams. " + (item.roadmapFilter.chips.isEmpty ? "All filters cleared." : item.roadmapFilter.chips.map(\.1).joined(separator: "; "))
                        } else if [.resultSelect, .resultReopen].contains(request.action),
                                  let id = workspace?.activeID, let supporting = consoleCoordinator.supportingDisplay,
                                  let screen = supporting.screenName(presenting: id) {
                            // Larry, 2026-12-23: "applied" let Mortimer say a
                            // result was back while it was still over there.
                            summary = "Selected, but it is still on \(screen), not in the main window. Use display_return with its id to bring it back."
                        } else { summary = "Console action applied." }
                    case .previewReady(let previewID):
                        status = "ok"; code = "skill_draft_preview"
                        summary = "Skill draft preview ready. Use preview ID \(previewID) to start sandbox drafting."
                    case .draftStarted:
                        status = "ok"; code = "skill_draft_started"
                        summary = "Sandbox skill drafting has started. The Skills workspace is opening to show progress and the exact diff for review."
                    case .stepDetailsOpened:
                        status = "ok"; code = "skill_step_details_opened"
                        summary = "Opened that skill's selected step details in the Process view."
                    case .examplePreviewOpened:
                        status = "ok"; code = "skill_example_preview_opened"
                        summary = "Opened the selected synthetic matcher example in the Skills workspace."
                    case .noop: status = "noop"; code = "no_change"; summary = "That console action changed nothing."
                    case .pendingUser: status = "pending_user"; code = "user_action_required"; summary = "The requested system action is waiting for your choice."
                    case .unsupported: status = "unsupported"; code = "unsupported"; summary = "That console action is unavailable here."
                    case .capacity: status = "error"; code = "panel_limit"; summary = "Return a panel before opening another."
                    case .invalid: status = "error"; code = "invalid_target"; summary = request.action == .roadmapControl ? "Roadmap request refused: unknown filter/workstream, protected source or unavailable result. Current view unchanged." : "That console target is no longer available."
                    case .stale: status = "error"; code = "stale_selection"; summary = "The console changed; please choose the item again."
                    case .needsChoice(let offered):
                        // CC7a.3: ambiguous number or subject; nothing changed.
                        status = "needs_choice"; code = "ambiguous_result"; choices = offered
                        summary = "More than one result matches. Ask which one, by number."
                    case .noMatch:
                        status = "error"; code = "no_matching_result"
                        summary = "No result in Recents matches that number or subject."
                    }
                    // WS-21 D6: the requested inventory carries the same data
                    // as the published one.
                    let isInventory = request.action == .inventory && outcome == .applied
                    let result = ConsoleResult(sessionID: request.sessionID,
                                                generation: request.generation,
                                                requestID: request.requestID,
                                                status: status, code: isInventory ? "inventory" : code,
                                                summary: isInventory ? "Console inventory ready." : summary,
                                                choices: choices,
                                                data: isInventory ? consoleCoordinator.inventoryJSON() : nil)
                    notices?.showConsoleResult(result)
                    client.send(.consoleResult(result))
                    consoleCoordinator.publishInventory()
                case .inputStatus(let status):
                    // The staged tray is ephemeral. Clear it only after a
                    // terminal analysis/cancel response; intermediate
                    // manifest/chunk acknowledgements leave retryable UI in
                    // place, and failures remain visible to the user.
                    if status.code == "analysis_complete" || status.status == "cancelled" {
                        attachments?.clear()
                    } else if status.status == "error" {
                        attachments?.stageError(status.summary)
                    }
                case .inputOffer(let offer):
                    // Voice analysis offers are data-only until the user
                    // approves them in the tray. Reject stale offers before
                    // exposing the provider/question to the UI.
                    guard client.consoleSessionID == offer.sessionID,
                          client.consoleGeneration == offer.generation else { break }
                    attachments?.presentOffer(offer)
                case .inputConsent(let consent):
                    guard client.consoleSessionID == consent.sessionID,
                          client.consoleGeneration == consent.generation else { break }
                    attachments?.presentConsent(consent)
                case .display(let payload):
                    // C5: revisions update the retained owner without re-running
                    // first-arrival routing, focus, transfer or transcript work.
                    if let update = workspace?.applyAnswerRevision(payload) {
                        if update.applied {
                            displayResults.updateExistingAnswer(payload)
                            displayWindow.updateExistingAnswer(payload)
                            consoleCoordinator?.publishInventory()
                        }
                        break
                    }

                    let existingID = workspace?.reuseExistingIdentity(for: payload)
                    if payload.roadmap != nil, let existingID {
                        // Refresh the existing owner. Only a proven current
                        // request may present it through its actual renderer.
                        let applied = workspace?.refreshRoadmap(existingID, payload: payload) == true
                        if !applied { workspace?.setRoadmapRefreshStatus(existingID, "Refresh failed; previous snapshot is stale.") }
                        let external = applied
                            ? externalScreen(payload.originRequestID, payload.tool, payload) : nil
                        if applied, let workspace, external != nil
                            || currentRequests.canPresent(payload.originRequestID, tool: payload.tool) {
                            if let external {
                                openExternally(.result(existingID), existingID, external,
                                               payload.originRequestID, payload.tool)
                            } else {
                                Self.presentRequestedMainFallback(existingID, in: workspace, display: displayWindow)
                            }
                            let presentation = Self.arrivalPresentation(of: .result(existingID), ownerID: existingID,
                                in: workspace, display: displayWindow)
                            if presentation.main || presentation.supporting {
                                currentRequests.didPresent(payload.originRequestID, resultID: existingID)
                            }
                        }
                        consoleCoordinator?.publishInventory()
                        break
                    }
                    let previous = existingID.flatMap { id in workspace?.results.first { $0.id == id } }
                    let result = WorkspaceResult(payload: payload,
                        id: existingID ?? UUID())
                    // Record only an applied same-key update, after its
                    // existing main/drawer/display ownership route settles.
                    // First arrivals and rejected transfers add no update line.
                    defer {
                        if let previous,
                           let retained = workspace?.results.first(where: { $0.id == previous.id }),
                           retained.payload == payload {
                            conversation?.recordUpdatedResult(retained, previousFetchedAt: previous.payload.ts)
                        }
                    }
                    // CC7a.2b (Larry 10-03; Codex review of #169): only a
                    // result that answers what Larry just asked may open on
                    // the conversation. See ArrivalIntent.
                    let external = externalScreen(payload.originRequestID, payload.tool, payload)
                    let answers = external != nil
                        || currentRequests.canPresent(payload.originRequestID, tool: payload.tool)
                    let answersOnMain = external == nil && Self.canSelectMainAnswer(answers, ownerID: result.id,
                        in: workspace, display: displayWindow)
                    var presentedOwnerID = result.id
                    var presentedContent: SupportingDisplayContent = .result(result.id)
                    defer {
                        if let workspace {
                            let presentation = Self.arrivalPresentation(of: presentedContent, ownerID: presentedOwnerID,
                                in: workspace, display: displayWindow)
                            if answers && (presentation.main || presentation.supporting) {
                                currentRequests.didPresent(payload.originRequestID, resultID: presentedOwnerID)
                            }
                        }
                    }
                    // Window-routed content has one renderer at a time. Keep
                    // the workspace as the fallback when no supporting
                    // display is open; while the display is live its view
                    // yields through the locator in WorkspaceView.
                    // WS-15 PR 2 (Larry, 2026-09-29: "they should be on one
                    // window"): a weather card is one card and never a
                    // transport panel. With no external monitor it comes to
                    // the front of the main window; with one it opens there
                    // whole (Larry, 2026-12-22).
                    if Self.showsInMainWindowOnly(payload) {
                        workspace?.receive(result, answersCurrentRequest: answersOnMain)
                        // Only the attested current answer may use the main
                        // fallback. Quiet upserts and cached owners follow the
                        // same actual-renderer rule; other arrivals stay cards.
                        if let external {
                            openExternally(.result(result.id), result.id, external,
                                           payload.originRequestID, payload.tool)
                        } else if answers, let workspace {
                            Self.presentRequestedMainFallback(result.id, in: workspace, display: displayWindow)
                        }
                        consoleCoordinator?.publishInventory()
                        break
                    }
                    switch payload.surface {
                    case .window:
                        // Protected local answers remain available in the
                        // main workspace, but must never enter the supporting
                        // display store. This check must precede both
                        // DisplayWindowStore.apply and any display handoff.
                        if payload.isProtectedLocal {
                            workspace?.receive(result, answersCurrentRequest: answersOnMain)
                            if answers, let workspace {
                                Self.presentRequestedMainFallback(result.id, in: workspace, display: displayWindow)
                            }
                            consoleCoordinator?.publishInventory()
                            break
                        }
                        // A late/unknown result remains a card. It must not
                        // select a panel on an already-open supporting display.
                        guard answers else {
                            workspace?.receive(result, answersCurrentRequest: false)
                            break
                        }
                        // An exact repeat is already represented by the same
                        // external renderer and workspace row. Reusing that
                        // owner prevents repeated graph/display requests from
                        // growing a second history while still allowing a
                        // distinct file in one Developer run to append a new
                        // section and workspace row.
                        let existingID = displayWindow.presentedWorkspaceID(for: payload)
                            .flatMap { id in workspace?.containsResult(id) == true ? id : nil }
                        let workspaceID = existingID ?? result.id
                        presentedOwnerID = workspaceID
                        presentedContent = .result(workspaceID)
                        // While the supporting display is open it renders
                        // this result, and the main stage would show only a
                        // placeholder, so the conversation stays (Codex
                        // review of #169); the card is in the thread.
                        if existingID == nil {
                            workspace?.receive(result,
                                answersCurrentRequest: answersOnMain && !displayWindow.isWindowOpen)
                        }
                        guard let panelID = displayWindow.apply(payload, workspaceID: workspaceID) else {
                            // The display store can reject protected content at
                            // its own sink boundary. Keep the result in the
                            // local workspace only.
                            break
                        }
                        // An exact repeated payload or appended Developer
                        // section may be rendered by an existing workspace
                        // identity rather than the provisional arrival UUID.
                        presentedOwnerID = displayWindow.presentedWorkspaceID(for: payload) ?? workspaceID
                        presentedContent = .result(presentedOwnerID)
                        if let workspace {
                            if Self.isMemoryGraphPayload(payload) {
                                presentedContent = .memoryGraph
                                // The other monitor shows it; the main
                                // window keeps the conversation.
                                if external == nil { workspace.openMemoryGraph() }
                                _ = workspace.sendToDisplay(.memoryGraph)
                            } else if let ownerID = displayWindow.workspaceID(for: panelID) {
                                _ = workspace.sendToDisplay(.result(ownerID))
                            } else {
                                _ = workspace.sendToDisplay(.result(result.id))
                            }
                            // The panel is queued; the window may still have to
                            // open. An open one there is already rendering it.
                            if let external {
                                openExternally(presentedContent, presentedOwnerID, external,
                                               payload.originRequestID, payload.tool)
                            } else if !Self.isMemoryGraphPayload(payload) && !displayWindow.isWindowOpen {
                                Self.presentRequestedMainFallback(presentedOwnerID, in: workspace, display: displayWindow)
                            }
                        }
                    case .drawer:
                        workspace?.receive(result, answersCurrentRequest: answersOnMain)
                        if let external {
                            openExternally(.result(result.id), result.id, external,
                                           payload.originRequestID, payload.tool)
                        } else if answers, let workspace {
                            Self.presentRequestedMainFallback(result.id, in: workspace, display: displayWindow)
                        }
                        displayResults.apply(payload, workspaceID: result.id)
                        // WS-37 (Larry, 2026-11-19: "light a dot"): a
                        // result never opens the drawer. Unless the Output
                        // tab is already on screen, it lights the dot on
                        // Inspect and on the Output tab instead. This
                        // replaces D31's auto-open (App.tsx:247-254).
                        if let drawer, Self.drawerResultNeedsDot(drawer) {
                            drawer.outputDot = true
                        }
                    }
                    consoleCoordinator?.publishInventory()
                case .voiceRoutes(let routes):
                    // JarvisClient keeps the routes for the orb's ring. The
                    // words are news: the bot sends this on every connect.
                    if let summary = routes.summary, !summary.isEmpty {
                        notices?.showRouteNotice(summary)
                    }
                case .speakerGate(let gate):
                    // F4 — a near-threshold drop (plausibly Larry, not the
                    // TV) surfaces a brief auto-fading chip; TV drops
                    // (near_threshold false) render NOTHING (App.tsx:227-236).
                    if gate.nearThreshold == true {
                        notices?.showSpeakerGateNotice("Voice not recognized — try again")
                    }
                case .unknown(let type, let raw):
                    switch type {
                    // These generic observer signals can be duplicated after
                    // final text. Exact host turn cancellation is authoritative.
                    case "user-started-speaking", "bot-interrupted": break
                    case "user-transcription": currentRequests.transcription(raw)
                    case "console/turn":
                        currentRequests.receiveTurn(raw, sessionID: client.consoleSessionID,
                                                    generation: client.consoleGeneration)
                    default: break
                    }
                default:
                    break
                }
            }
        }
    }

    /// Match the actual WorkspaceView locator for every arrival exit.
    /// A queued supporting pointer is not a renderer while its window is shut.
    private static func arrivalPresentation(of content: SupportingDisplayContent, ownerID: UUID,
                                            in workspace: WorkspaceStore, display: DisplayWindowStore)
        -> (main: Bool, supporting: Bool) {
        let supporting = display.isPresented(content, selection: workspace.supportingContent)
        if case .memoryGraph = content {
            return (workspace.showsMemoryGraph && !supporting, supporting)
        }
        let main = workspace.activeID == ownerID && !workspace.showsConversation
            && !workspace.showsAtlas && !workspace.showsSkills && !workspace.showsWorkflows
            && !workspace.showsMemoryGraph && !supporting
        return (main, supporting)
    }

    /// Protect every actually visible panel before the store can select.
    /// The supporting selection can name B while A is also in the stage.
    /// Keep the original request eligibility for later winner accounting.
    private static func canSelectMainAnswer(_ answers: Bool, ownerID: UUID,
                                            in workspace: WorkspaceStore?, display: DisplayWindowStore) -> Bool {
        guard answers, let workspace else { return false }
        return !arrivalPresentation(of: .result(ownerID), ownerID: ownerID,
            in: workspace, display: display).supporting
    }

    /// The caller must already attest the current request and retain its
    /// accepted payload. Keep independent navigation and any real supporting
    /// renderer; otherwise show the stable owner once on the main fallback.
    private static func presentRequestedMainFallback(_ id: UUID, in workspace: WorkspaceStore,
                                                      display: DisplayWindowStore) {
        guard workspace.containsResult(id), !workspace.showsAtlas && !workspace.showsSkills
                && !workspace.showsWorkflows && !workspace.showsMemoryGraph else { return }
        let presentation = arrivalPresentation(of: .result(id), ownerID: id, in: workspace, display: display)
        // A validated current update of the already-selected owner is read.
        // Reselecting that same ID clears its own notice without moving main
        // or changing the supporting owner; other readers remain untouched.
        let alreadySelected = workspace.activeID == id && !workspace.showsConversation
        if alreadySelected || (!presentation.main && !presentation.supporting) { workspace.select(id) }
    }

    /// WS-37: a drawer-routed result lights the Inspect/Output dot unless
    /// the Output tab is already visible, docked or popped out. It never
    /// changes whether the drawer is open, so the saved open state only
    /// ever records the user's own choice.
    static func drawerResultNeedsDot(_ drawer: DrawerState) -> Bool {
        let visible = drawer.isOpen || drawer.isPoppedOut
        return !(visible && drawer.activeTab == "output")
    }

    private static func isMemoryGraphPayload(_ payload: DisplayPayload) -> Bool {
        let values = [payload.kind, payload.title, payload.tool]
            .compactMap { $0?.lowercased() }
        if values.contains(where: { $0.contains("memory_graph") || $0.contains("memory graph") }) {
            return true
        }
        return payload.images?.contains { image in
            image.lowercased().contains("/graph/memory")
        } == true
    }

    /// C7a (C7b's collision note): the composer sent `turn/typed` with this
    /// id; its `console/turn` (`typed:<id>`) is the current request.
    func expectTypedTurn(_ requestID: UUID) {
        currentRequests.expect(.typed, id: requestID)
    }

    /// C7a: an approve tap's turn (`approval:<id>`, contract 3.8) is the
    /// user's own turn, so its answer may come to the front.
    func expectApprovalTurn(_ approvalID: UUID) {
        currentRequests.expect(.approval, id: approvalID)
    }

    func stop() {
        currentRequests.reset()
        task?.cancel()
        task = nil
        transcriptSink = nil
        stateSink = nil
        audioOutputSink = nil
        audioInputSink = nil
    }
}


extension AppMessageRouter {
    /// WS-15 PR 2: payloads that render only in the main window. They are
    /// classified here; current-request eligibility and actual-renderer
    /// selection are owned by the router. Pure; unit-tested (AppMessageRouterWeatherTests).
    nonisolated static func showsInMainWindowOnly(_ payload: DisplayPayload) -> Bool {
        payload.kind == "weather" && payload.weather != nil && !payload.isProtectedLocal
    }
}
