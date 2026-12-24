"""
secure.py - one way to check web certificates that works in the packed app on every system.

A packed Python app can't always find the certificates its own OpenSSL expects (on a Mac they are
looked for inside a Python.framework the user doesn't have), so secure sites would fail. truststore
asks the system itself, as a browser does: Keychain on macOS, the certificate store on Windows,
and the system bundle on Linux. It comes with the anthropic package.
"""

import ssl

_context = None


def context():
    """An SSL context that checks certificates against the system's own trust store."""
    global _context
    if _context is None:
        try:
            import truststore
            _context = truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        except Exception:  # truststore needs Python 3.10+ and a system store; fall back to OpenSSL's
            _context = ssl.create_default_context()
    return _context
