import logging

import lvgl as lv

from .display_metrics import DisplayMetrics

logger = logging.getLogger(__name__)


class TopBar:
    NOTIFICATIONS = "notifications"
    TEMPERATURE = "temperature"

    time_label = None
    time_timer = None
    temp_label = None
    temp_timer = None

    _left_row = None
    _labels = {}
    _default_providers = {}
    _providers = {}
    _hidden_slots = set()
    _items = {}
    _ready_callbacks = []

    @classmethod
    def set_provider(cls, slot, provider):
        cls._check_slot(slot)
        if provider is None:
            cls._providers.pop(slot, None)
        else:
            cls._providers[slot] = provider
        cls.refresh(slot)

    @classmethod
    def set_visible(cls, slot, visible):
        cls._check_slot(slot)
        if visible:
            cls._hidden_slots.discard(slot)
        else:
            cls._hidden_slots.add(slot)
        cls.refresh(slot)

    @classmethod
    def refresh(cls, slot):
        cls._check_slot(slot)
        label = cls._labels.get(slot)
        if label is None:
            return
        text = None
        if slot not in cls._hidden_slots:
            provider = cls._providers.get(slot) or cls._default_providers[slot]
            try:
                text = provider()
            except Exception as e:
                logger.error("Top bar provider for %s failed: %s", slot, e)
        if text is None:
            label.add_flag(lv.obj.FLAG.HIDDEN)
        else:
            label.set_text(str(text))
            label.remove_flag(lv.obj.FLAG.HIDDEN)

    @classmethod
    def add_item(cls, app_fullname, order=0):
        if cls._left_row is None:
            raise RuntimeError("The top bar does not exist yet, use TopBar.on_ready()")
        cls.remove_item(app_fullname)
        item = cls._create_row(cls._left_row)
        cls._items[app_fullname] = (order, item)
        first_index = cls.temp_label.get_index() + 1
        in_order = sorted((entry[0], name) for name, entry in cls._items.items())
        for position, (_, name) in enumerate(in_order):
            cls._items[name][1].move_to_index(first_index + position)
        return item

    @classmethod
    def remove_item(cls, app_fullname):
        entry = cls._items.pop(app_fullname, None)
        if entry is not None:
            entry[1].delete()

    @classmethod
    def on_ready(cls, callback):
        if cls._left_row is None:
            cls._ready_callbacks.append(callback)
        else:
            callback()

    @classmethod
    def _check_slot(cls, slot):
        if slot not in (cls.NOTIFICATIONS, cls.TEMPERATURE):
            raise ValueError("Unknown top bar slot: %s" % slot)

    @staticmethod
    def _create_row(parent):
        row = lv.obj(parent)
        row.set_size(lv.SIZE_CONTENT, lv.pct(100))
        row.set_style_pad_all(0, lv.PART.MAIN)
        row.set_style_pad_column(DisplayMetrics.pct_of_width(2), lv.PART.MAIN)
        row.set_style_border_width(0, lv.PART.MAIN)
        row.set_style_radius(0, lv.PART.MAIN)
        row.set_style_bg_opa(lv.OPA.TRANSP, lv.PART.MAIN)
        row.remove_flag(lv.obj.FLAG.SCROLLABLE)
        row.remove_flag(lv.obj.FLAG.CLICKABLE)
        row.set_flex_flow(lv.FLEX_FLOW.ROW)
        row.set_flex_align(lv.FLEX_ALIGN.START, lv.FLEX_ALIGN.CENTER, lv.FLEX_ALIGN.CENTER)
        return row

    @classmethod
    def _set_ready(cls, left_row, labels, default_providers):
        cls._labels = labels
        cls._default_providers = default_providers
        cls._left_row = left_row
        for slot in labels:
            cls.refresh(slot)
        callbacks = cls._ready_callbacks
        cls._ready_callbacks = []
        for callback in callbacks:
            try:
                callback()
            except Exception as e:
                logger.error("Top bar on_ready callback failed: %s", e)
