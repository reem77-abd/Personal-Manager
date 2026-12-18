"""
The web server: WhatsApp webhooks (phase 3, answered by the router of phase 5),
Google sign-in pages (phase 4);
the dashboard (phase 9) comes later.

Run it from the project root:
    python -m app.server            # listens on http://127.0.0.1:8000

Endpoints:
    GET  /health    "is the server up?" (for you and for ngrok)
    GET  /webhook   Meta checks the URL once, when you save it in the dashboard
    POST /webhook   Meta delivers incoming messages and delivery statuses
    GET/POST /google/start, GET /google/callback   connect Google (app/google/web.py)

Meta wants a 200 answer quickly, otherwise it sends the same webhook again.
So the POST only checks the signature, reads the JSON, hands each message to
a background thread and answers 200 at once. The slow work (database, LLM,
sending the reply) happens in the thread.
"""
import hmac
import logging
import os
from concurrent.futures import Executor, ThreadPoolExecutor

from flask import Flask, abort, jsonify, request

from app.google import google_configured
from app.google import load_settings as load_google_settings
from app.whatsapp import (MessageHandler, WhatsAppClient, WhatsAppSettings,
                          load_settings, parse_webhook)
from app.whatsapp.signature import is_valid_signature

log = logging.getLogger("app.server")


def create_app(settings: WhatsAppSettings | None = None,
               handler: MessageHandler | None = None,
               executor: Executor | None = None) -> Flask:
    settings = settings or load_settings()
    wa_client = WhatsAppClient(settings)

    # Google is optional: without GOOGLE_* / PUBLIC_BASE_URL in .env the bot
    # still runs as the phase 3 echo bot.
    google = load_google_settings() if google_configured() else None
    if handler is None:
        if google:
            from app.router import Router
            handler = MessageHandler(settings, wa_client, responder=Router(google))
        else:
            log.warning("Google not configured (GOOGLE_CLIENT_ID, GOOGLE_CLIENT_SECRET, "
                        "PUBLIC_BASE_URL): echo bot only")
            handler = MessageHandler(settings, wa_client)
    executor = executor or ThreadPoolExecutor(max_workers=4, thread_name_prefix="wa")

    app = Flask(__name__)
    # Real webhooks are a few KB. Refuse anything above 1 MB (HTTP 413).
    app.config["MAX_CONTENT_LENGTH"] = 1024 * 1024

    if google:
        from app.google.web import create_blueprint
        app.register_blueprint(create_blueprint(google, notify=wa_client.send_text))
        log.info("Google redirect URI: %s", google.redirect_uri)

    if not settings.allowed_phones:
        log.warning("ALLOWED_PHONES is empty: any WhatsApp number may use the bot")

    @app.get("/health")
    def health():
        return jsonify(status="ok")

    @app.get("/webhook")
    def verify_webhook():
        mode = request.args.get("hub.mode", "")
        token = request.args.get("hub.verify_token", "")
        challenge = request.args.get("hub.challenge", "")
        if mode == "subscribe" and hmac.compare_digest(token.encode(), settings.verify_token.encode()):
            log.info("webhook verified by Meta")
            return challenge, 200, {"Content-Type": "text/plain"}
        log.warning("webhook verification refused (wrong verify token?)")
        abort(403)

    @app.post("/webhook")
    def receive_webhook():
        raw = request.get_data()   # the exact bytes Meta signed
        if not is_valid_signature(settings.app_secret, raw,
                                  request.headers.get("X-Hub-Signature-256")):
            log.warning("webhook with a bad signature refused (wrong META_APP_SECRET?)")
            abort(403)
        payload = request.get_json(silent=True)
        if payload is None:
            abort(400)

        messages, statuses = parse_webhook(payload, settings.phone_number_id)
        for st in statuses:
            if st.status == "failed":
                log.warning("a message we sent failed: code %s (%s)", st.error_code, st.error_title)
        for msg in messages:
            future = executor.submit(handler.handle, msg)
            future.add_done_callback(_log_crash)
        return "ok", 200

    return app


def _log_crash(future) -> None:
    exc = future.exception()
    if exc:
        log.error("message handling crashed", exc_info=exc)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    port = int(os.environ.get("PORT", "8000"))
    # 127.0.0.1: only this computer (and ngrok running on it) can reach the server.
    create_app().run(host="127.0.0.1", port=port, debug=False)
