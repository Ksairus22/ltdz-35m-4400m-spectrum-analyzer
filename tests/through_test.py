import time, statistics
from ltdz_sa import LtdzSA, CMD, FREQ_UNIT

sa = LtdzSA("COM6")
try:
    print("ver/status:", sa.version(), sa.status())
    f, a, b = sa.sweep(35e6, 500e6, 500, settle=True)
    s = sorted(a)
    print("through sweep: min=%d median=%d max=%d" % (s[0], s[len(s)//2], s[-1]))
    print("first 10:", a[:10])
    print("last 5:", a[-5:])
    sa.set_freq(100_000_000); time.sleep(0.05)
    sa.set_freq(100_000_000); time.sleep(0.1)
    for i in range(3):
        sa.ser.write(bytes([CMD]) + b"m")
        d = sa._read_exact(4, 1.0)
        print("m at 100MHz:", list(d))
        time.sleep(0.05)
    text = "x%09d%08d%04d%03d" % (100_000_000 // FREQ_UNIT, 0, 200, 0)
    sa.ser.reset_input_buffer()
    sa.ser.write(bytes([CMD]) + text.encode())
    d = sa._read_exact(200 * 4, 2.0)
    print("zero-span bytes:", len(d))
    if len(d) == 800:
        vals = [d[4*i] | (d[4*i+1] << 8) for i in range(200)]
        print("zero-span min/med/max: %d/%d/%d" % (min(vals), statistics.median(vals), max(vals)))
    sa.set_freq(0)
finally:
    sa.close()