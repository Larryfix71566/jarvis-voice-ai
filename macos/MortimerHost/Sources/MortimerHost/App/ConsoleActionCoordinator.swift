import Foundation
import AppKit
import JarvisKit

/// Single native mutation path for Command Console controls. Views and future
/// voice dispatch submit the same request; unsupported actions are explicit.
@MainActor
final class ConsoleActionCoordinator {
    enum Outcome: Equatable { case applied, previewReady(String), draftStarted, stepDetailsOpened, examplePreviewOpened, noop, pendingUser, unsupported, capacity, invalid, stale
        /// CC7a.3: a spoken number or subject matched more than one Recents
        /// entry. Nothing changed; the choices go back so Mortimer can ask.
        case needsChoice([ConsoleChoice])
        /// CC7a.3: no Recents entry matches the spoken number or subject.
        case noMatch }
    private let workspace: WorkspaceStore
    private let display: DisplayWindowStore
    private let placement: WindowPlacement
    private let atlas: AtlasStore?
    private let panels: PanelStore?
    private let drawer: DrawerState?
    private let sharing: ShareCoordinator?
    private let attachments: AttachmentStore?
    private let skills: SkillsStore?
    private let notices: ConsoleNoticeState?
    private weak var client: JarvisClient?
    private let registry = ConsoleActionRegistry()
    private var skillWorkspaceActionOwner: UUID?
    private var skillWorkspaceActionHandler: ((ConsoleAction, ConsoleRequest) -> Outcome)?
    private struct RoadmapRead {
        let request: ConsoleRequest
        let target: UUID
        let completion: CheckedContinuation<Outcome, Never>
    }
    private var roadmapReads: [UUID: RoadmapRead] = [:]

    func refreshRoadmap(_ request: ConsoleRequest) async -> Outcome {
        guard request.revision == workspace.consoleRevision else { return .stale }
        guard registry.validate(request), request.args["operation"] == .string("refresh"),
              let id = request.target.flatMap(UUID.init(uuidString:)),
              let result = workspace.results.first(where: { $0.id == id }), result.payload.roadmap != nil,
              !result.payload.isProtectedLocal, let client,
              let session = client.consoleSessionID, let generation = client.consoleGeneration,
              request.sessionID == session, request.generation == generation else {
            if let id = request.target.flatMap(UUID.init(uuidString:)) {
                workspace.setRoadmapRefreshStatus(id, "Refresh unavailable; previous snapshot is stale.")
            }
            return .invalid
        }
        guard !roadmapReads.values.contains(where: { $0.target == id }) else { return .pendingUser }
        let backend = ConsoleRequest(sessionID: session, generation: generation, requestID: UUID(),
            revision: workspace.consoleRevision, action: .roadmapControl, target: id.uuidString,
            args: ["operation": .string("refresh")])
        workspace.setRoadmapRefreshStatus(id, "Refreshing local roadmap…")
        return await withCheckedContinuation { continuation in
            roadmapReads[backend.requestID] = RoadmapRead(request: backend, target: id, completion: continuation)
            client.send(.consoleRequest(backend))
            Task {
                try? await Task.sleep(for: .seconds(15))
                guard let pending = self.roadmapReads.removeValue(forKey: backend.requestID) else { return }
                self.workspace.setRoadmapRefreshStatus(pending.target, "Refresh not confirmed; previous snapshot is stale.")
                pending.completion.resume(returning: .invalid)
            }
        }
    }

    @discardableResult
    func acceptRoadmapReply(_ reply: ConsoleResult) -> Bool {
        guard let pending = roadmapReads[reply.requestID] else { return false }
        guard reply.sessionID == pending.request.sessionID, reply.generation == pending.request.generation,
              client?.consoleSessionID == reply.sessionID, client?.consoleGeneration == reply.generation else { return true }
        if reply.status == "pending_user" { return true }
        roadmapReads.removeValue(forKey: reply.requestID)
        if reply.status == "ok", reply.code == "roadmap_snapshot",
           let value = reply.data?["display"], let bytes = try? JSONEncoder().encode(value), bytes.count <= 1200 * 1024,
           let payload = try? JSONDecoder().decode(DisplayPayload.self, from: bytes),
           workspace.refreshRoadmap(pending.target, payload: payload) {
            publishInventory()
            pending.completion.resume(returning: .applied)
        } else {
            workspace.setRoadmapRefreshStatus(pending.target, "Refresh failed; previous snapshot is stale.")
            pending.completion.resume(returning: .invalid)
        }
        return true
    }

    /// WS-21: the one route to the supporting display (plan D1).
    let supportingDisplay: SupportingDisplayCoordinator?
    /// WS-21 D2: connected screens as placement identifies them. Panel moves
    /// and detaches are checked against these IDs before anything changes.
    private let screens: @MainActor () -> [PlacementScreen]

    init(workspace: WorkspaceStore, display: DisplayWindowStore, placement: WindowPlacement,
         atlas: AtlasStore? = nil, panels: PanelStore? = nil, drawer: DrawerState? = nil,
         sharing: ShareCoordinator? = nil, attachments: AttachmentStore? = nil,
         client: JarvisClient? = nil, notices: ConsoleNoticeState? = nil,
         skills: SkillsStore? = nil,
         supportingDisplay: SupportingDisplayCoordinator? = nil,
         screens: @escaping @MainActor () -> [PlacementScreen] = { ScreenPlacement.shared.currentScreens() }) {
        self.workspace = workspace; self.display = display; self.placement = placement
        self.atlas = atlas; self.panels = panels; self.drawer = drawer; self.sharing = sharing
        self.client = client
        self.attachments = attachments
        self.notices = notices
        self.skills = skills
        self.supportingDisplay = supportingDisplay
        self.screens = screens
        skills?.onInventoryMutation = { [weak self, weak workspace] in
            workspace?.noteConsoleMutation()
            self?.publishInventory()
        }
    }

    /// WS-21 D6: the requested inventory is the published one, so the two
    /// cannot differ. Foundation form for local callers and tests.
    func inventory() -> [String: Any] {
        (Self.foundationValue(inventoryJSON()) as? [String: Any]) ?? [:]
    }

    func registerSkillWorkspaceActionHandler(
        owner: UUID,
        handler: @escaping (ConsoleAction, ConsoleRequest) -> Outcome
    ) {
        skillWorkspaceActionOwner = owner
        skillWorkspaceActionHandler = handler
    }

    func unregisterSkillWorkspaceActionHandler(owner: UUID) {
        guard skillWorkspaceActionOwner == owner else { return }
        skillWorkspaceActionOwner = nil
        skillWorkspaceActionHandler = nil
    }

    private static func foundationValue(_ value: JSONValue) -> Any {
        switch value {
        case .null: NSNull()
        case .bool(let value): value
        case .number(let value): value
        case .string(let value): value
        case .array(let values): values.map(foundationValue)
        case .object(let fields): fields.mapValues(foundationValue)
        }
    }

    /// Route a native pointer/keyboard action through the same validated
    /// dispatcher used by voice requests. The negotiated identity is used
    /// when available; previews without a live client still execute locally,
    /// which preserves the existing view-test behavior.
    @discardableResult
    func executePointer(_ action: ConsoleAction, target: String? = nil,
                        secondaryTarget: String? = nil,
                        args: [String: JSONValue] = [:]) -> Outcome {
        let sessionID = client?.consoleSessionID ?? UUID()
        let generation = client?.consoleGeneration ?? UUID()
        let outcome = execute(ConsoleRequest(sessionID: sessionID, generation: generation,
                                             requestID: UUID(), revision: workspace.consoleRevision,
                                             action: action, target: target,
                                             secondaryTarget: secondaryTarget, args: args))
        // Pointer actions have no message-stream response to trigger the
        // inventory publication hook. Publish after the mutation so a later
        // voice command resolves against the state the user actually sees.
        publishInventory()
        return outcome
    }

    /// Publish the latest native-owned target inventory after a pointer or
    /// voice mutation. The backend uses the revision to reject stale targets.
    func publishInventory() {
        guard let client, let sessionID = client.consoleSessionID,
              let generation = client.consoleGeneration else { return }
        client.send(.consoleInventory(ConsoleInventory(
            sessionID: sessionID, generation: generation,
            revision: workspace.consoleRevision,
            data: inventoryJSON())))
    }

    /// The one inventory builder (WS-21 D6): published after mutations and
    /// returned as the `inventory` action's data.
    func inventoryJSON() -> JSONValue {
        var data = workspace.consoleInventoryJSON
        if case .object(var object) = data {
            object["attachments"] = .array(attachments?.consoleInventoryEntries ?? [])
            object["skills"] = .array(skills?.catalogInventory ?? [])
            if let skills {
                object["skills_state"] = .object([
                    "selected_skill_id": skills.selectedSkillID.map(JSONValue.string) ?? .null,
                    "tab": .string(skills.selectedTab),
                    "selected_step_id": skills.selectedStepID.map(JSONValue.string) ?? .null,
                    "selected_run_id": skills.selectedRunID.map(JSONValue.string) ?? .null,
                    "selected_example_id": skills.selectedExampleID.map(JSONValue.string) ?? .null,
                    "state_filter": .string(skills.stateFilter),
                    "category_filter": .string(skills.categoryFilter),
                    "steps": .array(skills.selectedProcessInventory),
                    "runs": .array(skills.selectedRunInventory),
                ])
            }
            // Dynamic content panels are the authoritative detachable
            // identities and come first; the four fixed surfaces follow,
            // within the six-entry wire ceiling. WS-21 D6: every entry
            // carries its actual destination screen (null when not detached).
            let fixed: [JSONValue] = ConsolePanel.allCases.map { panel -> JSONValue in
                let screen: String? = panels?.screenByPanel[panel]
                let detached: Bool = panels?.detached.contains(panel) ?? false
                return .object([
                    "id": .string(panel.rawValue),
                    "kind": .string(panel.rawValue),
                    "title": .string(panel.rawValue.capitalized),
                    "detached": .bool(detached),
                    "screen_id": screen.map(JSONValue.string) ?? .null,
                ])
            }
            object["panels"] = .array(Array(((panels?.contentInventoryEntries ?? []) + fixed).prefix(6)))
            if let supportingDisplay {
                object["screens"] = .array(supportingDisplay.screensInventory())
                object["supporting_display"] = supportingDisplay.supportingDisplayInventory()
            } else {
                object["screens"] = .array(screens().prefix(8).enumerated().map { index, screen -> JSONValue in
                    .object([
                        "id": .string(screen.id),
                        "label": .string(screen.name.isEmpty ? "Display \(index + 1)" : screen.name),
                        "index": .number(Double(index)),
                        "primary": .bool(screen.isMain),
                    ])
                })
            }
            data = .object(object)
        }
        return data
    }

    // MARK: WS-21 — display transfers (voice `display_show`, `display_return`,
    // `skill_display_transfer`)

    static func isDisplayTransfer(_ action: ConsoleAction) -> Bool {
        action == .displayShow || action == .displayReturn || action == .skillDisplayTransfer
    }

    /// Voice display transfers complete only after the supporting display
    /// confirms (plan D3), so they run here rather than in `execute`.
    func executeTransfer(_ request: ConsoleRequest) async -> SupportingDisplayCoordinator.Outcome {
        guard request.revision == workspace.consoleRevision else {
            return .rejected(code: "stale_selection", reason: "The console changed; please choose the item again.")
        }
        guard registry.validate(request, currentRevision: workspace.consoleRevision) else {
            return .rejected(code: "invalid_target", reason: "That console target is no longer available.")
        }
        guard let supportingDisplay else {
            return .rejected(code: "unsupported", reason: "The supporting display is unavailable here.")
        }
        if request.action == .displayReturn {
            guard let id = request.target.flatMap(UUID.init(uuidString:)) else {
                return .rejected(code: "invalid_target", reason: "Name a result from the inventory.")
            }
            let outcome = await supportingDisplay.returnToMain(id)
            if outcome.succeeded { workspace.noteConsoleMutation() }
            return outcome
        }
        let content: SupportingDisplayContent
        switch request.action {
        case .displayShow:
            guard let target = request.target,
                  let parsed = SupportingDisplayCoordinator.content(forTarget: target) else {
                return .rejected(code: "invalid_target",
                                 reason: "Name a result from the inventory, the memory graph, Skills or workflows.")
            }
            content = parsed
        case .skillDisplayTransfer:
            guard let skills, let target = request.target, target == skills.selectedSkillID else {
                return .rejected(code: "invalid_target", reason: "Select that skill first.")
            }
            content = .skillDetail(target)
        default:
            return .rejected(code: "invalid_target", reason: "That is not a display transfer.")
        }
        let outcome = await supportingDisplay.transfer(content, screenID: stringArg(request, "screen_id"))
        if outcome.succeeded { workspace.noteConsoleMutation() }
        return outcome
    }

    /// WS-21 D2/D5: a screen ID must be one placement knows and is connected.
    private func connectedScreen(_ id: String?) -> Bool {
        guard let id = id?.trimmingCharacters(in: .whitespacesAndNewlines), !id.isEmpty else { return false }
        return screens().contains { $0.id == id }
    }

    /// WS-21 D5 (Codex audit F3): a content panel may only name results that
    /// are open and may leave the main window.
    private func contentIsAvailable(_ content: PanelContent) -> Bool {
        func available(_ id: UUID) -> Bool {
            guard let result = workspace.results.first(where: { $0.id == id }) else { return false }
            return !result.payload.isProtectedLocal
        }
        switch content {
        case .result(let id), .sources(let id): return available(id)
        case .comparison(let a, let b): return available(a) && available(b)
        case .memoryGraph, .atlas, .transcript: return true
        }
    }

    /// Internal host-attested cache query, intercepted by the router before
    /// the generic dispatcher. A pointer/model console action cannot reuse
    /// public source data by pretending to be this authenticated adapter.
    func executeWeatherReuse(_ request: ConsoleRequest, now: Date = Date(),
                             answersCurrentRequest: Bool = false) -> ConsoleResult? {
        guard request.action == .weatherReuse else { return nil }
        func reply(_ status: String, _ code: String, _ summary: String, data: JSONValue? = nil) -> ConsoleResult {
            ConsoleResult(sessionID: request.sessionID, generation: request.generation,
                          requestID: request.requestID, status: status, code: code,
                          summary: summary, data: data)
        }
        guard let client, let sessionID = client.consoleSessionID,
              let generation = client.consoleGeneration else {
            return reply("error", "not_ready", "Weather reuse needs the current console session.")
        }
        guard request.sessionID == sessionID, request.generation == generation,
              request.revision == workspace.consoleRevision else {
            return reply("error", "stale_selection", "The console changed; choose the result again.")
        }
        guard request.args["ordinary_turn"] == .bool(true) else {
            return reply("error", "protected_turn", "This turn is not eligible for public weather reuse.")
        }
        guard request.type == "console/request", request.version == 1,
              registry.validate(request, currentRevision: workspace.consoleRevision),
              let target = request.target.flatMap(UUID.init(uuidString:)),
              let key = stringArg(request, "subject_key"), let tool = stringArg(request, "tool"),
              let days = doubleArg(request, "days"), days.isFinite,
              days.rounded(.towardZero) == days, (1...7).contains(days),
              let units = stringArg(request, "units") else {
            return reply("error", "invalid_request", "That weather cache query is invalid.")
        }
        switch workspace.queryWeatherReuse(target: target, subjectKey: key, tool: tool,
                                           days: Int(days), units: units, now: now, ordinaryTurn: true,
                                           answersCurrentRequest: answersCurrentRequest) {
        case .hit(let source, let ts, let expiry, let revision):
            return reply("ok", "cache_hit", "Reused the retained weather result; no new lookup.", data: .object([
                "weather_source": source, "ts": .number(ts), "fresh_until": .number(expiry),
                "revision": .number(Double(revision)),
            ]))
        case .miss(let code):
            return reply("ok", code, "The retained weather result cannot satisfy this query.")
        case .refused(let code):
            return reply("error", code, "The retained weather result could not be safely confirmed.")
        }
    }

    func execute(_ request: ConsoleRequest) -> Outcome {
        // The host-only query has its own reply/identity/eligibility guards.
        // In particular, executePointer must never turn it into a mutation.
        guard request.action != .weatherReuse else { return .unsupported }
        guard request.revision == workspace.consoleRevision else { return .stale }
        guard registry.validate(request, currentRevision: workspace.consoleRevision) else { return .invalid }
        switch request.action {
        case .roadmapControl:
            guard let id = request.target.flatMap(UUID.init(uuidString:)) else { return .invalid }
            if request.args["operation"] == .string("refresh") {
                Task { [weak self] in _ = await self?.refreshRoadmap(request) }
                return .pendingUser
            }
            return workspace.applyRoadmapFilter(id, args: request.args) ? .applied : .invalid
        case .help, .inventory:
            return .applied
        case .viewSet:
            switch stringArg(request, "mode") ?? request.target {
            case "conversation": workspace.returnToConversation(); return .applied
            case "memory": workspace.openMemoryGraph(); return .applied
            case "results": workspace.returnToWorkspace(); return .applied
            case "atlas": workspace.openAtlas(); return .applied
            case "skills": workspace.openSkills(); return .applied
            case "workflows": workspace.openWorkflows(); return .applied   // MORTIMER_WORKFLOW_VIEWER_PLAN.md
            default: return .invalid
            }
        case .skillsSearch:
            guard let skills, let query = stringArg(request, "query") else { return .unsupported }
            return skills.setSearch(query) ? .applied : .invalid
        case .skillsFilter:
            guard let skills, let state = stringArg(request, "state"),
                  let category = stringArg(request, "category") else { return .unsupported }
            return skills.setFilters(state: state, category: category) ? .applied : .invalid
        case .skillSelect:
            guard let skills, let target = request.target else { return .unsupported }
            return skills.selectSkill(target) ? .applied : .invalid
        case .skillTab:
            guard let skills, let tab = stringArg(request, "tab") else { return .unsupported }
            return skills.selectTab(tab) ? .applied : .invalid
        case .skillStepSelect:
            guard let skills, let target = request.target else { return .unsupported }
            if boolArg(request, "expanded") == false {
                guard skills.selectedStepID == target else { return .invalid }
                skills.clearStep()
                return .applied
            }
            return skills.selectStep(target) ? .applied : .invalid
        case .skillStepExplain:
            guard let skills, let target = request.target,
                  skills.selectStep(target) else { return .invalid }
            workspace.openSkills()
            return .stepDetailsOpened
        case .skillRunSelect:
            guard let skills, let target = request.target else { return .unsupported }
            return skills.selectRun(target) ? .applied : .invalid
        case .skillExamplePreview:
            guard let skills, let target = request.target,
                  let skillID = stringArg(request, "skill_id"),
                  skills.selectSkill(skillID), skills.selectExample(target) else { return .invalid }
            workspace.openSkills()
            return .examplePreviewOpened
        case .skillsRefresh, .skillBack, .skillActivityRetry, .skillActivityMore, .skillCreatorOpen:
            guard let skillWorkspaceActionHandler else { return .unsupported }
            return skillWorkspaceActionHandler(request.action, request)
        case .skillDisplayTransfer:
            guard let skills, let target = request.target,
                  target == skills.selectedSkillID else { return .invalid }
            guard NSScreen.screens.count > 1 else { return .unsupported }
            guard workspace.sendToDisplay(.skillDetail(target)) else { return .invalid }
            drawer?.placementRef?.openDisplay()
            return .applied
        case .skillRequestPreview:
            guard let skills,
                  let operation = stringArg(request, "operation"), operation == "draft",
                  let skillID = stringArg(request, "skill_id"),
                  let brief = stringArg(request, "task_brief"),
                  let preview = skills.makeVoiceDraftPreview(skillID: skillID, taskBrief: brief) else {
                return .invalid
            }
            return .previewReady(preview.id)
        case .skillRequest:
            guard let skills, stringArg(request, "operation") == "draft",
                  let previewID = stringArg(request, "preview_id"),
                  skills.consumeVoiceDraftPreview(previewID) else { return .invalid }
            workspace.openSkills()
            return .draftStarted
        case .resultSelect, .resultReopen:
            return withResult(request.target) { workspace.select($0); return .applied }
        case .weatherReuse:
            return .unsupported
        case .resultPin:
            return withResult(request.target) { workspace.pin($0) ? .applied : .noop }
        case .resultUnpin:
            return withResult(request.target) { workspace.unpin($0); return .applied }
        case .resultClose:
            return withResult(request.target) { workspace.close($0); return .applied }
        case .resultNext:
            return workspace.selectAdjacentResult(step: 1) ? .applied : .noop
        case .resultPrevious:
            return workspace.selectAdjacentResult(step: -1) ? .applied : .noop
        case .compareSet:
            return withResult(request.target) { id in
                withResult(request.secondaryTarget) { other in
                    guard id != other else { return .invalid }
                    workspace.select(id)
                    return workspace.compare(with: other) ? .applied : .invalid
                }
            }
        case .compareEnd:
            workspace.compare(with: nil); return .applied
        case .compareSide:
            guard let side = stringArg(request, "side") ?? request.target,
                  let value = WorkspaceComparisonSide(rawValue: side.uppercased()) else { return .invalid }
            return workspace.setComparisonSide(value) ? .applied : .noop
        case .contentScroll:
            let id = request.target.flatMap(UUID.init(uuidString:)) ?? workspace.activeID
            guard let id, let direction = stringArg(request, "direction") ?? request.secondaryTarget else { return .invalid }
            let viewport = doubleArg(request, "viewport") ?? 800
            return workspace.scrollResult(id, direction: direction, viewport: viewport) ? .applied : .invalid
        case .sourceSelect, .sourceOpen, .sourceInspector, .imageSelect:
            guard let id = request.target.flatMap(UUID.init(uuidString:)) ?? workspace.activeID,
                  let result = workspace.results.first(where: { $0.id == id }) else { return .invalid }
            switch request.action {
            case .sourceInspector:
                guard let open = boolArg(request, "open") else { return .invalid }
                return workspace.setSourceInspector(open, for: id) ? .applied : .invalid
            case .imageSelect:
                guard let index = intArg(request, "index") ?? request.secondaryTarget.flatMap(Int.init) else { return .invalid }
                return workspace.selectImage(index, for: id) ? .applied : .invalid
            default:
                guard let index = sourceIndex(request, result: result) else { return .invalid }
                if request.action == .sourceSelect {
                    return workspace.selectSource(index, for: id) ? .applied : .invalid
                }
                guard let url = workspace.markSourceOpened(index, for: id) else { return .invalid }
                return NSWorkspace.shared.open(url) ? .applied : .noop
            }
        case .atlasFit:
            workspace.openAtlas(); atlas?.fit(); return .applied
        case .atlasZoom:
            guard let atlas, let direction = stringArg(request, "direction") ?? request.target,
                  ["in", "out", "reset"].contains(direction) else { return .invalid }
            return atlas.zoom(direction) ? .applied : .invalid
        case .atlasPan:
            guard let atlas, let direction = stringArg(request, "direction") ?? request.target,
                  ["up", "down", "left", "right"].contains(direction) else { return .invalid }
            return atlas.pan(direction) ? .applied : .invalid
        case .atlasArrange:
            guard let atlas else { return .unsupported }
            atlas.arrange(); return .applied
        case .groupCreate:
            guard let atlas, let name = stringArg(request, "name") ?? request.target else { return .invalid }
            return atlas.createGroup(name) ? .applied : .noop
        case .groupRename:
            guard let atlas, let old = request.target,
                  let name = stringArg(request, "name") else { return .invalid }
            return atlas.renameGroup(old, to: name) ? .applied : .noop
        case .groupAssign:
            guard let atlas, let id = request.target.flatMap(UUID.init(uuidString:)),
                  let group = stringArg(request, "group") ?? request.secondaryTarget,
                  atlas.groups[group] != nil,
                  atlas.cards.contains(where: { $0.id == id }) else { return .invalid }
            atlas.assign(id, to: group); return .applied
        case .groupRemoveCard:
            guard let atlas, let id = request.target.flatMap(UUID.init(uuidString:)),
                  let group = stringArg(request, "group") ?? request.secondaryTarget else { return .invalid }
            return atlas.remove(id, from: group) ? .applied : .noop
        case .groupDissolve:
            guard let atlas, let group = request.target else { return .invalid }
            return atlas.dissolveGroup(group) ? .applied : .noop
        case .atlasMove:
            guard let atlas, let id = request.target.flatMap(UUID.init(uuidString:)),
                  atlas.cards.contains(where: { $0.id == id }) else { return .invalid }
            let relation = stringArg(request, "relation")
            let row = intArg(request, "row"), column = intArg(request, "column")
            guard (relation != nil) != (row != nil || column != nil) else { return .invalid }
            if let relation {
                guard let other = request.secondaryTarget.flatMap(UUID.init(uuidString:)),
                      atlas.cards.contains(where: { $0.id == other }) else { return .invalid }
                return atlas.move(id, relativeTo: other, relation: relation) ? .applied : .invalid
            }
            guard let row, let column else { return .invalid }
            return atlas.move(id, row: row, column: column) ? .applied : .invalid
        case .graphSearch:
            guard let query = stringArg(request, "query") ?? request.target else { return .invalid }
            workspace.memoryGraph.setSearch(query); return .applied
        case .graphSelect:
            guard let id = request.target,
                  workspace.memoryGraph.graph?.nodes.contains(where: { $0.id == id }) == true else { return .invalid }
            workspace.memoryGraph.select(id); return .applied
        case .graphSelectEdge:
            guard let index = request.target.flatMap(Int.init),
                  let edge = workspace.memoryGraph.graph?.edges.indices.contains(index) == true
                    ? workspace.memoryGraph.graph?.edges[index] : nil else { return .invalid }
            workspace.memoryGraph.select(edge: edge); return .applied
        case .graphBack:
            guard workspace.memoryGraph.canGoBack else { return .noop }
            workspace.memoryGraph.back(); return .applied
        case .graphReset:
            workspace.memoryGraph.resetLayout(); return .applied
        case .graphRetry:
            return workspace.memoryGraph.retry() ? .applied : .noop
        case .graphFit:
            workspace.memoryGraph.fit(size: display.viewportSize); return .applied
        case .graphFocus:
            guard let id = request.target,
                  workspace.memoryGraph.graph?.nodes.contains(where: { $0.id == id }) == true else { return .invalid }
            let depth = intArg(request, "depth")
            return workspace.memoryGraph.focus(id, depth: depth) ? .applied : .invalid
        case .graphZoom:
            guard let direction = request.target else { return .invalid }
            return workspace.memoryGraph.zoom(direction) ? .applied : .invalid
        case .graphPan:
            guard let direction = request.target else { return .invalid }
            return workspace.memoryGraph.pan(direction) ? .applied : .invalid
        case .graphFilter:
            guard let kind = stringArg(request, "kind"), let type = request.target,
                  let visible = boolArg(request, "visible") else { return .invalid }
            if kind == "node" { return workspace.memoryGraph.setNodeType(type, visible: visible) ? .applied : .invalid }
            if kind == "edge" { return workspace.memoryGraph.setEdgeType(type, visible: visible) ? .applied : .invalid }
            return .invalid
        case .graphGroup:
            guard let type = request.target, let collapsed = boolArg(request, "collapsed") else { return .invalid }
            return workspace.memoryGraph.setGroup(type, collapsed: collapsed) ? .applied : .invalid
        case .graphPath:
            guard let start = request.target, let end = request.secondaryTarget else { return .invalid }
            return workspace.memoryGraph.setPath(start: start, end: end) ? .applied : .invalid
        case .graphPathClear:
            workspace.memoryGraph.clearPath(); return .applied
        case .graphInspector:
            guard let open = boolArg(request, "open") else { return .invalid }
            workspace.memoryGraph.setInspector(open); return .applied
        case .graphCenter:
            guard let id = request.target,
                  workspace.memoryGraph.graph?.nodes.contains(where: { $0.id == id }) == true else { return .invalid }
            workspace.memoryGraph.select(id); workspace.memoryGraph.centerSelection(); return .applied
        case .graphMoveNode:
            guard let id = request.target, let x = doubleArg(request, "x"), let y = doubleArg(request, "y") else { return .invalid }
            return workspace.memoryGraph.moveNode(id, to: CGPoint(x: x, y: y)) ? .applied : .invalid
        case .graphOriginal:
            guard let enabled = boolArg(request, "enabled") else { return .invalid }
            workspace.memoryGraph.usesImageFallback = enabled; return .applied
        case .resultMode:
            if let mode = stringArg(request, "mode"), ["carousel", "all"].contains(mode) {
                return withResult(request.target) { _ in
                    workspace.setShowsAllResults(mode == "all")
                    return .applied
                }
            }
            guard let id = request.target.flatMap(UUID.init(uuidString:)),
                  let mode = stringArg(request, "mode"),
                  let selected = WorkspaceResultMode(rawValue: mode.capitalized),
                  let result = workspace.results.first(where: { $0.id == id }) else { return .invalid }
            workspace.presentation(for: result).mode = selected
            return .applied
        case .sharePreview:
            guard let sharing,
                  let target = request.target else { return .invalid }
            let format = stringArg(request, "format") ?? "text"
            guard ["text", "png"].contains(format) else { return .invalid }
            if target == "memory" || target == "graph" {
                // The memory graph is user-specific content and its bitmap has
                // no payload-level privacy classification. A public active
                // result cannot authorize exporting an unrelated graph image.
                return .unsupported
            }
            if target == "comparison" {
                guard format == "text", let first = workspace.activeResult,
                      let second = workspace.comparisonResult else { return .invalid }
                guard !first.payload.isProtectedLocal,
                      !second.payload.isProtectedLocal else { return .unsupported }
                let text = WorkspaceResultExport.text(first) + "\n--- Comparison ---\n\n" + WorkspaceResultExport.text(second)
                return sharing.beginPreview(first, text: text) == nil ? .unsupported : .applied
            }
            guard let id = UUID(uuidString: target),
                  let result = workspace.results.first(where: { $0.id == id }) else { return .invalid }
            guard !result.payload.isProtectedLocal else { return .unsupported }
            if format == "text" {
                let scope = stringArg(request, "scope") ?? "whole"
                let ordinal = intArg(request, "ordinal")
                guard let text = WorkspaceResultExport.scopedText(result, scope: scope, ordinal: ordinal) else { return .invalid }
                return sharing.beginPreview(result, text: text) == nil ? .unsupported : .applied
            }
            // Do not substitute the memory graph bitmap for an arbitrary
            // result's PNG share. Until image bytes carry their own result
            // identity and privacy classification, this route fails closed.
            return .unsupported
        case .shareCopy:
            guard let sharing, let preview = sharing.preview else { return .invalid }
            guard !isProtectedResult(preview.resultID) else { return .unsupported }
            return sharing.copy() ? .applied : .noop
        case .shareCancel:
            guard let sharing, sharing.preview != nil else { return .noop }
            sharing.cancel()
            return .applied
        case .shareSave:
            guard let sharing, let preview = sharing.preview else { return .invalid }
            guard !isProtectedResult(preview.resultID) else { return .unsupported }
            if let folder = workspace.exporter.exportFolderURL,
               let preview = sharing.preview {
                let suffix = preview.format == "png" ? "png" : "txt"
                let url = folder.appendingPathComponent("Mortimer-\(preview.id.uuidString).\(suffix)")
                Task { await sharing.save(to: url) }
            } else {
                sharing.chooseSave()
            }
            return .pendingUser
        case .sharePicker:
            guard let sharing, let preview = sharing.preview else { return .invalid }
            guard !isProtectedResult(preview.resultID) else { return .unsupported }
            return sharing.presentPicker() ? .pendingUser : .noop
        case .shareSource:
            guard let id = request.target.flatMap(UUID.init(uuidString:)) ?? workspace.activeID,
                  let result = workspace.results.first(where: { $0.id == id }),
                  let index = sourceIndex(request, result: result),
                  let url = workspace.markSourceOpened(index, for: id) else { return .invalid }
            return NSWorkspace.shared.open(url) ? .applied : .noop
        case .panelDetach, .panelReturn, .panelFocus, .panelClose, .panelFullscreen:
            guard let panels, let target = request.target else { return .invalid }
            // WS-21 D5 (Codex review of #171): every detach form validates its
            // destination before anything changes, and then lands there.
            let detachScreen = request.action == .panelDetach
                ? (stringArg(request, "screen_id") ?? request.secondaryTarget) : nil
            if detachScreen != nil, !connectedScreen(detachScreen) { return .invalid }
            // Dynamic content panels are addressed by UUID after they appear
            // in the native inventory. Their exact content identity remains
            // in PanelStore, so a delayed title or screen label cannot retarget
            // the request.
            if let uuid = UUID(uuidString: target), let contentID = panels.contentRecords.keys.first(where: { $0.rawValue == uuid }) {
                switch request.action {
                case .panelDetach, .panelFocus:
                    if let detachScreen { _ = panels.moveContent(contentID, to: detachScreen) }
                    panels.focusContent(contentID)
                    placement.openContentPanel(contentID,
                                               screenID: panels.contentRecord(contentID)?.screenID)
                case .panelReturn, .panelClose:
                    panels.returnContent(contentID)
                    placement.dismissContentPanel(contentID)
                case .panelFullscreen:
                    guard let enabled = boolArg(request, "enabled") else { return .invalid }
                    panels.setContentFullscreen(contentID, enabled: enabled)
                    placement.openContentPanel(contentID,
                                               screenID: panels.contentRecord(contentID)?.screenID)
                default: break
                }
                workspace.noteConsoleMutation()
                return .applied
            }
            // A new panel may be requested with a closed content target. The
            // bounded store either opens/focuses it or returns the explicit
            // capacity outcome without evicting an existing panel.
            if request.action == .panelDetach, let content = PanelContent.parseTarget(target) {
                guard contentIsAvailable(content) else { return .invalid }
                switch panels.openContent(content, origin: target, screenID: detachScreen) {
                case .opened(let id), .focused(let id):
                    // An already-open panel moves to the screen this request names.
                    if let detachScreen, panels.contentRecord(id)?.screenID != detachScreen {
                        _ = panels.moveContent(id, to: detachScreen)
                    }
                    placement.openContentPanel(id, screenID: panels.contentRecord(id)?.screenID)
                    workspace.noteConsoleMutation()
                    return .applied
                case .rejectedLimit:
                    return .capacity
                }
            }
            guard let panel = ConsolePanel(rawValue: target) else { return .invalid }
            switch request.action {
            case .panelDetach:
                panels.detach(panel)
                if let detachScreen {
                    panels.move(panel, to: detachScreen)
                    placement.openPanel(panel, screenID: detachScreen)
                } else {
                    placement.openPanel(panel)
                }
            case .panelReturn, .panelClose:
                panels.returnPanel(panel)
                placement.dismissPanel(panel)
            case .panelFocus:
                panels.focus(panel)
                placement.openPanel(panel, screenID: panels.screenByPanel[panel])
            case .panelFullscreen:
                guard let enabled = boolArg(request, "enabled") else { return .invalid }
                panels.setFullscreen(panel, enabled: enabled)
                if enabled {
                    panels.focus(panel)
                    placement.openPanel(panel, screenID: panels.screenByPanel[panel])
                }
                default: break
            }
            workspace.noteConsoleMutation()
            return .applied
        case .panelMove:
            guard let panels, let target = request.target,
                  let screen = stringArg(request, "screen_id") ?? request.secondaryTarget else { return .invalid }
            guard connectedScreen(screen) else { return .invalid }
            if let uuid = UUID(uuidString: target), let contentID = panels.contentRecords.keys.first(where: { $0.rawValue == uuid }) {
                guard panels.moveContent(contentID, to: screen) else { return .invalid }
                placement.openContentPanel(contentID, screenID: screen)
                workspace.noteConsoleMutation()
                return .applied
            }
            guard let panel = ConsolePanel(rawValue: target) else { return .invalid }
            guard panels.move(panel, to: screen) else { return .invalid }
            placement.openPanel(panel, screenID: screen)
            workspace.noteConsoleMutation()
            return .applied
        case .sidecarWidth:
            guard let drawer, let width = doubleArg(request, "points") ?? request.target.flatMap(Double.init) else { return .invalid }
            drawer.width = DrawerState.clampWidth(width, windowWidth: 1280)
            return .applied
        case .sidecarText:
            guard let size = intArg(request, "size") ?? request.target.flatMap(Int.init),
                  [11, 16, 22].contains(size) else { return .invalid }
            UserDefaults.standard.set(Double(size), forKey: "mortimer.interface.sidecarTabTextSize")
            return .applied
        case .sidecarScrollTabs:
            guard let drawer, let direction = stringArg(request, "direction") ?? request.target else { return .invalid }
            return drawer.scrollTabs(direction) ? .applied : .invalid
        case .appearanceSet:
            guard let layout = intArg(request, "layout") ?? request.target.flatMap(Int.init),
                  layout == InterfaceLayoutVersion.current else { return .invalid }
            InterfaceLayoutVersion.migrate()
            return .applied
        case .consoleCaption:
            guard let expanded = boolArg(request, "expanded") else { return .invalid }
            guard let notices else { return .unsupported }
            notices.captionExpanded = expanded
            return .applied
        case .consoleStatus:
            guard let open = boolArg(request, "open") else { return .invalid }
            guard let notices else { return .unsupported }
            notices.statusOpen = open
            return .applied
        case .waveTuningOpen:
            placement.openWaveTuning()
            return .pendingUser
        case .waveTuningSet:
            guard let key = stringArg(request, "key"), let value = doubleArg(request, "value") else { return .invalid }
            return setWaveTuning(key: key, value: value) ? .applied : .invalid
        case .resetLayout:
            ScreenPlacement.shared.resetLayout(); return .applied
        case .panelsReturnAll:
            panels?.returnAll(); panels?.returnAllContent()
            placement.dismissAllPanels(); placement.dismissAllContentPanels(); placement.closeDisplay()
            workspace.showOriginalDisplayPanels(); workspace.noteConsoleMutation(); return .applied
        case .inputPaste:
            guard let attachments else { return .unsupported }
            let format = stringArg(request, "format") ?? request.target ?? "auto"
            guard ["text", "image", "auto"].contains(format) else { return .invalid }
            return stageClipboard(format: format, into: attachments) ? .applied : .noop
        case .inputChoose:
            guard let attachments else { return .unsupported }
            let format = stringArg(request, "format") ?? request.target ?? "auto"
            guard ["text", "image"].contains(format) else { return .invalid }
            chooseInputFiles(format: format, into: attachments)
            return .pendingUser
        case .inputRemove:
            guard let attachments, let id = request.target.flatMap(UUID.init(uuidString:)) else { return .invalid }
            attachments.remove(id); return .applied
        case .inputClear:
            guard let attachments else { return .unsupported }
            attachments.clear(); return .applied
        case .inputPreview:
            guard let attachments else { return .unsupported }
            attachments.previewVisible = true; return .applied
        case .inputQuestion:
            guard let attachments, let question = stringArg(request, "question") ?? request.target else { return .invalid }
            attachments.setQuestion(question); return .applied
        case .inputCancel:
            guard let attachments else { return .unsupported }
            attachments.requestCancel(); return .applied
        case .inputNewConversation:
            guard let attachments, let confirmed = boolArg(request, "confirmed") else { return .invalid }
            guard confirmed else {
                attachments.stageError("Confirm starting a new conversation to clear staged content.")
                return .pendingUser
            }
            attachments.clear(); workspace.returnToConversation()
            if let client { Task { await client.reconnect() } }
            return .pendingUser
        case .exportFolderChoose:
            workspace.exporter.chooseFolder(); return .pendingUser
        case .exportFolderClear:
            workspace.exporter.clearFolder(); return .applied
        case .sharedContent:
            return .unsupported
        case .displayShow, .displayReturn:
            // Completes only after the display confirms; AppMessageRouter
            // sends it through `executeTransfer` (WS-21 D3).
            return .unsupported
        }
    }

    private func isProtectedResult(_ id: UUID) -> Bool {
        workspace.results.first(where: { $0.id == id })?.payload.isProtectedLocal ?? false
    }

    /// CC7a.3 (Codex boundary 3, CX-15): a result target is a UUID, or a
    /// Recents number or subject that resolves to exactly one UUID. A UUID
    /// that is gone stays `.invalid` as before; an unmatched number or
    /// subject is `.noMatch`; an ambiguous one is never acted on.
    private func withResult(_ reference: String?, _ body: (UUID) -> Outcome) -> Outcome {
        switch workspace.resolveResultReference(reference) {
        case .result(let id): return body(id)
        case .ambiguous(let entries): return .needsChoice(WorkspaceRecents.choices(entries))
        case .none:
            if let reference, UUID(uuidString: reference) != nil { return .invalid }
            return .noMatch
        }
    }

    private func stringArg(_ request: ConsoleRequest, _ key: String) -> String? {
        request.args[key]?.stringValue
    }

    private func boolArg(_ request: ConsoleRequest, _ key: String) -> Bool? {
        request.args[key]?.boolValue
    }

    private func doubleArg(_ request: ConsoleRequest, _ key: String) -> Double? {
        request.args[key]?.doubleValue
    }

    private func intArg(_ request: ConsoleRequest, _ key: String) -> Int? {
        request.args[key]?.intValue
    }

    private func sourceIndex(_ request: ConsoleRequest, result: WorkspaceResult) -> Int? {
        if let index = intArg(request, "index") ?? request.secondaryTarget.flatMap(Int.init) { return index }
        let target = stringArg(request, "source") ?? request.target
        if let target, let index = result.payload.links?.firstIndex(where: { $0.url == target || $0.label == target }) { return index }
        return nil
    }

    private func stageClipboard(format: String, into attachments: AttachmentStore) -> Bool {
        let board = NSPasteboard.general
        if format != "text", let image = board.data(forType: .png), let item = AttachmentNormalizer.image(image, mimeType: "image/png") {
            attachments.stage(item); return true
        }
        if format != "image", let text = board.string(forType: .string), let item = AttachmentNormalizer.text(text) {
            attachments.stage(item); return true
        }
        attachments.stageError("Clipboard has no supported (format) content.")
        return false
    }

    private func chooseInputFiles(format: String, into attachments: AttachmentStore) {
        let panel = NSOpenPanel()
        panel.allowsMultipleSelection = true
        panel.canChooseDirectories = false
        panel.allowedContentTypes = format == "image" ? [.png, .jpeg, .heic, .webP] : [.plainText, .utf8PlainText, .png, .jpeg, .heic, .webP]
        panel.begin { response in
            guard response == .OK else { return }
            for url in panel.urls.prefix(4) {
                guard let data = try? Data(contentsOf: url) else { continue }
                let ext = url.pathExtension.lowercased()
                let mime = ["png": "image/png", "jpg": "image/jpeg", "jpeg": "image/jpeg", "heic": "image/heic", "heif": "image/heif", "webp": "image/webp"][ext] ?? "text/plain"
                if mime.hasPrefix("image/") {
                    if let item = AttachmentNormalizer.image(data, mimeType: mime) { attachments.stage(item) }
                } else if let item = AttachmentNormalizer.text(String(data: data, encoding: .utf8) ?? "") {
                    attachments.stage(item)
                }
            }
        }
    }

    private func setWaveTuning(key: String, value: Double) -> Bool {
        guard value.isFinite else { return false }
        let ranges: [String: ClosedRange<Double>] = [
            "input_floor": -80 ... -30, "input_ceiling": -40 ... 0,
            "output_floor": -60 ... -10, "output_ceiling": -25 ... 0,
        ]
        guard let range = ranges[key], range.contains(value) else { return false }
        let keys = ["input_floor": AudioPresentationTuning.inputFloorKey,
                    "input_ceiling": AudioPresentationTuning.inputCeilingKey,
                    "output_floor": AudioPresentationTuning.outputFloorKey,
                    "output_ceiling": AudioPresentationTuning.outputCeilingKey]
        guard let defaultsKey = keys[key] else { return false }
        UserDefaults.standard.set(value, forKey: defaultsKey)
        return true
    }
}
