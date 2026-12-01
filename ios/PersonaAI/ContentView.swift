import SwiftUI
import UIKit

struct ContentView: View {
    @EnvironmentObject private var model: PersonaModel
    @State private var showingScanner = false
    @State private var showingSessions = false
    @FocusState private var composerFocused: Bool

    var body: some View {
        ZStack {
            Color(uiColor: .systemGroupedBackground).ignoresSafeArea()
            if model.isPaired && model.isLocked {
                lockedView
            } else if model.isPaired {
                chatView
            } else {
                pairingView
            }
        }
        .tint(Color(red: 0.32, green: 0.74, blue: 0.70))
        .onTapGesture { model.noteActivity() }
        .onChange(of: model.draft) { _, _ in model.noteActivity() }
        .onChange(of: model.allowCloud) { _, enabled in
            if !enabled { model.allowSensitiveCloud = false }
        }
        .task {
            while !Task.isCancelled {
                try? await Task.sleep(for: .seconds(1))
                model.checkIdleLock()
            }
        }
        .sheet(isPresented: $showingScanner) {
            NavigationStack {
                QRScanner(onCode: { value in
                    showingScanner = false
                    model.pairFromQR(value)
                }, onError: { model.status = $0 })
                .ignoresSafeArea()
                .navigationTitle("Scan desktop QR")
                .navigationBarTitleDisplayMode(.inline)
                .toolbar { ToolbarItem(placement: .topBarTrailing) { Button("Done") { showingScanner = false } } }
            }
        }
        .sheet(isPresented: $showingSessions) { sessionsSheet }
        .task { if model.isPaired && !model.isLocked { await model.refreshSessions() } }
    }

    private var pairingView: some View {
        ScrollView {
            VStack(spacing: 22) {
                Spacer(minLength: 24)
                Image(systemName: "sparkles.rectangle.stack.fill")
                    .font(.system(size: 48, weight: .medium))
                    .foregroundStyle(.teal)
                    .padding(24)
                    .background(.teal.opacity(0.12), in: RoundedRectangle(cornerRadius: 24))
                VStack(spacing: 8) {
                    Text("Connect to Persona").font(.largeTitle.bold())
                    Text("Pair this iPhone with your private Independent AI server. The desktop must approve the request.")
                        .font(.body).foregroundStyle(.secondary).multilineTextAlignment(.center)
                }
                Button { showingScanner = true } label: {
                    Label("Scan pairing QR", systemImage: "qrcode.viewfinder")
                        .font(.headline).frame(maxWidth: .infinity).padding()
                }
                .buttonStyle(.borderedProminent)

                VStack(alignment: .leading, spacing: 12) {
                    Text("Or enter details manually").font(.headline)
                    TextField("https://your-server-address:8000", text: $model.serverAddress)
                        .textInputAutocapitalization(.never).keyboardType(.URL).autocorrectionDisabled()
                        .textFieldStyle(.roundedBorder)
                    TextField("One-time pairing code", text: $model.pairingCode)
                        .textInputAutocapitalization(.characters).autocorrectionDisabled()
                        .textFieldStyle(.roundedBorder)
                    TextField("Device name", text: $model.deviceName)
                        .textFieldStyle(.roundedBorder)
                    Button { Task { await model.beginPairing() } } label: {
                        HStack { if model.isWorking { ProgressView().tint(.white) }; Text("Request approval") }
                            .frame(maxWidth: .infinity).padding(.vertical, 4)
                    }
                    .buttonStyle(.borderedProminent).disabled(model.isWorking)
                }
                .padding(18)
                .background(.background, in: RoundedRectangle(cornerRadius: 20))

                Label("HTTPS only · approval required · local-first", systemImage: "lock.shield")
                    .font(.footnote).foregroundStyle(.secondary)
                statusText
                Spacer(minLength: 24)
            }
            .padding(22)
            .frame(maxWidth: 520)
            .frame(maxWidth: .infinity)
        }
    }

    private var chatView: some View {
        VStack(spacing: 0) {
            header
            if !model.routeSummary.isEmpty {
                Text(model.routeSummary).font(.caption).foregroundStyle(.secondary)
                    .frame(maxWidth: .infinity, alignment: .leading).padding(.horizontal, 16).padding(.bottom, 8)
            }
            ScrollViewReader { proxy in
                ScrollView {
                    LazyVStack(spacing: 14) {
                        if model.messages.isEmpty {
                            ContentUnavailableView("Start a conversation", systemImage: "bubble.left.and.bubble.right",
                                                   description: Text("Messages stay on your private server unless you approve cloud use."))
                                .padding(.top, 56)
                        }
                        ForEach(model.messages, id: \.identity) { message in messageBubble(message).id(message.identity) }
                        if model.isWorking { HStack { ProgressView(); Text("Persona is thinking…").foregroundStyle(.secondary); Spacer() }.padding() }
                    }
                    .padding(.horizontal, 14).padding(.vertical, 10)
                }
                .onChange(of: model.messages.count) { _, _ in
                    if let last = model.messages.last { withAnimation { proxy.scrollTo(last.identity, anchor: .bottom) } }
                }
            }
            if !model.status.isEmpty { statusText.padding(.horizontal, 16).padding(.bottom, 6) }
            composer
        }
    }

    private var header: some View {
        HStack(spacing: 12) {
            Image(systemName: "sparkles").font(.title2).foregroundStyle(.teal)
            VStack(alignment: .leading, spacing: 2) {
                Text(model.assistantName).font(.headline)
                Text("Private companion").font(.caption).foregroundStyle(.secondary)
            }
            Spacer()
            Button { showingSessions = true } label: { Image(systemName: "list.bullet.rectangle").font(.title3) }
                .accessibilityLabel("Conversations")
            Button { Task { await model.createSession() } } label: { Image(systemName: "square.and.pencil").font(.title3) }
                .accessibilityLabel("New conversation")
            Menu {
                Button("Refresh conversations", systemImage: "arrow.clockwise") { Task { await model.refreshSessions() } }
                Button("Lock now", systemImage: "lock.fill") { model.lockNow() }
                Button("Forget this iPhone", systemImage: "iphone.slash", role: .destructive) { model.forgetThisIPhone() }
            } label: { Image(systemName: "ellipsis.circle").font(.title3) }
        }
        .padding(.horizontal, 16).padding(.vertical, 12)
        .background(.background)
    }

    private func messageBubble(_ message: SessionMessage) -> some View {
        HStack {
            if message.role == "user" { Spacer(minLength: 42) }
            VStack(alignment: .leading, spacing: 6) {
                Text(message.role == "user" ? "You" : model.assistantName)
                    .font(.caption.weight(.semibold)).foregroundStyle(message.role == "user" ? .white.opacity(0.75) : .secondary)
                Text(message.content).textSelection(.enabled)
            }
            .padding(13)
            .foregroundStyle(message.role == "user" ? .white : .primary)
            .background(message.role == "user" ? Color.teal : Color(uiColor: .secondarySystemGroupedBackground),
                        in: RoundedRectangle(cornerRadius: 18))
            if message.role != "user" { Spacer(minLength: 42) }
        }
    }

    private var composer: some View {
        VStack(spacing: 8) {
            HStack(spacing: 14) {
                Toggle(isOn: $model.allowCloud) { Label("Allow cloud for this message", systemImage: "cloud") }
                    .font(.caption).toggleStyle(.switch).fixedSize(horizontal: false, vertical: true)
                if model.allowCloud {
                    Toggle(isOn: $model.allowSensitiveCloud) { Text("Sensitive content") }
                        .font(.caption2).toggleStyle(.switch).fixedSize()
                }
            }
            HStack(alignment: .bottom, spacing: 10) {
                TextField("Message Persona…", text: $model.draft, axis: .vertical)
                    .lineLimit(1...5).focused($composerFocused).padding(12)
                    .background(Color(uiColor: .tertiarySystemGroupedBackground), in: RoundedRectangle(cornerRadius: 18))
                Button { composerFocused = false; Task { await model.sendMessage() } } label: {
                    Image(systemName: "arrow.up.circle.fill").font(.system(size: 34))
                }
                .disabled(model.draft.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty || model.isWorking)
                .accessibilityLabel("Send message")
            }
            Text("Cloud use is off unless you turn it on for a message. Sensitive content needs separate approval.")
                .font(.caption2).foregroundStyle(.secondary).frame(maxWidth: .infinity, alignment: .leading)
        }
        .padding(12).background(.background)
    }

    private var sessionsSheet: some View {
        NavigationStack {
            List {
                ForEach(model.sessions) { item in
                    Button {
                        Task { await model.openSession(item.id) }
                        showingSessions = false
                    } label: {
                        HStack {
                            Text(item.title).foregroundStyle(.primary)
                            Spacer()
                            if item.id == model.selectedSessionID { Image(systemName: "checkmark").foregroundStyle(.teal) }
                        }
                    }
                }
                if model.sessions.isEmpty { ContentUnavailableView("No conversations", systemImage: "text.bubble") }
            }
            .navigationTitle("Conversations")
            .toolbar { ToolbarItem(placement: .topBarTrailing) { Button("Done") { showingSessions = false } } }
        }
    }

    private var lockedView: some View {
        VStack(spacing: 18) {
            Image(systemName: "faceid").font(.system(size: 64)).foregroundStyle(.teal)
            Text("Persona is locked").font(.title2.bold())
            Text("Unlock with Face ID to continue your private session.").multilineTextAlignment(.center).foregroundStyle(.secondary)
            Button { Task { await model.unlock() } } label: {
                HStack { if model.isWorking { ProgressView() }; Text("Unlock with Face ID") }
                    .frame(maxWidth: .infinity).padding()
            }.buttonStyle(.borderedProminent).disabled(model.isWorking)
            Button("Forget this iPhone", role: .destructive) { model.forgetThisIPhone() }
            statusText
        }
        .padding(28).frame(maxWidth: 420)
        .background(Color(uiColor: .systemGroupedBackground).ignoresSafeArea())
    }

    private var statusText: some View {
        Text(model.status).font(.footnote).foregroundStyle(.secondary).multilineTextAlignment(.center)
            .frame(maxWidth: .infinity)
    }
}
