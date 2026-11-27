import SwiftUI

struct ContentView: View {
    @State private var isConnected = true
    @State private var statusMessage = "Paired with MAX Workstation"
    @State private var voicePrompt = ""
    @State private var batteryLevel = 94

    var body: some View {
        ZStack {
            Color(red: 0.04, green: 0.05, blue: 0.08)
                .ignoresSafeArea()

            VStack(spacing: 24) {
                // Header HUD Bar
                HStack {
                    VStack(alignment: .leading, spacing: 4) {
                        Text("MAX COMPANION")
                            .font(.system(size: 22, weight: .bold, design: .monospaced))
                            .foregroundColor(Color(red: 0.0, green: 0.94, blue: 1.0))

                        Text("iPadOS 17.5 • Encrypted Local Sync")
                            .font(.caption)
                            .foregroundColor(.gray)
                    }

                    Spacer()

                    HStack(spacing: 8) {
                        Circle()
                            .fill(isConnected ? Color.green : Color.red)
                            .frame(width: 10, height: 10)
                        Text(isConnected ? "ONLINE" : "OFFLINE")
                            .font(.caption)
                            .bold()
                            .foregroundColor(.white)
                    }
                    .padding(.horizontal, 12)
                    .padding(.vertical, 6)
                    .background(Color(red: 0.1, green: 0.15, blue: 0.22))
                    .cornerRadius(12)
                }
                .padding()

                Spacer()

                // Animated Holographic Core
                ZStack {
                    Circle()
                        .stroke(Color(red: 0.0, green: 0.4, blue: 1.0).opacity(0.3), lineWidth: 2)
                        .frame(width: 220, height: 220)

                    Circle()
                        .stroke(Color(red: 0.0, green: 0.94, blue: 1.0), lineWidth: 4)
                        .frame(width: 180, height: 180)

                    VStack(spacing: 8) {
                        Image(systemName: "mic.fill")
                            .font(.system(size: 44))
                            .foregroundColor(Color(red: 0.0, green: 0.94, blue: 1.0))

                        Text("LISTENING")
                            .font(.caption)
                            .bold()
                            .foregroundColor(.gray)
                    }
                }

                Spacer()

                // Shortcuts & File Sync Matrix
                VStack(alignment: .leading, spacing: 12) {
                    Text("PLATFORM AUTOMATION CONTROLS")
                        .font(.caption)
                        .bold()
                        .foregroundColor(.gray)

                    HStack(spacing: 16) {
                        AutomationCard(title: "Shortcuts Runner", subtitle: "Execute Apple Shortcuts", icon: "bolt.fill")
                        AutomationCard(title: "File Transfer", subtitle: "Receive Java Project", icon: "doc.fill")
                        AutomationCard(title: "Clipboard Sync", subtitle: "Cross-Device Copy", icon: "doc.on.clipboard.fill")
                    }
                }
                .padding()
            }
        }
    }
}

struct AutomationCard: View {
    let title: String
    let subtitle: String
    let icon: String

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            Image(systemName: icon)
                .foregroundColor(Color(red: 0.0, green: 0.94, blue: 1.0))
            Text(title)
                .font(.subheadline)
                .bold()
                .foregroundColor(.white)
            Text(subtitle)
                .font(.caption2)
                .foregroundColor(.gray)
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .padding()
        .background(Color(red: 0.08, green: 0.11, blue: 0.16))
        .cornerRadius(12)
        .overlay(
            RoundedRectangle(cornerRadius: 12)
                .stroke(Color(red: 0.16, green: 0.22, blue: 0.31), lineWidth: 1)
        )
    }
}
