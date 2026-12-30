import logging
import lvgl as lv
import time

from mpos import AppearanceManager, AppManager, Activity, DeviceInfo, DisplayMetrics, add_focus_highlight
from mpos.i18n import app_name as display_name
from mpos.ui.focus import enable_focus_borders

logger = logging.getLogger(__name__)

# Potential settings menu:
# - background image
# - show splash icon or not when starting an app

class Launcher(Activity):
    def __init__(self):
        super().__init__()
        self._last_app_list = None          # list of tuples (name, path)
        self._last_ui_built = False         # was UI built at least once?
        self._last_started_fullname = None  # fullname of the last app the user launched
        self._app_cont_map = {}             # fullname -> app_cont widget
        self._splash_fullname = None        # fullname of the app being launched (splash shown)
        self._splash_screen = None          # temporary splash screen shown before app launch
        self._screen = None                 # the launcher's own screen object
        self._k10 = False
        self._layout = None

    def onCreate(self):
        if __debug__: logger.debug("onCreate")

        try:
            self._k10 = DeviceInfo.get_hardware_id() == "unihiker_k10"
        except Exception:
            self._k10 = False
        if self._k10:
            enable_focus_borders()

        main_screen = lv.obj()
        main_screen.set_style_border_width(0, lv.PART.MAIN)
        main_screen.set_style_radius(0, lv.PART.MAIN)
        gap = max(4, DisplayMetrics.min_dimension() // 40)
        main_screen.set_style_pad_top(AppearanceManager.NOTIFICATION_BAR_HEIGHT + gap, lv.PART.MAIN)
        main_screen.set_style_pad_bottom(gap, lv.PART.MAIN)
        main_screen.set_style_pad_hor(gap, lv.PART.MAIN)
        main_screen.set_style_pad_column(0, lv.PART.MAIN)
        main_screen.set_style_pad_row(gap, lv.PART.MAIN)
        main_screen.set_flex_flow(lv.FLEX_FLOW.ROW_WRAP)
        main_screen.set_flex_align(lv.FLEX_ALIGN.START, lv.FLEX_ALIGN.START, lv.FLEX_ALIGN.START)
        self._screen = main_screen
        self.setContentView(main_screen)

    def onResume(self, screen):
        # If we were showing a splash, force a full rebuild to clean up
        self._exit_splash_mode(screen)

        current_apps = []
        for app in AppManager.get_app_list():
            if "Launcher" in app.categories:
                continue
            current_apps.append((display_name(app), app.installed_path))

        # Compare with the cached list – if identical we skip UI rebuild
        start = time.ticks_ms()
        rebuild_needed = True

        font_size = AppearanceManager.system_font_size()
        layout = (DisplayMetrics.width(), DisplayMetrics.height(), font_size)
        if (self._layout == layout and self._last_app_list is not None and
            len(self._last_app_list) == len(current_apps)):
            # element-wise compare (name, path)
            if all(a == b for a, b in zip(self._last_app_list, current_apps)):
                rebuild_needed = False

        if not rebuild_needed:
            end = time.ticks_ms()
            if __debug__: logger.debug("redraw took %dms (cached)", end - start)
            self._focus_last_or_first()
            return
        else:
            if __debug__: logger.debug("rebuild needed of launcher")

        # UI needs (re)building – clear screen and create widgets
        screen.clean()
        self._app_cont_map = {}

        # Grid parameters
        icon_size = 80 if DisplayMetrics.min_dimension() >= 600 else 64
        self._layout = layout
        font = AppearanceManager.system_font()
        gap = screen.get_style_pad_row(lv.PART.MAIN)
        available = DisplayMetrics.width() - 2 * gap
        columns = max(1, available // max(icon_size + 4, font_size * 6))
        # Centre the grid once so a short last row starts in column one.
        iconcont_width, remainder = divmod(available, columns)
        screen.set_style_pad_left(gap + remainder // 2, lv.PART.MAIN)
        screen.set_style_pad_right(gap + remainder - remainder // 2, lv.PART.MAIN)
        label_height = 2 * font.get_line_height() + 2
        iconcont_height = icon_size + gap // 2 + label_height

        for app in AppManager.get_app_list():
            if "Launcher" in app.categories or (app.fullname != "com.micropythonos.settings.wifi" and app.fullname.startswith("com.micropythonos.settings.")):
                # Ignore launchers and MPOS settings (except wifi)
                continue

            app_name = display_name(app)
            app_dir_fullpath = app.installed_path

            # ----- container ------------------------------------------------
            app_cont = lv.obj(screen)
            app_cont.set_size(iconcont_width, iconcont_height)
            app_cont.set_style_border_width(0, lv.PART.MAIN)
            app_cont.set_style_pad_all(0, lv.PART.MAIN)
            app_cont.set_style_bg_opa(lv.OPA.TRANSP, lv.PART.MAIN)
            app_cont.set_scrollbar_mode(lv.SCROLLBAR_MODE.OFF)
            app_cont.remove_flag(lv.obj.FLAG.SCROLLABLE)
            app_cont.add_flag(lv.obj.FLAG.CLICKABLE)

            # ----- icon ----------------------------------------------------
            image = lv.image(app_cont)
            if app.icon_data:
                image.set_src(lv.image_dsc_t({
                    'data_size': len(app.icon_data),
                    'data': app.icon_data
                }))
            else:
                image.set_src(lv.SYMBOL.IMAGE)
            image.align(lv.ALIGN.TOP_MID, 0, 0)
            image.set_size(icon_size, icon_size)
            if app.icon_data and icon_size > 64:
                # The launcher assets are 64 px. A larger widget alone adds padding.
                image.set_scale(icon_size * 256 // 64)

            # ----- label ---------------------------------------------------
            label = lv.label(app_cont)
            label.set_text(app_name)
            label.set_style_text_font(font, lv.PART.MAIN)
            label.set_style_text_line_space(2, lv.PART.MAIN)
            label.set_long_mode(lv.label.LONG_MODE.DOTS)
            label.set_size(iconcont_width - gap, label_height)
            label.align(lv.ALIGN.BOTTOM_MID, 0, 0)
            label.set_style_text_align(lv.TEXT_ALIGN.CENTER, lv.PART.MAIN)

            # ----- events --------------------------------------------------
            app_cont.add_event_cb(lambda e, fullname=app.fullname: self._launch_app(fullname), lv.EVENT.CLICKED, None)
            if self._k10:
                add_focus_highlight(app_cont, width=2)
            else:
                add_focus_highlight(app_cont)

            self._app_cont_map[app.fullname] = app_cont

        # Store the new representation for the next resume
        self._last_app_list = current_apps
        self._last_ui_built = True

        end = time.ticks_ms()
        if __debug__: logger.debug("launcher rebuild took %dms (full rebuild)", end - start)

        self._focus_last_or_first()

    def _launch_app(self, fullname):
        self._last_started_fullname = fullname

        # Uncomment to disable the splash screen display when starting an app:
        #AppManager.start_app(fullname)
        #return
        self._splash_fullname = fullname

        splash_screen = lv.obj()
        splash_screen.set_style_border_width(0, lv.PART.MAIN)
        splash_screen.set_style_radius(0, lv.PART.MAIN)
        splash_screen.set_scrollbar_mode(lv.SCROLLBAR_MODE.OFF)

        splash_cont = self._app_cont_map.get(fullname)
        if splash_cont:
            image = splash_cont.get_child(0)
            if image:
                splash_icon = lv.image(splash_screen)
                splash_icon.set_src(image.get_src())
                splash_icon.set_scale(384)
                splash_icon.align(lv.ALIGN.CENTER, 0, 0)

        self._splash_screen = splash_screen
        animation_time = 250
        lv.screen_load_anim(splash_screen, lv.SCREEN_LOAD_ANIM.OVER_LEFT, animation_time, 0, False)

        # Wait until after the animation so LVGL renders the splash before the app starts
        timer = lv.timer_create(lambda t: self._do_start_app(t, fullname), 2*animation_time, None).set_repeat_count(1)

    def _do_start_app(self, timer, fullname):
        start_result = AppManager.start_app(fullname)
        if __debug__: logger.debug("start_result=%s", start_result)

        # On failure restore the launcher icon grid immediately using our own
        # screen reference (lv.screen_active() would be unreliable here if a
        # new app screen was partially pushed before failing).
        if start_result is False:
            lv.screen_load_anim(self._screen, lv.SCREEN_LOAD_ANIM.OVER_RIGHT, 500, 0, True)
            self.onResume(self._screen)
        else:
            self._cleanup_splash_screen()

    def _cleanup_splash_screen(self):
        splash_screen = self._splash_screen
        if splash_screen is None:
            return
        self._splash_screen = None
        try:
            if splash_screen != lv.screen_active():
                splash_screen.delete()
        except Exception:
            pass

    def _exit_splash_mode(self, screen):
        if self._splash_fullname is None and self._splash_screen is None:
            return
        self._splash_fullname = None
        self._cleanup_splash_screen()
        screen.set_scrollbar_mode(lv.SCROLLBAR_MODE.AUTO)

    def _focus_first_usable_app(self):
        for fullname, target in self._app_cont_map.items():
            if fullname == "com.micropythonos.howto":
                # This K10-only fallback skips static HowTo and restores focus to another app.
                continue
            if target:
                lv.group_focus_obj(target)
                return True
        return False

    def _focus_last_or_first(self):
        if self._k10 and self._last_started_fullname in (None, "com.micropythonos.howto"):
            if self._focus_first_usable_app():
                return

        target = self._app_cont_map.get(self._last_started_fullname)
        if target:
            lv.group_focus_obj(target)
            return

        if self._k10:
            self._focus_first_usable_app()
