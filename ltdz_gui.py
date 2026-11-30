"""GUI: LTDZ 35M-4400M (WinNWT4-совместимая плата). Запуск: python ltdz_gui.py"""
import csv, json, os, threading, time, datetime
import tkinter as tk
from tkinter import ttk, filedialog, messagebox
import numpy as np
import matplotlib
matplotlib.use("TkAgg")
from matplotlib.figure import Figure
from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg
from ltdz_sa import LtdzSA, raw_to_dbm, MIN_HZ, MAX_HZ
try:
    from serial.tools import list_ports
except Exception:
    list_ports = None


class App:
    def __init__(self, root):
        self.root = root
        root.title("LTDZ 35M-4400M - анализатор спектра")
        root.geometry("1300x860")
        self.sa = None
        self.busy = False
        self.stop_flag = threading.Event()
        self.data = None
        self.maxhold = None
        self.cal = None
        self.cal_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "calibration.json")
        self.marker = None
        self.ui()
        self.refresh_ports()
        self.auto_connect()
        root.protocol("WM_DELETE_WINDOW", self.on_close)

    def auto_connect(self):
        try:
            sa = LtdzSA(self.port.get())
            ver = sa.version()
            if ver is None:
                sa.close()
                self.sa = None
                self.info.set(self.port.get() + ": нет ответа")
                return
            self.sa = sa
            self.info.set("%s: FW %s HW %s" % (self.port.get(), ver, sa.status()))
            self.btn_conn.config(text="Отключиться")
        except Exception:
            self.sa = None

    def ui(self):
        top = ttk.Frame(self.root, padding=6); top.pack(fill=tk.X)
        ttk.Label(top, text="Порт:").pack(side=tk.LEFT)
        self.port = tk.StringVar()
        self.port_cb = ttk.Combobox(top, textvariable=self.port, width=9, state="readonly")
        self.port_cb.pack(side=tk.LEFT, padx=4)
        ttk.Button(top, text="Обновить", command=self.refresh_ports).pack(side=tk.LEFT)
        self.btn_conn = ttk.Button(top, text="Подключиться", command=self.toggle_conn)
        self.btn_conn.pack(side=tk.LEFT, padx=6)
        self.info = tk.StringVar(value="не подключено")
        ttk.Label(top, textvariable=self.info, foreground="#555").pack(side=tk.LEFT, padx=8)
        self.track = tk.StringVar(value="S1: ?")
        ttk.Label(top, textvariable=self.track, foreground="#a05000").pack(side=tk.LEFT, padx=8)

        body = ttk.Frame(self.root, padding=6); body.pack(fill=tk.BOTH, expand=True)
        left = ttk.Frame(body, width=265); left.pack(side=tk.LEFT, fill=tk.Y, padx=(0, 6))
        left.pack_propagate(False)

        g = ttk.LabelFrame(left, text="Свип", padding=6); g.pack(fill=tk.X, pady=3)
        self.f0 = tk.StringVar(value="35")
        self.f1 = tk.StringVar(value="4400")
        self.npts = tk.StringVar(value="800")
        for r, (t, v) in enumerate((("Начало, МГц", self.f0), ("Конец, МГц", self.f1), ("Точек", self.npts))):
            ttk.Label(g, text=t).grid(row=r, column=0, sticky="w")
            ttk.Entry(g, textvariable=v, width=11).grid(row=r, column=1, sticky="we", pady=1)
        g.columnconfigure(1, weight=1)
        row = ttk.Frame(g); row.grid(row=3, column=0, columnspan=2, sticky="we", pady=(5, 0))
        self.btn_sweep = ttk.Button(row, text="Свип", command=lambda: self.sweep(False))
        self.btn_sweep.pack(side=tk.LEFT, expand=True, fill=tk.X)
        self.btn_cont = ttk.Button(row, text="Непрерывно", command=self.toggle_cont)
        self.btn_cont.pack(side=tk.LEFT, expand=True, fill=tk.X, padx=2)
        ttk.Button(row, text="Стоп", command=self.stop_flag.set).pack(side=tk.LEFT, expand=True, fill=tk.X)
        self.hold = tk.BooleanVar(value=False)
        ttk.Checkbutton(g, text="Max Hold", variable=self.hold, command=self.reset_hold).grid(row=4, column=0, sticky="w")
        ttk.Button(g, text="Сброс", command=self.reset_hold).grid(row=4, column=1, sticky="e")

        g = ttk.LabelFrame(left, text="Отображение / калибровка", padding=6); g.pack(fill=tk.X, pady=3)
        self.scale = tk.StringVar(value="dbm")
        ttk.Radiobutton(g, text="dBm (условная шкала)", value="dbm", variable=self.scale, command=self.redraw).pack(anchor="w")
        ttk.Radiobutton(g, text="Сырые ADC", value="raw", variable=self.scale, command=self.redraw).pack(anchor="w")
        self.use_cal = tk.BooleanVar(value=False)
        ttk.Checkbutton(g, text="Учитывать калибровку (файл)", variable=self.use_cal, command=self.toggle_cal).pack(anchor="w")
        self.cal_txt = tk.StringVar(value="калибровка не снята")
        ttk.Label(g, textvariable=self.cal_txt, foreground="#555", wraplength=240).pack(anchor="w")
        row = ttk.Frame(g); row.pack(fill=tk.X, pady=2)
        ttk.Label(row, text="Потери бочки, дБ").pack(side=tk.LEFT)
        self.barrel = tk.StringVar(value="0.05")
        ttk.Entry(row, textvariable=self.barrel, width=6).pack(side=tk.LEFT, padx=4)
        ttk.Button(g, text="Снять калибровку", command=self.capture_cal).pack(fill=tk.X, pady=2)

        g = ttk.LabelFrame(left, text="Генератор / tracking", padding=6); g.pack(fill=tk.X, pady=3)
        ttk.Label(g, text="«Установить» меняет частоту только на RF OUT,\nна графике это не видно.\nПри свипе выход идёт за анализатором\n(так и должно быть, это режим S21).\nCW на одной частоте — только в паузе;\nвстроенным детектором не проверяется.",
                  foreground="#a05000", justify="left").pack(anchor="w")
        ttk.Label(g, text="Частота, МГц").pack(anchor="w", pady=(5, 0))
        self.gen = tk.StringVar(value="100")
        ttk.Entry(g, textvariable=self.gen).pack(fill=tk.X)
        row = ttk.Frame(g); row.pack(fill=tk.X, pady=3)
        ttk.Button(row, text="Установить", command=self.gen_set).pack(side=tk.LEFT, expand=True, fill=tk.X)
        ttk.Button(row, text="Выход OFF", command=self.gen_off).pack(side=tk.LEFT, expand=True, fill=tk.X, padx=2)
        ttk.Button(g, text="Zero-span (время)", command=self.zero_span).pack(fill=tk.X)
        self.gen_state = tk.StringVar(value="Выход: —")
        ttk.Label(g, textvariable=self.gen_state, foreground="#0050a0").pack(anchor="w", pady=(3, 0))

        g = ttk.LabelFrame(left, text="Файлы", padding=6); g.pack(fill=tk.X, pady=3)
        ttk.Button(g, text="Сохранить CSV", command=self.save_csv).pack(fill=tk.X, pady=1)
        ttk.Button(g, text="Сохранить PNG", command=self.save_png).pack(fill=tk.X, pady=1)

        right = ttk.Frame(body); right.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        self.fig = Figure(figsize=(8, 5), dpi=100)
        self.ax = self.fig.add_subplot(111)
        self.canvas = FigureCanvasTkAgg(self.fig, master=right)
        self.canvas.get_tk_widget().pack(fill=tk.BOTH, expand=True)
        self.canvas.mpl_connect("button_press_event", self.on_click)
        self.status = tk.StringVar(value="Готово")
        ttk.Label(self.root, textvariable=self.status, relief=tk.SUNKEN, anchor="w").pack(fill=tk.X)

    # ---------- порт ----------
    def refresh_ports(self):
        ports, best = [], None
        if list_ports:
            for p in list_ports.comports():
                ports.append(p.device)
                txt = ((p.description or "") + " " + (p.hwid or "")).upper()
                if best is None and ("CH340" in txt or "USB-SERIAL" in txt or "USB\\" in txt):
                    best = p.device
        if not ports:
            ports = ["COM6"]
        if best is None:
            best = "COM6" if "COM6" in ports else ports[0]
        self.port_cb["values"] = ports
        if self.port.get() not in ports:
            self.port.set(best)

    def toggle_conn(self):
        if self.sa:
            self.stop_flag.set(); time.sleep(0.05)
            try:
                self.sa.close()
            except Exception:
                pass
            self.sa = None
            self.btn_conn.config(text="Подключиться")
            self.info.set("не подключено")
            return
        try:
            sa = LtdzSA(self.port.get())
            ver = sa.version()
            if ver is None:
                sa.close()
                self.sa = None
                self.status.set(self.port.get() + ": нет ответа (проверьте кабель/порт)")
                return
            self.sa = sa
            self.info.set("%s: FW %s HW %s" % (self.port.get(), ver, sa.status()))
            self.btn_conn.config(text="Отключиться")
        except Exception as e:
            self.sa = None
            messagebox.showerror("Порт", str(e))

    # ---------- свип ----------
    def sweep(self, cont):
        if not self.sa or self.busy:
            return
        try:
            f0 = float(self.f0.get().replace(",", ".")) * 1e6
            f1 = float(self.f1.get().replace(",", ".")) * 1e6
            n = int(self.npts.get())
        except ValueError:
            messagebox.showerror("Параметры", "Проверьте начало/конец/точек"); return
        if f0 < MIN_HZ or f1 > MAX_HZ or f0 >= f1:
            messagebox.showerror("Диапазон", "35...4400 МГц, начало < конец"); return
        self.busy = True; self.stop_flag.clear()
        self.btn_sweep.config(state="disabled"); self.btn_cont.config(text="Остановить")
        threading.Thread(target=self.loop, args=(f0, f1, n, cont), daemon=True).start()

    def toggle_cont(self):
        if self.busy:
            self.stop_flag.set()
        else:
            self.sweep(True)

    def loop(self, f0, f1, n, cont):
        settle = True
        err = None
        while not self.stop_flag.is_set():
            try:
                t0 = time.time()
                fr, a, b = self.sa.sweep(f0, f1, n, settle=settle)
                settle = False
                self.root.after(0, self.apply, fr, a, b, time.time() - t0)
            except Exception as e:
                if not settle:
                    settle = True
                    try:
                        self.sa._drain(quiet=0.3, max_time=2.0)
                    except Exception:
                        pass
                    continue
                err = str(e)
                break
            if not cont:
                break
            time.sleep(0.02)
        if err:
            self.root.after(0, self.show_error, err)
        self.root.after(0, self.done)

    def show_error(self, msg):
        self.status.set("Ошибка: " + msg)

    def done(self):
        self.busy = False
        self.btn_sweep.config(state="normal"); self.btn_cont.config(text="Непрерывно")

    def apply(self, fr, a, b, dt):
        self.data = (np.array(fr, float), np.array(a, float), np.array(b, float))
        if self.hold.get():
            if self.maxhold is None or len(self.maxhold) != len(a):
                self.maxhold = np.array(a, float)
            else:
                self.maxhold = np.maximum(self.maxhold, np.array(a, float))
        self.status.set("точек %d, свип %.2f с, raw %d...%d" % (len(fr), dt, min(a), max(a)))
        med = float(np.median(a))
        self.track.set("S1: ON (сквозная)" if med > 250 else "S1: OFF / нет сигнала")
        self.redraw()

    def reset_hold(self):
        self.maxhold = None; self.redraw()

    # ---------- отображение ----------
    def yv(self, arr):
        if self.scale.get() == "raw":
            return np.array(arr, float)
        return np.array([raw_to_dbm(v) for v in arr])

    def redraw(self):
        if not self.data:
            return
        fr, a, b = self.data
        y = self.yv(a)
        ylab = "ADC, отсчёты" if self.scale.get() == "raw" else "dBm (условная шкала)"
        lbl = "свип"
        cal_db = None
        if self.use_cal.get() and self.cal:
            cal_db = np.interp(fr, self.cal["freqs_hz"], self.cal["dbm"])
            y = np.array([raw_to_dbm(v) for v in a]) - cal_db - self.barrel_loss()
            ylab = "S21 (калибр.), дБ"; lbl = "калибровано"
        self.ax.clear()
        self.ax.set_xlabel("Частота, МГц"); self.ax.set_ylabel(ylab)
        self.ax.grid(True, alpha=0.3)
        self.ax.plot(fr / 1e6, y, lw=0.8, color="#1f77b4", label=lbl)
        if self.hold.get() and self.maxhold is not None:
            mh = self.yv(self.maxhold)
            if cal_db is not None:
                mh = np.array([raw_to_dbm(v) for v in self.maxhold]) - cal_db - self.barrel_loss()
            self.ax.plot(fr / 1e6, mh, lw=0.6, color="#d62728", alpha=0.8, label="max hold")
        if self.marker is not None:
            self.ax.axvline(self.marker / 1e6, color="#2ca02c", lw=0.8)
        self.ax.legend(loc="upper right", fontsize=8)
        self.fig.tight_layout(); self.canvas.draw_idle()

    def on_click(self, ev):
        if ev.inaxes is not self.ax or not self.data:
            return
        fr, a, _ = self.data
        i = int(np.argmin(np.abs(fr - ev.xdata * 1e6)))
        self.marker = fr[i]
        self.status.set("маркер: %.3f МГц, %.1f" % (fr[i] / 1e6, self.yv(a)[i]))
        self.redraw()

    # ---------- калибровка ----------
    def barrel_loss(self):
        try:
            return float(self.barrel.get().replace(",", "."))
        except ValueError:
            return 0.05

    def toggle_cal(self):
        if not self.use_cal.get():
            self.redraw()
            return
        if self.cal is None:
            try:
                with open(self.cal_path, encoding="utf-8") as f:
                    self.cal = json.load(f)
            except Exception as e:
                self.use_cal.set(False)
                messagebox.showwarning("Калибровка", "Нет файла %s\n%s" % (self.cal_path, e))
                return
        self.cal_txt.set("файл: %s (%d точек)" % (os.path.basename(self.cal_path), len(self.cal["freqs_hz"])))
        self.redraw()

    def capture_cal(self):
        if not self.sa:
            messagebox.showwarning("Калибровка", "Сначала подключитесь")
            return
        if self.busy:
            messagebox.showinfo("Калибровка", "Дождитесь окончания свипа")
            return
        try:
            f0 = float(self.f0.get().replace(",", ".")) * 1e6
            f1 = float(self.f1.get().replace(",", ".")) * 1e6
            n = int(self.npts.get())
        except ValueError:
            messagebox.showerror("Калибровка", "Проверьте начало/конец/точек")
            return
        if f0 < MIN_HZ or f1 > MAX_HZ or f0 >= f1:
            messagebox.showerror("Калибровка", "35...4400 МГц, начало < конец")
            return
        self.busy = True
        self.stop_flag.clear()
        self.btn_sweep.config(state="disabled")
        self.status.set("снимаю калибровку: 5 свипов...")
        threading.Thread(target=self.cal_worker, args=(f0, f1, n), daemon=True).start()

    def cal_worker(self, f0, f1, n):
        try:
            traces, freqs = [], None
            for i in range(5):
                fr, a, b = self.sa.sweep(f0, f1, n, settle=(i == 0))
                if i == 0:
                    med = float(np.median(a))
                    if med < 250:
                        raise RuntimeError("S1 выключен или нет сквозного сигнала (медиана %d)" % med)
                if freqs is None:
                    freqs = np.array(fr, float)
                traces.append(np.array([raw_to_dbm(v) for v in a]))
            avg = np.mean(np.vstack(traces), axis=0)
            data = {
                "created": datetime.datetime.now().isoformat(timespec="seconds"),
                "port": self.port.get(),
                "fw": self.sa.version(),
                "start_hz": int(f0), "stop_hz": int(f1), "points": int(n),
                "barrel_loss_db": self.barrel_loss(),
                "freqs_hz": [int(x) for x in freqs],
                "dbm": [round(float(x), 3) for x in avg],
            }
            with open(self.cal_path, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=1)
            self.root.after(0, self.cal_done, None, data)
        except Exception as e:
            self.root.after(0, self.cal_done, str(e), None)

    def cal_done(self, err, data):
        self.busy = False
        self.btn_sweep.config(state="normal")
        if err:
            self.status.set("Калибровка: ошибка " + err)
            return
        self.cal = data
        self.use_cal.set(True)
        self.cal_txt.set("файл: %s (%d точек, бочка %.2f дБ)" %
                         (os.path.basename(self.cal_path), len(data["freqs_hz"]), data["barrel_loss_db"]))
        self.status.set("калибровка снята: %d точек, %s" % (len(data["freqs_hz"]), self.cal_path))
        self.redraw()

    # ---------- генератор ----------
    def gen_freq(self):
        try:
            f = float(self.gen.get().replace(",", ".")) * 1e6
        except ValueError:
            messagebox.showerror("Генератор", "Проверьте частоту"); return None
        if not MIN_HZ <= f <= MAX_HZ:
            messagebox.showerror("Генератор", "35...4400 МГц"); return None
        return int(f)

    def gen_set(self):
        if not self.sa:
            messagebox.showwarning("Порт", "Сначала подключитесь"); return
        f = self.gen_freq()
        if not f:
            return
        if self.busy:
            self.stop_flag.set()
            self.status.set("останавливаю свип, затем выставлю генератор...")
            self.root.after(1500, lambda: self._gen_now(f))
        else:
            self._gen_now(f)

    def _gen_now(self, f):
        if not self.sa:
            return
        self.sa.set_freq(f)
        self.gen_state.set("Выход: CW %.3f МГц (S1)" % (f / 1e6))
        self.status.set("генератор: %.3f МГц CW (S1 включён)" % (f / 1e6))

    def gen_off(self):
        if self.sa:
            self.sa.set_freq(0)
            self.gen_state.set("Выход: OFF")
            self.status.set("выход выключен")

    def zero_span(self):
        if not self.sa:
            messagebox.showwarning("Порт", "Сначала подключитесь"); return
        f = self.gen_freq()
        if not f:
            return
        try:
            ms, v, _ = self.sa.zero_span(f, 200)
        except Exception as e:
            messagebox.showerror("Zero-span", str(e)); return
        w = tk.Toplevel(self.root); w.title("Zero-span %.3f МГц" % (f / 1e6)); w.geometry("700x420")
        fig = Figure(figsize=(7, 4), dpi=100); ax = fig.add_subplot(111)
        ax.plot(ms, v, lw=0.9); ax.set_xlabel("мс"); ax.set_ylabel("ADC")
        ax.grid(True, alpha=0.3); ax.set_title("min %d med %d max %d" % (min(v), int(np.median(v)), max(v)))
        FigureCanvasTkAgg(fig, master=w).get_tk_widget().pack(fill=tk.BOTH, expand=True)

    # ---------- файлы ----------
    def save_csv(self):
        if not self.data:
            return
        p = filedialog.asksaveasfilename(defaultextension=".csv", filetypes=[("CSV", "*.csv")])
        if not p:
            return
        fr, a, b = self.data
        with open(p, "w", newline="", encoding="utf-8") as f:
            w = csv.writer(f); w.writerow(["freq_hz", "raw_ch1", "raw_ch2", "dbm"])
            for i in range(len(fr)):
                w.writerow([int(fr[i]), int(a[i]), int(b[i]), round(raw_to_dbm(a[i]), 2)])
        self.status.set("сохранено " + p)

    def save_png(self):
        p = filedialog.asksaveasfilename(defaultextension=".png", filetypes=[("PNG", "*.png")])
        if p:
            self.fig.savefig(p, dpi=150); self.status.set("сохранено " + p)

    def on_close(self):
        self.stop_flag.set()
        if self.sa:
            try:
                self.sa.set_freq(0); self.sa.close()
            except Exception:
                pass
        self.root.destroy()


if __name__ == "__main__":
    r = tk.Tk()
    App(r)
    r.mainloop()
