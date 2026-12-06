#!/usr/bin/env python3
"""Run a list of shell commands for real and render the session as an animated GIF.

Each non-empty line of the demo file is one command. A line starting with "#"
is shown as a comment. A line starting with "@" runs without being shown
(setup, sleeps). Output in the GIF is the output the commands produced.
Needs pillow.

    python3 tools/record_terminal.py docs/media/quickstart.demo docs/media/quickstart.gif
"""
from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import textwrap
from pathlib import Path

MONO = ["/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationMono-Regular.ttf",
        "/System/Library/Fonts/Menlo.ttc", "C:/Windows/Fonts/consola.ttf"]
COLS, ROWS, SIZE, PAD = 104, 26, 14, 16
BG, FG, PROMPT, COMMENT = "#0f1419", "#d8dee9", "#7ee787", "#8b949e"


def run_session(lines: list[str], workdir: Path) -> list[tuple[str, str, str]]:
    """Run every command in one shell. Returns (kind, text, output) per visible line."""
    marker = "__HN_DEMO_DONE__"
    env = {k: v for k, v in os.environ.items() if not k.lower().endswith("_proxy")}
    env.update(PS1="", TERM="dumb", PYTHONPATH=str(Path(__file__).resolve().parent.parent))
    shell = subprocess.Popen(["bash"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                             text=True, cwd=workdir, env=env)
    session = []
    try:
        for line in lines:
            if line.startswith("#"):
                session.append(("comment", line, ""))
                continue
            hidden = line.startswith("@")
            command = line[1:] if hidden else line
            shell.stdin.write(f"{command}\necho {marker}\n")
            shell.stdin.flush()
            output = []
            for text in shell.stdout:
                if text.strip() == marker:
                    break
                output.append(text.rstrip("\n"))
            if not hidden:
                session.append(("command", command, "\n".join(output)))
    finally:
        shell.stdin.write("kill $(jobs -p) 2>/dev/null\nexit\n")
        shell.stdin.close()
        shell.wait(timeout=20)
    return session


def render(session, out: Path) -> None:
    from PIL import Image, ImageDraw, ImageFont

    font = next((ImageFont.truetype(p, SIZE) for p in MONO if Path(p).exists()), ImageFont.load_default())
    char_w = font.getlength("M")
    line_h = SIZE + 6
    size = (int(COLS * char_w) + 2 * PAD, ROWS * line_h + 2 * PAD)
    screen: list[tuple[str, str]] = []
    frames, durations = [], []

    def draw(partial: tuple[str, str] | None, hold: int):
        image = Image.new("RGB", size, BG)
        pen = ImageDraw.Draw(image)
        rows = (screen + ([partial] if partial else []))[-ROWS:]
        for index, (kind, text) in enumerate(rows):
            y = PAD + index * line_h
            if kind == "command":
                pen.text((PAD, y), "$", fill=PROMPT, font=font)
                pen.text((PAD + 2 * char_w, y), text, fill=FG, font=font)
            else:
                pen.text((PAD, y), text, fill=COMMENT if kind == "comment" else FG, font=font)
        frames.append(image.quantize(colors=16, method=2, dither=0))
        durations.append(hold)

    for kind, text, output in session:
        if kind == "comment":
            screen.append(("comment", text))
            draw(None, 900)
            continue
        wrapped = textwrap.wrap(text, COLS - 2, subsequent_indent="  ") or [""]
        for row, piece in enumerate(wrapped):
            row_kind = "command" if row == 0 else "output"
            prefix = "" if row == 0 else "  "
            for end in range(0, len(piece) + 1, 5):
                draw((row_kind, prefix + piece[:end]), 45)
            screen.append((row_kind, prefix + piece))
        draw(None, 350)
        for line in output.splitlines():
            for piece in textwrap.wrap(line, COLS, subsequent_indent="  ") or [""]:
                screen.append(("output", piece))
        draw(None, 1700)
    draw(None, 3000)
    out.parent.mkdir(parents=True, exist_ok=True)
    frames[0].save(out, save_all=True, append_images=frames[1:], duration=durations, loop=0, optimize=True)
    print(f"{out}: {len(frames)} frames, {out.stat().st_size / 1e6:.2f} MB")


def main() -> int:
    if len(sys.argv) != 3:
        print(__doc__)
        return 2
    lines = [line.rstrip() for line in Path(sys.argv[1]).read_text().splitlines() if line.strip()]
    with tempfile.TemporaryDirectory() as tmp:
        session = run_session(lines, Path(tmp))
    render(session, Path(sys.argv[2]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
