import SwiftUI
import JarvisKit

/// Timing for the words that go with the ring.
enum VoiceRouteTuning {
    /// How long the summary stays in the status line when it is news.
    static let newsSeconds = 6.0
    /// How long the pointer rests on the orb before the provider line shows.
    static let hoverDelaySeconds = 0.6
}

/// Geometry for the local/cloud ring. The orb itself is drawn by
/// CometOrbRenderer, which is not touched: this is a separate, static overlay.
enum VoiceRouteRingGeometry {
    /// CometOrbRenderer draws the glass at this fraction of the slot's smaller
    /// side (`radius = extent * 0.255`).
    static let orbRadiusFraction = 0.255
    /// The renderer's own marks reach 1.14 of the glass radius (the needs-you
    /// ring is at 1.12), so this ring sits clear of them.
    static let ringRadiusFactor = 1.30
    static let gapDegrees = 16.0

    struct Arc: Equatable {
        let startDegrees: Double
        let endDegrees: Double
    }

    static func radius(in size: CGSize) -> Double {
        Double(min(size.width, size.height)) * orbRadiusFraction * ringRadiusFactor
    }

    static func lineWidth(radius: Double) -> Double { max(2, radius * 0.045) }

    /// One arc per part, clockwise from 12 o'clock: hearing, thinking, voice.
    /// Degrees are SwiftUI's: 0 at 3 o'clock, growing clockwise on screen.
    static func arcs(count: Int = 3) -> [Arc] {
        guard count > 0 else { return [] }
        let sweep = 360.0 / Double(count)
        return (0..<count).map { index in
            let start = -90.0 + Double(index) * sweep + gapDegrees / 2
            return Arc(startDegrees: start, endDegrees: start + sweep - gapDegrees)
        }
    }
}

/// How one part of the ring is drawn. Local and cloud differ in weight as
/// well as colour, and an unknown part is dashed, so the ring does not depend
/// on colour alone.
struct VoiceRouteArcStyle: Equatable {
    enum Weight: Equatable { case heavy, light }
    let weight: Weight
    let dashed: Bool

    static func style(for place: VoiceRoutes.Place) -> VoiceRouteArcStyle {
        switch place {
        case .local: return VoiceRouteArcStyle(weight: .heavy, dashed: false)
        case .cloud: return VoiceRouteArcStyle(weight: .light, dashed: false)
        case .unknown: return VoiceRouteArcStyle(weight: .light, dashed: true)
        }
    }

    func color(for place: VoiceRoutes.Place) -> Color {
        switch place {
        case .local: return AppTheme.green
        case .cloud: return AppTheme.textDim
        case .unknown: return AppTheme.textDim.opacity(0.55)
        }
    }
}

/// Three arcs around the orb: hearing, thinking and voice, clockwise from the
/// top. A heavy green arc runs on your own hardware, a thin grey one in the
/// cloud, a dashed one was not reported. It never takes the pointer: the orb
/// underneath is the microphone control.
struct VoiceRouteRing: View {
    let routes: VoiceRoutes

    /// What VoiceOver reads for the ring. The bot's own sentence when it sent
    /// one, otherwise the same facts in plain words.
    static func spokenValue(_ routes: VoiceRoutes) -> String {
        if let detail = routes.detail, !detail.isEmpty { return detail }
        let names = ["Hearing", "Thinking", "Voice"]
        return zip(names, routes.parts).map { name, part in
            "\(name): \(placeWords(part))"
        }.joined(separator: ", ")
    }

    static func placeWords(_ part: VoiceRoutes.Part) -> String {
        switch part.place {
        case .local: return part.onThisMac ? "on this Mac" : "on your own hardware"
        case .cloud: return "in the cloud"
        case .unknown: return "not reported"
        }
    }

    var body: some View {
        Canvas { context, size in
            let radius = VoiceRouteRingGeometry.radius(in: size)
            guard radius > 0 else { return }
            let center = CGPoint(x: size.width / 2, y: size.height / 2)
            let width = VoiceRouteRingGeometry.lineWidth(radius: radius)
            let arcs = VoiceRouteRingGeometry.arcs(count: routes.parts.count)
            for (arc, part) in zip(arcs, routes.parts) {
                let style = VoiceRouteArcStyle.style(for: part.place)
                var path = Path()
                path.addArc(center: center, radius: CGFloat(radius),
                            startAngle: .degrees(arc.startDegrees),
                            endAngle: .degrees(arc.endDegrees), clockwise: false)
                let line = CGFloat(style.weight == .heavy ? width : width * 0.5)
                let dash: [CGFloat] = style.dashed ? [line * 1.5, line * 2.5] : []
                context.stroke(path, with: .color(style.color(for: part.place)),
                               style: StrokeStyle(lineWidth: line, lineCap: .round, dash: dash))
            }
        }
        .allowsHitTesting(false)
        .accessibilityElement(children: .ignore)
        .accessibilityLabel("Where Mortimer runs")
        .accessibilityValue(Self.spokenValue(routes))
        .accessibilityIdentifier("orb.routes")
    }
}

/// The key to the ring, always shown under the model name while connected
/// (Larry, 2026-12-24: "the orb has a colored ring that I think indicates
/// something but I dont remenber what the colors are"). One line per place,
/// each starting with a piece of the ring in that place's colour and weight.
struct VoiceRouteLegend: View {
    struct Row: Equatable, Identifiable {
        let place: VoiceRoutes.Place
        let text: String
        var id: String { text }
    }

    let routes: VoiceRoutes

    static let help = """
        The ring around the orb shows where Mortimer runs. Clockwise from the top: hearing, thinking, voice.
        Thick green: on this Mac or your own hardware.
        Thin grey: in the cloud.
        Dashed: not reported.
        """

    /// Local first, in ring order within a place.
    static func rows(_ routes: VoiceRoutes) -> [Row] {
        let named = Array(zip(["hearing", "thinking", "voice"], routes.parts))
        var words: [(String, VoiceRoutes.Place)] = []
        for (_, part) in named where !words.contains(where: { $0.0 == heading(part) }) {
            words.append((heading(part), part.place))
        }
        let order: [VoiceRoutes.Place] = [.local, .cloud, .unknown]
        return words.sorted { order.firstIndex(of: $0.1)! < order.firstIndex(of: $1.1)! }.map { head, place in
            let names = named.filter { heading($0.1) == head }.map(\.0)
            return Row(place: place, text: "\(head): \(names.joined(separator: ", "))")
        }
    }

    private static func heading(_ part: VoiceRoutes.Part) -> String {
        switch part.place {
        case .local: return part.onThisMac ? "On this Mac" : "On your hardware"
        case .cloud: return "In the cloud"
        case .unknown: return "Not reported"
        }
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 2) {
            ForEach(Self.rows(routes)) { row in
                HStack(spacing: 6) {
                    swatch(row.place)
                    Text(row.text).font(.caption2).foregroundStyle(AppTheme.textDim).lineLimit(1)
                }
            }
        }
        .fixedSize()
        .help(Self.help)
        // The ring already reads the same facts to VoiceOver.
        .accessibilityHidden(true)
    }

    private func swatch(_ place: VoiceRoutes.Place) -> some View {
        let style = VoiceRouteArcStyle.style(for: place)
        return Canvas { context, size in
            var path = Path()
            path.move(to: CGPoint(x: 2, y: size.height / 2))
            path.addLine(to: CGPoint(x: size.width - 2, y: size.height / 2))
            let line: CGFloat = style.weight == .heavy ? 3 : 1.5
            context.stroke(path, with: .color(style.color(for: place)),
                           style: StrokeStyle(lineWidth: line, lineCap: .round, dash: style.dashed ? [2, 4] : []))
        }
        .frame(width: 18, height: 8)
    }
}
