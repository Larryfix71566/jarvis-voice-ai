import XCTest
import SwiftUI
import AppKit
@testable import JarvisKit
@testable import MortimerHost

private final class KeyboardMuteTransport: RTVITransport {
    weak var delegate: RTVITransportDelegate?
    private(set) var micRequests: [Bool] = []
    func connect(config: JarvisConfig) async throws {}
    func disconnect() async {}
    func send(_ data: Data) throws {}
    func setMicEnabled(_ enabled: Bool) { micRequests.append(enabled) }
}

@MainActor
private final class RanCommands { var actions: [CommandPalette.Action] = [] }

/// Interface cleanup Phase 2, plan §5.3: "the mute control is reachable by
/// keyboard". Real key events into real windows, on a real `JarvisClient`
/// connected through a stub transport.
///
/// There are two keyboard routes and they are not equal. The Mute button
/// beside the orb is a Tab stop only when macOS's "Keyboard navigation"
/// setting is on (off by default), as for every button on the Mac. The
/// command menu needs no setting, so it is the route these tests hold the
/// app to with real keys.
@MainActor
final class KeyboardMuteTests: XCTestCase {
    override func setUp() { PushToTalkOwnership.reset() }
    override func tearDown() { PushToTalkOwnership.reset() }

    private func connectedClient() async -> (JarvisClient, KeyboardMuteTransport) {
        let transport = KeyboardMuteTransport()
        let client = JarvisClient(
            config: JarvisConfig(botURL: URL(string: "http://127.0.0.1:7860")!,
                                 adminURL: URL(string: "http://127.0.0.1:7861")!,
                                 wakeWordURL: URL(string: "ws://127.0.0.1:7862/ws")!, token: nil),
            stubTransport: transport, tokenProvider: { _ in nil })
        await client.connect()
        return (client, transport)
    }

    /// Lets SwiftUI and AppKit settle. A plain function, because the run
    /// loop may not be spun directly from an async test body.
    private func pump(_ seconds: TimeInterval) {
        RunLoop.main.run(until: Date().addingTimeInterval(seconds))
    }

    private func window<V: View>(_ root: V, width: CGFloat, height: CGFloat) -> (NSHostingView<V>, NSWindow) {
        _ = NSApplication.shared
        NSApplication.shared.accessibilitySetValue(true,
            forAttribute: NSAccessibility.Attribute(rawValue: "AXEnhancedUserInterface"))
        let view = NSHostingView(rootView: root)
        view.frame = NSRect(x: 0, y: 0, width: width, height: height)
        let window = NSWindow(contentRect: view.frame, styleMask: [.borderless], backing: .buffered, defer: false)
        window.isReleasedWhenClosed = false; window.contentView = view
        window.orderFrontRegardless(); window.makeKey()
        window.layoutIfNeeded(); view.layoutSubtreeIfNeeded()
        pump(0.3)
        return (view, window)
    }

    private func textField(in view: NSView) -> NSTextField? {
        if let field = view as? NSTextField, field.isEditable { return field }
        for child in view.subviews { if let found = textField(in: child) { return found } }
        return nil
    }

    /// One key, down and up, delivered to the window's first responder.
    private func press(_ characters: String, keyCode: UInt16, in window: NSWindow) {
        for type in [NSEvent.EventType.keyDown, .keyUp] {
            guard let event = NSEvent.keyEvent(with: type, location: .zero, modifierFlags: [],
                                               timestamp: ProcessInfo.processInfo.systemUptime,
                                               windowNumber: window.windowNumber, context: nil,
                                               characters: characters, charactersIgnoringModifiers: characters,
                                               isARepeat: false, keyCode: keyCode) else {
                XCTFail("could not synthesize key event"); return
            }
            window.sendEvent(event)
        }
    }

    private func type(_ text: String, in window: NSWindow) {
        // ANSI key codes for the letters these tests type.
        let codes: [Character: UInt16] = ["m": 46, "u": 32, "t": 17, "e": 14]
        for character in text {
            press(String(character), keyCode: codes[character] ?? 0, in: window)
        }
        pump(0.2)
    }

    // MARK: The command menu

    /// Type "mute", press Return: the first match runs, and it is the
    /// microphone, in both states.
    func testTypingMuteAndReturnInTheCommandMenuRunsTheMicrophoneCommand() async throws {
        for micEnabled in [true, false] {
            let ran = RanCommands()
            let commands = CommandPalette.commands(connected: true, connecting: false, micEnabled: micEnabled,
                                                   wakeWordAvailable: true, wakeWordOn: false, soundsOn: true,
                                                   inspectOpen: false, compactConversation: true)
            let (view, window) = window(CommandPaletteView(commands: commands,
                                                           onRun: { ran.actions.append($0.action) },
                                                           onClose: {})
                .environment(\.mortimerReduceMotion, true).preferredColorScheme(.dark),
                width: 420, height: 360)
            defer { closeRenderingFixtureWindow(window) }
            let field = try XCTUnwrap(textField(in: view), "the command menu has a search field")
            XCTAssertTrue(window.makeFirstResponder(field), "the search field takes keyboard focus")
            pump(0.1)

            type("mute", in: window)
            XCTAssertEqual(field.stringValue, "mute", "the typed keys reach the search field")
            press("\r", keyCode: 36, in: window)
            pump(0.2)
            XCTAssertEqual(ran.actions, [.toggleMicrophone], "mic enabled \(micEnabled)")
        }
    }

    /// The whole route in the capsule: Command-K opens the menu, "mute" and
    /// Return mute the microphone on the client, and the same keys unmute.
    func testCommandKThenMuteAndReturnMutesAndUnmutesTheMicrophone() async throws {
        let (client, transport) = await connectedClient()
        XCTAssertEqual(client.state, .connected)
        XCTAssertTrue(client.micEnabled, "the client starts with the microphone on")
        let drawer = DrawerState()
        drawer.isOpen = false
        let (_, window) = window(TopBarView()
            .environmentObject(client).environment(AgentRunStore()).environment(DisplayResultStore())
            .environment(drawer).environment(DisplayWindowStore())
            .environment(WorkspaceStore()).environment(ShareCoordinator()).environment(ConsoleNoticeState())
            .environment(\.mortimerReduceMotion, true).preferredColorScheme(.dark),
            width: 1280, height: 80)
        defer { closeRenderingFixtureWindow(window) }

        func openMenuTypeMuteAndReturn() throws {
            let commandK = try XCTUnwrap(NSEvent.keyEvent(with: .keyDown, location: .zero, modifierFlags: [.command],
                timestamp: ProcessInfo.processInfo.systemUptime, windowNumber: window.windowNumber, context: nil,
                characters: "k", charactersIgnoringModifiers: "k", isARepeat: false, keyCode: 40))
            XCTAssertTrue(window.performKeyEquivalent(with: commandK), "Command-K is handled by the capsule")
            pump(0.6)
            let sheet = try XCTUnwrap(window.attachedSheet, "Command-K opens the command menu")
            let content = try XCTUnwrap(sheet.contentView)
            let field = try XCTUnwrap(textField(in: content), "the command menu has a search field")
            XCTAssertTrue(sheet.makeFirstResponder(field))
            type("mute", in: sheet)
            XCTAssertEqual(field.stringValue, "mute", "the typed keys reach the search field")
            press("\r", keyCode: 36, in: sheet)
            pump(0.6)
            XCTAssertNil(window.attachedSheet, "running a command closes the menu")
        }

        try openMenuTypeMuteAndReturn()
        XCTAssertFalse(client.micEnabled, "Command-K, mute, Return mutes the microphone")
        XCTAssertEqual(transport.micRequests, [false])

        try openMenuTypeMuteAndReturn()
        XCTAssertTrue(client.micEnabled, "the same keys unmute")
        XCTAssertEqual(transport.micRequests, [false, true])
        XCTAssertNil(PushToTalkOwnership.owner, "the command is not a push-to-talk hold")
        await client.disconnect()
    }

    // MARK: The button beside the orb

    private func control(named name: String, in root: Any) -> NSObject? {
        var seen = Set<ObjectIdentifier>()
        var found: NSObject?
        func visit(_ value: Any) {
            guard found == nil, let object = value as? NSObject,
                  seen.insert(ObjectIdentifier(object)).inserted else { return }
            let label = NSSelectorFromString("accessibilityLabel")
            if object.responds(to: label), object.perform(label)?.takeUnretainedValue() as? String == name,
               object.responds(to: NSSelectorFromString("accessibilityPerformPress")) { found = object; return }
            let children = NSSelectorFromString("accessibilityChildren")
            if object.responds(to: children), let values = object.perform(children)?.takeUnretainedValue() as? [Any] {
                values.forEach(visit)
            }
        }
        visit(root)
        return found
    }

    private func press(_ object: NSObject) -> Bool {
        let selector = NSSelectorFromString("accessibilityPerformPress")
        typealias Press = @convention(c) (AnyObject, Selector) -> Bool
        return unsafeBitCast(object.method(for: selector), to: Press.self)(object, selector)
    }

    /// The press action is what Space sends to the focused button when
    /// macOS's "Keyboard navigation" is on, and what VoiceOver sends. This
    /// process cannot turn that setting on for itself (measured on the Mac,
    /// 12-27: `isFullKeyboardAccessEnabled` stayed false), so Tab reaching
    /// the button is not tested here; the command menu above is the route
    /// that needs no setting.
    func testTheMuteButtonsPressActionMutesAndUnmutesAndRenamesItself() async throws {
        let (client, transport) = await connectedClient()
        let (view, window) = window(OrbMuteButton().environmentObject(client).padding(20)
            .preferredColorScheme(.dark), width: 240, height: 90)
        defer { closeRenderingFixtureWindow(window) }

        let mute = try XCTUnwrap(control(named: "Mute microphone", in: view), "connected: the Mute button is shown")
        XCTAssertTrue(press(mute))
        pump(0.3)
        XCTAssertFalse(client.micEnabled)
        XCTAssertEqual(transport.micRequests, [false])
        XCTAssertNil(control(named: "Mute microphone", in: view), "muted: the button no longer offers Mute")

        let unmute = try XCTUnwrap(control(named: "Unmute microphone", in: view), "muted: the button offers Unmute")
        XCTAssertTrue(press(unmute))
        pump(0.3)
        XCTAssertTrue(client.micEnabled)
        XCTAssertEqual(transport.micRequests, [false, true])
        XCTAssertNotNil(control(named: "Mute microphone", in: view))
        await client.disconnect()
    }
}
