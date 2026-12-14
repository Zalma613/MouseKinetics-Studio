import Foundation

/// Why the computer could not be reached, in words that say what to do.
func connectionProblem(_ error: Error) -> String {
    let e = error as NSError
    guard e.domain == NSURLErrorDomain else { return e.localizedDescription }
    switch e.code {
    case NSURLErrorTimedOut:
        return "nem válaszol. Egy hálózaton van a telefon és a gép? A VPN zavarhat."
    case NSURLErrorCannotConnectToHost:
        return "a gép elutasította. Fut a program, be van kapcsolva a telefonos elérés, és a QR-kód portját adtad meg?"
    case NSURLErrorCannotFindHost, NSURLErrorDNSLookupFailed:
        return "nincs ilyen cím. Olvasd be újra a QR-kódot."
    case NSURLErrorNotConnectedToInternet, NSURLErrorNetworkConnectionLost:
        return "nincs út a géphez. Wi-Fi / VPN, és Beállítások > MouseKinetics Studio > Helyi hálózat."
    case NSURLErrorSecureConnectionFailed, NSURLErrorServerCertificateUntrusted, NSURLErrorServerCertificateHasUnknownRoot,
         NSURLErrorServerCertificateHasBadDate, NSURLErrorServerCertificateNotYetValid, NSURLErrorAppTransportSecurityRequiresSecureConnection:
        return "a biztonságos kapcsolat nem jött létre. A Telefonkamera rész QR-kódját olvasd be (kód \(e.code))."
    default:
        return "\(e.localizedDescription) (kód \(e.code))"
    }
}
