import XCTest
@testable import MortimerHost

/// WS-44 voice tuning tab: the model against an injected fake speech
/// service and a fake player. No network, no audio hardware.
@MainActor
final class VoiceTuningModelTests: XCTestCase {
    // MARK: - Fakes

    /// Main-actor isolated, so a test's yields are enough for its calls to
    /// finish (no hop to the global executor).
    @MainActor
    final class FakeService: VoiceTuningService {
        var infoValue: VoiceTuningInfo
        var infoError: VoiceTuningError?
        var synthError: VoiceTuningError?
        var saveError: VoiceTuningError?
        var audio = PreviewAudio(pcm: Data([0x00, 0x10, 0x00, 0xF0]), sampleRate: 24000)
        private(set) var synthCalls: [(text: String, voice: String, tune: VoiceSettings?)] = []
        private(set) var saves: [(voice: String, settings: VoiceSettings)] = []
        var clip = PreviewAudio(pcm: Data([0x01, 0x00, 0x02, 0x00]), sampleRate: 24000)
        private(set) var clipCalls: [String] = []
        private(set) var warmed: [String] = []
        /// What `info()` answers once a voice was asked to load.
        var afterWarm: VoiceTuningInfo?

        func compareClip(voice: String) async throws -> PreviewAudio {
            clipCalls.append(voice)
            return clip
        }

        func warm(voice: String) async throws {
            warmed.append(voice)
            if let afterWarm { infoValue = afterWarm }
        }

        init(info: VoiceTuningInfo) { infoValue = info }

        func info() async throws -> VoiceTuningInfo {
            if let infoError { throw infoError }
            return infoValue
        }

        func synthesize(text: String, voice: String, tune: VoiceSettings?) async throws -> PreviewAudio {
            synthCalls.append((text: text, voice: voice, tune: tune))
            if let synthError { throw synthError }
            return audio
        }

        func save(voice: String, settings: VoiceSettings) async throws {
            if let saveError { throw saveError }
            saves.append((voice: voice, settings: settings))
            var saved = infoValue.saved
            saved[voice] = settings
            infoValue = VoiceTuningInfo(saved: saved, defaults: infoValue.defaults, ranges: infoValue.ranges,
                                        notes: infoValue.notes, voices: infoValue.voices, blend: infoValue.blend,
                                        file: infoValue.file, fileError: infoValue.fileError)
        }
    }

    final class FakePlayer: PreviewPlaying {
        var currentTime: TimeInterval = 0
        private(set) var played: [Data] = []
        private(set) var stops = 0
        var finish: (@MainActor () -> Void)?

        func play(wav: Data, onFinish: @escaping @MainActor () -> Void) throws {
            played.append(wav)
            finish = onFinish
        }

        func stop() {
            stops += 1
            finish = nil
        }
    }

    final class Mic {
        var enabled: Bool
        private(set) var sets: [Bool] = []
        init(_ enabled: Bool) { self.enabled = enabled }
        func set(_ on: Bool) { sets.append(on); enabled = on }
    }

    static let kokoroKnobs = ["blend", "speed", "pitch_cents", "body_db", "mud_db", "presence_db", "air_db", "gain_db"]

    static func info(saved: [String: VoiceSettings] = [:]) -> VoiceTuningInfo {
        VoiceTuningInfo(
            saved: saved,
            defaults: VoiceSettings(values: ["speed": 1, "pitch_cents": 0, "body_db": 0, "mud_db": 0,
                                             "presence_db": 0, "air_db": 0, "gain_db": 0]),
            ranges: VoiceTuningModel.fallbackRanges,
            notes: ["pitch_cents": "Tape-style."],
            voices: [
                TunableVoice(voice: "bm_daniel", engine: "kokoro", tunable: true, knobs: kokoroKnobs, note: nil),
                TunableVoice(voice: "bm_george", engine: "kokoro", tunable: true, knobs: kokoroKnobs, note: nil),
                TunableVoice(voice: "designed:jarvis", engine: "designed", tunable: false, knobs: [],
                             note: "This voice is still loading (loading); its sliders appear once it is ready."),
            ],
            blend: BlendInfo(available: true, maxVoices: 3, voices: ["bm_daniel", "bm_fable", "bm_george"], reason: nil),
            file: "/tmp/tuning.json", fileError: nil)
    }

    /// Jarvis as a ready Full Isolation voice: its own knobs, ranges and notes,
    /// the way GET /tuning reports them (services/mortimer-speech/tuning.py).
    static let jarvisKnobs = ["speed", "pitch_cents", "expressiveness", "body_db", "mud_db", "presence_db",
                              "air_db", "gain_db", "overlap", "body_hz", "top_k"]
    static let jarvisRanges: [String: KnobRange] = [
        "speed": KnobRange(label: "Pace", min: 0.8, max: 1.25, step: 0.05, defaultValue: 1, unit: "x", group: "delivery"),
        "pitch_cents": KnobRange(label: "Pitch", min: -400, max: 600, step: 10, defaultValue: 100, unit: "cents",
                                 group: "delivery"),
        "expressiveness": KnobRange(label: "Expressiveness", min: 0.5, max: 1.1, step: 0.05, defaultValue: 0.9,
                                    unit: "", group: "delivery"),
        "body_db": KnobRange(label: "Body", min: -6, max: 6, step: 0.1, defaultValue: 1.9, unit: "dB", group: "tone"),
        "mud_db": KnobRange(label: "Mud", min: -6, max: 6, step: 0.1, defaultValue: -1.5, unit: "dB", group: "tone"),
        "presence_db": KnobRange(label: "Presence", min: -6, max: 6, step: 0.1, defaultValue: 1.8, unit: "dB",
                                 group: "tone"),
        "air_db": KnobRange(label: "Air", min: -6, max: 6, step: 0.05, defaultValue: 0.65, unit: "dB", group: "tone"),
        "gain_db": KnobRange(label: "Volume", min: -12, max: 6, step: 0.5, defaultValue: 0, unit: "dB", group: "tone"),
        "overlap": KnobRange(label: "Pitch smoothing", min: 3, max: 32, step: 1, defaultValue: 16, unit: "",
                             group: "advanced"),
        "body_hz": KnobRange(label: "Body centre", min: 120, max: 320, step: 5, defaultValue: 225, unit: "Hz",
                             group: "advanced"),
        "top_k": KnobRange(label: "Choices per step", min: 10, max: 100, step: 5, defaultValue: 50, unit: "",
                           group: "advanced"),
    ]

    static func jarvisInfo(saved: [String: VoiceSettings] = [:], knobs: [String] = VoiceTuningModelTests.jarvisKnobs,
                           note: String? = nil, compare: CompareClipInfo? = nil) -> VoiceTuningInfo {
        let base = info(saved: saved)
        var voices = base.voices.filter { $0.voice != "designed:jarvis" }
        voices.append(TunableVoice(voice: "designed:jarvis", engine: "designed", tunable: true, knobs: knobs,
                                   note: note, ranges: jarvisRanges,
                                   notes: ["pitch_cents": "Jarvis is normally raised by 100."], compare: compare))
        return VoiceTuningInfo(saved: saved, defaults: base.defaults, ranges: base.ranges, notes: base.notes,
                               voices: voices, blend: base.blend, file: base.file, fileError: nil)
    }

    private func makeModel(saved: [String: VoiceSettings] = [:], mic: Mic? = Mic(true),
                           info: VoiceTuningInfo? = nil)
        async -> (VoiceTuningModel, FakeService, FakePlayer)
    {
        let service = FakeService(info: info ?? Self.info(saved: saved))
        let player = FakePlayer()
        let model = VoiceTuningModel(service: service, player: player)
        if let mic {
            model.attachMic(isEnabled: { mic.enabled }, setEnabled: { mic.set($0) })
        }
        await model.reload()
        return (model, service, player)
    }

    /// Lets the preview Task run to its playback step.
    private func settle() async {
        for _ in 0..<10 {
            await Task.yield()
            try? await Task.sleep(nanoseconds: 2_000_000)
        }
    }

    // MARK: - Compare with a sample

    private static let clipInfo = CompareClipInfo(label: "Movie sample", text: "At your service.")

    func testBothPlaysTheSampleThenThisVoiceSayingTheSameWords() async {
        let mic = Mic(true)
        let (model, service, player) = await makeModel(mic: mic, info: Self.jarvisInfo(compare: Self.clipInfo))
        XCTAssertNil(model.compareInfo, "Daniel has no sample")
        model.select("designed:jarvis")
        XCTAssertEqual(model.compareInfo, Self.clipInfo)
        model.setValue("pitch_cents", 160)
        model.compare(.both)
        await settle()
        XCTAssertEqual(service.clipCalls, ["designed:jarvis"])
        XCTAssertEqual(service.synthCalls.map(\.text), ["At your service."])
        XCTAssertEqual(service.synthCalls.first?.tune?.values["pitch_cents"], 160, "unsaved sliders are heard")
        XCTAssertEqual(player.played, [WAV.wrap(pcm: service.clip.pcm, sampleRate: 24000)])
        XCTAssertEqual(model.nowPlaying, "Movie sample")
        XCTAssertFalse(mic.enabled)
        player.finish?()
        XCTAssertEqual(player.played.count, 2)
        XCTAssertEqual(player.played.last, WAV.wrap(pcm: service.audio.pcm, sampleRate: 24000))
        XCTAssertEqual(model.nowPlaying, "Your version")
        XCTAssertFalse(mic.enabled, "still muted between the two")
        player.finish?()
        XCTAssertNil(model.nowPlaying)
        XCTAssertEqual(model.phase, .idle)
        XCTAssertTrue(mic.enabled)
    }

    func testEitherSideAloneAndStopEndsTheComparison() async {
        let (model, service, player) = await makeModel(info: Self.jarvisInfo(compare: Self.clipInfo))
        model.select("designed:jarvis")
        model.compare(.sample)
        await settle()
        XCTAssertTrue(service.synthCalls.isEmpty, "the sample alone makes nothing")
        model.compare(.yours)
        await settle()
        XCTAssertEqual(service.clipCalls.count, 1)
        XCTAssertEqual(model.nowPlaying, "Your version")
        model.compare(.both)
        await settle()
        model.stopPreview()
        XCTAssertNil(model.nowPlaying)
        XCTAssertNil(player.finish, "nothing follows after Stop")
    }

    func testAReleasedSliderComparesOnlyWhenAskedTo() async {
        let (model, service, _) = await makeModel(info: Self.jarvisInfo(compare: Self.clipInfo))
        model.select("designed:jarvis")
        model.sliderEditingChanged(false)
        await settle()
        XCTAssertEqual(service.synthCalls.last?.text, VoiceTuningModel.defaultPreviewText)
        model.compareOnRelease = true
        model.sliderEditingChanged(false)
        await settle()
        XCTAssertEqual(service.synthCalls.last?.text, "At your service.")
        model.select("bm_daniel")
        model.sliderEditingChanged(false)
        await settle()
        XCTAssertEqual(service.synthCalls.last?.text, VoiceTuningModel.defaultPreviewText, "no sample: the usual preview")
    }

    // MARK: - A designed voice loads when chosen

    func testChoosingAVoiceThatIsNotLoadedLoadsItAndShowsItsSliders() async {
        let (model, service, _) = await makeModel()
        XCTAssertTrue(service.warmed.isEmpty, "Daniel needs no loading")
        model.warmPollSeconds = 0.001
        service.afterWarm = Self.jarvisInfo()
        model.select("designed:jarvis")
        XCTAssertFalse(model.isTunable)
        await settle()
        XCTAssertEqual(service.warmed, ["designed:jarvis"])
        XCTAssertTrue(model.isTunable)
        XCTAssertEqual(model.value("pitch_cents"), 100)
    }

    func testOpensOnTheVoiceInUse() {
        XCTAssertEqual(VoiceTuningModel.initialVoice(Self.jarvisInfo(), preferred: "designed:jarvis"), "designed:jarvis")
        XCTAssertEqual(VoiceTuningModel.initialVoice(Self.jarvisInfo(), preferred: "gone"), "bm_daniel")
        XCTAssertEqual(VoiceTuningModel.initialVoice(Self.jarvisInfo()), "bm_daniel")
    }

    // MARK: - Loading and changed count

    func testLoadsPicksDanielAndShowsSavedValues() async {
        let (model, _, _) = await makeModel(saved: ["bm_daniel": VoiceSettings(values: ["speed": 0.94])])
        XCTAssertEqual(model.selectedVoice, "bm_daniel")
        XCTAssertEqual(model.value("speed"), 0.94)
        XCTAssertEqual(model.value("gain_db"), 0)
        XCTAssertEqual(model.changedCount, 0)
        XCTAssertEqual(model.blendSlots.map(\.voice), ["bm_daniel", nil, nil])
        XCTAssertEqual(model.blendSlots.first?.weight, 1)
    }

    func testChangedCountCountsSlidersAndBlendOnce() async {
        let (model, _, _) = await makeModel()
        model.setValue("speed", 0.9)
        model.setValue("presence_db", 2)
        XCTAssertEqual(model.changedCount, 2)
        model.setBlendVoice(slot: 1, "bm_george")
        model.setBlendWeight(slot: 1, 0.3)
        model.setBlendVoice(slot: 2, "bm_fable")
        model.setBlendWeight(slot: 2, 0.2)
        XCTAssertEqual(model.changedCount, 3)
        model.setValue("speed", 1.0)
        XCTAssertEqual(model.changedCount, 2)
        XCTAssertTrue(model.canSave)
    }

    func testRevertRestoresSavedValues() async {
        let (model, _, _) = await makeModel(saved: ["bm_daniel": VoiceSettings(values: ["gain_db": -3])])
        model.setValue("gain_db", 4)
        model.setValue("pitch_cents", 100)
        XCTAssertEqual(model.changedCount, 2)
        await model.revert()
        XCTAssertEqual(model.value("gain_db"), -3)
        XCTAssertEqual(model.value("pitch_cents"), 0)
        XCTAssertEqual(model.changedCount, 0)
    }

    // MARK: - Save

    func testSavePayloadIsTheFullCurrentSettingsAndClearsTheCount() async {
        let (model, service, _) = await makeModel()
        model.setValue("speed", 0.94)
        model.setBlendVoice(slot: 1, "bm_george")
        model.setBlendWeight(slot: 0, 0.7)
        model.setBlendWeight(slot: 1, 0.3)
        await model.save()
        XCTAssertEqual(service.saves.count, 1)
        let saved = service.saves[0]
        XCTAssertEqual(saved.voice, "bm_daniel")
        XCTAssertEqual(saved.settings.values["speed"], 0.94)
        XCTAssertEqual(saved.settings.values.count, VoiceTuningModel.numericKeys.count)
        XCTAssertEqual(saved.settings.blend, [BlendPart(voice: "bm_daniel", weight: 0.7),
                                              BlendPart(voice: "bm_george", weight: 0.3)])
        XCTAssertEqual(model.changedCount, 0)
        XCTAssertEqual(model.notice, VoiceTuningModel.savedNotice)
        // Revert after a save shows what was saved, not the old values.
        await model.revert()
        XCTAssertEqual(model.value("speed"), 0.94)
    }

    func testPlainVoiceSavesAnEmptyBlend() async {
        let (model, service, _) = await makeModel()
        model.setValue("air_db", 1.5)
        await model.save()
        XCTAssertEqual(service.saves.first?.settings.blend, [])
    }

    func testSaveFailureKeepsTheChangesAndSaysWhy() async {
        let (model, service, _) = await makeModel()
        service.saveError = .unreachable
        model.setValue("speed", 1.2)
        await model.save()
        XCTAssertEqual(model.changedCount, 1)
        XCTAssertEqual(model.notice, VoiceTuningError.unreachable.message)
    }

    func testSettingsEncodeFlatForTheService() throws {
        let settings = VoiceSettings(values: ["speed": 0.94], blend: [BlendPart(voice: "bm_george", weight: 0.3)])
        let object = try XCTUnwrap(JSONSerialization.jsonObject(with: JSONEncoder().encode(settings)) as? [String: Any])
        XCTAssertEqual(object["speed"] as? Double, 0.94)
        let blend = try XCTUnwrap(object["blend"] as? [[String: Any]])
        XCTAssertEqual(blend.first?["voice"] as? String, "bm_george")
        let decoded = try JSONDecoder().decode(VoiceSettings.self, from: JSONEncoder().encode(settings))
        XCTAssertEqual(decoded, settings)
    }

    // MARK: - Designed voice

    func testDesignedVoiceIsNotTunableAndPreviewsWithoutTune() async {
        let (model, service, _) = await makeModel()
        model.select("designed:jarvis")
        XCTAssertFalse(model.isTunable)
        XCTAssertEqual(model.untunableNote,
                       "This voice is still loading (loading); its sliders appear once it is ready.")
        XCTAssertEqual(model.voiceNote, model.untunableNote)
        model.setValue("speed", 1.5)
        XCTAssertEqual(model.changedCount, 0)
        XCTAssertFalse(model.canSave)
        model.preview()
        await settle()
        XCTAssertEqual(service.synthCalls.last?.voice, "designed:jarvis")
        XCTAssertNil(service.synthCalls.last?.tune)
        // A slider release on an untunable voice does not replay.
        model.sliderEditingChanged(false)
        await settle()
        XCTAssertEqual(service.synthCalls.count, 1)
    }

    func testJarvisDrawsItsOwnKnobsRangesAndDefaults() async {
        let (model, _, _) = await makeModel(info: Self.jarvisInfo())
        model.select("designed:jarvis")
        XCTAssertTrue(model.isTunable)
        XCTAssertNil(model.voiceNote)
        XCTAssertEqual(model.value("pitch_cents"), 100)
        XCTAssertEqual(model.value("body_db"), 1.9)
        XCTAssertEqual(model.value("expressiveness"), 0.9)
        XCTAssertEqual(model.range("speed").label, "Pace")
        XCTAssertEqual(model.range("gain_db").label, "Volume")
        XCTAssertEqual(model.note("pitch_cents"), "Jarvis is normally raised by 100.")
        XCTAssertEqual(model.extraKeys(group: "delivery"), ["expressiveness"])
        XCTAssertEqual(model.extraKeys(group: "advanced"), ["overlap", "body_hz", "top_k"])
        XCTAssertFalse(model.blendAvailable)
        XCTAssertEqual(model.changedCount, 0)
        XCTAssertFalse(model.canSave)
        // Back on Daniel, Kokoro's own ranges and defaults are untouched.
        model.select("bm_daniel")
        XCTAssertEqual(model.value("pitch_cents"), 0)
        XCTAssertEqual(model.range("speed").label, "Speed")
        XCTAssertEqual(model.knobKeys, VoiceTuningModel.numericKeys)
        XCTAssertEqual(model.extraKeys(group: "advanced"), [])
    }

    func testJarvisPreviewAndSaveCarryItsKnobs() async {
        let (model, service, _) = await makeModel(info: Self.jarvisInfo())
        model.select("designed:jarvis")
        model.setValue("pitch_cents", 150)
        model.setValue("top_k", 30)
        XCTAssertEqual(model.changedCount, 2)
        model.sliderEditingChanged(false)
        await settle()
        let tune = service.synthCalls.last?.tune
        XCTAssertEqual(service.synthCalls.last?.voice, "designed:jarvis")
        XCTAssertEqual(tune?.values["pitch_cents"], 150)
        XCTAssertEqual(tune?.values["top_k"], 30)
        XCTAssertEqual(tune?.values["body_db"], 1.9)
        XCTAssertEqual(Set(tune?.values.keys.map { $0 } ?? []), Set(Self.jarvisKnobs))
        XCTAssertEqual(tune?.blend, [])
        await model.save()
        XCTAssertEqual(service.saves.last?.voice, "designed:jarvis")
        XCTAssertEqual(model.changedCount, 0)
    }

    func testJarvisSavedValuesAndOldHelperNote() async {
        let note = "Pace, pitch and pitch smoothing need the rebuilt pitch helper."
        let knobs = Self.jarvisKnobs.filter { !["speed", "pitch_cents", "overlap"].contains($0) }
        let (model, _, _) = await makeModel(info: Self.jarvisInfo(
            saved: ["designed:jarvis": VoiceSettings(values: ["mud_db": -3])], knobs: knobs, note: note))
        model.select("designed:jarvis")
        XCTAssertEqual(model.voiceNote, note)
        XCTAssertEqual(model.value("mud_db"), -3)
        XCTAssertEqual(model.value("presence_db"), 1.8)
        XCTAssertFalse(model.supports("pitch_cents"))
        XCTAssertTrue(model.supports("mud_db"))
        XCTAssertEqual(model.changedCount, 0)
        XCTAssertNil(model.currentSettings().values["pitch_cents"])
    }

    // MARK: - Preview, replay, busy and unreachable

    func testReleaseReplaysWithTheUnsavedValues() async {
        let (model, service, player) = await makeModel()
        model.setValue("pitch_cents", -150)
        model.sliderEditingChanged(true)
        await settle()
        XCTAssertTrue(service.synthCalls.isEmpty, "dragging must not replay")
        model.sliderEditingChanged(false)
        await settle()
        XCTAssertEqual(service.synthCalls.count, 1)
        XCTAssertEqual(service.synthCalls[0].tune?.values["pitch_cents"], -150)
        XCTAssertEqual(service.synthCalls[0].text, VoiceTuningModel.defaultPreviewText)
        XCTAssertEqual(player.played.count, 1)
        XCTAssertEqual(model.phase, .playing)
        XCTAssertEqual(player.played[0].prefix(4), Data("RIFF".utf8))
        model.autoReplay = false
        model.sliderEditingChanged(false)
        await settle()
        XCTAssertEqual(service.synthCalls.count, 1)
    }

    func testBusyAndUnreachableMessages() async {
        let (model, service, _) = await makeModel()
        service.synthError = .busy
        model.preview()
        await settle()
        XCTAssertEqual(model.notice, "Mortimer is speaking, try again in a moment.")
        XCTAssertEqual(model.phase, .idle)
        service.synthError = .unreachable
        model.preview()
        await settle()
        XCTAssertEqual(model.notice, "The speech service isn't running (127.0.0.1:7863).")
    }

    func testUnreachableOnLoadIsAnErrorStateThatRetries() async {
        let service = FakeService(info: Self.info())
        service.infoError = .unreachable
        let model = VoiceTuningModel(service: service, player: FakePlayer())
        await model.reload()
        guard case .error(let message) = model.state else { return XCTFail("expected .error") }
        XCTAssertEqual(message, VoiceTuningError.unreachable.message)
        service.infoError = nil
        await model.reload()
        XCTAssertNotNil(model.info)
    }

    func testHTTPErrorMapping() {
        let busy = Data(#"{"ok": false, "error": "x", "state": "busy"}"#.utf8)
        XCTAssertEqual(SpeechTuningHTTPClient.error(status: 503, body: busy), .busy)
        let loading = Data(#"{"ok": false, "error": "x", "state": "loading"}"#.utf8)
        XCTAssertEqual(SpeechTuningHTTPClient.error(status: 503, body: loading), .notReady("loading"))
        let bad = Data(#"{"ok": false, "error": "tune: speed must be between 0.5 and 2"}"#.utf8)
        XCTAssertEqual(SpeechTuningHTTPClient.error(status: 400, body: bad),
                       .refused(status: 400, message: "tune: speed must be between 0.5 and 2"))
        XCTAssertEqual(SpeechTuningHTTPClient.error(status: 500, body: Data()),
                       .refused(status: 500, message: "HTTP 500"))
    }

    func testANewPreviewCancelsTheOldOne() async {
        let (model, service, player) = await makeModel()
        model.preview()
        await settle()
        let first = try? XCTUnwrap(player.finish)
        model.preview()
        await settle()
        XCTAssertGreaterThanOrEqual(player.stops, 2)
        XCTAssertEqual(service.synthCalls.count, 2)
        // The first clip's late completion is ignored.
        first?()
        XCTAssertEqual(model.phase, .playing)
    }

    // MARK: - Microphone

    func testMicIsMutedForPlaybackAndRestoredAfter() async {
        let mic = Mic(true)
        let (model, _, player) = await makeModel(mic: mic)
        model.preview()
        await settle()
        XCTAssertFalse(mic.enabled)
        XCTAssertTrue(model.mutedByPreview)
        player.finish?()
        XCTAssertTrue(mic.enabled)
        XCTAssertFalse(model.mutedByPreview)
        XCTAssertEqual(mic.sets, [false, true])
    }

    func testAlreadyMutedMicStaysMuted() async {
        let mic = Mic(false)
        let (model, _, player) = await makeModel(mic: mic)
        model.preview()
        await settle()
        player.finish?()
        XCTAssertFalse(mic.enabled)
        XCTAssertEqual(mic.sets, [])
    }

    func testStoppingRestoresTheMicButNotIfTheUserChangedIt() async {
        let mic = Mic(true)
        let (model, _, _) = await makeModel(mic: mic)
        model.preview()
        await settle()
        model.stopPreview()
        XCTAssertTrue(mic.enabled)
        model.preview()
        await settle()
        XCTAssertFalse(mic.enabled)
        mic.set(true)            // the user unmuted by hand mid-preview
        model.stopPreview()
        XCTAssertTrue(mic.enabled)
        XCTAssertEqual(mic.sets, [false, true, false, true])
    }

    func testFailedSynthesisNeverTouchesTheMic() async {
        let mic = Mic(true)
        let (model, service, _) = await makeModel(mic: mic)
        service.synthError = .busy
        model.preview()
        await settle()
        XCTAssertEqual(mic.sets, [])
    }

    // MARK: - Pure helpers

    func testCanonicalBlendAndSlots() {
        XCTAssertEqual(VoiceTuningModel.canonicalBlend(
            [BlendSlot(voice: "bm_daniel", weight: 1), BlendSlot(voice: nil, weight: 0)], voice: "bm_daniel"), [])
        XCTAssertEqual(VoiceTuningModel.canonicalBlend(
            [BlendSlot(voice: "bm_daniel", weight: 0), BlendSlot(voice: "bm_george", weight: 0.4)], voice: "bm_daniel"),
            [BlendPart(voice: "bm_george", weight: 0.4)])
        let slots = VoiceTuningModel.slots(for: "bm_daniel", blend: [BlendPart(voice: "bm_george", weight: 0.3),
                                                                     BlendPart(voice: "bm_daniel", weight: 0.7)])
        XCTAssertEqual(slots, [BlendSlot(voice: "bm_daniel", weight: 0.7), BlendSlot(voice: "bm_george", weight: 0.3),
                               BlendSlot(voice: nil, weight: 0)])
    }

    func testWAVHeaderAndLevels() {
        let pcm = Data([0xFF, 0x7F, 0x00, 0x00, 0x01, 0x80, 0x00, 0x00])   // 32767, 0, -32767, 0
        let wav = WAV.wrap(pcm: pcm, sampleRate: 24000)
        XCTAssertEqual(wav.count, 44 + pcm.count)
        XCTAssertEqual(wav.prefix(4), Data("RIFF".utf8))
        XCTAssertEqual(wav.subdata(in: 8..<12), Data("WAVE".utf8))
        XCTAssertEqual(wav.subdata(in: 24..<28), Data([0xC0, 0x5D, 0x00, 0x00]))    // 24000 LE
        XCTAssertEqual(wav.suffix(pcm.count), pcm)
        let levels = WAV.levels(pcm: pcm, buckets: 2)
        XCTAssertEqual(levels.peakDBFS, 0, accuracy: 1e-9)
        XCTAssertEqual(levels.envelope, [1, 1])
    }

    func testFormatting() {
        XCTAssertEqual(VoiceTab.format(0.94, unit: "x"), "0.94×")
        XCTAssertEqual(VoiceTab.format(-150, unit: "cents"), "-150¢")
        XCTAssertEqual(VoiceTab.format(2, unit: "dB"), "+2.0 dB")
        XCTAssertEqual(VoiceTab.format(2850, unit: "Hz", step: 50), "2850 Hz")
        XCTAssertEqual(VoiceTab.format(16, unit: "", step: 1), "16")
        XCTAssertEqual(VoiceTab.format(0.9, unit: "", step: 0.05), "0.90")
        XCTAssertEqual(VoiceTab.displayName("bm_daniel"), "Daniel (bm_daniel)")
        XCTAssertEqual(VoiceTab.displayName("designed:jarvis"), "Jarvis (designed)")
    }

    func testDrawerHasTheVoiceTabLast() {
        XCTAssertEqual(DrawerState.tabKeys.last, "voice")
        XCTAssertEqual(DrawerState.tabLabels["voice"], "Voice")
        XCTAssertEqual(DrawerState.tabKeys.count, 9)
        XCTAssertEqual(Set(DrawerState.tabKeys).count, DrawerState.tabKeys.count)
    }
}
