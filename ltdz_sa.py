"""
ltdz_sa.py - драйвер спектроанализатора LTDZ 35M-4400M (WinNWT4/«NWT4»-совместимая плата).

Протокол (проверен на плате, см. pakespec/docs/serial-protocol.md):
  57600 8N1, DTR/RTS = 1, каждый пакет начинается байтом 0x8F.
  'v'                       -> 1 байт: версия прошивки (0x77 = 1.19)
  's'                       -> 4 байта: версия железа
  'f' + 9 цифр (freq/10)    -> без ответа; f000000000 выключает выход
  'm'                       -> 4 байта: 2 x uint16 LE (детектор на текущей частоте)
  'x' + start(9) + step(8) + points(4) + delay(3)
                            -> points*4 байт: 2 x uint16 LE на точку
  Частоты в командах — в единицах 10 Гц (реальная/10). Шаг < 10 МГц (иначе
  берётся по модулю 10 МГц). Диапазон 35 МГц ... 4.4 ГГц.

Использование:
  python ltdz_sa.py --port COM6 --start 35e6 --stop 4.4e9 --points 800 \
      --csv scan.csv --png scan.png
"""
import argparse
import struct
import time

import serial

CMD = 0x8F
BAUD = 57600
FREQ_UNIT = 10
MIN_HZ = 35_000_000
MAX_HZ = 4_400_000_000
STEP_WRAP_HZ = 10_000_000
BYTES_PER_POINT = 4


class LtdzSA:
    def __init__(self, port, baud=BAUD, timeout=0.5):
        self.ser = serial.Serial(port, baud, timeout=timeout)
        self.ser.dtr = True
        self.ser.rts = True
        time.sleep(0.3)
        self.ser.reset_input_buffer()
        self._last_f = None

    # ---------- низкий уровень ----------
    def _drain(self, quiet=0.25, max_time=2.0):
        """Читать и выбрасывать всё, пока линия не замолчит."""
        self.ser.timeout = quiet
        t0 = time.time()
        while time.time() - t0 < max_time:
            chunk = self.ser.read(4096)
            if not chunk:
                break
        self.ser.timeout = 0.5

    def _read_exact(self, n, timeout=None):
        self.ser.timeout = 0.2
        t0 = time.time()
        buf = b""
        limit = timeout if timeout is not None else n / 800.0 + 1.0
        while len(buf) < n and time.time() - t0 < limit:
            buf += self.ser.read(n - len(buf))
        return buf

    # ---------- команды ----------
    def version(self):
        self.ser.reset_input_buffer()
        self.ser.write(bytes([CMD]) + b"v")
        d = self._read_exact(1, 2.0)
        return d[0] if d else None

    def status(self):
        self.ser.reset_input_buffer()
        self.ser.write(bytes([CMD]) + b"s")
        d = self._read_exact(4, 2.0)
        return list(d) if len(d) == 4 else None

    def set_freq(self, freq_hz):
        """Настроить выход (только при включённом тумблере S1). 0 = выключить.

        После f000000000 первая команда f с частотой игнорируется платой,
        поэтому при переходе из выключенного состояния команда шлётся дважды.
        """
        freq_hz = int(freq_hz)
        cmd = bytes([CMD]) + b"f" + f"{freq_hz // FREQ_UNIT:09d}".encode()
        need_double = freq_hz != 0 and (self._last_f is None or self._last_f == 0)
        self._drain(quiet=0.03, max_time=0.3)
        self.ser.write(cmd)
        if need_double:
            time.sleep(0.05)
            self.ser.write(cmd)
        self._last_f = freq_hz

    def zero_span(self, freq_hz, points=200, delay=0):
        """Временная развёртка на одной частоте: (freqs, ch1, ch2), времена в мс."""
        points = max(2, min(int(points), 9999))
        text = "x%09d%08d%04d%03d" % (int(freq_hz) // FREQ_UNIT, 0, points, min(delay, 999))
        self._drain(quiet=0.03, max_time=0.3)
        self.ser.write(bytes([CMD]) + text.encode())
        d = self._read_exact(points * BYTES_PER_POINT, points / 800.0 * 1.6 + 1.5)
        if len(d) < points * BYTES_PER_POINT:
            raise IOError(f"получено {len(d)} из {points * BYTES_PER_POINT} байт")
        self._drain(quiet=0.03, max_time=0.2)
        vals = struct.unpack("<" + "HH" * points, d[: points * BYTES_PER_POINT])
        ms = [i * 1000.0 / 800.0 for i in range(points)]  # ~800 точек/с
        return ms, list(vals[0::2]), list(vals[1::2])

    def measure(self, freq_hz=None):
        """Одно измерение детектора: (raw1, raw2). freq_hz=None — на текущей частоте."""
        if freq_hz is not None:
            self.set_freq(freq_hz)
            time.sleep(0.01)
        self.ser.reset_input_buffer()
        self.ser.write(bytes([CMD]) + b"m")
        d = self._read_exact(4, 1.0)
        if len(d) != 4:
            return None
        return struct.unpack("<HH", d)

    @staticmethod
    def min_points(start_hz, stop_hz):
        return int((stop_hz - start_hz) // STEP_WRAP_HZ + 2)

    def sweep(self, start_hz, stop_hz, points=None, delay=0, settle=True):
        """Один свип. Возвращает (freqs, ch1, ch2), частоты в Гц."""
        start_hz = int(start_hz) // FREQ_UNIT * FREQ_UNIT
        stop_hz = int(stop_hz)
        if start_hz < MIN_HZ or stop_hz > MAX_HZ or start_hz >= stop_hz:
            raise ValueError("диапазон вне 35 МГц..4.4 ГГц")
        if points is None:
            points = max(self.min_points(start_hz, stop_hz), 500)
        if not 2 <= points <= 9999:
            raise ValueError("points 2..9999")
        step = (stop_hz - start_hz) // (points - 1) // FREQ_UNIT * FREQ_UNIT
        if step <= 0 or step >= STEP_WRAP_HZ:
            raise ValueError("нужно больше точек (шаг >= 10 МГц)")

        if settle:
            # после f000000000 первая команда f игнорируется — шлём дважды
            self.set_freq(start_hz)
            time.sleep(0.05)
            self.set_freq(start_hz)
            time.sleep(0.05)

        text = "x%09d%08d%04d%03d" % (start_hz // FREQ_UNIT,
                                      step // FREQ_UNIT, points, min(delay, 999))
        self._drain(quiet=0.03, max_time=0.3)
        self.ser.write(bytes([CMD]) + text.encode())
        d = self._read_exact(points * BYTES_PER_POINT, points / 800.0 * 1.6 + 1.5)
        if len(d) < points * BYTES_PER_POINT:
            raise IOError(f"получено {len(d)} из {points * BYTES_PER_POINT} байт")
        self._drain(quiet=0.03, max_time=0.2)
        vals = struct.unpack("<" + "HH" * points, d[: points * BYTES_PER_POINT])
        ch1 = list(vals[0::2])
        ch2 = list(vals[1::2])
        freqs = [start_hz + step * i for i in range(points)]
        return freqs, ch1, ch2

    def close(self):
        self.ser.close()


def raw_to_dbm(raw, counts_per_db=5.30, raw_at_0db=455.67):
    """Шкала дисплея WinNWT4/NWT4 (приблизительные dBm)."""
    return (raw - raw_at_0db) / counts_per_db


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", default="COM6")
    ap.add_argument("--start", type=float, default=35e6)
    ap.add_argument("--stop", type=float, default=4.4e9)
    ap.add_argument("--points", type=int, default=800)
    ap.add_argument("--csv")
    ap.add_argument("--png")
    args = ap.parse_args()

    sa = LtdzSA(args.port)
    try:
        print("FW version:", sa.version(), " status:", sa.status())
        freqs, ch1, ch2 = sa.sweep(args.start, args.stop, args.points)
        dbm = [raw_to_dbm(v) for v in ch1]
        print(f"точек: {len(freqs)}, raw min/max: {min(ch1)}/{max(ch1)}, "
              f"dBm min/max: {min(dbm):.1f}/{max(dbm):.1f}")
        for i in range(0, len(freqs), max(1, len(freqs) // 10)):
            print(f"{freqs[i]/1e6:9.1f} MHz  raw={ch1[i]:4d}  {dbm[i]:6.1f} dBm")

        if args.csv:
            with open(args.csv, "w", encoding="utf-8") as f:
                f.write("freq_hz,raw_ch1,raw_ch2,dbm\n")
                for fq, a, b in zip(freqs, ch1, ch2):
                    f.write(f"{fq},{a},{b},{raw_to_dbm(a):.2f}\n")
            print("CSV:", args.csv)

        if args.png:
            import matplotlib
            matplotlib.use("Agg")
            import matplotlib.pyplot as plt
            fig, ax = plt.subplots(figsize=(12, 5), dpi=130)
            ax.plot([f / 1e6 for f in freqs], dbm, lw=0.8, color="#1f77b4")
            ax.set_xlabel("Frequency, MHz")
            ax.set_ylabel("Level, dBm (display scale)")
            ax.set_title("LTDZ 35M-4400M spectrum, %d points" % len(freqs))
            ax.grid(True, alpha=0.3)
            fig.tight_layout()
            fig.savefig(args.png)
            print("PNG:", args.png)
    finally:
        sa.close()


if __name__ == "__main__":
    main()