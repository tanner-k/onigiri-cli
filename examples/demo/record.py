"""Render a scripted terminal session (one of examples/demo/scenes/*.json) to an animated GIF (and a final-frame PNG).

usage: python3 termgif.py SCENE.json OUT.gif
SCENE: {"title": str, "env": {...}, "cols": int, "rows": int,
        "steps": [{"cmd": "shown text", "run": "actual shell", "pause": secs} | {"comment": "# ..."}]}
"""
import json, os, re, subprocess, sys
from PIL import Image, ImageDraw, ImageFont

FONT = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf", 15)
BOLD = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSansMono-Bold.ttf", 15)
CW, CH = 9, 20
PAD, BAR = 18, 34
BG, FG, DIM = (30, 33, 40), (220, 223, 228), (128, 134, 146)
GREEN, RED, AMBER, BLUE, PROMPT = (120, 200, 120), (235, 110, 100), (230, 185, 90), (120, 170, 235), (140, 200, 160)


def colorize(line):
    """Return [(text, color, font)] spans for one line."""
    if line.startswith("$ "):
        return [("$ ", PROMPT, BOLD), (line[2:], FG, BOLD)]
    if line.startswith("#"):
        return [(line, DIM, FONT)]
    if line.startswith("error"):
        return [(line, RED, FONT)]
    spans, pos = [], 0
    for m in re.finditer(r"\[green\]|\[red\]|\bdone\b|\bworking\b|\bwaiting\b|\"error\"|TRAIL(-\d+)?\b", line):
        if m.start() > pos:
            spans.append((line[pos:m.start()], FG, FONT))
        t = m.group(0)
        c = {"[green]": GREEN, "[red]": RED, "done": GREEN, "working": AMBER, "waiting": AMBER, '"error"': RED}.get(t, BLUE)
        spans.append((t, c, FONT))
        pos = m.end()
    spans.append((line[pos:], FG, FONT))
    return spans


def frame(lines, cols, rows, title, cursor=False):
    w, h = PAD * 2 + cols * CW, BAR + PAD * 2 + rows * CH
    im = Image.new("RGB", (w, h), BG)
    d = ImageDraw.Draw(im)
    d.rectangle([0, 0, w, BAR], fill=(22, 24, 30))
    for i, c in enumerate([(237, 106, 94), (245, 191, 79), (98, 197, 84)]):
        d.ellipse([14 + i * 20, 12, 26 + i * 20, 24], fill=c)
    d.text((w // 2, BAR // 2), title, fill=DIM, font=FONT, anchor="mm")
    phys = []  # (text, is_command_continuation)
    for line in lines:
        if len(line) <= cols:
            phys.append((line, False)); continue
        phys.append((line[:cols], False))
        rest = line[cols:]
        while rest:
            phys.append(("  " + rest[: cols - 2], "cmd" if line.startswith("$ ") else ("err" if line.startswith("error") else "")))
            rest = rest[cols - 2:]
    shown = phys[-rows:]
    for r, (line, cont) in enumerate(shown):
        x, y = PAD, BAR + PAD + r * CH
        spans = {"cmd": [(line, FG, BOLD)], "err": [(line, RED, FONT)]}.get(cont) or colorize(line)
        for text, color, font in spans:
            d.text((x, y), text, fill=color, font=font)
            x += len(text) * CW
        if cursor and r == len(shown) - 1:
            d.rectangle([x + 1, y + 2, x + CW - 1, y + CH - 3], fill=FG)
    return im


def main(scene_path, out):
    sc = json.load(open(scene_path))
    cols, rows, title = sc.get("cols", 100), sc.get("rows", 24), sc.get("title", "")
    env = {**os.environ, **sc.get("env", {})}
    lines, frames, durs = [], [], []

    def snap(ms, cursor=False):
        frames.append(frame(lines, cols, rows, title, cursor)); durs.append(ms)

    snap(600, True)
    for st in sc["steps"]:
        if "comment" in st:
            lines.append(st["comment"]); snap(900); continue
        cmd = st["cmd"]
        lines.append("$ ")
        for i in range(0, len(cmd), 3):
            lines[-1] = "$ " + cmd[: i + 3]
            snap(35, True)
        snap(350, True)
        res = subprocess.run(["bash", "-c", st.get("run", cmd)], env=env, capture_output=True, text=True)
        out_text = (res.stdout + res.stderr).rstrip("\n")
        lines.extend(out_text.splitlines() if out_text else [])
        lines.append("")
        snap(int(st.get("pause", 2.2) * 1000))
    lines.append("$ ")
    snap(2500, True)
    frames[0].save(out, save_all=True, append_images=frames[1:], duration=durs, loop=0, optimize=True)
    frames[-2].save(os.path.splitext(out)[0] + ".png")


if __name__ == "__main__":
    main(*sys.argv[1:])
