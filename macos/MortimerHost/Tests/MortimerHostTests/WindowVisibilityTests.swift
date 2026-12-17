import XCTest
import AppKit
import SwiftUI
@testable import MortimerHost

@MainActor
final class WindowVisibilityTests: XCTestCase {
    private func prepareVisibleWindowServer() throws -> NSApplication.ActivationPolicy {
        let app = NSApplication.shared
        guard !NSScreen.screens.isEmpty else {
            throw XCTSkip("requires an interactive WindowServer with at least one screen; this test process has none")
        }
        let originalPolicy = app.activationPolicy()
        guard app.setActivationPolicy(.regular) else {
            throw XCTSkip("the test process cannot activate as a regular app in this session")
        }
        app.finishLaunching()
        // A frontmost-app request before a fixture window exists is not a
        // visibility prerequisite. Establish the real window state below.
        return originalPolicy
    }

    private func pumpEvents(for seconds: TimeInterval) {
        _ = NSApplication.shared
        let deadline = Date().addingTimeInterval(seconds)
        while Date() < deadline {
            // Diagnostics only: each call is timed, and any call that holds
            // the main thread for 0.5 s or more is recorded with the event
            // involved. The calls and their order are unchanged.
            var callStarted = Date()
            let event = NSApp.nextEvent(matching: .any, until: Date().addingTimeInterval(0.01), inMode: .default, dequeue: true)
            noteSlowCall("nextEvent", since: callStarted, event: event)
            if let event {
                callStarted = Date()
                NSApp.sendEvent(event)
                noteSlowCall("sendEvent", since: callStarted, event: event)
            }
            callStarted = Date()
            NSApp.updateWindows()
            noteSlowCall("updateWindows", since: callStarted, event: nil)
            callStarted = Date()
            RunLoop.main.run(until: Date().addingTimeInterval(0.005))
            noteSlowCall("runLoop", since: callStarted, event: nil)
        }
    }

    /// Diagnostics only (WS-35): calls inside the event pump that held the
    /// main thread for 0.5 s or more, with seconds since `diagnosticOrigin`.
    private var slowCalls: [String] = []
    private var diagnosticOrigin: Date?

    private func noteSlowCall(_ name: String, since started: Date, event: NSEvent?) {
        let held = Date().timeIntervalSince(started)
        guard held >= 0.5 else { return }
        let origin = diagnosticOrigin ?? started
        var line = "\(name) at=" + elapsedText(started.timeIntervalSince(origin)) + " held=" + elapsedText(held)
        if let event {
            line += " event=type:\(event.type.rawValue)"
            if event.type == .appKitDefined || event.type == .systemDefined || event.type == .applicationDefined {
                line += ",subtype:\(event.subtype.rawValue)"
            }
            line += ",window:\(event.windowNumber)"
        }
        slowCalls.append(line)
    }

    /// Pumps events until `condition` holds or `timeout` elapses. The
    /// visibility observer reports through window-server occlusion events,
    /// whose latency is not fixed: 0.3 s was enough on the deployment Mac and
    /// once not enough in the sandbox guest (verification attempt
    /// 7ef13e35…, closure C5 record). The assertion that follows is unchanged;
    /// only the wait is bounded instead of fixed.
    ///
    /// Before each read of `condition`, the main queue is drained (see
    /// `drainMainQueue`), so the read sees every observer callback already
    /// queued. Pass `drainBeforeCheck: false` only from inside a main-queue
    /// block, where nothing queued can run until that block returns.
    private func pumpEvents(until condition: () -> Bool, timeout: TimeInterval = 3,
                            drainBeforeCheck: Bool = true) {
        let started = Date()
        let deadline = started.addingTimeInterval(timeout)
        // Diagnostics only: `turns`, `longestTurn` and `drainLimitHits` are
        // recorded, never read by the loop. The loop is the original one:
        // pump 0.05 s, evaluate the condition once, stop when it holds or the
        // deadline has passed. The drain adds no wait for new events.
        var turns = 0
        var longestTurn: TimeInterval = 0
        var drainLimitHits = 0
        var met = false
        repeat {
            let turnStarted = Date()
            pumpEvents(for: 0.05)
            if drainBeforeCheck && !drainMainQueue() { drainLimitHits += 1 }
            met = condition()
            turns += 1
            longestTurn = max(longestTurn, Date().timeIntervalSince(turnStarted))
        } while !met && Date() < deadline
        var summary = "turns=\(turns) met=\(met)"
        summary += " longestTurn=" + elapsedText(longestTurn)
        summary += " pumped=" + elapsedText(Date().timeIntervalSince(started))
        if drainBeforeCheck { summary += " drainLimitHits=\(drainLimitHits)" }
        lastPumpSummary = summary
    }

    /// Runs the main queue until every block queued before this call has
    /// run, so a condition read next sees the observer's queued callbacks.
    ///
    /// `pumpEvents(for:)` ends each turn with one `RunLoop.run(until:)`, which
    /// can return after handling another source with main-queue work still
    /// queued. WS-35 (#508), hosted job 148886363700 at `918c6cf`, one
    /// monotonic clock: `miniaturize(nil)` returned at 5.2211 s; the next
    /// `nextEvent` held the main thread until 13.3957 s (the whole
    /// three-second bound); `updateWindows()` made `WindowVisibilityView`
    /// queue its callback (revision 39) at 13.3963 s; that turn's
    /// `RunLoop.run` ran 13.3964-13.4030 s without running it; the condition
    /// read the old `true` at 13.4038 s and the wait ended. The callback,
    /// neither superseded nor a duplicate, delivered `false` at 15.7321 s,
    /// in the first main-queue drain after the assertion. AppKit posted no
    /// `didMiniaturize` on the hosted runner in any traced run, so that
    /// update is the only report there.
    ///
    /// The main queue is FIFO, so a sentinel queued now runs after all of
    /// them. `limit` keeps a main queue that cannot run here from holding the
    /// test; reaching it returns false and never fails the test.
    @discardableResult
    private func drainMainQueue(limit: TimeInterval = 0.25) -> Bool {
        let sentinel = MainQueueSentinel()
        DispatchQueue.main.async { sentinel.ran = true }
        let started = Date()
        while !sentinel.ran && Date().timeIntervalSince(started) < limit {
            RunLoop.main.run(mode: .default, before: Date().addingTimeInterval(0.01))
        }
        return sentinel.ran
    }

    // MARK: Diagnostics (hosted-runner investigation, 2026-12-07)
    //
    // Nothing below is read by a wait, a bound or an assertion condition. On
    // the hosted runner this file's hide/show/miniaturize test takes about
    // 18 s where the deployment Mac takes 1.5 s, and its two intermittent
    // failures (the settle bound, and the report after miniaturize) carried
    // no record of which phase used the time. These lines record it.

    /// What the most recent bounded pump did. One turn is 0.05 s of pumping
    /// plus one condition check, so a `longestTurn` of seconds means the main
    /// thread was held inside AppKit while the bound kept running.
    private var lastPumpSummary = "no bounded pump yet"
    private var phaseClock = Date()
    private var phaseTimings: [String] = []

    private func elapsedText(_ interval: TimeInterval) -> String {
        String(format: "%.3f", interval)
    }

    /// Records the wall-clock time since the previous mark under `name`.
    private func markPhase(_ name: String, pumped: Bool = false) {
        let now = Date()
        var entry = name + "=" + elapsedText(now.timeIntervalSince(phaseClock))
        if pumped { entry += "{" + lastPumpSummary + "}" }
        phaseTimings.append(entry)
        phaseClock = now
    }

    /// H app hidden, V window.isVisible, O occlusion state has .visible,
    /// M miniaturized, A app active; "-" means not. Only properties AppKit
    /// already holds in this process, so sampling them asks the window
    /// server nothing.
    private func fixtureFlags(_ window: NSWindow) -> String {
        var flags = ""
        flags += NSApp.isHidden ? "H" : "-"
        flags += window.isVisible ? "V" : "-"
        flags += window.occlusionState.contains(.visible) ? "O" : "-"
        flags += window.isMiniaturized ? "M" : "-"
        flags += NSApp.isActive ? "A" : "-"
        return flags
    }

    /// This process's other windows: how many exist, how many are visible,
    /// and the first few visible ones (earlier suites' fixtures, if any).
    private func windowCensus(fixture: NSWindow) -> String {
        let others = NSApp.windows.filter { $0 !== fixture }
        let visibleOthers = others.filter { $0.isVisible }
        var listed: [String] = []
        for other in visibleOthers.prefix(8) {
            listed.append("\(type(of: other)) level=\(other.level.rawValue) occlusion=\(other.occlusionState.rawValue) frame=\(other.frame)")
        }
        var census = "otherAppWindows=\(others.count) visibleOthers=\(visibleOthers.count)"
        census += " fixtureLevel=\(fixture.level.rawValue) fixtureFrame=\(fixture.frame)"
        census += " [" + listed.joined(separator: "; ") + "]"
        return census
    }

    /// Puts a fixture window in front of every other app's windows. These
    /// tests read visibility from the window server, so any other window over
    /// the fixture (the Terminal running `swift test`, the Mortimer app) makes
    /// them fail for a reason that is not the code under test. On 24 Sep main
    /// failed 2 of 4 isolated runs (a restored wave did not resume within
    /// 0.5 s; a deminiaturized window was not reported visible within 3 s),
    /// and a full-suite run saw the fixture itself report not visible 0.3 s
    /// after appearing. The assertions are unchanged; only the fixture is
    /// raised above other apps' windows.
    private func show(_ window: NSWindow) {
        window.level = .floating
        window.makeKeyAndOrderFront(nil)
        window.orderFrontRegardless()
    }

    /// Test setup, not the behaviour under test (WS-35, #503/#506/#508).
    /// On the hosted runner, switching the process to a regular app and
    /// calling `finishLaunching()` makes macOS activate it, hand activation
    /// back to Finder and hide it from outside the process 0.12-0.24 s later
    /// (four runs), with no window on screen. Unhide requests then have no
    /// effect for roughly 2.4 s. Showing the fixture inside that period kept
    /// the first show near its three-second bound; showing it afterwards
    /// settled in 0.495 s (#508, job 148851009435).
    ///
    /// This waits, before any fixture exists, until the app has stayed
    /// unhidden for `quiet` seconds, restoring it whenever it is hidden.
    /// `quiet` is three times the latest hide seen after setup, so a hide
    /// that is coming lands inside it. Where no hide comes (a Mac with an
    /// interactive session) it ends after `quiet`. It never fails the test:
    /// if `limit` passes first, the fixture's own assertions decide.
    private func settleAfterSetup(_ events: AppEventRecorder,
                                  quiet: TimeInterval = 0.75, limit: TimeInterval = 6.0) {
        let started = Date()
        var unhiddenSince: Date?
        var hides = 0
        var settled = false
        while Date().timeIntervalSince(started) < limit {
            pumpEvents(for: 0.05)
            if NSApp.isHidden {
                if unhiddenSince != nil { hides += 1 }
                unhiddenSince = nil
                NSApp.unhideWithoutActivation()
                continue
            }
            if unhiddenSince == nil { unhiddenSince = Date() }
            if Date().timeIntervalSince(unhiddenSince!) >= quiet {
                settled = true
                break
            }
        }
        let elapsed = elapsedText(Date().timeIntervalSince(started))
        events.note("setup-settle settled=\(settled) elapsed=\(elapsed) hiddenSpells=\(hides)")
    }

    /// Shows the fixture without making it key, so the test process is never
    /// activated. On the hosted runner, `makeKeyAndOrderFront` activated the
    /// app, Finder took activation back ~18 ms later, and the system then hid
    /// the app for ~2.5 s with a hide/show event from outside the process
    /// (#503's `VISIBILITY_APP_EVENTS`, job 148820573537), which is what kept
    /// the first show near its three-second bound. Whether the window is key
    /// is not something this test measures.
    private func showWithoutActivating(_ window: NSWindow) {
        window.level = .floating
        window.orderFrontRegardless()
    }

    private func waitForVisibleFixture(_ window: NSWindow, phase: String = "unnamed", until condition: () -> Bool) {
        // One visible report can precede a queued application hide. Require
        // the existing 0.3 s settling period plus one 0.05 s event-pump turn
        // to stay visible, inside the original three-second readiness bound.
        // Only restore this positive fixture; intentional hide/minimize/close
        // checks retain their unmodified pump and actual observer assertions.
        var visibleSince: Date?
        var settled = false
        // Diagnostics only (the wait reads none of it): one trace entry per
        // sample, giving seconds since the bound started, the fixture flags
        // before this helper restores anything, and what the sample decided.
        let started = Date()
        var trace: [String] = []
        var firstSteadyAt = "never"
        var brokenStreaks = 0
        pumpEvents(until: {
            let hadStreak = visibleSince != nil
            let sampledAt = elapsedText(Date().timeIntervalSince(started))
            let stamp = sampledAt + " " + fixtureFlags(window)
            if NSApp.isHidden || !window.isVisible || !window.occlusionState.contains(.visible) {
                visibleSince = nil
            }
            if NSApp.isHidden { NSApp.unhideWithoutActivation() }
            if !window.isVisible { window.orderFrontRegardless() }
            guard !NSApp.isHidden && window.isVisible
                && window.occlusionState.contains(.visible) && condition() else {
                // The guard has already failed. Re-reading the window state
                // only tells the trace which half failed: the window itself,
                // or the caller's condition (the observer's report).
                let windowReady = !NSApp.isHidden && window.isVisible
                    && window.occlusionState.contains(.visible)
                trace.append(stamp + (windowReady ? " condition-unmet" : " window-not-visible"))
                if hadStreak { brokenStreaks += 1 }
                visibleSince = nil
                return false
            }
            let now = Date()
            if visibleSince == nil { visibleSince = now }
            settled = now.timeIntervalSince(visibleSince!) >= 0.3 + 0.05
            if firstSteadyAt == "never" { firstSteadyAt = sampledAt }
            trace.append(stamp + " steady=" + elapsedText(now.timeIntervalSince(visibleSince!)))
            return settled
        })
        var outcome = "phase=\(phase) "
        outcome += lastPumpSummary
        outcome += " samples=\(trace.count) firstSteadyAt=\(firstSteadyAt) brokenStreaks=\(brokenStreaks)"
        lastPumpSummary = outcome
        if !settled {
            var failure = "VISIBILITY_WAIT_FAILED \(outcome)"
            failure += " flagsNow=\(fixtureFlags(window)) onSpace=\(window.isOnActiveSpace) "
            failure += windowCensus(fixture: window)
            print(failure)
        }
        // Printed on every run, pass or fail: three passing hosted runs put
        // the initial show at 2.3 to 3.0 s of its 3 s bound, with the observer
        // reporting visible, then not visible, then visible again ~2 s later.
        // The sample flags (A in particular) say whether that gap is the app's
        // activation or the window itself.
        var history = "VISIBILITY_WAIT_TRACE phase=\(phase) settled=\(settled)"
        history += " flags=H(app hidden)V(isVisible)O(unoccluded)M(miniaturized)A(app active): "
        history += trace.joined(separator: " | ")
        print(history)
        XCTAssertTrue(settled, "The owned fixture must settle visibly within the original three-second bound [\(outcome)]")
    }

    func testVisibleFixtureRecoversFromAnApplicationHideAfterShowing() throws {
        let app = NSApplication.shared
        guard !NSScreen.screens.isEmpty else {
            throw XCTSkip("requires a real WindowServer screen for the synthetic hidden-owner fixture")
        }
        let originalPolicy = app.activationPolicy()
        guard app.setActivationPolicy(.regular) else {
            throw XCTSkip("the test process cannot use a regular application policy")
        }
        app.finishLaunching()
        let view = WindowVisibilityView(frame: NSRect(x: 0, y: 0, width: 300, height: 160))
        var reports: [Bool] = []
        view.changed = { reports.append($0) }
        let window = NSWindow(contentRect: view.frame, styleMask: [.titled], backing: .buffered, defer: false)
        window.isReleasedWhenClosed = false
        window.contentView = view
        defer {
            window.close()
            app.unhideWithoutActivation()
            _ = app.setActivationPolicy(originalPolicy)
        }
        // Establish the real visible fixture and observer after queued app
        // events settle; the explicit hide below is still a separate phase.
        app.unhideWithoutActivation()
        show(window)
        waitForVisibleFixture(window, phase: "initial-show", until: { reports.last == true })
        XCTAssertTrue(window.isVisible)
        XCTAssertTrue(window.occlusionState.contains(.visible))
        XCTAssertEqual(reports.last, true)

        // Reproduce a late hidden-owner state after the initial show request.
        app.hide(nil)
        pumpEvents(until: { app.isHidden && reports.last == false })
        XCTAssertTrue(app.isHidden)
        XCTAssertEqual(reports.last, false)
        waitForVisibleFixture(window, phase: "after-application-hide", until: { reports.last == true })
        XCTAssertFalse(app.isHidden, "Visible fixture preparation must restore its own hidden application")
        XCTAssertTrue(window.isVisible)
        XCTAssertTrue(window.occlusionState.contains(.visible))
        XCTAssertEqual(reports.last, true, "Read the real observer after the owned window is restored")
    }

    func testVisibleFixtureRecoversFromADeferredApplicationHide() throws {
        let originalPolicy = try prepareVisibleWindowServer()
        defer { _ = NSApp.setActivationPolicy(originalPolicy) }
        let window = NSWindow(contentRect: NSRect(x: 100, y: 100, width: 400, height: 180),
            styleMask: [.titled], backing: .buffered, defer: false)
        window.isReleasedWhenClosed = false
        defer {
            NSApp.unhideWithoutActivation()
            window.close()
        }
        NSApp.unhideWithoutActivation()
        show(window)
        pumpEvents(until: { window.occlusionState.contains(.visible) })
        XCTAssertTrue(window.occlusionState.contains(.visible), "Establish a real visible fixture first")

        var deliveredHiddenState = false
        DispatchQueue.main.asyncAfter(deadline: .now() + 0.1) {
            NSApp.hide(nil)
            // Inside a main-queue block: the main queue is serial, so a drain
            // here could only reach its limit. The condition reads AppKit's
            // own state, not a queued callback.
            self.pumpEvents(until: { NSApp.isHidden }, drainBeforeCheck: false)
            deliveredHiddenState = NSApp.isHidden
        }
        waitForVisibleFixture(window, phase: "deferred-application-hide", until: { window.occlusionState.contains(.visible) })
        pumpEvents(for: 0.3)
        XCTAssertTrue(deliveredHiddenState, "The real late-hide event must have occurred")
        XCTAssertFalse(NSApp.isHidden, "A first visible sample must not miss a pending application hide")
        XCTAssertTrue(window.isVisible)
        XCTAssertTrue(window.occlusionState.contains(.visible))
    }

    func testActualWindowHideShowAndDetachUpdateVisibility() throws {
        // Diagnostics only: every `markPhase` records wall-clock time for the
        // step above it and the last lines of the test print them, on a pass
        // as well as a failure, so hosted runs can be compared phase by phase.
        let testStarted = Date()
        phaseClock = testStarted
        phaseTimings = []
        // Diagnostics only: application hide/activation events and, for a
        // hide, who requested it. Started before the activation policy changes.
        let appEvents = AppEventRecorder(started: testStarted)
        appEvents.start()
        diagnosticOrigin = testStarted
        slowCalls = []
        defer {
            appEvents.note("test-end")
            appEvents.stop()
            print("VISIBILITY_APP_EVENTS " + appEvents.lines.joined(separator: " | "))
            print("VISIBILITY_SLOW_CALLS " + (slowCalls.isEmpty ? "none" : slowCalls.joined(separator: " | ")))
            diagnosticOrigin = nil
        }
        let originalPolicy = try prepareVisibleWindowServer()
        appEvents.note("prepared")
        markPhase("prepare")
        settleAfterSetup(appEvents)
        markPhase("setup-settle", pumped: true)
        var reportTimeline: [String] = []
        defer {
            // Declared first, so it runs last: "teardown" covers closing the
            // window and restoring the activation policy.
            markPhase("teardown")
            var phases = "VISIBILITY_PHASES total=" + elapsedText(Date().timeIntervalSince(testStarted))
            phases += " " + phaseTimings.joined(separator: " ")
            print(phases)
            print("VISIBILITY_REPORTS " + reportTimeline.joined(separator: " "))
        }
        defer { _ = NSApp.setActivationPolicy(originalPolicy) }
        let view = WindowVisibilityView(frame: NSRect(x: 0, y: 0, width: 300, height: 160))
        var reports: [Bool] = []
        view.changed = {
            reports.append($0)
            // Diagnostics only: each observer report with its time in the test.
            reportTimeline.append("\($0)@" + String(format: "%.3f", Date().timeIntervalSince(testStarted)))
        }
        let window = NSWindow(contentRect: view.frame, styleMask: [.titled, .miniaturizable], backing: .buffered, defer: false)
        window.isReleasedWhenClosed = false
        defer { window.close() }
        window.contentView = view
        markPhase("fixture")
        appEvents.note("show-call")
        showWithoutActivating(window)
        markPhase("show-call")
        waitForVisibleFixture(window, phase: "initial-show", until: { reports.last == true })
        appEvents.note("show-settled")
        markPhase("show-settled", pumped: true)
        print("VISIBILITY_FIXTURE active=\(NSApp.isActive) screens=\(NSScreen.screens.count) onSpace=\(window.isOnActiveSpace) frame=\(window.frame) occlusion=\(window.occlusionState.rawValue)")
        print("VISIBILITY_WINDOWS " + windowCensus(fixture: window))
        XCTAssertTrue(window.isVisible)
        XCTAssertTrue(window.occlusionState.contains(.visible), "Fixture must have a visibly unoccluded window; policy=\(NSApp.activationPolicy()) hidden=\(NSApp.isHidden)")
        XCTAssertEqual(reports.last, true, "A visible window must resume animation")
        markPhase("show-asserts")
        window.orderOut(nil)
        markPhase("orderOut-call")
        pumpEvents(until: { reports.last == false })
        markPhase("orderOut-reported", pumped: true)
        XCTAssertEqual(reports.last, false, "Ordering the window out must suspend animation")
        showWithoutActivating(window)
        markPhase("reshow-call")
        waitForVisibleFixture(window, phase: "show-after-orderOut", until: { reports.last == true })
        markPhase("reshow-settled", pumped: true)
        XCTAssertEqual(reports.last, true)
        // Diagnostics only: when `isMiniaturized` first read true, measured
        // from just before the call. The condition's result is the original
        // expression, unchanged.
        let miniaturizeStarted = Date()
        var miniaturizedAfter = "never"
        appEvents.note("miniaturize-call")
        window.miniaturize(nil)
        appEvents.note("miniaturize-returned")
        markPhase("miniaturize-call")
        pumpEvents(until: {
            if miniaturizedAfter == "never" && window.isMiniaturized {
                miniaturizedAfter = elapsedText(Date().timeIntervalSince(miniaturizeStarted))
            }
            return window.isMiniaturized && reports.last == false
        })
        markPhase("miniaturize-reported[isMiniaturizedAfter=\(miniaturizedAfter)]", pumped: true)
        let miniaturizeEvidence = "flags=\(fixtureFlags(window)) isMiniaturizedAfter=\(miniaturizedAfter) \(lastPumpSummary)"
        XCTAssertTrue(window.isMiniaturized, "The fixture must actually minimize the window")
        XCTAssertEqual(reports.last, false, "after miniaturize: \(miniaturizeEvidence)")
        appEvents.note("deminiaturize-call")
        window.deminiaturize(nil)
        appEvents.note("deminiaturize-returned")
        markPhase("deminiaturize-call")
        appEvents.note("deminiaturize-show-call")
        showWithoutActivating(window)
        appEvents.note("deminiaturize-show-returned")
        markPhase("deminiaturize-show-call")
        waitForVisibleFixture(window, phase: "deminiaturize", until: { !window.isMiniaturized && reports.last == true })
        markPhase("deminiaturize-settled", pumped: true)
        XCTAssertFalse(window.isMiniaturized)
        XCTAssertEqual(reports.last, true)
        window.contentView = nil
        markPhase("detach-call")
        pumpEvents(until: { reports.last == false })
        markPhase("detach-reported", pumped: true)
        XCTAssertEqual(reports.last, false)
    }

    func testStoppedObserverCannotDeliverQueuedState() {
        let view = WindowVisibilityView()
        var reports: [Bool] = []
        view.changed = { reports.append($0) }
        view.refresh()
        view.stop()
        pumpEvents(for: 0.1)
        XCTAssertTrue(reports.isEmpty)
    }

    func testWaveStopsSamplingWhileWindowHiddenAndResumes() throws {
        if ProcessInfo.processInfo.environment["GITHUB_ACTIONS"] == "true" {
            throw XCTSkip("Hosted-runner skip: this test still gates on Mac.")
        }
        let originalPolicy = try prepareVisibleWindowServer()
        defer { _ = NSApp.setActivationPolicy(originalPolicy) }
        var samples = 0
        let view = NSHostingView(rootView: VoiceWaveView(voiceState: .speaking, presentation: {
            samples += 1
            return VoicePresentationState(activity: .assistant, userLevel: nil, outputLevel: 0.7,
                microphoneMuted: false, assistantSpeaking: true)
        }))
        let window = NSWindow(contentRect: NSRect(x: 100, y: 100, width: 400, height: 180),
            styleMask: [.titled], backing: .buffered, defer: false)
        window.isReleasedWhenClosed = false
        defer { if window.isVisible { window.close() } }
        window.contentView = view
        show(window)
        waitForVisibleFixture(window, phase: "wave-initial-show", until: { window.occlusionState.contains(.visible) })
        pumpEvents(for: 0.3)
        let started = samples
        pumpEvents(for: 0.2)
        XCTAssertTrue(window.occlusionState.contains(.visible))
        XCTAssertGreaterThan(samples, started, "A visible active wave must sample new measured activity")
        window.orderOut(nil)
        pumpEvents(until: { !window.occlusionState.contains(.visible) })
        pumpEvents(for: 0.3)
        let suspended = samples
        pumpEvents(for: 0.2)
        XCTAssertEqual(samples, suspended, "A hidden wave must stop requesting animation samples")
        show(window)
        waitForVisibleFixture(window, phase: "wave-show-after-orderOut", until: { window.occlusionState.contains(.visible) })
        pumpEvents(for: 0.3)
        let resumed = samples
        pumpEvents(for: 0.2)
        XCTAssertGreaterThan(samples, resumed, "Restoring the window must restart the active wave")
        window.close()
        pumpEvents(for: 0.3)
        let closed = samples
        pumpEvents(for: 0.2)
        XCTAssertEqual(samples, closed, "Closing the host window must stop requesting animation samples")
    }

    /// C6 Reduce Motion (ORB_SPEC item 9, Larry 2026-11-14: no paused orb):
    /// the visible wave keeps updating, but no faster than every 0.1 s.
    func testReducedMotionSamplesVisibleWaveAtTenHertzOrSlower() throws {
        let originalPolicy = try prepareVisibleWindowServer()
        defer { _ = NSApp.setActivationPolicy(originalPolicy) }
        var samples = 0
        let view = NSHostingView(rootView: VoiceWaveAnimation(voiceState: .speaking, presentation: {
            samples += 1
            return VoicePresentationState(activity: .assistant, userLevel: nil, outputLevel: 0.7,
                microphoneMuted: false, assistantSpeaking: true)
        }, reduceMotion: true))
        let window = NSWindow(contentRect: NSRect(x: 100, y: 100, width: 400, height: 180),
            styleMask: [.titled], backing: .buffered, defer: false)
        window.isReleasedWhenClosed = false
        defer { window.close() }
        window.contentView = view
        show(window)
        waitForVisibleFixture(window, phase: "reduced-motion-initial-show", until: { window.occlusionState.contains(.visible) })
        pumpEvents(for: 0.3)
        XCTAssertTrue(window.occlusionState.contains(.visible))
        XCTAssertGreaterThan(samples, 0, "The reduced-motion view must still present its initial state")
        let settled = samples
        pumpEvents(for: 0.5)
        let sampled = samples - settled
        // 0.5 s at one tick per 0.1 s is 5 ticks, plus one for the window edge.
        XCTAssertLessThanOrEqual(sampled, 6,
            "Reduce Motion must sample the visible wave no faster than 10 Hz (\(sampled) in 0.5 s)")
        XCTAssertGreaterThanOrEqual(sampled, 1,
            "Reduce Motion keeps a slow cadence; the approved orb is not paused")
    }
}

/// Set by the sentinel block `drainMainQueue` queues (WS-35, #508).
private final class MainQueueSentinel {
    var ran = false
}

/// Diagnostics only (WS-35): records application hide/unhide/activation
/// events with their time since `start`, and, for every hide, who asked for
/// it. `willHideNotification` is posted synchronously inside `-[NSApplication
/// hide:]`, so its call stack names an in-process caller; a stack that is only
/// event dispatch, together with the current Apple event, means the request
/// came from outside the process (the Dock, the window server or another app).
/// Nothing in any test reads what this records; it is printed.
@MainActor
private final class AppEventRecorder {
    private(set) var lines: [String] = []
    private var tokens: [NSObjectProtocol] = []
    private var workspaceTokens: [NSObjectProtocol] = []
    private let started: Date

    init(started: Date) { self.started = started }

    private func stamp() -> String { String(format: "%.3f", Date().timeIntervalSince(started)) }

    private func appState() -> String {
        let front = NSWorkspace.shared.frontmostApplication
        let frontText = " front=\(front?.localizedName ?? "nil")(\(front?.processIdentifier ?? 0))"
        // `NSApp` stays nil until something first reads `NSApplication.shared`.
        // `start()` records before `prepareVisibleWindowServer()` does that, so
        // when this test runs alone (nothing earlier in the process touched
        // AppKit) an unguarded read crashes the test process.
        guard let app = NSApp else { return "application not initialized" + frontText }
        return "hidden=\(app.isHidden) active=\(app.isActive) policy=\(app.activationPolicy().rawValue)" + frontText
    }

    func note(_ label: String) { lines.append("\(stamp()) \(label) \(appState())") }

    func start() {
        let center = NotificationCenter.default
        let names: [(Notification.Name, String)] = [
            (NSApplication.willHideNotification, "willHide"),
            (NSApplication.didHideNotification, "didHide"),
            (NSApplication.willUnhideNotification, "willUnhide"),
            (NSApplication.didUnhideNotification, "didUnhide"),
            (NSApplication.didBecomeActiveNotification, "didBecomeActive"),
            (NSApplication.didResignActiveNotification, "didResignActive"),
            (NSWindow.willMiniaturizeNotification, "window.willMiniaturize"),
            (NSWindow.didMiniaturizeNotification, "window.didMiniaturize"),
            (NSWindow.didDeminiaturizeNotification, "window.didDeminiaturize"),
        ]
        // queue nil: delivered synchronously on the posting thread, so the
        // willHide call stack still contains whoever called -hide:.
        for (name, label) in names {
            tokens.append(center.addObserver(forName: name, object: nil, queue: nil) { [weak self] _ in
                guard Thread.isMainThread else { return }
                MainActor.assumeIsolated { self?.record(label) }
            })
        }
        let workspace = NSWorkspace.shared.notificationCenter
        let workspaceNames: [(Notification.Name, String)] = [
            (NSWorkspace.didActivateApplicationNotification, "ws.didActivate"),
            (NSWorkspace.didDeactivateApplicationNotification, "ws.didDeactivate"),
            (NSWorkspace.didHideApplicationNotification, "ws.didHide"),
            (NSWorkspace.didUnhideApplicationNotification, "ws.didUnhide"),
            (NSWorkspace.didLaunchApplicationNotification, "ws.didLaunch"),
        ]
        for (name, label) in workspaceNames {
            workspaceTokens.append(workspace.addObserver(forName: name, object: nil, queue: .main) { [weak self] note in
                let app = note.userInfo?[NSWorkspace.applicationUserInfoKey] as? NSRunningApplication
                let who = "\(app?.localizedName ?? "?")(\(app?.processIdentifier ?? 0))"
                MainActor.assumeIsolated { self?.record("\(label)[\(who)]") }
            })
        }
        note("recording")
    }

    private func record(_ label: String) {
        var line = "\(stamp()) \(label) \(appState())"
        if label == "willHide" {
            if let event = NSApp?.currentEvent {
                line += " currentEvent=type:\(event.type.rawValue)"
                if event.type == .appKitDefined || event.type == .systemDefined || event.type == .applicationDefined {
                    line += ",subtype:\(event.subtype.rawValue)"
                }
            } else {
                line += " currentEvent=nil"
            }
            if let apple = NSAppleEventManager.shared().currentAppleEvent {
                line += " appleEvent=class:\(apple.eventClass) id:\(apple.eventID)"
                // 'spid', keySenderPIDAttr.
                if let sender = apple.attributeDescriptor(forKeyword: 0x7370_6964) {
                    line += " senderPID:\(sender.int32Value)"
                }
            } else {
                line += " appleEvent=nil"
            }
            let frames = Thread.callStackSymbols.prefix(24).map {
                $0.split(separator: " ", omittingEmptySubsequences: true).dropFirst(3).joined(separator: " ")
            }
            line += " stack=[" + frames.joined(separator: " <- ") + "]"
        }
        lines.append(line)
    }

    func stop() {
        for token in tokens { NotificationCenter.default.removeObserver(token) }
        for token in workspaceTokens { NSWorkspace.shared.notificationCenter.removeObserver(token) }
        tokens = []
        workspaceTokens = []
    }
}
