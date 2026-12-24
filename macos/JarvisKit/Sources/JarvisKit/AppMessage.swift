import Foundation

// MARK: - AppMessage (§3 N7)

/// The ten payload shapes the bot's data channel emits, plus `.unknown`
/// so an older client never loses a newer bot's message. Field types are
/// Swift; optionality mirrors the JSON exactly (`?` = the emitter can
/// omit it or send `null`).
public enum AppMessage: Sendable, Equatable {
    case agentWorking(AgentWorking)
    case agentDone(AgentDone)
    case agentTool(AgentTool)
    case agentActivity(AgentActivity)
    case display(DisplayPayload)
    case ui(UICommand)
    case voiceCatalog(VoiceCatalog)
    case voiceCurrent(String)
    case voiceRoutes(VoiceRoutes)
    case speakerGate(SpeakerGate)
    case capability([CapabilityAgent])
    case consoleHello(ConsoleHello)
    case consoleRequest(ConsoleRequest)
    case consoleResult(ConsoleResult)
    case turnResult(TurnResult)
    case approvalPending(ApprovalPending)
    case approvalSettled(ApprovalSettled)
    case approvalResult(ApprovalResult)
    case inputAccept(InputAccept)
    case inputAck(InputAck)
    case inputReady(InputReady)
    case inputStatus(InputStatus)
    case inputOffer(InputOffer)
    case inputConsent(InputConsent)
    case locationRequest(LocationRequest)
    case unknown(type: String, raw: [String: JSONValue])
}

extension AppMessage: CustomDebugStringConvertible {
    /// N2 — MortimerHost's scrolling debug List is fed this verbatim, one
    /// line per decoded message.
    public var debugDescription: String {
        switch self {
        case .agentWorking(let w): return "agentWorking(\(w.name ?? "?"), task: \(w.task))"
        case .agentDone(let d): return "agentDone(\(d.name ?? "?"), ok: \(d.ok), detail: \(d.detail))"
        case .agentTool(let t): return "agentTool(\(t.name ?? "?"), tool: \(t.tool ?? "?"))"
        case .agentActivity(let a): return "agentActivity(\(a.tool), ok: \(a.ok), \(a.latencyMs)ms)"
        case .display(let p): return "display(kind: \(p.kind ?? "?"), surface: \(p.surface.rawValue))"
        case .ui(let c): return "ui(action: \(c.action), tab: \(c.tab ?? "-"))"
        case .voiceCatalog(let c): return "voiceCatalog(\(c.voices.count) voices, current: \(c.current ?? "-"))"
        case .voiceCurrent(let v): return "voiceCurrent(\(v))"
        case .voiceRoutes(let r):
            return "voiceRoutes(hearing: \(r.hearing.place.rawValue), thinking: \(r.thinking.place.rawValue), voice: \(r.voice.place.rawValue))"
        // String.init is ambiguous against Double? here (many overloads);
        // the explicit closure picks String(Double) and compiles.
        case .speakerGate(let g): return "speakerGate(verdict: \(g.verdict), score: \(g.score.map { String($0) } ?? "nil"))"
        case .capability(let agents): return "capability(\(agents.count) agents)"
        case .consoleRequest(let request): return "consoleRequest(\(request.action.rawValue))"
        case .consoleHello(let hello): return "consoleHello(\(hello.actions.count) actions)"
        case .consoleResult(let result): return "consoleResult(\(result.status), code: \(result.code))"
        case .turnResult(let result): return "turnResult(\(result.status), code: \(result.code))"
        // C7a: ids and states only; the summary never reaches the debug log.
        case .approvalPending(let pending): return "approvalPending(\(pending.approvalID.uuidString), \(pending.agent)/\(pending.tool))"
        case .approvalSettled(let settled): return "approvalSettled(\(settled.approvalID.uuidString), \(settled.state))"
        case .approvalResult(let result): return "approvalResult(\(result.status), code: \(result.code))"
        case .inputAccept(let accept): return "inputAccept(\(accept.transferID.uuidString))"
        case .inputAck(let ack): return "inputAck(\(ack.attachmentID.uuidString), sequence: \(ack.sequence))"
        case .inputReady(let ready): return "inputReady(\(ready.batchID.uuidString))"
        case .inputStatus(let status): return "inputStatus(\(status.status), code: \(status.code))"
        case .inputOffer(let offer): return "inputOffer(\(offer.batchID.uuidString))"
        case .inputConsent(let consent): return "inputConsent(\(consent.batchID.uuidString), approved: \(consent.approved))"
        case .locationRequest(let request): return "locationRequest(\(request.requestID))"
        case .unknown(let type, _): return "unknown(type: \(type))"
        }
    }
}

// MARK: - Payload members

public struct AgentWorking: Sendable, Equatable, Decodable {
    public let name: String?
    public let displayName: String?
    public let runId: String?
    public let task: String
    public let model: String?
    public let modelFallback: Bool
    public let modelUnusable: Bool
    public let modelUnusableDetail: String
    enum CodingKeys: String, CodingKey {
        case name, displayName = "display_name", runId = "run_id", task, model
        case modelFallback = "model_fallback", modelUnusable = "model_unusable"
        case modelUnusableDetail = "model_unusable_detail"
    }
    public init(from d: Decoder) throws {
        let c = try d.container(keyedBy: CodingKeys.self)
        name = try c.decodeIfPresent(String.self, forKey: .name)
        displayName = try c.decodeIfPresent(String.self, forKey: .displayName)
        runId = try c.decodeIfPresent(String.self, forKey: .runId)
        task = try c.decodeIfPresent(String.self, forKey: .task) ?? ""
        model = try c.decodeIfPresent(String.self, forKey: .model)
        modelFallback = try c.decodeIfPresent(Bool.self, forKey: .modelFallback) ?? false
        modelUnusable = try c.decodeIfPresent(Bool.self, forKey: .modelUnusable) ?? false
        modelUnusableDetail = try c.decodeIfPresent(String.self, forKey: .modelUnusableDetail) ?? ""
    }
}

/// The worked example (review F8): every non-optional scalar decodes with
/// decodeIfPresent and a stated default rather than throwing on a
/// missing key, because §7 tests older emitters that omit fields.
public struct AgentDone: Sendable, Equatable, Decodable {
    public let name: String?
    public let runId: String?
    public let displayName: String?
    public let ok: Bool
    public let detail: String
    enum CodingKeys: String, CodingKey { case name, runId = "run_id", displayName = "display_name", ok, detail }
    public init(from d: Decoder) throws {
        let c = try d.container(keyedBy: CodingKeys.self)
        name       = try c.decodeIfPresent(String.self, forKey: .name)
        runId      = try c.decodeIfPresent(String.self, forKey: .runId)
        displayName = try c.decodeIfPresent(String.self, forKey: .displayName)
        ok         = try c.decodeIfPresent(Bool.self, forKey: .ok) ?? true       // agentRuns.ts:362
        detail     = try c.decodeIfPresent(String.self, forKey: .detail) ?? ""   // clamp is server-side
    }
}

public struct AgentTool: Sendable, Equatable, Decodable {
    public let name: String?
    public let runId: String?
    public let displayName: String?
    public let tool: String?
    enum CodingKeys: String, CodingKey { case name, runId = "run_id", displayName = "display_name", tool }
    public init(from d: Decoder) throws {
        let c = try d.container(keyedBy: CodingKeys.self)
        name = try c.decodeIfPresent(String.self, forKey: .name)
        runId = try c.decodeIfPresent(String.self, forKey: .runId)
        displayName = try c.decodeIfPresent(String.self, forKey: .displayName)
        tool = try c.decodeIfPresent(String.self, forKey: .tool)
    }
}

public struct AgentActivity: Sendable, Equatable, Decodable {
    public let name: String?
    public let runId: String?
    public let tool: String
    public let ok: Bool
    public let latencyMs: Int
    /// Present only when `tool` is `selfedit_start` or `selfedit_status`
    /// (pipeline.py:206-211).
    public let plannerModel: String?
    enum CodingKeys: String, CodingKey {
        case name, runId = "run_id", tool, ok, latencyMs = "latency_ms", plannerModel = "planner_model"
    }
    public init(from d: Decoder) throws {
        let c = try d.container(keyedBy: CodingKeys.self)
        name = try c.decodeIfPresent(String.self, forKey: .name)
        runId = try c.decodeIfPresent(String.self, forKey: .runId)
        tool = try c.decodeIfPresent(String.self, forKey: .tool) ?? ""
        ok = try c.decodeIfPresent(Bool.self, forKey: .ok) ?? false
        latencyMs = try c.decodeIfPresent(Int.self, forKey: .latencyMs) ?? 0
        plannerModel = try c.decodeIfPresent(String.self, forKey: .plannerModel)
    }
}

public enum DisplaySurface: String, Sendable, Equatable {
    case drawer, window
}

public struct DisplayLink: Sendable, Equatable, Codable {
    public let label: String?
    public let url: String
}

/// Complete source-derived roadmap. Unknown prose remains in card details;
/// malformed snapshots fail as a whole rather than dropping later cards.
public struct RoadmapSnapshot: Codable, Sendable, Equatable {
    public struct Provenance: Codable, Sendable, Equatable {
        public let path: String
        public let repositoryID: String
        public let revision: String?
        public let sha256: String
        public let readAt: String
        public let dirty: Bool?
        public let sourceKind: String
        enum CodingKeys: String, CodingKey {
            case path, revision, sha256, dirty
            case readAt = "read_at", sourceKind = "source_kind", repositoryID = "repository_id"
        }
    }
    public struct ChecklistItem: Codable, Sendable, Equatable {
        public let text: String
        public let checked: Bool
        public let section: String
    }
    public struct Card: Codable, Sendable, Equatable, Identifiable {
        public let id: String
        public let title: String
        public let status: String
        public let lifecycle: String
        public let owner: String
        public let fields: [String: String]
        public let details: String
        public let checklist: [ChecklistItem]
    }
    public struct Log: Codable, Sendable, Equatable {
        public let path: String
        public let date: String
        public let rows: [String]
        public let sha256: String
        public let title: String
    }
    public let schema: String
    public let provenance: Provenance
    public let cards: [Card]
    public let logs: [Log]
    public let issues: [String]

    public var isValid: Bool {
        let states: Set<String> = ["proposed", "claimed", "in-progress", "review", "landed", "accepted", "blocked", "parked", "unclassified"]
        func matches(_ value: String, _ pattern: String) -> Bool {
            value.range(of: pattern, options: .regularExpression) != nil
        }
        func validDay(_ value: String) -> Bool {
            let formatter = DateFormatter()
            formatter.locale = Locale(identifier: "en_US_POSIX")
            formatter.timeZone = TimeZone(secondsFromGMT: 0)
            formatter.calendar = Calendar(identifier: .gregorian)
            formatter.dateFormat = "yyyy-MM-dd"
            formatter.isLenient = false
            guard let date = formatter.date(from: value) else { return false }
            return formatter.string(from: date) == value
        }
        guard schema == "mortimer.roadmap.v1", provenance.path == "ROADMAP.md",
              provenance.sourceKind == "local_checkout",
              matches(provenance.sha256, "^[a-f0-9]{64}$"),
              matches(provenance.repositoryID, "^[a-f0-9]{64}$"),
              provenance.revision.map({ matches($0, "^(?:[a-f0-9]{40}|[a-f0-9]{64})$") }) ?? true,
              Set(cards.map(\.id)).count == cards.count,
              cards.allSatisfy({ matches($0.id, "^WS-[0-9]+$") && states.contains($0.lifecycle) }),
              Set(logs.map(\.path)).count == logs.count,
              logs.allSatisfy({ log in
                  matches(log.path, "^docs/roadmap-log/[^/]+\\.md$")
                  && !log.path.contains("\u{0000}")
                  && matches(log.sha256, "^[a-f0-9]{64}$")
                  && validDay(log.date) && !log.rows.isEmpty
                  && log.rows.allSatisfy({ matches($0, "^WS-[0-9]+$") })
              }),
              let data = try? JSONEncoder().encode(self), data.count <= 1024 * 1024 else { return false }
        let timestamp = ISO8601DateFormatter()
        timestamp.formatOptions = [.withInternetDateTime, .withFractionalSeconds]
        if timestamp.date(from: provenance.readAt) != nil { return true }
        timestamp.formatOptions = [.withInternetDateTime]
        return timestamp.date(from: provenance.readAt) != nil
    }
}

public struct DisplayPayload: Sendable, Equatable, Decodable {
    public let kind: String?
    public let title: String?
    public let body: String?
    public let images: [String]?
    public let basemapImages: [String]?
    public let links: [DisplayLink]?
    public let agent: String?
    /// Agent run that produced this payload. Used only for presentation
    /// grouping; it is never treated as content identity.
    public let runID: String?
    /// Host-issued foreground request identity; never content/cache identity.
    public let originRequestID: UUID?
    public let answerID: UUID?
    public let answerRevision: Int?
    public let layout: ComposedAnswerLayout?
    /// Epoch SECONDS, not ms (displayResults.ts:28).
    public let ts: Double?
    /// Absent/unrecognised -> .drawer (display.py:60-92, App.tsx:238-240).
    public var surface: DisplaySurface
    public let tool: String?
    public let commands: [String]?
    public let note: String?
    public let expectOutput: Bool?
    /// Clipboard text — must never be persisted (displayResults.ts:42-45).
    public let content: String?
    public let chars: Int?
    public let truncated: Bool?
    /// A protected/local-only result is visible in the native app but must
    /// not be copied, shared, exported, or forwarded to the voice supervisor.
    public let dataPolicy: String?
    public let opaqueRef: String?
    /// WS-15 PR 2: the weather card's structured view (kind "weather").
    /// Lenient: nil when absent, malformed or of an unknown schema, so the
    /// markdown body still renders.
    public let weather: WeatherCard?
    /// WS-13 P3m: the mail brief card (kind "brief"). Lenient like `weather`:
    /// nil when absent, malformed or of an unknown version, so the fixed host
    /// body still renders. Every string in it is literal text, never Markdown.
    public let brief: BriefCard?
    public let roadmap: RoadmapSnapshot?
    public let roadmapTimezone: String?
    /// CC7a.4: exact content identity and original fetch expiry. Invalid
    /// cache metadata never prevents the existing display body rendering.
    public let subjectKey: String?
    public let freshUntil: Double?
    /// Public source JSON retained only in the native in-memory workspace.
    /// This is never part of the voice inventory or a persistent cache.
    public let weatherSource: JSONValue?
    public var isProtectedLocal: Bool {
        guard let dataPolicy else { return false }
        return dataPolicy != "approved_external"
    }

    enum CodingKeys: String, CodingKey {
        case kind, title, body, images
        case basemapImages = "basemap_images"
        case links, agent, runID = "run_id", ts, surface, tool, commands, note
        case originRequestID = "origin_request_id"
        case answerID = "answer_id", answerRevision = "answer_revision", layout
        case expectOutput = "expect_output"
        case content, chars, truncated
        case dataPolicy = "data_policy", opaqueRef = "opaque_ref"
        case weather, brief, roadmap
        case roadmapTimezone = "roadmap_timezone"
        case subjectKey = "subject_key", freshUntil = "fresh_until"
        case weatherSource = "weather_source"
    }

    public init(from d: Decoder) throws {
        let c = try d.container(keyedBy: CodingKeys.self)
        kind = try c.decodeIfPresent(String.self, forKey: .kind)
        title = try c.decodeIfPresent(String.self, forKey: .title)
        body = try c.decodeIfPresent(String.self, forKey: .body)
        images = try c.decodeIfPresent([String].self, forKey: .images)
        basemapImages = try c.decodeIfPresent([String].self, forKey: .basemapImages)
        links = try c.decodeIfPresent([DisplayLink].self, forKey: .links)
        agent = try c.decodeIfPresent(String.self, forKey: .agent)
        runID = try c.decodeIfPresent(String.self, forKey: .runID)
        // Invalid/legacy provenance may render as a card but cannot focus it.
        originRequestID = try? c.decodeIfPresent(UUID.self, forKey: .originRequestID)
        ts = try c.decodeIfPresent(Double.self, forKey: .ts)
        // Two decoder rules (§3 N7): unrecognised keys (incl. a nested
        // "type") are ignored by construction (Codable only reads the
        // keys it declares); surface defaults to .drawer for nil/unknown.
        let rawSurface = try c.decodeIfPresent(String.self, forKey: .surface)
        surface = DisplaySurface(rawValue: rawSurface ?? "") ?? .drawer
        tool = try c.decodeIfPresent(String.self, forKey: .tool)
        commands = try c.decodeIfPresent([String].self, forKey: .commands)
        note = try c.decodeIfPresent(String.self, forKey: .note)
        expectOutput = try c.decodeIfPresent(Bool.self, forKey: .expectOutput)
        content = try c.decodeIfPresent(String.self, forKey: .content)
        chars = try c.decodeIfPresent(Int.self, forKey: .chars)
        truncated = try c.decodeIfPresent(Bool.self, forKey: .truncated)
        dataPolicy = try c.decodeIfPresent(String.self, forKey: .dataPolicy)
        opaqueRef = try c.decodeIfPresent(String.self, forKey: .opaqueRef)
        let decodedID = try? c.decodeIfPresent(UUID.self, forKey: .answerID)
        let decodedRevision = try? c.decodeIfPresent(Int.self, forKey: .answerRevision)
        if let decodedID, let decodedRevision, decodedRevision > 0 {
            answerID = decodedID; answerRevision = decodedRevision
        } else {
            answerID = nil; answerRevision = nil
        }
        let candidate = try? c.decodeIfPresent(ComposedAnswerLayout.self, forKey: .layout)
        // Console replies already enforce this ceiling; ordinary display events
        // reach this decoder directly. Oversize composed structure must not
        // discard the envelope identity or the existing legacy presentation.
        let withinDisplayBudget: Bool
        if candidate != nil, let raw = try? JSONValue(from: d) {
            let encoder = JSONEncoder()
            encoder.outputFormatting = [.withoutEscapingSlashes]
            withinDisplayBudget = (try? encoder.encode(raw).count).map { $0 <= 1200 * 1024 } ?? false
        } else {
            withinDisplayBudget = false
        }
        if withinDisplayBudget, dataPolicy == nil || dataPolicy == "approved_external",
           tool != "read_clipboard", kind != "clipboard", content == nil,
           answerID != nil, candidate?.revision == answerRevision {
            layout = candidate
        } else {
            layout = nil
        }
        weather = (try? c.decodeIfPresent(WeatherCard.self, forKey: .weather)) ?? nil
        brief = (try? c.decodeIfPresent(BriefCard.self, forKey: .brief)) ?? nil
        roadmapTimezone = try? c.decodeIfPresent(String.self, forKey: .roadmapTimezone)
        let roadmapValue = try? c.decodeIfPresent(RoadmapSnapshot.self, forKey: .roadmap)
        roadmap = roadmapValue.flatMap { $0.isValid ? $0 : nil }
        let key = try? c.decodeIfPresent(String.self, forKey: .subjectKey)
        subjectKey = key.flatMap { !$0.isEmpty && $0.unicodeScalars.count <= 200 ? $0 : nil }
        let expiry = try? c.decodeIfPresent(Double.self, forKey: .freshUntil)
        let source = try? c.decodeIfPresent(JSONValue.self, forKey: .weatherSource)
        if subjectKey != nil, let ts, ts.isFinite, let expiry, expiry.isFinite,
           expiry >= ts, expiry <= ts + 900,
           let source, Self.validWeatherSource(source) {
            freshUntil = expiry; weatherSource = source
        } else {
            freshUntil = nil; weatherSource = nil
        }
    }

    /// Compare visible content, not transport timestamps or revision bookkeeping.
    /// Legacy fallback fields remain significant even when a layout is present.
    public func hasSameAnswerContent(as other: Self) -> Bool {
        let sameLayout: Bool
        switch (layout, other.layout) {
        case (nil, nil): sameLayout = true
        case let (left?, right?): sameLayout = left.hasSameContent(as: right)
        default: sameLayout = false
        }
        return sameLayout && kind == other.kind && title == other.title && body == other.body
            && images == other.images && basemapImages == other.basemapImages && links == other.links
            && agent == other.agent && surface == other.surface && tool == other.tool
            && commands == other.commands && note == other.note && expectOutput == other.expectOutput
            && content == other.content && chars == other.chars && truncated == other.truncated
            && dataPolicy == other.dataPolicy && opaqueRef == other.opaqueRef
            && weather == other.weather && brief == other.brief && roadmap == other.roadmap
            && roadmapTimezone == other.roadmapTimezone && subjectKey == other.subjectKey
            && freshUntil == other.freshUntil && weatherSource == other.weatherSource
    }

    private static func validWeatherSource(_ source: JSONValue) -> Bool {
        let encoder = JSONEncoder()
        encoder.outputFormatting = [.withoutEscapingSlashes]
        guard case .object(let fields) = source,
              Set(fields.keys).isSubset(of: ["weather", "radar", "place", "subject_aliases"]),
              let encoded = try? encoder.encode(source), encoded.count <= 16 * 1024 else { return false }
        for key in ["weather", "radar", "place"] {
            if let value = fields[key], value != .null, value.objectValue == nil { return false }
        }
        if let aliases = fields["subject_aliases"] {
            guard let values = aliases.arrayValue, values.count <= 8,
                  values.allSatisfy({ value in
                      guard let text = value.stringValue else { return false }
                      let canonical = text.precomposedStringWithCompatibilityMapping
                          .folding(options: [.caseInsensitive], locale: Locale(identifier: "en_US_POSIX"))
                          .split(whereSeparator: \.isWhitespace).joined(separator: " ")
                      return !text.isEmpty && text.unicodeScalars.count <= 120 && text == canonical
                  }) else { return false }
        }
        return fields["weather"]?.objectValue != nil || fields["radar"]?.objectValue != nil
    }
}

public struct UICommand: Sendable, Equatable, Decodable {
    public let action: String
    public let tab: String?
    /// WS-15 map_zoom_to / map_center: the map's width in miles.
    public let miles: Double?
    /// WS-15 map_center: the place to center on, as the user said it.
    public let place: String?
    enum CodingKeys: String, CodingKey { case action, tab, miles, place }
    public init(from d: Decoder) throws {
        let c = try d.container(keyedBy: CodingKeys.self)
        action = try c.decodeIfPresent(String.self, forKey: .action) ?? ""
        tab = try c.decodeIfPresent(String.self, forKey: .tab)
        miles = try? c.decodeIfPresent(Double.self, forKey: .miles)
        place = try? c.decodeIfPresent(String.self, forKey: .place)
    }
}

public struct Voice: Sendable, Equatable, Decodable {
    public let id: String
    /// The local speech service's voice id for this entry, straight out of
    /// config/voices.yaml (`local_voice`). Nil for a bot that predates the
    /// local voice catalog: its payload has no such key, and still decodes.
    public let localVoice: String?
    public let label: String
    enum CodingKeys: String, CodingKey {
        case id, localVoice = "local_voice", label
    }
    public init(from d: Decoder) throws {
        let c = try d.container(keyedBy: CodingKeys.self)
        id = try c.decodeIfPresent(String.self, forKey: .id) ?? ""
        localVoice = try c.decodeIfPresent(String.self, forKey: .localVoice)
        label = try c.decodeIfPresent(String.self, forKey: .label) ?? ""
    }
}

public struct VoiceCatalog: Sendable, Equatable, Decodable {
    public let voices: [Voice]
    public let current: String?
    enum CodingKeys: String, CodingKey { case voices, current }
    public init(from d: Decoder) throws {
        let c = try d.container(keyedBy: CodingKeys.self)
        voices = try c.decodeIfPresent([Voice].self, forKey: .voices) ?? []
        current = try c.decodeIfPresent(String.self, forKey: .current)
    }
}

/// Where each stage of the voice loop runs, as the bot reports it for this
/// session (jarvis/bot/route_status.py). The bot reads it from the services
/// it built, and sends it on every connect. The orb's ring draws the three
/// parts; the status line shows `summary` when it is news.
public struct VoiceRoutes: Sendable, Equatable, Decodable {
    public enum Place: String, Sendable, Equatable {
        case local, cloud, unknown
    }

    public struct Part: Sendable, Equatable, Decodable {
        public let place: Place
        /// True only when the bot saw a loopback address. A local part on
        /// another machine has `place == .local` and this false.
        public let onThisMac: Bool
        /// Display name ("Deepgram", "Kokoro"); empty when not known.
        public let provider: String
        /// A model or voice id, when there is one.
        public let detail: String?

        public static let unknown = Part(place: .unknown, onThisMac: false, provider: "", detail: nil)

        public init(place: Place, onThisMac: Bool, provider: String, detail: String?) {
            self.place = place
            self.onThisMac = onThisMac && place == .local
            self.provider = provider
            self.detail = detail
        }

        enum CodingKeys: String, CodingKey {
            case place = "where", onThisMac = "on_this_mac", provider, detail
        }

        /// A place this client does not know decodes as `.unknown`, never as
        /// local.
        public init(from d: Decoder) throws {
            let c = try d.container(keyedBy: CodingKeys.self)
            let raw = try c.decodeIfPresent(String.self, forKey: .place) ?? ""
            let decoded = Place(rawValue: raw) ?? .unknown
            let flag = try c.decodeIfPresent(Bool.self, forKey: .onThisMac) ?? false
            place = decoded
            onThisMac = flag && decoded == .local
            provider = try c.decodeIfPresent(String.self, forKey: .provider) ?? ""
            detail = try c.decodeIfPresent(String.self, forKey: .detail)
        }
    }

    public let hearing: Part
    public let thinking: Part
    public let voice: Part
    /// The voice model's short name ("Sonnet 5.5"), shown under the orb. Nil
    /// from a bot that does not send it.
    public let model: String?
    /// The voice being heard ("Jarvis"), shown under the orb. Nil from a bot
    /// that does not send it.
    public let voiceName: String?
    /// "Voice on this Mac · hearing and thinking in the cloud".
    public let summary: String?
    /// The same grouping naming providers, for the hover line.
    public let providers: String?
    /// The long line with models and voices, for the tooltip and VoiceOver.
    public let detail: String?

    public init(hearing: Part, thinking: Part, voice: Part, model: String? = nil,
                voiceName: String? = nil, summary: String? = nil, providers: String? = nil, detail: String? = nil) {
        self.hearing = hearing
        self.thinking = thinking
        self.voice = voice
        self.model = model
        self.voiceName = voiceName
        self.summary = summary
        self.providers = providers
        self.detail = detail
    }

    enum CodingKeys: String, CodingKey {
        case hearing, thinking, voice, model, voiceName = "voice_name", summary, providers, detail
    }

    public init(from d: Decoder) throws {
        let c = try d.container(keyedBy: CodingKeys.self)
        hearing = try c.decodeIfPresent(Part.self, forKey: .hearing) ?? .unknown
        thinking = try c.decodeIfPresent(Part.self, forKey: .thinking) ?? .unknown
        voice = try c.decodeIfPresent(Part.self, forKey: .voice) ?? .unknown
        model = try c.decodeIfPresent(String.self, forKey: .model)
        voiceName = try c.decodeIfPresent(String.self, forKey: .voiceName)
        summary = try c.decodeIfPresent(String.self, forKey: .summary)
        providers = try c.decodeIfPresent(String.self, forKey: .providers)
        detail = try c.decodeIfPresent(String.self, forKey: .detail)
    }

    /// Hearing, thinking, voice: the order the ring draws them, clockwise
    /// from the top.
    public var parts: [Part] { [hearing, thinking, voice] }
}

public struct SpeakerGate: Sendable, Equatable, Decodable {
    /// Always "dropped" today.
    public let verdict: String
    /// nil when speaker_gate.py:339 sends None (no score).
    public let score: Double?
    public let nearThreshold: Bool
    enum CodingKeys: String, CodingKey { case verdict, score, nearThreshold = "near_threshold" }
    public init(from d: Decoder) throws {
        let c = try d.container(keyedBy: CodingKeys.self)
        verdict = try c.decodeIfPresent(String.self, forKey: .verdict) ?? ""
        score = try c.decodeIfPresent(Double.self, forKey: .score)
        nearThreshold = try c.decodeIfPresent(Bool.self, forKey: .nearThreshold) ?? false
    }
}

public struct CapabilityAgent: Sendable, Equatable, Decodable {
    public let name: String
    public let displayName: String
    public let profile: String?
    public let resolvedModel: String?
    public let fallback: Bool
    enum CodingKeys: String, CodingKey {
        case name, displayName = "display_name", profile
        case resolvedModel = "resolved_model", fallback
    }
    public init(from d: Decoder) throws {
        let c = try d.container(keyedBy: CodingKeys.self)
        name = try c.decodeIfPresent(String.self, forKey: .name) ?? ""
        displayName = try c.decodeIfPresent(String.self, forKey: .displayName) ?? ""
        profile = try c.decodeIfPresent(String.self, forKey: .profile)
        resolvedModel = try c.decodeIfPresent(String.self, forKey: .resolvedModel)
        fallback = try c.decodeIfPresent(Bool.self, forKey: .fallback) ?? false
    }
}

/// NOT a typed AppMessage case (§3 N7's "Not an app message"). Client-js
/// *session* state (conversationFeed.ts:28-33). JarvisClient aggregates
/// the live RTVI `user-transcription` and `bot-llm-text` observer messages
/// into this transcript. Those observer events remain `.unknown` messages;
/// this value is the client-side transcript projection used by captions and
/// the existing response/results router.
public struct ConversationEntry: Sendable, Equatable, Codable, Identifiable {
    public let id: String
    public let role: String   // "user" | "assistant"
    public let createdAt: Double
    public let text: String
}

/// Decodes pipecat's RTVI transcription frames
/// (pipecat/processors/frameworks/rtvi/models.py:444 user-transcription,
/// :511 bot-transcription) into a ConversationEntry. Unit-tested for
/// shape only (§7.8) — this bot emits neither today, so there is no
/// end-to-end test and none should be added (it would silently pass by
/// never running).
public enum RTVITranscription {
    struct Wire: Decodable {
        let text: String?
        let userId: String?
        let timestamp: String?
        let final: Bool?
        enum CodingKeys: String, CodingKey {
            case text, userId = "user_id", timestamp, final
        }
    }

    public static func decodeUserTranscription(from data: Data) throws -> ConversationEntry {
        let w = try JSONDecoder().decode(Wire.self, from: data)
        return ConversationEntry(
            id: UUID().uuidString,
            role: "user",
            createdAt: Date().timeIntervalSince1970,
            text: w.text ?? ""
        )
    }

    public static func decodeBotTranscription(from data: Data) throws -> ConversationEntry {
        let w = try JSONDecoder().decode(Wire.self, from: data)
        return ConversationEntry(
            id: UUID().uuidString,
            role: "assistant",
            createdAt: Date().timeIntervalSince1970,
            text: w.text ?? ""
        )
    }
}

// MARK: - Decoding entry point

public extension AppMessage {
    /// Decode ONE data-channel text frame.
    /// Accepts the server envelope written by _wrap_rtvi (jarvis/bot/pipeline.py)
    ///   {"id":…, "label":"rtvi-ai", "type":"server-message", "data": <payload>}
    /// and, defensively, a bare payload (the envelope is a client-js
    /// workaround, D-005 — a future bot may drop it).
    /// Returns nil for a signalling frame or a frame with no "type".
    static func decode(frame data: Data) throws -> AppMessage? {
        let root = try JSONDecoder().decode(JSONValue.self, from: data)
        guard case .object(let obj) = root, let t = obj["type"]?.stringValue else { return nil }
        if t == "signalling" { return nil }                 // connection.py:349
        let payloadValue: JSONValue
        if t == "server-message", let d = obj["data"] { payloadValue = d } else { payloadValue = root }
        guard case .object(let p) = payloadValue, let kind = p["type"]?.stringValue else { return nil }
        let payload = try JSONEncoder().encode(payloadValue)
        let dec = JSONDecoder()
        switch kind {
        case "agent":
            switch p["state"]?.stringValue {
            case "working": return .agentWorking(try dec.decode(AgentWorking.self, from: payload))
            case "done":    return .agentDone(try dec.decode(AgentDone.self, from: payload))
            default:        return .unknown(type: kind, raw: p)
            }
        case "agent_tool":     return .agentTool(try dec.decode(AgentTool.self, from: payload))
        case "agent_activity": return .agentActivity(try dec.decode(AgentActivity.self, from: payload))
        case "display":
            guard let d = p["display"] else { return .unknown(type: kind, raw: p) }
            return .display(try dec.decode(DisplayPayload.self, from: JSONEncoder().encode(d)))
        case "ui":             return .ui(try dec.decode(UICommand.self, from: payload))
        case "voice/catalog":  return .voiceCatalog(try dec.decode(VoiceCatalog.self, from: payload))
        case "voice/current":  return .voiceCurrent(p["voice"]?.stringValue ?? "")
        case "voice/routes":   return .voiceRoutes(try dec.decode(VoiceRoutes.self, from: payload))
        case "speaker_gate":   return .speakerGate(try dec.decode(SpeakerGate.self, from: payload))
        case "capability":
            guard let a = p["agents"] else { return .capability([]) }
            return .capability(try dec.decode([CapabilityAgent].self, from: JSONEncoder().encode(a)))
        case "console/request":
            return .consoleRequest(try dec.decode(ConsoleRequest.self, from: payload))
        case "console/hello":
            return .consoleHello(try dec.decode(ConsoleHello.self, from: payload))
        case "console/result":
            return .consoleResult(try dec.decode(ConsoleResult.self, from: payload))
        case "turn/result":
            return .turnResult(try dec.decode(TurnResult.self, from: payload))
        case "approval/pending":
            return .approvalPending(try dec.decode(ApprovalPending.self, from: payload))
        case "approval/settled":
            return .approvalSettled(try dec.decode(ApprovalSettled.self, from: payload))
        case "approval/result":
            return .approvalResult(try dec.decode(ApprovalResult.self, from: payload))
        case "input/accept":
            return .inputAccept(try dec.decode(InputAccept.self, from: payload))
        case "input/ack":
            return .inputAck(try dec.decode(InputAck.self, from: payload))
        case "input/ready":
            return .inputReady(try dec.decode(InputReady.self, from: payload))
        case "input/status":
            return .inputStatus(try dec.decode(InputStatus.self, from: payload))
        case "input/offer":
            return .inputOffer(try dec.decode(InputOffer.self, from: payload))
        case "input/consent":
            return .inputConsent(try dec.decode(InputConsent.self, from: payload))
        case "location/request":
            return .locationRequest(try dec.decode(LocationRequest.self, from: payload))
        default:               return .unknown(type: kind, raw: p)
        }
    }
}


/// WS-13 P3m (MORTIMER_MAIL_CALENDAR_BRIEF_PLAN.md R.10.16): the typed brief
/// card built by jarvis/brief.py (version 1). Every string is source text or
/// a fixed host phrase and must be rendered literally (`Text(verbatim:)`):
/// no Markdown, no links, no selection.
public struct BriefCard: Sendable, Equatable, Decodable {
    public let version: Int
    public let sections: [BriefSection]
    public let generatedAtLocal: String

    enum CodingKeys: String, CodingKey {
        case version, sections
        case generatedAtLocal = "generated_at_local"
    }

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        let version = try c.decode(Int.self, forKey: .version)
        // An unknown version falls back to the payload's fixed body.
        guard version == 1 else {
            throw DecodingError.dataCorruptedError(
                forKey: .version, in: c, debugDescription: "unsupported brief version")
        }
        self.version = version
        sections = try c.decode([BriefSection].self, forKey: .sections)
        generatedAtLocal = (try? c.decodeIfPresent(String.self, forKey: .generatedAtLocal)) ?? ""
    }
}

public struct BriefSection: Sendable, Equatable, Decodable {
    public let source: String
    public let accounts: [BriefAccount]
    public let headlines: [BriefHeadline]
    /// How many further headlines were left out beyond the cap.
    public let more: Int

    enum CodingKeys: String, CodingKey { case source, accounts, headlines, more }

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        source = try c.decode(String.self, forKey: .source)
        accounts = try c.decode([BriefAccount].self, forKey: .accounts)
        headlines = try c.decode([BriefHeadline].self, forKey: .headlines)
        more = (try? c.decodeIfPresent(Int.self, forKey: .more)) ?? 0
    }
}

public struct BriefAccount: Sendable, Equatable, Decodable {
    public let key: String
    public let label: String
    /// ok | partial | failed | timeout | not_configured | disabled
    public let status: String
    public let statusText: String
    /// Fixed host label for a failed account ("login rejected", ...), else nil.
    public let reason: String?
    /// exact | lower_bound | unknown. An unknown count is never zero.
    public let countState: String
    public let countValue: Int?
    public let countText: String

    enum CodingKeys: String, CodingKey {
        case key, label, status, reason
        case statusText = "status_text"
        case countState = "count_state"
        case countValue = "count_value"
        case countText = "count_text"
    }
}

public struct BriefHeadline: Sendable, Equatable, Decodable {
    public let accountLabel: String
    public let sender: String
    public let subject: String
    public let receivedLocal: String

    enum CodingKeys: String, CodingKey {
        case sender, subject
        case accountLabel = "account_label"
        case receivedLocal = "received_local"
    }
}
