import XCTest
@testable import JarvisKit

final class AppMessageTests: XCTestCase {
    private func fixture(_ name: String) throws -> Data {
        guard let url = Bundle.module.url(forResource: name, withExtension: "json", subdirectory: "Fixtures") else {
            let flatURL = Bundle.module.url(forResource: name, withExtension: "json")
            return try Data(contentsOf: XCTUnwrap(flatURL))
        }
        return try Data(contentsOf: url)
    }

    func testDecodeAgentWorking() throws {
        let data = try fixture("agent_working")
        let message = try XCTUnwrap(try AppMessage.decode(frame: data))
        guard case .agentWorking(let w) = message else { return XCTFail("expected .agentWorking") }
        XCTAssertEqual(w.runId, "r-1")
        XCTAssertEqual(w.model, "claude-sonnet-5")
        XCTAssertEqual(w.modelFallback, false)
        XCTAssertEqual(w.task, "compare hosts")
    }

    func testDecodeConsoleResultFromRTVIEnvelope() throws {
        let json = """
        {"id":"m","label":"rtvi-ai","type":"server-message","data":
          {"type":"console/result","version":1,"session_id":"00000000-0000-4000-8000-000000000001","generation":"00000000-0000-4000-8000-000000000002","request_id":"00000000-0000-4000-8000-000000000003","status":"ok","code":"inventory","summary":"ready"}}
        """
        let message = try XCTUnwrap(try AppMessage.decode(frame: Data(json.utf8)))
        guard case .consoleResult(let result) = message else { return XCTFail("expected .consoleResult") }
        XCTAssertEqual(result.code, "inventory")
    }

    func testDecodeInputStatusKeepsTerminalCode() throws {
        let json = """
        {"type":"input/status","version":1,"status":"error","code":"cancelled","summary":"Shared content cancelled.","request_id":"00000000-0000-4000-8000-000000000003"}
        """
        let message = try XCTUnwrap(try AppMessage.decode(frame: Data(json.utf8)))
        guard case .inputStatus(let status) = message else { return XCTFail("expected .inputStatus") }
        XCTAssertEqual(status.code, "cancelled")
        XCTAssertEqual(status.requestID?.uuidString, "00000000-0000-4000-8000-000000000003")
    }

    func testDecodeInputAcceptAndChunkAck() throws {
        let acceptJSON = """
        {"type":"input/accept","version":1,"session_id":"00000000-0000-4000-8000-000000000001","generation":"00000000-0000-4000-8000-000000000002","batch_id":"00000000-0000-4000-8000-000000000003","transfer_id":"00000000-0000-4000-8000-000000000004","temporary_content_mode":true,"max_chunk_bytes":16384}
        """
        let acceptMessage = try XCTUnwrap(try AppMessage.decode(frame: Data(acceptJSON.utf8)))
        guard case .inputAccept(let accept) = acceptMessage else { return XCTFail("expected .inputAccept") }
        XCTAssertTrue(accept.temporaryContentMode)
        XCTAssertEqual(accept.maxChunkBytes, 16 * 1024)

        let ackJSON = """
        {"type":"input/ack","version":1,"transfer_id":"00000000-0000-4000-8000-000000000004","attachment_id":"00000000-0000-4000-8000-000000000005","sequence":2}
        """
        let ackMessage = try XCTUnwrap(try AppMessage.decode(frame: Data(ackJSON.utf8)))
        guard case .inputAck(let ack) = ackMessage else { return XCTFail("expected .inputAck") }
        XCTAssertEqual(ack.sequence, 2)
    }

    func testDecodeInputOfferPreservesBoundedApprovalMetadata() throws {
        let json = """
        {"type":"input/offer","version":1,"session_id":"00000000-0000-4000-8000-000000000001","generation":"00000000-0000-4000-8000-000000000002","request_id":"00000000-0000-4000-8000-000000000003","batch_id":"00000000-0000-4000-8000-000000000004","attachment_ids":["00000000-0000-4000-8000-000000000005"],"question":"Explain this.","profile":{"id":"vision","label":"Configured vision"}}
        """
        let message = try XCTUnwrap(try AppMessage.decode(frame: Data(json.utf8)))
        guard case .inputOffer(let offer) = message else { return XCTFail("expected .inputOffer") }
        XCTAssertEqual(offer.attachmentIDs.count, 1)
        XCTAssertEqual(offer.profile.label, "Configured vision")
    }

    func testDecodeInputConsentPreservesSpokenDecisionIdentity() throws {
        let session = UUID(), generation = UUID(), batch = UUID(), turn = UUID()
        let data = try JSONEncoder().encode(InputConsent(sessionID: session,
            generation: generation, batchID: batch, approved: true, userTurnID: turn))
        let message = try XCTUnwrap(AppMessage.decode(frame: data))
        guard case .inputConsent(let consent) = message else {
            return XCTFail("expected input consent")
        }
        XCTAssertEqual(consent.batchID, batch)
        XCTAssertEqual(consent.userTurnID, turn)
        XCTAssertTrue(consent.approved)
    }

    func testDecodeAgentDone() throws {
        let data = try fixture("agent_done")
        let message = try XCTUnwrap(try AppMessage.decode(frame: data))
        guard case .agentDone(let d) = message else { return XCTFail("expected .agentDone") }
        XCTAssertEqual(d.ok, false)
        XCTAssertEqual(d.detail, "tool failed")
    }

    func testDecodeAgentDoneMissingOkDefaultsTrue() throws {
        let json = """
        {"id":"m","label":"rtvi-ai","type":"server-message","data":
          {"type":"agent","name":"analyst","display_name":"Analyst","state":"done","detail":"tool failed"}}
        """
        let message = try XCTUnwrap(try AppMessage.decode(frame: Data(json.utf8)))
        guard case .agentDone(let d) = message else { return XCTFail("expected .agentDone") }
        XCTAssertEqual(d.ok, true)   // agentRuns.ts:362
    }

    func testDecodeAgentTool() throws {
        let data = try fixture("agent_tool")
        let message = try XCTUnwrap(try AppMessage.decode(frame: data))
        guard case .agentTool(let t) = message else { return XCTFail("expected .agentTool") }
        XCTAssertEqual(t.tool, "selfedit_start")
    }

    func testDecodeAgentActivityWithPlannerModel() throws {
        let data = try fixture("agent_activity")
        let message = try XCTUnwrap(try AppMessage.decode(frame: data))
        guard case .agentActivity(let a) = message else { return XCTFail("expected .agentActivity") }
        XCTAssertEqual(a.latencyMs, 812)
        XCTAssertEqual(a.plannerModel, "claude-opus-4")
    }

    func testDecodeAgentActivityWithoutPlannerModel() throws {
        let json = """
        {"id":"m","label":"rtvi-ai","type":"server-message","data":
          {"type":"agent_activity","name":"developer","run_id":"r-3","tool":"web_search","ok":true,"latency_ms":300}}
        """
        let message = try XCTUnwrap(try AppMessage.decode(frame: Data(json.utf8)))
        guard case .agentActivity(let a) = message else { return XCTFail("expected .agentActivity") }
        XCTAssertNil(a.plannerModel)
    }

    func testDecodeDisplayWindowSurface() throws {
        let data = try fixture("display_window")
        let message = try XCTUnwrap(try AppMessage.decode(frame: data))
        guard case .display(let p) = message else { return XCTFail("expected .display") }
        XCTAssertEqual(p.surface, .window)
        XCTAssertEqual(p.ts, 1_756_200_000)
    }

    func testDecodeDisplayMissingSurfaceDefaultsToDrawer() throws {
        let json = """
        {"id":"m","label":"rtvi-ai","type":"server-message","data":
          {"type":"display","display":{"kind":"markdown","title":"t","body":"b"}}}
        """
        let message = try XCTUnwrap(try AppMessage.decode(frame: Data(json.utf8)))
        guard case .display(let p) = message else { return XCTFail("expected .display") }
        XCTAssertEqual(p.surface, .drawer)   // App.tsx:238-240
    }

    func testDecodeDisplayUnknownSurfaceDefaultsToDrawer() throws {
        let json = """
        {"id":"m","label":"rtvi-ai","type":"server-message","data":
          {"type":"display","display":{"kind":"markdown","surface":"hologram"}}}
        """
        let message = try XCTUnwrap(try AppMessage.decode(frame: Data(json.utf8)))
        guard case .display(let p) = message else { return XCTFail("expected .display") }
        XCTAssertEqual(p.surface, .drawer)
    }

    func testDecodeDisplayHandoffPayloadIgnoresInnerType() throws {
        let json = """
        {"id":"m","label":"rtvi-ai","type":"server-message","data":
          {"type":"display","display":{"type":"display","surface":"window","tool":"show_commands",
           "title":"Run this","commands":["ls -la"],"note":"then copy","expect_output":true}}}
        """
        let message = try XCTUnwrap(try AppMessage.decode(frame: Data(json.utf8)))
        guard case .display(let p) = message else { return XCTFail("expected .display") }
        XCTAssertEqual(p.commands, ["ls -la"])
        XCTAssertEqual(p.expectOutput, true)
    }

    func testDecodeDisplayClipboardPayload() throws {
        let json = """
        {"id":"m","label":"rtvi-ai","type":"server-message","data":
          {"type":"display","display":{"type":"display","surface":"window","tool":"read_clipboard",
           "title":"Read from your clipboard","content":"secret text","chars":11,"truncated":false}}}
        """
        let message = try XCTUnwrap(try AppMessage.decode(frame: Data(json.utf8)))
        guard case .display(let p) = message else { return XCTFail("expected .display") }
        XCTAssertEqual(p.content, "secret text")
        XCTAssertEqual(p.chars, 11)
    }

    func testDecodeDisplayRadarBasemap() throws {
        let json = """
        {"id":"m","label":"rtvi-ai","type":"server-message","data":
          {"type":"display","display":{"kind":"image","images":["a.png","b.png"],
           "basemap_images":["base-a.png","base-b.png"]}}}
        """
        let message = try XCTUnwrap(try AppMessage.decode(frame: Data(json.utf8)))
        guard case .display(let p) = message else { return XCTFail("expected .display") }
        XCTAssertNotNil(p.images)
        XCTAssertNotNil(p.basemapImages)
        XCTAssertEqual(p.basemapImages?.count, p.images?.count)
    }

    // WS-15 PR 2: the structured weather card rides on the display payload.
    private func weatherFrame(schema: Int = 1, extra: String = "") -> Data {
        let json = """
        {"id":"m","label":"rtvi-ai","type":"server-message","data":
          {"type":"display","display":{"kind":"weather","surface":"window","title":"Weather — Folly Beach, SC",
           "body":"In Folly Beach it's 82°F.","images":[],"basemap_images":[],
           "weather":{"schema":\(schema),
             "place":{"label":"Folly Beach, SC","lat":32.6611,"lon":-79.928,"source":"device","approximate":false},
             "units":"imperial",
             "now":{"temp":"82°","condition":"Clear","humidity":"72%","wind":"E 10 mph","symbol":"sun.max.fill"},
             "days":[{"name":"Wed","high":"80°","low":"73°","pop":"20%","condition":"Mostly Sunny","symbol":"cloud.sun.fill"}],
             "hourly":[{"label":"3 PM","temp":"82°","pop":null,"symbol":"sun.max.fill"}],
             "alerts":[{"event":"Rip Current Statement","headline":"Rip currents likely"}],
             "radar":{"provider":"iem","max_native_zoom":8,
                      "frames":[{"label":"now","template":"https://mesonet.agron.iastate.edu/cache/tile.py/1.0.0/nexrad-n0q-900913/{z}/{x}/{y}.png"}],
                      "attribution":"Radar: NOAA NEXRAD via Iowa Environmental Mesonet"},
             "summary":"In Folly Beach it's 82°F.","attribution":"Forecast: National Weather Service"\(extra)}}}}
        """
        return Data(json.utf8)
    }

    func testDecodeDisplayWeatherCard() throws {
        let message = try XCTUnwrap(try AppMessage.decode(frame: weatherFrame()))
        guard case .display(let p) = message else { return XCTFail("expected .display") }
        XCTAssertEqual(p.kind, "weather")
        let card = try XCTUnwrap(p.weather)
        XCTAssertEqual(card.place.label, "Folly Beach, SC")
        XCTAssertEqual(card.place.lat, 32.6611)
        XCTAssertEqual(card.now.humidity, "72%")
        XCTAssertEqual(card.days.first?.name, "Wed")
        XCTAssertNil(card.hourly.first?.pop)
        XCTAssertEqual(card.radar?.maxNativeZoom, 8)
        XCTAssertEqual(card.radar?.frames.count, 1)
        XCTAssertEqual(card.alerts.first?.event, "Rip Current Statement")
    }

    func testUnknownWeatherSchemaFallsBackToTheBody() throws {
        let message = try XCTUnwrap(try AppMessage.decode(frame: weatherFrame(schema: 2)))
        guard case .display(let p) = message else { return XCTFail("expected .display") }
        XCTAssertNil(p.weather)
        XCTAssertEqual(p.body, "In Folly Beach it's 82°F.")
    }

    // WS-13 P3m: the typed mail brief card. UNTESTED: written on Linux, no
    // Swift toolchain was available.
    private func briefFrame(version: Int = 1) -> Data {
        let json = """
        {"id":"m","label":"rtvi-ai","type":"server-message","data":
          {"type":"display","display":{"kind":"brief","surface":"window","title":"Mail",
           "body":"Your mail headlines are in this card.","images":[],"basemap_images":[],"links":[],
           "data_policy":"confidential","arrival":"requested","result_id":"r1","revision":1,"outcome":"partial",
           "brief":{"version":\(version),"generated_at_local":"2026-11-03 10:00","sections":[
             {"source":"mail","more":3,
              "accounts":[
                {"key":"gmail","label":"Gmail","status":"ok","status_text":"Signed in","reason":null,
                 "count_state":"exact","count_value":2,"count_text":"2"},
                {"key":"att","label":"AT&T","status":"failed","status_text":"Couldn't read","reason":"login rejected",
                 "count_state":"unknown","count_value":null,"count_text":"unknown"}],
              "headlines":[{"account_label":"Gmail","sender":"**Ann** <a@x.test>","subject":"[hi](http://x.test)","received_local":"09:30"}]}]}}}}
        """
        return Data(json.utf8)
    }

    func testDecodeDisplayBriefCard() throws {
        let message = try XCTUnwrap(try AppMessage.decode(frame: briefFrame()))
        guard case .display(let p) = message else { return XCTFail("expected .display") }
        XCTAssertEqual(p.kind, "brief")
        XCTAssertTrue(p.isProtectedLocal)
        let card = try XCTUnwrap(p.brief)
        let section = try XCTUnwrap(card.sections.first)
        XCTAssertEqual(section.more, 3)
        XCTAssertEqual(section.accounts.map(\.label), ["Gmail", "AT&T"])
        XCTAssertEqual(section.accounts[0].countText, "2")
        XCTAssertEqual(section.accounts[1].reason, "login rejected")
        XCTAssertNil(section.accounts[1].countValue)
        XCTAssertEqual(section.accounts[1].countText, "unknown")
        // Source text stays literal: Markdown characters are not interpreted.
        XCTAssertEqual(section.headlines[0].sender, "**Ann** <a@x.test>")
        XCTAssertEqual(section.headlines[0].subject, "[hi](http://x.test)")
    }

    func testUnknownBriefVersionFallsBackToTheFixedBody() throws {
        let message = try XCTUnwrap(try AppMessage.decode(frame: briefFrame(version: 2)))
        guard case .display(let p) = message else { return XCTFail("expected .display") }
        XCTAssertNil(p.brief)
        XCTAssertEqual(p.body, "Your mail headlines are in this card.")
    }

    func testDecodedTextPayloadHasNoBrief() throws {
        let payload = try JSONDecoder().decode(DisplayPayload.self,
            from: Data(#"{"kind":"text","body":"x","ts":1}"#.utf8))
        XCTAssertNil(payload.brief)
    }

    func testDecodedTextPayloadHasNoWeather() throws {
        let payload = try JSONDecoder().decode(DisplayPayload.self,
            from: Data(#"{"kind":"text","body":"x","ts":1}"#.utf8))
        XCTAssertNil(payload.weather)
    }

    func testDecodeUICommandWithTab() throws {
        let data = try fixture("ui_command")
        let message = try XCTUnwrap(try AppMessage.decode(frame: data))
        guard case .ui(let cmd) = message else { return XCTFail("expected .ui") }
        XCTAssertEqual(cmd.action, "drawer_tab")
        XCTAssertEqual(cmd.tab, "agents")
    }

    func testDecodeUICommandWithMilesAndPlace() throws {
        let json = """
        {"id":"m","label":"rtvi-ai","type":"server-message","data":{"type":"ui","action":"map_center","place":"Truist Park, Atlanta","miles":10}}
        """
        let message = try XCTUnwrap(try AppMessage.decode(frame: Data(json.utf8)))
        guard case .ui(let cmd) = message else { return XCTFail("expected .ui") }
        XCTAssertEqual(cmd.action, "map_center")
        XCTAssertEqual(cmd.place, "Truist Park, Atlanta")
        XCTAssertEqual(cmd.miles, 10)
    }

    func testDecodeUICommandWithoutTab() throws {
        let json = """
        {"id":"m","label":"rtvi-ai","type":"server-message","data":{"type":"ui","action":"display_popout"}}
        """
        let message = try XCTUnwrap(try AppMessage.decode(frame: Data(json.utf8)))
        guard case .ui(let cmd) = message else { return XCTFail("expected .ui") }
        XCTAssertNil(cmd.tab)
    }

    func testDecodeVoiceCatalog() throws {
        let data = try fixture("voice_catalog")
        let message = try XCTUnwrap(try AppMessage.decode(frame: data))
        guard case .voiceCatalog(let catalog) = message else { return XCTFail("expected .voiceCatalog") }
        XCTAssertEqual(catalog.voices.count, 2)
        XCTAssertEqual(catalog.voices.map(\.id), ["jarvis", "daniel"])
        XCTAssertEqual(catalog.voices.first?.localVoice, "designed:jarvis")
        XCTAssertEqual(catalog.voices.last?.localVoice, "bm_daniel")
        XCTAssertEqual(catalog.voices.last?.label, "Daniel (Kokoro, British male)")
        XCTAssertEqual(catalog.current, "jarvis")
    }

    /// A bot from before the local voice catalog sends no `local_voice` (its
    /// rows carried another key, which is ignored). The catalog still decodes.
    func testDecodeVoiceCatalogFromAnOlderBot() throws {
        let json = """
        {"id":"m","label":"rtvi-ai","type":"server-message","data":{"type":"voice/catalog","voices":[{"id":"jarvis","elevenlabs_voice_id":"abc","label":"Jarvis"}],"current":"jarvis"}}
        """
        let message = try XCTUnwrap(try AppMessage.decode(frame: Data(json.utf8)))
        guard case .voiceCatalog(let catalog) = message else { return XCTFail("expected .voiceCatalog") }
        XCTAssertEqual(catalog.voices.count, 1)
        XCTAssertEqual(catalog.voices.first?.id, "jarvis")
        XCTAssertNil(catalog.voices.first?.localVoice)
        XCTAssertEqual(catalog.current, "jarvis")
    }

    func testDecodeVoiceCurrent() throws {
        let data = try fixture("voice_current")
        let message = try XCTUnwrap(try AppMessage.decode(frame: data))
        guard case .voiceCurrent(let v) = message else { return XCTFail("expected .voiceCurrent") }
        XCTAssertEqual(v, "bella")
    }

    // The fixture is the bot's real message (tests/unit/test_route_status.py
    // keeps it equal to jarvis/bot/route_status.py's output).
    func testDecodeVoiceRoutes() throws {
        let data = try fixture("voice_routes")
        let message = try XCTUnwrap(try AppMessage.decode(frame: data))
        guard case .voiceRoutes(let routes) = message else { return XCTFail("expected .voiceRoutes") }
        XCTAssertEqual(routes.hearing, VoiceRoutes.Part(place: .cloud, onThisMac: false,
                                                       provider: "Deepgram", detail: nil))
        XCTAssertEqual(routes.thinking.place, .cloud)
        XCTAssertEqual(routes.thinking.provider, "Claude subscription")
        XCTAssertEqual(routes.voice, VoiceRoutes.Part(place: .local, onThisMac: true,
                                                     provider: "Kokoro", detail: "bm_daniel"))
        XCTAssertEqual(routes.parts.map(\.place), [.cloud, .cloud, .local])
        XCTAssertEqual(routes.model, "Sonnet 5.5")
        XCTAssertEqual(routes.voiceName, "Daniel")
        XCTAssertEqual(routes.summary, "Voice on this Mac · hearing and thinking in the cloud")
        XCTAssertEqual(routes.providers,
                       "Kokoro on this Mac · Deepgram and Claude subscription in the cloud")
        XCTAssertEqual(routes.detail?.hasPrefix("Hearing: Deepgram, in the cloud"), true)
    }

    func testVoiceRoutesNeverTurnsAnUnknownOrMissingPartIntoLocal() throws {
        let json = """
        {"label":"rtvi-ai","type":"server-message","data":{"type":"voice/routes",
         "hearing":{"where":"on_the_moon","on_this_mac":true,"provider":"X"},
         "thinking":null,
         "voice":{"where":"cloud","on_this_mac":true}}}
        """
        let message = try XCTUnwrap(try AppMessage.decode(frame: Data(json.utf8)))
        guard case .voiceRoutes(let routes) = message else { return XCTFail("expected .voiceRoutes") }
        XCTAssertEqual(routes.hearing.place, .unknown)
        XCTAssertFalse(routes.hearing.onThisMac)
        XCTAssertEqual(routes.thinking, .unknown)
        XCTAssertEqual(routes.voice.place, .cloud)
        XCTAssertFalse(routes.voice.onThisMac, "this Mac is only ever claimed for a local part")
        XCTAssertNil(routes.summary)
        XCTAssertNil(routes.model)
        XCTAssertNil(routes.voiceName)
    }

    func testVoiceRoutesMemberwiseInitKeepsThisMacLocalOnly() {
        let part = VoiceRoutes.Part(place: .cloud, onThisMac: true, provider: "P", detail: nil)
        XCTAssertFalse(part.onThisMac)
    }

    func testDecodeSpeakerGateNearThreshold() throws {
        let data = try fixture("speaker_gate")
        let message = try XCTUnwrap(try AppMessage.decode(frame: data))
        guard case .speakerGate(let g) = message else { return XCTFail("expected .speakerGate") }
        XCTAssertEqual(g.score, 0.42)
        XCTAssertEqual(g.nearThreshold, true)
    }

    func testDecodeSpeakerGateNullScore() throws {
        let json = """
        {"id":"m","label":"rtvi-ai","type":"server-message","data":
          {"type":"speaker_gate","verdict":"dropped","score":null,"near_threshold":false}}
        """
        let message = try XCTUnwrap(try AppMessage.decode(frame: Data(json.utf8)))
        guard case .speakerGate(let g) = message else { return XCTFail("expected .speakerGate") }
        XCTAssertNil(g.score)   // speaker_gate.py:339 sends None when no score
    }

    func testDecodeCapability() throws {
        let data = try fixture("capability")
        let message = try XCTUnwrap(try AppMessage.decode(frame: data))
        guard case .capability(let agents) = message else { return XCTFail("expected .capability") }
        XCTAssertEqual(agents.count, 1)
        XCTAssertNil(agents.first?.resolvedModel)
        XCTAssertEqual(agents.first?.fallback, true)
    }

    func testDecodeUnknownTypePreservesRaw() throws {
        let data = try fixture("unknown_type")
        let message = try XCTUnwrap(try AppMessage.decode(frame: data))
        guard case .unknown(let type, let raw) = message else { return XCTFail("expected .unknown") }
        XCTAssertEqual(type, "weather_alert")
        XCTAssertEqual(raw["severity"]?.stringValue, "high")
    }

    func testDecodeSignallingFrameReturnsNil() throws {
        let json = """
        {"type":"signalling","message":{"type":"peerLeft"}}
        """
        let message = try AppMessage.decode(frame: Data(json.utf8))
        XCTAssertNil(message)   // connection.py:349 — signalling is the transport's, not ours
    }

    func testDecodeBarePayloadWithoutEnvelope() throws {
        let json = """
        {"type":"ui","action":"drawer_close"}
        """
        let message = try XCTUnwrap(try AppMessage.decode(frame: Data(json.utf8)))
        guard case .ui(let cmd) = message else { return XCTFail("expected .ui") }
        XCTAssertEqual(cmd.action, "drawer_close")
    }

    func testDecodeMalformedJSONThrows() {
        let data = Data("{".utf8)
        XCTAssertThrowsError(try AppMessage.decode(frame: data))
    }

    func testDecodeFrameWithoutTypeReturnsNil() throws {
        let json = """
        {"hello":"world"}
        """
        let message = try AppMessage.decode(frame: Data(json.utf8))
        XCTAssertNil(message)
    }

    // §7.8 — shape-only, no end-to-end test (correction 6: this bot emits neither).
    func testDecodeUserTranscription() throws {
        let json = """
        {"text":"hello mortimer","user_id":"u1","timestamp":"2026-08-27T00:00:00Z","final":true}
        """
        let entry = try RTVITranscription.decodeUserTranscription(from: Data(json.utf8))
        XCTAssertEqual(entry.role, "user")
        XCTAssertEqual(entry.text, "hello mortimer")
    }

    func testDecodeBotTranscription() throws {
        let json = """
        {"text":"hello there","timestamp":"2026-08-27T00:00:01Z"}
        """
        let entry = try RTVITranscription.decodeBotTranscription(from: Data(json.utf8))
        XCTAssertEqual(entry.role, "assistant")
        XCTAssertEqual(entry.text, "hello there")
    }

    // MARK: - C7b turn/result (contract 2.3)

    func testDecodeTurnResultAcceptedFromRTVIEnvelope() throws {
        let json = """
        {"id":"m","label":"rtvi-ai","type":"server-message","data":
          {"type":"turn/result","version":1,"session_id":"00000000-0000-4000-8000-000000000001","generation":"00000000-0000-4000-8000-000000000002","request_id":"00000000-0000-4000-8000-000000000003","status":"accepted","code":"accepted"}}
        """
        let message = try XCTUnwrap(try AppMessage.decode(frame: Data(json.utf8)))
        guard case .turnResult(let result) = message else { return XCTFail("expected .turnResult") }
        XCTAssertTrue(result.isAccepted)
        XCTAssertEqual(result.requestID, UUID(uuidString: "00000000-0000-4000-8000-000000000003"))
        XCTAssertEqual(result.sessionID, UUID(uuidString: "00000000-0000-4000-8000-000000000001"))
        XCTAssertEqual(result.generation, UUID(uuidString: "00000000-0000-4000-8000-000000000002"))
    }

    func testDecodeTurnResultBarePayloadRejected() throws {
        let json = """
        {"type":"turn/result","version":1,"session_id":"00000000-0000-4000-8000-000000000001","generation":"00000000-0000-4000-8000-000000000002","request_id":"00000000-0000-4000-8000-000000000003","status":"rejected","code":"stale_session"}
        """
        let message = try XCTUnwrap(try AppMessage.decode(frame: Data(json.utf8)))
        guard case .turnResult(let result) = message else { return XCTFail("expected .turnResult") }
        XCTAssertFalse(result.isAccepted)
        XCTAssertEqual(result.code, "stale_session")
    }

    func testTurnResultMissingFieldDoesNotDecode() {
        let json = """
        {"type":"turn/result","version":1,"session_id":"00000000-0000-4000-8000-000000000001","generation":"00000000-0000-4000-8000-000000000002","request_id":"00000000-0000-4000-8000-000000000003","status":"accepted"}
        """
        XCTAssertThrowsError(try AppMessage.decode(frame: Data(json.utf8)))
    }

    func testTurnResultMismatchedPairIsNotAccepted() {
        let result = TurnResult(sessionID: UUID(), generation: UUID(), requestID: UUID(),
                                status: "accepted", code: "not_ready")
        XCTAssertFalse(result.isAccepted)
    }

    func testTurnResultDebugDescription() {
        let result = TurnResult(sessionID: UUID(), generation: UUID(), requestID: UUID(),
                                status: "rejected", code: "not_ready")
        let line = AppMessage.turnResult(result).debugDescription
        XCTAssertTrue(line.contains("turnResult("))
        XCTAssertTrue(line.contains("not_ready"))
        XCTAssertFalse(line.contains("text"))
    }
}
