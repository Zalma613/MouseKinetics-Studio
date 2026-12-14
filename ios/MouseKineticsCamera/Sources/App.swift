import SwiftUI

@main
struct MouseKineticsCameraApp: App {
    @StateObject private var camera = CameraController()

    var body: some Scene {
        WindowGroup {
            ContentView()
                .environmentObject(camera)
                .preferredColorScheme(.dark)
                .statusBarHidden(true)
                .onAppear {
                    UIApplication.shared.isIdleTimerDisabled = true
                    camera.start()  // the camera and the connection run whichever tab is shown
                }  // the screen stays awake while filming
        }
    }
}
