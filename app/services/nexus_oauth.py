"""
Nexus Mods OAuth 2.0 + PKCE authentication for desktop apps.

Spins up a temporary localhost HTTP server to capture the authorization
callback, exchanges the code for JWT tokens, and provides token refresh.
"""

import base64
import hashlib
import html
import json
import os
import socket
import sys
import threading
import time
import uuid
import webbrowser
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from urllib.parse import urlencode, urlparse, parse_qs
import urllib.request
import urllib.error


def _read_version() -> str:
    if getattr(sys, 'frozen', False):
        base = sys._MEIPASS
    else:
        base = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    try:
        with open(os.path.join(base, "VERSION"), "r", encoding="utf-8") as f:
            return f.read().strip()
    except FileNotFoundError:
        return "2.0.0"


USER_AGENT = f"FromSoftModManager/{_read_version()}"

# ── Nexus OAuth endpoints ────────────────────────────────────────
NEXUS_AUTH_URL = "https://users.nexusmods.com/oauth/authorize"
NEXUS_TOKEN_URL = "https://users.nexusmods.com/oauth/token"
CLIENT_ID = "fromsoft_mod_manager"
# Preferred callback port (the one registered with Nexus). If another program
# already holds it, we fall back to an OS-assigned free port; loopback redirect
# URIs may use any port per RFC 8252 section 7.3.
REDIRECT_PORT = 9876


def _redirect_uri(port: int) -> str:
    return f"http://127.0.0.1:{port}/callback"


REDIRECT_URI = _redirect_uri(REDIRECT_PORT)

# RSA public key for JWT verification (from Nexus docs)
NEXUS_PUBLIC_KEY = (
    "-----BEGIN PUBLIC KEY-----\n"
    "MIGfMA0GCSqGSIb3DQEBAQUAA4GNADCBiQKBgQDhKHxCWOeUy38S3UOBOB11SNd/\n"
    "wyL9TVvzxePkEsZb4fEVGp0U5MEcDcJgXUo/fZOYTUFMX7ipvCC7sbsyKpJ0xZ/M\n"
    "l5zXMBcI03gu6p1TvG+eL0xEk6X8LD+t+GbzH9EY58bZ8kOLEx4lbAX3fNYhMhbh\n"
    "HJra9ZVW2QdgHoDV6wIDAQAB\n"
    "-----END PUBLIC KEY-----"
)


# ── PKCE helpers ─────────────────────────────────────────────────

def _generate_code_verifier() -> str:
    """Generate a cryptographically random code verifier (43+ chars)."""
    return base64.urlsafe_b64encode(os.urandom(43)).rstrip(b"=").decode("ascii")


def _generate_code_challenge(verifier: str) -> str:
    """SHA-256 hash of the verifier, base64url-encoded (no padding)."""
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")


# ── JWT decode (minimal, no external dependency) ─────────────────

def _b64url_decode(s: str) -> bytes:
    """Decode base64url without padding."""
    s += "=" * (4 - len(s) % 4)
    return base64.urlsafe_b64decode(s)


def decode_jwt_payload(token: str) -> dict:
    """Decode the JWT payload without verification (user info extraction).

    We trust the token because it came directly from the Nexus token endpoint
    over HTTPS. Full RSA verification can be added later if needed.
    """
    parts = token.split(".")
    if len(parts) != 3:
        return {}
    try:
        payload = _b64url_decode(parts[1])
        return json.loads(payload)
    except Exception:
        return {}


def extract_user_info(access_token: str) -> dict:
    """Extract user info from a Nexus OAuth JWT access token."""
    payload = decode_jwt_payload(access_token)
    user = payload.get("user", {})
    roles = user.get("membership_roles", [])
    return {
        "name": user.get("username", ""),
        "is_premium": "premium" in roles or "lifetimepremium" in roles,
        "is_supporter": "supporter" in roles,
        "profile_url": "",  # Not available in JWT; fetched separately if needed
    }


# ── Token exchange & refresh ─────────────────────────────────────

def exchange_code_for_tokens(
    code: str, code_verifier: str, redirect_uri: str = REDIRECT_URI
) -> dict:
    """Exchange an authorization code for access + refresh tokens.

    redirect_uri must match the one sent in the authorize request.

    Returns:
        {"access_token", "refresh_token", "expires_in", "token_type"}
        or {"error": "..."} on failure.
    """
    body = urlencode({
        "grant_type": "authorization_code",
        "client_id": CLIENT_ID,
        "redirect_uri": redirect_uri,
        "code": code,
        "code_verifier": code_verifier,
        "scope": "",
    }).encode("utf-8")

    req = urllib.request.Request(
        NEXUS_TOKEN_URL,
        data=body,
        headers={
            "Content-Type": "application/x-www-form-urlencoded",
            "User-Agent": USER_AGENT,
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            data = json.loads(resp.read().decode())
            data["expires_at"] = int(time.time()) + data.get("expires_in", 3600)
            return data
    except urllib.error.HTTPError as e:
        try:
            err_body = e.read().decode()
        except Exception:
            err_body = ""
        return {"error": f"Token exchange failed (HTTP {e.code}): {err_body}"}
    except Exception as e:
        return {"error": f"Token exchange failed: {e}"}


def refresh_access_token(refresh_token: str) -> dict:
    """Use a refresh token to obtain a new access token.

    Returns:
        {"access_token", "refresh_token", "expires_in", "token_type", "expires_at"}
        or {"error": "..."} on failure (e.g. token revoked).
    """
    body = urlencode({
        "grant_type": "refresh_token",
        "client_id": CLIENT_ID,
        "refresh_token": refresh_token,
    }).encode("utf-8")

    req = urllib.request.Request(
        NEXUS_TOKEN_URL,
        data=body,
        headers={
            "Content-Type": "application/x-www-form-urlencoded",
            "User-Agent": USER_AGENT,
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            data = json.loads(resp.read().decode())
            data["expires_at"] = int(time.time()) + data.get("expires_in", 3600)
            return data
    except urllib.error.HTTPError as e:
        code = e.code
        if 400 <= code < 500:
            return {"error": "Token revoked or expired. Please re-authorize."}
        return {"error": f"Token refresh failed (HTTP {code})"}
    except Exception as e:
        return {"error": f"Token refresh failed: {e}"}


# ── Localhost callback server ────────────────────────────────────

# How long the callback server stays up after it has a result. A browser may
# repeat the callback (double-clicked Authorize, reload, retry after a slow
# first attempt); answering those beats showing ERR_CONNECTION_REFUSED.
_LINGER_SECONDS = 30

_PAGE = (
    "<html><head><meta charset='utf-8'><title>FromSoft Mod Manager</title></head>"
    "<body style='font-family:sans-serif;text-align:center;"
    "padding:60px;background:#1a1a2e;color:#e0e0ec;'>"
    "<h2>{title}</h2><p>{text}</p></body></html>"
)


class _CallbackHandler(BaseHTTPRequestHandler):
    """Handles the OAuth callback on localhost."""

    # Drop connections that never send a request. Browsers open speculative
    # connections; without a timeout each one would hold a thread forever.
    timeout = 10

    def do_GET(self):
        parsed = urlparse(self.path)
        if parsed.path != "/callback":
            self._send(404, "Not found", "")
            return

        params = parse_qs(parsed.query)
        code = params.get("code", [None])[0]
        state = params.get("state", [None])[0]
        error = params.get("error", [None])[0]

        server = self.server
        if state != server.expected_state:
            # Not part of this sign-in attempt: a forged request, or a browser
            # tab left over from an earlier attempt being reloaded. Reject it
            # without ending the attempt that is in progress.
            self._send(
                200, "Authorization failed",
                "This sign-in link is from an earlier attempt. Continue in "
                "your most recent Nexus sign-in tab, or click Cancel in "
                "FromSoft Mod Manager and start the sign-in again.",
            )
            return

        with server.result_lock:
            has_result = bool(server.oauth_code or server.oauth_error)
            if not has_result and server.cancelled.is_set():
                # The attempt was cancelled before any result arrived, so
                # nothing would be done with this one. Don't claim success.
                cancelled = True
            else:
                cancelled = False
            # The first result wins; repeated callbacks only get the page.
            if not has_result and not cancelled:
                if error:
                    server.oauth_error = error
                elif not code:
                    server.oauth_error = "No authorization code received"
                else:
                    server.oauth_code = code
            succeeded = bool(server.oauth_code)
            message = server.oauth_error or "Unknown error"

        if cancelled:
            self._send(
                200, "Sign-in cancelled",
                "This sign-in was cancelled in FromSoft Mod Manager. "
                "Start the sign-in again from the app.",
            )
        elif succeeded:
            self._send(
                200, "Authorization successful!",
                "You can close this tab and return to FromSoft Mod Manager.",
            )
        else:
            self._send(200, "Authorization failed", html.escape(message))

    def _send(self, status: int, title: str, text: str):
        body = _PAGE.format(title=title, text=text).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format, *args):
        """Suppress default HTTP server logging."""
        pass


class _OAuthHTTPServer(ThreadingHTTPServer):
    """HTTP server for one sign-in attempt; holds everything that attempt needs.

    Threaded so that a connection which is open but idle (a browser's
    speculative connection) cannot block the real callback request behind it.

    The PKCE verifier, redirect URI and cancel flag live here rather than on
    the client, so a listener left over from an earlier attempt can never use
    or change the state of a newer one.
    """

    # HTTPServer defaults to SO_REUSEADDR, which on Windows lets us bind a
    # port another program is already listening on. The browser callback then
    # reaches that program instead of us (ERR_INVALID_HTTP_RESPONSE). Fail
    # the bind instead so we can detect the conflict and pick another port.
    allow_reuse_address = False
    daemon_threads = True
    block_on_close = False   # don't wait for idle connections when closing

    def __init__(self, state: str, code_verifier: str, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.expected_state = state
        self.code_verifier = code_verifier
        self.redirect_uri = _redirect_uri(self.server_address[1])
        self.cancelled = threading.Event()
        self.oauth_code = None
        self.oauth_error = None
        self.result_lock = threading.Lock()
        self.timeout = 0.5  # For handle_request() polling
        self._connections: set = set()
        self._connections_lock = threading.Lock()

    def process_request(self, request, client_address):
        with self._connections_lock:
            self._connections.add(request)
        super().process_request(request, client_address)

    def shutdown_request(self, request):
        with self._connections_lock:
            self._connections.discard(request)
        super().shutdown_request(request)

    def close(self):
        """Stop listening and drop every connection that is still open.

        server_close() alone leaves accepted connections (e.g. a browser's
        idle speculative one) open until they time out.
        """
        try:
            self.server_close()
        except Exception:
            pass
        with self._connections_lock:
            connections = list(self._connections)
        for conn in connections:
            try:
                conn.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass

    def handle_error(self, request, client_address):
        """Ignore per-connection errors (client went away, idle timeout)."""
        pass


# ── Main OAuth client ────────────────────────────────────────────

class NexusOAuthClient:
    """OAuth 2.0 PKCE client for Nexus Mods desktop authorization.

    Usage:
        client = NexusOAuthClient()
        client.start()          # opens browser + starts localhost server
        # poll periodically:
        tokens, err = client.poll()
        if tokens:  ...         # got tokens dict
        if err:     ...         # something went wrong
        client.stop()           # clean up
    """

    def __init__(self):
        self._tokens: dict | None = None
        self._error: str | None = None
        self._state: str = ""
        self._redirect_uri: str = REDIRECT_URI
        # The current attempt's server. Only this server may publish a result.
        self._server: _OAuthHTTPServer | None = None
        self._lock = threading.Lock()

    def start(self):
        """Generate PKCE params, start localhost server, and open browser.

        Starting again abandons any attempt still in progress on this client.
        """
        code_verifier = _generate_code_verifier()
        code_challenge = _generate_code_challenge(code_verifier)
        state = str(uuid.uuid4())

        # Start localhost callback server: preferred port first, then any
        # free port chosen by the OS (port 0) if the preferred one is taken.
        server = None
        last_err: OSError | None = None
        for port in (REDIRECT_PORT, 0):
            try:
                server = _OAuthHTTPServer(
                    state,
                    code_verifier,
                    ("127.0.0.1", port),
                    _CallbackHandler,
                )
                break
            except OSError as e:
                last_err = e

        with self._lock:
            if self._server:
                self._server.cancelled.set()
            self._server = server
            self._tokens = None
            self._error = None
            self._state = state
            if not server:
                self._error = f"Could not start local callback server: {last_err}"
                return
            self._redirect_uri = server.redirect_uri

        threading.Thread(target=self._serve, args=(server,), daemon=True).start()

        # Build and open authorize URL
        params = urlencode({
            "client_id": CLIENT_ID,
            "response_type": "code",
            "scope": "",
            "redirect_uri": server.redirect_uri,
            "state": state,
            "code_challenge_method": "S256",
            "code_challenge": code_challenge,
        })
        webbrowser.open(f"{NEXUS_AUTH_URL}?{params}")

    def poll(self) -> tuple[dict | None, str | None]:
        """Non-blocking check for results.

        Returns (tokens_dict, error).
        tokens_dict keys: access_token, refresh_token, expires_at, user
        """
        with self._lock:
            return self._tokens, self._error

    def stop(self):
        """End the flow. Safe to call at any point, including after success.

        Before a result arrives this cancels the attempt and its callback
        server closes within its poll interval. After a result the server
        lingers briefly to answer repeated callbacks, then closes itself.
        Either way, nothing from this attempt is published after stop().
        """
        with self._lock:
            if self._server:
                self._server.cancelled.set()
            self._server = None

    def _serve(self, server: _OAuthHTTPServer):
        """Run one attempt's server until cancelled, or until shortly after a result."""
        linger_until = None
        while True:
            now = time.monotonic()
            if linger_until is None:
                if server.cancelled.is_set():
                    break   # abandoned before its result was picked up
                if server.oauth_code or server.oauth_error:
                    # Finish on another thread so we keep answering requests.
                    linger_until = now + _LINGER_SECONDS
                    threading.Thread(
                        target=self._finish, args=(server,), daemon=True
                    ).start()
            elif now >= linger_until:
                break

            try:
                server.handle_request()   # returns after server.timeout if idle
            except Exception:
                break

        server.close()

    def _finish(self, server: _OAuthHTTPServer):
        """Turn one attempt's callback result into tokens or an error for poll()."""
        tokens, error = None, server.oauth_error
        if not error:
            result = exchange_code_for_tokens(
                server.oauth_code, server.code_verifier, server.redirect_uri
            )
            if "error" in result:
                error = result["error"]
            else:
                # Attach user info extracted from JWT
                result["user"] = extract_user_info(result.get("access_token", ""))
                tokens = result

        with self._lock:
            # Publish only if this is still the client's current attempt.
            if self._server is server:
                self._tokens, self._error = tokens, error
