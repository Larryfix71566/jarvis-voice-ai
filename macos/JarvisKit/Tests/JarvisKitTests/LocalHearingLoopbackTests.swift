import AVFoundation
import XCTest

@testable import JarvisKit

extension NativeAudioTransportTests {
  func testSyntheticHearingLoopback() async throws {
    let env = ProcessInfo.processInfo.environment
    guard let raw = env["HEARING_TEST_PORT"], let port = UInt16(raw),
      let root = env["HEARING_TEST_FIXTURES"]
    else { throw XCTSkip() }
    var config = JarvisConfig(
      botURL: URL(string: "http://127.0.0.1:\(port)")!,
      adminURL: URL(string: "http://127.0.0.1:7861")!,
      wakeWordURL: URL(string: "ws://127.0.0.1:7862/ws")!, token: nil)
    config.hearingProvider = "local"
    let audio = StubAudio()
    let transport = NativeAudioTransport(makeAudio: { audio })
    let delegate = Recorder()
    transport.delegate = delegate
    try await transport.connect(config: config)
    func received(_ string: String, count: Int = 1) async throws {
      for _ in 0..<500 {
        if delegate.frames.filter({ String(decoding: $0, as: UTF8.self).contains(string) }).count
          >= count
        {
          return
        }
        try await Task.sleep(nanoseconds: 50_000_000)
      }
      throw JarvisError.transport("missing " + string)
    }
    func speak(_ name: String) async throws {
      let data =
        Data(repeating: 0, count: 16000)
        + (try Data(contentsOf: URL(fileURLWithPath: root + "/" + name + ".pcm")))
      let origin = ProcessInfo.processInfo.systemUptime
      for index in stride(from: 0, to: data.count, by: 1024) {
        let time = AVAudioTime.hostTime(forSeconds: origin + Double(index) / 32000)
        audio.onCapturedPCM?(
          data.subdata(in: index..<min(index + 1024, data.count)),
          AudioLevelSample(rms: 0.1, hostTime: time))
        try await Task.sleep(nanoseconds: 32_000_000)
      }
    }
    try await received("local-v1")
    try await speak("public")
    try await received("proof-public")
    try await speak("private")
    try await received("proof-private")
    try transport.send(Data(#"{"type":"crash"}"#.utf8))
    try await received("voice/routes", count: 3)
    try transport.send(Data(#"{"type":"typing"}"#.utf8))
    try await received("proof-typed")
    await transport.disconnect()
  }
}
