"""
The two web pages of the Google connection, added to app/server.py:

    GET  /google/start?t=...   "Connect Google to WhatsApp number ...678?"  [Continue with Google]
    POST /google/start         -> redirect to Google's consent page (+ cookie with the nonce)
    GET  /google/callback      Google sends the user back here with a one-time code

Why a button instead of redirecting at once: apps (WhatsApp included) may
open links in the background to build previews. A POST only happens when a
person presses the button.

Why the number is shown: the link contains the user id. If someone forwarded
you THEIR link, you would connect your Google to THEIR account. Showing the
number, plus the WhatsApp message sent after connecting, makes this visible.
"""
import html
import logging
from typing import Callable

from flask import Blueprint, Response, redirect, request

from app.db import get_conn
from app.google import oauth
from app.google.config import CALENDAR_SCOPE, GoogleSettings
from app.google.errors import GoogleError
from app.google.signing import BadToken
from app.repositories import audit_log, google_accounts, users

log = logging.getLogger(__name__)

COOKIE = "pm_google_nonce"

# notify(phone, text): sends a WhatsApp message (WhatsAppClient.send_text)
Notifier = Callable[[str, str], object]


def masked(phone: str) -> str:
    return "+" + "•" * max(0, len(phone) - 3) + phone[-3:]


def _page(title: str, body_html: str, status: int = 200) -> Response:
    page = f"""<!doctype html><html><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{html.escape(title)}</title>
<style>body{{font-family:system-ui,sans-serif;max-width:28rem;margin:3rem auto;padding:0 1rem;line-height:1.5}}
button{{font-size:1rem;padding:.7rem 1.2rem;border-radius:.5rem;border:0;background:#1a73e8;color:#fff;cursor:pointer}}</style>
</head><body><h2>{html.escape(title)}</h2>{body_html}</body></html>"""
    resp = Response(page, status=status, mimetype="text/html")
    _secure_headers(resp)
    return resp


def _secure_headers(resp: Response) -> None:
    resp.headers["Cache-Control"] = "no-store"
    # The callback URL contains the code: never send it to another site as "Referer".
    resp.headers["Referrer-Policy"] = "no-referrer"
    resp.headers["X-Frame-Options"] = "DENY"
    resp.headers["X-Content-Type-Options"] = "nosniff"
    resp.headers["Content-Security-Policy"] = (
        "default-src 'none'; style-src 'unsafe-inline'; "
        "form-action 'self' https://accounts.google.com; frame-ancestors 'none'")


EXPIRED = ("This link is not valid anymore (links work for 30 minutes). "
           "Send <b>connect google</b> on WhatsApp to get a new one.")


def create_blueprint(settings: GoogleSettings, notify: Notifier | None = None,
                     conn_factory=get_conn) -> Blueprint:
    bp = Blueprint("google", __name__, url_prefix="/google")

    def _user_from_start_token(token: str) -> dict | None:
        try:
            user_id = oauth.read_start_token(token)
        except BadToken:
            return None
        with conn_factory() as conn:
            return users.get_user(conn, user_id)

    @bp.get("/start")
    def start_page():
        token = request.args.get("t", "")
        user = _user_from_start_token(token)
        if user is None:
            return _page("Link expired", f"<p>{EXPIRED}</p>", 400)
        return _page("Connect Google Calendar", f"""
<p>You are connecting a Google account to the assistant of WhatsApp number
<b>{html.escape(masked(user["phone"]))}</b>.</p>
<p>If this is not your number, close this page.</p>
<p>Google will ask you to allow access to your calendar. Please tick the box.</p>
<form method="post" action="/google/start">
<input type="hidden" name="t" value="{html.escape(token)}">
<button type="submit">Continue with Google</button></form>""")

    @bp.post("/start")
    def start_redirect():
        user = _user_from_start_token(request.form.get("t", ""))
        if user is None:
            return _page("Link expired", f"<p>{EXPIRED}</p>", 400)
        url, nonce = oauth.build_authorization_url(settings, user["id"])
        resp = redirect(url, code=303)
        # Same browser check: the callback must bring this cookie back.
        resp.set_cookie(COOKIE, nonce, max_age=oauth.STATE_TTL, httponly=True,
                        secure=True, samesite="Lax", path="/google")
        _secure_headers(resp)
        return resp

    @bp.get("/callback")
    def callback():
        if request.args.get("error"):
            # e.g. access_denied when the user pressed "Cancel"
            return _done(_page("Not connected",
                               "<p>Google access was not given. Nothing was changed. "
                               "You can close this page.</p>", 400))
        try:
            user_id, nonce = oauth.read_state(request.args.get("state", ""))
        except BadToken:
            return _done(_page("Link expired", f"<p>{EXPIRED}</p>", 400))
        cookie = request.cookies.get(COOKIE, "")
        if not cookie or cookie != nonce:
            log.warning("google callback refused: cookie does not match (other browser?)")
            return _done(_page("Please try again",
                               "<p>Open the link and finish in the <b>same</b> browser. "
                               "Send <b>connect google</b> on WhatsApp for a new link.</p>", 400))
        code = request.args.get("code", "")
        if not code:
            return _done(_page("Not connected", "<p>Google sent no code.</p>", 400))

        try:
            tokens = oauth.exchange_code(settings, code, nonce)
        except GoogleError as exc:
            log.error("google code exchange failed: %s", exc)
            return _done(_page("Not connected", "<p>Google refused the connection. "
                               "Please try again with a new link.</p>", 502))

        with conn_factory() as conn:
            user = users.get_user(conn, user_id)
            if user is None:
                return _done(_page("Not connected", "<p>Unknown user.</p>", 400))
            google_accounts.save_tokens(conn, user_id, tokens.email or "unknown",
                                        tokens.access_token, tokens.refresh_token,
                                        tokens.expires_at, tokens.scopes)
            audit_log.log(conn, user_id, "user", "google.connected",
                          {"email": tokens.email, "scopes": tokens.scopes})

        has_calendar = CALENDAR_SCOPE in tokens.scopes
        text = (f"Google account {tokens.email or ''} is now connected. ".replace("  ", " ")
                + ("Try: today" if has_calendar else
                   "But Calendar access was NOT allowed: send 'connect google' and tick the Calendar box."))
        if notify:
            try:
                notify(user["phone"], text)
            except Exception as exc:          # the web page must still answer
                log.warning("could not send the WhatsApp confirmation: %s", exc)
        log.info("google connected for user %s (scopes: %s)", user_id, " ".join(tokens.scopes))
        if not has_calendar:
            return _done(_page("Connected, but...", "<p>Calendar access was not allowed. "
                               "Send <b>connect google</b> on WhatsApp and tick the Calendar box.</p>"))
        return _done(_page("Connected ✓", f"<p>{html.escape(tokens.email or 'Your Google account')} "
                           "is connected. You can close this page and go back to WhatsApp.</p>"))

    def _done(resp: Response) -> Response:
        resp.delete_cookie(COOKIE, path="/google")
        return resp

    return bp
