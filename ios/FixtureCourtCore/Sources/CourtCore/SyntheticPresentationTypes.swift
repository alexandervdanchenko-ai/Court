import Foundation

// Deliberate test doubles. These are not the product DTO, decoder, parser or agenda.
public struct PersonalReaderCase {
    public let number: String
    public let court_name: String
    public let instance: String
    public let next_hearing: String

    public init(number: String, court_name: String, instance: String, next_hearing: String) {
        self.number = number
        self.court_name = court_name
        self.instance = instance
        self.next_hearing = next_hearing
    }
}

// This fixture admits only empty, whitespace and explicitly unparseable strings.
// Returning nil is a stipulated fixture input, never a product-parser test.
public struct PersonalHearingDate {
    public let date: Date
    public let hasKnownTime: Bool

    public static func parse(_ raw: String) -> PersonalHearingDate? {
        switch raw {
        case "", " \t\n\u{00a0}", "SYNTHETIC_UNPARSEABLE":
            return nil
        default:
            preconditionFailure("SYNTHETIC_UNEXPECTED_HEARING_INPUT")
        }
    }
}

// Compile-only signatures for unused valid-date branches of the exact view.
public enum PersonalAgenda {
    public enum Relation: Equatable { case past, other }

    public static func dayRelation(_ date: Date, relativeTo reference: Date) -> Relation {
        preconditionFailure("SYNTHETIC_UNEXPECTED_AGENDA")
    }
    public static func dateText(_ date: Date) -> String {
        preconditionFailure("SYNTHETIC_UNEXPECTED_AGENDA")
    }
    public static func timeText(_ date: Date) -> String {
        preconditionFailure("SYNTHETIC_UNEXPECTED_AGENDA")
    }
}

// Compile-only signatures for unused helpers in the exact CourtDesign.swift.
public enum DateParse {
    public static func hasKnownTime(_ raw: String?) -> Bool {
        preconditionFailure("SYNTHETIC_UNEXPECTED_DATE_PARSE")
    }
    public static func ru(_ date: Date, time: Bool = true) -> String {
        preconditionFailure("SYNTHETIC_UNEXPECTED_DATE_PARSE")
    }
}

public enum Snapshot {
    public struct Case {
        public var hearingDate: Date? { preconditionFailure("SYNTHETIC_UNEXPECTED_SNAPSHOT") }
        public var next_hearing: String? { preconditionFailure("SYNTHETIC_UNEXPECTED_SNAPSHOT") }
        public var shortNumber: String { preconditionFailure("SYNTHETIC_UNEXPECTED_SNAPSHOT") }
        public var court: String? { preconditionFailure("SYNTHETIC_UNEXPECTED_SNAPSHOT") }
        public var last_checked: String? { preconditionFailure("SYNTHETIC_UNEXPECTED_SNAPSHOT") }
        public var check_status: String? { preconditionFailure("SYNTHETIC_UNEXPECTED_SNAPSHOT") }
    }
}
