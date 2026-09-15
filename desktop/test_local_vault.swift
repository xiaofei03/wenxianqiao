import Foundation
import Darwin

@main struct VaultTest {
    static func main() throws {
        let root=URL(fileURLWithPath:CommandLine.arguments[1],isDirectory:true)
        let store=LocalSecretStore(directory:root)
        let payload=Data("fixture-password fixture-cookie fixture-api-key".utf8)
        switch CommandLine.arguments[2] {
        case "write":
            precondition(store.load("login") == nil)
            precondition(store.save(payload,name:"login"))
            precondition(store.save(Data("fixture-config".utf8),name:"providers"))
            precondition(store.load("login") == payload)
            precondition(!store.save(payload,name:"../bad"))
            for name in ["device.key","login.enc","providers.enc"] {
                var s=stat(); precondition(lstat(root.appendingPathComponent(name).path,&s) == 0)
                precondition(s.st_mode & 0o777 == 0o600)
                let bytes=try Data(contentsOf:root.appendingPathComponent(name))
                precondition(bytes.range(of:payload) == nil)
            }
            var d=stat(); precondition(lstat(root.path,&d) == 0 && d.st_mode & 0o777 == 0o700)
        case "restart":
            precondition(store.load("login") == payload)
            precondition(store.load("providers") == Data("fixture-config".utf8))
            let file=root.appendingPathComponent("login.enc")
            var encrypted=try Data(contentsOf:file); encrypted[encrypted.count-1] ^= 1
            try encrypted.write(to:file)
            precondition(store.load("login") == nil) // Authenticated corruption, never guessed recovery.
            precondition(store.save(payload,name:"login"))
            chmod(file.path,0o644)
            precondition(store.load("login") == nil) // Refuse exposed secret file.
            chmod(file.path,0o600)
            precondition(store.load("login") == payload)
            precondition(store.clear("login")); precondition(store.clear("login"))
            precondition(store.load("login") == nil)
            precondition(store.load("providers") != nil) // Forget login doesn't erase API configuration.
        case "forgotten":
            precondition(store.load("login") == nil)
            precondition(store.load("providers") != nil)
            precondition(store.clear("providers")); precondition(store.load("providers") == nil)
            let symlink=root.appendingPathComponent("login.enc")
            try FileManager.default.createSymbolicLink(atPath:symlink.path,withDestinationPath:root.appendingPathComponent("device.key").path)
            precondition(store.load("login") == nil)
        default: fatalError("invalid test mode")
        }
        print("PASS " + CommandLine.arguments[2])
    }
}
