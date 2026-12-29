import SwiftUI
import JarvisKit

/// The three presentations of interface plan §4.1: full conversation (large
/// wave), wide (left voice rail + workspace) and compact (workspace over a
/// shallow bottom wave). Closure C2.3 makes the change between them a
/// 200 ms transition (AppTuning.layoutTransitionSeconds) that is skipped
/// under Reduce Motion, during a pointer drag, or while editing text.
enum AdaptiveLayoutMode: Equatable { case conversation, rail, bottom }

/// Interface cleanup Phase 3: where the orb sits. Centred only at rest (empty
/// thread, nothing else showing, nothing working); otherwise in the margin
/// slot of the existing `AdaptiveLayoutMode`.
enum StageOrbPlacement: Equatable { case centred, margin }

struct StageLayout: Equatable {
    let placement: StageOrbPlacement
    let mode: AdaptiveLayoutMode
}

@MainActor
enum StageTransition {
    /// While something needs the user, every stage layout change is a cut.
    static func animation(reduceMotion: Bool, needsYou: Bool) -> Animation? {
        if needsYou { return nil }
        return AdaptiveTransition.animation(reduceMotion: reduceMotion)
    }
}

struct AdaptiveStageView: View {
    let voiceState: VoiceState
    let wideWindow: Bool
    /// Supplied by the command-console composition so navigation shares the
    /// same dispatcher as voice actions. Nil supports standalone previews.
    let coordinator: ConsoleActionCoordinator?
    /// Compact conversation is the startup presentation. The console action bar
    /// still lets the user expand it and AppStorage preserves that choice.
    @AppStorage("mortimer.interface.compactConversation") private var compactConversation = true
    /// This stage's identity for `WorkspaceStore.setQuietArrivals(_:owner:)`.
    @State private var arrivalOwner = UUID()
    /// The reader's place in the thread. Each layout below builds its own
    /// thread view; this is what lets the next one start where the last was.
    @State private var readingPlace = ThreadReadingPlace()
    @EnvironmentObject private var client: JarvisClient
    @Environment(WorkspaceStore.self) private var workspace
    @Environment(ConversationStore.self) private var conversation
    @Environment(\.mortimerReduceMotion) private var reduceMotion
    /// Optional so fixtures that host the stage without them still render
    /// (same pattern as ConversationThreadView's approvals and agentRuns).
    @Environment(DisplayResultStore.self) private var displayResults: DisplayResultStore?
    @Environment(ConsoleNoticeState.self) private var notices: ConsoleNoticeState?
    @Environment(ApprovalStore.self) private var approvals: ApprovalStore?
    @Environment(AgentRunStore.self) private var agentRuns: AgentRunStore?
    @Environment(DisplayWindowStore.self) private var display: DisplayWindowStore?
    @Namespace private var orbSpace
    private static let orbGeometryID = "stage-orb"
    /// True once the pointer has rested on the orb (VoiceRouteTuning.hoverDelaySeconds).
    @State private var orbHoverRested = false
    @State private var orbHoverTask: Task<Void, Never>?

    init(voiceState: VoiceState, wideWindow: Bool,
         coordinator: ConsoleActionCoordinator? = nil) {
        self.voiceState = voiceState
        self.wideWindow = wideWindow
        self.coordinator = coordinator
    }

    // Closure C7: measured levels from the native path's own taps, sampled
    // app-scoped at ≤30 Hz by JarvisClient's AudioActivityObserver (the
    // generation lives there now, not in this view — gap G24). A nil
    // snapshot is still explicit: on the WebRTC path, with the meter
    // disabled, or between sessions the presentation reports the level as
    // unavailable rather than drawing silence.
    private func voicePresentation() -> VoicePresentationState {
        VoicePresentationState.derive(connection: client.state, microphoneEnabled: client.micEnabled,
            botSpeaking: client.botIsSpeaking, thinking: client.botIsThinking,
            snapshot: client.audioActivity, generation: client.audioActivityGeneration,
            now: ProcessInfo.processInfo.systemUptime)
    }

    /// ORB_SPEC item 8: pending draft, open approval or file-send offer.
    private var needsYou: Bool { displayResults?.hasPendingDraft ?? false }

    private var notConnected: Bool {
        if case .connected = client.state { return false }
        return true
    }

    /// Interface cleanup Phase 1: one line under the orb replaces OrbFieldView.
    private var orbStatusLine: some View {
        OrbStatusLine(
            status: OrbStatus.derive(connection: client.state, presentation: voicePresentation(),
                                     needsYou: needsYou,
                                     audioOutputNotice: notices?.audioOutputNotice,
                                     speakerGateNotice: notices?.speakerGateNotice,
                                     audioInputNotice: notices?.audioInputNotice,
                                     routeLine: Self.routeLine(routes: liveRoutes, hoverRested: orbHoverRested,
                                                               notice: notices?.routeNotice),
                                     routeDetail: liveRoutes?.detail),
            onConnect: { Task { await client.connect() } },
            onReconnectAudio: {
                notices?.clearAudioOutputNotice()
                Task { await client.reconnect() }
            },
            onDismissNotice: { notices?.clearAudioOutputNotice() })
    }

    /// Where hearing, thinking and voice run, for the session that is live
    /// now. Nil when not connected or when the bot has not said.
    private var liveRoutes: VoiceRoutes? {
        guard case .connected = client.state else { return nil }
        return client.voiceRoutes
    }

    /// The route words for the one status line, or nil for the plain voice
    /// state. Resting the pointer on the orb names the providers; otherwise
    /// the summary shows only while it is news (ConsoleNoticeState.routeNotice).
    static func routeLine(routes: VoiceRoutes?, hoverRested: Bool, notice: String?) -> String? {
        guard let routes else { return nil }
        if hoverRested {
            for line in [routes.providers, routes.summary] {
                if let line, !line.isEmpty { return line }
            }
        }
        return notice
    }

    /// The model Mortimer is thinking with, always shown under the orb while
    /// connected (Larry, 2026-12-22). Nil when offline or not reported, so the
    /// line never shows a model from an earlier session.
    static func modelLine(routes: VoiceRoutes?) -> String? {
        guard let model = routes?.model?.trimmingCharacters(in: .whitespacesAndNewlines),
              !model.isEmpty else { return nil }
        return model
    }

    /// The voice being heard, under the model (Larry, 2026-12-24: "I also want
    /// to see what voice we are using under the orb"). Same rules as the model.
    static func voiceLine(routes: VoiceRoutes?) -> String? {
        guard let voice = routes?.voiceName?.trimmingCharacters(in: .whitespacesAndNewlines),
              !voice.isEmpty else { return nil }
        return "Voice: \(voice)"
    }

    @ViewBuilder
    private var orbVoiceLine: some View {
        if let voice = Self.voiceLine(routes: liveRoutes) {
            Text(voice)
                .font(.caption)
                .foregroundStyle(AppTheme.textDim)
                .lineLimit(1)
                .padding(.horizontal, 12)
                .accessibilityIdentifier("orb.voice")
                .help("Say \u{201C}open the voice page\u{201D} to change how it sounds")
        }
    }

    @ViewBuilder
    private var orbModelLine: some View {
        if let model = Self.modelLine(routes: liveRoutes) {
            Text(model)
                .font(.caption)
                .foregroundStyle(AppTheme.textDim)
                .lineLimit(1)
                .truncationMode(.middle)
                .padding(.horizontal, 12)
                .accessibilityLabel("Current model: \(model)")
                .accessibilityIdentifier("orb.model")
                .help("Say \u{201C}switch to\u{201D} and a model name to change it")
        }
    }

    private func orbHoverChanged(_ inside: Bool) {
        orbHoverTask?.cancel()
        orbHoverTask = nil
        guard inside else {
            orbHoverRested = false
            return
        }
        orbHoverTask = Task { @MainActor in
            try? await Task.sleep(nanoseconds: UInt64(VoiceRouteTuning.hoverDelaySeconds * 1_000_000_000))
            guard !Task.isCancelled else { return }
            orbHoverRested = true
        }
    }

    /// The orb for every layout slot, with the local/cloud ring drawn over it.
    /// The ring is a static overlay that takes no pointer events, so the orb
    /// stays the microphone control and its renderer is unchanged.
    private var orb: some View {
        VoiceWaveView(voiceState: voiceState, wakePulse: client.wakePulse,
                      needsYou: needsYou, interactive: true, presentation: voicePresentation)
            .overlay {
                if let routes = liveRoutes { VoiceRouteRing(routes: routes) }
            }
            .onHover { orbHoverChanged($0) }
            .help(liveRoutes == nil ? "" : VoiceRouteLegend.help)
            .matchedGeometryEffect(id: Self.orbGeometryID, in: orbSpace)
    }

    /// Interface cleanup Phase 2: the orb is the microphone (click toggles,
    /// a 350 ms hold talks), so its slots pass `interactive: true`; the
    /// visible mute sits under the one status line so mute never depends on
    /// colour or animation alone. OrbMuteButton hides itself while offline.
    private var orbControls: some View {
        VStack(spacing: 4) {
            orbModelLine
            orbVoiceLine
            if let routes = liveRoutes { VoiceRouteLegend(routes: routes) }
            orbStatusLine
            OrbMuteButton()
        }
    }

    /// §4.1 (as amended by closure C2.5): the large wave is shown when the
    /// user has returned to conversation and has not chosen to keep the
    /// voice region compact. Returning to conversation does not discard the
    /// active result — it stays selected in history so "Return to
    /// workspace" resumes exactly where the user was.
    static func mode(showsConversation: Bool, compactConversation: Bool,
                     wideWindow: Bool, stageWidth: Double) -> AdaptiveLayoutMode {
        if showsConversation && !compactConversation { return .conversation }
        if wideWindow && stageWidth >= AdaptiveLayoutMetrics.minimumRailStageWidth { return .rail }
        return .bottom
    }

    static func threadIsEmpty(entries: [ConversationEntry], references: [CachedResultReference],
                              approvals: [ApprovalStore.Item], approvalNotes: [ApprovalStore.Note]) -> Bool {
        ConversationThread.rows(entries).isEmpty && references.isEmpty
            && approvals.isEmpty && approvalNotes.isEmpty
    }

    static func orbPlacement(threadIsEmpty: Bool, hasResults: Bool,
                             showsOtherSurface: Bool, working: Bool) -> StageOrbPlacement {
        (threadIsEmpty && !hasResults && !showsOtherSurface && !working) ? .centred : .margin
    }

    static func layout(threadIsEmpty: Bool, hasResults: Bool, showsOtherSurface: Bool, working: Bool,
                       showsConversation: Bool, compactConversation: Bool,
                       wideWindow: Bool, stageWidth: Double) -> StageLayout {
        StageLayout(placement: orbPlacement(threadIsEmpty: threadIsEmpty, hasResults: hasResults,
                                            showsOtherSurface: showsOtherSurface, working: working),
                    mode: mode(showsConversation: showsConversation, compactConversation: compactConversation,
                               wideWindow: wideWindow, stageWidth: stageWidth))
    }

    private func currentLayout(stageWidth: Double) -> StageLayout {
        let empty = Self.threadIsEmpty(entries: conversation.entries,
            references: conversation.cachedReferences,
            approvals: approvals?.items ?? [], approvalNotes: approvals?.notes ?? [])
        let other = workspace.showsSkills || workspace.showsMemoryGraph || workspace.showsAtlas
            || workspace.showsWorkflows || workspace.comparisonResult != nil
        let working = ConversationThread.activity(runs: agentRuns?.runs ?? [],
                                                  thinking: client.botIsThinking) != nil
        return Self.layout(threadIsEmpty: empty, hasResults: !workspace.carouselResults.isEmpty,
            showsOtherSurface: other, working: working,
            showsConversation: workspace.showsConversation, compactConversation: compactConversation,
            wideWindow: wideWindow, stageWidth: stageWidth)
    }

    private func restStage(size: CGSize) -> some View {
        let side = AdaptiveLayoutMetrics.restOrbSlotSide(stageWidth: Double(size.width),
                                                         stageHeight: Double(size.height))
        return VStack(spacing: 0) {
            Spacer(minLength: 0)
            orb
                .frame(width: side, height: side)
            orbControls.frame(maxWidth: AdaptiveLayoutMetrics.voiceRailWidth)
            Spacer(minLength: 0)
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity)
    }

    var body: some View {
        GeometryReader { geometry in
            let layout = currentLayout(stageWidth: geometry.size.width)
            Group {
                if layout.placement == .centred {
                    restStage(size: geometry.size)
                } else {
                    switch layout.mode {
                    case .conversation:
                        VStack(spacing: 0) {
                            conversationAndResults
                            if !away.isEmpty { SupportingDisplayStrip(content: away) }
                            Divider()
                            orb
                                .frame(minHeight: 150, maxHeight: 220)
                            orbControls
                        }
                    case .rail:
                        HStack(spacing: 0) {
                            VStack(spacing: 0) {
                                orb
                                    .frame(height: AdaptiveLayoutMetrics.railOrbSlotHeight)
                                orbControls
                                Spacer(minLength: 0)
                            }.frame(width: AdaptiveLayoutMetrics.voiceRailWidth)
                            Divider()
                            compactStageContent
                        }
                    case .bottom:
                        VStack(spacing: 0) {
                            compactStageContent
                            Divider()
                            HStack(spacing: 0) {
                                orb
                                    // Keep the compact rail shallow while giving
                                    // the measured lobe enough horizontal travel
                                    // to remain legible at the default width.
                                    .frame(minWidth: 220, idealWidth: 240, maxWidth: 280)
                                orbControls
                            }.frame(height: 180)
                        }
                    }
                }
            }
            .animation(StageTransition.animation(reduceMotion: reduceMotion, needsYou: needsYou), value: layout)
        }
        // C5 always keeps transcript arrivals quiet unless the router has
        // attested the still-active request. Stage ownership remains paired.
        .onAppear { workspace.setQuietArrivals(true, owner: arrivalOwner) }
        // A full view took the thread's place. Returning opens at the newest
        // turn, as before; the place is kept only across the stage's layouts.
        .onChange(of: showsOtherSurface) { _, shown in
            if shown { readingPlace.clear() }
        }
        .onDisappear { workspace.releaseQuietArrivals(owner: arrivalOwner) }
    }

    /// C5 owns this content slot only. Voice/orb slots above stay unchanged.
    private var compactStageContent: some View {
        VStack(spacing: 0) {
            if showsOtherSurface { ArrivalNoticeView(coordinator: coordinator) }
            stageBody
            if !away.isEmpty { SupportingDisplayStrip(content: away) }
        }
    }

    /// What the other display is showing instead of this window.
    static func contentAway(workspace: WorkspaceStore, display: DisplayWindowStore?) -> [SupportingDisplayContent] {
        guard let display else { return [] }
        let candidates = workspace.carouselResults.map { SupportingDisplayContent.result($0.id) }
            + [.memoryGraph, .skills, .workflows]
        return candidates.filter { display.isPresented($0, selection: workspace.supportingContent) }
    }
    private var away: [SupportingDisplayContent] { Self.contentAway(workspace: workspace, display: display) }

    /// A full view (Skills, graph, Atlas, workflows, comparison) that belongs
    /// in this window. One that is on the other display does not hold an
    /// empty panel here; the conversation takes the space.
    private var showsOtherSurface: Bool {
        (workspace.showsSkills && !away.contains(.skills))
            || (workspace.showsMemoryGraph && !away.contains(.memoryGraph))
            || (workspace.showsWorkflows && !away.contains(.workflows))
            || workspace.showsAtlas || workspace.comparisonResult != nil
    }

    /// One call for the three places the thread can stand. Each is still its
    /// own view to SwiftUI, so each starts from `readingPlace`.
    private var thread: ConversationThreadView {
        ConversationThreadView(coordinator: coordinator, thinking: client.botIsThinking, offline: notConnected,
                               place: readingPlace)
    }

    @ViewBuilder
    private var conversationAndResults: some View {
        if ResultCarouselView.cards(in: workspace, display: display).isEmpty && !workspace.showsAllResults {
            thread
        } else {
            GeometryReader { geometry in
                if geometry.size.width >= 900 {
                    HStack(spacing: 12) {
                        thread
                            .frame(minWidth: 280, maxWidth: .infinity)
                        Divider()
                        ResultCarouselView(coordinator: coordinator, showsActions: false,
                                           glowActivity: voicePresentation().activity)
                            .frame(minWidth: 480, maxWidth: .infinity)
                    }
                } else {
                    VStack(spacing: 8) {
                        thread
                            .frame(maxHeight: max(120, geometry.size.height * 0.32))
                        Divider()
                        ResultCarouselView(coordinator: coordinator, showsActions: false,
                                           glowActivity: voicePresentation().activity)
                    }
                }
            }
        }
    }

    @ViewBuilder
    private var stageBody: some View {
        if !showsOtherSurface {
            conversationAndResults
        } else if workspace.showsSkills {
            SkillsWorkspaceView(coordinator: coordinator)
        } else { WorkspaceView(coordinator: coordinator, showsControls: false) }
    }

}

/// One quiet line for what is on the other display, in place of an empty
/// panel, with the way to bring it back.
struct SupportingDisplayStrip: View {
    let content: [SupportingDisplayContent]
    @Environment(WorkspaceStore.self) private var workspace
    @Environment(DrawerState.self) private var drawer: DrawerState?

    static func message(titles: [String]) -> String {
        guard let first = titles.first else { return "" }
        let name = SupportingDisplayCoordinator.Outcome.sentence(first)
        switch titles.count {
        case 1: return "\(name) is on the other display"
        case 2: return "\(name) and \(titles[1]) are on the other display"
        default: return "\(name) and \(titles.count - 1) more are on the other display"
        }
    }

    var body: some View {
        HStack(spacing: 8) {
            Image(systemName: "display").foregroundStyle(AppTheme.accent)
            Text(Self.message(titles: content.map { SupportingDisplayCoordinator.title(for: $0, in: workspace) }))
                .font(.caption).foregroundStyle(AppTheme.textDim).lineLimit(1)
            Spacer(minLength: 8)
            Button("Bring back") { bringBack() }
                .buttonStyle(ResultControlButtonStyle())
                .accessibilityIdentifier("bring-back-from-display")
        }
        .padding(.horizontal, 12)
        .padding(.vertical, 6)
        .accessibilityElement(children: .contain)
        .accessibilityIdentifier("supporting-display-strip")
    }

    private func bringBack() {
        let ids = content.compactMap { item -> UUID? in
            if case .result(let id) = item { return id }
            return nil
        }
        // Skills, the graph and workflows have no return of their own: closing
        // the window is what their "Return here" button does.
        guard ids.count == content.count, let route = drawer?.supportingDisplayRef else {
            drawer?.placementRef?.closeDisplay()
            return
        }
        route.bringBack(ids)
    }
}
