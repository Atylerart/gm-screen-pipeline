import Foundation

/// A JSON value that keeps key order and number text, so a file the desktop apps wrote comes back with only the
/// changed lines different (the files are shared, and merged line by line).
enum JSON: Equatable {
    case null
    case bool(Bool)
    case number(String)
    case string(String)
    case array([JSON])
    case object(JSONObject)

    var string: String? { if case .string(let s) = self { return s } else { return nil } }
    var object: JSONObject? { if case .object(let o) = self { return o } else { return nil } }
    var array: [JSON]? { if case .array(let a) = self { return a } else { return nil } }
}

struct JSONObject: Equatable {
    private(set) var keys: [String] = []
    private var values: [String: JSON] = [:]

    init(_ pairs: [(String, JSON)] = []) { for (k, v) in pairs { self[k] = v } }

    subscript(key: String) -> JSON? {
        get { values[key] }
        set {
            if let newValue {
                if values[key] == nil { keys.append(key) }
                values[key] = newValue
            } else if values.removeValue(forKey: key) != nil {
                keys.removeAll { $0 == key }
            }
        }
    }

    func text(_ key: String) -> String { values[key]?.string ?? "" }
}

struct JSONError: Error { let offset: Int }

// MARK: - Writing (same text as Python's json.dump(data, indent=2, ensure_ascii=False))

extension JSON {
    /// File text: two-space indent, trailing newline.
    func fileText() -> String {
        var out = ""
        write(to: &out, indent: 0, pretty: true)
        return out + "\n"
    }

    /// One line, as in the activity files.
    func lineText() -> String {
        var out = ""
        write(to: &out, indent: 0, pretty: false)
        return out
    }

    private func write(to out: inout String, indent: Int, pretty: Bool) {
        func list(_ open: String, _ close: String, _ count: Int, _ item: (Int, inout String) -> Void) {
            guard count > 0 else { out += open + close; return }
            out += open
            for i in 0..<count {
                if i > 0 { out += pretty ? "," : ", " }
                if pretty { out += "\n" + String(repeating: "  ", count: indent + 1) }
                item(i, &out)
            }
            if pretty { out += "\n" + String(repeating: "  ", count: indent) }
            out += close
        }
        switch self {
        case .null: out += "null"
        case .bool(let b): out += b ? "true" : "false"
        case .number(let n): out += n
        case .string(let s): out += JSON.quoted(s)
        case .array(let a):
            list("[", "]", a.count) { i, out in a[i].write(to: &out, indent: indent + 1, pretty: pretty) }
        case .object(let o):
            list("{", "}", o.keys.count) { i, out in
                out += JSON.quoted(o.keys[i]) + ": "
                (o[o.keys[i]] ?? .null).write(to: &out, indent: indent + 1, pretty: pretty)
            }
        }
    }

    private static func quoted(_ s: String) -> String {
        var out = "\""
        for u in s.unicodeScalars {
            switch u {
            case "\"": out += "\\\""
            case "\\": out += "\\\\"
            case "\n": out += "\\n"
            case "\r": out += "\\r"
            case "\t": out += "\\t"
            case "\u{08}": out += "\\b"
            case "\u{0C}": out += "\\f"
            default:
                if u.value < 0x20 {
                    let hex = String(u.value, radix: 16)
                    out += "\\u" + String(repeating: "0", count: 4 - hex.count) + hex
                } else {
                    out.unicodeScalars.append(u)
                }
            }
        }
        return out + "\""
    }
}

// MARK: - Reading

extension JSON {
    init(parsing data: Data) throws {
        var p = Parser(bytes: [UInt8](data))
        self = try p.document()
    }

    private struct Parser {
        let bytes: [UInt8]
        var i = 0

        init(bytes: [UInt8]) { self.bytes = bytes }

        var peek: UInt8? { i < bytes.count ? bytes[i] : nil }

        mutating func space() {
            while let c = peek, c == 0x20 || c == 0x0A || c == 0x0D || c == 0x09 { i += 1 }
        }

        mutating func document() throws -> JSON {
            let v = try value()
            space()
            guard i == bytes.count else { throw JSONError(offset: i) }
            return v
        }

        mutating func take(_ c: Character) -> Bool {
            space()
            guard peek == c.asciiValue else { return false }
            i += 1
            return true
        }

        mutating func expect(_ c: Character) throws {
            guard take(c) else { throw JSONError(offset: i) }
        }

        mutating func word(_ w: String, _ v: JSON) throws -> JSON {
            let u = Array(w.utf8)
            guard i + u.count <= bytes.count, Array(bytes[i..<i + u.count]) == u else { throw JSONError(offset: i) }
            i += u.count
            return v
        }

        mutating func value() throws -> JSON {
            space()
            guard let c = peek else { throw JSONError(offset: i) }
            switch c {
            case UInt8(ascii: "{"):
                i += 1
                var o = JSONObject()
                if take("}") { return .object(o) }
                repeat {
                    space()
                    let k = try text()
                    try expect(":")
                    o[k] = try value()
                } while take(",")
                try expect("}")
                return .object(o)
            case UInt8(ascii: "["):
                i += 1
                var a: [JSON] = []
                if take("]") { return .array(a) }
                repeat { a.append(try value()) } while take(",")
                try expect("]")
                return .array(a)
            case UInt8(ascii: "\""): return .string(try text())
            case UInt8(ascii: "t"): return try word("true", .bool(true))
            case UInt8(ascii: "f"): return try word("false", .bool(false))
            case UInt8(ascii: "n"): return try word("null", .null)
            default:
                let start = i
                while let c = peek, (0x30...0x39).contains(c) || [0x2B, 0x2D, 0x2E, 0x45, 0x65].contains(c) { i += 1 }
                let s = String(decoding: bytes[start..<i], as: UTF8.self)
                guard Double(s) != nil else { throw JSONError(offset: start) }
                return .number(s)
            }
        }

        mutating func hex4() throws -> UInt32 {
            guard i + 4 <= bytes.count,
                  let v = UInt32(String(decoding: bytes[i..<i + 4], as: UTF8.self), radix: 16)
            else { throw JSONError(offset: i) }
            i += 4
            return v
        }

        mutating func text() throws -> String {
            guard peek == UInt8(ascii: "\"") else { throw JSONError(offset: i) }
            i += 1
            var out: [UInt8] = []
            while let c = peek {
                i += 1
                if c == UInt8(ascii: "\"") { return String(decoding: out, as: UTF8.self) }
                guard c == UInt8(ascii: "\\") else { out.append(c); continue }
                guard let e = peek else { break }
                i += 1
                switch e {
                case UInt8(ascii: "n"): out.append(0x0A)
                case UInt8(ascii: "r"): out.append(0x0D)
                case UInt8(ascii: "t"): out.append(0x09)
                case UInt8(ascii: "b"): out.append(0x08)
                case UInt8(ascii: "f"): out.append(0x0C)
                case UInt8(ascii: "u"):
                    var v = try hex4()
                    if (0xD800..<0xDC00).contains(v), i + 1 < bytes.count, bytes[i] == UInt8(ascii: "\\"),
                       bytes[i + 1] == UInt8(ascii: "u") {
                        i += 2
                        let low = try hex4()
                        guard (0xDC00..<0xE000).contains(low) else { throw JSONError(offset: i) }
                        v = 0x10000 + ((v - 0xD800) << 10) + (low - 0xDC00)
                    }
                    guard let u = Unicode.Scalar(v) else { throw JSONError(offset: i) }
                    out += Array(String(Character(u)).utf8)
                default: out.append(e)          // \" \\ \/
                }
            }
            throw JSONError(offset: i)
        }
    }
}
