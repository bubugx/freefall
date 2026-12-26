import AppKit
import ApplicationServices
import Foundation
import FreefallCore
import UpstreamClient
import OptimizedClient

struct PipelineValue: Equatable {
    var elements: [AXElementInfo] = []
    var snapshots: [ElementSnapshot?] = []
    var truncated = false
    var checks: [Bool] = []
}

enum Variant: String, CaseIterable {
    case upstream, optimized

    func query(_ app: NSRunningApplication, _ mapping: Mapping, limit: Int = 300, maxNodes: Int = 4000) -> [AXElementInfo] {
        switch self {
        case .upstream: return UpstreamClient.AXSearch.elements(of: app, mapping: mapping, limit: limit, maxNodes: maxNodes).1
        case .optimized: return OptimizedClient.AXSearch.elements(of: app, mapping: mapping, limit: limit, maxNodes: maxNodes).1
        }
    }

    func table(_ app: NSRunningApplication, _ mapping: Mapping, recheck: Bool = false) -> PipelineValue {
        func encode<Ref>(_ entries: [ElementEntry<Ref>], _ cut: Bool,
                         snapshot: (Ref) -> ElementSnapshot?) -> PipelineValue {
            let checks = recheck ? entries.prefix(20).map { snapshot($0.ref) == $0.snapshot } : []
            precondition(checks.allSatisfy { $0 }, "fresh recheck differs on a static fixture")
            return PipelineValue(elements: entries.map(\.info), snapshots: entries.map { $0.snapshot },
                                 truncated: cut, checks: checks)
        }
        switch self {
        case .upstream:
            let t = UpstreamClient.ElementReader.table(of: app, mapping: mapping)
            return encode(t.entries, t.truncated, snapshot: UpstreamClient.ElementReader.snapshot)
        case .optimized:
            let t = OptimizedClient.ElementReader.table(of: app, mapping: mapping)
            return encode(t.entries, t.truncated, snapshot: OptimizedClient.ElementReader.snapshot)
        }
    }

    func snapshots(_ nodes: [AXUIElement]) -> [ElementSnapshot?] {
        switch self {
        case .upstream: return nodes.map { UpstreamClient.ElementReader.snapshot(UpstreamClient.AXNode($0)) }
        case .optimized: return nodes.map { OptimizedClient.ElementReader.snapshot(OptimizedClient.AXNode($0)) }
        }
    }

    func reset() {
        switch self {
        case .upstream: UpstreamClient.AXProbe.singles = 0; UpstreamClient.AXProbe.batches = 0
        case .optimized: OptimizedClient.AXProbe.singles = 0; OptimizedClient.AXProbe.batches = 0
        }
    }
    var counts: [String: Int] {
        switch self {
        case .upstream: return ["single": UpstreamClient.AXProbe.singles, "batch": UpstreamClient.AXProbe.batches]
        case .optimized: return ["single": OptimizedClient.AXProbe.singles, "batch": OptimizedClient.AXProbe.batches]
        }
    }
}

@main enum PipelineBenchmark {
    static func fixture(_ count: Int) {
        let app = NSApplication.shared
        app.setActivationPolicy(.accessory)
        let cols = count > 100 ? 10 : 4
        let width = CGFloat(cols * 138 + 20)
        let window = NSWindow(contentRect: CGRect(x: 20, y: 20, width: width, height: 860),
                              styleMask: [.titled], backing: .buffered, defer: false)
        window.title = "Owned Freefall AX pipeline fixture"
        for i in 0..<count {
            let rect = NSRect(x: 10 + (i % cols) * 138, y: 10 + (i / cols) * 27, width: 132, height: 24)
            let view: NSView
            switch i % 3 {
            case 0:
                let field = NSTextField(frame: rect)
                field.stringValue = "Value \(i)"
                field.placeholderString = "Placeholder \(i)"
                view = field
            case 1:
                let button = NSButton(frame: rect)
                button.title = "Button \(i)"
                button.isEnabled = i % 7 != 0
                view = button
            default:
                let label = NSTextField(labelWithString: "Static \(i)")
                label.frame = rect
                view = label
            }
            view.setAccessibilityIdentifier("fixture-\(i)")
            view.setAccessibilityHelp("Help \(i)")
            window.contentView!.addSubview(view)
        }
        let secure = NSSecureTextField(frame: NSRect(x: 10, y: 800, width: 180, height: 24))
        secure.stringValue = "owned-fixture-secret"
        secure.setAccessibilityIdentifier("secure-fixture")
        window.contentView!.addSubview(secure)
        window.orderBack(nil)
        withExtendedLifetime(window) { app.run() }
    }

    static func median(_ values: [Double]) -> Double {
        let s = values.sorted()
        return (s[(s.count - 1) / 2] + s[s.count / 2]) / 2
    }

    static func main() throws {
        if CommandLine.arguments.contains("--fixture") { fixture(Int(CommandLine.arguments.last!)!); return }
        precondition(AXIsProcessTrusted(), "No Accessibility permission; no prompt requested")
        let output = URL(fileURLWithPath: CommandLine.arguments[1])
        let rounds = Int(CommandLine.arguments[2])!
        let countOnly = CommandLine.arguments.contains("--counts")
        var results: [[String: Any]] = []
        for count in [48, 240] {
            let child = Process()
            child.executableURL = URL(fileURLWithPath: CommandLine.arguments[0]).standardizedFileURL
            child.arguments = ["--fixture", String(count)]
            child.standardOutput = FileHandle.nullDevice
            child.standardError = FileHandle.nullDevice
            try child.run()
            defer { if child.isRunning { child.terminate(); child.waitUntilExit() } }
            let root = UpstreamClient.AXNode.application(pid: child.processIdentifier)
            var window: UpstreamClient.AXNode?
            var app: NSRunningApplication?
            for _ in 0..<100 {
                window = root.windows.first
                app = NSRunningApplication(processIdentifier: child.processIdentifier)
                if window != nil && app != nil { break }
                Thread.sleep(forTimeInterval: 0.05)
            }
            guard let app, let frame = window?.frame else { fatalError("Owned fixture failed to register") }
            let mapping = Mapping(shotW: Int(frame.width * 2), shotH: Int(frame.height * 2),
                                  display: DisplayGeometry(id: 0, x: frame.minX, y: frame.minY,
                                                           widthPt: frame.width, heightPt: frame.height, scale: 2))
            let found = UpstreamClient.AXSearch.elements(of: app, mapping: mapping).1
            precondition(found.count >= count && !found.contains { $0.id == "secure-fixture" || $0.value == "owned-fixture-secret" })
            let secureFields = found.filter { $0.role == "AXSecureTextField" }
            precondition(secureFields.count == 1 && secureFields[0].title == nil && secureFields[0].value == nil)
            let entries = UpstreamClient.ElementReader.table(of: app, mapping: mapping).entries
            let nodes = entries.prefix(20).map { $0.ref.element }
            let expectedSnapshots = Variant.upstream.snapshots(nodes)
            let stages: [(String, (Variant) -> PipelineValue)] = [
                ("query", { PipelineValue(elements: $0.query(app, mapping)) }),
                ("table", { $0.table(app, mapping) }),
                ("table+20-rechecks", { $0.table(app, mapping, recheck: true) }),
                ("20-rechecks", { v in
                    let snapshots = v.snapshots(nodes)
                    precondition(snapshots == expectedSnapshots)
                    return PipelineValue(snapshots: snapshots)
                }),
            ]
            for (stage, operation) in stages {
                let expected = operation(.upstream)
                var samples: [String: [Double]] = [:]
                var requestCounts: [String: [String: Int]] = [:]
                for v in Variant.allCases {
                    for _ in 0..<3 { precondition(operation(v) == expected) }
                    v.reset()
                    precondition(operation(v) == expected)
                    requestCounts[v.rawValue] = v.counts
                }
                for round in 0..<rounds {
                    for offset in Variant.allCases.indices {
                        let v = Variant.allCases[(round + offset) % Variant.allCases.count]
                        let start = DispatchTime.now().uptimeNanoseconds
                        let value = operation(v)
                        let ms = Double(DispatchTime.now().uptimeNanoseconds - start) / 1_000_000
                        precondition(value == expected, "Output changed: \(stage), \(v)")
                        samples[v.rawValue, default: []].append(ms)
                    }
                }
                let medians = samples.mapValues(median)
                let result: [String: Any] = ["fixtureControls": count, "listedElements": found.count,
                                            "stage": stage, "roundsPerVariant": rounds, "medianMs": medians,
                                            "samplesMs": samples, "requests": requestCounts, "outputMismatches": 0,
                                            "diagnosticCountsOnly": countOnly]
                results.append(result)
                print("\(count) controls \(stage): \(medians)")
            }
        }
        let report: [String: Any] = ["system": ProcessInfo.processInfo.operatingSystemVersionString,
                                     "scope": "Actual AX query, element table and fresh recheck paths; no input, model or network",
                                     "countsBuild": countOnly, "scenarios": results]
        try JSONSerialization.data(withJSONObject: report, options: [.prettyPrinted, .sortedKeys]).write(to: output)
    }
}
