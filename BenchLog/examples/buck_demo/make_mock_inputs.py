"""Regenerate the fictional inputs of this demo: baseline CSVs, readings and MOCK images."""

from __future__ import annotations

import json
import math
import random
import struct
import zlib
from pathlib import Path

HERE = Path(__file__).resolve().parent
CONDITIONS = [(vin, io) for vin in (12, 24) for io in (0.5, 1.5, 3.0)]
VOUT, INDUCTANCE, FREQUENCY, CAPACITANCE, ESR, THERMAL = 5.0, 10e-6, 500e3, 44e-6, 0.02, 25.0

FONT = {
    " ": "0" * 35, ".": "00000000000000000000000000110001100", "/": "00001000100001000100010000100010000",
    "0": "01110100011001110101110011000101110", "1": "00100011000010000100001000010001110",
    "2": "01110100010000100010001000100011111", "3": "11111000100010000010000011000101110",
    "4": "00010001100101010010111110001000010", "5": "11111100001111000001000011000101110",
    "6": "00110010001000011110100011000101110", "7": "11111000010001000100010000100001000",
    "8": "01110100011000101110100011000101110", "9": "01110100011000101111000010001001100",
    "A": "01110100011000111111100011000110001", "C": "01110100011000010000100001000101110",
    "D": "11110100011000110001100011000111110", "E": "11111100001000011110100001000011111",
    "H": "10001100011000111111100011000110001", "I": "01110001000010000100001000010001110",
    "K": "10001100101010011000101001001010001", "M": "10001110111010110001100011000110001",
    "N": "10001110011010110011100011000110001", "O": "01110100011000110001100011000101110",
    "R": "11110100011000111110101001001010001", "S": "01111100001000001110000010000111110",
    "T": "11111001000010000100001000010000100", "U": "10001100011000110001100011000101110",
    "V": "10001100011000110001100010101000100", "m": "00000000001101010101101011010110101",
    "s": "00000000000111110000011100000111110", "u": "00000000001000110001100011001101101",
}


class Canvas:
    def __init__(self, width: int, height: int, color: tuple[int, int, int]):
        self.width, self.height = width, height
        self.pixels = bytearray(bytes(color) * (width * height))

    def fill(self, x: int, y: int, w: int, h: int, color: tuple[int, int, int]) -> None:
        x0, x1 = max(0, x), min(self.width, x + w)
        for row in range(max(0, y), min(self.height, y + h)):
            start = (row * self.width + x0) * 3
            self.pixels[start:start + max(0, x1 - x0) * 3] = bytes(color) * max(0, x1 - x0)

    def text(self, x: int, y: int, text: str, color: tuple[int, int, int], scale: int = 2) -> None:
        for char in text:
            for i, bit in enumerate(FONT[char]):
                if bit == "1":
                    self.fill(x + i % 5 * scale, y + i // 5 * scale, scale, scale, color)
            x += 6 * scale

    def png(self) -> bytes:
        def chunk(kind: bytes, data: bytes) -> bytes:
            return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))

        stride = self.width * 3
        raw = b"".join(b"\0" + self.pixels[i:i + stride] for i in range(0, len(self.pixels), stride))
        header = struct.pack(">IIBBBBB", self.width, self.height, 8, 2, 0, 0, 0)
        return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + chunk(b"IDAT", zlib.compress(raw, 9))
                + chunk(b"IEND", b""))


def theory(vin: float, io: float) -> dict[str, float]:
    loss = 0.10 + 0.05 * io + 0.045 * io**2 + 0.004 * vin * io
    ripple_current = VOUT * (1 - VOUT / vin) / (INDUCTANCE * FREQUENCY)
    vpp = ripple_current * (ESR + 1 / (8 * FREQUENCY * CAPACITANCE)) * 1000
    return {"Vin": vin, "Iin": (VOUT * io + loss) / vin, "Vout": VOUT, "Iout": io, "Vpp": vpp, "dT": THERMAL * loss}


def scope_image(vin: float, io: float, vpp: float, ringing: bool) -> bytes:
    """Triangle ripple at 1 us/div; the drawn peak-to-peak equals `vpp`."""
    scale = 20 if vpp > 50 else 10
    canvas = Canvas(500, 440, (14, 18, 22))
    for i in range(11):
        canvas.fill(i * 50, 0, 1, 400, (58, 66, 74))
    for i in range(9):
        canvas.fill(0, i * 50, 500, 1, (58, 66, 74))
    wave = []
    for x in range(500):
        phase = (x / 50 / 2) % 1
        duty = VOUT / vin
        value = phase / duty if phase < duty else (1 - phase) / (1 - duty)
        if ringing:
            since_edge = phase if phase < duty else phase - duty
            value += 1.6 * math.exp(-since_edge * 28) * math.cos(since_edge * 190)
        wave.append(value)
    low, high = min(wave), max(wave)
    levels = [round(200 - ((v - low) / (high - low) - 0.5) * vpp / scale * 50) for v in wave]
    for x, y in enumerate(levels):
        previous = levels[x - 1] if x else y
        canvas.fill(x, min(y, previous), 2, abs(y - previous) + 2, (250, 214, 60))
    canvas.text(10, 10, "MOCK DEMO  NOT MEASURED", (251, 179, 21))
    canvas.text(10, 412, f"CH1 {scale}mV/DIV  1us/DIV", (220, 226, 230))
    canvas.text(330, 412, f"{vin}V {io}A", (220, 226, 230))
    return canvas.png()


def thermal_image(rise: float) -> bytes:
    canvas = Canvas(400, 300, (0, 0, 0))
    for y in range(0, 300, 4):
        for x in range(0, 400, 4):
            heat = math.exp(-((x - 220) ** 2 + (y - 150) ** 2) / 9000)
            canvas.fill(x, y, 4, 4, (int(40 + 215 * heat), int(20 + 170 * heat**2), int(90 * (1 - heat))))
    canvas.text(10, 10, "MOCK DEMO  NOT MEASURED", (255, 255, 255))
    canvas.text(10, 276, f"RISE {rise} C", (255, 255, 255))
    return canvas.png()


def condition_id(vin: float, io: float) -> str:
    return f"vin{vin}-io{io:.1f}".replace(".", "p")


def main() -> None:
    rng = random.Random(20260115)
    (HERE / "baseline").mkdir(exist_ok=True)
    inputs = HERE / "mock_inputs"
    inputs.mkdir(exist_ok=True)

    rows = ["Vin_set,Io_set,Vin [V],Iin [A],Vout [V],Iout [A],Vpp [mV],dT [°C]"]
    sim = ["condition,eff [%],ripple [mV]"]
    records = []
    for vin, io in CONDITIONS:
        t = theory(vin, io)
        rows.append(f"{vin},{io}," + ",".join(f"{t[k]:.6g}" for k in ("Vin", "Iin", "Vout", "Iout", "Vpp", "dT")))
        efficiency = t["Vout"] * t["Iout"] / (t["Vin"] * t["Iin"]) * 100
        sim.append(f"{condition_id(vin, io)},{efficiency - 0.6 - 0.2 * io:.4g},{t['Vpp'] * 1.12:.4g}")

        takes = [(1.0, "接地弹簧", [], "")]
        if (vin, io) == (24, 3.0):
            takes = [
                (3.4, "长地线", ["异常"], "虚构案例：开关沿附近有明显振铃，温升也偏高。"),
                (1.5, "接地弹簧", ["复测"], "虚构案例：换用接地弹簧后振铃减小，温升仍偏高。"),
            ]
        for take, (factor, probe, tags, notes) in enumerate(takes, start=1):
            abnormal = len(takes) > 1
            vout = round(VOUT * rng.uniform(0.996, 1.002), 3)
            vpp = round(t["Vpp"] * factor * rng.uniform(1.05, 1.2), 1)
            rise = round(t["dT"] * (1.6 if abnormal else rng.uniform(1.0, 1.12)), 1)
            loss = rise / THERMAL
            iin = round((vout * io + loss) / vin, 4)
            name = f"scope_{condition_id(vin, io)}_{take}.png"
            (inputs / name).write_bytes(scope_image(vin, io, vpp, ringing=factor > 2))
            images = [{"path": name, "kind": "scope"}]
            if abnormal and take == 1:
                (inputs / "thermal_mock.png").write_bytes(thermal_image(rise))
                images.append({"path": "thermal_mock.png", "kind": "photo"})
            records.append({
                "condition": condition_id(vin, io), "source_type": "mock_demo", "test_date": "2026-01-15",
                "readings": {"Vin": vin, "Iin": iin, "Vout": vout, "Iout": io, "Vpp": vpp, "dT": rise,
                             "t_dead": 40, "probe": probe, "dut": "DEMO-01",
                             "instruments": "虚构示波器、虚构电子负载"},
                "tags": ["常温", *tags], "notes": notes, "images": images,
            })

    for name, lines in (("theory.csv", rows), ("sim_mock.csv", sim)):
        (HERE / "baseline" / name).write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
    text = json.dumps({"records": records}, ensure_ascii=False, indent=2)
    (inputs / "submissions.json").write_text(text + "\n", encoding="utf-8", newline="\n")


if __name__ == "__main__":
    main()
