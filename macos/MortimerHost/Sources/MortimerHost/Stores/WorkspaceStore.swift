import Foundation
import Observation
import JarvisKit
#if os(macOS)
import AppKit
#endif

/// Assigned once by the message router. Content stays in memory, including
/// clipboard payloads; this type deliberately has no persistence conformance.
struct WorkspaceResult: Identifiable, Equatable, Sendable {
    let id: UUID
    let payload: DisplayPayload
    let receivedAt: Date
    let roadmapFilter: RoadmapFilter

    init(payload: DisplayPayload, id: UUID = UUID(), receivedAt: Date = Date(), roadmapFilter: RoadmapFilter = RoadmapFilter()) {
        self.id = id
        self.payload = payload
        self.receivedAt = receivedAt
        self.roadmapFilter = roadmapFilter
    }
}

/// Query outcomes deliberately distinguish a fetchable cache miss from an
/// unsafe identity/privacy failure. Only a hit carries retained public data.
enum WeatherReuseReply: Equatable {
    case hit(source: JSONValue, ts: Double, freshUntil: Double, revision: Int)
    case miss(String)
    case refused(String)
}

enum SupportingDisplayContent: Equatable {
    case result(UUID)
    case memoryGraph
    case skills
    /// A pointer to the selected Skills detail. The detail remains owned by
    /// SkillsStore; this selection only transfers its single visible renderer.
    case skillDetail(String)
    /// MORTIMER_WORKFLOW_VIEWER_PLAN.md — the read-only workflow gallery.
    case workflows
}

enum WorkspaceComparisonSide: String, Sendable {
    case a = "A"
    case b = "B"
}

/// App-owned presentation state. Incoming results never change an existing
/// selection. Closing a tab has no authority over Output or display history.
@MainActor
@Observable
final class WorkspaceStore {
    private(set) var results: [WorkspaceResult] = []
    private(set) var activeID: UUID?
    private(set) var comparisonID: UUID?
    private(set) var pinnedIDs: Set<UUID> = []
    private(set) var unreadIDs: Set<UUID> = []
    private(set) var updatedIDs: Set<UUID> = []
    private(set) var showsAllResults = false
    private(set) var showsConversation = true
    private(set) var showsMemoryGraph = false
    private(set) var showsAtlas = false
    private(set) var showsSkills = false
    /// MORTIMER_WORKFLOW_VIEWER_PLAN.md: a standalone main view alongside
    /// Skills, Atlas, Memory Graph, and Conversation.
    private(set) var showsWorkflows = false
    private(set) var supportingContent: SupportingDisplayContent?
    /// CC7a.2 (WS-17, plan §7.2 "New result while reading"): a result that
    /// arrived quietly while something other than the conversation was on
    /// the stage. The stage shows "New: … Show / Dismiss" for it; the
    /// arrival itself never changes the selection or the view.
    private(set) var arrivalNoticeID: UUID?
    /// CC7a.2: on while layout 2 shows the conversation thread. Every
    /// arrival then follows `receive(_:quietly:)` (opens on the
    /// conversation, a "New" notice elsewhere), whichever route delivered
    /// it. Off by default, so other layouts and existing callers
    /// keep the pre-CC7a behaviour. Stages report through
    /// `setQuietArrivals(_:owner:)`; tests may set it directly.
    var quietArrivals = false
    /// Each stage's own answer, keyed by its identity (Codex review of PR
    /// #164): on a layout switch the new stage appears before the old one
    /// disappears, so a departing stage must remove only its own entry and
    /// never overwrite its replacement's.
    @ObservationIgnored private var quietArrivalOwners: [UUID: Bool] = [:]
    var showComparisonOnCompact = false
    private(set) var comparisonSide: WorkspaceComparisonSide = .a
    let exporter = WorkspaceExportCoordinator()
    let memoryGraph = MemoryGraphStore(persistenceKey: "mortimer.interface.memoryGraph.view")
    let workflows = WorkflowsStore()
    @ObservationIgnored private var presentations: [UUID: WorkspaceResultPresentation] = [:]
    @ObservationIgnored private var resultGraphs: [UUID: MemoryGraphStore] = [:]
    private(set) var scrollOffsets: [UUID: Double] = [:]
    private(set) var roadmapExpanded: [UUID: Set<String>] = [:]
    private(set) var roadmapRefreshStatus: [UUID: String] = [:]
    func setRoadmapExpanded(_ id: UUID, card: String, expanded: Bool) {
        if expanded { roadmapExpanded[id, default: []].insert(card) }
        else { roadmapExpanded[id]?.remove(card) }
    }
    func setRoadmapRefreshStatus(_ id: UUID, _ status: String) { if containsResult(id) { roadmapRefreshStatus[id] = status } }
    @discardableResult
    func applyRoadmapFilter(_ id: UUID, args: [String: JSONValue], now: Date = Date()) -> Bool {
        guard let index = results.firstIndex(where: { $0.id == id }),
              let snapshot = results[index].payload.roadmap,
              !results[index].payload.isProtectedLocal,
              let filter = results[index].roadmapFilter.applying(args, to: snapshot,
                timezone: results[index].payload.roadmapTimezone, now: now) else { return false }
        let old = results[index]
        results[index] = WorkspaceResult(payload: old.payload, id: id, receivedAt: old.receivedAt, roadmapFilter: filter)
        for card in filter.workstreams { setRoadmapExpanded(id, card: card, expanded: true) }
        inventoryRevision += 1
        return true
    }
    private func roadmapReadDate(_ value: String) -> Date? {
        let formatter = ISO8601DateFormatter()
        formatter.formatOptions = [.withInternetDateTime, .withFractionalSeconds]
        if let date = formatter.date(from: value) { return date }
        formatter.formatOptions = [.withInternetDateTime]
        return formatter.date(from: value)
    }
    @discardableResult
    func refreshRoadmap(_ id: UUID, payload: DisplayPayload, now: Date = Date()) -> Bool {
        guard let index = results.firstIndex(where: { $0.id == id }),
              let previous = results[index].payload.roadmap, let next = payload.roadmap,
              previous.provenance.repositoryID == next.provenance.repositoryID,
              previous.provenance.path == next.provenance.path,
              let previousRead = roadmapReadDate(previous.provenance.readAt),
              let nextRead = roadmapReadDate(next.provenance.readAt), nextRead >= previousRead,
              !results[index].payload.isProtectedLocal, !payload.isProtectedLocal else { return false }
        let old = results[index]
        guard old.roadmapFilter.period == "all" || payload.roadmapTimezone.flatMap(TimeZone.init(identifier:)) != nil else { return false }
        var filter = old.roadmapFilter; filter.evaluatedAt = now
        results[index] = WorkspaceResult(payload: payload, id: id, receivedAt: old.receivedAt, roadmapFilter: filter)
        roadmapRefreshStatus[id] = "Refreshed from the local repository."
        inventoryRevision += 1
        return true
    }
    private var hasReceivedResult = false
    private var inventoryRevision = 0
    private var hasChosenPresentation = false
    private let historyLimit: Int
    private let pinLimit: Int

    init(historyLimit: Int = AppTuning.maxDisplayResults, pinLimit: Int = 20) {
        self.historyLimit = max(1, historyLimit)
        self.pinLimit = max(1, pinLimit)
    }

    var activeResult: WorkspaceResult? { results.first { $0.id == activeID } }
    var comparisonResult: WorkspaceResult? { results.first { $0.id == comparisonID } }

    /// Identity lookup used by the app-scoped display router when a repeated
    /// window payload is already represented by the shared workspace store.
    func containsResult(_ id: UUID) -> Bool {
        results.contains { $0.id == id }
    }

    /// CC7a.3: the Recents list behind Results ▾ (pinned, then about the
    /// last 10 unpinned, numbered to match voice). A display limit only.
    var recents: WorkspaceRecents.Listing {
        WorkspaceRecents.listing(results: results, pinned: pinnedIDs,
                                 unread: unreadIDs, active: activeID, updated: updatedIDs)
    }

    /// A and B share one set. Retained open Older readers remain reachable
    /// without changing their age or the numbered recent inventory.
    var carouselResults: [WorkspaceResult] {
        let ids = recents.entries.map(\.id)
        let ordered = ids.compactMap { id in results.first { $0.id == id } }
        let openOlder = [activeID, comparisonID].compactMap { $0 }
            .filter { !ids.contains($0) }
        var seen = Set(ids)
        return ordered + openOlder.compactMap { id in
            guard seen.insert(id).inserted else { return nil }
            return results.first { $0.id == id }
        }
    }

    var carouselFrontResult: WorkspaceResult? {
        carouselResults.first { $0.id == activeID } ?? carouselResults.first
    }

    func setShowsAllResults(_ shown: Bool) {
        guard showsAllResults != shown else { return }
        showsAllResults = shown
        inventoryRevision += 1
    }

    /// Resolve a voice or pointer result reference: a result UUID, or
    /// (CC7a.3) a Recents number or subject. A UUID must name a result in
    /// the workspace; a number or subject resolves against Recents only.
    func resolveResultReference(_ reference: String?) -> WorkspaceRecents.Resolution {
        guard let reference, !reference.isEmpty else { return .none }
        if let id = UUID(uuidString: reference) {
            return results.contains(where: { $0.id == id }) ? .result(id) : .none
        }
        let titles = Dictionary(uniqueKeysWithValues: results.map { ($0.id, $0.payload.title ?? "") })
        return WorkspaceRecents.resolve(reference, in: recents.entries, titles: titles)
    }

    /// Snapshot consumed by the command-console router. IDs are stable for the
    /// session; the count is a conservative revision for inventory checks.
    var consoleInventory: [String: Any] {
        // Keep this legacy Foundation shape, but derive its rows from the
        // same projection as the requested/published Codable inventory.
        guard let encoded = try? JSONEncoder().encode(consoleInventoryJSON),
              let inventory = try? JSONSerialization.jsonObject(with: encoded) as? [String: Any] else {
            return [:]
        }
        let legacyFields: Set<String> = ["revision", "mode", "active_result_id",
                                        "focused_panel_id", "results", "comparison", "atlas"]
        return inventory.filter { legacyFields.contains($0.key) }
    }

    /// Codable form sent to the Supervisor for voice target resolution. This
    /// intentionally mirrors only the bounded inventory contract; it never
    /// serializes display bodies, transcript text, paths or image bytes.
    var consoleInventoryJSON: JSONValue {
        // Protected/local results are visible only in the local result surface.
        // Do not forward even their titles or identifiers to the voice supervisor.
        let visibleResults = results.filter { !$0.payload.isProtectedLocal }
        let visibleIDs = Set(visibleResults.map(\.id))
        // CC7a.3: `number` is the Recents number shown in Results ▾ (null
        // past the Recents bound); `kind` and `subject` are the card's, so
        // "open number 3" and "the Folly Beach weather" resolve to the
        // same entry Larry sees.
        let listing = recents
        let recentsByID = Dictionary(uniqueKeysWithValues: listing.entries.map { ($0.id, $0) })
        let indexedVisibleByID = Dictionary(uniqueKeysWithValues: visibleResults.enumerated().map {
            ($0.element.id, (index: $0.offset, result: $0.element))
        })
        // The wire ceiling is a projection only. Oldest-first prefixing can
        // omit every currently numbered result when retained history grows.
        // Keep the actual public menu order first, then the newest Older
        // entries, without renumbering or changing any retained store state.
        let projectedResults = (listing.entries + listing.olderEntries)
            .compactMap { indexedVisibleByID[$0.id] }.prefix(100)
        let resultValues: [JSONValue] = projectedResults.map { indexed in
            let result = indexed.result
            let card = recentsByID[result.id]?.card ?? ConversationThread.card(result)
            var fields: [String: JSONValue] = [
                "id": .string(result.id.uuidString),
                "title": .string(String((result.payload.title ?? "Result").prefix(120))),
                "index": .number(Double(indexed.index)),
                "number": recentsByID[result.id]?.number.map { .number(Double($0)) } ?? .null,
                "kind": .string(card.kind),
                "subject": .string(String(card.subject.prefix(120))),
                "unread": .bool(unreadIDs.contains(result.id)),
                "updated": .bool(updatedIDs.contains(result.id)),
                "pinned": .bool(pinnedIDs.contains(result.id)),
                "can_connections": .bool(MemoryGraphSource.imageURL(result.payload) != nil),
            ]
            // Candidate metadata is not authorization to reuse. The native
            // query repeats policy, timing and capability checks. Never put
            // source JSON, aliases or display bodies in the voice inventory.
            if Self.isPublicWeatherIdentity(result.payload), let key = result.payload.subjectKey {
                fields["subject_key"] = .string(key)
                if result.payload.dataPolicy == "approved_external", let expiry = result.payload.freshUntil {
                    fields["fresh_until"] = .number(expiry)
                }
            }
            return .object(fields)
        }
        let panelValues: [JSONValue] = ConsolePanel.allCases.map { panel in
            .object([
                "id": .string(panel.rawValue),
                "kind": .string(panel.rawValue),
                "title": .string(panel.rawValue.capitalized),
                "screen_id": .null,
            ])
        }
        // WS-21 D2: screens are listed by ConsoleActionCoordinator from
        // placement's own identities (the hardware display UUID), never by
        // NSScreen name, so a voice move names a screen placement knows.
        let screenValues: [JSONValue] = []
        let mode: String
        if showsConversation { mode = "conversation" }
        else if showsSkills { mode = "skills" }
        else if showsMemoryGraph { mode = "memory" }
        else if showsAtlas { mode = "atlas" }
        else if showsWorkflows { mode = "workflows" }
        else { mode = "results" }
        let activeValue: JSONValue = activeID.flatMap {
            visibleIDs.contains($0) ? .string($0.uuidString) : nil
        } ?? .null
        let comparisonValue: JSONValue = comparisonID.flatMap {
            visibleIDs.contains($0) ? .string($0.uuidString) : nil
        } ?? .null
        let graphValue: JSONValue = showsMemoryGraph ? .string("memory") : .null
        let nodeValue: JSONValue = memoryGraph.selectedNode.map { .string($0.id) } ?? .null
        let selection: JSONValue = .object([
            "graph_id": graphValue,
            "node_id": nodeValue,
            "edge_id": .null,
            "group_id": .null,
        ])
        let actions: [JSONValue] = ConsoleAction.allCases.map { action in .string(action.rawValue) }
        let payload: [String: JSONValue] = [
            "foreground_request_version": .number(1),
            "revision": .number(Double(inventoryRevision)),
            "mode": .string(mode),
            "active_result_id": activeValue,
            "focused_panel_id": .null,
            "results": .array(resultValues),
            "results_omitted": .number(Double(max(0, visibleResults.count - resultValues.count))),
            "panels": .array(Array(panelValues.prefix(6))),
            "screens": .array(Array(screenValues.prefix(8))),
            "selection": selection,
            "attachments": .array([]),
            "available_actions": .array(actions),
            "atlas": .object(["available": .bool(true)]),
            "comparison": comparisonValue,
        ]
        return .object(payload)
    }

    /// The revision is part of every console request. Exposing it read-only
    /// lets the message router reject a stale target before the coordinator
    /// touches any store.
    var consoleRevision: Int { inventoryRevision }

    /// App-scoped stores such as PanelStore can change the inventory without
    /// owning result selection. They use this hook to make delayed voice
    /// requests stale before a panel mutation can be retargeted.
    func noteConsoleMutation() { inventoryRevision += 1 }

    /// `answersCurrentRequest`: the caller has established that this result
    /// answers what Larry just asked and belongs on the main stage (see
    /// `CurrentRequestArrivals`). Defaults to false, so an arrival nobody vouched
    /// for never opens by itself.
    @discardableResult
    func receive(_ result: WorkspaceResult, answersCurrentRequest: Bool = false) -> UUID {
        receive(result, quietly: quietArrivals, answersCurrentRequest: answersCurrentRequest)
    }

    /// Quiet arrivals preserve the reader unless the router has established
    /// the still-active explicit request (Larry's 10-18 foreground exception).
    /// That one answer opens from Conversation or another result; unrelated,
    /// cancelled and superseded completions remain unread with the existing
    /// notice. A supporting-display owner retains its sole renderer. Off:
    /// retain the pre-CC7a presentation behavior.
    @discardableResult
    func receive(_ result: WorkspaceResult, quietly: Bool, answersCurrentRequest: Bool = false) -> UUID {
        if let update = applyAnswerRevision(result.payload) { return update.result.id }
        if let id = reuseExistingIdentity(for: result.payload), result.payload.roadmap != nil {
            _ = refreshRoadmap(id, payload: result.payload)
            return id
        }
        if let id = reuseExistingIdentity(for: result.payload),
           let index = results.firstIndex(where: { $0.id == id }) {
            // Keep identity and all app-owned reader state, including the
            // original card position/age. Invalid cache metadata may still
            // replace a legacy weather body safely under its public key.
            if activeID != id && !result.payload.hasSameAnswerContent(as: results[index].payload) {
                updatedIDs.insert(id)
            }
            results[index] = WorkspaceResult(payload: result.payload, id: id,
                                             receivedAt: results[index].receivedAt)
            inventoryRevision += 1
            arrangeWeatherArrival(id, answersCurrentRequest: answersCurrentRequest)
            return id
        }
        guard !results.contains(where: { $0.id == result.id }) else { return result.id }
        results.append(result)
        inventoryRevision += 1
        if quietly {
            hasReceivedResult = true
            if answersCurrentRequest && canOpenRequestedAnswer && supportingContent != .result(result.id) {
                select(result.id)
            } else {
                if activeID == nil { activeID = result.id }
                unreadIDs.insert(result.id)
                if !showsConversation { arrivalNoticeID = result.id }
            }
            trimHistory()
            return result.id
        }
        if !hasReceivedResult {
            activeID = result.id
            // Opening the graph or returning to conversation can happen
            // before any result arrives. Preserve that explicit choice.
            if hasChosenPresentation {
                unreadIDs.insert(result.id)
            } else {
                showsConversation = false
            }
        } else {
            unreadIDs.insert(result.id)
        }
        hasReceivedResult = true
        trimHistory()
        return result.id
    }

    struct AnswerRevisionUpdate {
        let result: WorkspaceResult
        let applied: Bool
        let contentChanged: Bool
    }

    /// nil means a first arrival; an ignored replay is still consumed. The
    /// identity/revision envelope remains authoritative even without a layout.
    @discardableResult
    func applyAnswerRevision(_ payload: DisplayPayload) -> AnswerRevisionUpdate? {
        guard let answer = payload.answerID, let revision = payload.answerRevision,
              let index = results.firstIndex(where: { $0.payload.answerID == answer }) else { return nil }
        let old = results[index]
        guard revision > (old.payload.answerRevision ?? 0) else {
            return AnswerRevisionUpdate(result: old, applied: false, contentChanged: false)
        }
        let changed = !payload.hasSameAnswerContent(as: old.payload)
        let replacement = WorkspaceResult(payload: payload, id: old.id,
            receivedAt: old.receivedAt, roadmapFilter: old.roadmapFilter)
        results[index] = replacement
        if changed && activeID != old.id { updatedIDs.insert(old.id) }
        inventoryRevision += 1
        return AnswerRevisionUpdate(result: replacement, applied: true, contentChanged: changed)
    }

    /// The router uses this before creating display/thread references, so an
    /// upsert cannot leave those references pointing at a discarded new UUID.
    func reuseExistingIdentity(for payload: DisplayPayload) -> UUID? {
        if let answer = payload.answerID, let result = results.first(where: { $0.payload.answerID == answer }) {
            return result.id
        }
        if let roadmap = payload.roadmap, !payload.isProtectedLocal {
            let matches = results.filter { !$0.payload.isProtectedLocal && $0.payload.roadmap?.provenance.repositoryID == roadmap.provenance.repositoryID && $0.payload.roadmap?.provenance.path == roadmap.provenance.path }
            return matches.count == 1 ? matches.first?.id : nil
        }
        guard Self.isPublicWeatherIdentity(payload), let key = payload.subjectKey else { return nil }
        let matches = results.filter {
            Self.isPublicWeatherIdentity($0.payload) && $0.payload.subjectKey == key
                // A fresh approved payload may upgrade a legacy identity;
                // absent policy cannot downgrade an explicitly public one.
                && ($0.payload.dataPolicy != "approved_external" || payload.dataPolicy == "approved_external")
        }
        return matches.count == 1 ? matches.first?.id : nil
    }

    private static func isPublicWeatherIdentity(_ payload: DisplayPayload) -> Bool {
        guard !payload.isProtectedLocal, let key = payload.subjectKey,
              key.hasPrefix("weather:"), !key.isEmpty, key.unicodeScalars.count <= 200 else { return false }
        return payload.kind == "weather" || ["weather_report", "local_weather", "get_weather", "get_weather_radar"]
            .contains(payload.tool ?? "")
    }

    /// Store-owned cache lookup. Neither inventory timestamps nor a replay
    /// extend its TTL. Closed/evicted UUIDs are unsafe stale targets, not an
    /// invitation to silently fetch another result.
    func queryWeatherReuse(target: UUID, subjectKey: String, tool: String, days: Int,
                           units: String, now: Date, ordinaryTurn: Bool,
                           answersCurrentRequest: Bool = false) -> WeatherReuseReply {
        guard ordinaryTurn else { return .refused("protected_turn") }
        guard !subjectKey.isEmpty, subjectKey.unicodeScalars.count <= 200,
              ["local_weather", "get_weather", "get_weather_radar"].contains(tool),
              (1...7).contains(days), ["metric", "imperial"].contains(units),
              now.timeIntervalSince1970.isFinite else { return .refused("invalid_request") }
        guard let result = results.first(where: { $0.id == target }) else { return .refused("result_unavailable") }
        guard !result.payload.isProtectedLocal else { return .refused("protected_result") }
        guard Self.isPublicWeatherIdentity(result.payload), result.payload.subjectKey == subjectKey else {
            return .refused("stale_selection")
        }
        guard results.filter({ Self.isPublicWeatherIdentity($0.payload) && $0.payload.subjectKey == subjectKey }).count == 1 else {
            return .refused("ambiguous_result")
        }
        // Nil policy is legacy display permission, not a public-cache claim.
        guard result.payload.dataPolicy == "approved_external" else { return .miss("cache_missing") }
        guard let source = result.payload.weatherSource, let ts = result.payload.ts,
              let expiry = result.payload.freshUntil, ts.isFinite, expiry.isFinite,
              expiry >= ts, expiry <= ts + 900 else { return .miss("cache_missing") }
        guard ts <= now.timeIntervalSince1970 else { return .refused("invalid_request") }
        guard expiry > now.timeIntervalSince1970 else { return .miss("cache_expired") }
        guard Self.weatherSourceIsComplete(source, tool: tool, days: days, units: units) else {
            return .miss("cache_incomplete")
        }
        if answersCurrentRequest || activeID != target || showsConversation {
            arrangeWeatherArrival(target, answersCurrentRequest: answersCurrentRequest)
        }
        return .hit(source: source, ts: ts, freshUntil: expiry, revision: inventoryRevision)
    }

    static func weatherSourceIsComplete(_ source: JSONValue, tool: String, days: Int, units: String) -> Bool {
        if tool == "get_weather_radar" {
            guard let radar = source["radar"]?.objectValue,
                  !Self.weatherSourceHasError(radar["error"]), radar["ok"] != .bool(false),
                  let tiles = radar["tiles"]?.arrayValue, !tiles.isEmpty else { return false }
            return tiles.allSatisfy { $0.stringValue?.isEmpty == false }
        }
        guard let weather = source["weather"]?.objectValue,
              !Self.weatherSourceHasError(weather["error"]), weather["ok"] != .bool(false),
              weather["units"]?.stringValue == units,
              let current = weather["current"]?.objectValue, !current.isEmpty,
              let daily = weather["daily"]?.arrayValue, daily.count >= days else { return false }
        return daily.prefix(days).allSatisfy { $0.objectValue != nil }
    }

    /// Match the original tool/bridge's JSON error truthiness; an empty
    /// optional error field is not itself a reported provider failure.
    private static func weatherSourceHasError(_ value: JSONValue?) -> Bool {
        guard let value else { return false }
        switch value {
        case .null: return false
        case .bool(let flag): return flag
        case .number(let number): return number != 0
        case .string(let text): return !text.isEmpty
        case .array(let values): return !values.isEmpty
        case .object(let fields): return !fields.isEmpty
        }
    }

    private func arrangeWeatherArrival(_ id: UUID, answersCurrentRequest: Bool) {
        hasReceivedResult = true
        // A supporting display owns its sole renderer until the router's
        // confirmed yield path releases it. Never open a duplicate here.
        if answersCurrentRequest && canOpenRequestedAnswer && supportingContent != .result(id) {
            select(id)
        } else {
            unreadIDs.insert(id)
            if !showsConversation { arrivalNoticeID = id }
            inventoryRevision += 1
        }
    }

    /// The approved exception covers Conversation and reading another
    /// result. Independent Atlas/Skills/Workflow navigation keeps its owner.
    private var canOpenRequestedAnswer: Bool {
        !showsAtlas && !showsSkills && !showsWorkflows && !showsMemoryGraph
    }

    func select(_ id: UUID) {
        guard results.contains(where: { $0.id == id }) else { return }
        if comparisonID == id { comparisonID = activeID }
        activeID = id
        showsAtlas = false
        showsSkills = false
        showsWorkflows = false
        showsConversation = false
        showsMemoryGraph = false
        unreadIDs.remove(id)
        updatedIDs.remove(id)
        if arrivalNoticeID == id { arrivalNoticeID = nil }
        inventoryRevision += 1
    }

    /// A stage reports whether it shows the conversation thread.
    func setQuietArrivals(_ on: Bool, owner: UUID) {
        quietArrivalOwners[owner] = on
        quietArrivals = quietArrivalOwners.values.contains(true)
    }

    /// A stage that leaves the screen withdraws only its own report.
    func releaseQuietArrivals(owner: UUID) {
        quietArrivalOwners.removeValue(forKey: owner)
        quietArrivals = quietArrivalOwners.values.contains(true)
    }

    /// "Dismiss" on the arrival notice. The result stays unread in the
    /// thread and the Results menu.
    func dismissArrivalNotice() { arrivalNoticeID = nil }

    /// The other display confirmed it is showing this result, so it is read
    /// and needs no "New" line here. The main selection does not change.
    func noteShownOnDisplay(_ id: UUID) {
        guard results.contains(where: { $0.id == id }) else { return }
        unreadIDs.remove(id)
        updatedIDs.remove(id)
        if arrivalNoticeID == id { arrivalNoticeID = nil }
    }

    @discardableResult
    func selectAdjacentResult(step: Int) -> Bool {
        let cards = carouselResults
        guard let front = carouselFrontResult,
              let index = cards.firstIndex(where: { $0.id == front.id }) else { return false }
        // Do not wrap or clamp a multi-step request to an unrelated card.
        let (next, overflow) = index.addingReportingOverflow(step)
        guard !overflow, cards.indices.contains(next), next != index else { return false }
        select(cards[next].id)
        return true
    }

    func returnToConversation() {
        hasChosenPresentation = true
        showsAtlas = false
        showsSkills = false
        showsWorkflows = false
        showsMemoryGraph = false
        showsConversation = true
        // The new result's card is in the thread now; the notice is done.
        arrivalNoticeID = nil
        inventoryRevision += 1
    }
    func openMemoryGraph() {
        hasChosenPresentation = true
        showsMemoryGraph = true
        showsAtlas = false
        showsSkills = false
        showsWorkflows = false
        showsConversation = false
        inventoryRevision += 1
    }
    func openAtlas() {
        hasChosenPresentation = true
        showsAtlas = true
        showsSkills = false
        showsWorkflows = false
        showsMemoryGraph = false
        showsConversation = false
        inventoryRevision += 1
    }

    /// MORTIMER_WORKFLOW_VIEWER_PLAN.md — view_set mode "workflows".
    func openWorkflows() {
        hasChosenPresentation = true
        showsWorkflows = true
        showsAtlas = false
        showsSkills = false
        showsMemoryGraph = false
        showsConversation = false
        inventoryRevision += 1
    }

    func returnToWorkspace() {
        hasChosenPresentation = true
        showsAtlas = false
        showsSkills = false
        showsWorkflows = false
        showsMemoryGraph = false
        showsConversation = false
        inventoryRevision += 1
    }

    func openSkills() {
        hasChosenPresentation = true
        showsSkills = true
        showsWorkflows = false
        showsAtlas = false
        showsMemoryGraph = false
        showsConversation = false
        inventoryRevision += 1
    }

    /// Returns a transferred skill detail to the main Skills workspace and
    /// releases the supporting stage's pointer to it.
    func returnSkillDetailsToMain() {
        guard case .some(.skillDetail(_)) = supportingContent else { return }
        supportingContent = nil
        openSkills()
    }

    @discardableResult
    func sendToDisplay(_ content: SupportingDisplayContent) -> Bool {
        if case .result(let id) = content {
            guard let result = results.first(where: { $0.id == id }),
                  !result.payload.isProtectedLocal else { return false }
        }
        supportingContent = content
        trimHistory()
        return true
    }

    func showOriginalDisplayPanels() { supportingContent = nil; trimHistory() }
    var supportingResult: WorkspaceResult? {
        guard case .result(let id) = supportingContent else { return nil }
        return results.first { $0.id == id }
    }

    func presentation(for result: WorkspaceResult) -> WorkspaceResultPresentation {
        if let existing = presentations[result.id] { return existing }
        let state = WorkspaceResultPresentation(hasConnections: MemoryGraphSource.imageURL(result.payload) != nil)
        presentations[result.id] = state
        return state
    }

    func graphStore(for result: WorkspaceResult, url: URL) -> MemoryGraphStore {
        if let existing = resultGraphs[result.id] { return existing }
        let store = MemoryGraphStore(query: MemoryGraphSource.query(url))
        resultGraphs[result.id] = store
        return store
    }

    @discardableResult
    func pin(_ id: UUID) -> Bool {
        guard results.contains(where: { $0.id == id }) else { return false }
        guard pinnedIDs.contains(id) || pinnedIDs.count < pinLimit else { return false }
        // Codex boundary 3 (CX-15): pinning renumbers Recents, so a voice
        // request built on the old numbers must be stale.
        if pinnedIDs.insert(id).inserted { inventoryRevision += 1 }
        return true
    }

    func unpin(_ id: UUID) {
        if pinnedIDs.remove(id) != nil { inventoryRevision += 1 }
        trimHistory()
    }

    @discardableResult
    func compare(with id: UUID?) -> Bool {
        guard let id else {
            comparisonID = nil
            comparisonSide = .a
            trimHistory()
            inventoryRevision += 1
            return true
        }
        guard activeID != nil, id != activeID,
              results.contains(where: { $0.id == id }) else { return false }
        comparisonID = id
        unreadIDs.remove(id)
        updatedIDs.remove(id)
        showsConversation = false
        showsMemoryGraph = false
        showsWorkflows = false   // the comparison must be visible
        inventoryRevision += 1
        return true
    }

    /// Select which member of a comparison receives the active reader focus.
    /// This is presentation state only; both result identities remain stable.
    @discardableResult
    func setComparisonSide(_ side: WorkspaceComparisonSide) -> Bool {
        guard comparisonID != nil else { return false }
        guard comparisonSide != side else { return true }
        comparisonSide = side
        inventoryRevision += 1
        return true
    }

    /// Shared scroll mutation used by pointer and voice paths. The renderer
    /// reports its real offset back through `rememberScroll`; voice commands
    /// use a bounded viewport step and never mutate result content.
    @discardableResult
    func scrollResult(_ id: UUID, direction: String, viewport: Double = 800) -> Bool {
        guard results.contains(where: { $0.id == id }), viewport.isFinite, viewport > 0 else { return false }
        let step = viewport * 0.8
        let current = scrollOffsets[id] ?? 0
        switch direction {
        case "up": scrollOffsets[id] = max(0, current - step)
        case "down": scrollOffsets[id] = current + step
        case "top": scrollOffsets[id] = 0
        case "bottom": scrollOffsets[id] = max(current, 1_000_000)
        default: return false
        }
        inventoryRevision += 1
        return true
    }

    @discardableResult
    func selectSource(_ index: Int, for id: UUID) -> Bool {
        guard let result = results.first(where: { $0.id == id }),
              let links = result.payload.links, links.indices.contains(index) else { return false }
        presentation(for: result).selectedSource = index
        inventoryRevision += 1
        return true
    }

    @discardableResult
    func selectImage(_ index: Int, for id: UUID) -> Bool {
        guard let result = results.first(where: { $0.id == id }),
              let images = result.payload.images, images.indices.contains(index) else { return false }
        presentation(for: result).selectedImage = index
        inventoryRevision += 1
        return true
    }

    @discardableResult
    func setSourceInspector(_ open: Bool, for id: UUID) -> Bool {
        guard let result = results.first(where: { $0.id == id }) else { return false }
        presentation(for: result).showsInspector = open
        inventoryRevision += 1
        return true
    }

    @discardableResult
    func markSourceOpened(_ index: Int, for id: UUID) -> URL? {
        guard let result = results.first(where: { $0.id == id }),
              let links = result.payload.links, links.indices.contains(index),
              let url = WorkspaceResultExport.sourceURL(links[index].url) else { return nil }
        presentation(for: result).openedSource = index
        inventoryRevision += 1
        return url
    }

    func rememberScroll(_ offset: Double, for id: UUID) {
        guard offset.isFinite, results.contains(where: { $0.id == id }) else { return }
        scrollOffsets[id] = max(0, offset)
    }

    func close(_ id: UUID) {
        guard let index = results.firstIndex(where: { $0.id == id }) else { return }
        remove(id)
        inventoryRevision += 1
        if activeID == id {
            activeID = comparisonID ?? (results.isEmpty ? nil : results[min(index, results.count - 1)].id)
            comparisonID = nil
        }
        if comparisonID == id { comparisonID = nil }
        // Standalone views stay selected when the last result tab closes;
        // closing a result says nothing about the selected view.
        if activeID == nil && !showsMemoryGraph && !showsWorkflows &&
            !showsSkills && !showsAtlas {
            showsConversation = true
        }
    }

    private func remove(_ id: UUID) {
        if supportingContent == .result(id) { supportingContent = nil }
        if arrivalNoticeID == id { arrivalNoticeID = nil }
        presentations.removeValue(forKey: id)
        resultGraphs.removeValue(forKey: id)?.cancel()
        results.removeAll { $0.id == id }
        roadmapExpanded.removeValue(forKey: id)
        roadmapRefreshStatus.removeValue(forKey: id)
        pinnedIDs.remove(id)
        unreadIDs.remove(id)
        updatedIDs.remove(id)
        scrollOffsets.removeValue(forKey: id)
    }

    private func trimHistory() {
        // Pins and the two panes are protected, with explicit finite bounds.
        // Retain historyLimit other results so reading never evicts a pane.
        let protected = pinnedIDs.union([activeID, comparisonID, supportingResult?.id].compactMap { $0 })
        let ordinary = results.filter { !protected.contains($0.id) }
        for result in ordinary.prefix(max(0, ordinary.count - historyLimit)) { remove(result.id) }
    }
}
