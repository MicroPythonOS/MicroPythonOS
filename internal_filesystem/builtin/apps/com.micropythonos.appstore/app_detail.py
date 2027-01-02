import logging

import lvgl as lv

from mpos import Activity, DownloadManager, AppManager, TaskManager, WidgetAnimator
from mpos import extent as extent_files
from mpos.ui import STAR_SYMBOL, add_focus_highlight
from blurhash import blurhash_to_image_dsc, generate_raw_app_icon

logger = logging.getLogger(__name__)

class AppDetail(Activity):

    action_label_install = "Install"
    action_label_uninstall = "Uninstall"

    # Widgets:
    install_button = None
    update_button = None
    progress_bar = None
    install_label = None
    long_desc_label = None
    version_label = None
    installed_version_label = None
    updated_label = None
    buttoncont = None
    publisher_label = None
    _open_button = None
    icon_image = None
    rate_cont = None
    _stars = None
    _selected_rating = 0
    _rated = False
    _submit_rating_btn = None
    _icon_download_started = False

    # Received from the Intent extras:
    app = None
    appstore = None

    def _open_app(self, app_fullname):
        AppManager.start_app(app_fullname)

    def _sync_open_button(self):
        if self._open_button is None:
            return
        if AppManager.is_installed_by_name(self.app.fullname):
            self._open_button.remove_flag(lv.obj.FLAG.HIDDEN)
        else:
            self._open_button.add_flag(lv.obj.FLAG.HIDDEN)

    def _sync_rate_cont(self):
        if self.rate_cont is None:
            return
        if AppManager.is_installed_by_name(self.app.fullname) and not self._rated:
            self.rate_cont.remove_flag(lv.obj.FLAG.HIDDEN)
        else:
            self.rate_cont.add_flag(lv.obj.FLAG.HIDDEN)

    def _on_star_click(self, idx):
        if self._rated:
            return
        self._selected_rating = idx + 1
        yellow = lv.palette_main(lv.PALETTE.YELLOW)
        gray = lv.color_hex(0x888888)
        for i, star in enumerate(self._stars):
            star.set_style_text_color(yellow if i <= idx else gray, lv.PART.MAIN)
        WidgetAnimator.smooth_show(self._submit_rating_btn, duration=200)

    def _on_submit_rating(self, e):
        self._rated = True
        WidgetAnimator.smooth_hide(self._submit_rating_btn, duration=200)
        thanks = lv.label(self.rate_cont)
        thanks.set_text("Rating submitted. Thanks!")
        thanks.set_style_text_font(lv.font_montserrat_16, lv.PART.MAIN)
        thanks.set_size(lv.pct(100), lv.SIZE_CONTENT)
        revision = getattr(self.app, "revision", None)
        if revision is not None:
            from appstore_core import report_badgehub_rating
            TaskManager.create_task(report_badgehub_rating(
                self.app.fullname, revision, self._selected_rating
            ))

    def _set_icon_widget(self):
        if self.app.icon_data:
            dsc = lv.image_dsc_t({
                'data_size': len(self.app.icon_data),
                'data': self.app.icon_data
            })
            scale = 256
            buf = None
        else:
            dsc, buf = blurhash_to_image_dsc(self.app.blur_hash, 16, 16)
            if dsc is None:
                dsc, buf = generate_raw_app_icon(self.app.fullname, 64)
                scale = 256
            else:
                scale = 4 * 256
        self.app._icon_dsc = dsc
        self.app._icon_buf = buf
        self.icon_image.set_src(dsc)
        self.icon_image.set_scale(scale)

    async def _download_icon(self):
        if not self.app.icon_url:
            return
        if __debug__: logger.debug("downloading icon for %s from %s", self.app.fullname, self.app.icon_url)
        try:
            self.app.icon_data = await TaskManager.wait_for(DownloadManager.download_url(self.app.icon_url), 5)
        except Exception as e:
            if __debug__: logger.debug("download of %s failed: %s", self.app.icon_url, e)
            self._icon_download_started = False
            return
        if self.app.icon_data:
            self._set_icon_widget()
            try:
                self.appstore._set_icon_widget(self.app)
            except Exception as e:
                if __debug__: logger.debug("could not update list icon for %s: %s", self.app.fullname, e)

    @staticmethod
    def _apply_default_styles(widget, border=0, radius=0, pad=0):
        """Apply common default styles to reduce repetition"""
        widget.set_style_border_width(border, lv.PART.MAIN)
        widget.set_style_radius(radius, lv.PART.MAIN)
        widget.set_style_pad_all(pad, lv.PART.MAIN)

    async def _update_progress(self, value, wait=True):
        """Update progress bar with optional wait"""
        self.progress_bar.set_value(value, wait)
        if wait:
            await TaskManager.sleep(1)

    def _show_progress_bar(self):
        """Show progress bar and reset to 0"""
        self.progress_bar.remove_flag(lv.obj.FLAG.HIDDEN)
        self.progress_bar.set_value(0, False)

    def _hide_progress_bar(self):
        """Hide progress bar and reset to 0"""
        self.progress_bar.set_value(0, False)
        self.progress_bar.add_flag(lv.obj.FLAG.HIDDEN)

    def onCreate(self):
        if __debug__: logger.debug("creating app detail screen")
        self.app = self.getIntent().extras.get("app")
        self.appstore = self.getIntent().extras.get("appstore")
        self._action_in_progress = False
        app_detail_screen = lv.obj()
        app_detail_screen.set_style_pad_all(5, lv.PART.MAIN)
        app_detail_screen.set_size(lv.pct(100), lv.pct(100))
        app_detail_screen.set_pos(0, 40)
        app_detail_screen.set_flex_flow(lv.FLEX_FLOW.COLUMN)

        headercont = lv.obj(app_detail_screen)
        self._apply_default_styles(headercont)
        headercont.set_flex_flow(lv.FLEX_FLOW.ROW)
        headercont.set_size(lv.pct(100), lv.SIZE_CONTENT)
        headercont.set_scrollbar_mode(lv.SCROLLBAR_MODE.OFF)
        self.icon_image = lv.image(headercont)
        self.icon_image.set_size(64, 64)
        self._set_icon_widget()
        detail_cont = lv.obj(headercont)
        self._apply_default_styles(detail_cont)
        detail_cont.set_flex_flow(lv.FLEX_FLOW.COLUMN)
        detail_cont.set_size(lv.pct(75), lv.SIZE_CONTENT)
        detail_cont.set_scrollbar_mode(lv.SCROLLBAR_MODE.OFF)
        name_row = lv.obj(detail_cont)
        self._apply_default_styles(name_row)
        name_row.set_flex_flow(lv.FLEX_FLOW.ROW)
        name_row.set_size(lv.pct(100), lv.SIZE_CONTENT)
        name_label = lv.label(name_row)
        name_label.set_text(self.app.name)
        name_label.set_style_text_font(lv.font_montserrat_24, lv.PART.MAIN)
        name_label.set_flex_grow(1)
        rating_avg = getattr(self.app, "rating_average", None)
        if rating_avg is not None and rating_avg > 0:
            rating_label = lv.label(name_row)
            rating_label.set_text("%s %.1f" % (STAR_SYMBOL, rating_avg))
            rating_label.set_style_text_font(lv.font_montserrat_16, lv.PART.MAIN)
            rating_label.set_size(lv.SIZE_CONTENT, lv.SIZE_CONTENT)
        self.publisher_label = lv.label(detail_cont)
        self.publisher_label.set_text(self.app.publisher or "Loading details...")
        self.publisher_label.set_style_text_font(lv.font_montserrat_16, lv.PART.MAIN)

        self.progress_bar = lv.bar(app_detail_screen)
        self.progress_bar.set_width(lv.pct(100))
        self.progress_bar.set_range(0, 100)
        self.progress_bar.add_flag(lv.obj.FLAG.HIDDEN)
        # Always have this button:
        self.buttoncont = lv.obj(app_detail_screen)
        self._apply_default_styles(self.buttoncont)
        self.buttoncont.set_flex_flow(lv.FLEX_FLOW.ROW)
        self.buttoncont.set_size(lv.pct(100), lv.SIZE_CONTENT)
        self.buttoncont.set_scrollbar_mode(lv.SCROLLBAR_MODE.OFF)
        self.add_action_buttons(self.buttoncont, self.app)
        self.rate_cont = lv.obj(app_detail_screen)
        self._apply_default_styles(self.rate_cont)
        self.rate_cont.set_size(lv.pct(100), lv.SIZE_CONTENT)
        self.rate_cont.set_flex_flow(lv.FLEX_FLOW.COLUMN)
        self.rate_cont.add_flag(lv.obj.FLAG.HIDDEN)
        rate_title = lv.label(self.rate_cont)
        rate_title.set_text("Rate this app")
        rate_title.set_style_text_font(lv.font_montserrat_16, lv.PART.MAIN)
        stars_row = lv.obj(self.rate_cont)
        self._apply_default_styles(stars_row)
        stars_row.set_size(lv.pct(100), lv.SIZE_CONTENT)
        stars_row.set_flex_flow(lv.FLEX_FLOW.ROW)
        stars_row.set_style_pad_ver(4, lv.PART.MAIN)
        stars_row.set_style_flex_main_place(lv.FLEX_ALIGN.SPACE_EVENLY, lv.PART.MAIN)
        self._stars = []
        for i in range(5):
            star = lv.label(stars_row)
            star.set_text(STAR_SYMBOL)
            star.set_style_text_font(lv.font_montserrat_24, lv.PART.MAIN)
            star.set_style_text_color(lv.color_hex(0x888888), lv.PART.MAIN)
            star.add_flag(lv.obj.FLAG.CLICKABLE)
            star.add_event_cb(lambda e, idx=i: self._on_star_click(idx), lv.EVENT.CLICKED, None)
            add_focus_highlight(star)
            self._stars.append(star)
        self._submit_rating_btn = lv.button(self.rate_cont)
        self._submit_rating_btn.set_size(lv.SIZE_CONTENT, 40)
        self._submit_rating_btn.set_style_pad_hor(12, lv.PART.MAIN)
        self._submit_rating_btn.add_flag(lv.obj.FLAG.HIDDEN)
        self._submit_rating_btn.add_event_cb(self._on_submit_rating, lv.EVENT.CLICKED, None)
        submit_label = lv.label(self._submit_rating_btn)
        submit_label.set_text("Submit Rating")
        submit_label.center()
        # version label:
        self.version_label = lv.label(app_detail_screen)
        self.version_label.set_width(lv.pct(100))
        self.version_label.set_long_mode(lv.label.LONG_MODE.WRAP)
        self.version_label.set_style_text_font(lv.font_montserrat_12, lv.PART.MAIN)
        self.version_label.align_to(self.install_button, lv.ALIGN.OUT_BOTTOM_MID, 0, lv.pct(5))
        self.version_label.set_text("Loading details...")
        add_focus_highlight(self.version_label)
        self.installed_version_label = lv.label(app_detail_screen)
        self.installed_version_label.set_width(lv.pct(100))
        self.installed_version_label.set_long_mode(lv.label.LONG_MODE.WRAP)
        self.installed_version_label.set_style_text_font(lv.font_montserrat_12, lv.PART.MAIN)
        self.installed_version_label.align_to(self.version_label, lv.ALIGN.OUT_BOTTOM_MID, 0, lv.pct(3))
        self.installed_version_label.add_flag(lv.obj.FLAG.HIDDEN)
        add_focus_highlight(self.installed_version_label)
        self.updated_label = lv.label(app_detail_screen)
        self.updated_label.set_width(lv.pct(100))
        self.updated_label.set_long_mode(lv.label.LONG_MODE.WRAP)
        self.updated_label.set_style_text_font(lv.font_montserrat_12, lv.PART.MAIN)
        self.updated_label.align_to(self.installed_version_label, lv.ALIGN.OUT_BOTTOM_MID, 0, lv.pct(3))
        self.updated_label.add_flag(lv.obj.FLAG.HIDDEN)
        add_focus_highlight(self.updated_label)
        self.long_desc_label = lv.label(app_detail_screen)
        self.long_desc_label.align_to(self.updated_label, lv.ALIGN.OUT_BOTTOM_MID, 0, lv.pct(5))
        self.long_desc_label.set_text(self.app.long_description or self.app.short_description or "Loading details...")
        self.long_desc_label.set_style_text_font(lv.font_montserrat_12, lv.PART.MAIN)
        self.long_desc_label.set_width(lv.pct(100))
        self.long_desc_label.set_long_mode(lv.label.LONG_MODE.WRAP)
        add_focus_highlight(self.long_desc_label)
        self._update_version_labels()

        if __debug__: logger.debug("loading app detail screen")
        self.setContentView(app_detail_screen)

    def onResume(self, screen):
        self._sync_open_button()
        self._sync_rate_cont()
        TaskManager.create_task(self.fetch_and_set_app_details())

    def _start_icon_download(self):
        if not self.app.icon_data and self.app.icon_url and not self._icon_download_started:
            self._icon_download_started = True
            lv.timer_create(lambda t: (t.delete(), TaskManager.create_task(self._download_icon())), 500, None)

    @staticmethod
    def _read_installed_version(app_fullname):
        for base in ("apps", "builtin/apps"):
            manifest = "%s/%s/MANIFEST.JSON" % (base, app_fullname)
            try:
                import ujson
                with open(manifest, "r") as f:
                    data = ujson.load(f)
                return data.get("version")
            except Exception:
                continue
        return None

    def _update_version_labels(self):
        remote = getattr(self.app, "_remote_version", None) or getattr(self.app, "version", None)
        installed_version = self._read_installed_version(self.app.fullname)
        if self.version_label is not None:
            if remote and installed_version:
                self.version_label.set_text("Available: %s (Installed: %s)" % (remote, installed_version))
            elif remote:
                self.version_label.set_text("Available: %s" % remote)
            else:
                self.version_label.set_text("Loading details...")
        installed_label = getattr(self, "installed_version_label", None)
        show_installed_label = bool(installed_version and not remote)
        if installed_label is not None:
            if show_installed_label:
                installed_label.set_text("Installed: %s" % installed_version)
                installed_label.remove_flag(lv.obj.FLAG.HIDDEN)
            else:
                installed_label.add_flag(lv.obj.FLAG.HIDDEN)
        updated_label = getattr(self, "updated_label", None)
        if updated_label is not None:
            updated_text = AppDetail._format_published_date(getattr(self.app, "_published_at", None))
            if updated_text:
                updated_label.set_text("Last updated: %s" % updated_text)
                updated_label.remove_flag(lv.obj.FLAG.HIDDEN)
            else:
                updated_label.add_flag(lv.obj.FLAG.HIDDEN)
            anchor = installed_label if show_installed_label else self.version_label
            if anchor is not None and hasattr(updated_label, "align_to"):
                updated_label.align_to(anchor, lv.ALIGN.OUT_BOTTOM_MID, 0, lv.pct(3))

    @staticmethod
    def _format_published_date(published_at):
        if not isinstance(published_at, str) or len(published_at) < 10:
            return None
        date_part = published_at[:10]
        if date_part[4] != "-" or date_part[7] != "-":
            return None
        return date_part

    def add_action_buttons(self, buttoncont, app):
        # clean() below deletes the current install button. If that is the
        # focused widget, LVGL would move focus to the next widget in the
        # group (the description label) when the details finish loading, so
        # remember it and put it back on the rebuilt button (issue #256).
        group = lv.group_get_default()
        install_had_focus = False
        if group is not None and self.install_button is not None:
            try:
                install_had_focus = group.get_focused() == self.install_button
            except lv.LvReferenceError:
                install_had_focus = False
        buttoncont.clean()
        buttoncont.set_style_pad_all(4, lv.PART.MAIN)
        buttoncont.set_style_pad_column(3, lv.PART.MAIN)
        if __debug__: logger.debug("adding (un)install button for url: %s", self.app.download_url)
        self.install_button = lv.button(buttoncont)
        self.install_button.set_style_pad_hor(3, lv.PART.MAIN)
        self.install_button.set_flex_grow(1)
        self.install_button.set_height(40)
        self.install_button.add_event_cb(lambda e, a=self.app: self.toggle_install(a), lv.EVENT.CLICKED, None)
        self.install_label = lv.label(self.install_button)
        self.install_label.center()
        self.set_install_label(self.app.fullname)
        self.update_button = None
        store_version = getattr(app, "_remote_version", None) or app.version
        if __debug__: logger.debug("update check: _remote_version=%s app.version=%s store_version=%s",
            getattr(app, "_remote_version", None), app.version, store_version)
        if store_version and AppManager.is_update_available(self.app.fullname, store_version):
            if __debug__: logger.debug("update available, adding update button")
            self.update_button = lv.button(buttoncont)
            self.update_button.set_style_pad_hor(3, lv.PART.MAIN)
            self.update_button.set_flex_grow(1)
            self.update_button.set_height(40)
            self.update_button.add_event_cb(lambda e, a=self.app: self.update_button_click(a), lv.EVENT.CLICKED, None)
            update_label = lv.label(self.update_button)
            update_label.set_text("Update")
            update_label.center()
        self._open_button = lv.button(buttoncont)
        self._open_button.set_style_pad_hor(3, lv.PART.MAIN)
        self._open_button.set_size(lv.SIZE_CONTENT, 40)
        self._open_button.add_event_cb(lambda e, a=self.app: self._open_app(a.fullname), lv.EVENT.CLICKED, None)
        open_label = lv.label(self._open_button)
        open_label.set_text(" Open ")
        open_label.center()
        self._sync_open_button()
        self._sync_rate_cont()
        self._update_version_labels()
        if install_had_focus:
            lv.group_focus_obj(self.install_button)

    async def fetch_and_set_app_details(self):
        await self.fetch_badgehub_app_details(self.app)
        if __debug__: logger.debug("app has version: %s", self.app.version)
        self._update_version_labels()
        self.long_desc_label.set_text(self.app.long_description)
        self.publisher_label.set_text(self.app.publisher)
        if not self._action_in_progress:
            self.add_action_buttons(self.buttoncont, self.app)
        self._sync_open_button()
        self._start_icon_download()

    def set_install_label(self, app_fullname):
        if AppManager.is_installed_by_name(app_fullname):
            action_label = self.action_label_uninstall
        else:
            action_label = self.action_label_install
        self.install_label.set_text(action_label)

    def toggle_install(self, app_obj):
        if __debug__: logger.debug("install button clicked for %s", app_obj)
        download_url = app_obj.download_url
        fullname = app_obj.fullname
        if __debug__: logger.debug("with %s and fullname %s", download_url, fullname)
        label_text = self.install_label.get_text()
        if label_text == self.action_label_install:
            if not download_url:
                if __debug__: logger.debug("no download_url yet, ignoring")
                return
            if __debug__: logger.debug("starting install task")
            self._action_in_progress = True
            self.install_button.add_state(lv.STATE.DISABLED)
            self.install_label.set_text("Please wait...")
            TaskManager.create_task(self.download_and_install(app_obj, f"apps/{fullname}"))
        elif label_text == self.action_label_uninstall:
            if __debug__: logger.debug("starting uninstall task")
            self._action_in_progress = True
            self.install_button.add_state(lv.STATE.DISABLED)
            self.install_label.set_text("Please wait...")
            TaskManager.create_task(self.uninstall_app(fullname))
    
    def update_button_click(self, app_obj):
        download_url = app_obj.download_url
        fullname = app_obj.fullname
        if __debug__: logger.debug("update button clicked for %s and fullname %s", download_url, fullname)
        if not download_url:
            if __debug__: logger.debug("no download_url yet, ignoring")
            return
        self._action_in_progress = True
        self.update_button.add_flag(lv.obj.FLAG.HIDDEN)
        self.install_button.add_state(lv.STATE.DISABLED)
        self.install_label.set_text("Please wait...")
        TaskManager.create_task(self.download_and_install(app_obj, f"apps/{fullname}"))

    async def uninstall_app(self, app_fullname):
        self._show_progress_bar()
        await self._update_progress(21)
        await self._update_progress(42)
        AppManager.uninstall_app(app_fullname)
        await self._update_progress(100, wait=False)
        self._hide_progress_bar()
        self._action_in_progress = False
        AppManager.refresh_apps()
        self.add_action_buttons(self.buttoncont, self.app)
        self._trigger_update_recheck()

    async def pcb(self, percent):
        if __debug__: logger.debug("pcb: %s", percent)
        scaled_percent_start = 5 # before 5% is preparation
        scaled_percent_finished = 60 # after 60% is unzip
        scaled_percent_diff = scaled_percent_finished - scaled_percent_start
        scale = 100 / scaled_percent_diff # 100 / 55 = 1.81
        scaled_percent = round(percent / scale)
        scaled_percent += scaled_percent_start
        self.progress_bar.set_value(scaled_percent, True)

    async def space_progress(self, phase, percent):
        """Called while an extent reservation defragments the filesystem."""
        if phase == extent_files.PHASE_SPACE or percent <= 0:
            self.install_label.set_text("Defragmenting storage...")
        else:
            self.install_label.set_text("Defragmenting storage... %d%%" % percent)
        # The download bar keeps its position; this is a separate phase.
        await TaskManager.sleep(1)

    async def download_and_install(self, app_obj, dest_folder):
        app_fullname = app_obj.fullname
        download_url_size = getattr(app_obj, "download_url_size", None)
        self._show_progress_bar()
        await self._update_progress(5)
        try:
            await AppManager.download_and_install_package(
                app_obj.download_url,
                app_fullname,
                download_url_size=download_url_size,
                progress_callback=self.pcb,
                space_callback=self.space_progress,
            )
        except Exception as e:
            logger.error("download failed: %s", e)
            if DownloadManager.is_network_error(e):
                self.install_label.set_text(f"Network error - check WiFi")
            elif "Not enough free space" in str(e):
                self.install_label.set_text(f"Not enough space")
            else:
                self.install_label.set_text(f"Download failed: {str(e)[:30]}")
            self.install_button.remove_state(lv.STATE.DISABLED)
            self._action_in_progress = False
            self._hide_progress_bar()
            return
        revision = getattr(app_obj, "revision", None)
        if revision is not None:
            from appstore_core import report_badgehub_install
            TaskManager.create_task(report_badgehub_install(app_obj.fullname, revision))
        await self._update_progress(100, wait=False)
        self._hide_progress_bar()
        self._action_in_progress = False
        AppManager.refresh_apps()
        self.add_action_buttons(self.buttoncont, self.app)
        self._trigger_update_recheck()

    def _trigger_update_recheck(self):
        """Ask AppUpdateManager to re-evaluate which apps need updates.

        Called after a successful install or uninstall so the notification and
        AppStore banner stay in sync without requiring a full app-index download.
        """
        try:
            AppManager.refresh_apps()
            from appstore_core import AppUpdateManager
            AppUpdateManager.get_instance().check_for_updates_now()
        except Exception as e:
            logger.warning("could not schedule update recheck: %s", e)

    async def fetch_badgehub_app_details(self, app_obj):
        from appstore_core import fetch_badgehub_project_details
        details_url = self.appstore._BADGEHUB_DETAILS_URL + "/" + app_obj.fullname
        result = await fetch_badgehub_project_details(details_url)
        if not result:
            return
        remote_version = result.get("version")
        if remote_version and not getattr(app_obj, "_remote_version", None):
            app_obj._remote_version = remote_version
        if result.get("download_url"):
            app_obj.download_url = result["download_url"]
            app_obj.download_url_size = result.get("download_url_size")
        if result.get("publisher"):
            app_obj.publisher = result["publisher"]
        if result.get("long_description"):
            app_obj.long_description = result["long_description"]
        if result.get("revision") is not None:
            app_obj.revision = result["revision"]
        if result.get("published_at"):
            app_obj._published_at = result["published_at"]
