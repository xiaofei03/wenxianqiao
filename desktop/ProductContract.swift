import Foundation
import SwiftUI
import AppKit

enum ProductContract {
    static let data: [String:Any] = {
        guard let url=Bundle.main.url(forResource:"product_contract",withExtension:"json"),
              let raw=try? Data(contentsOf:url),
              let object=try? JSONSerialization.jsonObject(with:raw) as? [String:Any],
              object["schema_version"] as? Int == 1 else {
            fatalError("安装包缺少共同产品契约，请重新安装完整候选包")
        }
        return object
    }()
    static let defaults=data["defaults"] as! [String:Any]
    static let release=data["release"] as! [String:Any]
    static let colors=data["colors"] as! [String:String]
    static let tokens=data["design_tokens"] as! [String:Any]
    static let minimum=data["minimum_client_size"] as! [Double]
    static let standard=data["standard_client_size"] as! [Double]
    static func integer(_ key:String)->Int { defaults[key] as! Int }
    static func flag(_ key:String)->Bool { defaults[key] as! Bool }
    static func label(_ key:String)->String { (data["labels"] as! [String:String])[key]! }
    static func state(_ key:String)->String? { (data["state_labels"] as! [String:String])[key] }
    static func reason(_ key:String)->String? { (data["reason_labels"] as! [String:String])[key] }
    static func color(_ key:String)->Color {
        Color(nsColor:NSColor(name:nil) { appearance in
            let dark=appearance.bestMatch(from:[.aqua,.darkAqua]) == .darkAqua
            let overrides=data["dark_colors"] as! [String:String]
            let hex=(dark ? overrides[key] : nil) ?? colors[key]!
            let value=UInt32(hex.dropFirst(),radix:16)!
            return NSColor(srgbRed:Double((value>>16)&255)/255,
                           green:Double((value>>8)&255)/255,blue:Double(value&255)/255,alpha:1)
        })
    }
}
