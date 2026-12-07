// Turn the demo's storyboard and audio into a video with captions.
//
//   swiftc -O -swift-version 5 scripts/dev/demo_video.swift -o /tmp/demo_video
//   /tmp/demo_video STORYBOARD.json DEMO.wav OUT.mp4 [POSTER.png]
//
// Left: the reply as the agent wrote it. Right: what Voice Companion says,
// sentence by sentence, in time with the sound. See scripts/dev/make_demo.py.

import AppKit
import AVFoundation
import CoreVideo
import Foundation

struct Cue: Decodable {
    let start: Double
    let end: Double
    let text: String
    let kind: String
    let lines: [Int]?
    let note: String?
}

struct Storyboard: Decodable {
    let install: String
    let duration: Double
    let reply_starts: Double
    let voice: String
    let written: [String]
    let cues: [Cue]
}

let width = 1280, height = 720, fps: Int32 = 30

func color(_ hex: UInt32, _ alpha: CGFloat = 1) -> NSColor {
    NSColor(srgbRed: CGFloat((hex >> 16) & 0xff) / 255, green: CGFloat((hex >> 8) & 0xff) / 255,
            blue: CGFloat(hex & 0xff) / 255, alpha: alpha)
}

let background = color(0x0d1117), panel = color(0x161b22), border = color(0x30363d)
let bright = color(0xe6edf3), dim = color(0x6e7681), soft = color(0x9da7b3)
let accent = color(0x58a6ff), warm = color(0xf0883e), codeTint = color(0x79c0ff)

func text(_ string: String, size: CGFloat, weight: NSFont.Weight = .regular, color: NSColor,
          mono: Bool = false, spacing: CGFloat = 4) -> NSAttributedString {
    let font = mono ? NSFont.monospacedSystemFont(ofSize: size, weight: weight)
                    : NSFont.systemFont(ofSize: size, weight: weight)
    let style = NSMutableParagraphStyle()
    style.lineBreakMode = .byWordWrapping
    style.lineSpacing = spacing
    return NSAttributedString(string: string, attributes: [.font: font, .foregroundColor: color, .paragraphStyle: style])
}

/// A written line, with whatever sits between backticks tinted as code.
func written(_ line: String, active: Bool) -> NSAttributedString {
    let base = active ? bright : dim
    let result = NSMutableAttributedString()
    var inCode = false
    for (index, part) in line.components(separatedBy: "`").enumerated() {
        if index > 0 { inCode.toggle() }
        if part.isEmpty { continue }
        let shown = inCode ? "`" + part + "`" : part
        result.append(text(shown, size: 17, color: inCode ? (active ? codeTint : dim) : base, mono: true, spacing: 5))
    }
    if result.length == 0 { result.append(text(" ", size: 17, color: base, mono: true)) }
    return result
}

func measure(_ string: NSAttributedString, _ maxWidth: CGFloat) -> CGFloat {
    ceil(string.boundingRect(with: NSSize(width: maxWidth, height: 10_000),
                             options: [.usesLineFragmentOrigin, .usesFontLeading]).height)
}

@discardableResult
func draw(_ string: NSAttributedString, x: CGFloat, y: CGFloat, width: CGFloat) -> CGFloat {
    let high = measure(string, width)
    string.draw(with: NSRect(x: x, y: y, width: width, height: high), options: [.usesLineFragmentOrigin, .usesFontLeading])
    return high
}

func box(_ rect: NSRect, fill: NSColor, stroke: NSColor? = nil, radius: CGFloat = 12) {
    let path = NSBezierPath(roundedRect: rect, xRadius: radius, yRadius: radius)
    fill.setFill()
    path.fill()
    if let stroke = stroke {
        stroke.setStroke()
        path.lineWidth = 1
        path.stroke()
    }
}

func drawFrame(_ board: Storyboard, at time: Double, poster: Bool = false) {
    background.setFill()
    NSRect(x: 0, y: 0, width: width, height: height).fill()

    draw(text("Voice Companion", size: 30, weight: .bold, color: bright), x: 48, y: 28, width: 500)
    draw(text("reads Claude Code's replies aloud, on your Mac", size: 18, color: soft), x: 300, y: 38, width: 600)

    let top: CGFloat = 92, bottom: CGFloat = 628
    let left = NSRect(x: 40, y: top, width: 600, height: bottom - top)
    let right = NSRect(x: 660, y: top, width: 580, height: bottom - top)
    box(left, fill: panel, stroke: border)
    box(right, fill: panel, stroke: border)
    draw(text("CLAUDE WROTE", size: 13, weight: .semibold, color: soft), x: left.minX + 24, y: top + 18, width: 300)
    draw(text("YOU HEAR", size: 13, weight: .semibold, color: soft), x: right.minX + 24, y: top + 18, width: 300)

    let active = board.cues.last(where: { $0.start <= time && time < $0.end + 0.35 })
    let lit = Set(active?.lines ?? [])
    let reading = time >= board.reply_starts

    // Left: the reply as written. Lines not being read are dimmed.
    var y = top + 52
    for (index, line) in board.written.enumerated() {
        let isActive = !reading || lit.isEmpty || lit.contains(index)
        if line.isEmpty { y += 12; continue }
        if reading && lit.contains(index) {
            accent.withAlphaComponent(0.9).setFill()
            NSRect(x: left.minX + 10, y: y + 2, width: 3, height: measure(written(line, active: true), left.width - 52) - 2).fill()
        }
        y += draw(written(line, active: isActive), x: left.minX + 24, y: y, width: left.width - 52) + 3
    }

    // Right: what is said, newest at the bottom; older sentences leave when
    // the panel is full.
    let heard = board.cues.filter { $0.start <= time }
    let column = right.width - 56
    func block(_ cue: Cue, isActive: Bool) -> (NSAttributedString, NSAttributedString?) {
        let words = text(cue.text, size: 23, weight: isActive ? .medium : .regular,
                         color: isActive ? bright : dim, spacing: 6)
        let note = (cue.note ?? "").isEmpty ? nil : text(cue.note!.replacingOccurrences(of: "`", with: ""),
                                                         size: 15, color: isActive ? warm : dim)
        return (words, note)
    }
    var shown: [(Cue, CGFloat)] = []
    var used: CGFloat = 0
    for cue in heard.reversed() {
        let (words, note) = block(cue, isActive: cue.start == active?.start)
        let high = measure(words, column) + (note.map { measure($0, column) + 8 } ?? 0) + 22
        if used + high > right.height - 70 && !shown.isEmpty { break }
        shown.insert((cue, high), at: 0)
        used += high
    }
    y = top + 56
    for (cue, high) in shown {
        let isActive = cue.start == active?.start
        let (words, note) = block(cue, isActive: isActive)
        if isActive {
            accent.setFill()
            NSRect(x: right.minX + 14, y: y + 3, width: 4, height: high - 26).fill()
        }
        var inner = y + draw(words, x: right.minX + 30, y: y, width: column)
        if let note = note { inner += 8; draw(note, x: right.minX + 30, y: inner, width: column) }
        y += high
    }

    // Foot: progress, and where the voice comes from.
    let done = CGFloat(min(1, max(0, time / max(board.duration - 2.5, 1))))
    border.setFill()
    NSRect(x: 40, y: 650, width: 1200, height: 3).fill()
    accent.setFill()
    NSRect(x: 40, y: 650, width: 1200 * done, height: 3).fill()
    draw(text("Voice in this demo: \(board.voice). On your Mac it also speaks with Siri and the system voices.",
              size: 15, color: soft), x: 40, y: 668, width: 1200)

    let ending = time > board.duration - 2.6 && !poster
    if ending || poster {
        // Step back from the content so the card or the play button stands out.
        color(0x0d1117, poster ? 0.35 : 0.72).setFill()
        NSRect(x: 0, y: 0, width: width, height: height).fill()
    }
    if ending {
        let card = NSRect(x: 110, y: 270, width: 1060, height: 150)
        box(card, fill: panel, stroke: accent, radius: 16)
        draw(text("Install it in Claude Code", size: 20, color: soft), x: card.minX + 36, y: card.minY + 28, width: 900)
        draw(text(board.install, size: 19, weight: .medium, color: bright, mono: true),
             x: card.minX + 36, y: card.minY + 74, width: 1000)
    }
    if poster {
        let centre = NSPoint(x: CGFloat(width) / 2, y: CGFloat(height) / 2)
        let circle = NSBezierPath(ovalIn: NSRect(x: centre.x - 62, y: centre.y - 62, width: 124, height: 124))
        color(0x0d1117, 0.82).setFill()
        circle.fill()
        bright.setStroke()
        circle.lineWidth = 3
        circle.stroke()
        let play = NSBezierPath()
        play.move(to: NSPoint(x: centre.x - 18, y: centre.y - 30))
        play.line(to: NSPoint(x: centre.x - 18, y: centre.y + 30))
        play.line(to: NSPoint(x: centre.x + 34, y: centre.y))
        play.close()
        bright.setFill()
        play.fill()
        draw(text("with sound", size: 17, weight: .medium, color: bright), x: centre.x - 44, y: centre.y + 74, width: 200)
    }
}

/// Run drawing code against a bitmap, with the origin at the top left.
func render(into context: CGContext, _ body: () -> Void) {
    context.saveGState()
    context.translateBy(x: 0, y: CGFloat(height))
    context.scaleBy(x: 1, y: -1)
    let graphics = NSGraphicsContext(cgContext: context, flipped: true)
    NSGraphicsContext.saveGraphicsState()
    NSGraphicsContext.current = graphics
    body()
    NSGraphicsContext.restoreGraphicsState()
    context.restoreGState()
}

/// End the program at once. `_exit` skips the handlers that run at a normal exit, so nothing that is still
/// busy in AVFoundation or AppKit can keep the process alive after the work is done.
func end(_ code: Int32) -> Never {
    fflush(stdout)
    _exit(code)
}

func fail(_ message: String) -> Never {
    FileHandle.standardError.write((message + "\n").data(using: .utf8)!)
    end(1)
}

let arguments = CommandLine.arguments
guard arguments.count >= 4 else { fail("usage: demo_video STORYBOARD.json DEMO.wav OUT.mp4 [POSTER.png]") }
guard let data = FileManager.default.contents(atPath: arguments[1]),
      let board = try? JSONDecoder().decode(Storyboard.self, from: data) else { fail("cannot read the storyboard") }
let audioURL = URL(fileURLWithPath: arguments[2]), outURL = URL(fileURLWithPath: arguments[3])
try? FileManager.default.removeItem(at: outURL)

let space = CGColorSpace(name: CGColorSpace.sRGB)!
let bitmap = CGImageAlphaInfo.premultipliedFirst.rawValue | CGBitmapInfo.byteOrder32Little.rawValue

if arguments.count >= 5 {
    guard let context = CGContext(data: nil, width: width, height: height, bitsPerComponent: 8, bytesPerRow: 0,
                                  space: space, bitmapInfo: bitmap) else { fail("no bitmap") }
    let moment = board.cues.first(where: { ($0.lines ?? []).count > 1 }).map { $0.start + 1.5 } ?? board.reply_starts + 6
    render(into: context) { drawFrame(board, at: moment, poster: true) }
    let image = NSBitmapImageRep(cgImage: context.makeImage()!)
    try? image.representation(using: .png, properties: [:])!.write(to: URL(fileURLWithPath: arguments[4]))
}

guard let writer = try? AVAssetWriter(outputURL: outURL, fileType: .mp4) else { fail("cannot open the output") }
let video = AVAssetWriterInput(mediaType: .video, outputSettings: [
    AVVideoCodecKey: AVVideoCodecType.h264,
    AVVideoWidthKey: width,
    AVVideoHeightKey: height,
    AVVideoCompressionPropertiesKey: [AVVideoAverageBitRateKey: 900_000, AVVideoMaxKeyFrameIntervalKey: 60,
                                      AVVideoProfileLevelKey: AVVideoProfileLevelH264HighAutoLevel],
])
video.expectsMediaDataInRealTime = false
let adaptor = AVAssetWriterInputPixelBufferAdaptor(assetWriterInput: video, sourcePixelBufferAttributes: [
    kCVPixelBufferPixelFormatTypeKey as String: kCVPixelFormatType_32BGRA,
    kCVPixelBufferWidthKey as String: width,
    kCVPixelBufferHeightKey as String: height,
])
writer.add(video)

let asset = AVURLAsset(url: audioURL)
guard let track = asset.tracks(withMediaType: .audio).first, let reader = try? AVAssetReader(asset: asset) else {
    fail("cannot read the audio")
}
let pcm = AVAssetReaderTrackOutput(track: track, outputSettings: [
    AVFormatIDKey: kAudioFormatLinearPCM, AVLinearPCMBitDepthKey: 16, AVLinearPCMIsFloatKey: false,
    AVLinearPCMIsBigEndianKey: false, AVLinearPCMIsNonInterleaved: false,
])
reader.add(pcm)
let audio = AVAssetWriterInput(mediaType: .audio, outputSettings: [
    AVFormatIDKey: kAudioFormatMPEG4AAC, AVNumberOfChannelsKey: 1, AVSampleRateKey: 44_100, AVEncoderBitRateKey: 96_000,
])
audio.expectsMediaDataInRealTime = false
writer.add(audio)

guard writer.startWriting() else { fail("cannot start: \(String(describing: writer.error))") }
writer.startSession(atSourceTime: .zero)
reader.startReading()

// The writer interleaves the two tracks and stops asking for one when the
// other falls behind. So each input is fed from its own queue, whenever the
// writer asks for more.
let frames = Int(board.duration * Double(fps))
let both = DispatchGroup()
var frame = 0
both.enter()
video.requestMediaDataWhenReady(on: DispatchQueue(label: "video")) {
    while video.isReadyForMoreMediaData {
        if frame >= frames {
            video.markAsFinished()
            both.leave()
            return
        }
        var buffer: CVPixelBuffer?
        CVPixelBufferPoolCreatePixelBuffer(nil, adaptor.pixelBufferPool!, &buffer)
        guard let pixels = buffer else { fail("no pixel buffer") }
        CVPixelBufferLockBaseAddress(pixels, [])
        let context = CGContext(data: CVPixelBufferGetBaseAddress(pixels), width: width, height: height,
                                bitsPerComponent: 8, bytesPerRow: CVPixelBufferGetBytesPerRow(pixels),
                                space: space, bitmapInfo: bitmap)!
        render(into: context) { drawFrame(board, at: Double(frame) / Double(fps)) }
        CVPixelBufferUnlockBaseAddress(pixels, [])
        if !adaptor.append(pixels, withPresentationTime: CMTime(value: CMTimeValue(frame), timescale: fps)) {
            fail("cannot write frame \(frame): \(String(describing: writer.error))")
        }
        frame += 1
    }
}
both.enter()
audio.requestMediaDataWhenReady(on: DispatchQueue(label: "audio")) {
    while audio.isReadyForMoreMediaData {
        guard let sample = pcm.copyNextSampleBuffer() else {
            audio.markAsFinished()
            both.leave()
            return
        }
        if !audio.append(sample) { fail("cannot write audio: \(String(describing: writer.error))") }
    }
}

// Finish without ever blocking the main thread. The writer may answer on the main queue, and a thread
// that sits in a wait there never lets the answer run: the file is written, and the program waits for
// ever. So the main thread only serves its queue (dispatchMain), the answer ends the program, and a
// writer that gives none is given a minute.
both.notify(queue: .main) {
    DispatchQueue.global().asyncAfter(deadline: .now() + 60) { fail("the writer did not finish the video in a minute") }
    writer.finishWriting {
        if writer.status != .completed { fail("the video was not finished: \(String(describing: writer.error))") }
        print("wrote \(outURL.path): \(frames) frames, \(String(format: "%.1f", board.duration)) seconds")
        end(0)
    }
}
dispatchMain()
