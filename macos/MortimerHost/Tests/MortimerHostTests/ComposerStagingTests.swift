import XCTest
import AppKit
import UniformTypeIdentifiers
import JarvisKit
@testable import MortimerHost

/// Interface cleanup Phase 2, plan §5.3: paste, choose and drop each stage an
/// item in the attachment store. These drive `AttachmentIntake`, the entry
/// points the composer pill's menu ("Paste content", the file importer) and
/// the whole-window drop modifier call. Nothing here opens a panel, starts a
/// drag or touches the general pasteboard.
@MainActor
final class ComposerStagingTests: XCTestCase {
    private static let png1x1 = Data(base64Encoded:
        "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNkYPhfDwAChwGA60e6kgAAAABJRU5ErkJggg==")!

    private var temporaryFiles: [URL] = []

    override func tearDown() {
        for url in temporaryFiles { try? FileManager.default.removeItem(at: url) }
        temporaryFiles = []
    }

    private func text(_ item: SharedContentTransfer?) -> String? {
        item.map { String(decoding: $0.payload, as: UTF8.self) }
    }

    private func temporaryTextFile(_ contents: String) throws -> URL {
        let url = FileManager.default.temporaryDirectory
            .appendingPathComponent("composer-staging-\(UUID().uuidString).txt")
        try Data(contents.utf8).write(to: url)
        temporaryFiles.append(url)
        return url
    }

    private func textProvider(_ contents: String) -> NSItemProvider {
        let provider = NSItemProvider()
        provider.registerDataRepresentation(forTypeIdentifier: UTType.plainText.identifier, visibility: .all) { completion in
            completion(Data(contents.utf8), nil)
            return nil
        }
        return provider
    }

    /// Drop completions arrive on the main queue; pump it, bounded.
    private func pump(until condition: () -> Bool, timeout: TimeInterval = 5) {
        let deadline = Date().addingTimeInterval(timeout)
        while !condition() && Date() < deadline {
            RunLoop.main.run(until: Date().addingTimeInterval(0.02))
        }
    }

    // MARK: Paste

    func testPasteStagesClipboardTextWithoutApprovingIt() {
        let board = NSPasteboard.withUniqueName()
        defer { board.releaseGlobally() }
        _ = board.declareTypes([.string], owner: nil)
        XCTAssertTrue(board.setString("pasted request text", forType: .string))
        let store = AttachmentStore()
        AttachmentIntake.paste(into: store, board: board)
        XCTAssertEqual(store.staged.count, 1)
        XCTAssertEqual(store.staged.first?.kind, .text)
        XCTAssertEqual(text(store.staged.first), "pasted request text")
        XCTAssertNil(store.error)
        XCTAssertTrue(store.approvedIDs.isEmpty, "staged content is not approved until the user approves it")
    }

    func testPastePrefersAnImageOverText() {
        let board = NSPasteboard.withUniqueName()
        defer { board.releaseGlobally() }
        _ = board.declareTypes([.png, .string], owner: nil)
        XCTAssertTrue(board.setData(Self.png1x1, forType: .png))
        XCTAssertTrue(board.setString("caption beside the image", forType: .string))
        let store = AttachmentStore()
        AttachmentIntake.paste(into: store, board: board)
        XCTAssertEqual(store.staged.count, 1)
        XCTAssertEqual(store.staged.first?.kind, .image)
        XCTAssertNil(store.error)
    }

    func testPasteWithNothingSupportedStagesNothingAndSaysWhy() {
        let board = NSPasteboard.withUniqueName()
        defer { board.releaseGlobally() }
        board.clearContents()
        let store = AttachmentStore()
        AttachmentIntake.paste(into: store, board: board)
        XCTAssertTrue(store.staged.isEmpty)
        XCTAssertEqual(store.error, "Clipboard has no supported text or image.")
    }

    // MARK: Choose

    func testChosenFilesAreStagedUpToFour() throws {
        let urls = try (0..<5).map { try temporaryTextFile("chosen file \($0)") }
        let store = AttachmentStore()
        AttachmentIntake.importFiles(.success(urls), into: store)
        XCTAssertEqual(store.staged.count, 4)
        XCTAssertEqual(store.staged.compactMap { text($0) },
                       ["chosen file 0", "chosen file 1", "chosen file 2", "chosen file 3"])
        XCTAssertNil(store.error, "the fifth file is never read, so the four-item notice is not raised")
        XCTAssertTrue(store.approvedIDs.isEmpty)
    }

    func testACancelledOrUnreadableChoiceStagesNothing() throws {
        let store = AttachmentStore()
        AttachmentIntake.importFiles(.failure(CocoaError(.userCancelled)), into: store)
        XCTAssertTrue(store.staged.isEmpty)
        let missing = FileManager.default.temporaryDirectory
            .appendingPathComponent("composer-staging-missing-\(UUID().uuidString).txt")
        let readable = try temporaryTextFile("the readable one")
        AttachmentIntake.importFiles(.success([missing, readable]), into: store)
        XCTAssertEqual(store.staged.compactMap { text($0) }, ["the readable one"])
    }

    // MARK: Drop (the composer and the whole window share this path)

    func testDropTypesCoverFilesTextAndImages() {
        let types = AttachmentIntake.dropTypeIdentifiers
        XCTAssertTrue(types.contains(UTType.fileURL.identifier))
        XCTAssertTrue(types.contains(UTType.plainText.identifier))
        XCTAssertTrue(types.contains(UTType.png.identifier))
    }

    func testDroppedTextReachesTheStore() {
        let store = AttachmentStore()
        XCTAssertTrue(AttachmentIntake.handleDrop([textProvider("dropped on the window")], into: store))
        pump(until: { store.staged.count == 1 })
        XCTAssertEqual(store.staged.count, 1)
        XCTAssertEqual(text(store.staged.first), "dropped on the window")
        XCTAssertNil(store.error)
        XCTAssertTrue(store.approvedIDs.isEmpty)
    }

    func testOnlyFourDroppedItemsAreLoaded() {
        let store = AttachmentStore()
        let providers = (0..<5).map { textProvider("dropped item \($0)") }
        XCTAssertTrue(AttachmentIntake.handleDrop(providers, into: store))
        pump(until: { store.staged.count == 4 })
        // Give a fifth load, if one had been started, time to arrive.
        RunLoop.main.run(until: Date().addingTimeInterval(0.3))
        XCTAssertEqual(store.staged.count, 4)
        XCTAssertFalse(store.staged.contains { text($0) == "dropped item 4" })
        XCTAssertNil(store.error, "the fifth provider is never loaded, so the four-item notice is not raised")
    }

    func testAnUnsupportedDropIsRefusedWithAReason() {
        let provider = NSItemProvider()
        provider.registerDataRepresentation(forTypeIdentifier: UTType.pdf.identifier, visibility: .all) { completion in
            completion(Data("%PDF-1.4".utf8), nil)
            return nil
        }
        let store = AttachmentStore()
        XCTAssertTrue(AttachmentIntake.handleDrop([provider], into: store))
        XCTAssertTrue(store.staged.isEmpty)
        XCTAssertEqual(store.error, "That item type is not supported.")
    }

    func testAnEmptyDropIsNotAccepted() {
        let store = AttachmentStore()
        XCTAssertFalse(AttachmentIntake.handleDrop([], into: store))
        XCTAssertTrue(store.staged.isEmpty)
        XCTAssertNil(store.error)
    }

    func testADropThatCompletesAfterClearDoesNotComeBack() {
        let store = AttachmentStore()
        let held = HeldCompletion()
        let provider = NSItemProvider()
        provider.registerDataRepresentation(forTypeIdentifier: UTType.plainText.identifier, visibility: .all) { completion in
            DispatchQueue.main.async { held.deliver = completion }
            return nil
        }
        XCTAssertTrue(AttachmentIntake.handleDrop([provider], into: store))
        pump(until: { held.deliver != nil })
        XCTAssertNotNil(held.deliver, "the provider was asked for its data")
        store.clear()
        held.deliver?(Data("arrived late".utf8), nil)
        RunLoop.main.run(until: Date().addingTimeInterval(0.3))
        XCTAssertTrue(store.staged.isEmpty, "content the user cleared is not restored by a late completion")
        XCTAssertNil(store.error)
    }
}

/// Holds a provider's completion so a test can deliver it late. Written and
/// read on the main queue only.
private final class HeldCompletion: @unchecked Sendable {
    var deliver: ((Data?, Error?) -> Void)?
}
