import Foundation

/// File access for a project folder that may be on the iPad, in a cloud drive or on a network share. On Apple systems
/// reads and writes are coordinated: a cloud file that isn't on the iPad yet is downloaded first.
enum FileIO {
    static func read(_ url: URL) throws -> Data {
        try coordinated(reading: url) { try Data(contentsOf: $0) }
    }

    static func write(_ data: Data, to url: URL) throws {
        try coordinated(writing: url) { u in
            do {
                try data.write(to: u, options: .atomic)
            } catch {
                try data.write(to: u)          // some file servers refuse the temporary file an atomic write needs
            }
        }
    }

    /// Add text to the end of a file (made if missing).
    static func append(_ text: String, to url: URL) throws {
        try coordinated(writing: url) { u in
            guard FileManager.default.fileExists(atPath: u.path) else {
                try Data(text.utf8).write(to: u)
                return
            }
            let h = try FileHandle(forWritingTo: u)
            defer { try? h.close() }
            try h.seekToEnd()
            try h.write(contentsOf: Data(text.utf8))
        }
    }

    static func copy(_ source: URL, to target: URL) throws {
        try coordinated(reading: source) { s in
            try coordinated(writing: target) { try FileManager.default.copyItem(at: s, to: $0) }
        }
    }

    static func move(_ source: URL, to target: URL) throws {
        try coordinated(writing: target) { try FileManager.default.moveItem(at: source, to: $0) }
    }

    static func makeFolder(_ url: URL) throws {
        try FileManager.default.createDirectory(at: url, withIntermediateDirectories: true)
    }

    struct Entry {
        let url: URL
        let isFolder: Bool
        let size: Int
        let modified: Date
        var name: String { url.lastPathComponent }
    }

    /// What a folder holds, sorted by name; empty when it doesn't exist or can't be read.
    static func list(_ folder: URL) -> [Entry] { (try? listing(folder)) ?? [] }

    static func listing(_ folder: URL) throws -> [Entry] {
        let keys: Set<URLResourceKey> = [.isDirectoryKey, .fileSizeKey, .contentModificationDateKey]
        return try FileManager.default.contentsOfDirectory(at: folder, includingPropertiesForKeys: Array(keys))
            .map { u in
                let v = try? u.resourceValues(forKeys: keys)
                return Entry(url: u, isFolder: v?.isDirectory ?? false, size: v?.fileSize ?? 0,
                             modified: v?.contentModificationDate ?? .distantPast)
            }
            .sorted { $0.name < $1.name }
    }

    static func exists(_ url: URL) -> Bool { FileManager.default.fileExists(atPath: url.path) }

    #if canImport(Darwin)
    private static func coordinated<T>(reading url: URL, _ body: (URL) throws -> T) throws -> T {
        var failure: NSError?
        var result: Result<T, Error>?
        NSFileCoordinator().coordinate(readingItemAt: url, options: [], error: &failure) { u in
            result = Result { try body(u) }
        }
        if let failure { throw failure }
        return try result!.get()
    }

    private static func coordinated<T>(writing url: URL, _ body: (URL) throws -> T) throws -> T {
        var failure: NSError?
        var result: Result<T, Error>?
        NSFileCoordinator().coordinate(writingItemAt: url, options: [], error: &failure) { u in
            result = Result { try body(u) }
        }
        if let failure { throw failure }
        return try result!.get()
    }
    #else
    private static func coordinated<T>(reading url: URL, _ body: (URL) throws -> T) throws -> T { try body(url) }
    private static func coordinated<T>(writing url: URL, _ body: (URL) throws -> T) throws -> T { try body(url) }
    #endif
}
