import Foundation

// Read the one-time server administrator token from stdin without echoing it.
// Build with desktop/LocalVault.swift; output contains no token material.
@main struct ProvisionInvitationAdministrator {
    static func main() {
        let data = FileHandle.standardInput.readDataToEndOfFile()
        guard let token = String(data:data,encoding:.utf8)?.trimmingCharacters(in:.whitespacesAndNewlines),
              token.count >= 32, token.count <= 256,
              InvitationAdminVault.save(Data(token.utf8)) else {
            fputs("Administrator token could not be saved to this Mac.\n",stderr)
            exit(2)
        }
        print("Administrator token stored in the Mac app's encrypted local vault.")
    }
}
