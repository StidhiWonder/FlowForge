"""Επαναχρησιμοποιήσιμα στοιχεία του FlowForge Studio."""
import json
import tkinter as tk
from copy import deepcopy

import customtkinter as ctk

from flowforge.models import decode
from flowforge.presentation import COLORS, FIELDS, LABELS, make_step


def palette():
    if ctk.get_appearance_mode() == "Dark":
        return {"bg": "#101827", "panel": "#1b2a40", "line": "#354762", "text": "#e7eefb", "muted": "#a4b5cb", "dot": "#25354b"}
    return {"bg": "#eef3f9", "panel": "#ffffff", "line": "#bac8da", "text": "#18283c", "muted": "#52667e", "dot": "#d4deeb"}


class WorkflowCanvas(ctk.CTkFrame):
    SLOT = 94
    TOP = 35

    def __init__(self, master, on_select, on_reorder):
        super().__init__(master, corner_radius=10)
        self.on_select, self.on_reorder = on_select, on_reorder
        self.steps, self.states = [], {}
        self.selected = None
        self.drag = None
        self.canvas = tk.Canvas(self, highlightthickness=0, borderwidth=0)
        scroll = ctk.CTkScrollbar(self, command=self.canvas.yview)
        self.canvas.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y", padx=(0, 3))
        self.canvas.pack(side="left", fill="both", expand=True, padx=4, pady=4)
        self.canvas.bind("<Configure>", lambda _: self.paint())
        self.canvas.bind("<ButtonPress-1>", self.press)
        self.canvas.bind("<B1-Motion>", self.motion)
        self.canvas.bind("<ButtonRelease-1>", self.release)
        self.canvas.bind("<MouseWheel>", lambda e: self.canvas.yview_scroll(-1 if e.delta > 0 else 1, "units"))
        self.canvas.bind("<Button-4>", lambda _: self.canvas.yview_scroll(-1, "units"))
        self.canvas.bind("<Button-5>", lambda _: self.canvas.yview_scroll(1, "units"))

    def show(self, steps, selected):
        self.steps, self.selected = steps, selected
        self.paint()

    def update_states(self, states):
        if states != self.states:
            self.states = states
            if self.drag is None:
                self.paint()

    def paint(self):
        c, p = self.canvas, palette()
        c.configure(bg=p["bg"])
        c.delete("all")
        w = max(c.winfo_width(), 240)
        h = max(c.winfo_height(), self.TOP + len(self.steps)*self.SLOT + 48)
        c.configure(scrollregion=(0, 0, w, h))
        for x in range(12, w, 22):
            for y in range(12, h, 22):
                c.create_oval(x, y, x+2, y+2, fill=p["dot"], outline="")
        cx = w/2
        c.create_text(cx, 17, text="START  ·  INPUT", fill=p["muted"], font=("Segoe UI", 10, "bold"))
        if not self.steps:
            c.create_text(cx, 110, text="Add a step or load a template", fill=p["muted"], font=("Segoe UI", 12))
            return
        x1, x2 = max(14, cx-158), min(w-14, cx+158)
        for i, step in enumerate(self.steps):
            y = self.TOP+i*self.SLOT
            c.create_line(cx, y-15, cx, y, arrow="last", fill=p["muted"], width=2)
            active = i == self.selected
            color = COLORS.get(step["type"], "#60a5fa")
            c.create_rectangle(x1, y, x2, y+72, fill=p["panel"], outline="#3b82f6" if active else p["line"], width=2 if active else 1)
            c.create_rectangle(x1, y, x1+5, y+72, fill=color, outline="")
            c.create_text(x1+15, y+17, anchor="w", text=f"{i+1:02d}   {LABELS.get(step['type'], step['type'])}", fill=p["text"], font=("Segoe UI", 11, "bold"))
            c.create_text(x1+15, y+39, anchor="w", text=step["id"][:30], fill=p["muted"], font=("Segoe UI", 10))
            state = self.states.get(step["id"], "not run")
            state_color = {"succeeded": "#16a34a", "failed": "#dc2626", "running": "#2563eb", "retrying": "#d97706"}.get(state, p["muted"])
            c.create_text(x1+15, y+59, anchor="w", text=state.upper(), fill=state_color, font=("Segoe UI", 8, "bold"))
            c.create_text(x2-12, y+17, anchor="e", text="≡", fill=p["muted"], font=("Segoe UI", 14))
        c.create_text(cx, self.TOP+len(self.steps)*self.SLOT+6, text="END  ·  OUTPUT", fill=p["muted"], font=("Segoe UI", 10, "bold"))

    def press(self, event):
        y = self.canvas.canvasy(event.y)
        idx = int((y-self.TOP)//self.SLOT)
        if 0 <= idx < len(self.steps) and 0 <= y-(self.TOP+idx*self.SLOT) <= 72:
            self.drag = (idx, y)

    def motion(self, event):
        if self.drag is None:
            return
        y = self.canvas.canvasy(event.y)
        if event.y > self.canvas.winfo_height()-25:
            self.canvas.yview_scroll(1, "units")
        elif event.y < 25:
            self.canvas.yview_scroll(-1, "units")
        self.canvas.delete("drop")
        idx = max(0, min(len(self.steps)-1, int((y-self.TOP)//self.SLOT)))
        line_y = self.TOP+idx*self.SLOT-5
        self.canvas.create_line(12, line_y, self.canvas.winfo_width()-12, line_y, fill="#3b82f6", width=3, tags="drop")

    def release(self, event):
        if self.drag is None:
            return
        source, start = self.drag
        self.drag = None
        y = self.canvas.canvasy(event.y)
        target = max(0, min(len(self.steps)-1, int((y-self.TOP)//self.SLOT)))
        self.canvas.delete("drop")
        if abs(y-start) > 12 and target != source:
            self.on_reorder(source, target)
        else:
            self.on_select(source)


class StepInspector(ctk.CTkFrame):
    def __init__(self, master, on_error):
        super().__init__(master, corner_radius=10)
        self.on_error = on_error
        self.original = None
        self.mode = "Fields"
        self.widgets = {}
        ctk.CTkLabel(self, text="STEP INSPECTOR", font=ctk.CTkFont(size=15, weight="bold")).pack(anchor="w", padx=12, pady=(12, 4))
        self.switch = ctk.CTkSegmentedButton(self, values=["Fields", "JSON"], command=self.change_mode)
        self.switch.set(self.mode)
        self.switch.pack(fill="x", padx=12, pady=5)
        self.body = ctk.CTkScrollableFrame(self, fg_color="transparent")
        self.body.pack(fill="both", expand=True, padx=6, pady=6)
        self.show(None)

    def show(self, node):
        self.original = deepcopy(node)
        self.render()

    def render(self):
        for child in self.body.winfo_children():
            child.destroy()
        self.widgets = {}
        if self.original is None:
            ctk.CTkLabel(self.body, text="Select a node on the canvas", wraplength=230).pack(pady=25)
            return
        if self.mode == "JSON":
            self.raw = ctk.CTkTextbox(self.body, height=310, font=("Consolas", 13))
            self.raw.pack(fill="both", expand=True)
            self.raw.insert("1.0", json.dumps(self.original, indent=2, ensure_ascii=False))
            return
        node = self.original
        ctk.CTkLabel(self.body, text=LABELS[node["type"]], font=ctk.CTkFont(size=19, weight="bold")).pack(anchor="w", pady=5)
        for key, label, value in [("id", "Step ID", node["id"]), ("retries", "Retries (0–3)", str(node.get("retries", 0)))]:
            ctk.CTkLabel(self.body, text=label).pack(anchor="w")
            entry = ctk.CTkEntry(self.body)
            entry.insert(0, value)
            entry.pack(fill="x", pady=(0, 8))
            self.widgets[key] = entry
        for key, label, is_json in FIELDS[node["type"]]:
            ctk.CTkLabel(self.body, text=label).pack(anchor="w")
            value = node.get("config", {}).get(key, None if is_json else "")
            box = ctk.CTkTextbox(self.body, height=74, font=("Consolas", 12))
            box.pack(fill="x", pady=(0, 8))
            box.insert("1.0", json.dumps(value, ensure_ascii=False) if is_json else str(value))
            self.widgets[key] = box
        ctk.CTkLabel(self.body, text="References: {{input.name}} or {{steps.step-id}}.\nApply config before running.", wraplength=260, justify="left").pack(anchor="w", pady=8)

    def value(self):
        if self.original is None:
            return None
        if self.mode == "JSON":
            return decode(self.raw.get("1.0", "end"))
        fields = {k: self.widgets[k].get("1.0", "end-1c") for k, _, _ in FIELDS[self.original["type"]]}
        return make_step(self.original, self.widgets["id"].get(), self.widgets["retries"].get(), fields)

    def change_mode(self, mode):
        try:
            value = self.value()
            if value is not None:
                from flowforge.models import validate_workflow
                validate_workflow({"id": "preview", "name": "Preview", "steps": [value]})
            self.original = value
        except (ValueError, KeyError) as exc:
            self.switch.set(self.mode)
            self.on_error(str(exc))
            return
        self.mode = mode
        self.render()


class Dashboard(ctk.CTkFrame):
    def __init__(self, master):
        super().__init__(master, fg_color="transparent")
        self.labels = {}
        bar = ctk.CTkFrame(self, fg_color="transparent")
        bar.pack(fill="x", pady=10)
        for i, (key, title) in enumerate((("total", "Total runs"), ("rate", "Success rate"), ("failed", "Failed"), ("active", "Queued / running"), ("average", "Avg duration"))):
            bar.grid_columnconfigure(i, weight=1)
            card = ctk.CTkFrame(bar, corner_radius=10, fg_color=("#e2e8f0", "#1b2a40"))
            card.grid(row=0, column=i, padx=4, sticky="nsew")
            ctk.CTkLabel(card, text=title).pack(pady=(12, 3))
            label = ctk.CTkLabel(card, text="—", font=ctk.CTkFont(size=25, weight="bold"))
            label.pack(pady=(0, 12))
            self.labels[key] = label
        ctk.CTkLabel(self, text="Execution volume · last 7 UTC days", font=ctk.CTkFont(size=16, weight="bold")).pack(anchor="w", padx=8, pady=8)
        self.chart = tk.Canvas(self, height=250, highlightthickness=0)
        self.chart.pack(fill="both", expand=True, padx=5, pady=5)
        self.data = []
        self.chart.bind("<Configure>", lambda _: self.paint())
        self.caption = ctk.CTkLabel(self, text="Success rate = succeeded / (succeeded + failed). Average = completed executions only.", wraplength=700)
        self.caption.pack(pady=8)

    def show_metrics(self, info):
        values = {"total": str(info["total"]), "rate": "—" if info["rate"] is None else f'{info["rate"]:.1f}%', "failed": str(info["failed"]), "active": str(info["active"]), "average": "—" if info["average"] is None else f'{info["average"]:.2f}s'}
        for key, value in values.items():
            self.labels[key].configure(text=value)
        if self.data != info["days"]:
            self.data = info["days"]
            self.paint()

    def paint(self):
        c, p = self.chart, palette()
        c.configure(bg=p["bg"])
        c.delete("all")
        if not self.data:
            return
        w, h = max(c.winfo_width(), 200), max(c.winfo_height(), 100)
        span = (w-30)/len(self.data)
        maximum = max(1, *(item["total"] for item in self.data))
        for i, item in enumerate(self.data):
            x = 15+(i+.5)*span
            top = h-35-(h-65)*item["total"]/maximum
            c.create_rectangle(x-span*.28, top, x+span*.28, h-35, fill="#3b82f6", outline="")
            c.create_text(x, top-12, text=str(item["total"]), fill=p["text"])
            c.create_text(x, h-17, text=item["date"][5:], fill=p["muted"])
