import SwiftUI
import JarvisKit

/// WS-44 voice tuning tab (the ninth drawer tab, "Voice"): pick a voice,
/// play a line, move sliders and hear each change on release, then
/// "Use this voice" saves it for the live Mortimer voice.
///
/// Sections follow the agreed mockup (voice-tuning-2026-12-23 option B):
/// voice, preview with a small scope, identity blend, delivery, tone EQ,
/// and a footer with the unsaved-change count, Revert and Use this voice.
/// Slider ranges come from the speech service's GET /tuning.
struct VoiceTab: View {
    @Bindable var model: VoiceTuningModel
    @EnvironmentObject private var client: JarvisClient
    @State private var showAdvanced = false

    var body: some View {
        VStack(spacing: 0) {
            ScrollView {
                VStack(alignment: .leading, spacing: 10) {
                    Text("VOICE")
                        .font(.system(size: 10, design: .monospaced))
                        .kerning(2.0)
                        .foregroundStyle(AppTheme.textDim)
                    switch model.state {
                    case .loading:
                        Text("loading…").foregroundStyle(AppTheme.textDim).font(.caption)
                    case .empty:
                        Text("The speech service lists no voices.").foregroundStyle(AppTheme.textDim)
                    case .error(let message):
                        VStack(alignment: .leading, spacing: 6) {
                            Text(message).foregroundStyle(AppTheme.red).font(.caption)
                            Button("Try again") { model.start() }
                                .buttonStyle(.bordered)
                                .controlSize(.small)
                        }
                    case .loaded:
                        voiceSection
                        previewSection
                        if let clip = model.compareInfo { compareSection(clip) }
                        if model.blendAvailable {
                            blendSection
                        } else if model.isTunable, model.selectedRow?.engine == "kokoro",
                                  let reason = model.info?.blend.reason {
                            hint("Identity blend: \(reason).")
                        }
                        deliverySection
                        toneSection
                        if !model.extraKeys(group: "advanced").isEmpty {
                            advancedSection
                        }
                    }
                }
                .padding(12)
                .frame(maxWidth: .infinity, alignment: .leading)
            }
            .preserveDrawerScroll("voice")
            if case .loaded = model.state {
                Divider().overlay(AppTheme.hairline)
                footer
            }
        }
        .onAppear {
            let session = client
            model.attachMic(isEnabled: { [weak session] in session?.micEnabled ?? false },
                            setEnabled: { [weak session] on in session?.setMicEnabled(on) })
            model.start(preferred: client.voices.first { $0.id == client.currentVoice }?.localVoice)
        }
    }

    // MARK: - Sections

    private var voiceSection: some View {
        section("Voice") {
            Picker("Voice", selection: Binding(get: { model.selectedVoice },
                                               set: { model.select($0) })) {
                ForEach(model.voices, id: \.voice) { row in
                    Text(Self.displayName(row.voice)).tag(row.voice)
                }
            }
            .labelsHidden()
            .pickerStyle(.menu)
            .accessibilityLabel("Voice")
            if let note = model.voiceNote {
                hint(note)
            }
        }
    }

    private var previewSection: some View {
        section("Preview") {
            HStack(spacing: 8) {
                TextField("Line to speak", text: $model.previewText)
                    .textFieldStyle(.roundedBorder)
                    .onSubmit { model.preview() }
                Button {
                    if model.phase == .idle { model.preview() } else { model.stopPreview() }
                } label: {
                    Image(systemName: model.phase == .idle ? "play.fill" : "stop.fill")
                        .font(.system(size: 12))
                        .frame(width: 30, height: 30)
                        .background(Circle().fill(AppTheme.mortimer.opacity(0.12)))
                        .overlay(Circle().stroke(AppTheme.mortimer, lineWidth: 1))
                        .foregroundStyle(AppTheme.mortimer)
                }
                .buttonStyle(.plain)
                .accessibilityLabel(model.phase == .idle ? "Play preview" : "Stop preview")
            }
            scope
            HStack {
                Text(clipSummary)
                Spacer()
                if model.phase == .synthesizing { Text("rendering…") }
            }
            .font(.system(size: 10.5, design: .monospaced))
            .foregroundStyle(AppTheme.textDim)
            Toggle("Replay when a slider is released", isOn: $model.autoReplay)
                .toggleStyle(.checkbox)
                .font(.caption)
            if model.mutedByPreview {
                hint("Microphone muted while the preview plays.")
            } else if !model.micControlAttached {
                hint("Mute the microphone first, or Mortimer may hear the preview.")
            }
        }
    }

    /// Hear the sample this voice was modelled on beside the voice itself.
    private func compareSection(_ clip: CompareClipInfo) -> some View {
        section("Compare", trailing: "same words, one after the other") {
            HStack(spacing: 6) {
                compareButton("Sample", .sample)
                compareButton("Yours", .yours)
                compareButton("Both", .both)
                if model.nowPlaying != nil {
                    Button("Stop") { model.stopPreview() }
                        .buttonStyle(.bordered)
                        .controlSize(.small)
                }
                Spacer(minLength: 0)
            }
            Text(model.nowPlaying.map { "Playing: \($0)" } ?? "\u{201C}\(clip.text)\u{201D}")
                .font(.caption2)
                .foregroundStyle(model.nowPlaying == nil ? AppTheme.textDim : AppTheme.mortimer)
                .lineLimit(3)
                .fixedSize(horizontal: false, vertical: true)
            Toggle("Compare when a slider is released", isOn: $model.compareOnRelease)
                .toggleStyle(.checkbox)
                .font(.caption)
                .disabled(!model.autoReplay)
        }
    }

    private func compareButton(_ title: String, _ mode: CompareMode) -> some View {
        Button {
            model.compare(mode)
        } label: {
            Label(title, systemImage: "play.fill").lineLimit(1)
        }
        .buttonStyle(.bordered)
        .controlSize(.small)
        .accessibilityLabel("Play \(title)")
    }

    private var scope: some View {
        TimelineView(.animation(minimumInterval: 1.0 / 30.0, paused: model.phase != .playing)) { _ in
            let envelope = model.lastClip?.envelope ?? []
            let progress = model.playbackProgress
            let playedColor = AppTheme.mortimer
            let idleColor = AppTheme.accentDim
            let lineColor = AppTheme.hairline
            Canvas { context, size in
                guard !envelope.isEmpty else {
                    var line = Path()
                    line.move(to: CGPoint(x: 0, y: size.height / 2))
                    line.addLine(to: CGPoint(x: size.width, y: size.height / 2))
                    context.stroke(line, with: .color(lineColor), lineWidth: 1)
                    return
                }
                let step = size.width / CGFloat(envelope.count)
                for (index, level) in envelope.enumerated() {
                    let height = Swift.max(1, CGFloat(level) * (size.height - 4))
                    let rect = CGRect(x: CGFloat(index) * step, y: (size.height - height) / 2,
                                      width: Swift.max(1, step - 1), height: height)
                    let played = progress > 0 && CGFloat(index) / CGFloat(envelope.count) <= CGFloat(progress)
                    context.fill(Path(rect), with: .color(played ? playedColor : idleColor))
                }
            }
        }
        .frame(height: 34)
        .background(RoundedRectangle(cornerRadius: 6).fill(AppTheme.panel))
        .overlay(RoundedRectangle(cornerRadius: 6).stroke(AppTheme.hairline, lineWidth: 1))
        .accessibilityHidden(true)
    }

    private var clipSummary: String {
        guard let clip = model.lastClip else { return "—" }
        let peak = clip.peakDBFS.isFinite ? String(format: "%.1f dBFS pk", clip.peakDBFS) : "silent"
        return String(format: "ready %.2f s · %.1f s · ", clip.readySeconds, clip.durationSeconds) + peak
    }

    private var blendSection: some View {
        section("Identity blend", trailing: "weights are relative") {
            ForEach(0..<model.blendSlots.count, id: \.self) { index in
                blendRow(index)
            }
        }
    }

    @ViewBuilder
    private func blendRow(_ index: Int) -> some View {
        let slot = model.blendSlots[index]
        HStack(spacing: 8) {
            if index == 0 {
                Text(slot.voice ?? model.selectedVoice)
                    .font(.system(size: 11, design: .monospaced))
                    .lineLimit(1)
                    .frame(width: 92, alignment: .leading)
            } else {
                Picker("Blend voice \(index + 1)", selection: Binding(
                    get: { model.blendSlots[index].voice ?? "" },
                    set: { name in
                        model.setBlendVoice(slot: index, name.isEmpty ? nil : name)
                        if model.autoReplay { model.preview() }
                    })) {
                    Text("none").tag("")
                    ForEach(blendChoices(for: index), id: \.self) { name in
                        Text(name).tag(name)
                    }
                }
                .labelsHidden()
                .pickerStyle(.menu)
                .frame(width: 92)
            }
            Slider(value: Binding(get: { model.blendSlots[index].weight },
                                  set: { model.setBlendWeight(slot: index, $0) }),
                   in: 0...1, step: 0.05,
                   onEditingChanged: { model.sliderEditingChanged($0) })
                .disabled(slot.voice == nil)
                .accessibilityLabel("Blend weight \(index + 1)")
            Text(String(format: "%.0f%%", model.share(ofSlot: index) * 100))
                .font(.system(size: 11, design: .monospaced))
                .monospacedDigit()
                .foregroundStyle(model.blendModified ? AppTheme.attn : AppTheme.textDim)
                .frame(width: 44, alignment: .trailing)
        }
    }

    /// Voices a blend slot may pick: any Kokoro voice except the selected one
    /// and those already in another slot (keeps this slot's own choice).
    private func blendChoices(for index: Int) -> [String] {
        let taken = Set(model.blendSlots.enumerated().compactMap { $0.offset == index ? nil : $0.element.voice })
        return model.blendVoices.filter { $0 != model.selectedVoice && !taken.contains($0) }
    }

    private var deliverySection: some View {
        section("Delivery") {
            sliderRow("speed")
            sliderRow("pitch_cents")
            if model.isTunable, model.value("pitch_cents") != model.range("pitch_cents").defaultValue,
               let note = model.note("pitch_cents") {
                hint(note)
            }
            ForEach(model.extraKeys(group: "delivery"), id: \.self) { key in
                sliderRow(key)
            }
        }
    }

    /// A designed voice's finer settings, folded away by default.
    private var advancedSection: some View {
        section("Advanced") {
            DisclosureGroup(isExpanded: $showAdvanced) {
                VStack(alignment: .leading, spacing: 8) {
                    ForEach(model.extraKeys(group: "advanced"), id: \.self) { key in
                        sliderRow(key)
                    }
                }
                .padding(.top, 4)
            } label: {
                Text("Pitch smoothing, band centres, sampling")
                    .font(.caption)
                    .foregroundStyle(AppTheme.textDim)
            }
        }
    }

    private var toneSection: some View {
        section("Tone EQ") {
            sliderRow("body_db")
            sliderRow("mud_db")
            sliderRow("presence_db")
            sliderRow("air_db")
            sliderRow("gain_db")
        }
    }

    private var footer: some View {
        VStack(alignment: .leading, spacing: 4) {
            if let notice = model.notice {
                Text(notice)
                    .font(.caption2)
                    .foregroundStyle(AppTheme.textDim)
                    .lineLimit(2)
                    .fixedSize(horizontal: false, vertical: true)
            }
            HStack(spacing: 8) {
                if model.changedCount > 0 {
                    HStack(spacing: 6) {
                        Circle().fill(AppTheme.attn).frame(width: 6, height: 6)
                        Text(model.changedCount == 1 ? "1 change not saved"
                                                     : "\(model.changedCount) changes not saved")
                    }
                    .font(.caption)
                    .foregroundStyle(AppTheme.attn)
                }
                Spacer(minLength: 4)
                Button("Revert") { Task { await model.revert() } }
                    .buttonStyle(.bordered)
                    .controlSize(.small)
                    .disabled(model.changedCount == 0 || model.isSaving)
                Button("Use this voice") { Task { await model.save() } }
                    .buttonStyle(.borderedProminent)
                    .tint(AppTheme.ok)
                    .controlSize(.small)
                    .disabled(!model.canSave)
            }
        }
        .padding(.horizontal, 12)
        .padding(.vertical, 8)
    }

    // MARK: - Building blocks

    @ViewBuilder
    private func sliderRow(_ key: String) -> some View {
        let range = model.range(key)
        let enabled = model.supports(key)
        HStack(spacing: 8) {
            Text(range.label)
                .font(.system(size: 12))
                .frame(width: 70, alignment: .leading)
            Slider(value: Binding(get: { model.value(key) }, set: { model.setValue(key, $0) }),
                   in: range.min...range.max, step: range.step,
                   onEditingChanged: { model.sliderEditingChanged($0) })
                .accessibilityLabel(range.label)
            Text(Self.format(model.value(key), unit: range.unit, step: range.step))
                .font(.system(size: 11, design: .monospaced))
                .monospacedDigit()
                .foregroundStyle(enabled && model.isModified(key) ? AppTheme.attn : AppTheme.textDim)
                .frame(width: 62, alignment: .trailing)
        }
        .disabled(!enabled)
        .opacity(enabled ? 1 : 0.4)
        .help(model.note(key) ?? "")
    }

    private func section<Content: View>(_ title: String, trailing: String? = nil,
                                        @ViewBuilder content: () -> Content) -> some View {
        VStack(alignment: .leading, spacing: 8) {
            HStack {
                Text(title.uppercased())
                    .font(.system(size: 10.5, weight: .semibold, design: .monospaced))
                    .kerning(1.2)
                    .foregroundStyle(AppTheme.textDim)
                Spacer()
                if let trailing {
                    Text(trailing).font(.caption2).foregroundStyle(AppTheme.textDim.opacity(0.7))
                }
            }
            content()
        }
        .padding(10)
        .frame(maxWidth: .infinity, alignment: .leading)
        .mortimerGlass(.card)
    }

    private func hint(_ text: String) -> some View {
        Text(text)
            .font(.caption2)
            .foregroundStyle(AppTheme.textDim)
            .fixedSize(horizontal: false, vertical: true)
    }

    // MARK: - Formatting (static, testable)

    static func format(_ value: Double, unit: String, step: Double = 0.01) -> String {
        switch unit {
        case "x": return String(format: "%.2f×", value)
        case "cents": return String(format: "%+.0f¢", value)
        case "dB": return String(format: "%+.1f dB", value)
        case "Hz": return String(format: "%.0f Hz", value)
        default: return String(format: step >= 1 ? "%.0f" : "%.2f", value)
        }
    }

    /// "bm_daniel" -> "Daniel (bm_daniel)"; "designed:jarvis" -> "Jarvis (designed)".
    static func displayName(_ voice: String) -> String {
        if voice.hasPrefix("designed:") {
            let name = String(voice.dropFirst("designed:".count))
            return "\(name.prefix(1).uppercased())\(name.dropFirst()) (designed)"
        }
        guard let underscore = voice.firstIndex(of: "_") else { return voice }
        let name = voice[voice.index(after: underscore)...]
        guard !name.isEmpty else { return voice }
        return "\(name.prefix(1).uppercased())\(name.dropFirst()) (\(voice))"
    }
}
