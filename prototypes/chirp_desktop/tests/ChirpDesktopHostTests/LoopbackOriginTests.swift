import Foundation
import Testing

@testable import ChirpDesktopHost

@Test func allowsOnlyTheConfiguredOrigin() throws {
    let start = try #require(URL(string: "http://127.0.0.1:8000/"))
    let origin = try #require(LoopbackOrigin(start))

    #expect(origin.contains(URL(string: "http://127.0.0.1:8000/another?q=value#fragment")))
    #expect(!origin.contains(URL(string: "https://127.0.0.1:8000/")))
    #expect(!origin.contains(URL(string: "http://127.0.0.1:8001/")))
    #expect(!origin.contains(URL(string: "http://[::1]:8000/")))
    #expect(!origin.contains(URL(string: "http://user@127.0.0.1:8000/")))
    #expect(!origin.contains(URL(string: "file:///tmp/desktop.html")))
}

@Test func handlesIPv6AndDefaultPorts() throws {
    let start = try #require(URL(string: "https://[::1]/"))
    let origin = try #require(LoopbackOrigin(start))

    #expect(origin.contains(URL(string: "https://[::1]:443/")))
    #expect(!origin.contains(URL(string: "https://[::1]:444/")))
}

@Test(arguments: [
    "http://localhost:8000/",
    "http://0.0.0.0:8000/",
    "http://127.0.0.1.example.com:8000/",
    "http://127.0.0.1@remote.example:8000/",
    "http://@127.0.0.1:8000/",
    "http://user:password@127.0.0.1:8000/",
    "http://127.0.0.1:0/",
    "http://127.0.0.1:65536/",
    "ftp://127.0.0.1/",
    "file:///tmp/desktop.html",
    "/relative/path",
])
func rejectsInvalidLaunchURL(rawURL: String) throws {
    let url = try #require(URL(string: rawURL))
    #expect(LoopbackOrigin(url) == nil)
}
