import SwiftUI
import JarvisKit

/// WS-17 / Command Console plan §7.2, increment CC7a.1: the conversation
/// thread. Layout 2's stage shows both speakers' full text as transcript rows
/// (approved design A2, Larry 2026-09-30) instead of the last two captions
/// truncated to 160 characters, and spoken answers stop becoming workspace
/// results. Structured display payloads (weather, research, images, graph)
/// keep their own route unchanged.
///
/// C5: always enabled. Legacy preferences cannot recreate spoken-answer cards.
enum ConversationThread {
    struct Row: Identifiable, Equatable {
        let id: String
        let isUser: Bool
        let time: Date
        /// Full text, trimmed at the ends only. Never truncated.
        let text: String
        var speaker: String { isUser ? "YOU" : "MORTIMER" }
    }

    /// One row per transcript entry, in transcript order. Empty entries
    /// (a stream that has not produced text yet) are skipped.
    static func rows(_ entries: [ConversationEntry]) -> [Row] {
        entries.compactMap { entry in
            let text = entry.text.trimmingCharacters(in: .whitespacesAndNewlines)
            guard !text.isEmpty else { return nil }
            return Row(id: entry.id, isUser: entry.role == "user",
                       time: Date(timeIntervalSince1970: entry.createdAt), text: text)
        }
    }

    // MARK: CC7a.2 inline result cards

    /// A result's compact card in the thread (approved design B1, Larry
    /// 2026-09-30): kind icon, "Kind · subject", one summary line, Open.
    /// The card never draws the result itself, so at most one radar map is
    /// live (the opened one).
    struct Card: Identifiable, Equatable {
        let id: UUID
        let time: Date
        let kind: String
        let icon: String
        let subject: String
        let summary: String
        let isPrivate: Bool
        var title: String { "\(kind) · \(subject)" }
    }

    /// Protected (local-only) results show this instead of a body excerpt
    /// (approved design: "Private turn · shown on this Mac only").
    static let privateSummary = "Private · shown on this Mac only"

    static func card(_ result: WorkspaceResult) -> Card {
        let payload = result.payload
        let title = nonEmpty(payload.layout?.title) ?? nonEmpty(payload.title) ?? "Result"
        let kind: String
        let icon: String
        var subject = title
        var summary: String
        if let weather = payload.weather {
            kind = "Weather"; icon = "cloud.sun"
            subject = nonEmpty(weather.place.label) ?? title
            var parts = [weather.now.temp, weather.now.condition].compactMap(nonEmpty)
            if !weather.alerts.isEmpty {
                parts.append(weather.alerts.count == 1 ? "1 alert" : "\(weather.alerts.count) alerts")
            }
            summary = parts.joined(separator: " · ")
        } else if MemoryGraphSource.imageURL(payload) != nil {
            kind = "Memory graph"; icon = "point.3.connected.trianglepath.dotted"
            summary = oneLine(payload.body)
        } else if let images = payload.images, !images.isEmpty {
            kind = "Image"; icon = "photo"
            summary = images.count == 1 ? "1 image" : "\(images.count) images"
        } else if let links = payload.links, !links.isEmpty {
            kind = "Research"; icon = "magnifyingglass"
            summary = links.count == 1 ? "1 source" : "\(links.count) sources"
        } else if payload.kind == "text" {
            kind = "Response"; icon = "text.bubble"
            summary = oneLine(payload.body)
        } else {
            kind = "Result"; icon = "doc.text"
            summary = oneLine(payload.body ?? payload.note)
        }
        if payload.isProtectedLocal { summary = privateSummary }
        return Card(id: result.id, time: result.receivedAt, kind: kind, icon: icon,
                    subject: subject, summary: summary, isPrivate: payload.isProtectedLocal)
    }

    /// The first line of text, without Markdown heading, list or quote
    /// marks, at most `limit` characters.
    static func oneLine(_ text: String?, limit: Int = 140) -> String {
        guard let text else { return "" }
        let first = text.split(whereSeparator: \.isNewline).lazy
            .map { $0.trimmingCharacters(in: .whitespaces)
                .trimmingCharacters(in: CharacterSet(charactersIn: "#*>-_` ")) }
            .first { !$0.isEmpty } ?? ""
        let line = first.replacingOccurrences(of: "\\s+", with: " ", options: .regularExpression)
        return line.count > limit ? String(line.prefix(limit - 1)) + "…" : line
    }

    private static func nonEmpty(_ text: String?) -> String? {
        guard let trimmed = text?.trimmingCharacters(in: .whitespacesAndNewlines),
              !trimmed.isEmpty else { return nil }
        return trimmed
    }

    enum Item: Identifiable, Equatable {
        case row(Row)
        case card(Card)
        case cachedReference(CachedResultReference)
        /// C7a: an open approval, inline under the request it belongs to.
        case approval(ApprovalStore.Item)
        /// C7a: the one line an approval leaves when it settles.
        case approvalNote(ApprovalStore.Note)
        var id: String {
            switch self {
            case .row(let row): return row.id
            case .card(let card): return "card-" + card.id.uuidString
            case .cachedReference(let reference): return "cache-reference-" + reference.id.uuidString
            // An approval and the note it leaves share a slot but not an
            // identity, so the note counts as a change at the end.
            case .approval(let item): return "approval-" + item.id.uuidString
            case .approvalNote(let note): return "approval-note-" + note.id.uuidString
            }
        }
    }

    /// Cards sit at the end of the turn they arrived in (plan §7.2,
    /// "compact cards in the thread where they arrived"): after Mortimer's
    /// reply to that question and before the next question, even when the
    /// tool's result arrived before the spoken reply. A card that arrived
    /// before any retained question leads the thread; one from the current
    /// turn ends it. Cards in one turn keep their arrival order.
    ///
    /// C7a (contract 3.9): an approval with an `origin_request_id` sits the
    /// same way, at the end of the turn it arrived in, which is under the
    /// request that produced it (the transcript carries no request id, so
    /// the turn is found by time, as for cards). One with a null origin
    /// sits at the end of the thread. A settled approval's note keeps the
    /// item's place.
    static func items(rows: [Row], cards: [Card], references: [CachedResultReference] = [],
                      approvals: [ApprovalStore.Item] = [],
                      approvalNotes: [ApprovalStore.Note] = []) -> [Item] {
        let anchored = approvals.filter { $0.originRequestID != nil }
        let additions = cards.map { ($0.time, Item.card($0)) }
            + references.map { ($0.time, Item.cachedReference($0)) }
            + approvalNotes.map { ($0.time, Item.approvalNote($0)) }
            + anchored.map { ($0.receivedAt, Item.approval($0)) }
        let ordered = additions.enumerated().sorted {
            ($0.element.0, $0.offset) < ($1.element.0, $1.offset)
        }.map(\.element)
        var slots = Array(repeating: [Item](), count: rows.count + 1)
        for (time, item) in ordered {
            let slot = rows.firstIndex { $0.isUser && $0.time > time } ?? rows.count
            slots[slot].append(item)
        }
        var items: [Item] = []
        for (index, row) in rows.enumerated() {
            items += slots[index]
            items.append(.row(row))
        }
        items += slots[rows.count]
        items += approvals.filter { $0.originRequestID == nil }.map(Item.approval)
        return items
    }

    /// Interface cleanup Phase 3 (Fable change A): the transcript's reading width.
    static let readingWidth = 680.0

    /// Fable change B: ids of the rows that start a run of consecutive messages
    /// by one speaker. Any non-row item between two rows starts a new run.
    static func speakerRunStarts(_ items: [Item]) -> Set<String> {
        var starts = Set<String>()
        var previousIsUser: Bool?
        for item in items {
            if case .row(let row) = item {
                if previousIsUser != row.isUser { starts.insert(row.id) }
                previousIsUser = row.isUser
            } else {
                previousIsUser = nil
            }
        }
        return starts
    }

    // MARK: C7a activity row

    /// The one activity row under the current request (box 192; contract
    /// 4.1): it names the current step and updates in place. It is not a
    /// transcript line, is never stored, and never becomes a message.
    struct Activity: Equatable {
        /// Who is working: an agent's display name, or "Mortimer". Spoken
        /// by VoiceOver, not shown (Interface cleanup Phase 2).
        let actor: String
        /// The current step, as a plain current-tense phrase.
        let step: String
        /// The run this line speaks for (`AgentRun.id`); nil while only the
        /// Supervisor is thinking. Interface cleanup Phase 3.
        var runID: Int? = nil
        var text: String { step }
        var accessibilityLabel: String { "\(actor) is working: \(step)" }
    }

    /// The newest unfinished delegation names the step by its latest tool;
    /// with none running, the Supervisor thinking is "Thinking". The run's
    /// task text is the model's words and is not shown (it can hold what the
    /// user said on a protected turn); agent and tool names are fixed ids.
    static func activity(runs: [AgentRun], thinking: Bool) -> Activity? {
        if let run = runs.filter({ $0.doneAt == nil }).max(by: { ($0.startedAt, $0.id) < ($1.startedAt, $1.id) }) {
            let actor = nonEmpty(run.displayName) ?? nonEmpty(run.name) ?? "Mortimer"
            let step = WorkingLine.phrase(tool: run.tools.last, agent: run.name)
            return Activity(actor: actor, step: step, runID: run.id)
        }
        return thinking ? Activity(actor: "Mortimer", step: WorkingLine.thinking) : nil
    }

    /// New items between two snapshots of the thread: the identities in
    /// `current` that were not in `previous`, wherever they sit. Not by count
    /// (at the retention bound, AppTuning.maxConversationEntries, a new turn
    /// replaces the oldest; Codex review of PR #140) and not by position
    /// (a reply is inserted before its turn's tool-first card, and closing
    /// the last card moves no row; Codex review of PR #164). A replaced
    /// transcript, such as a new session, counts as all new.
    static func newTurns(from previous: [String], to current: [String]) -> Int {
        let seen = Set(previous)
        return current.reduce(0) { $0 + (seen.contains($1) ? 0 : 1) }
    }

    /// Within this many points of the end counts as reading the newest turn.
    static let bottomTolerance = 24.0

    static func isAtBottom(contentHeight: Double, visibleMaxY: Double) -> Bool {
        contentHeight - visibleMaxY <= bottomTolerance
    }

    /// The row at the top of the reader's view, and how far down that row the
    /// view starts (0 at its top edge, 1 at its bottom edge). A fraction, not
    /// points: the row is a different height after the thread changes width.
    static func readingAnchor(frames: [String: CGRect], offset: CGFloat,
                              height: CGFloat) -> (id: String, fraction: Double)? {
        guard height > 0,
              let top = frames.filter({ $0.value.maxY > offset && $0.value.minY < offset + height })
                .min(by: { ($0.value.minY, $0.key) < ($1.value.minY, $1.key) }) else { return nil }
        let rowHeight = top.value.height
        guard rowHeight > 0 else { return (top.key, 0) }
        return (top.key, min(1, max(0, Double((offset - top.value.minY) / rowHeight))))
    }

    /// Where to scroll so `anchor` sits where the reader had it, never past
    /// either end of the content.
    static func readingOffset(anchor: CGRect, fraction: Double,
                              contentHeight: CGFloat, viewportHeight: CGFloat) -> CGFloat {
        let wanted = anchor.minY + CGFloat(min(1, max(0, fraction))) * anchor.height
        return min(max(0, wanted), max(0, contentHeight - viewportHeight))
    }

    /// The thread follows new turns only while Larry is at the bottom. When
    /// he has scrolled up to read, new turns are counted for a "New" button
    /// instead of moving the text under him.
    struct Follow: Equatable {
        private(set) var following = true
        private(set) var unseen = 0

        mutating func scrolled(atBottom: Bool) {
            following = atBottom
            if atBottom { unseen = 0 }
        }

        /// Returns whether the view should scroll to the newest row.
        mutating func rowsChanged(added: Int) -> Bool {
            if following { return true }
            unseen += max(0, added)
            return false
        }

        mutating func jumpedToEnd() {
            following = true
            unseen = 0
        }
    }
}

/// The reader's place in the thread, held by the stage so it outlives one
/// ConversationThreadView. The stage puts the thread in a different branch of
/// its body when the orb moves between the side rail and the bottom strip,
/// when the first result arrives beside it, and when voice is expanded. Each
/// is a new thread view whose own state starts at the newest turn, so a
/// reader who had scrolled up was taken there, with no "new" count (measured
/// on the Mac, 12-27). The thread on screen records the place here; the one
/// that replaces it starts from it.
///
/// Not observable on purpose: nothing draws from it, and writing it on every
/// scroll must not invalidate the stage.
@MainActor
final class ThreadReadingPlace {
    struct Saved: Equatable {
        /// Never following: a reader at the newest turn has no place to keep.
        var follow: ConversationThread.Follow
        var anchorID: String
        var fraction: Double
        /// The thread's items when this was recorded, so turns that arrive
        /// while the thread is rebuilt are still counted.
        var itemIDs: [String]
    }

    private(set) var saved: Saved?
    private var writer: UUID?

    /// The thread view now on screen. One that is being removed can no
    /// longer write over the place its replacement started from.
    func claim(_ id: UUID) { writer = id }

    func record(_ place: Saved?, by id: UUID) {
        guard writer == id else { return }
        saved = place
    }

    /// The thread left the stage (Skills, the graph, a comparison). Coming
    /// back opens at the newest turn, as it did before this existed.
    func clear() {
        saved = nil
        writer = nil
    }
}

private struct ThreadRowFrames: PreferenceKey {
    static let defaultValue: [String: CGRect] = [:]
    static func reduce(value: inout [String: CGRect], nextValue: () -> [String: CGRect]) {
        value.merge(nextValue(), uniquingKeysWith: { _, newer in newer })
    }
}

private struct ThreadViewport: Equatable {
    let offset: CGFloat
    let height: CGFloat
    let contentHeight: CGFloat
    let atBottom: Bool
}

struct ConversationThreadView: View {
    /// Card actions go through the same dispatcher as voice and the console
    /// row. Nil (previews, tests) falls back to the store directly.
    let coordinator: ConsoleActionCoordinator?
    /// C7a: the Supervisor is thinking (JarvisClient.botIsThinking), passed
    /// in by the stage so this view needs no client.
    let thinking: Bool
    /// Interface cleanup Phase 1: not connected, so the microphone cannot
    /// work. The empty state then gives no prompt; the Connect action is
    /// beside the orb (OrbStatusLine).
    let offline: Bool
    @Environment(ConversationStore.self) private var conversation
    @Environment(WorkspaceStore.self) private var workspace
    /// C7a: optional, so fixtures that host the thread without them still
    /// render (the app injects both into every window).
    @Environment(ApprovalStore.self) private var approvals: ApprovalStore?
    @Environment(AgentRunStore.self) private var agentRuns: AgentRunStore?
    @Environment(\.mortimerReduceMotion) private var reduceMotion
    /// The stage's record of the reader's place. Nil for a thread hosted
    /// alone (previews, tests), which then keeps no place across a rebuild.
    let place: ThreadReadingPlace?
    @State private var follow: ConversationThread.Follow
    /// The place this view was built to start from, until it has scrolled there.
    @State private var pendingPlace: ThreadReadingPlace.Saved?
    @State private var placeWriter = UUID()
    @State private var contentHeight: CGFloat = 0
    @Namespace private var contentSpace
    @State private var readingPosition = ScrollPosition(idType: String.self)
    @State private var previousRowFrames: [String: CGRect] = [:]
    @State private var viewportOffset: CGFloat = 0
    @State private var viewportHeight: CGFloat = 0
    @State private var readerRestoreTarget: CGFloat?
    private static let endID = "conversation-thread-end"

    init(coordinator: ConsoleActionCoordinator? = nil, thinking: Bool = false, offline: Bool = false,
         place: ThreadReadingPlace? = nil) {
        self.coordinator = coordinator
        self.thinking = thinking
        self.offline = offline
        self.place = place
        // Used only when SwiftUI builds this view anew; an existing thread
        // keeps its own state.
        let saved = place?.saved
        _follow = State(initialValue: saved?.follow ?? ConversationThread.Follow())
        _pendingPlace = State(initialValue: saved)
    }

    /// The empty thread's one prompt. Nil while not connected: never direct
    /// the user to a microphone that cannot work.
    static func emptyStatePrompt(offline: Bool) -> String? {
        offline ? nil : "Hold Space to talk, or type a request below."
    }

    var body: some View {
        let rows = ConversationThread.rows(conversation.entries)
        let items = ConversationThread.items(rows: rows,
                                             cards: [], // C5: results live beside the thread, never as duplicate summaries.
                                             references: conversation.cachedReferences,
                                             approvals: approvals?.items ?? [],
                                             approvalNotes: approvals?.notes ?? [])
        let activity = ConversationThread.activity(runs: agentRuns?.runs ?? [], thinking: thinking)
        let speakerStarts = ConversationThread.speakerRunStarts(items)
        let itemIDs = items.map(\.id)
        ScrollViewReader { proxy in
            ZStack(alignment: .bottom) {
                ScrollView {
                    VStack(alignment: .leading, spacing: 0) {
                        if items.isEmpty && activity == nil,
                           let prompt = Self.emptyStatePrompt(offline: offline) {
                            ContentUnavailableView("Ready", systemImage: "waveform",
                                description: Text(prompt))
                                .padding(.top, 40)
                        }
                        ForEach(items) { item in
                            Group {
                                switch item {
                                case .row(let row):
                                    ConversationThreadRowView(row: row, showsSpeaker: speakerStarts.contains(row.id))
                                case .card:
                                    EmptyView() // Historical item helper remains source-compatible.
                                case .cachedReference(let reference):
                                    Button {
                                        if let coordinator {
                                            _ = coordinator.executePointer(.resultReopen,
                                                target: reference.resultID.uuidString)
                                        } else { workspace.select(reference.resultID) }
                                    } label: {
                                        Label(reference.text, systemImage: "arrow.uturn.backward")
                                            .font(.system(size: 12)).foregroundStyle(AppTheme.textDim)
                                            .padding(.vertical, 10)
                                    }
                                    .buttonStyle(.plain)
                                    .disabled(!workspace.containsResult(reference.resultID))
                                    .accessibilityLabel(reference.text)
                                case .approval(let approval):
                                    ConversationApprovalRowView(item: approval) { decision in
                                        _ = approvals?.decide(approval.id, decision)
                                    }
                                case .approvalNote(let note):
                                    ConversationApprovalNoteView(note: note)
                                }
                            }
                            .background {
                                GeometryReader { geometry in
                                    Color.clear.preference(key: ThreadRowFrames.self,
                                        value: [item.id: geometry.frame(in: .named(contentSpace))])
                                }
                            }
                        }
                        if let activity {
                            ConversationActivityRowView(activity: activity, reduceMotion: reduceMotion)
                        }
                        Color.clear.frame(height: 1).id(Self.endID)
                    }
                    .frame(maxWidth: ConversationThread.readingWidth, alignment: .leading)
                    .padding(.horizontal, AdaptiveLayoutMetrics.workspacePadding)
                    .padding(.vertical, 8)
                    .frame(maxWidth: .infinity, alignment: .center)
                    .coordinateSpace(name: contentSpace)
                    .scrollTargetLayout()
                }
                .scrollPosition($readingPosition)
                // Bottom is the starting/alignment position. Once the reader
                // scrolls up, content-size changes must not choose it for them.
                .defaultScrollAnchor(.bottom, for: .initialOffset)
                .defaultScrollAnchor(.bottom, for: .alignment)
                .onScrollGeometryChange(for: ThreadViewport.self) { geometry in
                    ThreadViewport(offset: geometry.contentOffset.y + geometry.contentInsets.top,
                        height: geometry.visibleRect.height, contentHeight: geometry.contentSize.height,
                        atBottom: ConversationThread.isAtBottom(
                            contentHeight: Double(geometry.contentSize.height),
                            visibleMaxY: Double(geometry.visibleRect.maxY)))
                } action: { _, viewport in
                    viewportOffset = viewport.offset
                    viewportHeight = viewport.height
                    contentHeight = viewport.contentHeight
                    if pendingPlace != nil {
                        // A rebuilt thread opens at its newest turn. That is
                        // where it was put, not the reader choosing to follow.
                        restorePlace(frames: previousRowFrames, itemIDs: itemIDs, offset: viewport.offset,
                                     viewportHeight: viewport.height, contentHeight: viewport.contentHeight)
                        return
                    }
                    var current = follow
                    var readingOffset = viewport.offset
                    if let target = readerRestoreTarget {
                        // AppKit can briefly report its former bottom anchor
                        // while applying a content-size change. That movement
                        // is our restoration, not a reader choosing to follow.
                        // A target past the end is reached at the end.
                        let reachable = min(target, max(0, viewport.contentHeight - viewport.height))
                        if abs(viewport.offset - reachable) <= 1 {
                            readerRestoreTarget = nil
                        } else {
                            readingOffset = target
                        }
                    } else {
                        current.scrolled(atBottom: viewport.atBottom)
                        follow = current
                    }
                    recordPlace(follow: current, frames: previousRowFrames, itemIDs: itemIDs,
                                offset: readingOffset, height: viewport.height)
                }
                .onScrollPhaseChange { _, phase in
                    switch phase {
                    case .tracking, .interacting, .decelerating:
                        // A real user gesture takes precedence over an
                        // in-flight restoration and starts a new reading point.
                        readerRestoreTarget = nil
                    default: break
                    }
                }
                .onPreferenceChange(ThreadRowFrames.self) { frames in
                    let restoring = pendingPlace != nil
                    let current = follow
                    if restoring {
                        restorePlace(frames: frames, itemIDs: itemIDs, offset: viewportOffset,
                                     viewportHeight: viewportHeight, contentHeight: contentHeight)
                    }
                    preserveRetainedReader(in: frames)
                    if !restoring {
                        recordPlace(follow: current, frames: frames, itemIDs: itemIDs,
                                    offset: readerRestoreTarget ?? viewportOffset, height: viewportHeight)
                    }
                }
                .onChange(of: itemIDs) { old, new in
                    // A card that joins the end of the thread counts as a new
                    // turn: followed at the bottom, counted when scrolled up.
                    let added = ConversationThread.newTurns(from: old, to: new)
                    guard added > 0 else { return }
                    var current = follow
                    let toEnd = current.rowsChanged(added: added)
                    follow = current
                    if toEnd { scrollToEnd(proxy) }
                    // While a place is still to be restored, these turns are
                    // counted there, from the items it was recorded with.
                    if pendingPlace == nil {
                        recordPlace(follow: current, frames: previousRowFrames, itemIDs: new,
                                    offset: readerRestoreTarget ?? viewportOffset, height: viewportHeight)
                    }
                }
                .onAppear {
                    place?.claim(placeWriter)
                    // Nothing to return to: the row the reader was on is gone.
                    if let saved = pendingPlace, !itemIDs.contains(saved.anchorID) { abandonPlace() }
                }
                .onChange(of: activity != nil) { _, shown in
                    // The activity row appearing under the request is kept
                    // in view while following; it is not counted as a turn.
                    if shown && follow.following { scrollToEnd(proxy) }
                }
                .onChange(of: rows.last?.text) { _, _ in
                    // A streaming answer grows in place; keep its end in view
                    // only while following.
                    if follow.following { scrollToEnd(proxy) }
                }

                if follow.unseen > 0 {
                    Button {
                        readerRestoreTarget = nil
                        follow.jumpedToEnd()
                        scrollToEnd(proxy)
                    } label: {
                        Label(follow.unseen == 1 ? "1 new" : "\(follow.unseen) new", systemImage: "arrow.down")
                            .font(.system(size: 12, weight: .semibold))
                    }
                    .buttonStyle(.borderedProminent)
                    .tint(AppTheme.accent.opacity(0.85))
                    .padding(.bottom, 10)
                    .accessibilityLabel("Show \(follow.unseen) new conversation turns")
                }
            }
        }
        .accessibilityIdentifier("conversation-thread")
    }

    private func preserveRetainedReader(in frames: [String: CGRect]) {
        defer { previousRowFrames = frames }
        let readingOffset = readerRestoreTarget ?? viewportOffset
        // The transcript is bounded. Removing an older row can leave the
        // content offset unchanged while moving the row actually being read.
        // Preserve a retained visible identity at its measured pixel position,
        // including partial rows and variable heights; never infer a row size.
        if !follow.following, !previousRowFrames.isEmpty,
           !Set(previousRowFrames.keys).subtracting(frames.keys).isEmpty,
           let anchor = previousRowFrames
            .filter({ frames[$0.key] != nil && $0.value.maxY > readingOffset
                && $0.value.minY < readingOffset + viewportHeight })
            .min(by: { $0.value.minY < $1.value.minY }),
           let current = frames[anchor.key] {
            let displacement = current.minY - anchor.value.minY
            let target = max(0, readingOffset + displacement)
            if displacement.isFinite && target.isFinite && abs(displacement) > 0.5 {
                // Content-space frames do not move when scrolling. Cache
                // this layout once, so restoration cannot feed itself back.
                readerRestoreTarget = target
                readingPosition.scrollTo(y: target)
            }
        }
    }

    /// Keeps the stage's record current while this is the thread on screen.
    /// `follow` and `offset` are passed in: the caller has just changed them.
    private func recordPlace(follow: ConversationThread.Follow, frames: [String: CGRect],
                             itemIDs: [String], offset: CGFloat, height: CGFloat) {
        guard let place else { return }
        guard !follow.following else {
            place.record(nil, by: placeWriter)
            return
        }
        guard let anchor = ConversationThread.readingAnchor(frames: frames, offset: offset,
                                                            height: height) else { return }
        place.record(ThreadReadingPlace.Saved(follow: follow, anchorID: anchor.id,
                                              fraction: anchor.fraction, itemIDs: itemIDs), by: placeWriter)
    }

    /// The saved place cannot be used here: start at the newest turn, following.
    private func abandonPlace() {
        pendingPlace = nil
        follow = ConversationThread.Follow()
        place?.claim(placeWriter)
        place?.record(nil, by: placeWriter)
    }

    /// Scrolls a newly built thread to the place the reader had in the one
    /// it replaced. Called until the rows and the scroll view are measured.
    private func restorePlace(frames: [String: CGRect], itemIDs: [String], offset: CGFloat,
                              viewportHeight: CGFloat, contentHeight: CGFloat) {
        guard let saved = pendingPlace else { return }
        guard let anchor = frames[saved.anchorID] else {
            // Rows not measured yet: wait. Measured without it: it is gone.
            if !frames.isEmpty || !itemIDs.contains(saved.anchorID) { abandonPlace() }
            return
        }
        guard viewportHeight > 0, contentHeight > 0 else { return }
        let target = ConversationThread.readingOffset(anchor: anchor, fraction: saved.fraction,
            contentHeight: contentHeight, viewportHeight: viewportHeight)
        if ConversationThread.isAtBottom(contentHeight: Double(contentHeight),
                                         visibleMaxY: Double(target + viewportHeight)) {
            // In this layout that place is the newest turn: nothing to hold.
            abandonPlace()
            return
        }
        var restored = saved.follow
        _ = restored.rowsChanged(added: ConversationThread.newTurns(from: saved.itemIDs, to: itemIDs))
        pendingPlace = nil
        follow = restored
        place?.claim(placeWriter)
        place?.record(ThreadReadingPlace.Saved(follow: restored, anchorID: saved.anchorID,
                                               fraction: saved.fraction, itemIDs: itemIDs), by: placeWriter)
        if abs(target - offset) > 1 {
            readerRestoreTarget = target
            readingPosition.scrollTo(y: target)
        }
    }

    private func scrollToEnd(_ proxy: ScrollViewProxy) {
        if reduceMotion {
            proxy.scrollTo(Self.endID, anchor: .bottom)
        } else {
            withAnimation(.easeOut(duration: 0.2)) { proxy.scrollTo(Self.endID, anchor: .bottom) }
        }
    }
}

/// CC7a.2b (Larry, 10-03; Codex review of #169): whether an arriving
/// result answers what Larry just asked, so it may open on the
/// conversation. The bot's payload names no user turn, so the app decides
/// from what it already knows: the delegation run that produced the result
/// (`run_id`, with the time `AgentRunStore` saw it start) and the last time
/// Larry spoke (`ConversationStore`).
enum ArrivalIntent {
    /// Background jobs announced by their watchers when they finish
    /// (`jarvis/bot/plan_watcher.py`, `research_watcher.py`). They answer an
    /// earlier request, minutes later, so they never open by themselves.
    /// `daily_brief` (WS-13 P3m, R.10.8): a brief never opens by itself until
    /// WS-17 provides turn identity to tie it to the request that asked.
    static let backgroundTools: Set<String> = ["plan_ready", "research_report", "daily_brief"]
    /// A result with no run ID (a direct supervisor tool such as local
    /// weather or a graph view) counts as the current answer only this soon
    /// after Larry last spoke.
    static let directWindow: TimeInterval = 120

    /// `runID` is the payload's run; `runStartedAt` is when the app saw that
    /// run start, nil if it never did. A run ID with no known start is not
    /// treated as a direct result (Codex re-review of #169): it is a card.
    static func answersCurrentRequest(tool: String?, runID: String?, runStartedAt: Date?,
                                      lastUserTurnAt: Date?, now: Date) -> Bool {
        if let tool, backgroundTools.contains(tool) { return false }
        guard let lastUserTurnAt else { return false }
        if let runID, !runID.isEmpty {
            // A delegation started after Larry last spoke is the one his
            // latest request started; one started earlier (a detached or
            // replaced run finishing during a later turn) is not, and nor is
            // a run this app never saw start.
            guard let runStartedAt else { return false }
            return runStartedAt >= lastUserTurnAt
        }
        let elapsed = now.timeIntervalSince(lastUserTurnAt)
        return elapsed >= 0 && elapsed <= directWindow
    }
}

/// When each delegated run started, as the router saw its "working" message.
/// Kept apart from `AgentRunStore`, whose cards replace an agent's previous
/// run and fade after it finishes, so a result's run can still be dated after
/// its card is gone (Codex re-review of #169).
final class ArrivalRunClock {
    static let capacity = 64
    private var starts: [String: Date] = [:]
    private var order: [String] = []

    func recordStart(_ runID: String?, at date: Date) {
        guard let runID, !runID.isEmpty else { return }
        if starts[runID] == nil { order.append(runID) }
        starts[runID] = date
        while order.count > Self.capacity { starts[order.removeFirst()] = nil }
    }

    func startedAt(_ runID: String?) -> Date? {
        guard let runID, !runID.isEmpty else { return nil }
        return starts[runID]
    }
}

/// WS-17, Larry 10-18: a foreground answer needs an exact host request,
/// not a recent timestamp or the agent that happened to start last.
@MainActor
final class CurrentRequestArrivals {
    private struct Input: Hashable {
        let timestamp: String
        let userID: String
    }
    private struct Binding {
        let id: UUID
        let sequence: Int
        let input: Input
    }
    private var input: Input?
    private var seenInputs: [Input] = []
    private var pending: Binding?
    private var current: Binding?
    private var highestSequence = 0
    private var revokedThrough = 0
    private var winner: UUID?
    /// C7a / C7b's collision note: a typed turn (`typed:<request_id>`) or an
    /// approve tap (`approval:<approval_id>`) has no `user-transcription`,
    /// so the app names the input it just sent and the matching
    /// `console/turn` becomes current. Bounded; each is consumed once.
    private var expected: [ExpectedInput] = []
    static let expectedCapacity = 16

    struct ExpectedInput: Equatable {
        enum Kind: String { case typed, approval }
        let kind: Kind
        let id: UUID
    }

    func reset() {
        input = nil; seenInputs = []; pending = nil; current = nil
        highestSequence = 0; revokedThrough = 0; winner = nil
        expected = []
    }

    func expect(_ kind: ExpectedInput.Kind, id: UUID) {
        let entry = ExpectedInput(kind: kind, id: id)
        expected = Array((expected.filter { $0 != entry } + [entry]).suffix(Self.expectedCapacity))
    }

    /// `typed:<uuid>` / `approval:<uuid>`, the UUID compared as a UUID (the
    /// bot sends lowercase, Foundation uppercase). Anything else is nil.
    static func expectedInput(fromUserID userID: String) -> ExpectedInput? {
        guard let colon = userID.firstIndex(of: ":"),
              let kind = ExpectedInput.Kind(rawValue: String(userID[..<colon])),
              let id = UUID(uuidString: String(userID[userID.index(after: colon)...])) else { return nil }
        return ExpectedInput(kind: kind, id: id)
    }

    private func consumeExpected(_ userID: String) -> Bool {
        guard let parsed = Self.expectedInput(fromUserID: userID),
              let index = expected.firstIndex(of: parsed) else { return false }
        expected.remove(at: index)
        return true
    }

    func transcription(_ raw: [String: JSONValue]) {
        guard let data = raw["data"]?.objectValue, data["final"] == .bool(true) else { return }
        let waiting = pending
        pending = nil; current = nil; winner = nil; input = nil
        guard let timestamp = data["timestamp"]?.stringValue, !timestamp.isEmpty,
              timestamp.count <= 128, let text = data["text"]?.stringValue,
              !text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty else { return }
        let userID = data["user_id"]?.stringValue ?? ""
        guard userID.count <= 128 else { return }
        let candidate = Input(timestamp: timestamp, userID: userID)
        // Reused/missing input identity cannot attest a different request.
        guard !seenInputs.contains(candidate) else { return }
        seenInputs = Array((seenInputs + [candidate]).suffix(64))
        input = candidate
        if let waiting, waiting.input == candidate, waiting.sequence > revokedThrough {
            current = waiting
        }
    }

    func receiveTurn(_ raw: [String: JSONValue], sessionID: UUID?, generation: UUID?) {
        let fields: Set<String> = ["type", "version", "session_id", "generation", "request_id",
                                   "sequence", "state", "input_timestamp", "input_user_id"]
        guard Set(raw.keys).isSubset(of: fields), raw["version"] == .number(1),
              let sessionID, let generation,
              raw["session_id"]?.stringValue.flatMap(UUID.init(uuidString:)) == sessionID,
              raw["generation"]?.stringValue.flatMap(UUID.init(uuidString:)) == generation,
              let id = raw["request_id"]?.stringValue.flatMap(UUID.init(uuidString:)),
              let sequence = raw["sequence"]?.doubleValue, sequence.isFinite,
              sequence > 0, sequence <= Double(Int32.max), sequence.rounded(.towardZero) == sequence,
              let state = raw["state"]?.stringValue else { return }
        let number = Int(sequence)
        if state == "cancelled" {
            // Cancel-before-start also tombstones that sequence.
            highestSequence = max(highestSequence, number)
            revokedThrough = max(revokedThrough, number)
            if current?.id == id { current = nil; winner = nil }
            if pending?.id == id { pending = nil }
            return
        }
        guard state == "started", number > highestSequence,
              let timestamp = raw["input_timestamp"]?.stringValue, !timestamp.isEmpty,
              timestamp.count <= 128, let userID = raw["input_user_id"]?.stringValue,
              userID.count <= 128 else { return }
        let binding = Binding(id: id, sequence: number, input: Input(timestamp: timestamp, userID: userID))
        highestSequence = number; current = nil; winner = nil; pending = binding
        if input == binding.input && number > revokedThrough { current = binding; pending = nil }
        else if number > revokedThrough && consumeExpected(userID) {
            // The app sent this exact input; no transcription will follow.
            current = binding; pending = nil
        }
    }

    func canPresent(_ origin: UUID?, tool: String?) -> Bool {
        winner == nil && isCurrent(origin, tool: tool)
    }

    /// The result answers the current request, whether or not an earlier
    /// answer to it has already been presented.
    func isCurrent(_ origin: UUID?, tool: String?) -> Bool {
        guard let origin, let current, current.id == origin,
              current.sequence > revokedThrough else { return false }
        return !ArrivalIntent.backgroundTools.contains(tool ?? "")
    }

    func didPresent(_ origin: UUID?, resultID: UUID) {
        guard let origin, current?.id == origin, winner == nil else { return }
        winner = resultID
    }
}

/// Approved design A2 as it stands after Phase 3: a speaker column and the
/// full text at full width, with no rule between turns. The speaker word
/// (YOU / MORTIMER) shows on the first row of a run only. The time shows
/// under it on hover, and VoiceOver gets the same string on demand as custom
/// content ("Time"); the row's label stays "You: …" / "Mortimer: …".
struct ConversationThreadRowView: View {
    let row: ConversationThread.Row
    /// Phase 3: the speaker word shows on the first row of a run only; it
    /// stays in the layout (opacity 0) so row heights do not change.
    var showsSpeaker: Bool = true
    @State private var hovering = false

    /// The one short time string: shown on hover and given to VoiceOver as
    /// custom content, so the two cannot drift.
    static func accessibilityTime(_ time: Date) -> String {
        time.formatted(date: .omitted, time: .shortened)
    }
    private var timeText: String { Self.accessibilityTime(row.time) }
    static func timeOpacity(hovering: Bool) -> Double { hovering ? 1 : 0 }

    var body: some View {
        HStack(alignment: .firstTextBaseline, spacing: 12) {
            VStack(alignment: .leading, spacing: 2) {
                Text(row.speaker)
                    .font(.system(size: 10, weight: .semibold, design: .monospaced))
                    .kerning(1.2)
                    // C2/C7a: the speaker tokens (user teal, Mortimer rust);
                    // the YOU / MORTIMER word, not the colour, says who.
                    .foregroundStyle(row.isUser ? AppTheme.user : AppTheme.mortimer)
                    .opacity(showsSpeaker ? 1 : 0)
                Text(timeText)
                    .font(.system(size: 10, design: .monospaced))
                    .foregroundStyle(AppTheme.textDim)
                    .opacity(Self.timeOpacity(hovering: hovering))
            }
            .frame(width: 84, alignment: .leading)
            Text(row.text)
                .font(.system(size: 15))
                .foregroundStyle(AppTheme.text)
                .textSelection(.enabled)
                .fixedSize(horizontal: false, vertical: true)
                .frame(maxWidth: .infinity, alignment: .leading)
        }
        .padding(.vertical, 9)
        .contentShape(Rectangle())
        .onHover { hovering = $0 }
        .accessibilityElement(children: .combine)
        .accessibilityLabel("\(row.isUser ? "You" : "Mortimer"): \(row.text)")
        // Default importance: not spoken with the row, offered on demand
        // (VoiceOver's More Content), the same parity as hover.
        .accessibilityCustomContent(Text("Time"), Text(verbatim: timeText))
    }
}

// MARK: - C7a activity and approval rows

/// The activity row (box 192): one line under the current request that
/// names the step and updates in place. A spinner and words, never colour
/// alone; under Reduce Motion the spinner is a still symbol.
struct ConversationActivityRowView: View {
    let activity: ConversationThread.Activity
    let reduceMotion: Bool
    /// Optional so fixtures without a drawer still render; without one the
    /// row is plain text, not a button.
    @Environment(DrawerState.self) private var drawer: DrawerState?

    /// Opens Inspect on the Agents tab, focused on this line's run.
    @MainActor
    static func openInspect(_ drawer: DrawerState, runID: Int? = nil) {
        drawer.focusRun(runID)
    }

    private var line: some View {
        HStack(spacing: 8) {
            if reduceMotion {
                Image(systemName: "ellipsis.circle")
                    .accessibilityHidden(true)
            } else {
                ProgressView().controlSize(.small)
                    .accessibilityHidden(true)
            }
            Text(verbatim: activity.text)
                .lineLimit(1)
                .truncationMode(.tail)
        }
        .font(.system(size: 12))
        .foregroundStyle(AppTheme.textDim)
        .padding(.vertical, 8)
        .frame(maxWidth: .infinity, alignment: .leading)
        .contentShape(Rectangle())
    }

    var body: some View {
        if let drawer {
            Button { Self.openInspect(drawer, runID: activity.runID) } label: { line }
                .buttonStyle(.plain)
                .help("Open Inspect on this run")
                .accessibilityElement(children: .ignore)
                .accessibilityLabel(activity.accessibilityLabel)
                .accessibilityHint("Opens Inspect on this run")
                .accessibilityAddTraits(.updatesFrequently)
                .accessibilityIdentifier("conversation-activity")
        } else {
            line
                .accessibilityElement(children: .ignore)
                .accessibilityLabel(activity.accessibilityLabel)
                .accessibilityAddTraits(.updatesFrequently)
                .accessibilityIdentifier("conversation-activity")
        }
    }
}

/// Labels and wording for an approval row, pure so tests read them
/// without rendering (contract 3.9: text labels, VoiceOver labels that
/// include the summary, the yellow token never the only cue).
enum ApprovalRowText {
    static let badge = "Needs you"
    static let approve = "Approve"
    static let decline = "Decline"
    static let sending = "Sending…"

    static func containerLabel(_ item: ApprovalStore.Item) -> String {
        let name = item.title.isEmpty ? "" : " from \(item.title)"
        return "Needs your approval\(name): \(item.summary)"
    }

    static func approveLabel(_ item: ApprovalStore.Item) -> String { "Approve: \(item.summary)" }
    static func declineLabel(_ item: ApprovalStore.Item) -> String { "Decline: \(item.summary)" }
}

/// An open approval inline in the thread: a hand symbol and the words
/// "Needs you" in the needs-you yellow, the bot's summary verbatim, and
/// Approve and Decline. Buttons disable while a decision is in flight.
/// Space and Return activate the focused button; while one holds focus it
/// claims Space from push-to-talk (SpaceKeyClaims).
struct ConversationApprovalRowView: View {
    enum Field: Hashable { case approve, decline }

    let item: ApprovalStore.Item
    let onDecide: (ApprovalDecide.Decision) -> Void
    @FocusState private var focus: Field?
    @State private var claimID = UUID()

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            HStack(spacing: 6) {
                Image(systemName: "hand.raised.fill")
                    .accessibilityHidden(true)
                Text(ApprovalRowText.badge.uppercased())
                    .font(.system(size: 10, weight: .semibold, design: .monospaced))
                    .kerning(1.2)
                if !item.title.isEmpty {
                    Text(verbatim: "· " + item.title)
                        .font(.system(size: 11, design: .monospaced))
                        .foregroundStyle(AppTheme.textDim)
                        .lineLimit(1)
                }
            }
            .foregroundStyle(AppTheme.approval)
            .accessibilityHidden(true)
            Text(verbatim: item.summary)
                .font(.system(size: 14))
                .foregroundStyle(AppTheme.text)
                .fixedSize(horizontal: false, vertical: true)
                .accessibilityHidden(true)
            if let notice = item.notice {
                Label {
                    Text(verbatim: notice)
                } icon: {
                    Image(systemName: "exclamationmark.circle")
                }
                .font(.system(size: 12))
                .foregroundStyle(AppTheme.textDim)
                .accessibilityLabel(notice)
            }
            HStack(spacing: 10) {
                Button {
                    onDecide(.approve)
                } label: {
                    Label(item.inFlight?.decision == .approve ? ApprovalRowText.sending : ApprovalRowText.approve,
                          systemImage: "checkmark")
                }
                .buttonStyle(.borderedProminent)
                .tint(AppTheme.approval)
                .foregroundStyle(Color.black)
                .focused($focus, equals: .approve)
                .onKeyPress(keys: [.space, .return]) { _ in activate(.approve) }
                .accessibilityLabel(ApprovalRowText.approveLabel(item))
                .accessibilityIdentifier("approval-approve-\(item.id.uuidString)")

                Button {
                    onDecide(.decline)
                } label: {
                    Label(item.inFlight?.decision == .decline ? ApprovalRowText.sending : ApprovalRowText.decline,
                          systemImage: "xmark")
                }
                .buttonStyle(.bordered)
                .focused($focus, equals: .decline)
                .onKeyPress(keys: [.space, .return]) { _ in activate(.decline) }
                .accessibilityLabel(ApprovalRowText.declineLabel(item))
                .accessibilityIdentifier("approval-decline-\(item.id.uuidString)")
            }
            .disabled(item.isBusy)
        }
        .padding(12)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(AppTheme.approval.opacity(0.08), in: RoundedRectangle(cornerRadius: 8))
        .overlay(alignment: .leading) {
            // The bar is decoration; the badge words carry the meaning.
            Rectangle().fill(AppTheme.approval).frame(width: 3)
                .clipShape(RoundedRectangle(cornerRadius: 1.5))
                .accessibilityHidden(true)
        }
        .padding(.vertical, 6)
        .accessibilityElement(children: .contain)
        .accessibilityLabel(ApprovalRowText.containerLabel(item))
        .accessibilityIdentifier("approval-\(item.id.uuidString)")
        .onChange(of: focus) { _, field in
            if field == nil { SpaceKeyClaims.release(claimID) } else { SpaceKeyClaims.claim(claimID) }
        }
        .onDisappear { SpaceKeyClaims.release(claimID) }
    }

    private func activate(_ field: Field) -> KeyPress.Result {
        guard !item.isBusy else { return .handled }
        onDecide(field == .approve ? .approve : .decline)
        return .handled
    }
}

/// The one line a settled approval leaves ("Declined.", "Expired before an
/// answer."). App text only, never bot text (contract 3.9).
struct ConversationApprovalNoteView: View {
    let note: ApprovalStore.Note

    var body: some View {
        Label {
            Text(verbatim: note.text)
        } icon: {
            Image(systemName: "hand.raised")
        }
        .font(.system(size: 12))
        .foregroundStyle(AppTheme.textDim)
        .padding(.vertical, 8)
        .accessibilityElement(children: .ignore)
        .accessibilityLabel("Approval: \(note.text)")
    }
}
