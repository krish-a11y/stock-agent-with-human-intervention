import json
import os
import urllib.error
import urllib.parse
import urllib.request


DEFAULT_DROP_THRESHOLD_PERCENT = 5.0

_runtime_config = {
    "bot_token": "",
    "chat_id": "",
    "drop_threshold_percent": None,
}


def _read_float_env(name, default):
    value = os.getenv(name, "").strip()
    if not value:
        return default
    try:
        return float(value)
    except ValueError:
        return default


def configure_telegram(chat_id="", bot_token="", drop_threshold_percent=None):
    if chat_id is not None:
        _runtime_config["chat_id"] = str(chat_id).strip()
    if bot_token is not None:
        _runtime_config["bot_token"] = str(bot_token).strip()
    if drop_threshold_percent not in (None, ""):
        try:
            _runtime_config["drop_threshold_percent"] = float(drop_threshold_percent)
        except ValueError:
            pass

    return get_telegram_settings()


def _get_bot_token():
    return _runtime_config["bot_token"] or os.getenv("TELEGRAM_BOT_TOKEN", "").strip()


def _get_chat_id():
    return _runtime_config["chat_id"] or os.getenv("TELEGRAM_CHAT_ID", "").strip()


def get_drop_threshold_percent():
    if _runtime_config["drop_threshold_percent"] is not None:
        return _runtime_config["drop_threshold_percent"]
    return _read_float_env(
        "TELEGRAM_DROP_THRESHOLD_PERCENT",
        DEFAULT_DROP_THRESHOLD_PERCENT,
    )


def get_telegram_settings():
    token = _get_bot_token()
    chat_id = _get_chat_id()
    threshold = get_drop_threshold_percent()

    return {
        "enabled": bool(token and chat_id),
        "bot_token_configured": bool(token),
        "chat_id_configured": bool(chat_id),
        "runtime_chat_id_configured": bool(_runtime_config["chat_id"]),
        "drop_threshold_percent": threshold,
    }


def send_telegram_message(text, timeout=10):
    token = _get_bot_token()
    chat_id = _get_chat_id()

    if not token or not chat_id:
        return {
            "success": False,
            "error": "Set TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID first.",
        }

    url = f"https://api.telegram.org/bot{token}/sendMessage"
    payload = urllib.parse.urlencode({
        "chat_id": chat_id,
        "text": text,
        "disable_web_page_preview": "true",
    }).encode("utf-8")

    request = urllib.request.Request(url, data=payload, method="POST")

    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            body = response.read().decode("utf-8")
            data = json.loads(body)
            if data.get("ok"):
                return {"success": True}
            return {
                "success": False,
                "error": data.get("description", "Telegram API returned an error."),
            }
    except urllib.error.HTTPError as error:
        body = error.read().decode("utf-8", errors="replace")
        return {"success": False, "error": body or str(error)}
    except Exception as error:
        return {"success": False, "error": str(error)}
