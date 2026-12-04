# -*- coding: utf-8 -*-
"""
Плагин «Paint» для Deskify.
Растровый редактор: кисть, ластик, фигуры, заливка, текст, пипетка.

Зависимость (опционально): Pillow (pip install Pillow).
Без Pillow редактор работает, но недоступны: открытие/сохранение, заливка,
пипетка, отмена/повтор.

Источник истины — PIL.Image; tkinter.Canvas используется только для отображения
и предпросмотра фигур. Это позволяет корректно реализовать undo/redo/сохранение
без Ghostscript (postscript() из Tk без него не конвертируется через PIL).
"""

import os
from datetime import datetime


try:
    from PIL import Image, ImageTk, ImageDraw, ImageFont
    HAS_PIL = True
except ImportError:
    Image = ImageTk = ImageDraw = ImageFont = None
    HAS_PIL = False


# ============================================================
#  Палитра
# ============================================================

PALETTE = [
    "#000000", "#404040", "#808080", "#c0c0c0", "#ffffff",
    "#c0392b", "#e74c3c", "#e67e22", "#f1c40f", "#fef08a",
    "#27ae60", "#2ecc71", "#16a085", "#1abc9c", "#2980b9",
    "#3498db", "#8e44ad", "#9b59b6", "#e91e63", "#fbcfe8",
]

TOOLS = {
    "brush":   ("🖌 Кисть",        "ЛКМ — рисовать"),
    "eraser":  ("🧽 Ластик",       "ЛКМ — стирать"),
    "line":    ("╱ Линия",        "ЛКМ — тянуть линию"),
    "rect":    ("▭ Прямоугольник", "ЛКМ — растянуть"),
    "ellipse": ("◯ Эллипс",       "ЛКМ — растянуть"),
    "fill":    ("🪣 Заливка",      "ЛКМ — залить область"),
    "picker":  ("💧 Пипетка",      "ЛКМ — взять цвет"),
    "text":    ("T Текст",        "ЛКМ — поставить текст"),
}


_state = {
    "api": None,
    "app": None,
    "window": None,
    "canvas": None,
    "tool": "brush",
    "color": "#000000",
    "bg_color": "#ffffff",
    "width": 5,
    "last_x": None,
    "last_y": None,
    "shape_id": None,
    "start_x": None,
    "start_y": None,
    "undo_stack": [],
    "redo_stack": [],
    "canvas_w": 800,
    "canvas_h": 600,
    "ui": {},
    "image": None,       # PIL.Image — мастер-копия
}


# ============================================================
#  Утилиты
# ============================================================

def _hex_to_rgb(h):
    h = h.lstrip("#")
    return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))


def _rgb_to_hex(rgb):
    return "#{:02x}{:02x}{:02x}".format(*rgb[:3])


def _load_font(size):
    if not HAS_PIL:
        return None
    for name in ("segoeui.ttf", "arial.ttf", "DejaVuSans.ttf",
                 "LiberationSans-Regular.ttf"):
        try:
            return ImageFont.truetype(name, size)
        except (OSError, IOError):
            continue
    try:
        return ImageFont.load_default()
    except Exception:
        return None


# ============================================================
#  Работа с холстом
# ============================================================

def _clear_canvas(api):
    """Fallback без PIL: пустой Canvas с прямоугольником фона."""
    cv = _state["canvas"]
    if cv is None:
        return
    cv.delete("all")
    cv.create_rectangle(0, 0, _state["canvas_w"], _state["canvas_h"],
                        fill=_state["bg_color"], outline="", tags=("bg",))
    cv.tag_lower("bg")


def _refresh_canvas(api):
    """Полная перерисовка Canvas из мастер-изображения PIL."""
    cv = _state["canvas"]
    img = _state["image"]
    if cv is None:
        return
    if img is None:
        _clear_canvas(api)
        return
    tkimg = ImageTk.PhotoImage(img)
    cv.delete("all")
    cv.create_image(0, 0, anchor="nw", image=tkimg, tags=("bg",))
    cv.tag_lower("bg")
    cv.configure(scrollregion=(0, 0, img.width, img.height))
    _state["ui"]["_tkimg"] = tkimg  # держим ссылку, иначе GC удалит


def _push_undo(api):
    if not HAS_PIL or _state["image"] is None:
        return
    _state["undo_stack"].append(_state["image"].copy())
    if len(_state["undo_stack"]) > 40:
        _state["undo_stack"].pop(0)
    _state["redo_stack"].clear()


def _undo(api):
    if not HAS_PIL:
        api["toast"]("Отмена недоступна без Pillow", "error")
        return
    if not _state["undo_stack"]:
        api["toast"]("Нечего отменять", "info")
        return
    if _state["image"] is not None:
        _state["redo_stack"].append(_state["image"].copy())
    _state["image"] = _state["undo_stack"].pop()
    _refresh_canvas(api)


def _redo(api):
    if not HAS_PIL:
        api["toast"]("Повтор недоступен без Pillow", "error")
        return
    if not _state["redo_stack"]:
        api["toast"]("Нечего повторять", "info")
        return
    if _state["image"] is not None:
        _state["undo_stack"].append(_state["image"].copy())
    _state["image"] = _state["redo_stack"].pop()
    _refresh_canvas(api)


# ============================================================
#  Рисование в PIL
# ============================================================

def _pil_dot(color_hex, w, x, y):
    draw = ImageDraw.Draw(_state["image"])
    r = max(1, w) / 2
    draw.ellipse([x - r, y - r, x + r, y + r], fill=_hex_to_rgb(color_hex))


def _pil_line(color_hex, w, x1, y1, x2, y2):
    draw = ImageDraw.Draw(_state["image"])
    color = _hex_to_rgb(color_hex)
    draw.line([(x1, y1), (x2, y2)], fill=color, width=max(1, w))
    _pil_dot(color_hex, w, x1, y1)
    _pil_dot(color_hex, w, x2, y2)


def _pil_shape(tool, color_hex, w, sx, sy, ex, ey):
    if tool == "line":
        _pil_line(color_hex, w, sx, sy, ex, ey)
        return
    draw = ImageDraw.Draw(_state["image"])
    color = _hex_to_rgb(color_hex)
    x1, x2 = sorted((sx, ex))
    y1, y2 = sorted((sy, ey))
    if tool == "rect":
        draw.rectangle([x1, y1, x2, y2], outline=color, width=max(1, w))
    elif tool == "ellipse":
        draw.ellipse([x1, y1, x2, y2], outline=color, width=max(1, w))


# ============================================================
#  Обработчики мыши
# ============================================================

def _on_press(api, event):
    tool = _state["tool"]
    cv = _state["canvas"]

    _state["start_x"] = event.x
    _state["start_y"] = event.y
    _state["last_x"] = event.x
    _state["last_y"] = event.y

    if tool == "picker":
        _pick_color(api, event)
        return

    if tool == "fill":
        _flood_fill(api, event.x, event.y)
        return

    if tool == "text":
        _ask_text(api, event.x, event.y)
        return

    if tool in ("line", "rect", "ellipse"):
        _push_undo(api)
        color = _state["color"]
        w = _state["width"]
        if tool == "line":
            sid = cv.create_line(event.x, event.y, event.x, event.y,
                                 fill=color, width=w, capstyle="round")
        elif tool == "rect":
            sid = cv.create_rectangle(event.x, event.y, event.x, event.y,
                                      outline=color, width=w)
        else:
            sid = cv.create_oval(event.x, event.y, event.x, event.y,
                                 outline=color, width=w)
        _state["shape_id"] = sid
        return

    if tool in ("brush", "eraser"):
        _push_undo(api)
        color = _state["bg_color"] if tool == "eraser" else _state["color"]
        w = _state["width"]
        cv.create_line(event.x, event.y, event.x + 0.01, event.y + 0.01,
                       fill=color, width=w, capstyle="round", smooth=True,
                       tags=("draw",))
        if HAS_PIL and _state["image"] is not None:
            _pil_dot(color, w, event.x, event.y)


def _on_drag(api, event):
    tool = _state["tool"]
    cv = _state["canvas"]

    if tool in ("brush", "eraser"):
        if _state["last_x"] is None:
            return
        color = _state["bg_color"] if tool == "eraser" else _state["color"]
        w = _state["width"]
        cv.create_line(_state["last_x"], _state["last_y"], event.x, event.y,
                       fill=color, width=w, capstyle="round", smooth=True,
                       tags=("draw",))
        if HAS_PIL and _state["image"] is not None:
            _pil_line(color, w, _state["last_x"], _state["last_y"],
                      event.x, event.y)
        _state["last_x"] = event.x
        _state["last_y"] = event.y
        return

    if tool in ("line", "rect", "ellipse") and _state["shape_id"] is not None:
        sid = _state["shape_id"]
        sx, sy = _state["start_x"], _state["start_y"]
        try:
            cv.coords(sid, sx, sy, event.x, event.y)
        except Exception:
            pass


def _on_release(api, event):
    tool = _state["tool"]
    if tool in ("line", "rect", "ellipse") and _state["shape_id"] is not None:
        sx, sy = _state["start_x"], _state["start_y"]
        ex, ey = event.x, event.y
        if HAS_PIL and _state["image"] is not None:
            _pil_shape(tool, _state["color"], _state["width"], sx, sy, ex, ey)
        _state["shape_id"] = None
    _state["last_x"] = _state["last_y"] = None
    _state["start_x"] = _state["start_y"] = None


# ============================================================
#  Операции редактирования
# ============================================================

def _pick_color(api, event):
    if not HAS_PIL or _state["image"] is None:
        api["toast"]("Пипетка требует Pillow и загруженного холста", "error")
        return
    try:
        img = _state["image"]
        x = max(0, min(img.width - 1, event.x))
        y = max(0, min(img.height - 1, event.y))
        rgb = img.getpixel((x, y))
        _set_color(api, _rgb_to_hex(rgb))
    except Exception as e:
        api["toast"](f"Не удалось взять цвет: {e}", "error")


def _flood_fill(api, x, y):
    if not HAS_PIL or _state["image"] is None:
        api["toast"]("Заливка требует Pillow", "error")
        return
    img = _state["image"]
    if not (0 <= x < img.width and 0 <= y < img.height):
        return
    _push_undo(api)
    try:
        ImageDraw.floodfill(img, (x, y), _hex_to_rgb(_state["color"]), thresh=30)
    except Exception as e:
        api["toast"](f"Ошибка заливки: {e}", "error")
        return
    _refresh_canvas(api)


def _ask_text(api, x, y):
    from tkinter import simpledialog
    text = simpledialog.askstring("Текст", "Введите текст:",
                                  parent=_state["window"])
    if not text:
        return
    if HAS_PIL and _state["image"] is not None:
        _push_undo(api)
        size = max(10, _state["width"] * 3)
        font = _load_font(size)
        draw = ImageDraw.Draw(_state["image"])
        try:
            draw.text((x, y), text, fill=_hex_to_rgb(_state["color"]), font=font)
        except Exception as e:
            api["toast"](f"Ошибка текста: {e}", "error")
            return
        _refresh_canvas(api)
    else:
        cv = _state["canvas"]
        cv.create_text(x, y, text=text, fill=_state["color"],
                       font=("Segoe UI", max(10, _state["width"] * 3)),
                       anchor="nw", tags=("draw",))


# ============================================================
#  UI
# ============================================================

def _set_tool(api, name):
    if name not in TOOLS:
        return
    _state["tool"] = name
    for key, btn in _state["ui"].get("tool_buttons", {}).items():
        try:
            btn.configure(fg_color="#1f538d" if key == name else "gray30")
        except Exception:
            pass
    lbl = _state["ui"].get("hint")
    if lbl is not None:
        try:
            lbl.configure(text=TOOLS[name][1])
        except Exception:
            pass


def _set_color(api, hex_color):
    _state["color"] = hex_color
    swatch = _state["ui"].get("color_swatch")
    if swatch is not None:
        try:
            swatch.configure(fg_color=hex_color)
        except Exception:
            pass


def _pick_custom_color(api):
    from tkinter import colorchooser
    _, hex_color = colorchooser.askcolor(color=_state["color"],
                                         parent=_state["window"])
    if hex_color:
        _set_color(api, hex_color)


def _clear(api):
    if HAS_PIL:
        _push_undo(api)
        _state["image"] = Image.new("RGB",
                                     (_state["canvas_w"], _state["canvas_h"]),
                                     _hex_to_rgb(_state["bg_color"]))
        _refresh_canvas(api)
    else:
        _clear_canvas(api)


def _save_png(api):
    if not HAS_PIL:
        api["messagebox"].showerror("Paint", "Сохранение требует Pillow.")
        return
    img = _state["image"]
    if img is None:
        api["toast"]("Холст пуст", "error")
        return
    path = api["filedialog"].asksaveasfilename(
        title="Сохранить как PNG",
        defaultextension=".png",
        filetypes=[("PNG", "*.png"), ("JPEG", "*.jpg"), ("BMP", "*.bmp")],
        initialfile=f"paint_{datetime.now():%Y%m%d_%H%M%S}.png",
    )
    if not path:
        return
    try:
        img.save(path)
        api["toast"]("Сохранено", "success")
    except Exception as e:
        api["messagebox"].showerror("Ошибка", str(e))


def _open_image(api):
    if not HAS_PIL:
        api["messagebox"].showerror("Paint", "Открытие требует Pillow.")
        return
    path = api["filedialog"].askopenfilename(
        title="Открыть изображение",
        filetypes=[("Изображения", "*.png *.jpg *.jpeg *.gif *.bmp"),
                   ("Все файлы", "*.*")],
    )
    if not path:
        return
    try:
        img = Image.open(path).convert("RGB")
    except Exception as e:
        api["messagebox"].showerror("Ошибка", str(e))
        return
    w, h = img.size
    _state["canvas_w"] = w
    _state["canvas_h"] = h
    _state["image"] = img
    cv = _state["canvas"]
    cv.configure(width=w, height=h)
    _refresh_canvas(api)
    _state["undo_stack"].clear()
    _state["redo_stack"].clear()
    api["toast"](f"Загружено: {os.path.basename(path)}", "success")


def _new_canvas(api):
    from tkinter import simpledialog
    w = simpledialog.askinteger("Новый холст", "Ширина:", initialvalue=800,
                                 minvalue=50, maxvalue=4000,
                                 parent=_state["window"])
    if not w:
        return
    h = simpledialog.askinteger("Новый холст", "Высота:", initialvalue=600,
                                 minvalue=50, maxvalue=4000,
                                 parent=_state["window"])
    if not h:
        return
    _state["canvas_w"] = w
    _state["canvas_h"] = h
    cv = _state["canvas"]
    cv.configure(width=w, height=h)
    if HAS_PIL:
        _state["image"] = Image.new("RGB", (w, h),
                                     _hex_to_rgb(_state["bg_color"]))
        _refresh_canvas(api)
    else:
        _clear_canvas(api)
    _state["undo_stack"].clear()
    _state["redo_stack"].clear()


# ============================================================
#  Главное окно
# ============================================================

def _open_paint_window(api):
    win = _state.get("window")
    if win is not None:
        try:
            if win.winfo_exists():
                win.deiconify()
                win.lift()
                win.focus_force()
                return
        except Exception:
            pass

    ctk = api["ctk"]
    app = api["app"]

    win = ctk.CTkToplevel(app)
    win.title("🎨 Paint")
    win.geometry("1100x760")
    win.minsize(900, 600)
    _state["window"] = win
    _state["ui"] = {}

    if not HAS_PIL:
        warn = ctk.CTkFrame(win, fg_color="#7a3a10", corner_radius=6)
        warn.pack(fill="x", padx=12, pady=(10, 4))
        ctk.CTkLabel(
            warn,
            text="⚠ Открытие/сохранение, заливка, пипетка, отмена и повтор "
                 "недоступны без Pillow.\n"
                 "Установите пакет pillow: pip install Pillow",
            text_color="white", justify="left",
            font=ctk.CTkFont(size=12),
        ).pack(padx=10, pady=8, anchor="w")

    # ---------- Верхнее меню ----------
    menubar = ctk.CTkFrame(win, height=38)
    menubar.pack(fill="x", side="top", padx=8, pady=(6, 0))

    def act(text, command, color="transparent"):
        ctk.CTkButton(menubar, text=text, height=30, width=110, fg_color=color,
                      hover_color="gray30",
                      command=command).pack(side="left", padx=2, pady=3)

    act("🆕 Новый", lambda: _new_canvas(api))
    act("📂 Открыть", lambda: _open_image(api))
    act("💾 Сохранить PNG", lambda: _save_png(api))
    act("🧹 Очистить", lambda: _clear(api))
    act("↶ Отмена", lambda: _undo(api))
    act("↷ Повтор", lambda: _redo(api))

    # ---------- Инструменты ----------
    tools_frame = ctk.CTkFrame(win)
    tools_frame.pack(fill="x", padx=8, pady=6)

    _state["ui"]["tool_buttons"] = {}
    for key, (label, _hint) in TOOLS.items():
        b = ctk.CTkButton(tools_frame, text=label, height=32, width=130,
                          fg_color="gray30",
                          command=lambda k=key: _set_tool(api, k))
        b.pack(side="left", padx=2)
        _state["ui"]["tool_buttons"][key] = b

    ctk.CTkButton(tools_frame, text="⚙", width=32, height=32, fg_color="gray30",
                  command=lambda: _pick_custom_color(api)).pack(side="left",
                                                                 padx=(12, 2))

    swatch = ctk.CTkLabel(tools_frame, text="", width=32, height=32,
                          fg_color=_state["color"], corner_radius=4)
    swatch.pack(side="left", padx=4)
    _state["ui"]["color_swatch"] = swatch

    ctk.CTkLabel(tools_frame, text="Толщина:").pack(side="left", padx=(14, 4))
    width_var = ctk.IntVar(value=_state["width"])
    width_lbl = ctk.CTkLabel(tools_frame, text=str(_state["width"]), width=32)
    width_lbl.pack(side="left")

    def on_width(v):
        _state["width"] = int(float(v))
        width_lbl.configure(text=str(_state["width"]))

    w_slider = ctk.CTkSlider(tools_frame, from_=1, to=50, width=140,
                              variable=width_var, command=on_width)
    w_slider.pack(side="left", padx=(4, 14))

    # ---------- Палитра ----------
    palette_frame = ctk.CTkFrame(win)
    palette_frame.pack(fill="x", padx=8, pady=(0, 6))

    ctk.CTkLabel(palette_frame, text="Цвет:",
                 font=ctk.CTkFont(weight="bold")).pack(side="left", padx=(8, 6))

    def mk_color_btn(color_hex):
        return ctk.CTkButton(
            palette_frame, text="", width=24, height=24,
            fg_color=color_hex, hover_color=color_hex,
            border_width=1, border_color="#333",
            command=lambda c=color_hex: _set_color(api, c),
        )

    for c in PALETTE:
        mk_color_btn(c).pack(side="left", padx=1, pady=6)

    ctk.CTkButton(palette_frame, text="…", width=32, height=24,
                  fg_color="gray30",
                  command=lambda: _pick_custom_color(api)).pack(side="left",
                                                                 padx=6)

    # ---------- Холст ----------
    canvas_outer = ctk.CTkFrame(win, fg_color="transparent")
    canvas_outer.pack(fill="both", expand=True, padx=8, pady=(0, 6))

    xscroll = ctk.CTkScrollbar(canvas_outer, orientation="horizontal")
    yscroll = ctk.CTkScrollbar(canvas_outer, orientation="vertical")

    cv = api["tk"].Canvas(
        canvas_outer,
        width=_state["canvas_w"], height=_state["canvas_h"],
        bg=_state["bg_color"], highlightthickness=1,
        highlightbackground="#333",
        xscrollcommand=xscroll.set, yscrollcommand=yscroll.set,
        cursor="crosshair",
    )
    xscroll.configure(command=cv.xview)
    yscroll.configure(command=cv.yview)

    cv.grid(row=0, column=0, sticky="nsew")
    yscroll.grid(row=0, column=1, sticky="ns")
    xscroll.grid(row=1, column=0, sticky="ew")
    canvas_outer.rowconfigure(0, weight=1)
    canvas_outer.columnconfigure(0, weight=1)

    _state["canvas"] = cv
    cv.configure(scrollregion=(0, 0, _state["canvas_w"], _state["canvas_h"]))

    if HAS_PIL:
        _state["image"] = Image.new("RGB",
                                     (_state["canvas_w"], _state["canvas_h"]),
                                     _hex_to_rgb(_state["bg_color"]))
        _refresh_canvas(api)
    else:
        _clear_canvas(api)

    cv.bind("<Button-1>", lambda e: _on_press(api, e))
    cv.bind("<B1-Motion>", lambda e: _on_drag(api, e))
    cv.bind("<ButtonRelease-1>", lambda e: _on_release(api, e))

    def _bind(seq, func):
        def handler(event):
            func()
            return "break"
        win.bind(seq, handler)

    _bind("<Control-z>", lambda: _undo(api))
    _bind("<Control-y>", lambda: _redo(api))
    _bind("<Control-s>", lambda: _save_png(api))
    _bind("<Control-o>", lambda: _open_image(api))
    _bind("<Control-n>", lambda: _new_canvas(api))

    # ---------- Подвал ----------
    hint = ctk.CTkLabel(win, text=TOOLS[_state["tool"]][1],
                         font=ctk.CTkFont(size=11), text_color="gray60")
    hint.pack(fill="x", padx=14, pady=(0, 8))
    _state["ui"]["hint"] = hint

    _set_tool(api, _state["tool"])
    _set_color(api, _state["color"])

    def on_close():
        _state["window"] = None
        try:
            win.destroy()
        except Exception:
            pass

    win.protocol("WM_DELETE_WINDOW", on_close)


# ============================================================
#  Точка входа
# ============================================================

def register(api):
    _state["api"] = api
    _state["app"] = api["app"]

    api["add_plugin_button"](
        "🎨 Paint",
        lambda: _open_paint_window(api),
    )
