import logging
import lvgl as lv

from ..app.activity import Activity
from ..i18n import SETTINGS, localize_setting, tr, use_language
from .setting_activity import SettingActivity
import mpos.ui

logger = logging.getLogger(__name__)


def _value_label_for(setting, stored_value):
    """Map a stored pref value to its human-readable display label using
    the setting's `ui_options` list (a list of (label, value) tuples).
    Returns the matching label if one is found, otherwise the raw value
    unchanged.

    Without this, settings with `ui_options` (radiobuttons, dropdown)
    show the raw pref value in the row's value label — e.g.
    "lightningpiggy" instead of "Lightning Piggy". The matching label
    only exists in the picker activity itself, never on the list view.
    """
    ui_options = setting.get("ui_options")
    if setting.get("ui") == "checkboxes" and ui_options:
        if stored_value is None:
            return None
        selected = [v.strip() for v in str(stored_value).split(",") if v.strip()]
        if not selected:
            return "(none)"
        selected_set = set(selected)
        labels = [label for label, value in ui_options if value in selected_set]
        known = set(value for _, value in ui_options)
        for value in selected:
            if value not in known:
                labels.append(value)
        return ", ".join(labels)
    if ui_options:
        for label, value in ui_options:
            if value == stored_value:
                return label
    return stored_value


def _row_value_text(setting, stored_value):
    """Label text for a setting row in the SettingsActivity list.

    Pure function of the setting dict plus the stored pref value (None
    when unset) so the row-rendering rule is unit-testable. A
    `dont_persist` entry with a `default_value` (e.g. live state re-read
    on every open, like USB Host Mode) shows "(defaults to X)" instead
    of "(not persisted)"; `dont_persist` without one keeps the old text.
    """
    if setting.get("activity_class"):
        return setting.get("placeholder") or ""
    if setting.get("dont_persist"):
        default_value = setting.get("default_value")
        if default_value is not None:
            return tr("(defaults to {})").format(_value_label_for(setting, default_value))
        return tr("(not persisted)")
    if stored_value is None:
        default_value = setting.get("default_value")
        if default_value is not None:
            # Map default to its human-readable label too, when one exists.
            return tr("(defaults to {})").format(_value_label_for(setting, default_value))
        return tr("(not set)")
    # Map stored value to its ui_options label when present
    # (e.g. "lightningpiggy" → "Lightning Piggy"). No-op when
    # no ui_options or the value isn't in the list. Prefs are JSON, so a
    # value stored as int/float (an older app version, or a numeric
    # ui_options value) must still become label text.
    return str(_value_label_for(setting, stored_value))


# Used to list and edit all settings:
class SettingsActivity(Activity):

    # Taken from the Intent (initialized in onCreate)
    prefs = None
    settings = ()
    setting_icons = None

    def onCreate(self):
        extras = self.getIntent().extras or {}
        self.prefs = extras.get("prefs")
        self.settings = extras.get("settings") or ()
        if not self.prefs:
            logger.error("SettingsActivity missing 'prefs' in Intent extras")
        if not self.settings:
            logger.warning("SettingsActivity has no settings to display")

        if __debug__: logger.debug("creating SettingsActivity ui...")
        screen = lv.obj()
        screen.set_style_pad_all(mpos.ui.DisplayMetrics.pct_of_width(2), lv.PART.MAIN)
        screen.set_flex_flow(lv.FLEX_FLOW.COLUMN)
        screen.set_style_border_width(0, lv.PART.MAIN)
        self.setContentView(screen)

    def onResume(self, screen):
        # Create settings entries
        namespace = getattr(self.prefs, "appname", "")
        if namespace == SETTINGS and use_language(self.prefs.get_string("language", "en")):
            mpos.ui.topmenu._refresh_notification_widgets()
        screen.clean()
        if not self.prefs:
            logger.error("SettingsActivity cannot render without prefs")
            return

        heading = mpos.ui.AppearanceManager.system_font(heading=True)
        body = mpos.ui.AppearanceManager.system_font()
        padding = mpos.ui.DisplayMetrics.pct_of_width(2)
        for original in self.settings:
            setting = original
            if "should_show" in setting:
                should_show = setting["should_show"]
                if callable(should_show):
                    should_show = should_show(setting)
                if not should_show:
                    continue
            if namespace == SETTINGS or namespace.startswith(SETTINGS + "."):
                setting = localize_setting(setting)
            # Container for each setting
            setting_cont = lv.obj(screen)
            setting_cont.set_width(lv.pct(100))
            setting_cont.set_height(lv.SIZE_CONTENT)
            setting_cont.set_style_border_width(1, lv.PART.MAIN)
            setting_cont.set_style_pad_all(padding, lv.PART.MAIN)
            setting_cont.set_flex_flow(lv.FLEX_FLOW.COLUMN)
            setting_cont.set_style_pad_row(2, lv.PART.MAIN)
            setting_cont.remove_flag(lv.obj.FLAG.SCROLLABLE)
            setting_cont.add_flag(lv.obj.FLAG.CLICKABLE)
            original["cont"] = setting["cont"] = setting_cont  # Store container reference for visibility control

            # Title label (bold, larger)
            title = lv.label(setting_cont)
            title.set_text(setting["title"])
            title.set_style_text_font(heading, lv.PART.MAIN)
            title.set_width(lv.pct(100))

            # Value label (smaller, below title)
            value = lv.label(setting_cont)
            if setting.get("activity_class"):
                value_text = setting.get("placeholder") or ""
            else:
                stored_value = self.prefs.get_string(setting["key"])
                value_text = _row_value_text(setting, stored_value)
            value.set_text(value_text)
            value.set_style_text_font(body, lv.PART.MAIN)
            value.set_style_text_opa(lv.OPA._80, lv.PART.MAIN)
            value.set_width(lv.pct(100))
            original["value_label"] = setting["value_label"] = value  # Store reference for updating
            if self.setting_icons:
                width = (mpos.ui.AppearanceManager.system_font_size() + 4) * 3 // 2
                indent = width + max(6, padding)
                setting_cont.set_style_pad_left(padding + indent, lv.PART.MAIN)
                icon = lv.label(setting_cont)
                icon.add_flag(lv.obj.FLAG.IGNORE_LAYOUT)
                icon.set_text(self.setting_icons.get(setting["key"], lv.SYMBOL.SETTINGS))
                icon.set_style_text_font(heading, lv.PART.MAIN)
                icon.set_style_text_align(lv.TEXT_ALIGN.CENTER, lv.PART.MAIN)
                icon.set_width(width)
                icon.align(lv.ALIGN.LEFT_MID, -indent, 0)
            setting_cont.add_event_cb(lambda e, s=setting: self.startSettingActivity(s), lv.EVENT.CLICKED, None)
            mpos.ui.add_focus_border(setting_cont)

    def startSettingActivity(self, setting):
        from ..content.intent import Intent
        activity_class = SettingActivity
        if setting.get("ui") == "activity":
            activity_class = setting.get("activity_class")
            if not activity_class:
                logger.error("Setting is defined as 'activity' ui without 'activity_class', aborting...")

        intent = Intent(activity_class=activity_class)
        intent.putExtra("setting", setting)
        intent.putExtra("prefs", self.prefs)
        self.startActivity(intent)
