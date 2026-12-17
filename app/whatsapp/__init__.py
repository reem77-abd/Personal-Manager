"""
app.whatsapp: the WhatsApp gateway (phase 3), Meta Cloud API.

    config.py     META_* settings from .env
    signature.py  checks that a webhook really comes from Meta
    parser.py     Meta JSON -> IncomingMessage
    client.py     send_text / send_buttons / mark_read
    handler.py    what to do with one message (dedup, allow list, rate limit, answer)

The web server that receives the webhooks is app/server.py.
"""
from app.whatsapp.client import WhatsAppClient, WhatsAppError
from app.whatsapp.config import WhatsAppSettings, load_settings, normalize_phone
from app.whatsapp.handler import MessageHandler, echo_responder
from app.whatsapp.parser import DeliveryStatus, IncomingMessage, parse_webhook
