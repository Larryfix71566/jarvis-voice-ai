// Private pipe protocol: little-endian u32 frame count, then mono Float32.
// A zero request flushes; EOF without it aborts. No files or audio device.
// Optional arguments: --cents N  --rate-milli N (1000 is normal pace)
// --overlap N. Without them the sound and framing are the original ones.
// --capabilities prints what this build understands and exits.
import AVFoundation
import Foundation

private let block = 7680
private let lead = 4800
private let preRoll = 12000
private let maxRender = 1024

private enum PitchError: Error { case protocolError, rendering, arguments }

private struct Settings {
    var cents = 100
    var rateMilli = 1000
    var overlap = 16

    init(_ arguments: [String]) throws {
        guard arguments.count % 2 == 0 else { throw PitchError.arguments }
        for i in stride(from: 0, to: arguments.count, by: 2) {
            guard let value = Int(arguments[i + 1]) else { throw PitchError.arguments }
            // The unit's own limits, except rate: the framing below is checked
            // for half to double pace only.
            switch arguments[i] {
            case "--cents" where (-2400...2400).contains(value): cents = value
            case "--rate-milli" where (500...2000).contains(value): rateMilli = value
            case "--overlap" where (3...32).contains(value): overlap = value
            default: throw PitchError.arguments
            }
        }
    }
}

private final class Input {
    // Manual offline rendering and the input callback are synchronous.
    private var ring = [Float](repeating: 0, count: preRoll + lead + block)
    private var readIndex = 0
    private var used = 0
    private(set) var starved = false

    func append(_ samples: UnsafeBufferPointer<Float>) throws {
        guard samples.count <= ring.count - used else { throw PitchError.protocolError }
        for sample in samples {
            ring[(readIndex + used) % ring.count] = sample
            used += 1
        }
    }

    func zeros(_ n: Int) throws {
        try [Float](repeating: 0, count: n).withUnsafeBufferPointer(append)
    }

    func pull(_ dest: UnsafeMutablePointer<Float>, _ frames: Int) {
        let available = min(frames, used)
        for i in 0..<available {
            dest[i] = ring[readIndex]
            readIndex = (readIndex + 1) % ring.count
        }
        used -= available
        if available < frames {
            starved = true
            dest.advanced(by: available).initialize(repeating: 0, count: frames - available)
        }
    }
}

private func readExact(_ length: Int) throws -> Data? {
    var data = Data()
    while data.count < length {
        guard let part = try FileHandle.standardInput.read(upToCount: length - data.count),
              !part.isEmpty else {
            if data.isEmpty { return nil }
            throw PitchError.protocolError
        }
        data.append(part)
    }
    return data
}

private func reply(_ samples: Data) throws {
    var count = UInt32(samples.count / MemoryLayout<Float>.size).littleEndian
    try FileHandle.standardOutput.write(contentsOf: withUnsafeBytes(of: &count) { Data($0) })
    try FileHandle.standardOutput.write(contentsOf: samples)
}

private func run(_ settings: Settings) throws {
    let input = Input()
    let format = AVAudioFormat(standardFormatWithSampleRate: 24000, channels: 1)!
    let source = AVAudioSourceNode(format: format) { _, _, frames, buffers in
        let buffer = UnsafeMutableAudioBufferListPointer(buffers)[0]
        guard let data = buffer.mData else { return kAudio_ParamError }
        input.pull(data.assumingMemoryBound(to: Float.self), Int(frames))
        return noErr
    }
    let engine = AVAudioEngine()
    let pitch = AVAudioUnitTimePitch()
    pitch.pitch = Float(settings.cents)
    pitch.rate = Float(settings.rateMilli) / 1000
    pitch.overlap = Float(settings.overlap)
    engine.attach(source)
    engine.attach(pitch)
    engine.connect(source, to: pitch, format: format)
    engine.connect(pitch, to: engine.mainMixerNode, format: format)
    try engine.enableManualRenderingMode(.offline, format: format, maximumFrameCount: UInt32(maxRender))
    let out = AVAudioPCMBuffer(pcmFormat: format, frameCapacity: UInt32(maxRender))!
    try engine.start()
    defer { engine.stop() }

    func render(to end: Int64, sendFrom start: Int64) throws -> Data {
        var result = Data()
        var stalls = 0
        while engine.manualRenderingSampleTime < end {
            let before = engine.manualRenderingSampleTime
            let count = AVAudioFrameCount(min(Int64(maxRender), end - before))
            switch try engine.renderOffline(count, to: out) {
            case .success:
                guard !input.starved, out.frameLength > 0,
                      engine.manualRenderingSampleTime > before else { throw PitchError.rendering }
                let skip = Int(max(0, start - before))
                let take = Int(out.frameLength) - skip
                if take > 0 {
                    result.append(UnsafeBufferPointer(start: out.floatChannelData![0] + skip,
                                                      count: take))
                }
                stalls = 0
            case .cannotDoInCurrentContext, .insufficientDataFromInputNode:
                stalls += 1
                if stalls > 50 { throw PitchError.rendering }
            case .error:
                throw PitchError.rendering
            @unknown default:
                throw PitchError.rendering
            }
        }
        return result
    }

    // The timeline above counts output frames, the pipe counts input frames.
    // At rate r, x input frames become x / r output frames. Rounding down when
    // asking for output keeps the unit from reading past what was offered;
    // rounding the tail up keeps the end of the word. At 1000 both are x.
    let rate = Int64(settings.rateMilli)
    func outputFloor(_ x: Int64) -> Int64 { x * 1000 / rate }
    func outputCeil(_ x: Int64) -> Int64 { (x * 1000 + rate - 1) / rate }
    let start = outputFloor(Int64(preRoll))
    let tail = max(Int64(lead), outputCeil(Int64(lead)))

    try input.zeros(preRoll)
    _ = try render(to: outputFloor(Int64(preRoll - lead)), sendFrom: start)
    var offered = Int64(preRoll)
    while let header = try readExact(4) {
        let n = Int(header.withUnsafeBytes { $0.loadUnaligned(as: UInt32.self).littleEndian })
        if n == 0 {
            // Render the rest of the original duration plus bounded DSP tail.
            try input.zeros(preRoll + lead)
            try reply(try render(to: outputFloor(offered) + tail, sendFrom: start))
            return
        }
        guard n <= block, let data = try readExact(n * 4) else { throw PitchError.protocolError }
        var samples = [Float](repeating: 0, count: n)
        _ = samples.withUnsafeMutableBytes { data.copyBytes(to: $0) }
        try samples.withUnsafeBufferPointer(input.append)
        offered += Int64(n)
        try reply(try render(to: outputFloor(offered - Int64(lead)), sendFrom: start))
    }
}

do {
    let arguments = Array(CommandLine.arguments.dropFirst())
    if arguments == ["--capabilities"] {
        try FileHandle.standardOutput.write(contentsOf: Data("tune-1\n".utf8))
        exit(0)
    }
    try run(Settings(arguments))
} catch {
    FileHandle.standardError.write(Data("full isolation pitch failed\n".utf8))
    exit(1)
}
