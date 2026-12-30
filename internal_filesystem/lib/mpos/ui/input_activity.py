from .font_manager import FontManager
from ..i18n import tr
import logging
import lvgl as lv

from ..app.activity import Activity
from .appearance_manager import AppearanceManager
from .camera_activity import CameraActivity
from .display_metrics import DisplayMetrics
from .widget_animator import WidgetAnimator
from ..camera_manager import CameraManager

logger = logging.getLogger(__name__)

"""
InputActivity is a generic single-value input screen.

It is launched with an Intent containing a "setting" metadata dict
(and optionally an initial "value").  The activity only handles
rendering and user input; it does NOT persist the value.  On save it
returns a result dict with the new value:

    {"result_code": True, "value": <new_value>, "key": ..., "ui": ...}

Callers (e.g. SettingActivity) are responsible for persisting the
result and updating any UI that depends on it.
"""
def _notify_selected(activity, index):
    """Call the setting's optional `selected_callback(value)` for the option
    at `index` of `activity._ui_options`. Module-level (not a method) so
    handler code keeps working on lightweight test fixtures that only carry
    the attributes the handlers read. Never raises: a broken preview hook
    must not break the input screen."""
    cb = getattr(activity, "_selected_callback", None)
    options = getattr(activity, "_ui_options", None)
    if not cb or not options or index is None or index < 0 or index >= len(options):
        return
    try:
        cb(options[index][1])
    except Exception as e:
        logger.error("selected_callback raised: %s", e)


SCAN_WARNING_DEFAULT = "This doesn't look like a valid %s. Check that you scanned the right QR code."


def scan_check_warning(setting, text):
    """Run the setting's optional `scan_check(text)` on data scanned from a
    QR code and return the warning to show, or None when there is nothing
    to warn about. The check returns True (or None) when the data has the
    expected format, False for the standard warning naming the setting's
    title, or a string to show as the warning instead. Never raises: a
    broken check must not break the input screen."""
    check = setting.get("scan_check") if setting else None
    if not check:
        return None
    try:
        verdict = check(text)
    except Exception as e:
        logger.error("scan_check raised: %s", e)
        return None
    if isinstance(verdict, str):
        return verdict or None
    if verdict is None or verdict:
        return None
    return SCAN_WARNING_DEFAULT % (setting.get("title") or "value")


def _show_scan_warning(activity, message):
    """Show `message` in the scan warning label, or hide the label when
    `message` is empty. Module-level for the same reason as
    _notify_selected."""
    label = getattr(activity, "_scan_warning_label", None)
    if not label:
        return
    if message:
        label.set_text(lv.SYMBOL.WARNING + " " + message)
        label.remove_flag(lv.obj.FLAG.HIDDEN)
    else:
        label.set_text("")
        label.add_flag(lv.obj.FLAG.HIDDEN)


def _clear_stale_scan_warning(activity):
    """Hide the scan warning once the text no longer matches what was
    scanned: the user has edited it, so the warning is out of date."""
    scanned = getattr(activity, "_scanned_text", None)
    textarea = getattr(activity, "textarea", None)
    if scanned is None or not textarea:
        return
    if textarea.get_text() != scanned:
        activity._scanned_text = None
        _show_scan_warning(activity, None)


class InputActivity(Activity):

    active_radio_index = -1  # Track active radio button index

    # Widgets:
    keyboard = None
    textarea = None
    dropdown = None
    radio_container = None
    checkbox_container = None
    _checkboxes = None
    slider = None
    _scan_warning_label = None
    _scanned_text = None

    def onCreate(self):
        self.setting = self.getIntent().extras.get("setting")
        if not self.setting:
            logger.error("InputActivity requires 'setting' in Intent extras")
            self.finish()
            return

        if __debug__: logger.debug("%s", self.setting)

        initial_value = self.getIntent().extras.get("value")
        if initial_value is None:
            initial_value = self.setting.get("default_value", "")
        # Coerce None default to empty string.
        if initial_value is None:
            initial_value = ""

        font = AppearanceManager.system_font()
        inset = DisplayMetrics.pct_of_width(2)
        input_screen = lv.obj()
        input_screen.set_style_text_font(font, lv.PART.MAIN)
        input_screen.set_style_pad_all(0, lv.PART.MAIN)
        input_screen.set_style_pad_row(max(4, DisplayMetrics.min_dimension() // 40), lv.PART.MAIN)
        input_screen.set_flex_flow(lv.FLEX_FLOW.COLUMN)

        top_cont = lv.obj(input_screen)
        top_cont.set_width(lv.pct(100))
        top_cont.set_style_border_width(0, lv.PART.MAIN)
        top_cont.set_height(lv.SIZE_CONTENT)
        top_cont.set_style_pad_hor(inset, lv.PART.MAIN)
        top_cont.set_style_pad_ver(inset // 2, lv.PART.MAIN)
        top_cont.set_flex_flow(lv.FLEX_FLOW.ROW)
        top_cont.set_style_flex_main_place(lv.FLEX_ALIGN.SPACE_BETWEEN, lv.PART.MAIN)
        top_cont.set_scrollbar_mode(lv.SCROLLBAR_MODE.OFF)

        setting_label = lv.label(top_cont)
        setting_label.set_text(self.setting["title"])
        setting_label.align(lv.ALIGN.TOP_LEFT, 0, 0)
        setting_label.set_width(lv.pct(100))
        setting_label.set_style_text_font(AppearanceManager.system_font(heading=True), lv.PART.MAIN)

        ui = self.setting.get("ui")
        ui_options = self.setting.get("ui_options")
        if ui and ui == "radiobuttons" and ui_options:
            # Create container for radio buttons
            self.radio_container = lv.obj(input_screen)
            self.radio_container.set_width(lv.pct(100))
            self.radio_container.set_height(lv.SIZE_CONTENT)
            self.radio_container.set_flex_flow(lv.FLEX_FLOW.COLUMN)
            self.radio_container.set_style_pad_all(inset, lv.PART.MAIN)
            self.radio_container.set_style_pad_row(2, lv.PART.MAIN)
            self.radio_container.add_event_cb(self.radio_event_handler, lv.EVENT.VALUE_CHANGED, None)
            # `allow_deselect` is an opt-in for inputs where "nothing
            # selected" is a legitimate value.
            self._radio_allow_deselect = bool(self.setting.get("allow_deselect", False))
            # Optional live-selection hook: fires on every tap that leaves an
            # option selected, BEFORE Save (Save/Cancel semantics unchanged).
            # Lets pickers preview a choice, e.g. play a sound effect.
            self._selected_callback = self.setting.get("selected_callback")
            self._ui_options = ui_options
            # Create radio buttons and check the right one
            self.active_radio_index = -1 # none
            for i, (option_text, option_value) in enumerate(ui_options):
                cb = self.create_radio_button(self.radio_container, option_text, i)
                if initial_value == option_value:
                    self.active_radio_index = i
                    cb.add_state(lv.STATE.CHECKED)
        elif ui and ui == "checkboxes" and ui_options:
            self.checkbox_container = lv.obj(input_screen)
            self.checkbox_container.set_width(lv.pct(100))
            self.checkbox_container.set_height(lv.SIZE_CONTENT)
            self.checkbox_container.set_flex_flow(lv.FLEX_FLOW.COLUMN)
            selected = set(v.strip() for v in str(initial_value).split(",") if v.strip())
            self._checkboxes = []
            for option_text, option_value in ui_options:
                cb = lv.checkbox(self.checkbox_container)
                cb.set_text(option_text)
                if option_value in selected:
                    cb.add_state(lv.STATE.CHECKED)
                self._checkboxes.append((cb, option_value))
        elif ui and ui == "dropdown" and ui_options:
            self.dropdown = lv.dropdown(input_screen)
            self.dropdown.set_width(lv.pct(100))
            self.dropdown.get_list().set_style_text_font(font, lv.PART.MAIN)
            self.dropdown.get_list().set_style_text_line_space(font.get_line_height(), lv.PART.MAIN)
            options_with_newlines = ""
            for option in ui_options:
                if option[0] != option[1]:
                    options_with_newlines += ("%s (%s)\n" % (option[0], option[1]))
                else: # don't show identical options
                    options_with_newlines += ("%s\n" % option[0])
            self.dropdown.set_options(options_with_newlines)
            self._selected_callback = self.setting.get("selected_callback")
            self._ui_options = ui_options
            self.dropdown.add_event_cb(
                lambda e: _notify_selected(self, self.dropdown.get_selected()),
                lv.EVENT.VALUE_CHANGED, None)
            # select the right one:
            for i, (option_text, option_value) in enumerate(ui_options):
                if initial_value == option_value:
                    self.dropdown.set_selected(i)
                    break # no need to check the rest because only one can be selected
        elif ui and ui == "slider":
            slider_min = self.setting.get("min", 0)
            slider_max = self.setting.get("max", 100)
            try:
                current_val = int(initial_value) if initial_value else slider_min
            except (ValueError, TypeError):
                current_val = slider_min
            current_val = max(slider_min, min(slider_max, current_val))

            self._slider_val_label = lv.label(input_screen)
            self._slider_val_label.set_text(str(current_val))
            self._slider_val_label.set_style_text_font(FontManager.getFont(size=24), lv.PART.MAIN)
            self._slider_val_label.set_style_pad_top(DisplayMetrics.pct_of_width(6), lv.PART.MAIN)

            self.slider = lv.slider(input_screen)
            self.slider.set_range(slider_min, slider_max)
            self.slider.set_value(current_val, False)
            self.slider.set_width(lv.pct(90))
            def slider_changed(e):
                self._slider_val_label.set_text(str(self.slider.get_value()))
            self.slider.add_event_cb(slider_changed, lv.EVENT.VALUE_CHANGED, None)
        else: # Textarea for other settings
            ui = "textarea"
            self.textarea = lv.textarea(input_screen)
            self.textarea.set_width(lv.pct(100))
            self.textarea.set_style_pad_all(DisplayMetrics.pct_of_width(2), lv.PART.MAIN)
            self.textarea.set_style_margin_left(DisplayMetrics.pct_of_width(2), lv.PART.MAIN)
            self.textarea.set_style_margin_right(DisplayMetrics.pct_of_width(2), lv.PART.MAIN)
            self.textarea.set_one_line(True)
            if initial_value:
                self.textarea.set_text(initial_value)
            placeholder = self.setting.get("placeholder")
            if placeholder:
                self.textarea.set_placeholder_text(placeholder)
            from mpos import MposKeyboard
            self.keyboard = MposKeyboard(input_screen)
            self.keyboard.add_flag(lv.obj.FLAG.HIDDEN)
            self.keyboard.set_textarea(self.textarea)
            if self.setting.get("scan_check"):
                # Warning shown below the field when data scanned from a QR
                # code fails the setting's format check. Created after the
                # keyboard, so the keyboard stays in place when the warning
                # goes away on the first keypress. The keyboard is hidden
                # while a scan returns, so the warning still sits right
                # below the field then.
                self._scan_warning_label = lv.label(input_screen)
                self._scan_warning_label.set_text("")
                self._scan_warning_label.set_long_mode(lv.label.LONG_MODE.WRAP)
                self._scan_warning_label.set_width(lv.pct(95))
                self._scan_warning_label.set_style_text_font(FontManager.getFont(size=12), lv.PART.MAIN)
                self._scan_warning_label.set_style_text_color(lv.palette_main(lv.PALETTE.DEEP_ORANGE), lv.PART.MAIN)
                self._scan_warning_label.set_style_margin_left(DisplayMetrics.pct_of_width(2), lv.PART.MAIN)
                self._scan_warning_label.set_style_pad_top(DisplayMetrics.pct_of_width(2), lv.PART.MAIN)
                self._scan_warning_label.add_flag(lv.obj.FLAG.HIDDEN)
                self.textarea.add_event_cb(
                    lambda e: _clear_stale_scan_warning(self),
                    lv.EVENT.VALUE_CHANGED, None)

        # Optional informational note below the input widget.
        note_text = self.setting.get("note")
        if note_text:
            note_label = lv.label(input_screen)
            note_label.set_text(note_text)
            note_label.set_long_mode(lv.label.LONG_MODE.WRAP)
            note_label.set_width(lv.pct(95))
            note_label.set_style_text_opa(lv.OPA._80, lv.PART.MAIN)
            note_label.set_style_margin_left(inset, lv.PART.MAIN)

        # Button container
        btn_cont = lv.obj(input_screen)
        btn_cont.set_width(lv.pct(100))
        btn_cont.set_style_border_width(0, lv.PART.MAIN)
        btn_cont.set_height(lv.SIZE_CONTENT)
        btn_cont.set_style_pad_ver(inset, lv.PART.MAIN)
        btn_cont.set_flex_flow(lv.FLEX_FLOW.ROW)
        btn_cont.set_style_flex_main_place(lv.FLEX_ALIGN.SPACE_BETWEEN, lv.PART.MAIN)
        # Cancel button
        cancel_btn = lv.button(btn_cont)
        cancel_btn.set_size(lv.pct(45), lv.SIZE_CONTENT)
        cancel_btn.set_style_opa(lv.OPA._70, lv.PART.MAIN)
        cancel_label = lv.label(cancel_btn)
        cancel_label.set_text(tr("Cancel"))
        cancel_label.center()
        cancel_btn.add_event_cb(lambda e: self.cancel_input(), lv.EVENT.CLICKED, None)
        # Save button
        save_btn = lv.button(btn_cont)
        save_btn.set_size(lv.pct(45), lv.SIZE_CONTENT)
        save_label = lv.label(save_btn)
        save_label.set_text(tr("Save"))
        save_label.center()
        save_btn.add_event_cb(lambda e: self.save_input(), lv.EVENT.CLICKED, None)

        if ui == "textarea" and CameraManager.has_camera(): # Scan QR button for text settings (only if camera available)
            cambutton = lv.button(input_screen)
            cambutton.align(lv.ALIGN.BOTTOM_MID, 0, 0)
            cambutton.set_size(lv.pct(100), lv.pct(30))
            cambuttonlabel = lv.label(cambutton)
            cambuttonlabel.set_text(tr("Scan data from QR code"))
            cambuttonlabel.set_style_text_font(FontManager.getFont(size=18), lv.PART.MAIN)
            cambuttonlabel.align(lv.ALIGN.TOP_MID, 0, 0)
            cambuttonlabel2 = lv.label(cambutton)
            cambuttonlabel2.set_text("Tip: Create your own QR code,\nusing https://genqrcode.com or another tool.")
            cambuttonlabel2.set_style_text_font(FontManager.getFont(size=10), lv.PART.MAIN)
            cambuttonlabel2.align(lv.ALIGN.BOTTOM_MID, 0, 0)
            cambutton.add_event_cb(self.cambutton_cb, lv.EVENT.CLICKED, None)

        self.setContentView(input_screen)

    def onBackPressed(self, screen):
        """Hardware back / swipe back cancels the input."""
        self.cancel_input()
        return True

    def onStop(self, screen):
        if self.keyboard:
            WidgetAnimator.smooth_hide(self.keyboard)

    def cancel_input(self):
        """Finish without saving, returning a cancel result to the caller."""
        self.setResult(False, {
            "value": self._read_value(),
            "key": self.setting.get("key"),
            "ui": self.setting.get("ui", "textarea"),
        })
        self.finish()

    def radio_event_handler(self, event):
        if __debug__: logger.debug("radio_event_handler called")
        target_obj = event.get_target_obj()
        target_obj_state = target_obj.get_state()
        if __debug__: logger.debug("target_obj state %s is %s", target_obj.get_text(), target_obj_state)
        checked = target_obj_state & lv.STATE.CHECKED
        current_checkbox_index = target_obj.get_index()
        if __debug__: logger.debug("current_checkbox_index: %s", current_checkbox_index)
        if not checked:
            # Radio-button convention: clicking the already-selected option
            # must NOT un-select it, unless the caller opted in via
            # allow_deselect.
            if self.active_radio_index == current_checkbox_index:
                if getattr(self, '_radio_allow_deselect', False):
                    if __debug__: logger.debug("radio: un-check of active option %s (allow_deselect=True)", current_checkbox_index)
                    self.active_radio_index = -1
                else:
                    logger.warning("radio: ignoring un-check of active option %s (radios require exactly one)", current_checkbox_index)
                    target_obj.add_state(lv.STATE.CHECKED)
                    # A re-tap of the active option still counts as "selected":
                    # a preview hook wants to fire again (hear the sound again).
                    _notify_selected(self, current_checkbox_index)
            return
        else:
            if self.active_radio_index >= 0: # is there something to uncheck?
                old_checked = self.radio_container.get_child(self.active_radio_index)
                old_checked.remove_state(lv.STATE.CHECKED)
            self.active_radio_index = current_checkbox_index
            _notify_selected(self, current_checkbox_index)


    def create_radio_button(self, parent, text, index):
        cb = lv.checkbox(parent)
        cb.set_text(text)
        cb.set_width(lv.pct(100))
        cb.set_style_pad_ver(max(4, DisplayMetrics.min_dimension() // 40), lv.PART.MAIN)
        cb.add_flag(lv.obj.FLAG.EVENT_BUBBLE)
        # Add circular style to indicator for radio button appearance
        style_radio = lv.style_t()
        style_radio.init()
        style_radio.set_radius(lv.RADIUS_CIRCLE)
        cb.add_style(style_radio, lv.PART.INDICATOR)
        style_radio_chk = lv.style_t()
        style_radio_chk.init()
        style_radio_chk.set_bg_image_src(None)
        cb.add_style(style_radio_chk, lv.PART.INDICATOR | lv.STATE.CHECKED)
        return cb

    def gotqr_result_callback(self, result):
        if __debug__: logger.debug("QR capture finished, result: %s", result)
        if result.get("result_code"):
            data = result.get("data")
            if __debug__: logger.debug("Setting textarea data: %s", data)
            self._scanned_text = data
            self.textarea.set_text(data)
            _show_scan_warning(self, scan_check_warning(self.setting, data))

    def cambutton_cb(self, event):
        from ..content.intent import Intent
        if __debug__: logger.debug("cambutton clicked!")
        self.startActivityForResult(Intent(activity_class=CameraActivity).putExtra("scanqr_intent", True), self.gotqr_result_callback)

    def _read_value(self):
        ui = self.setting.get("ui")
        ui_options = self.setting.get("ui_options")
        if ui and ui == "radiobuttons" and ui_options:
            selected_idx = self.active_radio_index
            if selected_idx >= 0:
                return ui_options[selected_idx][1]
            return ""
        elif ui and ui == "checkboxes" and ui_options:
            return ",".join(
                val for cb, val in (self._checkboxes or ())
                if cb.get_state() & lv.STATE.CHECKED
            )
        elif ui and ui == "dropdown" and ui_options:
            selected_index = self.dropdown.get_selected()
            if __debug__: logger.debug("selected item: %s", selected_index)
            return ui_options[selected_index][1]
        elif ui and ui == "slider":
            return str(self.slider.get_value())
        elif self.textarea:
            return self.textarea.get_text()
        return ""

    def save_input(self):
        new_value = self._read_value()
        self.setResult(True, {
            "value": new_value,
            "key": self.setting.get("key"),
            "ui": self.setting.get("ui", "textarea"),
        })
        self.finish()
