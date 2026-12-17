"""
Small command line checks, run from the project root:

    python -m app.whatsapp check                 # token + phone number id work?
    python -m app.whatsapp send 2126XXXXXXXX "hi"   # send one text

`send` only works if that number wrote to the test number in the last 24 hours
(otherwise Meta answers error 131047).
"""
import sys

from app.whatsapp import WhatsAppClient, WhatsAppError, load_settings, normalize_phone


def main(argv: list[str]) -> int:
    if not argv or argv[0] not in ("check", "send"):
        print(__doc__)
        return 1
    client = WhatsAppClient(load_settings())
    try:
        if argv[0] == "check":
            info = client.check_connection()
            print(f"OK: number {info.get('display_phone_number')} "
                  f"({info.get('verified_name')}), API {client.settings.api_version}")
        else:
            if len(argv) < 3:
                print('usage: python -m app.whatsapp send 2126XXXXXXXX "text"')
                return 1
            ids = client.send_text(normalize_phone(argv[1]), " ".join(argv[2:]))
            print(f"Sent: {ids}")
    except WhatsAppError as exc:
        print(f"FAILED: {exc}")
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
