import AppKit
import AVFoundation

let width = 720, height = 1280, fps: Int32 = 30
typealias Card = (String, String, String, String, String)
struct Match: Decodable {
    struct Team: Decodable {
        let name: String
        let baseline: Double
        let options: [Double]
    }
    let home: String
    let away: String
    let focus: String
    let swing: Double
    let teams: [Team]
}
let args = CommandLine.arguments
guard args.count == 3 else {
    fputs("Usage: render_matchday_short output.mp4 featured-match.json\n", stderr)
    exit(2)
}
let match = try JSONDecoder().decode(Match.self, from: Data(contentsOf: URL(fileURLWithPath: args[2])))
guard let team = match.teams.first(where: { $0.name == match.focus }), team.options.count == 3 else {
    throw CocoaError(.coderInvalidValue)
}
let display = NumberFormatter()
display.locale = Locale(identifier: "tr_TR")
display.minimumFractionDigits = 1
display.maximumFractionDigits = 1
let spell = NumberFormatter()
spell.locale = display.locale
spell.numberStyle = .spellOut
func rounded(_ fraction: Double) -> String { display.string(from: NSNumber(value: fraction * 100))! }
func spoken(_ fraction: Double) -> String {
    rounded(fraction).split(separator: ",").map {
        spell.string(from: NSNumber(value: Int($0)!))!
    }.joined(separator: " virgül ")
}
let home = match.home, away = match.away
let frames: [Card] = [
    ("MAÇ ÖNÜ DOSYASI", rounded(match.swing), "YÜZDE PUAN FARK", "Tek maç, üç ayrı sezon senaryosu", "\(home)! \(away)! Bu maç şampiyonluk yarışını nasıl değiştirir?"),
    ("1  /  EV SAHİBİ KAZANIRSA", "%" + rounded(team.options[0]), "ŞAMPİYONLUK İHTİMALİ", team.name, "Ev sahibi kazanırsa, \(team.name) için ibre yüzde \(spoken(team.options[0]))."),
    ("X  /  BERABERE BİTERSE", "%" + rounded(team.options[1]), "ŞAMPİYONLUK İHTİMALİ", team.name, "Peki beraberlik? Yüzde \(spoken(team.options[1]))."),
    ("2  /  DEPLASMAN KAZANIRSA", "%" + rounded(team.options[2]), "ŞAMPİYONLUK İHTİMALİ", team.name, "Ya deplasman kazanırsa? İbre yüzde \(spoken(team.options[2]))."),
    ("HAFTANIN MAÇI", "metric11", "SONUCU SEN SEÇ", "Üç senaryo · metric11.com", "Bunlar maç tahmini değil, şampiyonluk senaryosu. Metrik on bir nokta komda üç sonucu da dene!")
]

func color(_ red: CGFloat, _ green: CGFloat, _ blue: CGFloat) -> NSColor {
    NSColor(srgbRed: red, green: green, blue: blue, alpha: 1)
}

let lime = color(0.83, 0.98, 0.35), ink = color(0.05, 0.10, 0.09)
let paper = color(0.95, 0.97, 0.93), muted = color(0.63, 0.73, 0.69)
let aqua = color(0.35, 0.89, 0.89)

func barsValue(_ index: Int) -> Double {
    index == 0 ? match.swing : index < 4 ? team.options[index - 1] : 0
}

func draw(_ context: CGContext, index: Int, progress: CGFloat, seconds: CGFloat) {
    let (label, number, title, note, _) = frames[index]
    func box(_ x: CGFloat, _ y: CGFloat, _ w: CGFloat, _ h: CGFloat, _ fill: NSColor) {
        context.setFillColor(fill.cgColor)
        context.fill(CGRect(x: x, y: y, width: w, height: h))
    }
    NSGraphicsContext.saveGraphicsState()
    NSGraphicsContext.current = NSGraphicsContext(cgContext: context, flipped: false)
    func line(_ value: String, at y: CGFloat, size: CGFloat, weight: NSFont.Weight, fill: NSColor) {
        let attributes: [NSAttributedString.Key: Any] = [
            .font: NSFont.systemFont(ofSize: size, weight: weight), .foregroundColor: fill
        ]
        (value as NSString).draw(at: CGPoint(x: 55, y: y), withAttributes: attributes)
    }
    let accent = [lime, color(1, 0.79, 0.32), paper, color(0.99, 0.52, 0.67), lime][index]
    let intro = min(1, seconds / 0.30)
    let motion = pow(1 - intro, 3)
    box(0, 0, 720, 1280, ink)
    context.saveGState()
    context.rotate(by: -.pi / 8)
    for i in -1...5 {
        let x = CGFloat(i) * 205 - (seconds * 66).truncatingRemainder(dividingBy: 205)
        box(x, 170, 18, 1600, accent.withAlphaComponent(0.055))
    }
    context.restoreGState()
    context.setLineWidth(3)
    context.setStrokeColor(color(0.17, 0.27, 0.22).cgColor)
    context.stroke(CGRect(x: 52, y: 328, width: 616, height: 595))
    context.strokeEllipse(in: CGRect(x: 252, y: 520, width: 216, height: 216))
    box(54, 626, 612, 3, color(0.17, 0.27, 0.22))
    for i in 0..<7 {
        let x = 74 + CGFloat(i) * 88 + sin(seconds * 2.8 + CGFloat(i)) * 28
        let y: CGFloat = i.isMultiple(of: 2) ? 312 : 922
        context.setFillColor((i.isMultiple(of: 2) ? accent : aqua).withAlphaComponent(0.58).cgColor)
        context.fillEllipse(in: CGRect(x: x, y: y, width: 13, height: 13))
    }
    box(52, 447, 616, 382, ink.withAlphaComponent(0.94))
    box(55, 952, 552, 66, color(0.10, 0.20, 0.17))
    box(55, 952, 5, 66, accent)
    line("\(home)  /  \(away)", at: 967, size: 29, weight: .bold, fill: paper)
    box(55, 1112, 42, 5, accent)
    let series = "HAFTANIN MAÇI"
    line("METRIC11   /   \(series)", at: 1064, size: 28, weight: .bold, fill: paper)
    line(label, at: 850, size: 28, weight: .semibold, fill: muted)
    context.saveGState()
    context.translateBy(x: 580 * motion, y: 30 * motion)
    let counter = index == 4 ? number : (index == 0 ? "" : "%")
        + rounded(barsValue(index) * (1 - pow(1 - min(1, Double(seconds) / 0.58), 3)))
    line(counter, at: 632, size: number.count > 6 ? 112 : 155, weight: .black, fill: accent)
    context.restoreGState()
    line(title, at: 548, size: 40, weight: .bold, fill: paper)
    line(note, at: 459, size: 32, weight: .medium, fill: paper)
    let bars = [match.swing] + team.options + [0]
    if bars[index] > 0 {
        box(55, 403, 528, 10, muted.withAlphaComponent(0.3))
        box(55, 403, 528 * CGFloat(bars[index]) * (1 - pow(1 - min(1, seconds / 0.65), 3)), 10, accent)
    }
    // Moving pitch marker and its trail stay below the captions.
    let marker = 70 + 570 * min(1, seconds / 1.2)
    context.setFillColor(accent.cgColor)
    context.fillEllipse(in: CGRect(x: marker, y: 350, width: 11, height: 11))
    for i in 1...7 {
        box(marker - CGFloat(i * 5), 354, 4, 3, accent.withAlphaComponent(CGFloat(8 - i) / 13))
    }
    if seconds < 0.20 {
        box(0, 0, 720 * pow(1 - seconds / 0.20, 2), 1280, accent.withAlphaComponent(0.55))
    }
    line("SÜPER LİG 2026/27", at: 249, size: 24, weight: .semibold, fill: muted)
    for i in frames.indices {
        box(55 + CGFloat(i) * 103, 220, 89, 4, i < index ? lime : muted.withAlphaComponent(0.35))
        if i == index { box(55 + CGFloat(i) * 103, 220, 89 * progress, 4, accent) }
    }
    NSGraphicsContext.restoreGraphicsState()
}

func timestamp(_ seconds: Double) -> String {
    let ms = Int((seconds * 1000).rounded())
    return String(format: "%02d:%02d:%02d,%03d", ms / 3600000, ms / 60000 % 60, ms / 1000 % 60, ms % 1000)
}

func makeEffect(url: URL, kickoff: Bool = false) throws {
    let format = AVAudioFormat(standardFormatWithSampleRate: 44100, channels: 1)!
    let buffer = AVAudioPCMBuffer(pcmFormat: format, frameCapacity: 13230)!
    buffer.frameLength = buffer.frameCapacity
    var seed: UInt32 = 47
    for i in 0..<Int(buffer.frameLength) {
        seed = 1664525 &* seed &+ 1013904223
        let t = Double(i) / 44100
        let noise = Double(seed) / Double(UInt32.max) * 2 - 1
        let envelope = sin(.pi * min(t / 0.3, 1)) * exp(-t * 7)
        let thump = 0.30 * sin(2 * .pi * (120 * t - 105 * t * t))
        let whistle = kickoff ? 0.18 * sin(2 * .pi * (2100 * t + 160 * t * t)) : 0
        buffer.floatChannelData![0][i] = Float((0.09 * noise + thump + whistle) * envelope)
    }
    let file = try AVAudioFile(forWriting: url, settings: format.settings)
    try file.write(from: buffer)
}

func run(_ executable: String, _ args: [String]) throws {
    let process = Process()
    process.executableURL = URL(fileURLWithPath: executable)
    process.arguments = args
    try process.run()
    process.waitUntilExit()
    guard process.terminationStatus == 0 else { throw CocoaError(.fileWriteUnknown) }
}

func render(to output: URL) async throws {
    let tmp = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
    try FileManager.default.createDirectory(at: tmp, withIntermediateDirectories: true)
    defer { try? FileManager.default.removeItem(at: tmp) }
    let bitmap = CGContext(data: nil, width: width, height: height, bitsPerComponent: 8, bytesPerRow: 0,
                           space: CGColorSpaceCreateDeviceRGB(), bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue)!
    draw(bitmap, index: 0, progress: 0.75, seconds: 1.2)
    let png = NSBitmapImageRep(cgImage: bitmap.makeImage()!).representation(using: .png, properties: [:])!
    try png.write(to: output.deletingPathExtension().appendingPathExtension("png"))

    var clips: [(AVURLAsset, CMTime, Int)] = []
    for (index, card) in frames.enumerated() {
        let url = tmp.appendingPathComponent("\(index).aiff")
        try run("/usr/bin/say", ["-v", "Yelda", "-r", String([191, 185, 195, 181, 189][index]), "-o", url.path, card.4])
        let asset = AVURLAsset(url: url)
        let duration = try await asset.load(.duration)
        clips.append((asset, duration, Int(ceil((duration.seconds + 0.55) * Double(fps)))))
    }
    let effectURL = tmp.appendingPathComponent("effect.caf")
    try makeEffect(url: effectURL)
    let effect = AVURLAsset(url: effectURL)
    let kickoffURL = tmp.appendingPathComponent("kickoff.caf")
    try makeEffect(url: kickoffURL, kickoff: true)
    let kickoff = AVURLAsset(url: kickoffURL)
    let silent = tmp.appendingPathComponent("video.mp4")
    let writer = try AVAssetWriter(outputURL: silent, fileType: .mp4)
    let input = AVAssetWriterInput(mediaType: .video, outputSettings: [
        AVVideoCodecKey: AVVideoCodecType.h264, AVVideoWidthKey: width, AVVideoHeightKey: height
    ])
    let pixels = AVAssetWriterInputPixelBufferAdaptor(assetWriterInput: input, sourcePixelBufferAttributes: [
        kCVPixelBufferPixelFormatTypeKey as String: kCVPixelFormatType_32BGRA,
        kCVPixelBufferWidthKey as String: width, kCVPixelBufferHeightKey as String: height
    ])
    writer.add(input)
    guard writer.startWriting() else { throw writer.error ?? CocoaError(.fileWriteUnknown) }
    writer.startSession(atSourceTime: .zero)
    var tick: Int64 = 0
    for (index, clip) in clips.enumerated() {
        for frame in 0..<clip.2 {
            while !input.isReadyForMoreMediaData {
                guard writer.status == .writing else { throw writer.error ?? CocoaError(.fileWriteUnknown) }
                try await Task.sleep(nanoseconds: 4_000_000)
            }
            var buffer: CVPixelBuffer?
            CVPixelBufferPoolCreatePixelBuffer(nil, pixels.pixelBufferPool!, &buffer)
            guard let buffer else { throw CocoaError(.fileWriteUnknown) }
            CVPixelBufferLockBaseAddress(buffer, [])
            let ctx = CGContext(data: CVPixelBufferGetBaseAddress(buffer), width: width, height: height,
                                bitsPerComponent: 8, bytesPerRow: CVPixelBufferGetBytesPerRow(buffer),
                                space: CGColorSpaceCreateDeviceRGB(),
                                bitmapInfo: CGBitmapInfo.byteOrder32Little.rawValue | CGImageAlphaInfo.noneSkipFirst.rawValue)!
            draw(ctx, index: index, progress: CGFloat(frame + 1) / CGFloat(clip.2), seconds: CGFloat(frame) / CGFloat(fps))
            CVPixelBufferUnlockBaseAddress(buffer, [])
            guard pixels.append(buffer, withPresentationTime: CMTime(value: tick, timescale: fps)) else {
                throw writer.error ?? CocoaError(.fileWriteUnknown)
            }
            tick += 1
        }
    }
    input.markAsFinished()
    await writer.finishWriting()
    guard writer.status == .completed else { throw writer.error ?? CocoaError(.fileWriteUnknown) }
    let movie = AVURLAsset(url: silent)
    let combined = AVMutableComposition()
    let video = combined.addMutableTrack(withMediaType: .video, preferredTrackID: kCMPersistentTrackID_Invalid)!
    let videoTrack = try await movie.loadTracks(withMediaType: .video)[0]
    let videoDuration = try await movie.load(.duration)
    try video.insertTimeRange(CMTimeRange(start: .zero, duration: videoDuration), of: videoTrack, at: .zero)
    let audio = combined.addMutableTrack(withMediaType: .audio, preferredTrackID: kCMPersistentTrackID_Invalid)!
    let effects = combined.addMutableTrack(withMediaType: .audio, preferredTrackID: kCMPersistentTrackID_Invalid)!
    var at = CMTime.zero
    var captions = ""
    for (index, clip) in clips.enumerated() {
        let track = try await clip.0.loadTracks(withMediaType: .audio)[0]
        let cue = index == 0 ? kickoff : effect
        let effectTrack = try await cue.loadTracks(withMediaType: .audio)[0]
        let effectDuration = try await cue.load(.duration)
        let voiceStart = at + CMTime(seconds: 0.18, preferredTimescale: 600)
        try audio.insertTimeRange(CMTimeRange(start: .zero, duration: clip.1), of: track, at: voiceStart)
        try effects.insertTimeRange(CMTimeRange(start: .zero, duration: effectDuration), of: effectTrack, at: at)
        captions += "\(index + 1)\n\(timestamp(voiceStart.seconds)) --> \(timestamp((voiceStart + clip.1).seconds))\n\(frames[index].4)\n\n"
        at = at + CMTime(value: Int64(clip.2), timescale: fps)
    }
    let exporter = AVAssetExportSession(asset: combined, presetName: AVAssetExportPresetHighestQuality)!
    let mix = AVMutableAudioMix()
    let voiceLevel = AVMutableAudioMixInputParameters(track: audio)
    voiceLevel.setVolume(0.9, at: .zero)
    let effectLevel = AVMutableAudioMixInputParameters(track: effects)
    effectLevel.setVolume(0.75, at: .zero)
    mix.inputParameters = [voiceLevel, effectLevel]
    exporter.audioMix = mix
    try await exporter.export(to: output, as: .mp4)
    try captions.write(to: output.deletingPathExtension().appendingPathExtension("srt"), atomically: true, encoding: .utf8)
    print("Rendered \(at.seconds)s at \(output.path)")
}

let destination = URL(fileURLWithPath: args[1])
try await render(to: destination)
