"""urlopen for a request that carries a key.

urllib follows a redirect with the headers of the first request, the
Authorization header among them, wherever the redirect points: a server
that answers 302 to another host hands that host the key. Here the key
stays with the origin (scheme, host and port) it was meant for; a
redirect inside that origin keeps it.
"""
import urllib.parse
import urllib.request


def same_origin(a, b):
    pa, pb = urllib.parse.urlsplit(a), urllib.parse.urlsplit(b)
    return (pa.scheme, pa.netloc) == (pb.scheme, pb.netloc)


class _KeyStaysHome(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        new = super().redirect_request(req, fp, code, msg, headers, newurl)
        if new is not None and not same_origin(req.full_url, newurl):
            new.remove_header("Authorization")
        return new


def urlopen(request, *, timeout):
    """urllib.request.urlopen, with the key dropped from a redirect that
    leaves the request's origin (and gone for good: a redirect back does
    not get it again)."""
    return urllib.request.build_opener(_KeyStaysHome()).open(request, timeout=timeout)
