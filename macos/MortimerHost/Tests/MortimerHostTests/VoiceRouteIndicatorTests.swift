import XCTest
import SwiftUI
import JarvisKit
@testable import MortimerHost

/// The local/cloud indicator: a three-part ring on the orb that is always
/// there, and words in the one status line only when they are news (on
/// connect, on a change) or while the pointer rests on the orb.
@MainActor
final class VoiceRouteIndicatorTests: XCTestCase {
    private let summary = "Voice on this Mac · hearing and thinking in the cloud"
    private let providers = "Kokoro on this Mac · Deepgram and Claude subscription in the cloud"
    private let detail = "Hearing: Deepgram, in the cloud · Thinking: Claude subscription, in the cloud · Voice: Kokoro, on this Mac"

    private func routes(summary: String? = nil, providers: String? = nil, detail: String? = nil) -> VoiceRoutes {
        VoiceRoutes(
            hearing: .init(place: .cloud, onThisMac: false, provider: "Deepgram", detail: nil),
            thinking: .init(place: .cloud, onThisMac: false, provider: "Claude subscription", detail: nil),
            voice: .init(place: .local, onThisMac: true, provider: "Kokoro", detail: "bm_daniel"),
            summary: summary, providers: providers, detail: detail)
    }

    private func presentation(_ activity: VoicePresentationState.Activity,
                              assistantSpeaking: Bool = false) -> VoicePresentationState {
        VoicePresentationState(activity: activity, userLevel: 0, outputLevel: assistantSpeaking ? 0.3 : nil,
                               microphoneMuted: activity == .muted, assistantSpeaking: assistantSpeaking)
    }

    private func derive(connection: JarvisClient.ConnectionState = .connected,
                        activity: VoicePresentationState.Activity = .listening,
                        needsYou: Bool = false, output: String? = nil, gate: String? = nil,
                        input: String? = nil, routeLine: String?, routeDetail: String? = nil) -> OrbStatus {
        OrbStatus.derive(connection: connection, presentation: presentation(activity), needsYou: needsYou,
                         audioOutputNotice: output, speakerGateNotice: gate, audioInputNotice: input,
                         routeLine: routeLine, routeDetail: routeDetail)
    }

    // MARK: The one status line

    func testRouteLineReplacesThePlainVoiceStateAndCarriesTheDetailAsTooltip() {
        XCTAssertEqual(derive(routeLine: summary, routeDetail: detail),
                       OrbStatus(text: summary, tone: .quiet, action: nil, detail: detail))
        XCTAssertEqual(derive(activity: .assistant, routeLine: summary).text, summary)
    }

    func testWithoutNewsTheLineIsThePlainStateWithTheDetailStillOnHover() {
        XCTAssertEqual(derive(routeLine: nil, routeDetail: detail),
                       OrbStatus(text: "Listening", tone: .quiet, action: nil, detail: detail))
        XCTAssertEqual(derive(routeLine: "", routeDetail: nil),
                       OrbStatus(text: "Listening", tone: .quiet, action: nil))
    }

    func testRouteLineNeverHidesAnythingThatNeedsTheUser() {
        XCTAssertEqual(derive(connection: .offline, routeLine: summary).text, "Not connected")
        XCTAssertEqual(derive(connection: .failed("x"), routeLine: summary).text, "Couldn't connect")
        XCTAssertEqual(derive(connection: .connecting, routeLine: summary).text, "Connecting")
        XCTAssertEqual(derive(output: "Output moved", routeLine: summary).text, "Output moved")
        XCTAssertEqual(derive(needsYou: true, routeLine: summary).text, "Needs your approval")
        XCTAssertEqual(derive(gate: "Voice not recognized", routeLine: summary).text, "Voice not recognized")
        XCTAssertEqual(derive(input: "Mic set to MacBook Air", routeLine: summary).text, "Mic set to MacBook Air")
        XCTAssertEqual(derive(activity: .muted, routeLine: summary).text, "Muted")
    }

    func testExistingCallersWithoutRouteArgumentsAreUnchanged() {
        let status = OrbStatus.derive(connection: .connected, presentation: presentation(.listening),
                                      needsYou: false, audioOutputNotice: nil, speakerGateNotice: nil,
                                      audioInputNotice: nil)
        XCTAssertEqual(status, OrbStatus(text: "Listening", tone: .quiet, action: nil))
    }

    // MARK: Which words, when

    func testNoRoutesMeansNoWordsEvenIfANoticeLingers() {
        XCTAssertNil(AdaptiveStageView.routeLine(routes: nil, hoverRested: true, notice: summary))
        XCTAssertNil(AdaptiveStageView.routeLine(routes: nil, hoverRested: false, notice: summary))
    }

    func testWordsShowOnlyWhileNewsOrWhileThePointerRests() {
        let live = routes(summary: summary, providers: providers, detail: detail)
        XCTAssertNil(AdaptiveStageView.routeLine(routes: live, hoverRested: false, notice: nil),
                     "at rest the ring speaks for itself")
        XCTAssertEqual(AdaptiveStageView.routeLine(routes: live, hoverRested: false, notice: summary), summary)
        XCTAssertEqual(AdaptiveStageView.routeLine(routes: live, hoverRested: true, notice: nil), providers)
        XCTAssertEqual(AdaptiveStageView.routeLine(routes: live, hoverRested: true, notice: summary), providers)
    }

    func testHoverFallsBackToTheSummaryThenToNothingForAnOlderBot() {
        XCTAssertEqual(AdaptiveStageView.routeLine(routes: routes(summary: summary), hoverRested: true, notice: nil),
                       summary)
        XCTAssertNil(AdaptiveStageView.routeLine(routes: routes(), hoverRested: true, notice: nil))
        XCTAssertNil(AdaptiveStageView.routeLine(routes: routes(providers: ""), hoverRested: true, notice: nil))
    }

    // MARK: The model under the orb

    func testModelLineShowsTheReportedModelAndNothingElse() {
        func reported(_ model: String?) -> VoiceRoutes {
            VoiceRoutes(hearing: .unknown, thinking: .unknown, voice: .unknown, model: model)
        }
        XCTAssertEqual(AdaptiveStageView.modelLine(routes: reported("Opus 5.5")), "Opus 5.5")
        XCTAssertNil(AdaptiveStageView.modelLine(routes: reported(nil)), "an older bot does not send one")
        XCTAssertNil(AdaptiveStageView.modelLine(routes: reported("  ")))
        XCTAssertNil(AdaptiveStageView.modelLine(routes: nil), "offline shows no stale model")
    }

    func testVoiceLineNamesTheVoiceBeingHeard() {
        func reported(_ voice: String?) -> VoiceRoutes {
            VoiceRoutes(hearing: .unknown, thinking: .unknown, voice: .unknown, voiceName: voice)
        }
        XCTAssertEqual(AdaptiveStageView.voiceLine(routes: reported("Jarvis")), "Voice: Jarvis")
        XCTAssertEqual(AdaptiveStageView.voiceLine(routes: reported("Daniel (Jarvis not ready)")),
                       "Voice: Daniel (Jarvis not ready)")
        XCTAssertNil(AdaptiveStageView.voiceLine(routes: reported(nil)), "an older bot does not send one")
        XCTAssertNil(AdaptiveStageView.voiceLine(routes: reported("  ")))
        XCTAssertNil(AdaptiveStageView.voiceLine(routes: nil), "offline shows no stale voice")
    }

    // MARK: The key to the ring (Larry, 2026-12-24)

    func testTheKeySaysWhatEachColourMeansForThisSession() {
        let mac = VoiceRoutes.Part(place: .local, onThisMac: true, provider: "Kokoro", detail: nil)
        let own = VoiceRoutes.Part(place: .local, onThisMac: false, provider: "Local model", detail: nil)
        let cloud = VoiceRoutes.Part(place: .cloud, onThisMac: false, provider: "Deepgram", detail: nil)
        func rows(_ hearing: VoiceRoutes.Part, _ thinking: VoiceRoutes.Part, _ voice: VoiceRoutes.Part) -> [String] {
            VoiceRouteLegend.rows(VoiceRoutes(hearing: hearing, thinking: thinking, voice: voice)).map(\.text)
        }
        XCTAssertEqual(rows(cloud, cloud, mac), ["On this Mac: voice", "In the cloud: hearing, thinking"])
        XCTAssertEqual(rows(mac, mac, mac), ["On this Mac: hearing, thinking, voice"])
        XCTAssertEqual(rows(.unknown, own, mac),
                       ["On your hardware: thinking", "On this Mac: voice", "Not reported: hearing"])
    }

    /// Capture for a person to look at; the layout has room for the key.
    func testTheKeyFitsUnderTheOrb() throws {
        let routes = VoiceRoutes(hearing: .init(place: .cloud, onThisMac: false, provider: "Deepgram", detail: nil),
                                 thinking: .init(place: .cloud, onThisMac: false, provider: "Claude", detail: nil),
                                 voice: .init(place: .local, onThisMac: true, provider: "Kokoro", detail: nil), model: "Opus 5.6")
        let view = NSHostingView(rootView: VStack(spacing: 4) {
            VoiceRouteRing(routes: routes).frame(width: 260, height: 220)
            Text("Opus 5.6").font(.caption).foregroundStyle(AppTheme.textDim)
            Text("Voice: Daniel (Jarvis not ready)").font(.caption).foregroundStyle(AppTheme.textDim)
            VoiceRouteLegend(routes: routes)
        }.padding(12).background(AppTheme.bg))
        XCTAssertLessThanOrEqual(NSHostingView(rootView: VoiceRouteLegend(routes: routes)).fittingSize.width,
                                 AdaptiveLayoutMetrics.voiceRailWidth - 24)
        view.frame = CGRect(origin: .zero, size: view.fittingSize)
        let window = NSWindow(contentRect: view.frame, styleMask: [.borderless], backing: .buffered, defer: false)
        window.isReleasedWhenClosed = false
        window.contentView = view
        window.orderFrontRegardless()
        defer { closeRenderingFixtureWindow(window) }
        RunLoop.main.run(until: Date().addingTimeInterval(0.4))
        guard let directory = ProcessInfo.processInfo.environment["PROBE_DIR"] else { return }
        let process = Process()
        process.executableURL = URL(fileURLWithPath: "/usr/sbin/screencapture")
        process.arguments = ["-x", "-o", "-l\(window.windowNumber)", "\(directory)/orb-key.png"]
        try process.run(); process.waitUntilExit()
    }

    // MARK: The news timer

    func testRouteNoticeFadesAndANewOneRestartsTheClock() async throws {
        let notices = ConsoleNoticeState()
        XCTAssertNil(notices.routeNotice)
        // Wide margins: first would clear at 0.4 s, second clears at 1.2 s.
        notices.showRouteNotice("first", seconds: 0.4)
        XCTAssertEqual(notices.routeNotice, "first")
        try await Task.sleep(nanoseconds: 200_000_000)
        notices.showRouteNotice("second", seconds: 1.0)
        try await Task.sleep(nanoseconds: 400_000_000)
        XCTAssertEqual(notices.routeNotice, "second", "the first notice's timer must not clear the second")
        try await Task.sleep(nanoseconds: 1_200_000_000)
        XCTAssertNil(notices.routeNotice)
    }

    func testClearRouteNoticeIsImmediateAndCancelsTheTimer() async throws {
        let notices = ConsoleNoticeState()
        notices.showRouteNotice("gone", seconds: 0.1)
        notices.clearRouteNotice()
        XCTAssertNil(notices.routeNotice)
        notices.showRouteNotice("stays", seconds: 5)
        try await Task.sleep(nanoseconds: 250_000_000)
        XCTAssertEqual(notices.routeNotice, "stays")
    }

    func testTheNewsLineOutlastsAGlanceButIsNotPermanent() {
        XCTAssertGreaterThanOrEqual(VoiceRouteTuning.newsSeconds, 4)
        XCTAssertLessThanOrEqual(VoiceRouteTuning.newsSeconds, 10)
        XCTAssertGreaterThan(VoiceRouteTuning.hoverDelaySeconds, 0.35,
                             "longer than the orb's 350 ms push-to-talk hold, so reaching for the mic does not flip the line")
    }

    // MARK: The ring

    func testThreeArcsClockwiseFromTheTopWithGapsAndNoOverlap() {
        let arcs = VoiceRouteRingGeometry.arcs()
        XCTAssertEqual(arcs.count, 3)
        let gap = VoiceRouteRingGeometry.gapDegrees
        XCTAssertEqual(arcs[0].startDegrees, -90 + gap / 2, accuracy: 0.0001, "hearing starts just past 12 o'clock")
        for arc in arcs {
            XCTAssertEqual(arc.endDegrees - arc.startDegrees, 120 - gap, accuracy: 0.0001)
        }
        for (current, next) in zip(arcs, arcs.dropFirst()) {
            XCTAssertEqual(next.startDegrees - current.endDegrees, gap, accuracy: 0.0001)
        }
        let wrap = (arcs[0].startDegrees + 360) - arcs[2].endDegrees
        XCTAssertEqual(wrap, gap, accuracy: 0.0001, "voice ends one gap before hearing starts")
        XCTAssertTrue(VoiceRouteRingGeometry.arcs(count: 0).isEmpty)
    }

    func testRingSitsOutsideTheOrbsOwnMarksAndInsideEverySlot() {
        // CometOrbRenderer: glass radius = 0.255 of the smaller side; its own
        // marks reach 1.14 of that, the needs-you ring 1.12.
        XCTAssertEqual(VoiceRouteRingGeometry.orbRadiusFraction, 0.255)
        XCTAssertGreaterThan(VoiceRouteRingGeometry.ringRadiusFactor, 1.14 + 0.1)
        let slots = [CGSize(width: 260, height: AdaptiveLayoutMetrics.railOrbSlotHeight),
                     CGSize(width: 220, height: 180), CGSize(width: 1200, height: 150),
                     CGSize(width: AdaptiveLayoutMetrics.restOrbSlotMin, height: AdaptiveLayoutMetrics.restOrbSlotMin),
                     CGSize(width: AdaptiveLayoutMetrics.restOrbSlotMax, height: AdaptiveLayoutMetrics.restOrbSlotMax)]
        for slot in slots {
            let radius = VoiceRouteRingGeometry.radius(in: slot)
            let outer = radius + VoiceRouteRingGeometry.lineWidth(radius: radius) / 2
            XCTAssertLessThan(outer * 2, Double(min(slot.width, slot.height)), "\(slot)")
            XCTAssertGreaterThanOrEqual(VoiceRouteRingGeometry.lineWidth(radius: radius), 2)
        }
        XCTAssertEqual(VoiceRouteRingGeometry.radius(in: .zero), 0)
    }

    func testLocalAndCloudDifferInMoreThanColour() {
        let local = VoiceRouteArcStyle.style(for: .local)
        let cloud = VoiceRouteArcStyle.style(for: .cloud)
        let unknown = VoiceRouteArcStyle.style(for: .unknown)
        XCTAssertEqual(local, VoiceRouteArcStyle(weight: .heavy, dashed: false))
        XCTAssertEqual(cloud, VoiceRouteArcStyle(weight: .light, dashed: false))
        XCTAssertEqual(unknown, VoiceRouteArcStyle(weight: .light, dashed: true))
        XCTAssertNotEqual(local.weight, cloud.weight)
        XCTAssertNotEqual(cloud.dashed, unknown.dashed, "not reported must not look like cloud")
    }

    func testVoiceOverGetsTheBotsSentenceOrPlainWords() {
        XCTAssertEqual(VoiceRouteRing.spokenValue(routes(detail: detail)), detail)
        XCTAssertEqual(VoiceRouteRing.spokenValue(routes()),
                       "Hearing: in the cloud, Thinking: in the cloud, Voice: on this Mac")
        let elsewhere = VoiceRoutes(hearing: .unknown, thinking: .init(place: .local, onThisMac: false,
                                    provider: "Local model", detail: nil), voice: .unknown)
        XCTAssertEqual(VoiceRouteRing.spokenValue(elsewhere),
                       "Hearing: not reported, Thinking: on your own hardware, Voice: not reported")
    }
}
