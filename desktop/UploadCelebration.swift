import SwiftUI
import AppKit

// UI-only de-duplication. Historical snapshots never start an animation.
struct UploadCelebrationGate {
    private var account=""
    private var seen=Set<String>()
    private var order=[String]()
    private var pending=Set<String>()
    mutating func observeAccount(_ next:String) {
        if !next.isEmpty && next != account { account=next; seen=[]; order=[]; pending=[] }
    }
    @discardableResult mutating func remember(_ id:String?) -> Bool {
        guard let id, !id.isEmpty, seen.insert(id).inserted else { return false }
        order.append(id)
        if order.count > 16384 { seen.remove(order.removeFirst()) }
        return true
    }
    mutating func observeSnapshot(_ rows:[[String:Any]]) {
        for row in rows {
            if row["state"] as? String == "uploaded" { remember(row["id"] as? String) }
            else if ["posting_uncertain","submitted_unconfirmed","upload_quarantined"].contains(row["state"] as? String ?? "") {
                markPending(row["id"] as? String)
            }
        }
    }
    private mutating func markPending(_ id:String?) {
        if let id, !id.isEmpty, pending.count < 16384 { pending.insert(id) }
    }
    mutating func confirmed(_ event:[String:Any]) -> Bool {
        let stage=event["stage"] as? String
        let id=event["request_id"] as? String
        if stage == "storage_response_uncertain" { markPending(id) }
        guard stage == "upload_acknowledged" ||
                (stage == "upload_readback" && event["result"] as? String == "uploaded" && pending.contains(id ?? "")) else { return false }
        pending.remove(id ?? "")
        return remember(id)
    }
}

enum CelebrationProfile {
    static let data=ProductContract.data["upload_celebration"] as! [String:Any]
    static let duration=Double(data["duration_ms"] as! Int)/1000
    static let fps=Double(data["fps"] as! Int)
    static let count=data["particles"] as! Int
    static let maximum=data["max_bursts"] as! Int
    static var testCanvasSize=CGSize.zero
    static func pose(_ i:Int,_ t:Double,_ size:CGSize) -> (Double,Double,Double,Double) {
        let x=(0.035+0.93*(Double(i)*0.61803398875).truncatingRemainder(dividingBy:1)+0.012*sin(t*8+Double(i)))*size.width
        let phase=((Double(i)*0.754877666).truncatingRemainder(dividingBy:1)+t*(0.85+Double(i % 5)*0.11)).truncatingRemainder(dividingBy:1)
        return (x,(phase*1.12-0.06)*size.height,Double(i*37)+t*420,0.9*max(0,min(1,t/0.05,(1-t)/0.15)))
    }
    static let colors=(data["colors"] as! [String]).map { hex -> Color in
        let value=UInt32(hex.dropFirst(),radix:16)!
        return Color(red:Double((value>>16)&255)/255,green:Double((value>>8)&255)/255,blue:Double(value&255)/255)
    }
}

struct UploadConfettiView: View {
    let serial:Int
    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    @State private var starts=[Date]()
    @State private var observedSerial=0
    private var motionAllowed:Bool { !reduceMotion && !NSWorkspace.shared.accessibilityDisplayShouldReduceMotion }
    var body: some View {
        Group {
            if motionAllowed && !starts.isEmpty {
                TimelineView(.animation(minimumInterval:1/CelebrationProfile.fps)) { timeline in
                    Canvas { context,size in
                        if CommandLine.arguments.contains("--self-test") { CelebrationProfile.testCanvasSize=size }
                        for start in starts {
                            let t=min(1,max(0,timeline.date.timeIntervalSince(start)/CelebrationProfile.duration))
                            for i in 0..<CelebrationProfile.count {
                                let (x,y,angle,opacity)=CelebrationProfile.pose(i,t,size)
                                var particle=context
                                particle.opacity=opacity
                                particle.translateBy(x:x,y:y)
                                particle.rotate(by:.degrees(angle))
                                particle.fill(Path(roundedRect:CGRect(x:-2,y:-3.5,width:4,height:7),cornerRadius:0.7),
                                              with:.color(CelebrationProfile.colors[i % CelebrationProfile.colors.count]))
                            }
                        }
                    }
                }
            }
        }
        .frame(maxWidth:.infinity,maxHeight:.infinity)
        .clipped().allowsHitTesting(false).accessibilityHidden(true)
        .onAppear { observedSerial=serial }
        .onDisappear { starts=[] }
        .onChange(of:reduceMotion) { _,_ in starts=[] }
        .task(id:serial) {
            guard serial != observedSerial else { return }
            let count=min(CelebrationProfile.maximum,max(0,serial-observedSerial))
            observedSerial=serial
            guard motionAllowed, count > 0 else { starts=[]; return }
            let now=Date()
            starts=Array((starts.filter { now.timeIntervalSince($0)<CelebrationProfile.duration } +
                          Array(repeating:now,count:count)).suffix(CelebrationProfile.maximum))
            do { try await Task.sleep(for:.seconds(CelebrationProfile.duration)) }
            catch { return }
            starts=[] // Remove TimelineView entirely: no idle frame timer.
        }
    }
}
