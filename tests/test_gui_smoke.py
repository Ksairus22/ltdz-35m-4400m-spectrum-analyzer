import time
import tkinter as tk
from ltdz_gui import App

def log(*x): print(*x, flush=True)

r = tk.Tk(); a = App(r)
log("auto:", a.sa is not None, a.info.get())

def start():
    a.f0.set("35"); a.f1.set("500"); a.npts.set("200")
    a.sweep(False); r.after(200, poll)

def poll():
    if a.busy:
        r.after(200, poll); return
    log("status:", a.status.get())
    log("track:", a.track.get())
    log("data:", None if not a.data else (len(a.data[0]), int(a.data[1].min()), int(a.data[1].max())))
    if a.data:
        a.set_ref(); log("ref:", a.ref_txt.get())
    a.gen.set("100"); a.gen_set(); log("gen:", a.status.get())
    r.after(500, finish)

def finish():
    a.on_close()

r.after(300, start); r.mainloop(); log("done")
