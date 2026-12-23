import AVFoundation
import SwiftUI
import UIKit
import UniformTypeIdentifiers

#if !COURTMON_PERSONAL_MOBILE
/// Выбор папки в приложении «Файлы» (OneDrive подключается к «Файлам» после установки приложения OneDrive).
struct FolderPicker: UIViewControllerRepresentable {
    var onPick: (URL) -> Void

    func makeUIViewController(context: Context) -> UIDocumentPickerViewController {
        let vc = UIDocumentPickerViewController(forOpeningContentTypes: [.folder], asCopy: false)
        vc.delegate = context.coordinator
        vc.allowsMultipleSelection = false
        return vc
    }

    func updateUIViewController(_ vc: UIDocumentPickerViewController, context: Context) {}

    func makeCoordinator() -> Coordinator { Coordinator(onPick: onPick) }

    final class Coordinator: NSObject, UIDocumentPickerDelegate {
        let onPick: (URL) -> Void
        init(onPick: @escaping (URL) -> Void) { self.onPick = onPick }
        func documentPicker(_ controller: UIDocumentPickerViewController, didPickDocumentsAt urls: [URL]) {
            if let u = urls.first { onPick(u) }
        }
    }
}

#endif

#if COURTMON_PERSONAL_MOBILE
/// Commercial pairing-only scanner. The view requests permission before
/// presenting this controller. Start and stop are serialized even if dismissed
/// while the camera is starting.
struct QRScannerView: UIViewControllerRepresentable {
    var onCode: (String) -> Void

    func makeUIViewController(context: Context) -> ScannerController {
        let c=ScannerController()
        c.onCode=onCode
        return c
    }

    func updateUIViewController(_ vc:ScannerController,context:Context) {}

    static func dismantleUIViewController(_ vc:ScannerController,coordinator:()) {
        vc.close()
    }

    final class ScannerController:UIViewController, AVCaptureMetadataOutputObjectsDelegate {
        var onCode:((String) -> Void)?
        private let session=AVCaptureSession()
        private let sessionQueue=DispatchQueue(label:"ru.danchenko.courtmonitor.personal.qr-camera")
        private var preview:AVCaptureVideoPreviewLayer?
        private var ready=false
        private var visible=false
        private var done=false

        override func viewDidLoad() {
            super.viewDidLoad()
            view.backgroundColor = .black
            guard AVCaptureDevice.authorizationStatus(for:.video) == .authorized,
                  let device=AVCaptureDevice.default(for:.video),
                  let input=try? AVCaptureDeviceInput(device:device),
                  session.canAddInput(input) else {
                showUnavailable()
                return
            }
            session.addInput(input)
            let output=AVCaptureMetadataOutput()
            guard session.canAddOutput(output) else {
                showUnavailable()
                return
            }
            session.addOutput(output)
            guard output.availableMetadataObjectTypes.contains(.qr) else {
                showUnavailable()
                return
            }
            output.setMetadataObjectsDelegate(self,queue:.main)
            output.metadataObjectTypes=[.qr]
            let layer=AVCaptureVideoPreviewLayer(session:session)
            layer.frame=view.bounds
            layer.videoGravity = .resizeAspectFill
            view.layer.addSublayer(layer)
            preview=layer
            ready=true
        }

        private func showUnavailable() {
            let label=UILabel()
            label.text="Камера или чтение QR недоступны. Введите код вручную."
            label.textColor = .white
            label.numberOfLines=0
            label.font=UIFont.preferredFont(forTextStyle:.body)
            label.adjustsFontForContentSizeCategory=true
            label.translatesAutoresizingMaskIntoConstraints=false
            view.addSubview(label)
            NSLayoutConstraint.activate([
                label.leadingAnchor.constraint(equalTo:view.layoutMarginsGuide.leadingAnchor),
                label.trailingAnchor.constraint(equalTo:view.layoutMarginsGuide.trailingAnchor),
                label.centerYAnchor.constraint(equalTo:view.centerYAnchor),
            ])
        }

        override func viewDidLayoutSubviews() {
            super.viewDidLayoutSubviews()
            preview?.frame=view.bounds
        }

        override func viewDidAppear(_ animated:Bool) {
            super.viewDidAppear(animated)
            guard ready,!done else { return }
            visible=true
            sessionQueue.async { [session] in
                if !session.isRunning { session.startRunning() }
            }
        }

        override func viewWillDisappear(_ animated:Bool) {
            super.viewWillDisappear(animated)
            close()
        }

        func close() {
            visible=false
            sessionQueue.async { [session] in
                if session.isRunning { session.stopRunning() }
            }
        }

        func metadataOutput(_ output:AVCaptureMetadataOutput,didOutput objects:[AVMetadataObject],from connection:AVCaptureConnection) {
            guard visible,!done,let object=objects.first as? AVMetadataMachineReadableCodeObject,
                  object.type == .qr,let value=object.stringValue else { return }
            done=true
            close()
            onCode?(value)
        }
    }
}

#else
/// Сканер QR-кода камерой.
struct QRScannerView: UIViewControllerRepresentable {
    var onCode: (String) -> Void

    func makeUIViewController(context: Context) -> ScannerController {
        let c = ScannerController()
        c.onCode = onCode
        return c
    }

    func updateUIViewController(_ vc: ScannerController, context: Context) {}

    final class ScannerController: UIViewController, AVCaptureMetadataOutputObjectsDelegate {
        var onCode: ((String) -> Void)?
        private let session = AVCaptureSession()
        private var done = false

        override func viewDidLoad() {
            super.viewDidLoad()
            view.backgroundColor = .black
            guard let device = AVCaptureDevice.default(for: .video),
                  let input = try? AVCaptureDeviceInput(device: device), session.canAddInput(input) else {
                let l = UILabel()
                l.text = "Камера недоступна. Вставьте код вручную."
                l.textColor = .white
                l.numberOfLines = 0
                l.frame = view.bounds.insetBy(dx: 24, dy: 24)
                view.addSubview(l)
                return
            }
            session.addInput(input)
            let out = AVCaptureMetadataOutput()
            if session.canAddOutput(out) {
                session.addOutput(out)
                out.setMetadataObjectsDelegate(self, queue: .main)
                out.metadataObjectTypes = [.qr]
            }
            let layer = AVCaptureVideoPreviewLayer(session: session)
            layer.frame = view.bounds
            layer.videoGravity = .resizeAspectFill
            view.layer.addSublayer(layer)
            DispatchQueue.global(qos: .userInitiated).async { [session] in session.startRunning() }
        }

        override func viewWillDisappear(_ animated: Bool) {
            super.viewWillDisappear(animated)
            if session.isRunning { session.stopRunning() }
        }

        func metadataOutput(_ output: AVCaptureMetadataOutput, didOutput objects: [AVMetadataObject], from connection: AVCaptureConnection) {
            guard !done, let o = objects.first as? AVMetadataMachineReadableCodeObject, let s = o.stringValue else { return }
            done = true
            session.stopRunning()
            onCode?(s)
        }
    }
}
#endif
