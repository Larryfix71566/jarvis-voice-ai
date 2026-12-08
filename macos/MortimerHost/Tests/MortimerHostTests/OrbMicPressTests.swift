import XCTest
import SwiftUI
import AppKit
@testable import JarvisKit
@testable import MortimerHost

private final class OrbPressTransport: RTVITransport {
    weak var delegate: RTVITransportDelegate?
    private(set) var micRequests: [Bool] = []
    func connect(config: JarvisConfig) async throws {}
    func disconnect() async {}
    func send(_ data: Data) throws {}
    func setMicEnabled(_ enabled: Bool) { micRequests.append(enabled) }
}

/// Interface cleanup Phase 2, plan §5.3: the orb is the microphone control,
/// and one press toggles the mic. This drives the interactive orb's own
/// accessibility press (the action VoiceOver and a click-equivalent use)
/// through a real `JarvisClient` on a stub transport.
@MainActor
final class OrbMicPressTests: XCTestCase {
    override func setUp() { PushToTalkOwnership.reset() }
    override func tearDown() { PushToTalkOwnership.reset() }

    private func config() -> JarvisConfig {
        JarvisConfig(botURL: URL(string: "http://127.0.0.1:7860")!, adminURL: URL(string: "http://127.0.0.1:7861")!,
                     wakeWordURL: URL(string: "ws://127.0.0.1:7862/ws")!, token: nil)
    }

    /// The first accessibility element carrying exactly this label.
    private func element(labelled label: String, in root: Any) -> NSObject? {
        var seen = Set<ObjectIdentifier>()
        func visit(_ value: Any) -> NSObject? {
            guard let object = value as? NSObject, seen.insert(ObjectIdentifier(object)).inserted else { return nil }
            let selector = NSSelectorFromString("accessibilityLabel")
            if object.responds(to: selector),
               object.perform(selector)?.takeUnretainedValue() as? String == label {
                return object
            }
            let children = NSSelectorFromString("accessibilityChildren")
            if object.responds(to: children),
               let values = object.perform(children)?.takeUnretainedValue() as? [Any] {
                for child in values { if let found = visit(child) { return found } }
            }
            return nil
        }
        return visit(root)
    }

    func testPressingTheOrbTogglesTheMicrophone() throws {
        _ = NSApplication.shared
        NSApplication.shared.accessibilitySetValue(true,
            forAttribute: NSAccessibility.Attribute(rawValue: "AXEnhancedUserInterface"))
        let transport = OrbPressTransport()
        let client = JarvisClient(config: config(), stubTransport: transport)
        XCTAssertTrue(client.micEnabled, "the client starts with the microphone on")

        let view = NSHostingView(rootView: VoiceWaveView(voiceState: .listening, interactive: true)
            .environmentObject(client)
            .frame(width: 260, height: 220))
        view.frame = NSRect(x: 0, y: 0, width: 260, height: 220)
        let window = NSWindow(contentRect: view.frame, styleMask: [.borderless], backing: .buffered, defer: false)
        window.isReleasedWhenClosed = false; window.contentView = view; window.orderFrontRegardless()
        defer { closeRenderingFixtureWindow(window) }
        window.layoutIfNeeded(); view.layoutSubtreeIfNeeded()
        RunLoop.main.run(until: Date().addingTimeInterval(0.3))

        let orb = try XCTUnwrap(element(labelled: "Microphone — tap to toggle, hold to talk", in: view),
                                "the interactive orb is one element that names the mic action")
        let press = NSSelectorFromString("accessibilityPerformPress")
        XCTAssertTrue(orb.responds(to: press))
        guard orb.responds(to: press) else { return }
        typealias Press = @convention(c) (AnyObject, Selector) -> Bool
        let action = unsafeBitCast(orb.method(for: press), to: Press.self)

        XCTAssertTrue(action(orb, press))
        RunLoop.main.run(until: Date().addingTimeInterval(0.2))
        XCTAssertFalse(client.micEnabled, "one press mutes")
        XCTAssertEqual(transport.micRequests, [false])

        XCTAssertTrue(action(orb, press))
        RunLoop.main.run(until: Date().addingTimeInterval(0.2))
        XCTAssertTrue(client.micEnabled, "a second press unmutes")
        XCTAssertEqual(transport.micRequests, [false, true])
        XCTAssertNil(PushToTalkOwnership.owner, "a press is not a push-to-talk hold")
    }
}
