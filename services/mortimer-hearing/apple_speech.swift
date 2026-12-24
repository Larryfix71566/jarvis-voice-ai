// WS-44: Mortimer's hearing on this Mac, using the recogniser built into macOS.
//
// The bot starts one of these per session (jarvis/bot/apple_hearing.py) and
// talks to it over pipes only. It opens no socket and writes no file, and its
// error output never carries recognised words.
//
//   mortimer-apple-hearing [--terms '["Mortimer", ...]']   recognise until stdin closes
//   mortimer-apple-hearing --install                       fetch the language model once
//   mortimer-apple-hearing --capabilities                  prints apple-1
//
// stdin:  'A' + UInt32 big-endian length + 16 kHz mono Int16 little-endian audio
//         'F' + UInt32 big-endian id      the utterance is over
// stdout: one JSON object a line: {"ready":true}, {"part":"..."} (all the words
//         so far, may change), {"done":id,"text":"..."} (the finished words, one
//         for every F), {"error":"code"}
//
// Every utterance gets its own analyzer. One analyzer kept for the whole
// session lost the first words of a later sentence after a mid-sentence finish
// (measured 2026-12-24, macOS 27.0.1). The next one is prepared in advance.
import AVFoundation
import CoreMedia
import Foundation
import Speech

let rate = 16_000.0
let maxChunk = 1 << 20

/// Whole lines, one writer at a time.
actor Output {
    func send(_ object: [String: Any]) {
        guard let data = try? JSONSerialization.data(withJSONObject: object) else { return }
        FileHandle.standardOutput.write(data + Data([10]))
    }
}

struct Failure: Error { let code: String }

/// Blocking pipe reads stay off the cooperative thread pool.
func readExactly(_ count: Int) -> Data? {
    var data = Data()
    while data.count < count {
        guard let more = try? FileHandle.standardInput.read(upToCount: count - data.count), !more.isEmpty
        else { return nil }
        data.append(more)
    }
    return data
}

enum Command: Sendable { case audio(Data), finish(UInt32) }

func commands() -> AsyncStream<Command> {
    AsyncStream { stream in
        Thread.detachNewThread {
            while let head = readExactly(5) {
                let value = head.dropFirst().reduce(UInt32(0)) { $0 << 8 | UInt32($1) }
                switch head[0] {
                case UInt8(ascii: "A"):
                    guard value > 0, value % 2 == 0, value <= maxChunk, let pcm = readExactly(Int(value))
                    else { stream.finish(); return }
                    stream.yield(.audio(pcm))
                case UInt8(ascii: "F"): stream.yield(.finish(value))
                default: stream.finish(); return
                }
            }
            stream.finish()
        }
    }
}

/// `fast` gives words while the person is still talking, about a second in; it is
/// how an interruption is noticed. Without it the recogniser waits about four
/// seconds but was more accurate on real room recordings, so the finished words
/// come from that one.
func transcriber(fast: Bool) async throws -> SpeechTranscriber {
    guard SpeechTranscriber.isAvailable,
          let locale = await SpeechTranscriber.supportedLocale(equivalentTo: Locale(identifier: "en_US"))
    else { throw Failure(code: "unsupported") }
    return SpeechTranscriber(locale: locale, transcriptionOptions: [],
                             reportingOptions: fast ? [.volatileResults, .fastResults] : [],
                             attributeOptions: [])
}

func install() async throws {
    let module = try await transcriber(fast: false)
    if let request = try await AssetInventory.assetInstallationRequest(supporting: [module]) {
        try await request.downloadAndInstall()
    }
    guard await AssetInventory.status(forModules: [module]) == .installed else { throw Failure(code: "not_installed") }
}

/// One analyzer over one utterance. `shown`, when given, gets the words so far.
struct Pass: Sendable {
    let analyzer: SpeechAnalyzer
    let feed: AsyncStream<AnalyzerInput>.Continuation
    let words: Task<String, any Error>

    init(fast: Bool, terms: [String], format: AVAudioFormat,
         shown: (@Sendable (String) async -> Void)? = nil) async throws {
        let module = try await transcriber(fast: fast)
        analyzer = SpeechAnalyzer(modules: [module])
        if !terms.isEmpty {
            let context = AnalysisContext()
            context.contextualStrings[.general] = terms
            try await analyzer.setContext(context)
        }
        let (input, feed) = AsyncStream<AnalyzerInput>.makeStream()
        self.feed = feed
        try await analyzer.prepareToAnalyze(in: format)
        try await analyzer.start(inputSequence: input)
        words = Task {
            var settled = "", last = ""
            for try await result in module.results {
                let text = settled + String(result.text.characters)
                if result.isFinal { settled = text }
                if text != last, !text.isEmpty {
                    last = text
                    await shown?(text)
                }
            }
            return settled
        }
    }

    func finish() async throws -> String {
        feed.finish()
        try await analyzer.finalizeAndFinishThroughEndOfInput()
        return try await words.value.trimmingCharacters(in: .whitespacesAndNewlines)
    }

    func abandon() async {
        feed.finish()
        await analyzer.cancelAndFinishNow()
        words.cancel()
    }
}

/// One utterance, heard twice: early words and finished words. Two analyzers,
/// because two transcribers in one share a single mode, whichever starts first.
struct Utterance: Sendable {
    let exact: Pass, early: Pass

    init(terms: [String], format: AVAudioFormat, output: Output) async throws {
        exact = try await Pass(fast: false, terms: terms, format: format)
        early = try await Pass(fast: true, terms: terms, format: format) { await output.send(["part": $0]) }
    }

    func hear(_ pcm: Data, format: AVAudioFormat) {
        for pass in [exact, early] {   // each analyzer owns its buffer
            let count = AVAudioFrameCount(pcm.count / 2)
            guard let buffer = AVAudioPCMBuffer(pcmFormat: format, frameCapacity: count) else { continue }
            buffer.frameLength = count
            pcm.withUnsafeBytes { raw in
                _ = memcpy(buffer.int16ChannelData![0], raw.baseAddress!, pcm.count)
            }
            pass.feed.yield(AnalyzerInput(buffer: buffer))
        }
    }

    func finish() async throws -> String {
        await early.abandon()
        _ = await early.words.result   // no early words after the finished ones
        return try await exact.finish()
    }

    func abandon() async {
        await early.abandon()
        await exact.abandon()
    }
}

func listen(terms: [String], output: Output) async throws {
    let module = try await transcriber(fast: false)
    guard await AssetInventory.status(forModules: [module]) == .installed else { throw Failure(code: "not_installed") }
    guard let format = AVAudioFormat(commonFormat: .pcmFormatInt16, sampleRate: rate, channels: 1, interleaved: true),
          await module.availableCompatibleAudioFormats.contains(where: {
              $0.sampleRate == rate && $0.commonFormat == .pcmFormatInt16 && $0.channelCount == 1 })
    else { throw Failure(code: "audio_format") }
    var current = try await Utterance(terms: terms, format: format, output: output)
    var heard = false
    await output.send(["ready": true])

    for await command in commands() {
        switch command {
        case .audio(let pcm):
            current.hear(pcm, format: format)
            heard = true
        case .finish(let id):
            var text = ""
            if heard {
                text = try await current.finish()
                heard = false
                await output.send(["done": Int(id), "text": text])
                current = try await Utterance(terms: terms, format: format, output: output)
            } else {
                await output.send(["done": Int(id), "text": text])
            }
        }
    }
    await current.abandon()
}

@main struct Main {
    static func main() async {
        let output = Output()
        let arguments = Array(CommandLine.arguments.dropFirst())
        do {
            switch arguments.first {
            case "--capabilities": print("apple-1")
            case "--install": try await install(); print("installed")
            case nil: try await listen(terms: [], output: output)
            case "--terms" where arguments.count == 2:
                let terms = try JSONDecoder().decode([String].self, from: Data(arguments[1].utf8))
                try await listen(terms: terms, output: output)
            default: throw Failure(code: "arguments")
            }
        } catch {
            await output.send(["error": (error as? Failure)?.code ?? "recogniser"])
            exit(1)
        }
    }
}
