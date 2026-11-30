import time, json, os
import tkinter as tk
import numpy as np
from ltdz_gui import App
from ltdz_sa import raw_to_dbm

def log(*x): print(*x, flush=True)
r = tk.Tk(); a = App(r)
log("auto:", a.sa is not None, a.info.get(), a.track.get())

def start():
    a.f0.set("35"); a.f1.set("500"); a.npts.set("200")
    a.capture_cal(); r.after(300, poll)

def poll():
    if a.busy:
        r.after(300, poll); return
    log("cal status:", a.status.get())
    log("cal_txt:", a.cal_txt.get())
    log("file exists:", os.path.exists(a.cal_path))
    if a.cal:
        log("cal points:", len(a.cal["freqs_hz"]), "barrel:", a.cal["barrel_loss_db"])
        log("cal dbm first/last:", a.cal["dbm"][0], a.cal["dbm"][-1])
    a.sweep(False); r.after(300, poll2)

def poll2():
    if a.busy:
        r.after(300, poll2); return
    log("sweep status:", a.status.get(), "use_cal:", a.use_cal.get())
    fr, arr, _ = a.data
    cal = np.interp(fr, a.cal["freqs_hz"], a.cal["dbm"])
    y = np.array([raw_to_dbm(v) for v in arr]) - cal - a.barrel_loss()
    log("corrected: median %.3f dB, min %.2f, max %.2f" % (np.median(y), y.min(), y.max()))
    a.on_close()

r.after(300, start); r.mainloop(); log("done")
