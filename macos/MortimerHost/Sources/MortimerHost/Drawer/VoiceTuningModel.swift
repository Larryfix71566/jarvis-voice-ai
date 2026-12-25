import AVFoundation
import Foundation
import Observation

/// WS-44 voice tuning tab: plays a line in the current (unsaved) settings,
/// replays when a slider is released, and saves with PUT /tuning/{voice}.
///
/// Owned by DrawerModels (app scope), so switching tabs mid-preview neither
/// cuts the audio nor loses unsaved slider positions.
///
/// Playback is AVAudioPlayer on an in-memory WAV. It never touches the voice
/// session's AVAudioEngine and opens no input, so CLAUDE.md's "one engine"
/// rule (one engine on the input, for VPIO) is not in play. Because the
/// preview comes out of the speakers outside the session's echo cancellation,
/// the microphone is muted for exactly as long as it plays.

/// Plays a WAV clip. A protocol so tests run without audio hardware.
@MainActor
protocol PreviewPlaying: AnyObject {
    var currentTime: TimeInterval { get }
    func play(wav: Data, onFinish: @escaping @MainActor () -> Void) throws
    func stop()
}

enum PreviewPlaybackError: Error {
    case couldNotStart
}

@MainActor
final class AVPreviewPlayer: NSObject, PreviewPlaying, AVAudioPlayerDelegate {
    private var player: AVAudioPlayer?
    private var onFinish: (@MainActor () -> Void)?

    var currentTime: TimeInterval { player?.currentTime ?? 0 }

    func play(wav: Data, onFinish: @escaping @MainActor () -> Void) throws {
        stop()
        let next = try AVAudioPlayer(data: wav)
        next.delegate = self
        next.prepareToPlay()
        player = next
        self.onFinish = onFinish
        if !next.play() {
            player = nil
            self.onFinish = nil
            throw PreviewPlaybackError.couldNotStart
        }
    }

    func stop() {
        player?.stop()
        player = nil
        onFinish = nil
    }

    nonisolated func audioPlayerDidFinishPlaying(_ player: AVAudioPlayer, successfully flag: Bool) {
        let id = ObjectIdentifier(player)
        Task { @MainActor in self.finished(id) }
    }

    nonisolated func audioPlayerDecodeErrorDidOccur(_ player: AVAudioPlayer, error: Error?) {
        let id = ObjectIdentifier(player)
        Task { @MainActor in self.finished(id) }
    }

    private func finished(_ id: ObjectIdentifier) {
        guard let current = player, ObjectIdentifier(current) == id else { return }
        player = nil
        let done = onFinish
        onFinish = nil
        done?()
    }
}

/// One row of the identity blend: slot 0 is always the selected voice.
struct BlendSlot: Equatable {
    var voice: String?
    var weight: Double
}

struct PreviewClip: Equatable {
    let readySeconds: Double
    let durationSeconds: Double
    let peakDBFS: Double
    let envelope: [Double]
}

enum PreviewPhase: Equatable {
    case idle, synthesizing, playing
}

/// What the Compare section plays: the voice's comparison clip, this voice
/// saying the same words, or one after the other.
enum CompareMode: Equatable {
    case sample, yours, both
}

@MainActor
@Observable
final class VoiceTuningModel {
    /// The numeric knobs, in the order the tab draws them.
    static let numericKeys = ["speed", "pitch_cents", "body_db", "mud_db", "presence_db", "air_db", "gain_db"]
    /// Used only if GET /tuning leaves a range out; the service is the source.
    static let fallbackRanges: [String: KnobRange] = [
        "speed": KnobRange(label: "Speed", min: 0.5, max: 2.0, step: 0.01, defaultValue: 1.0, unit: "x"),
        "pitch_cents": KnobRange(label: "Pitch", min: -400, max: 400, step: 5, defaultValue: 0, unit: "cents"),
        "body_db": KnobRange(label: "Body", min: -12, max: 12, step: 0.5, defaultValue: 0, unit: "dB"),
        "mud_db": KnobRange(label: "Mud", min: -12, max: 12, step: 0.5, defaultValue: 0, unit: "dB"),
        "presence_db": KnobRange(label: "Presence", min: -12, max: 12, step: 0.5, defaultValue: 0, unit: "dB"),
        "air_db": KnobRange(label: "Air", min: -12, max: 12, step: 0.5, defaultValue: 0, unit: "dB"),
        "gain_db": KnobRange(label: "Gain", min: -12, max: 6, step: 0.5, defaultValue: 0, unit: "dB"),
    ]
    static let blendSlotCount = 3
    /// No "Mortimer" in it: with the wake word on, a muted mic hands the
    /// audio to the wake listener, and the preview must not wake it.
    static let defaultPreviewText = "Your next meeting starts in ten minutes. Shall I put the agenda on screen?"
    static let savedNotice = "Saved. Mortimer uses this from the next sentence."

    private(set) var state: TabState<VoiceTuningInfo> = .loading
    private(set) var selectedVoice = ""
    var values: [String: Double] = [:]
    var blendSlots: [BlendSlot] = []
    private(set) var savedValues: [String: Double] = [:]
    private(set) var savedSlots: [BlendSlot] = []
    var previewText = ""
    var autoReplay = true
    /// A released slider replays the comparison instead of the preview line.
    var compareOnRelease = false
    /// What is being heard ("Movie sample", "Your version"); nil for a preview.
    private(set) var nowPlaying: String?
    private(set) var notice: String?
    private(set) var phase: PreviewPhase = .idle
    private(set) var lastClip: PreviewClip?
    private(set) var isSaving = false
    /// True while a preview holds the microphone muted.
    private(set) var mutedByPreview = false

    @ObservationIgnored private let service: VoiceTuningService
    @ObservationIgnored private let player: PreviewPlaying
    @ObservationIgnored private var micIsEnabled: (() -> Bool)?
    @ObservationIgnored private var setMicEnabled: ((Bool) -> Void)?
    @ObservationIgnored private var previewTask: Task<Void, Never>?
    @ObservationIgnored private var loadTask: Task<Void, Never>?
    @ObservationIgnored private var preferredVoice: String?
    @ObservationIgnored private var warmTask: Task<Void, Never>?
    @ObservationIgnored private var generation = 0
    /// How often and how long to ask whether a loading voice is ready.
    @ObservationIgnored var warmPollSeconds = 1.0
    @ObservationIgnored var warmPollLimit = 90

    init(service: VoiceTuningService, player: PreviewPlaying? = nil) {
        self.service = service
        self.player = player ?? AVPreviewPlayer()
        previewText = Self.defaultPreviewText
    }

    // MARK: - Derived state

    var info: VoiceTuningInfo? {
        if case .loaded(let info) = state { return info }
        return nil
    }

    var voices: [TunableVoice] { info?.voices ?? [] }

    var selectedRow: TunableVoice? { voices.first { $0.voice == selectedVoice } }

    var isTunable: Bool { selectedRow?.tunable ?? false }

    /// The one-line reason the sliders are greyed out, if they are.
    var untunableNote: String? {
        guard let row = selectedRow, !row.tunable else { return nil }
        return row.note ?? "This voice isn't adjustable yet."
    }

    /// What the tab says under the voice picker: why it is greyed out, or a
    /// note the service has for a tunable voice (an old pitch helper, saved
    /// settings that could not be spoken).
    var voiceNote: String? {
        untunableNote ?? (isTunable ? selectedRow?.note : nil)
    }

    /// The clip to hear beside the selected voice, if it has one.
    var compareInfo: CompareClipInfo? { selectedRow?.compare }

    func supports(_ knob: String) -> Bool {
        isTunable && (selectedRow?.knobs.contains(knob) ?? false)
    }

    /// Every numeric knob of the selected voice: the shared ones, then any
    /// the service lists for this voice alone (Jarvis's expressiveness and
    /// advanced settings), in the service's order.
    var knobKeys: [String] {
        let extra = (selectedRow?.knobs ?? []).filter { $0 != "blend" && !Self.numericKeys.contains($0) }
        return Self.numericKeys + extra
    }

    /// The selected voice's own knobs in a group ("delivery", "advanced"),
    /// beyond the shared ones the tab always draws.
    func extraKeys(group: String) -> [String] {
        knobKeys.filter { !Self.numericKeys.contains($0) && (range($0).group ?? "advanced") == group }
    }

    func note(_ key: String) -> String? {
        selectedRow?.notes?[key] ?? info?.notes?[key]
    }

    var blendAvailable: Bool { supports("blend") }

    var blendVoices: [String] { info?.blend.voices ?? [] }

    func range(_ key: String) -> KnobRange {
        if let r = selectedRow?.ranges?[key], r.min < r.max { return r }
        if let r = info?.ranges[key], r.min < r.max { return r }
        return Self.fallbackRanges[key]
            ?? KnobRange(label: key, min: 0, max: 1, step: 0.01, defaultValue: 0, unit: "")
    }

    func value(_ key: String) -> Double { values[key] ?? range(key).defaultValue }

    func isModified(_ key: String) -> Bool {
        Swift.abs(value(key) - (savedValues[key] ?? range(key).defaultValue)) > 1e-9
    }

    var blendModified: Bool {
        Self.canonicalBlend(blendSlots, voice: selectedVoice)
            != Self.canonicalBlend(savedSlots, voice: selectedVoice)
    }

    /// "N changes not saved": changed sliders, with the blend counted once.
    var changedCount: Int {
        guard isTunable else { return 0 }
        let numeric = knobKeys.filter { supports($0) && isModified($0) }.count
        return numeric + (blendAvailable && blendModified ? 1 : 0)
    }

    var canSave: Bool { isTunable && changedCount > 0 && !isSaving }

    /// Normalised share of each slot, 0...1, for the "%" readouts.
    func share(ofSlot index: Int) -> Double {
        let total = blendSlots.filter { $0.voice != nil }.reduce(0.0) { $0 + Swift.max(0, $1.weight) }
        guard index < blendSlots.count, blendSlots[index].voice != nil, total > 0 else { return 0 }
        return Swift.max(0, blendSlots[index].weight) / total
    }

    /// Where the playhead is, 0...1, while a preview plays.
    var playbackProgress: Double {
        guard phase == .playing, let clip = lastClip, clip.durationSeconds > 0 else { return 0 }
        return Swift.min(1, player.currentTime / clip.durationSeconds)
    }

    /// The settings the sliders show now, in the service's shape.
    func currentSettings() -> VoiceSettings {
        var out: [String: Double] = [:]
        for key in knobKeys where supports(key) { out[key] = value(key) }
        let blend = blendAvailable ? Self.canonicalBlend(blendSlots, voice: selectedVoice) : []
        return VoiceSettings(values: out, blend: blend)
    }

    // MARK: - Blend helpers (pure)

    /// The blend to send: slots with a voice and a positive weight. Just the
    /// selected voice alone (or nothing at all) is "no blend" and sends [],
    /// which the service treats as the plain voice.
    static func canonicalBlend(_ slots: [BlendSlot], voice: String) -> [BlendPart] {
        let parts = slots.compactMap { slot -> BlendPart? in
            guard let name = slot.voice, slot.weight > 0 else { return nil }
            return BlendPart(voice: name, weight: slot.weight)
        }
        if parts.isEmpty || (parts.count == 1 && parts[0].voice == voice) { return [] }
        return parts
    }

    /// Slots for a saved blend: slot 0 is the voice itself (full weight when
    /// nothing is blended), then up to two others. A hand-edited file that
    /// blends three voices other than this one shows only the first two.
    static func slots(for voice: String, blend: [BlendPart]) -> [BlendSlot] {
        let own = blend.isEmpty ? 1.0 : (blend.first(where: { $0.voice == voice })?.weight ?? 0)
        var out = [BlendSlot(voice: voice, weight: own)]
        for part in blend where part.voice != voice && out.count < blendSlotCount {
            out.append(BlendSlot(voice: part.voice, weight: part.weight))
        }
        while out.count < blendSlotCount { out.append(BlendSlot(voice: nil, weight: 0)) }
        return out
    }

    static func initialVoice(_ info: VoiceTuningInfo, preferred: String? = nil) -> String {
        if let preferred, info.voices.contains(where: { $0.voice == preferred }) { return preferred }
        if info.voices.contains(where: { $0.voice == "bm_daniel" }) { return "bm_daniel" }
        return info.voices.first(where: { $0.tunable })?.voice ?? info.voices.first?.voice ?? ""
    }

    // MARK: - Microphone

    /// The voice session's own mic setter (JarvisClient.setMicEnabled), the
    /// same call the mic button makes.
    func attachMic(isEnabled: @escaping () -> Bool, setEnabled: @escaping (Bool) -> Void) {
        micIsEnabled = isEnabled
        setMicEnabled = setEnabled
    }

    var micControlAttached: Bool { micIsEnabled != nil && setMicEnabled != nil }

    private func muteMicForPreview() {
        guard !mutedByPreview, let isEnabled = micIsEnabled, let set = setMicEnabled else { return }
        if isEnabled() {
            set(false)
            mutedByPreview = true
        }
    }

    /// Unmutes only a mic this preview muted, and only if nobody has
    /// changed it since (it is still off).
    private func restoreMic() {
        guard mutedByPreview else { return }
        mutedByPreview = false
        if let isEnabled = micIsEnabled, let set = setMicEnabled, !isEnabled() {
            set(true)
        }
    }

    // MARK: - Loading, choosing a voice, reverting

    /// Loads once; a later call while loaded does nothing (unsaved slider
    /// positions survive a tab switch). Retries after an error.
    /// `preferred` is the voice Mortimer speaks with now; the tab opens on it.
    func start(preferred: String? = nil) {
        if let preferred { preferredVoice = preferred }
        guard info == nil, loadTask == nil else { return }
        loadTask = Task { [weak self] in
            await self?.reload()
            self?.loadTask = nil
        }
    }

    func reload() async {
        do {
            let next = try await service.info()
            state = .loaded(next)
            if selectedVoice.isEmpty || !next.voices.contains(where: { $0.voice == selectedVoice }) {
                selectedVoice = Self.initialVoice(next, preferred: preferredVoice)
            }
            applySaved()
            warmIfNeeded()
            notice = next.fileError.map { "Settings file \($0)" }
        } catch {
            let message = (error as? VoiceTuningError)?.message ?? error.localizedDescription
            if info == nil {
                state = .error(message)
            } else {
                notice = message
                values = savedValues
                blendSlots = savedSlots
            }
        }
    }

    /// Working values back to what the service has saved for this voice.
    private func applySaved() {
        guard let info else { return }
        let entry = info.saved[selectedVoice] ?? VoiceSettings()
        var saved: [String: Double] = [:]
        let own = selectedRow?.ranges
        for key in knobKeys {
            // A designed voice's own default first: Kokoro's 0 dB is not Jarvis's.
            saved[key] = entry.values[key] ?? own?[key]?.defaultValue
                ?? info.defaults.values[key] ?? range(key).defaultValue
        }
        savedValues = saved
        savedSlots = Self.slots(for: selectedVoice, blend: entry.blend)
        values = savedValues
        blendSlots = savedSlots
    }

    func select(_ voice: String) {
        guard voice != selectedVoice else { return }
        stopPreview()
        selectedVoice = voice
        notice = nil
        applySaved()
        warmIfNeeded()
    }

    /// A designed voice loads only when asked. Ask, then check until its
    /// sliders are there, so nobody has to connect to Mortimer first.
    private func warmIfNeeded() {
        warmTask?.cancel()
        warmTask = nil
        guard let row = selectedRow, row.engine == "designed", !row.tunable else { return }
        let voice = row.voice, service = self.service
        let pause = UInt64(warmPollSeconds * 1_000_000_000), limit = warmPollLimit
        warmTask = Task { [weak self] in
            guard (try? await service.warm(voice: voice)) != nil else { return }
            for _ in 0..<limit {
                try? await Task.sleep(nanoseconds: pause)
                guard !Task.isCancelled, let next = try? await service.info() else { return }
                guard let self, !Task.isCancelled, self.selectedVoice == voice else { return }
                guard next.voices.contains(where: { $0.voice == voice && $0.tunable }) else { continue }
                self.state = .loaded(next)
                self.applySaved()
                return
            }
        }
    }

    /// "Revert": stop, re-read what is saved, and show it.
    func revert() async {
        stopPreview()
        notice = nil
        await reload()
    }

    // MARK: - Editing

    func setValue(_ key: String, _ newValue: Double) {
        values[key] = newValue
    }

    func setBlendVoice(slot index: Int, _ voice: String?) {
        guard index > 0, index < blendSlots.count else { return }
        blendSlots[index].voice = voice
        if voice == nil { blendSlots[index].weight = 0 }
    }

    func setBlendWeight(slot index: Int, _ weight: Double) {
        guard index < blendSlots.count else { return }
        blendSlots[index].weight = Swift.min(1, Swift.max(0, weight))
    }

    /// Slider callback: a release replays the preview when auto-replay is on.
    func sliderEditingChanged(_ editing: Bool) {
        guard !editing, autoReplay, isTunable else { return }
        if compareOnRelease, compareInfo != nil { compare(.both) } else { preview() }
    }

    // MARK: - Preview

    func preview() {
        stopPreview()
        let text = previewText.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !text.isEmpty else {
            notice = "Type a line to preview."
            return
        }
        guard !selectedVoice.isEmpty else { return }
        generation += 1
        let gen = generation
        let voice = selectedVoice
        let tune: VoiceSettings? = isTunable ? currentSettings() : nil
        let started = Date()
        phase = .synthesizing
        notice = nil
        let service = self.service
        previewTask = Task { [weak self] in
            do {
                let audio = try await service.synthesize(text: text, voice: voice, tune: tune)
                guard let self, !Task.isCancelled, gen == self.generation else { return }
                self.startPlayback(audio, readySeconds: Date().timeIntervalSince(started), gen: gen)
            } catch is CancellationError {
                return
            } catch {
                guard let self, gen == self.generation else { return }
                self.phase = .idle
                self.notice = (error as? VoiceTuningError)?.message ?? error.localizedDescription
            }
        }
    }

    /// Plays the comparison clip and/or this voice saying the same words, with
    /// the sliders as they are now. For `.both` this voice is made first, so
    /// the two follow each other without a wait.
    func compare(_ mode: CompareMode) {
        stopPreview()
        guard let clip = compareInfo else { return }
        generation += 1
        let gen = generation, voice = selectedVoice, service = self.service
        let tune: VoiceSettings? = isTunable ? currentSettings() : nil
        let started = Date()
        phase = .synthesizing
        notice = nil
        previewTask = Task { [weak self] in
            do {
                var queue: [(String, PreviewAudio)] = []
                if mode != .yours { queue.append((clip.label, try await service.compareClip(voice: voice))) }
                if mode != .sample {
                    queue.append(("Your version", try await service.synthesize(text: clip.text, voice: voice, tune: tune)))
                }
                guard let self, !Task.isCancelled, gen == self.generation else { return }
                self.playQueue(queue[...], readySeconds: Date().timeIntervalSince(started), gen: gen)
            } catch is CancellationError {
                return
            } catch {
                guard let self, gen == self.generation else { return }
                self.phase = .idle
                self.notice = (error as? VoiceTuningError)?.message ?? error.localizedDescription
            }
        }
    }

    private func playQueue(_ queue: ArraySlice<(String, PreviewAudio)>, readySeconds: Double, gen: Int) {
        guard let (label, audio) = queue.first else { return }
        let rest = queue.dropFirst()
        nowPlaying = label
        startPlayback(audio, readySeconds: readySeconds, gen: gen) { [weak self] in
            guard let self, !rest.isEmpty else { return false }
            self.playQueue(rest, readySeconds: readySeconds, gen: gen)
            return true
        }
    }

    /// `then` runs when the clip ends and says whether it started another.
    private func startPlayback(_ audio: PreviewAudio, readySeconds: Double, gen: Int,
                               then: @escaping @MainActor () -> Bool = { false }) {
        guard audio.pcm.count >= 2, audio.sampleRate > 0 else {
            phase = .idle
            nowPlaying = nil
            restoreMic()
            notice = "The speech service sent no audio."
            return
        }
        let levels = WAV.levels(pcm: audio.pcm, buckets: 64)
        lastClip = PreviewClip(readySeconds: readySeconds,
                               durationSeconds: Double(audio.pcm.count / 2) / Double(audio.sampleRate),
                               peakDBFS: levels.peakDBFS, envelope: levels.envelope)
        muteMicForPreview()
        do {
            try player.play(wav: WAV.wrap(pcm: audio.pcm, sampleRate: audio.sampleRate)) { [weak self] in
                guard let self, gen == self.generation, !then() else { return }
                self.phase = .idle
                self.nowPlaying = nil
                self.restoreMic()
            }
            phase = .playing
        } catch {
            restoreMic()
            phase = .idle
            nowPlaying = nil
            notice = "Couldn't play the preview: \(error.localizedDescription)"
        }
    }

    /// Cancels a preview being synthesized or played, and gives the mic back.
    func stopPreview() {
        generation += 1
        previewTask?.cancel()
        previewTask = nil
        player.stop()
        phase = .idle
        nowPlaying = nil
        restoreMic()
    }

    // MARK: - Save

    /// "Use this voice": PUT /tuning/{voice}. The live bot picks it up on its
    /// next sentence, because the service re-reads the file.
    func save() async {
        guard canSave else { return }
        isSaving = true
        let voice = selectedVoice
        let settings = currentSettings()
        let snapshotValues = values
        let snapshotSlots = blendSlots
        do {
            try await service.save(voice: voice, settings: settings)
            if voice == selectedVoice {
                savedValues = snapshotValues
                savedSlots = snapshotSlots
            }
            if let next = try? await service.info() { state = .loaded(next) }
            notice = Self.savedNotice
        } catch {
            notice = (error as? VoiceTuningError)?.message ?? error.localizedDescription
        }
        isSaving = false
    }
}
