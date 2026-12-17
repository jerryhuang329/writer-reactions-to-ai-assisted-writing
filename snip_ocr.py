#!/usr/bin/env python3
"""
snip_ocr.py - drag a box around text on screen, OCR it locally with GLM-OCR,
copy the text.

Built for hand-transcribing chat turns from screen recordings: pause the video,
run this (ideally from a hotkey), drag over the chat text, paste into Label
Studio, then correct by hand. The annotator decides what to capture; this only
saves the typing.

Tools:
  - region capture: macOS `screencapture`
  - padding: macOS `sips`
  - text: GLM-OCR running in Ollama on localhost
  - clipboard: `pbcopy`
SNIP_OCR_OLLAMA_URL must point to localhost.

The glm-ocr GGUF in the Ollama library does not mark <|user|> as end-of-turn,
so the stock model never stops and repeats its answer until the token limit
(ollama/ollama PR #17195, unmerged as of Ollama 0.34.4). The model must be
patched once; see PATCH_HINT below. A runaway answer is reported as an error
and never copied.

Usage:
  python3 snip_ocr.py                     # one snip
  python3 snip_ocr.py --loop              # press Enter for each snip, q to quit
  python3 snip_ocr.py --log snips.jsonl   # also append each result to a local log
  python3 snip_ocr.py --file frame.png    # OCR an existing image (for testing)
  python3 snip_ocr.py --unwrap            # also join lines broken by the pane width
  python3 snip_ocr.py --escape-newlines   # copy one line, with each line break written as \\n
"""

import argparse
import base64
import json
import os
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
import zlib
from datetime import datetime

OLLAMA_URL = os.environ.get("SNIP_OCR_OLLAMA_URL", "http://127.0.0.1:11434/api/generate")

# GLM-OCR's Ollama tag and its official plain-text task prompt.
MODEL = "glm-ocr"
PROMPT = "Text Recognition:"

# Upper bound on generated tokens. A full screen of dense text is well under
# this; hitting it means the model looped.
MAX_TOKENS = 8192

# Context reserved for the image. GLM-OCR downscales large images, so even a
# full-screen snip stays near 4100 tokens. Ollama's default context is only
# 4096 tokens for image and output together, so the request sets its own.
IMAGE_TOKENS = 6144

# GLM-OCR skips whole text blocks when they touch the edge of a tight crop, so
# each snip gets a margin of this fraction of its longer side (at least PAD_MIN px).
PAD_FRACTION = 0.10
PAD_MIN = 40

PATCH_HINT = (
    "The glm-ocr model never emitted its end token, so it looped. Patch it once:\n"
    "  pip install gguf\n"
    "  gguf-new-metadata --special-token eot '<|user|>' <glm-ocr blob> glm-ocr-eot.gguf\n"
    "  then `ollama create glm-ocr` from a Modelfile with FROM glm-ocr-eot.gguf and the\n"
    "  TEMPLATE/RENDERER/PARSER/PARAMETER lines of `ollama show glm-ocr --modelfile`.\n"
    "Re-pulling glm-ocr undoes the patch."
)

# Lines that must stay on their own line when unwrapping.
LIST_ITEM = re.compile(r"^\s*(?:[-*•◦▪]\s|\d+[.)]\s|[a-zA-Z][.)]\s)")
BLOCK_LINE = re.compile(r"^\s*(?:#{1,6}\s|>|\$\$|\||```)")

THINK = re.compile(r"<think>.*?</think>", re.DOTALL)
FENCE = re.compile(r"^```[a-zA-Z]*\n(.*)\n```$", re.DOTALL)


# ---------------------------------------------------------------- text handling

def clean_output(text):
    """Remove model wrapping (thinking blocks, a code fence around everything).
    Deliberately does NOT touch the transcribed text itself."""
    text = THINK.sub("", text).strip()
    m = FENCE.match(text)
    if m:
        text = m.group(1)
    text = "\n".join(line.rstrip() for line in text.splitlines())
    return text.strip("\n")


def unwrap_text(text):
    """Join lines that were only wrapped by the chat pane's width.
    Blank lines separate paragraphs; list items and block lines keep their breaks."""
    out = []
    for para in re.split(r"\n\s*\n", text):
        lines = [line.rstrip() for line in para.split("\n") if line.strip()]
        if not lines:
            continue
        merged = [lines[0]]
        for line in lines[1:]:
            prev = merged[-1]
            if LIST_ITEM.match(line) or BLOCK_LINE.match(line) or BLOCK_LINE.match(prev):
                merged.append(line)
            else:
                merged[-1] = prev + " " + line.lstrip()
        out.append("\n".join(merged))
    return "\n\n".join(out)


# ---------------------------------------------------------------- OCR

def check_local(url):
    host = urllib.parse.urlparse(url).hostname
    if host not in ("localhost", "127.0.0.1", "::1"):
        sys.exit(f"SNIP_OCR_OLLAMA_URL must point to localhost, not {host!r}.")


def ocr(image_path, model, prompt, timeout, max_tokens=MAX_TOKENS):
    with open(image_path, "rb") as f:
        image_b64 = base64.b64encode(f.read()).decode("ascii")
    payload = {
        "model": model,
        "prompt": prompt,
        "images": [image_b64],
        "stream": False,
        "keep_alive": "30m",
        "options": {"temperature": 0, "num_predict": max_tokens,
                    "num_ctx": IMAGE_TOKENS + max_tokens},
    }
    req = urllib.request.Request(
        OLLAMA_URL,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.load(resp)
    except urllib.error.HTTPError as e:
        if e.code == 404:
            raise RuntimeError(f"Model {model!r} not found. Run ./setup_snip_ocr.sh") from e
        raise RuntimeError(f"Ollama error {e.code}: {e.read().decode(errors='replace')}") from e
    except TimeoutError as e:
        raise RuntimeError(f"Ollama took longer than {timeout:g} s; nothing copied. "
                           "Snip less at once, or raise --timeout.") from e
    except urllib.error.URLError as e:
        raise RuntimeError("Can't reach Ollama on localhost. Is the Ollama app (or `ollama serve`) running?") from e
    if "error" in data:
        raise RuntimeError(f"Ollama: {data['error']}")
    if data.get("done_reason") == "length":
        # Truncated output is repeated or partial; never hand it to the annotator.
        if data.get("eval_count", 0) < max_tokens:
            raise RuntimeError("The snip filled the model's context before the text was done; "
                               "nothing copied. Snip less at once.")
        raise RuntimeError(f"Output hit the {max_tokens}-token limit; nothing copied.\n{PATCH_HINT}")
    return data.get("response", "")


# ---------------------------------------------------------------- macOS glue

def capture_region(path):
    """Interactive region selection (-i), no shutter sound (-x). Esc cancels."""
    subprocess.run(["screencapture", "-i", "-x", path], check=False)
    return os.path.exists(path) and os.path.getsize(path) > 0


def png_corner_color(path):
    """Hex color of the top-left pixel of an 8-bit RGB/RGBA PNG, else None.
    Every PNG filter leaves the first pixel's bytes unchanged, so only the start
    of the first scanline needs decompressing."""
    try:
        with open(path, "rb") as f:
            data = f.read()
        if data[:8] != b"\x89PNG\r\n\x1a\n":
            return None
        pos, idat, header = 8, b"", None
        while pos < len(data):
            length, kind = struct.unpack(">I4s", data[pos:pos + 8])
            chunk = data[pos + 8:pos + 8 + length]
            if kind == b"IHDR":
                header = struct.unpack(">IIBBBBB", chunk)
            elif kind == b"IDAT":
                idat += chunk
                if len(idat) > 4096:
                    break
            elif kind == b"IEND":
                break
            pos += 12 + length
        if not header or header[2] != 8 or header[3] not in (2, 6) or header[6] != 0:
            return None
        row = zlib.decompressobj().decompress(idat, 16)
        return row[1:4].hex().upper() if len(row) >= 4 else None
    except (OSError, struct.error, zlib.error):
        return None


def pad_image(src, dst):
    """Write src to dst as PNG with a margin in the snip's own background color."""
    out = subprocess.run(["sips", "-g", "pixelWidth", "-g", "pixelHeight", src],
                         capture_output=True, text=True, check=True).stdout
    width = int(re.search(r"pixelWidth: (\d+)", out).group(1))
    height = int(re.search(r"pixelHeight: (\d+)", out).group(1))
    margin = max(PAD_MIN, int(PAD_FRACTION * max(width, height)))
    color = png_corner_color(src) or "FFFFFF"
    subprocess.run(["sips", "-s", "format", "png",
                    "--padToHeightWidth", str(height + 2 * margin), str(width + 2 * margin),
                    "--padColor", color, src, "--out", dst],
                   capture_output=True, check=True)


def copy_to_clipboard(text):
    env = dict(os.environ, LANG="en_US.UTF-8")  # without this pbcopy mangles non-ASCII (δ, λ, °)
    subprocess.run(["pbcopy"], input=text.encode("utf-8"), env=env, check=True)


def notify(message, title="snip-ocr"):
    script = f"display notification {json.dumps(message)} with title {json.dumps(title)}"
    subprocess.run(["osascript", "-e", script], check=False, capture_output=True)


def append_log(path, record):
    with open(path, "a", encoding="utf-8") as f:
        f.write(json.dumps(record, ensure_ascii=False) + "\n")


# ---------------------------------------------------------------- main flow

def snip_once(args):
    tmpdir = tempfile.mkdtemp(prefix="snip_ocr_")
    padded = os.path.join(tmpdir, "padded.png")
    try:
        if args.file:
            path = args.file
        else:
            path = os.path.join(tmpdir, "snip.png")
            if not capture_region(path):
                return None
        start = time.monotonic()
        try:
            pad_image(path, padded)
        except (subprocess.CalledProcessError, AttributeError, ValueError) as e:
            raise RuntimeError(f"Couldn't pad the image with sips: {e}") from e
        text = clean_output(ocr(padded, args.model, args.prompt, args.timeout, args.max_tokens))
        if args.unwrap:
            text = unwrap_text(text)
        if args.escape_newlines:
            text = text.replace("\n", "\\n")
        elapsed = time.monotonic() - start

        stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
        if args.keep_images and not args.file:
            os.makedirs(args.keep_images, exist_ok=True)
            shutil.copy(path, os.path.join(args.keep_images, f"snip-{stamp}.png"))
        if args.log:
            append_log(args.log, {
                "time": datetime.now().isoformat(timespec="seconds"),
                "model": args.model,
                "seconds": round(elapsed, 2),
                "text": text,
            })
        return text, elapsed
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)


def handle(args):
    try:
        result = snip_once(args)
    except RuntimeError as e:
        print(f"error: {e}", file=sys.stderr)
        if not args.no_notify:
            notify(f"Failed: {e}")
        return False
    if result is None:
        return False
    text, elapsed = result
    if not text.strip():
        print("No text found.", file=sys.stderr)
        if not args.no_notify:
            notify("No text found")
        return False
    copy_to_clipboard(text)
    print(text)
    status = f"Copied {len(text)} chars ({elapsed:.1f}s)"
    print(f"--- {status}", file=sys.stderr)
    if not args.no_notify:
        notify(status)
    return True


def parse_args():
    p = argparse.ArgumentParser(description="Select a screen region, OCR it locally with GLM-OCR, copy the text.")
    p.add_argument("--model", default=MODEL, help=f"Ollama model tag (default {MODEL})")
    p.add_argument("--prompt", default=PROMPT, help=f"GLM-OCR task prompt (default {PROMPT!r})")
    p.add_argument("--file", help="OCR this image instead of capturing a region")
    p.add_argument("--loop", action="store_true", help="press Enter for each snip, q to quit")
    p.add_argument("--unwrap", action="store_true",
                   help="join lines broken by the pane width (GLM-OCR usually does this itself)")
    p.add_argument("--escape-newlines", action="store_true",
                   help="write each line break as the two characters \\n, so the text is one line")
    p.add_argument("--max-tokens", type=int, default=MAX_TOKENS,
                   help=f"token limit per snip; hitting it is an error (default {MAX_TOKENS})")
    p.add_argument("--log", help="append each result to this JSONL file (stays local)")
    p.add_argument("--keep-images", metavar="DIR", help="save each captured snip to DIR")
    p.add_argument("--timeout", type=float, default=300, help="seconds to wait for Ollama")
    p.add_argument("--no-notify", action="store_true", help="skip macOS notifications")
    args = p.parse_args()
    if args.file and not os.path.isfile(args.file):
        p.error(f"no such file: {args.file}")
    return args


def main():
    args = parse_args()
    check_local(OLLAMA_URL)
    if not args.loop:
        sys.exit(0 if handle(args) else 1)
    print("Enter = snip, q then Enter = quit")
    while True:
        try:
            cmd = input("> ")
        except (EOFError, KeyboardInterrupt):
            break
        if cmd.strip().lower() == "q":
            break
        handle(args)


if __name__ == "__main__":
    main()
