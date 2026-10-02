import Foundation
import CryptoKit
import Darwin

// Device-local convenience storage, NOT protection against programs running as this user.
// No Keychain calls, network calls, credential logging or cloud synchronization.
final class LocalSecretStore {
    let directory: URL
    private let lock = NSRecursiveLock()
    init(directory: URL) { self.directory = directory }
    enum Failure: Error { case unsafePath, invalidFile, io }
    private func prepare() throws {
        try FileManager.default.createDirectory(at:directory,withIntermediateDirectories:true,
                                               attributes:[.posixPermissions:0o700])
        var s = stat()
        guard lstat(directory.path,&s) == 0, s.st_uid == getuid(),
              s.st_mode & S_IFMT == S_IFDIR else { throw Failure.unsafePath }
        guard chmod(directory.path,0o700) == 0 else { throw Failure.io }
        var url=directory
        var values=URLResourceValues(); values.isExcludedFromBackup=true
        try? url.setResourceValues(values)
    }
    private func read(_ name:String) throws -> Data? {
        let path=directory.appendingPathComponent(name).path
        let fd=open(path,O_RDONLY | O_NOFOLLOW | O_NONBLOCK)
        if fd < 0 { if errno == ENOENT { return nil }; throw Failure.io }
        defer { close(fd) }
        var s=stat()
        guard fstat(fd,&s) == 0, s.st_uid == getuid(), s.st_mode & S_IFMT == S_IFREG,
              s.st_mode & 0o077 == 0, s.st_nlink == 1, s.st_size <= 1_048_576 else { throw Failure.invalidFile }
        var bytes=[UInt8](repeating:0,count:Int(s.st_size))
        let count=bytes.count
        var offset=0
        while offset < bytes.count {
            let n=bytes.withUnsafeMutableBytes { Darwin.read(fd,$0.baseAddress!.advanced(by:offset),count-offset) }
            guard n > 0 else { throw Failure.io }; offset += n
        }
        return Data(bytes)
    }
    private func write(_ data:Data,to name:String,exclusive:Bool=false) throws {
        let destination=directory.appendingPathComponent(name).path
        let path=exclusive ? destination : directory.appendingPathComponent(".write-"+UUID().uuidString).path
        let fd=open(path,O_WRONLY | O_CREAT | O_EXCL | O_NOFOLLOW,0o600)
        guard fd >= 0 else { throw Failure.io }
        var succeeded=false
        defer { close(fd); if !succeeded { unlink(path) } }
        try data.withUnsafeBytes { buffer in
            var offset=0
            while offset < buffer.count {
                let n=Darwin.write(fd,buffer.baseAddress!.advanced(by:offset),buffer.count-offset)
                guard n > 0 else { throw Failure.io }; offset += n
            }
        }
        guard fsync(fd) == 0 else { throw Failure.io }
        if !exclusive && rename(path,destination) != 0 { throw Failure.io }
        succeeded=true
    }
    private func key(create:Bool) throws -> SymmetricKey? {
        if let raw=try read("device.key") {
            guard raw.count == 32 else { throw Failure.invalidFile }
            return SymmetricKey(data:raw)
        }
        guard create else { return nil }
        let key=SymmetricKey(size:.bits256)
        try write(key.withUnsafeBytes { Data($0) },to:"device.key",exclusive:true)
        return key
    }
    func load(_ name:String) -> Data? {
        lock.lock(); defer { lock.unlock() }
        guard ["login","providers","invitation-admin"].contains(name) else { return nil }
        do {
            try prepare()
            guard let data=try read(name+".enc"), let key=try key(create:false) else { return nil }
            return try AES.GCM.open(AES.GCM.SealedBox(combined:data),using:key,authenticating:Data(name.utf8))
        } catch { return nil }
    }
    func save(_ data:Data,name:String) -> Bool {
        lock.lock(); defer { lock.unlock() }
        guard ["login","providers","invitation-admin"].contains(name), data.count <= 524_288 else { return false }
        do {
            try prepare()
            guard let key=try key(create:true), let sealed=try AES.GCM.seal(data,using:key,authenticating:Data(name.utf8)).combined else { return false }
            try write(sealed,to:name+".enc"); return true
        } catch { return false }
    }
    func clear(_ name:String) -> Bool {
        lock.lock(); defer { lock.unlock() }
        guard ["login","providers","invitation-admin"].contains(name) else { return false }
        do {
            try prepare()
            let path=directory.appendingPathComponent(name+".enc").path
            return unlink(path) == 0 || errno == ENOENT
        } catch { return false }
    }
    static let shared=LocalSecretStore(directory:FileManager.default.urls(for:.applicationSupportDirectory,in:.userDomainMask)[0]
        .appendingPathComponent("AbleSci Helper/Local Credentials",isDirectory:true))
}

enum SessionVault {
    static func load() -> Data? { LocalSecretStore.shared.load("login") }
    static func save(_ data:Data) -> Bool { LocalSecretStore.shared.save(data,name:"login") }
    static func clear() -> Bool { LocalSecretStore.shared.clear("login") }
}
enum ProviderVault {
    static func load() -> Data? { LocalSecretStore.shared.load("providers") }
    static func save(_ data:Data) -> Bool { LocalSecretStore.shared.save(data,name:"providers") }
    static func clear() -> Bool { LocalSecretStore.shared.clear("providers") }
}
enum InvitationAdminVault {
    static func load() -> Data? { LocalSecretStore.shared.load("invitation-admin") }
    static func save(_ data:Data) -> Bool { LocalSecretStore.shared.save(data,name:"invitation-admin") }
    static func clear() -> Bool { LocalSecretStore.shared.clear("invitation-admin") }
}
