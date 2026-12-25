import ImageIO
import QuickLookThumbnailing
import SwiftUI

/// A small picture of an image file, read off the main thread at the size it is shown.
struct Thumbnail: View {
    let url: URL?
    let side: CGFloat
    @Environment(\.displayScale) private var scale
    @State private var image: UIImage?

    var body: some View {
        ZStack {
            RoundedRectangle(cornerRadius: 8).fill(.quaternary)
            if let image {
                Image(uiImage: image).resizable().scaledToFill()
            } else {
                Image(systemName: "photo").foregroundStyle(.secondary)
            }
        }
        .frame(width: side, height: side)
        .clipShape(RoundedRectangle(cornerRadius: 8))
        .task(id: url) {
            guard let url else { image = nil; return }
            image = await Thumbnail.load(url, pixels: side * scale)
        }
    }

    private static func load(_ url: URL, pixels: CGFloat) async -> UIImage? {
        let direct = await Task.detached(priority: .utility) { () -> UIImage? in
            // Through FileIO, so a cloud image that isn't on the iPad yet is downloaded.
            guard let data = try? FileIO.read(url), let source = CGImageSourceCreateWithData(data as CFData, nil),
                  let cg = CGImageSourceCreateThumbnailAtIndex(source, 0, [
                      kCGImageSourceCreateThumbnailFromImageAlways: true,
                      kCGImageSourceCreateThumbnailWithTransform: true,
                      kCGImageSourceThumbnailMaxPixelSize: pixels,
                  ] as CFDictionary) else { return nil }
            return UIImage(cgImage: cg)
        }.value
        if let direct { return direct }
        let request = QLThumbnailGenerator.Request(fileAt: url, size: CGSize(width: pixels, height: pixels), scale: 1,
                                                   representationTypes: .thumbnail)
        return try? await QLThumbnailGenerator.shared.generateBestRepresentation(for: request).uiImage
    }
}
