import SwiftUI
import JarvisKit

/// Interface cleanup Phase 1 (docs/plans/MORTIMER_INTERFACE_CLEANUP_PLAN_2026-11-18.md).
/// The one line of status under the orb. It replaces OrbFieldView's stack of
/// name, state label, captions, notices and agent chips. Pure value plus a
/// small view, so tests need no JarvisClient.
struct OrbStatus: Equatable {
    enum Tone: Equatable { case quiet, attention }
    enum Action: Equatable { case connect, retry, reconnectAudio }

    let text: String
    let tone: Tone
    let action: Action?
    /// Raw failure reason, tooltip only (Interface cleanup Phase 2: the red
    /// banner that showed it is gone).
    var detail: String? = nil

    /// One line, highest priority first: not connected, the audio-output
    /// notice (it carries an action), needs-you, the speaker-gate notice, the
    /// audio-input notice, connecting, the route line, then the plain voice
    /// state.
    ///
    /// `routeLine` is where Mortimer runs ("Voice on this Mac · hearing and
    /// thinking in the cloud"). The caller passes it only while it is news
    /// (on connect, on a change) or while the pointer rests on the orb, so the
    /// line still shows one thing. It never replaces "Muted". `routeDetail`
    /// is the long form; it is the tooltip of the route line and of the plain
    /// voice state.
    static func derive(connection: JarvisClient.ConnectionState,
                       presentation: VoicePresentationState,
                       needsYou: Bool,
                       audioOutputNotice: String?,
                       speakerGateNotice: String?,
                       audioInputNotice: String?,
                       routeLine: String? = nil,
                       routeDetail: String? = nil) -> OrbStatus {
        switch connection {
        case .offline:
            return OrbStatus(text: "Not connected", tone: .quiet, action: .connect)
        case .failed(let why):
            let reason = why.trimmingCharacters(in: .whitespacesAndNewlines)
            return OrbStatus(text: "Couldn't connect", tone: .attention, action: .retry,
                             detail: reason.isEmpty ? nil : reason)
        case .connecting, .connected:
            break
        }
        if let notice = audioOutputNotice {
            return OrbStatus(text: notice, tone: .attention, action: .reconnectAudio)
        }
        if needsYou {
            return OrbStatus(text: "Needs your approval", tone: .attention, action: nil)
        }
        if let notice = speakerGateNotice {
            return OrbStatus(text: notice, tone: .attention, action: nil)
        }
        if let notice = audioInputNotice {
            return OrbStatus(text: notice, tone: .quiet, action: nil)
        }
        if connection == .connecting {
            return OrbStatus(text: "Connecting", tone: .quiet, action: nil)
        }
        if let line = routeLine, !line.isEmpty, presentation.activity != .muted {
            return OrbStatus(text: line, tone: .quiet, action: nil, detail: routeDetail)
        }
        if let overlap = presentation.overlapLabel {
            return OrbStatus(text: "\(presentation.label) · \(overlap)", tone: .quiet, action: nil,
                             detail: routeDetail)
        }
        return OrbStatus(text: presentation.label, tone: .quiet, action: nil, detail: routeDetail)
    }
}

struct OrbStatusLine: View {
    let status: OrbStatus
    var onConnect: () -> Void = {}
    var onReconnectAudio: () -> Void = {}
    var onDismissNotice: () -> Void = {}

    var body: some View {
        VStack(spacing: 8) {
            Text(status.text)
                .font(.callout)
                .foregroundStyle(status.tone == .attention ? AppTheme.attn : AppTheme.textDim)
                .multilineTextAlignment(.center)
                .lineLimit(3)
                .fixedSize(horizontal: false, vertical: true)
                .accessibilityLabel(status.text)
                .accessibilityIdentifier("orb.status")
                .help(status.detail ?? "")
            if status.action == .connect {
                Button("Connect", action: onConnect)
                    .accessibilityLabel("Connect to Mortimer")
                    .accessibilityIdentifier("orb.connect")
            } else if status.action == .retry {
                Button("Retry", action: onConnect)
                    .accessibilityLabel("Retry connecting")
                    .accessibilityIdentifier("orb.retry")
            } else if status.action == .reconnectAudio {
                HStack(spacing: 8) {
                    Button("Reconnect", action: onReconnectAudio)
                    Button("Dismiss", action: onDismissNotice)
                }
            }
        }
        .padding(.horizontal, 12)
        .padding(.vertical, 8)
        .frame(maxWidth: .infinity)
    }
}
