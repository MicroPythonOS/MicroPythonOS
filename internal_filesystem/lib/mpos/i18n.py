import logging
import os
import ujson

from .shared_preferences import SharedPreferences

LANGUAGES = (
    ("English", "en"),
    ("Français", "fr"),
    ("Español", "es"),
    ("Magyar", "hu"),
    ("简体中文", "zh-Hans"),
)

SETTINGS = "com.micropythonos.settings"
_language = None
_messages = {}


def _catalog_path(code):
    for root in ("data/i18n/", "../internal_filesystem_data/i18n/"):
        path = root + code + ".json"
        try:
            os.stat(path)
            return path
        except OSError:
            pass
    return None


def _available_catalog(code):
    path = _catalog_path(code)
    if path and code == "zh-Hans":
        from .ui.font_manager import FontManager
        if not FontManager.supports_chinese():
            return None
    return path


def available_languages():
    return tuple(item for item in LANGUAGES if item[1] == "en" or _available_catalog(item[1]))


def get_language():
    if _language is None:
        use_language(SharedPreferences(SETTINGS).get_string("language", "en"))
    return _language


def use_language(code):
    global _language, _messages
    path = None
    if code != "en" and any(code == item[1] for item in LANGUAGES):
        path = _available_catalog(code)
    if not path:
        code = "en"
    if code == _language:
        return False

    messages = {}
    if path:
        try:
            with open(path) as catalog:
                messages = ujson.load(catalog)
            if not isinstance(messages, dict) or not all(isinstance(value, str) for value in messages.values()):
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
