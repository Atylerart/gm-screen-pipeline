import Foundation
import ImageIO
import UniformTypeIdentifiers

/// The flattened image a .psd carries, as a PNG.
enum Flatten {
    static func png(_ psd: Data) throws -> Data {
        let out = NSMutableData()
        guard let source = CGImageSourceCreateWithData(psd as CFData, nil),
              let image = CGImageSourceCreateImageAtIndex(source, 0, nil),
              let target = CGImageDestinationCreateWithData(out, UTType.png.identifier as CFString, 1, nil)
        else { throw ProjectError("The painting's image can't be read.") }
        CGImageDestinationAddImage(target, image, nil)
        guard CGImageDestinationFinalize(target) else { throw ProjectError("The painting's image can't be written.") }
        return out as Data
    }
}
