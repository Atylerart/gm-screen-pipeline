#if canImport(CryptoKit)
import CryptoKit
#else
import Crypto                       // swift-crypto, for the Linux tests
#endif
import Foundation

/// Concept paintings and their Publish: the iPad side of src/gms_core/concept.py. Paintings are
/// <Name>_Concept.psd, <Name>_Concept_02.psd, ... beside the item's Blender files; Publish writes each one's
/// flattened image to Ref/<painting>.png and records it in the item's json, which the desktop reads too.
enum Concept {
    static let newSize = (width: 3840, height: 2160)            // as on desktop

    // MARK: publish state

    static func state(of file: FileIO.Entry, record: JSONObject?, in folder: URL) -> Painting.State {
        guard let record, let print = record["fingerprint"]?.object,
              FileIO.exists(folder.appendingPathComponent(record.text("image"))) else { return .unpublished }
        guard case .number(let size)? = print["size"], Int(size) == file.size else { return .changed }
        if case .number(let m)? = print["mtime"], let saved = Double(m),
           abs(saved - file.modified.timeIntervalSince1970) < 0.001 { return .current }
        // The date differs after a copy or sync: the content decides.
        return (try? sha1(file)) == print.text("sha1") ? .current : .changed
    }

    private static let lock = NSLock()
    private static var hashes: [String: String] = [:]

    private static func sha1(_ file: FileIO.Entry) throws -> String {
        let key = "\(file.url.path)|\(file.size)|\(file.modified.timeIntervalSince1970)"
        lock.lock()
        let known = hashes[key]
        lock.unlock()
        if let known { return known }
        let digest = Insecure.SHA1.hash(data: try FileIO.read(file.url))
        let text = digest.map { ($0 < 16 ? "0" : "") + String($0, radix: 16) }.joined()
        lock.lock()
        hashes[key] = text
        lock.unlock()
        return text
    }

    static func fingerprint(_ file: FileIO.Entry) throws -> JSONObject {
        let mtime = (file.modified.timeIntervalSince1970 * 1000).rounded() / 1000
        return JSONObject([("size", .number("\(file.size)")), ("mtime", .number("\(mtime)")),
                           ("sha1", .string(try sha1(file)))])
    }

    // MARK: .psd files

    /// A white RGB 8-bit .psd without layers; the same bytes as the desktop's blank painting.
    static func blankPSD(width: Int = newSize.width, height: Int = newSize.height) -> Data {
        func be32(_ v: Int) -> [UInt8] { [24, 16, 8, 0].map { UInt8(v >> $0 & 255) } }
        func be16(_ v: Int) -> [UInt8] { [UInt8(v >> 8 & 255), UInt8(v & 255)] }
        var row: [UInt8] = []                                   // one PackBits row, all 255
        var left = width
        while left > 0 {
            let n = min(128, left)
            row += n == 1 ? [0, 255] : [UInt8((257 - n) & 255), 255]
            left -= n
        }
        var out = Data("8BPS".utf8)
        let header: [[UInt8]] = [be16(1), [0, 0, 0, 0, 0, 0], be16(3), be32(height), be32(width), be16(8), be16(3)]
        header.forEach { out.append(contentsOf: $0) }
        out.append(Data(count: 12))                             // no colour data, resources or layers
        out.append(contentsOf: be16(1))                         // image data: RLE
        for _ in 0..<3 * height { out.append(contentsOf: be16(row.count)) }
        for _ in 0..<3 * height { out.append(contentsOf: row) }
        return out
    }

    /// False when the .psd says it was saved without a flattened image (it would publish as a blank picture).
    static func hasFlattenedImage(_ psd: Data) -> Bool {
        let b = [UInt8](psd)
        func be(_ at: Int, _ count: Int) -> Int? {
            guard at >= 0, at + count <= b.count else { return nil }
            return b[at..<at + count].reduce(0) { $0 << 8 | Int($1) }
        }
        guard b.starts(with: Array("8BPS".utf8)), let colour = be(26, 4), let resources = be(30 + colour, 4)
        else { return false }
        var at = 34 + colour
        let end = at + resources
        while at + 12 <= end, be(at, 4) == 0x3842_494D, let id = be(at + 4, 2), let nameLength = be(at + 6, 1) {
            var p = at + 7 + nameLength
            if (1 + nameLength) % 2 == 1 { p += 1 }
            guard let size = be(p, 4) else { break }
            if id == 0x0421, size >= 5 { return be(p + 8, 1) != 0 }
            at = p + 4 + size + size % 2
        }
        return true
    }
}

extension Project {
    /// Where a drawing brought to the app goes.
    enum Destination: Hashable {
        case newPainting
        case replace(URL)               // an earlier version of the same painting
        case reference                  // a finished image, for Ref/
    }

    /// The painting a file is a new version of: the one it is named after.
    static func original(of file: URL, in item: Item) -> Painting? {
        let stem = file.deletingPathExtension().lastPathComponent.lowercased()
        return item.paintings.first { $0.name.lowercased() == stem }
    }

    /// nil when the file can be saved to an item, else why not.
    static func problem(with file: URL) -> String? {
        let ext = file.pathExtension.lowercased()
        if Rules.paintingExtensions.contains(ext) || Rules.imageExtensions.contains(ext) { return nil }
        if ext == "procreate" {
            return "\(file.lastPathComponent) is a Procreate file, which the desktop apps can't open. In Procreate, "
                + "share it as PSD to keep the layers."
        }
        return "GM's Screen can't use \(file.lastPathComponent). Share it as PSD, PNG, JPEG or TIFF."
    }

    static func isPainting(_ file: URL) -> Bool { Rules.paintingExtensions.contains(file.pathExtension.lowercased()) }

    /// <Name>_Concept.psd, else the first free <Name>_Concept_NN.psd.
    private func nextPainting(_ item: Item, _ ext: String) -> URL {
        let base = layout.conceptFile(item.name)
        let taken = Set(FileIO.list(item.folder).filter { Project.isPainting($0.url) }
            .map { $0.url.deletingPathExtension().lastPathComponent.lowercased() })
        var stem = base
        var n = 2
        while taken.contains(stem.lowercased()) {
            stem = "\(base)_" + String(format: "%02d", n)
            n += 1
        }
        return item.folder.appendingPathComponent("\(stem).\(ext)")
    }

    /// Make a blank painting.
    func newPainting(for item: Item) throws -> URL {
        let target = nextPainting(item, "psd")
        try FileIO.write(Concept.blankPSD(), to: target)
        log("edit", item.key, [("task", Rules.concept), ("text", "new painting \(target.lastPathComponent)")])
        try markStarted(item)
        return target
    }

    /// Save a drawing to an item. Nothing is lost: a painting it replaces moves to .local/Kept_<time>/ first.
    func save(_ source: URL, to item: Item, as destination: Destination) throws -> URL {
        if let problem = Project.problem(with: source) { throw ProjectError(problem) }
        let target: URL
        switch destination {
        case .reference:
            target = try freeReference(source.lastPathComponent, item)
            try FileIO.copy(source, to: target)
        case .newPainting:
            target = nextPainting(item, source.pathExtension.lowercased())
            try FileIO.copy(source, to: target)
        case .replace(let old):
            target = old
            if source.standardizedFileURL == old.standardizedFileURL { return old }
            let incoming = item.folder.appendingPathComponent(".\(old.lastPathComponent).incoming")
            try? FileManager.default.removeItem(at: incoming)
            try FileIO.copy(source, to: incoming)               // all of it is here before the old one moves
            try keep(old, of: item)
            try FileIO.move(incoming, to: old)
        }
        log("edit", item.key, [("task", Rules.concept), ("text", "saved \(target.lastPathComponent)")])
        try markStarted(item)
        return target
    }

    private func keep(_ file: URL, of item: Item) throws {
        guard FileIO.exists(file) else { return }
        let stamp = String(now().filter(\.isNumber).prefix(14))
        let folder = item.folder.appendingPathComponent(".local")
            .appendingPathComponent("Kept_\(stamp.prefix(8))_\(stamp.suffix(6))")
        try FileIO.makeFolder(folder)
        let taken = Set(FileIO.list(folder).map { $0.name.lowercased() })
        try FileIO.move(file, to: folder.appendingPathComponent(Project.free(file.lastPathComponent, taken)))
    }

    /// A free name in Ref/ for an added image: its own name, without characters Windows can't store. Names that
    /// Publish will use for the item's paintings count as taken.
    private func freeReference(_ name: String, _ item: Item) throws -> URL {
        let ref = subfolder(layout["ref"], of: item.folder)
        try FileIO.makeFolder(ref)
        let clean = String(name.map { "<>:\"/\\|?*".contains($0) ? "_" : $0 })
        let taken = Set(FileIO.list(ref).map { $0.name.lowercased() } + item.paintings.map { "\($0.name).png".lowercased() })
        return ref.appendingPathComponent(Project.free(clean, taken))
    }

    /// name.ext, else name_2.ext, name_3.ext...
    private static func free(_ name: String, _ taken: Set<String>) -> String {
        guard taken.contains(name.lowercased()) else { return name }
        let u = URL(fileURLWithPath: "/" + name)
        let stem = u.deletingPathExtension().lastPathComponent
        var n = 2
        while taken.contains("\(stem)_\(n).\(u.pathExtension)".lowercased()) { n += 1 }
        return "\(stem)_\(n).\(u.pathExtension)"
    }

    /// Write paintings' flattened images into Ref/. `flatten` turns a .psd file's data into a PNG.
    func publish(_ paintings: [Painting], of item: Item, flatten: (Data) throws -> Data) throws -> [URL] {
        let ref = subfolder(layout["ref"], of: item.folder)
        try FileIO.makeFolder(ref)
        var done: [URL] = []
        defer { if !done.isEmpty { log("publish", item.key, [("task", Rules.concept), ("to", "Ref folder")]) } }
        for p in paintings {
            let data = try FileIO.read(p.url)
            guard Concept.hasFlattenedImage(data) else {
                throw ProjectError("\(p.url.lastPathComponent) was saved without a flattened image, so it can't be "
                                   + "published. Share it as PSD again from the painting app.")
            }
            let image = ref.appendingPathComponent("\(p.name).png")
            guard let entry = FileIO.list(item.folder).first(where: { $0.name == p.url.lastPathComponent }) else {
                throw ProjectError("\(p.url.lastPathComponent) is gone.")
            }
            try FileIO.write(flatten(data), to: image)
            let record = JSONObject([
                ("time", .string(now())), ("user", .string(userID)),
                ("image", .string("\(ref.lastPathComponent)/\(image.lastPathComponent)")),
                ("fingerprint", .object(try Concept.fingerprint(entry))), ("comment", .string("")),
            ])
            try update(item) { d in
                var all = d["concept_publish"]?.object ?? JSONObject()
                all[p.url.lastPathComponent] = .object(record)
                d["concept_publish"] = .object(all)
            }
            done.append(image)
        }
        return done
    }
}
