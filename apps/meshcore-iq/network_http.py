"""HTTP client with certificate verification and no TLS key log."""
from functools import lru_cache
import ssl
from urllib.request import HTTPSHandler, build_opener


@lru_cache(maxsize=1)
def _opener():
    # urllib initializes HTTPS even when the first request uses plain HTTP.
    # create_default_context also opens SSLKEYLOGFILE when it is set.
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.load_default_certs()
    return build_opener(HTTPSHandler(context=context))


def urlopen(request, *, timeout):
    return _opener().open(request, timeout=timeout)
