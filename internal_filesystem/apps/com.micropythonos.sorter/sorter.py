from mpos import Activity, AppearanceManager, AudioManager, DisplayMetrics, Intent, SettingActivity, SharedPreferences, add_focus_highlight
from mpos.ui.input_manager import InputManager
import mpos.ui
import lvgl as lv
import heapq
import os
import random
import time


_EMOJI_FS_DIR = "builtin/res/emojis/32x32"
_EMOJI_DIR = "M:" + _EMOJI_FS_DIR + "/"
# Skip emojis that are too easily confused at game size; keep one face.
_EXCLUDED_EMOJIS = {
    "1F437.png", "1F43D.png", "1F49C.png", "1F4A9.png",
    "1F600.png", "1F601.png", "1F602.png", "1F605.png", "1F606.png", "1F607.png",
    "1F609.png", "1F60A.png", "1F60B.png", "1F60C.png", "1F60D.png", "1F60F.png",
    "1F612.png", "1F614.png", "1F618.png", "1F61C.png", "1F622.png", "1F62D.png",
    "1F631.png", "1F642.png", "1F644.png", "1F648.png", "1F914.png", "1F917.png",
    "1F926.png", "1F929.png", "1F92D.png", "1F937.png", "1F970.png", "1F973.png",
    "1F9E1.png", "263A-FE0F.png",
}
_EMOJIS = sorted([
    f for f in os.listdir(_EMOJI_FS_DIR)
    if f.endswith(".png") and f not in _EXCLUDED_EMOJIS
])

# Number of emoji indices to shuffle together. 20 is more than enough for any
# level (max 7 colors) while keeping the saved JSON small enough to inline in
# littlefs.
_MAX_EMOJI_ORDER = 20

# Difficulty scaling: (first level, filled tubes, capacity, spare tubes).
# One dimension changes at a time, with several levels to practise each setup.
_LEVEL_STEPS = (
    (1, 2, 3, 2),
    (4, 3, 3, 2),
    (7, 4, 3, 2),
    (11, 4, 4, 2),
    (16, 5, 4, 2),
    (21, 5, 5, 2),
    (26, 6, 5, 2),
)
_MAX_FILLED = 6
_MAX_CAPACITY = 5
_MAX_LEVEL = 100

# RTTTL sound cues for buzzer output.
_RTTTL_SELECT = "SortSel:d=16,o=7,b=250:8c"
_RTTTL_MOVE = "SortMove:d=16,o=6,b=250:8e"
_RTTTL_INVALID = "SortNo:d=16,o=5,b=200:8a,8a"
_RTTTL_WIN = "SortWin:d=8,o=6,b=160:c,e,g,c7,4e7"


def _shuffle(lst):
    for i in range(len(lst) - 1, 0, -1):
        j = random.randint(0, i)
        lst[i], lst[j] = lst[j], lst[i]


def _generate_emoji_order():
    """Return a shuffled sample of emoji indices from the full emoji pool."""
    count = min(_MAX_EMOJI_ORDER, len(_EMOJIS))
    order = list(range(len(_EMOJIS)))
    _shuffle(order)
    return order[:count]


def _top_run(tube):
    if not tube:
        return 0, None
    top = tube[-1]
    count = 0
    for i in range(len(tube) - 1, -1, -1):
        if tube[i] != top:
            break
        count += 1
    return count, top


def _can_move(source, target, capacity):
    if not source:
        return False
    if len(target) >= capacity:
        return False
    count, top = _top_run(source)
    if not target:
        return True
    tgt_count, tgt_top = _top_run(target)
    return top == tgt_top


def _apply_move(source, target, capacity):
    count, top = _top_run(source)
    if not target:
        move = min(count, capacity - len(target))
    else:
        tgt_count, tgt_top = _top_run(target)
        if top != tgt_top:
            return
        move = min(count, capacity - len(target))
    for _ in range(move):
        target.append(source.pop())


def _is_solved(tubes):
    """True when every color is fully gathered in one tube.

    Each non-empty tube must be uniform and no color may be split across
    multiple tubes. Empty tubes are allowed.
    """
    seen = set()
    for tube in tubes:
        if not tube:
            continue
        color = tube[0]
        for item in tube:
            if item != color:
                return False
        if color in seen:
            return False
        seen.add(color)
    return True


def _make_lcg(seed):
    state = seed & 0x7FFFFFFF

    def rand():
        nonlocal state
        state = (state * 1103515245 + 12345) & 0x7FFFFFFF
        return state

    return rand


def _shuffle_seeded(lst, rand_int):
    for i in range(len(lst) - 1, 0, -1):
        j = rand_int() % (i + 1)
        lst[i], lst[j] = lst[j], lst[i]


_YIELD_EVERY_STATES = 128


def _count_blocks(tubes):
    total = 0
    for tube in tubes:
        last = None
        for item in tube:
            if item != last:
                total += 1
                last = item
    return total


def _map_solution(tubes, capacity, path):
    actual = [list(t) for t in tubes]
    mapped = []
    for src_idx, tgt_idx in path:
        order = sorted(range(len(actual)), key=lambda k: tuple(actual[k]))
        src = order[src_idx]
        tgt = order[tgt_idx]
        _apply_move(actual[src], actual[tgt], capacity)
        mapped.append((src, tgt))
    return mapped


def _solve_path_iter(tubes, capacity, max_states, out=None, yield_every=_YIELD_EVERY_STATES):
    """Yield periodically while searching; append the path to *out*."""
    if _is_solved(tubes):
        if out is not None:
            out.append([])
        return
    colors = set()
    for tube in tubes:
        for item in tube:
            colors.add(item)
    filled = len(colors)
    start = tuple(sorted(tuple(t) for t in tubes))
    start_h = _count_blocks(start) - filled
    heap = [(3 * start_h, 0, 0, start)]
    parent = {start: (None, None, None)}
    gscore = {start: 0}
    counter = 0
    steps = 0
    while heap and len(parent) < max_states:
        _, _, g, state = heapq.heappop(heap)
        if gscore.get(state) != g:
            continue
        current = [list(t) for t in state]
        first_empty = -1
        for k, t in enumerate(current):
            if not t:
                first_empty = k
                break
        for i, src in enumerate(current):
            if not src:
                continue
            if i > 0 and state[i] == state[i - 1]:
                continue
            src_uniform = True
            first = src[0]
            for item in src:
                if item != first:
                    src_uniform = False
                    break
            for j, tgt in enumerate(current):
                if i == j:
                    continue
                if not tgt:
                    if j != first_empty or src_uniform:
                        continue
                if not _can_move(src, tgt, capacity):
                    continue
                new_tubes = [list(t) for t in state]
                _apply_move(new_tubes[i], new_tubes[j], capacity)
                new_state = tuple(sorted(tuple(t) for t in new_tubes))
                new_g = g + 1
                if new_g >= gscore.get(new_state, 1 << 30):
                    continue
                gscore[new_state] = new_g
                parent[new_state] = (state, i, j)
                counter += 1
                steps += 1
                if steps % yield_every == 0:
                    yield None
                if _is_solved(new_tubes):
                    path = [(i, j)]
                    cur = state
                    while parent[cur][0] is not None:
                        _, s, t = parent[cur]
                        path.append((s, t))
                        cur = parent[cur][0]
                    path.reverse()
                    if out is not None:
                        out.append(_map_solution(tubes, capacity, path))
                    return
                new_h = _count_blocks(new_state) - filled
                heapq.heappush(heap, (2 * new_g + 3 * new_h, counter, new_g, new_state))
    if out is not None:
        out.append([])


def _solve_path(tubes, capacity, max_states):
    out = []
    for _ in _solve_path_iter(tubes, capacity, max_states, out=out):
        pass
    return out[0]


def _generate_level_iter(filled, capacity, extra, rand_int, max_retries=30, out=None):
    balls = []
    for i in range(filled):
        balls.extend([i] * capacity)

    max_states = filled * 100

    tubes = []
    for attempt in range(1, max_retries + 1):
        yield attempt
        _shuffle_seeded(balls, rand_int)
        tubes = []
        pos = 0
        for _ in range(filled):
            tubes.append(list(balls[pos:pos + capacity]))
            pos += capacity
        for _ in range(extra):
            tubes.append([])
        if _is_solved(tubes):
            continue
        solution_out = []
        for _ in _solve_path_iter(tubes, capacity, max_states, out=solution_out):
            yield None
        solution = solution_out[0]
        if solution:
            if out is not None:
                out.append((tubes, solution))
            return

    if out is not None:
        out.append((tubes, []))


def _generate_level(filled, capacity, extra, rand_int, max_retries=30, progress_cb=None):
    out = []
    for tick in _generate_level_iter(
        filled, capacity, extra, rand_int, max_retries=max_retries, out=out
    ):
        if tick is not None and progress_cb:
            progress_cb(tick)
    return out[0]


def _level_params(level):
    level = max(1, min(level, _MAX_LEVEL))
    params = _LEVEL_STEPS[0][1:]
    for first_level, filled, capacity, extra in _LEVEL_STEPS:
        if level < first_level:
            break
        params = (filled, capacity, extra)
    return params


class Sorter(Activity):
    TUBE_BORDER = lv.color_hex(0x5D6D7E)

    SOUND_EFFECTS_SETTING = {
        "title": "Sound effects",
        "key": "sound_effects",
        "ui": "radiobuttons",
        "default_value": "true",
        "ui_options": [("On", "true"), ("Off", "false")],
    }

    def onCreate(self):
        self.screen = lv.obj()
        self._last_ts = 0
        self._win_timer = None
        self.popup_modal = None
        self.container = None
        self.tube_widgets = []
        self.level = 1
        self.score = 0
        self.moves = 0
        self.selected = -1
        self.tubes = []
        self.capacity = 0
        self.emoji_order = []
        self.shuffle_moves = []
        self._anim = None
        self._generation_timer = None
        self._generation_iter = None
        self._generation_overlay = None
        self._generation_label = None
        self._generation_result = []
        self.prefs = SharedPreferences(self.appFullName)
        self.highscore = self.prefs.get_int("highscore", 0)
        self.sound_effects = self._load_sound_effects()
        self.create_ui()
        self.setContentView(self.screen)
        self._check_autoload()

    def _new_game(self):
        """Start a brand new game (level 1) with a fresh emoji order."""
        self.level = 1
        self.score = 0
        self.emoji_order = _generate_emoji_order()
        self._start_level()

    def _start_level(self):
        filled, capacity, extra = _level_params(self.level)
        self.capacity = capacity
        self.moves = 0
        self.selected = -1
        s = 0
        for val in self.emoji_order:
            s = (s * 31 + val) & 0x7FFFFFFF
        rand = _make_lcg(s + self.level * 10007)

        self._cancel_generation()

        overlay = lv.obj(lv.layer_top())
        overlay.set_size(lv.pct(100), lv.pct(100))
        overlay.set_style_bg_opa(lv.OPA._20, 0)
        overlay.set_style_bg_color(lv.color_hex(0x000000), 0)
        label = lv.label(overlay)
        label.set_text("Generating level...")
        label.center()
        label.set_style_text_color(lv.color_hex(0xFFFFFF), 0)

        self._generation_overlay = overlay
        self._generation_label = label
        self._generation_result = []
        self._generation_iter = _generate_level_iter(
            filled, capacity, extra, rand, out=self._generation_result
        )
        self._generation_timer = lv.timer_create(self._generation_tick, 1, None)

    def _generation_tick(self, timer):
        if self._generation_iter is None:
            self._finish_generation()
            return
        try:
            attempt = next(self._generation_iter)
        except StopIteration:
            self._finish_generation()
            return
        except Exception:
            self._cancel_generation()
            return
        if attempt is not None and self._generation_label is not None:
            self._generation_label.set_text(f"Generating level, attempt {attempt}...")

    def _finish_generation(self):
        timer = self._generation_timer
        self._generation_timer = None
        if timer is not None:
            try:
                timer.delete()
            except Exception:
                pass
        self._generation_iter = None
        overlay = self._generation_overlay
        self._generation_overlay = None
        self._generation_label = None
        result = self._generation_result[0] if self._generation_result else None
        self._generation_result = []
        if result is None:
            if overlay is not None:
                overlay.delete()
            return
        self.tubes, self.shuffle_moves = result
        self.initial_tubes = [list(t) for t in self.tubes]
        if overlay is not None:
            overlay.delete()
        self.build_board()
        self.refresh_labels()

    def _cancel_generation(self):
        timer = self._generation_timer
        self._generation_timer = None
        if timer is not None:
            try:
                timer.delete()
            except Exception:
                pass
        self._generation_iter = None
        self._generation_result = []
        overlay = self._generation_overlay
        self._generation_overlay = None
        self._generation_label = None
        if overlay is not None:
            try:
                overlay.delete()
            except Exception:
                pass

    def create_ui(self):
        self.score_best_label = lv.label(self.screen)
        self.score_best_label.align(lv.ALIGN.TOP_LEFT, 10, 10)
        self.score_best_label.add_flag(lv.obj.FLAG.CLICKABLE)
        self.score_best_label.add_event_cb(self.on_highscore_tap, lv.EVENT.CLICKED, None)

        self.level_label = lv.label(self.screen)
        self.level_label.align(lv.ALIGN.TOP_MID, DisplayMetrics.pct_of_width(10), 10)

        self.moves_label = lv.label(self.screen)
        self.moves_label.align(lv.ALIGN.TOP_RIGHT, -10, 10)

        self.refresh_labels()

        settings_btn = lv.button(self.screen)
        settings_label = lv.label(settings_btn)
        settings_label.set_text(lv.SYMBOL.SETTINGS)
        settings_btn.align(lv.ALIGN.BOTTOM_LEFT, 0, 0)
        settings_btn.add_event_cb(self.on_settings, lv.EVENT.CLICKED, None)
        mpos.ui.add_focus_border(settings_btn)

        help_btn = lv.button(self.screen)
        help_label = lv.label(help_btn)
        help_label.set_text("?")
        help_btn.align_to(settings_btn, lv.ALIGN.OUT_RIGHT_MID, 4, 0)
        help_btn.add_event_cb(self.on_help, lv.EVENT.CLICKED, None)

        refresh_btn = lv.button(self.screen)
        refresh_label = lv.label(refresh_btn)
        refresh_label.set_text(lv.SYMBOL.REFRESH)
        refresh_btn.align_to(help_btn, lv.ALIGN.OUT_RIGHT_MID, 4, 0)
        refresh_btn.add_event_cb(self.on_refresh, lv.EVENT.CLICKED, None)

        reset_btn = lv.button(self.screen)
        reset_label = lv.label(reset_btn)
        reset_label.set_text("New Game")
        reset_btn.align(lv.ALIGN.BOTTOM_RIGHT, 0, 0)
        reset_btn.add_event_cb(self.on_reset, lv.EVENT.CLICKED, None)

    def build_board(self):
        if self.container:
            self.container.delete()
            self.container = None
        if not self.tubes:
            return

        self.container = lv.obj(self.screen)
        self.container.set_size(DisplayMetrics.width(), DisplayMetrics.pct_of_height(75))
        self.container.align(lv.ALIGN.CENTER, 0, 0)
        self.container.set_style_pad_all(0, 0)
        self.container.set_style_border_width(0, 0)
        self.container.set_style_bg_opa(lv.OPA.TRANSP, 0)
        self.container.remove_flag(lv.obj.FLAG.SCROLLABLE)
        self.container.set_scrollbar_mode(lv.SCROLLBAR_MODE.OFF)

        num_tubes = len(self.tubes)
        gap = 4
        tube_width = (DisplayMetrics.width() - (num_tubes - 1) * gap) // num_tubes
        if tube_width < 28:
            gap = 2
            tube_width = (DisplayMetrics.width() - (num_tubes - 1) * gap) // num_tubes
        tube_width = max(20, tube_width)
        game_h = DisplayMetrics.pct_of_height(75)
        max_tube_h = DisplayMetrics.pct_of_height(65)
        emoji_sz = max(14, min(32, tube_width - 4, int(max_tube_h // (self.capacity * 1.3))))
        spacing = int(emoji_sz * 1.3)
        tube_height = spacing * self.capacity
        lift_space = int(emoji_sz * 0.75)

        total_w = num_tubes * tube_width + (num_tubes - 1) * gap
        start_x = max(0, (DisplayMetrics.width() - total_w) // 2)
        total_h = tube_height + lift_space
        start_y = (game_h - total_h) // 2 + lift_space

        scale = int(256 * emoji_sz / 32)

        self.tube_borders = []
        self.emoji_images = []

        for idx in range(num_tubes):
            tube_x = start_x + idx * (tube_width + gap)

            border = lv.obj(self.container)
            border.set_size(tube_width, tube_height)
            border.set_pos(tube_x, start_y)
            border.set_style_bg_opa(lv.OPA.TRANSP, 0)
            border.set_style_border_color(self.TUBE_BORDER, 0)
            border.set_style_border_width(2, 0)
            border.set_style_radius(4, 0)
            border.remove_flag(lv.obj.FLAG.SCROLLABLE)
            border.set_scrollbar_mode(lv.SCROLLBAR_MODE.OFF)
            border.add_flag(lv.obj.FLAG.CLICKABLE)
            border.add_event_cb(lambda e, i=idx: self.on_tube(e, i), lv.EVENT.CLICKED, None)
            mpos.ui.add_focus_highlight(border, mode="bg")
            self.tube_borders.append(border)

            emoji_x = tube_x + (tube_width - emoji_sz) // 2
            items = self.tubes[idx]
            imgs = []
            for i, item in enumerate(items):
                emoji_y = start_y + tube_height - (i + 1) * spacing + (spacing - emoji_sz) // 2
                img = lv.image(self.container)
                img.remove_flag(lv.obj.FLAG.SCROLLABLE)
                img.set_src(_EMOJI_DIR + _EMOJIS[self.emoji_order[item]])
                img.set_size(emoji_sz, emoji_sz)
                img.set_scale(scale)
                img.set_pos(emoji_x, emoji_y)
                imgs.append(img)
            self.emoji_images.append(imgs)

        self.tube_widgets = self.tube_borders
        self._emoji_sz = emoji_sz
        if self.tube_borders:
            lv.group_focus_obj(self.tube_borders[0])

    def _animate_top_emoji(self, tube_idx, up):
        imgs = self.emoji_images[tube_idx]
        if not imgs:
            return
        top = imgs[-1]
        cur = top.get_y()
        offset = int(self._emoji_sz * 0.75)
        target = cur - offset if up else cur + offset

        anim = lv.anim_t()
        anim.init()
        anim.set_var(top)
        anim.set_values(cur, target)
        anim.set_duration(150)
        anim.set_path_cb(lv.anim_t.path_ease_in_out)
        anim.set_custom_exec_cb(lambda a, v: top.set_y(int(v)))
        anim.start()
        self._anim = anim

    def _restore_focus(self, idx):
        if idx < 0 or idx >= len(self.tube_widgets):
            return
        try:
            lv.group_focus_obj(self.tube_widgets[idx])
        except Exception:
            pass

    def refresh_labels(self):
        self.level_label.set_text(f"Level: {self.level}")
        self.moves_label.set_text(f"Moves: {self.moves}")
        best = max(self.score, self.highscore)
        self.score_best_label.set_text(f"Score/Best: {self.score}/{best}")
        if self.score > self.highscore and self.score > 0:
            self.score_best_label.set_style_text_color(lv.color_hex(0xE74C3C), lv.PART.MAIN)
        elif AppearanceManager.is_light_mode():
            self.score_best_label.set_style_text_color(lv.color_hex(0x000000), lv.PART.MAIN)
        else:
            self.score_best_label.set_style_text_color(lv.color_hex(0xFFFFFF), lv.PART.MAIN)

    def _play_rtttl(self, rtttl):
        if not self.sound_effects:
            return
        output = AudioManager.find_output_by_kind("buzzer")
        if output is None:
            return
        try:
            AudioManager.player(
                rtttl=rtttl,
                stream_type=AudioManager.STREAM_NOTIFICATION,
                volume=50,
                output=output,
            ).start()
        except Exception:
            pass

    def _autosave(self):
        editor = SharedPreferences(self.appFullName).edit()
        editor.put_int("autosave_level", self.level)
        editor.put_int("autosave_score", self.score)
        if self.emoji_order:
            editor.put_list("emoji_order", self.emoji_order)
        editor.commit()

    def _save_highscore(self):
        best = max(self.score, self.highscore)
        if best > self.highscore:
            self.highscore = best
            editor = SharedPreferences(self.appFullName).edit()
            editor.put_int("highscore", self.highscore)
            editor.commit()

    def _delete_autosave(self):
        editor = SharedPreferences(self.appFullName).edit()
        editor.put_int("autosave_level", 0)
        editor.put_int("autosave_score", 0)
        editor.commit()

    def _check_autoload(self):
        prefs = SharedPreferences(self.appFullName)
        saved_level = prefs.get_int("autosave_level", 0)
        saved_score = prefs.get_int("autosave_score", 0)
        if saved_level == 0 and saved_score == 0:
            self._new_game()
            return
        if saved_level == 1 and saved_score == 0:
            self._new_game()
            return

        mbox = lv.msgbox()
        mbox.set_width(DisplayMetrics.pct_of_width(75))
        mbox.add_text(f"Load best game:\nlevel {saved_level}, score {saved_score}?")

        yes_btn = mbox.add_footer_button("Yes")
        yes_btn.add_event_cb(
            lambda e: self._do_load(e, saved_level, saved_score),
            lv.EVENT.CLICKED, None
        )
        no_btn = mbox.add_footer_button("No")
        no_btn.add_event_cb(self._on_autoload_no, lv.EVENT.CLICKED, None)

        self.popup_modal = mbox

    def _load_emoji_order(self, prefs):
        """Load stored emoji order or generate a fresh one if invalid."""
        order = prefs.get_list("emoji_order", [])
        try:
            if (
                isinstance(order, list)
                and _MAX_FILLED <= len(order) <= _MAX_EMOJI_ORDER
                and len(set(order)) == len(order)
                and all(0 <= i < len(_EMOJIS) for i in order)
            ):
                return [int(i) for i in order]
        except Exception:
            pass
        return _generate_emoji_order()

    def _load_sound_effects(self):
        """Return the user's sound effects preference; defaults to enabled."""
        value = self.prefs.get_string("sound_effects", "true")
        return str(value).lower() != "false"

    def _do_load(self, event, saved_level, saved_score):
        self._close_popup()
        prefs = SharedPreferences(self.appFullName)
        self.emoji_order = self._load_emoji_order(prefs)
        self.level = saved_level
        self.score = saved_score
        self._start_level()

    def _on_autoload_no(self, event):
        self._close_popup()
        self._new_game()

    def on_highscore_tap(self, event):
        self._show_confirm_popup("Reset highscore?", self._on_reset_highscore_yes, self._on_reset_highscore_no)

    def _show_confirm_popup(self, message, yes_cb, no_cb):
        self._close_popup()

        mbox = lv.msgbox()
        mbox.set_width(DisplayMetrics.pct_of_width(75))
        mbox.add_text(message)

        yes_btn = mbox.add_footer_button("Yes")
        yes_btn.add_event_cb(yes_cb, lv.EVENT.CLICKED, None)
        no_btn = mbox.add_footer_button("No")
        no_btn.add_event_cb(no_cb, lv.EVENT.CLICKED, None)

        self.popup_modal = mbox

    def _close_popup(self, event=None):
        if self.popup_modal:
            try:
                self.popup_modal.close()
            except Exception:
                pass
            self.popup_modal = None

    def on_settings(self, event):
        self._close_popup()
        intent = Intent(activity_class=SettingActivity)
        intent.putExtra("prefs", self.prefs)
        intent.putExtra("setting", self.SOUND_EFFECTS_SETTING)
        self.startActivity(intent)

    def on_help(self, event):
        self._close_popup()
        if not self.shuffle_moves:
            mbox = lv.msgbox()
            mbox.set_width(DisplayMetrics.pct_of_width(75))
            mbox.add_text("No solution recorded for this level.")
            close_btn = mbox.add_footer_button("Close")
            close_btn.add_event_cb(self._close_popup, lv.EVENT.CLICKED, None)
            self.popup_modal = mbox
            return

        mbox = lv.msgbox()
        mbox.set_width(DisplayMetrics.pct_of_width(85))
        mbox.add_title("Help")

        content = mbox.get_content()
        content.set_height(DisplayMetrics.pct_of_height(55))
        content.set_flex_flow(lv.FLEX_FLOW.COLUMN)
        content.add_flag(lv.obj.FLAG.SCROLLABLE)

        lines = [f"Level {self.level} Solution:"]
        for i, (src, tgt) in enumerate(self.shuffle_moves, 1):
            lines.append(f"{i}: from {src + 1} to {tgt + 1}")

        for line in lines:
            label = lv.label(content)
            label.set_text(line)
            label.set_width(lv.pct(100))
            label.set_long_mode(lv.label.LONG_MODE.WRAP)
            add_focus_highlight(label)

        close_btn = mbox.add_footer_button("Close")
        close_btn.add_event_cb(self._close_popup, lv.EVENT.CLICKED, None)

        self.popup_modal = mbox

    def onPause(self, screen):
        InputManager.set_back_screen_disabled(False)
        InputManager.set_drawer_open_disabled(False)
        super().onPause(screen)

    def onResume(self, screen):
        self.sound_effects = self._load_sound_effects()
        InputManager.set_back_screen_disabled(True, cb=self._show_exit_confirm)
        InputManager.set_drawer_open_disabled(False)

    def _show_exit_confirm(self):
        self._show_confirm_popup("Exit the game?", self._do_exit, self._close_popup)

    def _do_exit(self, event):
        self._close_popup()
        self.finish()

    def _on_reset_highscore_yes(self, event):
        self.highscore = 0
        editor = SharedPreferences(self.appFullName).edit()
        editor.put_int("highscore", 0)
        editor.commit()
        self._delete_autosave()
        self._close_popup()
        self.refresh_labels()

    def _on_reset_highscore_no(self, event):
        self._close_popup()

    def on_tube(self, event, idx):
        now = time.ticks_ms()
        if time.ticks_diff(now, self._last_ts) < 50:
            return
        if idx < 0 or idx >= len(self.tubes):
            return

        if self.selected == -1:
            if self.tubes[idx]:
                self.selected = idx
                self._last_ts = now
                self._animate_top_emoji(idx, True)
                self._play_rtttl(_RTTTL_SELECT)
            return

        if self.selected == idx:
            self._animate_top_emoji(idx, False)
            self.selected = -1
            self._last_ts = now
            return

        src = self.tubes[self.selected]
        tgt = self.tubes[idx]
        if _can_move(src, tgt, self.capacity):
            self._last_ts = now
            _apply_move(src, tgt, self.capacity)
            self.moves += 1
            self.selected = -1
            self._play_rtttl(_RTTTL_MOVE)
            self.build_board()
            self._restore_focus(idx)
            self.refresh_labels()
            if _is_solved(self.tubes):
                self.on_win()
        else:
            self._animate_top_emoji(self.selected, False)
            self.selected = -1
            self._last_ts = now
            self._play_rtttl(_RTTTL_INVALID)

    def on_win(self):
        self._play_rtttl(_RTTTL_WIN)
        filled, capacity, extra = _level_params(self.level)
        min_moves = filled * capacity
        wasted = max(0, self.moves - min_moves)
        self.score += self.level * 10 + max(10, 100 - wasted * 5)
        self.refresh_labels()
        self._win_timer = lv.timer_create(self._advance_level, 1000, None)
        self._win_timer.set_repeat_count(1)

    def _advance_level(self, timer):
        self._win_timer = None
        self.level += 1
        self._autosave()
        self._last_ts = time.ticks_ms()
        self._start_level()

    def on_refresh(self, event):
        self._restart_level()

    def _restart_level(self):
        if self._win_timer:
            try:
                self._win_timer.delete()
            except Exception:
                pass
            self._win_timer = None
        self.moves = 0
        self.selected = -1
        if self.initial_tubes:
            self.tubes = [list(t) for t in self.initial_tubes]
        self.build_board()
        self._restore_focus(0)
        self.refresh_labels()
        self._autosave()

    def on_reset(self, event):
        self._show_confirm_popup("New game?", self._do_reset, self._close_popup)

    def _do_reset(self, event):
        self._close_popup()
        self._delete_autosave()
        if self._win_timer:
            try:
                self._win_timer.delete()
            except Exception:
                pass
            self._win_timer = None
        self._save_highscore()
        self._last_ts = time.ticks_ms()
        self._new_game()

    def onDestroy(self, screen):
        self._cancel_generation()
        self._autosave()
        self._save_highscore()
        self._close_popup()
        if self._win_timer:
            try:
                self._win_timer.delete()
            except Exception:
                pass
            self._win_timer = None
        if self.container:
            self.container.delete()
            self.container = None
