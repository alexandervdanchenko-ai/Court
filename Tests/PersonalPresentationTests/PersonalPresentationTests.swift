import XCTest
import PersonalPresentation

final class PersonalPresentationTests: XCTestCase {
    private typealias S = PersonalPresentationState
    private typealias T = PersonalPresentationState.AccessTimes

    private func check(_ actual:S,_ expected:S,_ label:String,
                       file:StaticString=#filePath,line:UInt=#line) {
        XCTAssertEqual(actual,expected,label,file:file,line:line)
        XCTAssertEqual(actual.mayShowAccess,expected == .confirmedEmpty || expected == .confirmedSnapshot,label,file:file,line:line)
        XCTAssertEqual(actual.mayShowSnapshot,expected == .confirmedSnapshot,label,file:file,line:line)
    }

    private func state(foreground:Bool=true,configured:Bool=true,transition:Bool=false,
                       loading:Bool=false,paired:Bool=true,checked:Bool=true,warning:Bool=false,
                       access:T?=T(checkedAt:1_000, subscriptionUntil:2_000, accessUntil:1_100),
                       snapshot:Bool=true,now:Int64=1_020) -> S {
        S.reduce(foreground:foreground,configured:configured,transitionPending:transition,
                 loading:loading,paired:paired,checked:checked,hasWarning:warning,
                 access:access,hasSnapshot:snapshot,now:now)
    }

    func testValidatedSnapshot() {
        check(state(),.confirmedSnapshot,"validated snapshot")
    }

    func testValidatedEmpty() {
        check(state(snapshot:false),.confirmedEmpty,"validated no snapshot")
    }

    func testBackgroundHides() {
        check(state(foreground:false),.inactive,"background hides stale values")
    }

    func testUnconfiguredHides() {
        check(state(configured:false),.unconfigured,"unconfigured hides stale values")
    }

    func testPendingTransitionHides() {
        check(state(transition:true),.transitionPending,"pending replacement hides stale values")
    }

    func testPendingTransitionBeforeLoading() {
        check(state(transition:true,loading:true),.transitionPending,"pending transition before load")
    }

    func testRefreshHides() {
        check(state(loading:true),.checking,"refresh hides stale values")
    }

    func testUncertainAuthorizationHides() {
        check(state(warning:true),.unconfirmed,"uncertain or failed authorization")
    }

    func testNoLocalPair() {
        check(state(paired:false,checked:false,access:nil,snapshot:false),.unpaired,"no local pair")
    }

    func testContradictoryInputs() {
        check(state(paired:false),.unconfirmed,"contradictory inputs")
    }

    func testLocalPairDoesNotAuthorize() {
        check(state(checked:false),.unconfirmed,"local pair cannot confer access")
    }

    func testMissingAccess() {
        check(state(access:nil),.unconfirmed,"checked without access")
    }

    func testExpiryBoundary() {
        check(state(now:1_100),.expired,"expiry boundary")
    }

    func testExpiredCachedSnapshot() {
        check(state(now:1_101),.expired,"expired even with cached snapshot")
    }

    func testInvalidTime() {
        check(state(now:0),.unconfirmed,"invalid time")
    }

    func testAccessBeyondSubscription() {
        check(state(access:T(checkedAt:1_000,subscriptionUntil:1_050,accessUntil:1_100)),.unconfirmed,"access exceeds subscription")
    }

    func testNonpositiveLease() {
        check(state(access:T(checkedAt:1_000,subscriptionUntil:2_000,accessUntil:1_000)),.unconfirmed,"nonpositive lease")
    }

    func testInvalidTimestamp() {
        check(state(access:T(checkedAt:-1,subscriptionUntil:2_000,accessUntil:1_100)),.unconfirmed,"invalid timestamp")
    }

    func testFutureClockBeyondTolerance() {
        check(state(access:T(checkedAt:1_321,subscriptionUntil:2_000,accessUntil:1_500)),.unconfirmed,"future clock beyond protocol tolerance")
    }

    func testStaleCheck() {
        check(state(access:T(checkedAt:1_000,subscriptionUntil:2_000,accessUntil:1_800),now:1_361),.unconfirmed,"stale check")
    }

    func testOverlongLease() {
        check(state(access:T(checkedAt:1_000,subscriptionUntil:4_000_000,accessUntil:4_000_000)),.unconfirmed,"overlong lease")
    }

    func testExtremeTimestamp() {
        check(state(access:T(checkedAt:Int64.max-10,subscriptionUntil:Int64.max,accessUntil:Int64.max),now:1),.unconfirmed,"extreme timestamp no overflow")
    }

    func testExhaustiveFlags() {
        for mask in 0..<256 {
            let foreground=(mask & 1) != 0, configured=(mask & 2) != 0
            let transition=(mask & 4) != 0, loading=(mask & 8) != 0
            let paired=(mask & 16) != 0, checked=(mask & 32) != 0
            let warning=(mask & 64) != 0, snapshot=(mask & 128) != 0
            let actual=state(foreground:foreground,configured:configured,transition:transition,
                             loading:loading,paired:paired,checked:checked,warning:warning,snapshot:snapshot)
            let permitted=foreground && configured && !transition && !loading && paired && checked && !warning
            XCTAssertEqual(actual.mayShowAccess,permitted,"exhaustive access flags, mask=\(mask)")
            XCTAssertEqual(actual.mayShowSnapshot,permitted && snapshot,"exhaustive snapshot flags, mask=\(mask)")
        }
    }
}
