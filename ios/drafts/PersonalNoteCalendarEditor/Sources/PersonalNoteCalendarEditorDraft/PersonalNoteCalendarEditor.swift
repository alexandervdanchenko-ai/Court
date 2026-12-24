#if os(iOS) && canImport(EventKitUI)
import Foundation
import UIKit
import EventKit
import EventKitUI
import PersonalNoteCalendarDraft

/// The system editor's explicit user action, not a calendar lookup or proof
/// of the final event fields. The owner never reads the dismissed event.
public enum PersonalNoteCalendarEditorOutcome: Equatable {
    case userSelectedSave, userCancelled, ownerRequestedCancel, unconfirmed
}

/// Isolated iOS17+ editor-only adapter. Not wired to any app or preview.
/// The app owner retains this single instance while its editor is visible,
/// cancels on background, note revision/deletion, or abandoning the flow.
@available(iOS 17.0, *)
@MainActor
public final class PersonalNoteCalendarEditor: NSObject, EKEventEditViewDelegate {
    private struct Active {
        let editor:EKEventEditViewController
        let store:EKEventStore  // retain native objects through dismissal
        let outcome:(PersonalNoteCalendarEditorOutcome)->Void
    }
    private var active:Active?
    private var preparing=false
    private var preparationCancelled=false
    private var finishing=false

    /// A true return means the presentation was requested, NOT saved.
    /// The approved preview is transient and must be cleared by its owner.
    public func present(from host:UIViewController,selectedID:String,selectedVersion:Int64,
                        approvedPreview:PersonalNoteCalendarIntent,includeBody:Bool=false,
                        previewedAllDayZoneID:String?=nil,explicitUserTap:Bool,
                        resolveCurrent:(String)->SelectedPersonalNote?,
                        outcome:@escaping (PersonalNoteCalendarEditorOutcome)->Void) -> Bool {
        guard explicitUserTap,!preparing,!finishing,active==nil,canPresent(host) else { return false }
        preparing=true
        preparationCancelled=false
        defer { preparing=false; preparationCancelled=false }
        // Re-read the current saved record synchronously, compare exactly to
        // the approved preview and reject revisions/deletion/changed consent.
        guard let current=resolveCurrent(selectedID),
              let intent=PersonalNoteCalendarIntent.project(current,selectedID:selectedID,
                                                              selectedVersion:selectedVersion,includeBody:includeBody),
              intent==approvedPreview else { return false }
        let systemZone=TimeZone.current
        if case .allDay = intent.timing {
            guard previewedAllDayZoneID==systemZone.identifier else { return false }
        }
        guard !preparationCancelled,let values=intent.editorValues(allDayZone:systemZone),canPresent(host) else { return false }

        // Apple's out-of-process UI on iOS 17+ permits editor-only creation
        // without requesting calendar access. Populate only approved values.
        let store=EKEventStore()
        let event=EKEvent(eventStore:store)
        event.title=values.title
        event.startDate=values.start
        event.endDate=values.end
        event.isAllDay=values.isAllDay
        event.timeZone=values.timeZone
        event.notes=values.body
        let editor=EKEventEditViewController()
        editor.eventStore=store
        editor.event=event
        editor.editViewDelegate=self
        editor.isModalInPresentation=true
        active=Active(editor:editor,store:store,outcome:outcome)
        host.present(editor,animated:true)
        return true
    }

    private func canPresent(_ host:UIViewController) -> Bool {
        host.viewIfLoaded?.window?.windowScene?.activationState == .foregroundActive &&
        host.presentedViewController==nil && !host.isBeingPresented && !host.isBeingDismissed &&
        host.transitionCoordinator==nil
    }

    /// Call on explicit abandonment/background/revision. Apple's cancel
    /// discards edits and does not send the editor delegate callback.
    public func cancelForLifecycleChange() {
        if preparing { preparationCancelled=true }
        guard !finishing,let current=active else { return }
        finish(current.editor,result:.ownerRequestedCancel,cancelEditing:true)
    }

    public func eventEditViewController(_ controller:EKEventEditViewController,
                                        didCompleteWith action:EKEventEditViewAction) {
        switch action {
        case .saved: finish(controller,result:.userSelectedSave)
        case .canceled: finish(controller,result:.userCancelled)
        case .deleted: finish(controller,result:.unconfirmed)
        @unknown default: finish(controller,result:.unconfirmed)
        }
    }

    private func finish(_ controller:EKEventEditViewController,result:PersonalNoteCalendarEditorOutcome,cancelEditing:Bool=false) {
        guard !finishing,let current=active,current.editor===controller else { return }
        finishing=true
        controller.editViewDelegate=nil
        if cancelEditing { controller.cancelEditing() }
        let done:()->Void = { [weak self] in
            guard let self=self,self.active?.editor===controller else { return }
            self.active=nil
            self.finishing=false
            current.outcome(result)
        }
        if controller.presentingViewController != nil {
            controller.dismiss(animated:true,completion:done)
        } else {
            done()
        }
    }
}
#endif
