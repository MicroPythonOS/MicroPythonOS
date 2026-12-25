import logging
import ujson

from .shared_preferences import SharedPreferences

LANGUAGES = (
    ("English", "en"),
)

SETTINGS = "com.micropythonos.settings"
_language = None
_messages = {}


def get_language():
    if _language is None:
        use_language(SharedPreferences(SETTINGS).get_string("language", "en"))
    return _language


def use_language(code):
    global _language, _messages
    if not any(code == item[1] for item in LANGUAGES):
        code = "en"
    if code == _language:
        return False

    messages = {}
    if code != "en":
        try:
            with open("builtin/res/i18n/" + code + ".json") as catalog:
                messages = ujson.load(catalog)
            if not isinstance(messages, dict):
                raise ValueError("Invalid language file")
        except (OSError, ValueError) as error:
            logging.getLogger(__name__).warning("Cannot load %s: %s", code, error)
            code, messages = "en", {}
    _language, _messages = code, messages
    return True


def tr(text):
    if _language is None:
        get_language()
    return _messages.get(text, text)


def app_name(app):
    if (app.installed_path or "").lstrip("/").startswith("builtin/apps/"):
        return tr(app.name)
    return app.name


def localize_setting(setting):
    if get_language() == "en":
        return setting
    row = setting.copy()
    for field in ("title", "placeholder", "note"):
        if row.get(field):
            row[field] = tr(row[field])
    options = row.get("ui_options")
    if options and row["key"] not in ("language", "timezone", "auto_start_app", "input_device", "output_device"):
        row["ui_options"] = [(tr(label), value) for label, value in options]
    return row
