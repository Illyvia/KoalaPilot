import CoreLocation
import CoreMotion
import Network
import SwiftUI
import UIKit

@main
struct KoalaMotionApp: App {
  var body: some Scene {
    WindowGroup { MotionView() }
  }
}

enum MotionTransport: String {
  case network
  case usb
}

struct ReceiverEndpoint: Equatable {
  enum Destination: Equatable {
    case udp(IPv4Address, NWEndpoint.Port)
    case usb
  }

  let destination: Destination
  let pairingKey: String

  init?(transport: MotionTransport, host: String, port: String, pairingKey: String) {
    let key = pairingKey.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
    guard MotionPacket(hexKey: key) != nil else { return nil }
    self.pairingKey = key
    switch transport {
    case .usb:
      destination = .usb
    case .network:
      let host = host.trimmingCharacters(in: .whitespacesAndNewlines)
      let port = port.trimmingCharacters(in: .whitespacesAndNewlines)
      guard let address = IPv4Address(host), let number = UInt16(port), number > 0,
            let endpointPort = NWEndpoint.Port(rawValue: number) else { return nil }
      destination = .udp(address, endpointPort)
    }
  }
}

@MainActor
struct MotionView: View {
  @AppStorage("receiverHost") private var host = ""
  @AppStorage("receiverPort") private var port = "8765"
  @AppStorage("streamPaused") private var paused = false
  @AppStorage("motionTransport") private var transport = MotionTransport.network
  @Environment(\.scenePhase) private var scenePhase
  @State private var foreground = false
  @State private var editingReceiver = false
  @State private var pairingKey = MotionPairingKey.load()
  @StateObject private var stream = MotionStream()

  private var receiver: ReceiverEndpoint? {
    ReceiverEndpoint(transport: transport, host: host, port: port, pairingKey: pairingKey)
  }

  private var activeReceiver: ReceiverEndpoint? { foreground && !paused ? receiver : nil }

  var body: some View {
    NavigationStack {
      if receiver == nil {
        ReceiverSettings(transport: transport, host: host, port: port, pairingKey: pairingKey, save: saveReceiver)
      } else {
        Form {
          Section("Stream") {
            Text(paused ? "Paused" : stream.state.status.rawValue)
              .font(.headline)
            LabeledContent("Accelerometer", value: rateLabel(stream.state.accelerometerRate))
            LabeledContent("Gyroscope", value: rateLabel(stream.state.gyroscopeRate))
            LabeledContent("GPS", value: stream.locationStatus)
            if !paused {
              LabeledContent("Receiver", value: stream.state.receiverResponding ? "Responding" : "Waiting for reply")
            }
            Button(paused ? "Resume" : "Pause") { paused.toggle() }
          }
          Section("Ubuntu receiver") {
            Button {
              editingReceiver = true
            } label: {
              LabeledContent("Edit receiver", value: transport == .usb ? "USB Cable" : "\(host):\(port)")
            }
            NavigationLink("Details") {
              Form {
                LabeledContent("Accelerometer samples", value: "\(stream.state.accelerometerCount)")
                LabeledContent("Gyroscope samples", value: "\(stream.state.gyroscopeCount)")
                LabeledContent("Local send drops", value: "\(stream.state.droppedCount)")
                LabeledContent("Stale sensor samples", value: "\(stream.state.staleCount)")
                if let error = stream.state.lastError {
                  Text(error)
                }
                Text("Check the Ubuntu receiver to confirm packets arrived.")
                  .foregroundStyle(.secondary)
              }
              .navigationTitle("Stream details")
            }
          }
          AppVersionSection()
        }
        .navigationTitle("Koala Motion")
      }
    }
    .sheet(isPresented: $editingReceiver) {
      NavigationStack {
        ReceiverSettings(transport: transport, host: host, port: port, pairingKey: pairingKey,
                         save: saveReceiver, cancel: { editingReceiver = false })
      }
    }
    .onChange(of: scenePhase, initial: true) { _, phase in
      // Keep the connection alive through temporary system prompts.
      if phase == .active { foreground = true }
      if phase == .background { foreground = false }
    }
    .onChange(of: activeReceiver, initial: true) { _, endpoint in
      stream.setReceiver(endpoint)
    }
  }

  private func saveReceiver(_ endpoint: ReceiverEndpoint) -> Bool {
    guard MotionPairingKey.save(endpoint.pairingKey) else { return false }
    pairingKey = endpoint.pairingKey
    switch endpoint.destination {
    case .udp(let address, let endpointPort):
      host = "\(address)"
      port = "\(endpointPort.rawValue)"
      transport = .network
    case .usb:
      transport = .usb
    }
    editingReceiver = false
    return true
  }

  private func rateLabel(_ rate: Double) -> String {
    paused || stream.state.status != .sending ? "—" : rate.formatted(.number.precision(.fractionLength(1))) + " Hz"
  }
}

private struct ReceiverSettings: View {
  @State private var transport: MotionTransport
  @State private var host: String
  @State private var port: String
  @State private var pairingKey: String
  @State private var saveFailed = false
  let save: (ReceiverEndpoint) -> Bool
  let cancel: (() -> Void)?

  init(transport: MotionTransport, host: String, port: String, pairingKey: String,
       save: @escaping (ReceiverEndpoint) -> Bool, cancel: (() -> Void)? = nil) {
    _transport = State(initialValue: transport)
    _host = State(initialValue: host)
    _port = State(initialValue: port)
    _pairingKey = State(initialValue: pairingKey)
    self.save = save
    self.cancel = cancel
  }

  var body: some View {
    let endpoint = ReceiverEndpoint(transport: transport, host: host, port: port, pairingKey: pairingKey)
    Form {
      Section("Ubuntu receiver") {
        Picker("Connection", selection: $transport) {
          Text("Network (UDP)").tag(MotionTransport.network)
          Text("USB Cable").tag(MotionTransport.usb)
        }
        if transport == .network {
          TextField("IPv4 address", text: $host)
            .keyboardType(.numbersAndPunctuation)
            .textInputAutocapitalization(.never)
            .autocorrectionDisabled()
          TextField("UDP port", text: $port)
            .keyboardType(.numberPad)
        } else {
          Text("Connect the cable and start the Ubuntu receiver. Personal Hotspot can stay off.")
            .foregroundStyle(.secondary)
        }
        SecureField("Pairing key", text: $pairingKey)
          .textInputAutocapitalization(.never)
          .autocorrectionDisabled()
      }
      Button("Save") {
        if let endpoint { saveFailed = !save(endpoint) }
      }
      .disabled(endpoint == nil)
      AppVersionSection()
    }
    .navigationTitle("Set up receiver")
    .alert("Could not save the pairing key", isPresented: $saveFailed) {
      Button("OK", role: .cancel) {}
    }
    .toolbar {
      if let cancel {
        ToolbarItem(placement: .cancellationAction) { Button("Cancel", action: cancel) }
      }
    }
  }
}

private struct AppVersionSection: View {
  private static let version: String = {
    let bundle = Bundle.main
    guard let version = bundle.object(forInfoDictionaryKey: "CFBundleShortVersionString") as? String else {
      return "Unknown"
    }
    guard let build = bundle.object(forInfoDictionaryKey: "CFBundleVersion") as? String else { return version }
    return "\(version) (\(build))"
  }()

  var body: some View {
    Section {
      LabeledContent("App version", value: Self.version)
    }
  }
}

private struct MotionStreamState: Sendable {
  enum Status: String, Sendable {
    case waiting = "Waiting for network"
    case waitingUSB = "Waiting for USB receiver"
    case sending = "Sending"
    case unavailable = "Sensors unavailable"
  }

  var status: Status = .waiting
  var accelerometerCount: UInt64 = 0
  var gyroscopeCount: UInt64 = 0
  var accelerometerRate = 0.0
  var gyroscopeRate = 0.0
  var droppedCount: UInt64 = 0
  var staleCount: UInt64 = 0
  var receiverResponding = false
  var lastError: String?
  var keepScreenAwake = false
}

@MainActor
private final class MotionStream: NSObject, ObservableObject, CLLocationManagerDelegate {
  @Published private(set) var state = MotionStreamState()
  @Published private(set) var locationStatus = "Paused"
  private let worker = MotionStreamWorker()
  private let location = CLLocationManager()
  private var requestID: UUID?
  private var locationActive = false
  private var requestedPermission = false
  private var lastFixTime: TimeInterval?

  override init() {
    super.init()
    location.delegate = self
    location.activityType = .automotiveNavigation
    location.desiredAccuracy = kCLLocationAccuracyBest
    location.distanceFilter = kCLDistanceFilterNone
    location.pausesLocationUpdatesAutomatically = false
  }

  func setReceiver(_ endpoint: ReceiverEndpoint?) {
    let id = UUID()
    requestID = id
    worker.setReceiver(endpoint) { [weak self] state in
      DispatchQueue.main.async {
        guard let self, self.requestID == id else { return }
        self.state = state
        self.refreshLocationStatus()
        UIApplication.shared.isIdleTimerDisabled = state.keepScreenAwake
      }
    }
    locationActive = endpoint != nil
    configureLocation()
  }

  private func configureLocation() {
    let authorization = location.authorizationStatus
    if authorization != .notDetermined { requestedPermission = false }
    if locationActive {
      switch authorization {
      case .notDetermined:
        if !requestedPermission {
          requestedPermission = true
          location.requestWhenInUseAuthorization()
        }
      case .authorizedWhenInUse, .authorizedAlways:
        location.startUpdatingLocation()
      default:
        location.stopUpdatingLocation()
        lastFixTime = nil
        worker.clearLocation()
      }
    } else {
      location.stopUpdatingLocation()
      lastFixTime = nil
    }
    refreshLocationStatus()
  }

  private func refreshLocationStatus() {
    let status: String
    if !locationActive {
      status = "Paused"
    } else {
      switch location.authorizationStatus {
      case .notDetermined:
        status = "Permission required"
      case .authorizedWhenInUse, .authorizedAlways:
        let fresh = lastFixTime.map { MotionStreamWorker.phoneTime() - $0 < PhoneLocationFix.maxAge } ?? false
        if !fresh {
          status = "Waiting for fix"
        } else {
          status = location.accuracyAuthorization == .reducedAccuracy ? "Approximate fix" : "Fix available"
        }
      default:
        status = "Permission off"
      }
    }
    if locationStatus != status { locationStatus = status }
  }

  nonisolated func locationManagerDidChangeAuthorization(_ manager: CLLocationManager) {
    MainActor.assumeIsolated { configureLocation() }
  }

  nonisolated func locationManager(_ manager: CLLocationManager, didUpdateLocations locations: [CLLocation]) {
    MainActor.assumeIsolated {
      guard locationActive, let fix = locations.last,
            CLLocationCoordinate2DIsValid(fix.coordinate),
            fix.horizontalAccuracy.isFinite, fix.horizontalAccuracy > 0 else { return }
      let age = -fix.timestamp.timeIntervalSinceNow
      guard age.isFinite, (0..<PhoneLocationFix.maxAge).contains(age) else { return }
      let timestamp = MotionStreamWorker.phoneTime() - age
      guard timestamp > (lastFixTime ?? 0) else { return }
      lastFixTime = timestamp
      let speed = fix.speed.isFinite && fix.speed >= 0 ? fix.speed : nil
      let course = fix.course.isFinite && (0..<360).contains(fix.course) ? fix.course : nil
      worker.enqueueLocation(PhoneLocationFix(
        timestamp: timestamp, unixTimestampMillis: Int64(fix.timestamp.timeIntervalSince1970 * 1_000),
        latitude: fix.coordinate.latitude, longitude: fix.coordinate.longitude,
        horizontalAccuracy: fix.horizontalAccuracy, speed: speed, bearingDeg: course,
        speedAccuracy: speed != nil && fix.speedAccuracy.isFinite && fix.speedAccuracy >= 0 ? fix.speedAccuracy : nil,
        bearingAccuracy: course != nil && fix.courseAccuracy.isFinite && fix.courseAccuracy >= 0 ? fix.courseAccuracy : nil
      ))
      refreshLocationStatus()
    }
  }

  nonisolated func locationManager(_ manager: CLLocationManager, didFailWithError error: Error) {
    MainActor.assumeIsolated {
      lastFixTime = nil
      worker.clearLocation()
      refreshLocationStatus()
    }
  }
}

// Core Motion callbacks, connection callbacks, and mutable stream state all
// use the same serial queue. The UI receives a snapshot twice per second.
private final class MotionStreamWorker: @unchecked Sendable {
  private let queue = DispatchQueue(label: "com.koalapilot.motion.stream", qos: .userInitiated)
  private lazy var captureQueue: OperationQueue = {
    let operations = OperationQueue()
    operations.maxConcurrentOperationCount = 1
    operations.qualityOfService = .userInitiated
    operations.underlyingQueue = queue
    return operations
  }()
  private let motion = CMMotionManager()
  private let encoder = JSONEncoder()
  private let decoder = JSONDecoder()
  private var state = MotionStreamState()
  private var onState: ((MotionStreamState) -> Void)?
  private var packets: MotionPacket?
  private var receiver: ReceiverEndpoint?
  private var connection: NWConnection?
  private var usbListener: NWListener?
  private var usbProbeBuffer = Data()
  private var waitingStatus: MotionStreamState.Status { receiver?.destination == .usb ? .waitingUSB : .waiting }
  private var connectionID: UUID?
  private var connectionReady = false
  private var connectionViable = true
  private var retryID: UUID?
  private var metricsTimer: DispatchSourceTimer?
  private var captureID: UUID?
  private var session = UUID()
  private var accelerometer = CaptureMetrics()
  private var gyroscope = CaptureMetrics()
  private var drops: UInt64 = 0
  private var stale: UInt64 = 0
  private var lastReceiverProbe: TimeInterval?
  private var pendingSends = 0
  private var acceptsLocation = false
  private var pendingLocation: PhoneLocationFix?
  private var locationInFlight = false

  func enqueueLocation(_ fix: PhoneLocationFix) {
    queue.async { [weak self] in
      guard let self, self.captureID != nil else { return }
      self.pendingLocation = fix
      self.sendPendingLocation()
    }
  }

  func clearLocation() {
    queue.async { [weak self] in self?.pendingLocation = nil }
  }

  func setReceiver(_ endpoint: ReceiverEndpoint?, onState: @escaping (MotionStreamState) -> Void) {
    queue.async { [weak self] in
      guard let self else { return }
      self.onState = onState
      self.applyReceiver(endpoint)
    }
  }

  private func applyReceiver(_ endpoint: ReceiverEndpoint?) {
    if endpoint == receiver {
      publishState()
      return
    }

    retryID = nil
    usbListener?.cancel()
    usbListener = nil
    closeConnection()
    receiver = endpoint
    packets = endpoint.flatMap { MotionPacket(hexKey: $0.pairingKey) }
    state = MotionStreamState(status: waitingStatus)
    defer { publishState() }
    guard let endpoint else { return }

    drops = 0
    stale = 0
    guard motion.isAccelerometerAvailable, motion.isGyroAvailable else {
      state.status = .unavailable
      state.lastError = "This iPhone needs both an accelerometer and a gyroscope."
      return
    }
    switch endpoint.destination {
    case .udp(let address, let port):
      startConnection(NWConnection(host: .ipv4(address), port: port, using: .udp))
    case .usb:
      startUSBListener()
    }
  }

  private func startUSBListener() {
    let tcp = NWProtocolTCP.Options()
    tcp.noDelay = true
    let parameters = NWParameters(tls: nil, tcp: tcp)
    parameters.requiredLocalEndpoint = .hostPort(host: "127.0.0.1", port: 8766)
    do {
      let listener = try NWListener(using: parameters)
      usbListener = listener
      listener.newConnectionHandler = { [weak self, weak listener] connection in
        guard let self, let listener, self.usbListener === listener, self.connection == nil else {
          connection.cancel()
          return
        }
        self.state.lastError = nil
        self.startConnection(connection)
        self.publishState()
      }
      listener.stateUpdateHandler = { [weak self, weak listener] state in
        guard let self, let listener, self.usbListener === listener, case .failed(let error) = state else { return }
        self.state.lastError = error.localizedDescription
        self.usbListener = nil
        self.closeConnection()
        self.publishState()
      }
      listener.start(queue: queue)
    } catch {
      state.lastError = error.localizedDescription
    }
  }

  private func startConnection(_ connection: NWConnection) {
    let id = UUID()
    connectionID = id
    self.connection = connection
    state.status = waitingStatus
    connection.stateUpdateHandler = { [weak self] state in
      guard let self, self.connectionID == id else { return }
      switch state {
      case .ready:
        self.connectionReady = true
        self.updateCapture()
      case .waiting(let error):
        self.connectionReady = false
        self.state.lastError = error.localizedDescription
        self.updateCapture()
      case .failed(let error):
        self.state.lastError = error.localizedDescription
        self.connectionLost()
      default:
        break
      }
    }
    connection.viabilityUpdateHandler = { [weak self] viable in
      guard let self, self.connectionID == id else { return }
      self.connectionViable = viable
      self.updateCapture()
    }
    connection.start(queue: queue)
    if receiver?.destination == .usb {
      receiveUSBProbe(on: connection, id: id)
    } else {
      receiveProbe(on: connection, id: id)
    }
  }

  private func connectionLost() {
    closeConnection()
    publishState()
    guard let endpoint = receiver, case .udp(let address, let port) = endpoint.destination else { return }
    let id = UUID()
    retryID = id
    queue.asyncAfter(deadline: .now() + 2) { [weak self] in
      guard let self, self.retryID == id else { return }
      self.retryID = nil
      self.startConnection(NWConnection(host: .ipv4(address), port: port, using: .udp))
    }
  }

  private func closeConnection() {
    connectionID = nil
    connectionReady = false
    connectionViable = true
    connection?.cancel()
    connection = nil
    pendingSends = 0
    locationInFlight = false
    usbProbeBuffer.removeAll()
    stopSensors()
    state.status = waitingStatus
  }

  private func updateCapture() {
    if connectionReady && connectionViable {
      startSensors()
    } else {
      stopSensors()
      state.status = waitingStatus
    }
    publishState()
  }

  private func startSensors() {
    guard captureID == nil else { return }
    let id = UUID()
    captureID = id
    session = UUID()
    accelerometer = CaptureMetrics()
    gyroscope = CaptureMetrics()
    refreshMetrics(showRates: false)
    motion.accelerometerUpdateInterval = 0.01
    motion.gyroUpdateInterval = 0.01
    motion.startAccelerometerUpdates(to: captureQueue) { [weak self] data, error in
      guard let self, self.captureID == id else { return }
      if let error {
        self.sensorFailed("Accelerometer", error)
      } else if let data {
        let acceleration = data.acceleration
        self.send(.accelerometer, timestamp: data.timestamp,
                  x: acceleration.x, y: acceleration.y, z: acceleration.z)
      }
    }
    motion.startGyroUpdates(to: captureQueue) { [weak self] data, error in
      guard let self, self.captureID == id else { return }
      if let error {
        self.sensorFailed("Gyroscope", error)
      } else if let data {
        let rotation = data.rotationRate
        self.send(.gyroscope, timestamp: data.timestamp,
                  x: rotation.x, y: rotation.y, z: rotation.z)
      }
    }
    let timer = DispatchSource.makeTimerSource(queue: queue)
    timer.schedule(deadline: .now() + .milliseconds(500), repeating: .milliseconds(500))
    timer.setEventHandler { [weak self] in
      guard let self, self.captureID == id else { return }
      self.refreshMetrics()
      self.publishState()
    }
    metricsTimer = timer
    timer.resume()
  }

  private func stopSensors() {
    guard captureID != nil else { return }
    captureID = nil
    motion.stopAccelerometerUpdates()
    motion.stopGyroUpdates()
    metricsTimer?.cancel()
    metricsTimer = nil
    lastReceiverProbe = nil
    acceptsLocation = false
    pendingLocation = nil
    refreshMetrics(showRates: false)
  }

  private func sensorFailed(_ name: String, _ error: Error) {
    closeConnection()
    state.status = .unavailable
    state.lastError = "\(name): \(error.localizedDescription)"
    publishState()
  }

  private func send(_ sensor: SensorKind, timestamp: TimeInterval, x: Double, y: Double, z: Double) {
    let age = Self.phoneTime() - timestamp
    guard age.isFinite, (-0.005...0.075).contains(age) else {
      stale += 1
      return
    }
    let sequence: UInt64
    switch sensor {
    case .accelerometer:
      sequence = accelerometer.record(timestamp: timestamp)
    case .gyroscope:
      sequence = gyroscope.record(timestamp: timestamp)
    }
    let sample = WireSample(session: session, sensor: sensor, sequence: sequence,
                            timestamp: timestamp, x: x, y: y, z: z)
    let maxPending = receiver?.destination == .usb ? 2 : 32
    guard pendingSends < maxPending, let connection, let id = connectionID, let packets,
          let data = try? packets.seal(sample, encoder: encoder) else {
      drops += 1
      return
    }
    pendingSends += 1
    connection.send(content: wireData(data), completion: .contentProcessed { [weak self] error in
      guard let self, self.connectionID == id else { return }
      self.pendingSends -= 1
      if let error {
        self.drops += 1
        self.state.lastError = error.localizedDescription
        if self.receiver?.destination == .usb { self.connectionLost() }
      } else if self.captureID != nil, self.state.status != .sending {
        self.state.status = .sending
        self.publishState()
      }
      self.sendPendingLocation()
    })
  }

  private func sendPendingLocation() {
    // Keep one latest fix and let motion writes drain before sending it.
    guard acceptsLocation, pendingSends == 0, !locationInFlight,
          let fix = pendingLocation, let packets, let connection, let id = connectionID else { return }
    pendingLocation = nil
    guard Self.phoneTime() - fix.timestamp < PhoneLocationFix.maxAge,
          let data = try? packets.seal(WireLocation(session: session, fix: fix), encoder: encoder) else { return }
    locationInFlight = true
    connection.send(content: wireData(data), completion: .contentProcessed { [weak self] error in
      guard let self, self.connectionID == id else { return }
      self.locationInFlight = false
      if let error {
        self.state.lastError = error.localizedDescription
        if self.receiver?.destination == .usb { self.connectionLost() }
      }
      self.sendPendingLocation()
    })
  }

  static func phoneTime() -> TimeInterval {
    Double(DispatchTime.now().uptimeNanoseconds) / 1e9
  }

  private func receiveProbe(on connection: NWConnection, id: UUID) {
    connection.receiveMessage { [weak self, weak connection] data, _, _, error in
      let received = Self.phoneTime()
      guard let self, let connection, self.connectionID == id else { return }
      if let data { self.replyToProbe(data, received: received, on: connection) }
      if let error {
        self.state.lastError = error.localizedDescription
        self.connectionLost()
      } else {
        self.receiveProbe(on: connection, id: id)
      }
    }
  }

  private func receiveUSBProbe(on connection: NWConnection, id: UUID) {
    connection.receive(minimumIncompleteLength: 1, maximumLength: 4096) { [weak self, weak connection] data, _, ended, error in
      let received = Self.phoneTime()
      guard let self, let connection, self.connectionID == id else { return }
      guard !ended, error == nil else {
        self.state.lastError = error?.localizedDescription
        self.connectionLost()
        return
      }
      if let data { self.usbProbeBuffer.append(data) }
      while self.usbProbeBuffer.count >= 2 {
        let size = self.usbProbeBuffer.prefix(2).reduce(0) { ($0 << 8) | Int($1) }
        guard (33...1400).contains(size) else {
          self.state.lastError = "Invalid USB packet length."
          self.connectionLost()
          return
        }
        guard self.usbProbeBuffer.count >= size + 2 else { break }
        let packet = Data(self.usbProbeBuffer.dropFirst(2).prefix(size))
        self.usbProbeBuffer.removeFirst(size + 2)
        self.replyToProbe(packet, received: received, on: connection)
      }
      self.receiveUSBProbe(on: connection, id: id)
    }
  }

  private func wireData(_ packet: Data) -> Data {
    if receiver?.destination != .usb { return packet }
    let count = packet.count
    return Data([UInt8(count >> 8), UInt8(count & 0xff)]) + packet
  }

  private func replyToProbe(_ data: Data, received: TimeInterval, on connection: NWConnection) {
    guard captureID != nil, let packets, let body = packets.open(data),
          let probe = try? decoder.decode(ClockProbe.self, from: body),
          probe.version == 2, probe.type == "clockProbe", probe.session == session else { return }
    let reply = ClockReply(session: session, challenge: probe.challenge,
                           phoneReceived: received, phoneSent: Self.phoneTime())
    guard let data = try? packets.seal(reply, encoder: encoder) else { return }
    connection.send(content: wireData(data), completion: .contentProcessed { _ in })
    lastReceiverProbe = received
    acceptsLocation = probe.acceptsLocation == true
    sendPendingLocation()
  }

  private func refreshMetrics(showRates: Bool = true) {
    state.accelerometerCount = accelerometer.count
    state.gyroscopeCount = gyroscope.count
    let accelerometerRate = accelerometer.takeRate()
    let gyroscopeRate = gyroscope.takeRate()
    state.accelerometerRate = showRates ? accelerometerRate : 0
    state.gyroscopeRate = showRates ? gyroscopeRate : 0
    state.droppedCount = drops
    state.staleCount = stale
    state.receiverResponding = lastReceiverProbe.map { Self.phoneTime() - $0 < 1.0 } ?? false
  }

  private func publishState() {
    state.keepScreenAwake = usbListener != nil || captureID != nil
    onState?(state)
  }
}
