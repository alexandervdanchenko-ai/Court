/// Pure presentation policy. It never authenticates, stores credentials, performs
/// networking or interprets a denial as proof of replacement or revocation.
/// Positive presentation requires the current reader's already-validated access,
/// not a remembered pairing, optimistic UI state or a local clock alone.
public enum PersonalPresentationState: Equatable {
    case inactive, unconfigured, transitionPending, checking, unpaired
    case unconfirmed, expired, confirmedEmpty, confirmedSnapshot

    public var mayShowAccess: Bool {
        self == .confirmedEmpty || self == .confirmedSnapshot
    }
    public var mayShowSnapshot: Bool { self == .confirmedSnapshot }

    public struct AccessTimes: Equatable {
        public let checkedAt: Int64
        public let subscriptionUntil: Int64
        public let accessUntil: Int64

        public init(checkedAt: Int64, subscriptionUntil: Int64, accessUntil: Int64) {
            self.checkedAt = checkedAt
            self.subscriptionUntil = subscriptionUntil
            self.accessUntil = accessUntil
        }
    }

    /// The caller supplies only nonsecret observations from the current reader.
    /// A pending connection change is not a confirmed independent phone identity.
    public static func reduce(
        foreground: Bool, configured: Bool, transitionPending: Bool,
        loading: Bool, paired: Bool, checked: Bool, hasWarning: Bool,
        access: AccessTimes?, hasSnapshot: Bool, now: Int64
    ) -> Self {
        guard foreground else { return .inactive }
        guard configured else { return .unconfigured }
        guard !transitionPending else { return .transitionPending }
        guard !loading else { return .checking }
        guard !hasWarning else { return .unconfirmed }
        guard paired else {
            // Contradictory inputs must not be presented as a fresh connection.
            return checked || access != nil || hasSnapshot ? .unconfirmed : .unpaired
        }
        guard checked, let access = access, now > 0, access.checkedAt > 0,
              access.accessUntil > access.checkedAt,
              access.accessUntil <= access.subscriptionUntil,
              access.accessUntil - access.checkedAt <= 31 * 86400
        else { return .unconfirmed }
        // Positive time fields make these differences safe even at Int64 bounds.
        guard access.accessUntil > now else { return .expired }
        // The protocol accepts up to five minutes of clock skew and the reader
        // separately bounds its authenticated foreground lease to one minute.
        guard access.checkedAt - now <= 300, now - access.checkedAt <= 360
        else { return .unconfirmed }
        return hasSnapshot ? .confirmedSnapshot : .confirmedEmpty
    }
}
