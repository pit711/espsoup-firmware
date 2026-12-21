"""Check the original ESP32's 40 -> 20 MS/s decimation against a Python reference."""
from pathlib import Path
import math
import shutil
import subprocess
import tempfile
import unittest

TAPS = {-3: -1, -1: 9, 0: 16, 1: 9, 3: -1}


def sx10(v):
    v &= 0x3FF
    return v - 1024 if v & 0x200 else v


def reference(words, m):
    out = []
    raw = 2 * m
    for k in range(m):
        si = sq = 0
        for d, t in TAPS.items():
            j = min(max(2 * k + d, 0), raw - 1)
            si += t * sx10(words[j])
            sq += t * sx10(words[j] >> 10)
        i, q = (si + 16) >> 5, (sq + 16) >> 5
        i, q = max(-512, min(511, i)), max(-512, min(511, q))
        out.append((i & 0x3FF) | ((q & 0x3FF) << 10))
    return out


def pack(i, q):
    return (int(i) & 0x3FF) | ((int(q) & 0x3FF) << 10)


class ESP32Decimation(unittest.TestCase):
    @unittest.skipUnless(shutil.which('cc'), 'Host C compiler unavailable')
    def test_decimation(self):
        source = (Path(__file__).resolve().parents[1] / 'main/targets/esp32/receiver.c').read_text()
        block = source[source.index('#define DEC_CHUNK'):source.index('static bool capture_20m(')]
        m = 1000
        # input: DC + a 5 MHz tone (passband) + a 15 MHz tone (would alias at 20 MS/s), at 40 MS/s
        words = []
        for n in range(2 * m):
            t = n / 40e6
            i = 100 + 150 * math.cos(2 * math.pi * 5e6 * t) + 150 * math.cos(2 * math.pi * 15e6 * t)
            q = -50 + 150 * math.sin(2 * math.pi * 5e6 * t) + 150 * math.sin(2 * math.pi * 15e6 * t)
            words.append(pack(round(i), round(q)))
        words[7] = pack(511, -512)  # saturating values
        expected = reference(words, m)
        program = (
            '#include <stdint.h>\n#include <stdio.h>\n'
            f'static uint32_t samples[{2 * m}] = {{{",".join(str(w) for w in words)}}};\n'
            + block +
            f'int main(void){{decimate_in_place({m});for(unsigned k=0;k<{m};k++)printf("%u\\n",(unsigned)samples[k]);return 0;}}\n'
        )
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp)
            (p / 'd.c').write_text(program)
            subprocess.run(['cc', '-std=c11', '-O1', str(p / 'd.c'), '-o', str(p / 'd')], check=True)
            got = [int(x) for x in subprocess.run([str(p / 'd')], check=True, capture_output=True, text=True).stdout.split()]
        self.assertEqual(got, expected)
        # passband keeps the 5 MHz tone, the stopband (15 MHz -> alias) is strongly attenuated
        iq = [complex(sx10(w), sx10(w >> 10)) for w in got[20:-20]]

        def power(f):
            return abs(sum(x * complex(math.cos(-2 * math.pi * f * n / 20e6), math.sin(-2 * math.pi * f * n / 20e6))
                           for n, x in enumerate(iq))) / len(iq)
        self.assertGreater(power(5e6), 100)            # ~150 in, ~gain 1
        self.assertLess(power(-5e6), power(5e6) / 10)  # 15 MHz aliases to -5 MHz at 20 MS/s
        dc = sum(iq) / len(iq)
        self.assertAlmostEqual(dc.real, 100, delta=3)
        self.assertAlmostEqual(dc.imag, -50, delta=3)


if __name__ == '__main__':
    unittest.main()
