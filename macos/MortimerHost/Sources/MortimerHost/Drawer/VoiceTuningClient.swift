import Foundation

/// WS-44 voice tuning tab: the wire types and the HTTP client for the local
/// speech service's tuning routes (services/mortimer-speech/tuning.py).
///
/// The speech service lives on 127.0.0.1:7863 (ROADMAP §3, WS-44). JarvisKit's
/// JarvisConfig has no URL for it and JarvisHTTP attaches the bot's bearer
/// token, which this service neither needs nor should receive, so this client
/// keeps its own ephemeral URLSession. It never sends an Origin header; the
/// service refuses a save that carries one.

/// One voice's settings: the numeric knobs by key (speed, pitch_cents,
/// body_db, ...) plus the blend. Encodes flat, exactly the shape the service's
/// `PUT /tuning/{voice}` and `POST /synthesize` `tune` take.
struct VoiceSettings: Codable, Equatable, Sendable {
    var values: [String: Double]
    var blend: [BlendPart]

    init(values: [String: Double] = [:], blend: [BlendPart] = []) {
        self.values = values
        self.blend = blend
    }

    private struct Key: CodingKey {
        var stringValue: String
        var intValue: Int? { nil }
        init(stringValue: String) { self.stringValue = stringValue }
        init?(intValue: Int) { return nil }
    }

    init(from decoder: Decoder) throws {
        let container = try decoder.container(keyedBy: Key.self)
        var values: [String: Double] = [:]
        var blend: [BlendPart] = []
        for key in container.allKeys {
            if key.stringValue == "blend" {
                blend = try container.decode([BlendPart].self, forKey: key)
            } else if let number = try? container.decode(Double.self, forKey: key) {
                values[key.stringValue] = number
            }
        }
        self.values = values
        self.blend = blend
    }

    func encode(to encoder: Encoder) throws {
        var container = encoder.container(keyedBy: Key.self)
        for (key, value) in values {
            try container.encode(value, forKey: Key(stringValue: key))
        }
        try container.encode(blend, forKey: Key(stringValue: "blend"))
    }
}

struct BlendPart: Codable, Equatable, Sendable {
    var voice: String
    var weight: Double
}

/// One slider's range, as `GET /tuning` reports it. `group` is set only in a
/// designed voice's own ranges: "delivery", "tone" or "advanced".
struct KnobRange: Codable, Equatable, Sendable {
    let label: String
    let min: Double
    let max: Double
    let step: Double
    let defaultValue: Double
    let unit: String
    var group: String? = nil

    enum CodingKeys: String, CodingKey {
        case label, min, max, step, unit, group
        case defaultValue = "default"
    }
}

/// One row of `GET /tuning`'s voice list. A designed voice (Jarvis) carries
/// its own `ranges` and `notes`: its knobs share keys with Kokoro's where they
/// are the same place in the sound, but its defaults are its own sound.
struct TunableVoice: Codable, Equatable, Sendable {
    let voice: String
    let engine: String
    let tunable: Bool
    let knobs: [String]
    let note: String?
    var ranges: [String: KnobRange]? = nil
    var notes: [String: String]? = nil
    /// A clip to hear beside this voice while tuning it, when it has one.
    var compare: CompareClipInfo? = nil
}

/// The clip `GET /compare/{voice}` plays, and the words it says.
struct CompareClipInfo: Codable, Equatable, Sendable {
    let label: String
    let text: String
}

struct BlendInfo: Codable, Equatable, Sendable {
    let available: Bool
    let maxVoices: Int
    let voices: [String]
    let reason: String?

    enum CodingKeys: String, CodingKey {
        case available, voices, reason
        case maxVoices = "max_voices"
    }
}

/// `GET /tuning`.
struct VoiceTuningInfo: Codable, Equatable, Sendable {
    let saved: [String: VoiceSettings]
    let defaults: VoiceSettings
    let ranges: [String: KnobRange]
    let notes: [String: String]?
    let voices: [TunableVoice]
    let blend: BlendInfo
    let file: String?
    let fileError: String?

    enum CodingKeys: String, CodingKey {
        case saved, defaults, ranges, notes, voices, blend, file
        case fileError = "file_error"
    }
}

/// What can go wrong talking to the speech service, with the words the tab
/// shows for each.
enum VoiceTuningError: Error, Equatable {
    case unreachable
    case busy
    case notReady(String)
    case refused(status: Int, message: String)
    case decoding(String)

    var message: String {
        switch self {
        case .unreachable:
            return "The speech service isn't running (127.0.0.1:7863)."
        case .busy:
            return "Mortimer is speaking, try again in a moment."
        case .notReady(let state):
            return "That voice is still getting ready (\(state)); try again in a moment."
        case .refused(_, let message):
            return message
        case .decoding(let detail):
            return "The speech service sent something unexpected: \(detail)"
        }
    }
}

struct PreviewAudio: Equatable, Sendable {
    let pcm: Data
    let sampleRate: Int
}

/// The calls the tab makes. A protocol so tests inject a fake.
protocol VoiceTuningService: Sendable {
    func info() async throws -> VoiceTuningInfo
    func synthesize(text: String, voice: String, tune: VoiceSettings?) async throws -> PreviewAudio
    func save(voice: String, settings: VoiceSettings) async throws
    /// The comparison clip of a voice that lists one.
    func compareClip(voice: String) async throws -> PreviewAudio
    /// Starts loading a designed voice; it loads only when asked.
    func warm(voice: String) async throws
}

struct SpeechTuningHTTPClient: VoiceTuningService {
    static let defaultBaseURL = URL(string: "http://127.0.0.1:7863")!
    /// Kokoro's native rate; the service also says so in X-Sample-Rate.
    static let defaultSampleRate = 24000

    let baseURL: URL
    private let session: URLSession

    init(baseURL: URL = SpeechTuningHTTPClient.defaultBaseURL) {
        self.baseURL = baseURL
        let configuration = URLSessionConfiguration.ephemeral
        configuration.urlCache = nil
        configuration.httpCookieStorage = nil
        configuration.requestCachePolicy = .reloadIgnoringLocalCacheData
        configuration.timeoutIntervalForRequest = 30
        self.session = URLSession(configuration: configuration)
    }

    /// `preview: true` tells the service this is a tab preview: a designed
    /// voice then uses a fixed seed (the same take on every replay), sends
    /// the clip whole, and gives way to live speech (503 "busy").
    private struct SynthesizeBody: Encodable {
        let text: String
        let voice: String
        let tune: VoiceSettings?
        let preview: Bool
    }

    func info() async throws -> VoiceTuningInfo {
        var request = URLRequest(url: baseURL.appending(path: "tuning"))
        request.httpMethod = "GET"
        let result: (Data, HTTPURLResponse)
        do {
            result = try await send(request)
        } catch VoiceTuningError.refused(404, _) {
            // A speech service started before this tab existed has no
            // /tuning route: it needs one restart (com.mortimer.speech).
            throw VoiceTuningError.refused(
                status: 404, message: "The speech service is running older code; restart it to use this tab.")
        }
        do {
            return try JSONDecoder().decode(VoiceTuningInfo.self, from: result.0)
        } catch {
            throw VoiceTuningError.decoding("\(error)")
        }
    }

    func synthesize(text: String, voice: String, tune: VoiceSettings?) async throws -> PreviewAudio {
        var request = URLRequest(url: baseURL.appending(path: "synthesize"))
        request.httpMethod = "POST"
        request.setValue("application/json", forHTTPHeaderField: "Content-Type")
        request.httpBody = try JSONEncoder().encode(
            SynthesizeBody(text: text, voice: voice, tune: tune, preview: true))
        let (data, response) = try await send(request)
        let rate = response.value(forHTTPHeaderField: "X-Sample-Rate").flatMap { Int($0) }
            ?? Self.defaultSampleRate
        return PreviewAudio(pcm: data, sampleRate: rate)
    }

    func compareClip(voice: String) async throws -> PreviewAudio {
        let (data, response) = try await send(URLRequest(url: try url("compare", voice: voice)))
        let rate = response.value(forHTTPHeaderField: "X-Sample-Rate").flatMap { Int($0) }
            ?? Self.defaultSampleRate
        return PreviewAudio(pcm: data, sampleRate: rate)
    }

    func warm(voice: String) async throws {
        var request = URLRequest(url: baseURL.appending(path: "warm"))
        request.httpMethod = "POST"
        request.setValue("application/json", forHTTPHeaderField: "Content-Type")
        request.httpBody = try JSONEncoder().encode(["voice": voice])
        _ = try await send(request)
    }

    private func url(_ route: String, voice: String) throws -> URL {
        // The voice id goes in one path segment ("designed:jarvis" included;
        // ":" is legal in a path). Encode defensively anyway.
        var allowed = CharacterSet.urlPathAllowed
        allowed.remove(charactersIn: "/")
        let segment = voice.addingPercentEncoding(withAllowedCharacters: allowed) ?? voice
        guard let url = URL(string: baseURL.absoluteString + "/\(route)/" + segment) else {
            throw VoiceTuningError.refused(status: 400, message: "bad voice id")
        }
        return url
    }

    func save(voice: String, settings: VoiceSettings) async throws {
        var request = URLRequest(url: try url("tuning", voice: voice))
        request.httpMethod = "PUT"
        request.setValue("application/json", forHTTPHeaderField: "Content-Type")
        request.httpBody = try JSONEncoder().encode(settings)
        _ = try await send(request)
    }

    private func send(_ request: URLRequest) async throws -> (Data, HTTPURLResponse) {
        let result: (Data, URLResponse)
        do {
            result = try await session.data(for: request)
        } catch let error as URLError where error.code == .cancelled {
            throw CancellationError()
        } catch is URLError {
            throw VoiceTuningError.unreachable
        }
        let (data, response) = result
        guard let http = response as? HTTPURLResponse else {
            throw VoiceTuningError.decoding("non-HTTP response")
        }
        if (200...299).contains(http.statusCode) { return (data, http) }
        throw Self.error(status: http.statusCode, body: data)
    }

    /// Maps a non-2xx reply. Internal so tests can pin the mapping.
    static func error(status: Int, body: Data) -> VoiceTuningError {
        let object = (try? JSONSerialization.jsonObject(with: body)) as? [String: Any]
        let message = object?["error"] as? String ?? "HTTP \(status)"
        if status == 503 {
            let state = object?["state"] as? String ?? "busy"
            return state == "busy" ? .busy : .notReady(state)
        }
        return .refused(status: status, message: message)
    }
}

/// 16-bit mono little-endian PCM wrapped in a RIFF/WAVE header, so
/// AVAudioPlayer can play it from memory.
enum WAV {
    static func wrap(pcm: Data, sampleRate: Int) -> Data {
        var out = Data()
        func u32(_ v: UInt32) { var le = v.littleEndian; withUnsafeBytes(of: &le) { out.append(contentsOf: $0) } }
        func u16(_ v: UInt16) { var le = v.littleEndian; withUnsafeBytes(of: &le) { out.append(contentsOf: $0) } }
        let dataSize = UInt32(pcm.count)
        out.append(contentsOf: Array("RIFF".utf8)); u32(36 + dataSize)
        out.append(contentsOf: Array("WAVE".utf8))
        out.append(contentsOf: Array("fmt ".utf8)); u32(16)
        u16(1)                              // PCM
        u16(1)                              // mono
        u32(UInt32(sampleRate))
        u32(UInt32(sampleRate) * 2)         // byte rate
        u16(2)                              // block align
        u16(16)                             // bits per sample
        out.append(contentsOf: Array("data".utf8)); u32(dataSize)
        out.append(pcm)
        return out
    }

    /// Peak level in dBFS and a coarse envelope (max |sample| per bucket,
    /// 0...1) for the tab's small scope.
    static func levels(pcm: Data, buckets: Int) -> (peakDBFS: Double, envelope: [Double]) {
        let count = pcm.count / 2
        guard count > 0, buckets > 0 else { return (-.infinity, []) }
        var envelope = [Double](repeating: 0, count: buckets)
        var peak = 0.0
        pcm.withUnsafeBytes { raw in
            for i in 0..<count {
                let lo = UInt16(raw[2 * i]), hi = UInt16(raw[2 * i + 1])
                let sample = Int16(bitPattern: lo | (hi << 8))
                let magnitude = Swift.abs(Double(sample)) / 32767.0
                let bucket = Swift.min(buckets - 1, i * buckets / count)
                if magnitude > envelope[bucket] { envelope[bucket] = magnitude }
                if magnitude > peak { peak = magnitude }
            }
        }
        return (peak > 0 ? 20 * log10(peak) : -.infinity, envelope)
    }
}
