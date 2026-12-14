import Foundation

/// Why the computer could not be reached, in words that say what to do.
func connectionProblem(_ error: Error) -> String {
    let e = error as NSError
    guard e.domain == NSURLErrorDomain else { return e.localizedDescription }
    switch e.code {
    case NSURLErrorTimedOut:
        return "nem válaszol (időtúllépés). Egy hálózaton van a telefon és a gép, illetve be van kapcsolva a VPN?"
    case NSURLErrorCannotConnectToHost:
        return "a gép elutasította. Fut a program, és be van kapcsolva a telefonos elérés? A cím portja a QR-kódé legyen."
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
