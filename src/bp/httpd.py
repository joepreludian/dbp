"""The HTTP server class both of bp's listeners are built on."""

from __future__ import annotations

import socketserver
from http.server import ThreadingHTTPServer


class NoLookupHTTPServer(ThreadingHTTPServer):
    """A ThreadingHTTPServer that binds without asking a resolver for its name."""

    def server_bind(self) -> None:
        # The standard library's HTTPServer.server_bind binds and then fills
        # server_name with socket.getfqdn(host): a reverse DNS lookup of the
        # bind address, made between bind() and listen(). Where the resolver is
        # slow to answer for 127.0.0.1 (GitHub's macOS runners are one such
        # place) every start sits there, bound but not listening. Only the CGI
        # handler reads server_name and bp does not use it, so record the
        # address as bound and never ask for a name.
        socketserver.TCPServer.server_bind(self)
        self.server_name, self.server_port = self.server_address[:2]
