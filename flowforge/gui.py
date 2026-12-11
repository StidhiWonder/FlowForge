import json
import logging
from tkinter import filedialog, messagebox

import customtkinter as ctk

from flowforge.engine import Worker
from flowforge.models import KINDS, ValidationError, decode
from flowforge.presentation import load_template, reorder, templates
from flowforge.studio_widgets import Dashboard, StepInspector, WorkflowCanvas

LOG=logging.getLogger(__name__)


class FlowForgeApp(ctk.CTk):
    def __init__(self,db):
        super().__init__()
        self.db=db
        self.worker=Worker(db)
        self.title("FlowForge | Workflow Automation Studio")
        self.geometry(f"{min(1440,self.winfo_screenwidth()-70)}x{min(880,self.winfo_screenheight()-100)}")
        self.minsize(1024,650)
        self.body={"id":"new-workflow","name":"New workflow","steps":[]}
        self.selected=None
        self.run_id=None
        self.running=True
        self.grid_columnconfigure(1,weight=1)
        self.grid_rowconfigure(1,weight=1)
        self.configure(fg_color=("#eaf0f7", "#101827"))
        header=ctk.CTkFrame(self,fg_color=("#e5eaf2","#111e33"),corner_radius=0)
        header.grid(row=0,column=0,columnspan=2,sticky="ew")
        ctk.CTkLabel(header,text="FLOWFORGE  /  AUTOMATION STUDIO  ·  1.1",font=ctk.CTkFont(size=23,weight="bold")).pack(side="left",padx=20,pady=16)
        self.health=ctk.CTkLabel(header,text="●  LOCAL WORKER",text_color="#22c55e")
        self.health.pack(side="right",padx=20)
        sidebar=ctk.CTkFrame(self,width=210,fg_color=("#dfe8f4", "#17253a"))
        sidebar.grid(row=1,column=0,sticky="nsew",padx=(12,6),pady=12)
        ctk.CTkLabel(sidebar,text="WORKFLOWS",font=ctk.CTkFont(weight="bold")).pack(pady=12)
        self.workflow_menu=ctk.CTkOptionMenu(sidebar,values=["(none)"],command=self.load)
        self.workflow_menu.pack(fill="x",padx=12,pady=5)
        for label,fn in [("New workflow · Ctrl+N",self.new),("Import JSON · Ctrl+O",self.import_json),("Load demo · Ctrl+D",self.demo),("Save · Ctrl+S",self.save),("Queue run · F5",self.enqueue),("Theme · Ctrl+T",self.theme)]:
            ctk.CTkButton(sidebar,text=label,command=lambda f=fn:self.safe(f)).pack(fill="x",padx=12,pady=5)
        ctk.CTkLabel(sidebar,text="TEMPLATES",font=ctk.CTkFont(weight="bold")).pack(pady=(18,4))
        self.template_menu=ctk.CTkOptionMenu(sidebar,values=list(templates()))
        self.template_menu.pack(fill="x",padx=12,pady=4)
        ctk.CTkButton(sidebar,text="Load template · Ctrl+L",command=lambda:self.safe(self.load_template)).pack(fill="x",padx=12,pady=4)
        ctk.CTkLabel(sidebar,text="Runs persist locally.\nNo code execution nodes.",justify="left").pack(padx=12,pady=20)
        self.tabs=ctk.CTkTabview(self)
        self.tabs.grid(row=1,column=1,sticky="nsew",padx=(6,12),pady=12)
        editor=self.tabs.add("Workflow editor")
        editor.grid_columnconfigure(0,weight=3,minsize=280)
        editor.grid_columnconfigure(1,weight=2,minsize=260)
        editor.grid_rowconfigure(2,weight=1)
        meta=ctk.CTkFrame(editor)
        meta.grid(row=0,column=0,columnspan=2,sticky="ew",pady=6)
        ctk.CTkLabel(meta,text="ID").pack(side="left",padx=8)
        self.key=ctk.CTkEntry(meta,width=170)
        self.key.pack(side="left",padx=6,pady=8)
        ctk.CTkLabel(meta,text="Name").pack(side="left",padx=8)
        self.name=ctk.CTkEntry(meta)
        self.name.pack(side="left",fill="x",expand=True,padx=6)
        bar=ctk.CTkFrame(editor,fg_color="transparent")
        bar.grid(row=1,column=0,columnspan=2,sticky="ew")
        self.kind=ctk.CTkOptionMenu(bar,values=sorted(KINDS))
        self.kind.pack(side="left",padx=4)
        for label,fn in [("Add step",self.add),("↑",lambda:self.move(-1)),("↓",lambda:self.move(1)),("Remove",self.remove),("Apply config",self.apply)]:
            ctk.CTkButton(bar,text=label,width=84,command=lambda f=fn:self.safe(f)).pack(side="left",padx=3,pady=4)
        self.nodes=WorkflowCanvas(editor,lambda i:self.safe(lambda:self.select(i)),lambda i,j:self.safe(lambda:self.drag_reorder(i,j)))
        self.nodes.grid(row=2,column=0,sticky="nsew",padx=(0,6),pady=6)
        self.inspector=StepInspector(editor,lambda error:messagebox.showerror("FlowForge",error,parent=self))
        self.inspector.grid(row=2,column=1,sticky="nsew",pady=6)
        ctk.CTkLabel(editor,text="RUN INPUT (JSON)").grid(row=3,column=0,columnspan=2,sticky="w")
        self.payload=ctk.CTkTextbox(editor,height=115,font=("Consolas",13))
        self.payload.grid(row=4,column=0,columnspan=2,sticky="ew",pady=5)
        self.put(self.payload,{})
        dashboard=self.tabs.add("Dashboard")
        self.dashboard=Dashboard(dashboard)
        self.dashboard.pack(fill="both",expand=True)
        history=self.tabs.add("Execution history")
        controls=ctk.CTkFrame(history)
        controls.pack(fill="x",pady=6)
        self.run_menu=ctk.CTkOptionMenu(controls,values=["(none)"],command=self.choose_run,width=370)
        self.run_menu.pack(side="left",padx=6,pady=6)
        for label,fn in [("Refresh",self.refresh),("Cancel queued",self.cancel),("Export JSON",self.export_run)]:
            ctk.CTkButton(controls,text=label,width=100,command=lambda f=fn:self.safe(f)).pack(side="left",padx=4)
        self.details=ctk.CTkTextbox(history,font=("Consolas",13))
        self.details.pack(fill="both",expand=True)
        schedules=self.tabs.add("Schedules")
        ctk.CTkLabel(schedules,text="Schedule selected workflow with current input").pack(anchor="w",pady=8)
        line=ctk.CTkFrame(schedules)
        line.pack(fill="x",pady=5)
        self.seconds=ctk.CTkEntry(line,placeholder_text="Interval seconds (5–86400)")
        self.seconds.insert(0,"30")
        self.seconds.pack(side="left",padx=5,pady=5)
        for label,fn in [("Enable / update",self.schedule),("Disable",self.disable),("Refresh",self.refresh)]:
            ctk.CTkButton(line,text=label,command=lambda f=fn:self.safe(f)).pack(side="left",padx=4)
        self.schedule_view=ctk.CTkTextbox(schedules,font=("Consolas",13))
        self.schedule_view.pack(fill="both",expand=True)
        self.status=ctk.CTkLabel(self,text="Ready",anchor="w")
        self.status.grid(row=2,column=0,columnspan=2,sticky="ew",padx=18,pady=(0,8))
        for key,fn in [("<Control-l>",self.load_template),("<Control-n>",self.new),("<Control-o>",self.import_json),("<Control-d>",self.demo),("<Control-s>",self.save),("<F5>",self.enqueue),("<Control-t>",self.theme),("<Control-Return>",self.apply),("<Control-Shift-A>",self.add),("<Control-Shift-Up>",lambda:self.move(-1)),("<Control-Shift-Down>",lambda:self.move(1)),("<Control-Delete>",self.remove),("<Control-r>",self.refresh),("<Control-e>",self.export_run),("<Control-Shift-C>",self.cancel),("<Control-Shift-S>",self.schedule),("<Control-Shift-D>",self.disable)]:
            self.bind(key,lambda event,f=fn:self.shortcut(f))
        for index,tab in enumerate(("Workflow editor","Dashboard","Execution history","Schedules"),1):
            self.bind(f"<Control-Key-{index}>",lambda event,t=tab:self.shortcut(lambda:self.tabs.set(t)))
        self.protocol("WM_DELETE_WINDOW",self.close)
        self.show_body(self.body)
        self.refresh()
        self.worker.start()
        self.after(1200,self.poll)

    def shortcut(self,fn):
        self.safe(fn)
        return "break"

    def safe(self,fn):
        try:
            return fn()
        except (ValueError,KeyError,OSError) as exc:
            LOG.warning("GUI operation rejected type=%s",type(exc).__name__)
            messagebox.showerror("FlowForge",str(exc),parent=self)
        except Exception:  # noqa: BLE001
            LOG.error("Unexpected GUI operation failure")
            messagebox.showerror("FlowForge","Operation failed. Check log.",parent=self)
        return None

    @staticmethod
    def put(widget,value):
        widget.configure(state="normal")
        widget.delete("1.0","end")
        widget.insert("1.0",json.dumps(value,ensure_ascii=False,indent=2))

    @staticmethod
    def read(widget):
        return decode(widget.get("1.0","end"))

    def show_body(self,body):
        self.body=body
        self.selected=None
        for widget,value in [(self.key,body["id"]),(self.name,body["name"])]:
            widget.delete(0,"end")
            widget.insert(0,value)
        self.draw_nodes()

    def new(self):
        self.show_body({"id":"new-workflow","name":"New workflow","steps":[]})
        self.put(self.payload,{})

    def load(self,key):
        if key!="(none)":
            self.safe(lambda:self.show_body(self.db.get(key)))

    def import_json(self):
        from flowforge.models import validate_workflow
        path=filedialog.askopenfilename(filetypes=[("JSON","*.json")])
        if path:
            from pathlib import Path
            self.show_body(validate_workflow(decode(Path(path).read_text(encoding="utf-8-sig"))))

    def demo(self):
        self.load_template("Order intake")

    def load_template(self,name=None):
        body,payload=load_template(name or self.template_menu.get())
        self.show_body(body)
        self.put(self.payload,payload)
        self.tabs.set("Workflow editor")
        self.status.configure(text="Template loaded — save or queue to run")
        LOG.info("Template loaded name=%s",name or self.template_menu.get())

    def draw_nodes(self):
        self.nodes.show(self.body["steps"],self.selected)
        self.nodes.update_states({})
        self.inspector.show(None if self.selected is None else self.body["steps"][self.selected])

    def select(self,i):
        if i == self.selected:
            return
        if self.selected is not None:
            self.apply()
        self.selected=i
        self.draw_nodes()

    def drag_reorder(self,source,target):
        self.apply()
        self.body["steps"]=reorder(self.body["steps"],source,target)
        self.selected=target
        self.draw_nodes()
        LOG.info("Step reordered from=%s to=%s",source,target)
        self.status.configure(text="Execution order changed — save to persist")

    def add(self):
        self.apply()
        kind=self.kind.get()
        existing={s["id"] for s in self.body["steps"]}
        i=1
        while f"step-{i}" in existing:
            i+=1
        if len(existing)>=25:
            raise ValidationError("Maximum 25 steps")
        defaults={"set":{"value":"{{input}}"},"template":{"text":"Hello"},"select":{"value":"{{input}}","path":"name"},"csv_summary":{"text":"{{input.csv}}"},"assert_equal":{"left":1,"right":1},"delay":{"seconds":1},"http_get":{"endpoint":"example"}}
        self.body["steps"].append({"id":f"step-{i}","type":kind,"config":defaults[kind],"retries":0})
        self.selected=len(self.body["steps"])-1
        self.draw_nodes()

    def apply(self):
        from flowforge.models import validate_workflow
        if self.selected is None:
            return
        value=self.inspector.value()
        steps=list(self.body["steps"])
        steps[self.selected]=value
        validate_workflow({"id":self.key.get(),"name":self.name.get(),"steps":steps})
        self.body["steps"]=steps
        self.draw_nodes()

    def move(self,direction):
        if self.selected is None:
            return
        i=self.selected
        j=i+direction
        steps=self.body["steps"]
        if 0<=j<len(steps):
            self.apply()
            steps=self.body["steps"]
            steps[i],steps[j]=steps[j],steps[i]
            self.selected=j
            self.draw_nodes()

    def remove(self):
        if self.selected is not None:
            self.body["steps"].pop(self.selected)
            self.selected=None
            self.draw_nodes()

    def save(self):
        self.apply()
        self.body["id"]=self.key.get()
        self.body["name"]=self.name.get()
        self.body=self.db.save(self.body)
        self.status.configure(text=f"Saved {self.body['id']}")
        self.refresh()
        return self.body["id"]

    def enqueue(self):
        payload=self.read(self.payload)
        key=self.save()
        self.run_id=self.db.enqueue(key,payload)
        self.tabs.set("Execution history")
        self.refresh()
        self.status.configure(text=f"Run queued: {self.run_id}")

    def schedule(self):
        self.db.schedule(self.save(),int(self.seconds.get()),self.read(self.payload))
        self.refresh()
    def disable(self):
        self.db.disable_schedule(self.key.get())
        self.refresh()
    def choose_run(self,value):
        self.run_id=None if value=="(none)" else value.split(" | ")[0]
        self.safe(self.refresh)
    def cancel(self):
        if self.run_id:
            self.db.cancel(self.run_id)
            self.refresh()
    def export_run(self):
        if not self.run_id:
            return
        from pathlib import Path
        path=filedialog.asksaveasfilename(defaultextension=".json",filetypes=[("JSON","*.json")])
        if path:
            Path(path).write_text(json.dumps(self.db.run(self.run_id),ensure_ascii=False,indent=2),encoding="utf-8")
            LOG.info("Run report exported id=%s",self.run_id)
    def refresh(self):
        keys=[w["id"] for w in self.db.workflows()]
        self.workflow_menu.configure(values=keys or ["(none)"])
        if self.key.get() in keys:
            self.workflow_menu.set(self.key.get())
        runs=self.db.runs()
        options=[f"{r['id']} | {r['status']}" for r in runs]
        self.run_menu.configure(values=options or ["(none)"])
        if self.run_id:
            self.put(self.details,self.db.run(self.run_id))
            self.details.configure(state="disabled")
            match=next((x for x in options if x.startswith(self.run_id+" |")),None)
            if match:
                self.run_menu.set(match)
        self.dashboard.show_metrics(self.db.dashboard())
        # Οι ενδείξεις αφορούν μόνο εκτέλεση με ίδιο αποθηκευμένο στιγμιότυπο.
        self.nodes.update_states(self.db.step_states(self.body | {"id":self.key.get(),"name":self.name.get()}))
        self.put(self.schedule_view,self.db.schedules())
        self.schedule_view.configure(state="disabled")
    def poll(self):
        if self.running:
            try:
                self.refresh()
            except Exception:  # noqa: BLE001
                LOG.warning("GUI refresh failed")
            self.after(1200,self.poll)
    def theme(self):
        ctk.set_appearance_mode("Light" if ctk.get_appearance_mode()=="Dark" else "Dark")
        self.nodes.paint()
        self.dashboard.paint()
    def close(self):
        if not self.worker.stop(.1):
            self.status.configure(text="Waiting for active workflow to finish…")
            self.after(500,self.close)
            return
        self.running=False
        self.destroy()


def launch(db):
    ctk.set_appearance_mode("Dark")
    ctk.set_default_color_theme("blue")
    FlowForgeApp(db).mainloop()
