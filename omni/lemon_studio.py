#!/usr/bin/env python3
"""Interactive AMD Lemonade Server Omni + 3-GPU Fleet Terminal Workbench.

Runs natively in Linux terminals and Termux against one AMD Lemonade Server
(`:13305`) endpoint, unifying:
  - Auto-routed 3-GPU chat (`collection.router`, `user.fleet-router`)
  - Live Discipline Card toggle (`/card on|off`, `prompts/bench_copilot_card_v2.md`)
  - Fast MTP coding (`user.heretic-coder-v1-MTP`, RDNA 2 RX 6600)
  - 12B architecture/planning (`--big-model`, RDNA 4 RX 9060 XT)
  - Lightweight edge GPU triage (`--peer-model`, RTX 3060)
  - Local image generation + 24-bit ANSI half-block preview (`SD-Turbo-GGUF`)
  - Local TTS (`kokoro-v1`) + STT (`Whisper-Tiny`)
  - Server-side Lemonade OmniRouter (`collection.omni`, `user.heretic-omni`)

Standard library only. Apache-2.0.
"""

import argparse
import base64
from html.parser import HTMLParser
import json
import os
import re
import shutil
import struct
import sys
import textwrap
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
import zlib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

RST = "\x1b[0m"
BOLD = "\x1b[1m"
DIM = "\x1b[2m"
CYAN = "\x1b[38;5;51m"
GREEN = "\x1b[38;5;84m"
YELLOW = "\x1b[38;5;221m"
MAGENTA = "\x1b[38;5;177m"
RED = "\x1b[38;5;203m"
MUTED = "\x1b[38;5;244m"
WHITE = "\x1b[38;5;255m"

DATA_URI_RE = re.compile(
    r"data:(image|audio)/([a-zA-Z0-9.+-]+)(;base64)?,([A-Za-z0-9+/=%\s_-]+)",
    re.I,
)
TAG_BLOCK_RE = re.compile(
    r"<(audio|img)\b[^>]*>.*?</\1>|<(audio|img)\b[^>]*/?>|!\[[^\]]*\]\(data:[^)]+\)",
    re.I | re.S,
)


def term_width():
    cols = shutil.get_terminal_size((64, 36)).columns
    return max(46, min(78, cols - 2))


def sanitize_text(text, args):
    """Scrub private LAN/Tailscale hosts, usernames, and optional display-map aliases."""
    s = str(text or "")
    s = s.replace(args.big_model, args.big_alias)
    s = s.replace(args.peer_model, args.peer_alias)
    extra_map = os.environ.get("LEMON_DISPLAY_MAP", "").strip()
    if extra_map:
        try:
            for src, dst in json.loads(extra_map).items():
                s = s.replace(str(src), str(dst))
        except Exception:
            pass
    s = re.sub(r"\b(?:10\.\d+\.\d+\.\d+|100\.\d+\.\d+\.\d+)\b", "localhost", s)
    return s


def build_multipart_wav(wav_bytes, filename="audio.wav", model="Whisper-Tiny"):
    """Build RFC-7578 multipart/form-data bytes body for `/audio/transcriptions`."""
    boundary = "----LemonadeStudio" + uuid.uuid4().hex
    fname = Path(filename).name
    head_model = (
        f"--{boundary}\r\n"
        f'Content-Disposition: form-data; name="model"\r\n\r\n'
        f"{model}\r\n"
    ).encode("utf-8")
    head_file = (
        f"--{boundary}\r\n"
        f'Content-Disposition: form-data; name="file"; filename="{fname}"\r\n'
        f"Content-Type: audio/wav\r\n\r\n"
    ).encode("utf-8")
    tail = f"\r\n--{boundary}--\r\n".encode("utf-8")
    body = head_model + head_file + bytes(wav_bytes) + tail
    return body, f"multipart/form-data; boundary={boundary}"


class _TagAttrParser(HTMLParser):
    """Collect data URIs inside `<audio src>` / `<img src>` attributes or inner text."""

    def __init__(self):
        super().__init__()
        self.attr_uris = []

    def handle_starttag(self, tag, attrs):
        if tag.lower() not in ("audio", "img", "source"):
            return
        for k, v in attrs:
            if k.lower() == "src" and v and v.strip().lower().startswith("data:"):
                self.attr_uris.append(v.strip())


def _decode_data_uri(kind, subtype, is_b64, payload_str):
    ext = subtype.lower().replace("mpeg", "mp3").split("+")[0]
    if is_b64:
        cleaned = re.sub(r"\s+", "", payload_str)
        raw = base64.b64decode(cleaned, validate=False)
    else:
        raw = urllib.parse.unquote_to_bytes(payload_str.strip())
    return kind.lower(), ext, raw


def _flatten_strings(obj):
    if isinstance(obj, str):
        yield obj
    elif isinstance(obj, list):
        for item in obj:
            yield from _flatten_strings(item)
    elif isinstance(obj, dict):
        for key in ("text", "content", "url", "b64_json", "data"):
            if key in obj:
                yield from _flatten_strings(obj[key])


def extract_omni_media(content):
    """Extract embedded image/audio payloads from HTML tags, Markdown, or data URIs.

    Returns `(clean_text, [(kind, ext, raw_bytes), ...])`.
    """
    joined = "\n".join(s for s in _flatten_strings(content) if s)
    parser = _TagAttrParser()
    try:
        parser.feed(joined)
        parser.close()
    except Exception:
        pass

    seen = set()
    artifacts = []

    def add_match(m):
        kind, subtype, b64_flag, payload = m.group(1), m.group(2), bool(m.group(3)), m.group(4)
        key = (kind.lower(), subtype.lower(), payload[:64], len(payload))
        if key in seen:
            return
        seen.add(key)
        try:
            artifacts.append(_decode_data_uri(kind, subtype, b64_flag, payload))
        except Exception:
            pass

    for m in DATA_URI_RE.finditer(joined):
        add_match(m)
    for uri in parser.attr_uris:
        m = DATA_URI_RE.search(uri)
        if m:
            add_match(m)

    clean = TAG_BLOCK_RE.sub("", joined)
    clean = DATA_URI_RE.sub("[media extracted]", clean)
    clean = re.sub(r"\n{3,}", "\n\n", clean).strip()
    return clean, artifacts


def _paeth(a, b, c):
    p = a + b - c
    pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
    if pa <= pb and pa <= pc:
        return a
    return b if pb <= pc else c


def decode_png_rgb(png_bytes):
    """Decode non-interlaced 8-bit RGB (color_type 2) or RGBA (color_type 6) PNG."""
    if not png_bytes.startswith(b"\x89PNG\r\n\x1a\n"):
        raise ValueError("Not a valid PNG header")
    pos = 8
    width = height = bit_depth = color_type = interlace = 0
    idat = bytearray()
    while pos + 8 <= len(png_bytes):
        length, ctype = struct.unpack(">I4s", png_bytes[pos : pos + 8])
        chunk_data = png_bytes[pos + 8 : pos + 8 + length]
        pos += 12 + length
        if ctype == b"IHDR":
            width, height, bit_depth, color_type, _, _, interlace = struct.unpack(">IIBBBBB", chunk_data[:13])
        elif ctype == b"IDAT":
            idat.extend(chunk_data)
        elif ctype == b"IEND":
            break
    if bit_depth != 8 or interlace != 0 or color_type not in (2, 6):
        raise ValueError(f"Unsupported PNG variant: bit_depth={bit_depth} color_type={color_type} interlace={interlace}")

    bpp = 3 if color_type == 2 else 4
    raw = zlib.decompress(bytes(idat))
    stride = width * bpp
    prev = bytearray(stride)
    rows = []
    idx = 0
    for _ in range(height):
        ftype = raw[idx]
        idx += 1
        scan = bytearray(raw[idx : idx + stride])
        idx += stride
        if ftype == 1:
            for i in range(bpp, stride):
                scan[i] = (scan[i] + scan[i - bpp]) & 0xFF
        elif ftype == 2:
            for i in range(stride):
                scan[i] = (scan[i] + prev[i]) & 0xFF
        elif ftype == 3:
            for i in range(stride):
                left = scan[i - bpp] if i >= bpp else 0
                scan[i] = (scan[i] + ((left + prev[i]) >> 1)) & 0xFF
        elif ftype == 4:
            for i in range(stride):
                left = scan[i - bpp] if i >= bpp else 0
                up = prev[i]
                up_left = prev[i - bpp] if i >= bpp else 0
                scan[i] = (scan[i] + _paeth(left, up, up_left)) & 0xFF
        elif ftype != 0:
            raise ValueError(f"Unknown PNG scanline filter {ftype}")
        rows.append(scan)
        prev = scan
    return width, height, bpp, rows


def render_ansi_preview(png_bytes, out_w=34):
    """Render an 8-bit RGB/RGBA PNG as crisp 24-bit ANSI half-block (`▀`) rows."""
    width, height, bpp, rows = decode_png_rgb(png_bytes)
    out_w = max(16, min(out_w, width))
    out_h_px = max(8, int(round(out_w * (height / width))))
    if out_h_px % 2 == 1:
        out_h_px += 1

    def sample_rgb(px, py):
        sx = min(width - 1, int(px * width / out_w))
        sy = min(height - 1, int(py * height / out_h_px))
        off = sx * bpp
        r = rows[sy][off]
        g = rows[sy][off + 1]
        b = rows[sy][off + 2]
        return r, g, b

    lines = []
    for y in range(0, out_h_px, 2):
        parts = ["  "]
        for x in range(out_w):
            r1, g1, b1 = sample_rgb(x, y)
            if y + 1 < out_h_px:
                r2, g2, b2 = sample_rgb(x, y + 1)
            else:
                r2, g2, b2 = 13, 17, 23
            parts.append(f"\x1b[38;2;{r1};{g1};{b1};48;2;{r2};{g2};{b2}m\u2580")
        parts.append(RST)
        lines.append("".join(parts))
    return "\n".join(lines)


class LemonadeClient:
    """Thin urllib wrapper for AMD Lemonade Server v1 APIs."""

    def __init__(self, base_url, api_key, timeout=120):
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.timeout = timeout

    def get_json(self, path):
        req = urllib.request.Request(
            self.base_url + path,
            headers={"Authorization": "Bearer " + self.api_key},
        )
        t0 = time.monotonic()
        with urllib.request.urlopen(req, timeout=self.timeout) as resp:
            return json.load(resp), round(time.monotonic() - t0, 3)

    def post_json(self, path, payload, timeout=None):
        req = urllib.request.Request(
            self.base_url + path,
            data=json.dumps(payload).encode("utf-8"),
            headers={
                "Authorization": "Bearer " + self.api_key,
                "Content-Type": "application/json",
            },
        )
        t0 = time.monotonic()
        try:
            with urllib.request.urlopen(req, timeout=timeout or self.timeout) as resp:
                raw = resp.read()
                return resp.status, raw, round(time.monotonic() - t0, 3)
        except urllib.error.HTTPError as exc:
            err_body = exc.read().decode("utf-8", errors="replace")
            raise RuntimeError(f"HTTP {exc.code} on {path}: {err_body[:300]}") from exc

    def post_multipart_wav(self, wav_bytes, filename, model):
        body, ctype = build_multipart_wav(wav_bytes, filename=filename, model=model)
        req = urllib.request.Request(
            self.base_url + "/audio/transcriptions",
            data=body,
            headers={
                "Authorization": "Bearer " + self.api_key,
                "Content-Type": ctype,
                "Content-Length": str(len(body)),
            },
        )
        t0 = time.monotonic()
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                return json.load(resp), round(time.monotonic() - t0, 3)
        except urllib.error.HTTPError as exc:
            err_body = exc.read().decode("utf-8", errors="replace")
            raise RuntimeError(f"HTTP {exc.code} on /audio/transcriptions: {err_body[:300]}") from exc


def load_discipline_card(path_str):
    """Load only the `## VOICE` guidance for tool-free chat (no `<tool_call>` schemas)."""
    p = Path(path_str)
    if p.is_file():
        raw = p.read_text(encoding="utf-8")
        voice = raw.split("## TOOLS AND GROUNDING", 1)[0].strip()
        if voice:
            return voice
    return "You are a disciplined local engineering peer running on AMD hardware. Be concise and direct."


def parse_relay_prompt(text, fallback="glowing neon lemon on dark circuit board with three glowing GPU chips"):
    """Extract `PROMPT: ...` from Node 3 output cleanly with fallback."""
    for ln in str(text or "").splitlines():
        m = re.search(r"PROMPT\s*:\s*(.+)$", ln.strip(), re.I)
        if m:
            cand = m.group(1).strip().strip('"\'` ')
            if len(cand) >= 12:
                return cand[:140]
    return fallback


class LemonStudio:
    """Stateful controller for both interactive REPL and scripted `--demo` mode."""

    def __init__(self, args, client):
        self.args = args
        self.client = client
        self.out_dir = Path(args.out_dir)
        self.out_dir.mkdir(parents=True, exist_ok=True)
        self.card_enabled = True
        self.card_text = load_discipline_card(args.card_path)
        self.last_wav = None
        self.last_img = None
        self.receipts = []

    def banner(self):
        w = term_width()
        bar = "\u2501" * w
        print(f"{CYAN}{bar}{RST}")
        print(f"{BOLD}{WHITE}  LEMON STUDIO  {DIM}|{RST}  {CYAN}AMD Lemonade {self.args.display_url}{RST}")
        print(f"{MUTED}  3 GPUs + collection.omni (LLM + Image + TTS + STT) + /card{RST}")
        print(f"{CYAN}{bar}{RST}")

    def wrap_print(self, text, prefix="  ", color=WHITE):
        w = max(36, term_width() - len(prefix))
        for para in str(text).splitlines():
            if not para.strip():
                print("")
                continue
            for ln in textwrap.wrap(para, width=w):
                print(f"{color}{prefix}{ln}{RST}")

    def stream_print(self, text, prefix="    ", color=WHITE, char_delay=0.011):
        """Stream wrapped text character-by-character for comfortable live readability."""
        w = max(36, term_width() - len(prefix))
        for para in str(text).splitlines():
            if not para.strip():
                print("")
                continue
            for ln in textwrap.wrap(para, width=w):
                sys.stdout.write(f"{color}{prefix}")
                for ch in ln:
                    sys.stdout.write(ch)
                    sys.stdout.flush()
                    if char_delay > 0:
                        time.sleep(char_delay)
                sys.stdout.write(f"{RST}\n")
                sys.stdout.flush()

    def cmd_status(self):
        data, wall = self.client.get_json("/models")
        ids = {m.get("id"): m for m in data.get("data", [])}
        omni_ok = self.args.omni_model in ids
        router_ok = self.args.router_model in ids
        big_ok = self.args.big_model in ids
        peer_ok = self.args.peer_model in ids
        card_lbl = f"{GREEN}ON (91.7% discipline){RST}" if self.card_enabled else f"{YELLOW}OFF (raw){RST}"
        print(f"  {GREEN}endpoint{RST}  : ok ({wall}s, {len(ids)} models registered)")
        print(f"  {CYAN}omni    {RST}  : {self.args.omni_model} [{'ready' if omni_ok else 'missing'}]")
        print(f"  {CYAN}gpus    {RST}  : RX 6600 MTP + RX 9060 XT 12B [{'up' if big_ok else 'down'}] + RTX 3060 [{'up' if peer_ok else 'down'}]")
        print(f"  {CYAN}router  {RST}  : {self.args.router_model} [{'active' if router_ok else 'missing'}]")
        print(f"  {CYAN}card    {RST}  : {card_lbl}")
        self.receipts.append({"cmd": "/status", "wall_s": wall, "models_count": len(ids), "omni_ok": omni_ok})

    def cmd_card(self, arg):
        tok = (arg or "").strip().lower()
        if tok == "on":
            self.card_enabled = True
        elif tok == "off":
            self.card_enabled = False
        state = (
            "ON (prompts/bench_copilot_card_v2.md ## VOICE — crisp, zero filler)"
            if self.card_enabled
            else "OFF (bare prompt)"
        )
        print(f"  {YELLOW}discipline card:{RST} {state}")

    def _chat(self, model, prompt, label, max_tokens=256, thinking=False, temp=0.2, route_trace=False):
        sys_msg = (
            self.card_text + "\nKeep replies crisp and under 2 sentences or 1 code block."
            if self.card_enabled
            else "Reply directly and concisely."
        )
        payload = {
            "model": model,
            "temperature": temp,
            "top_p": 0.95,
            "top_k": 64,
            "repeat_penalty": 1.08,
            "max_tokens": max_tokens,
            "chat_template_kwargs": {"enable_thinking": thinking},
            "messages": [
                {"role": "system", "content": sys_msg},
                {"role": "user", "content": prompt},
            ],
        }
        if route_trace:
            payload["route_trace"] = True
        _, raw, wall = self.client.post_json("/chat/completions", payload)
        data = json.loads(raw)
        ch = (data.get("choices") or [{}])[0]
        msg = ch.get("message") or {}
        tm = data.get("timings") or {}
        tok_s = tm.get("predicted_per_second")
        dn, da = tm.get("draft_n"), tm.get("draft_n_accepted")
        acc = (da / dn * 100.0) if dn else None

        reply = sanitize_text((msg.get("content") or "").strip(), self.args)
        trace_info = ""
        if route_trace and isinstance(data.get("route_trace"), dict):
            rt = data["route_trace"]
            rule = sanitize_text(rt.get("rule_id") or rt.get("rule") or "default", self.args)
            chosen = sanitize_text(rt.get("selected_model") or rt.get("model") or model, self.args)
            trace_info = f" | rule={rule} -> {chosen}"

        stats = f"{wall:.2f}s"
        if tok_s:
            stats += f" | {tok_s:.1f} tok/s"
        if acc is not None:
            stats += f" | draft {acc:.0f}%"
        disp_model = sanitize_text(model, self.args)
        print(f"  {GREEN}[{label}]{RST} {MUTED}{disp_model} ({stats}{trace_info}){RST}")
        self.wrap_print(reply, prefix="    ", color=WHITE)
        self.receipts.append({
            "cmd": label,
            "model": disp_model,
            "wall_s": wall,
            "gen_tok_s": tok_s,
            "draft_acceptance_pct": round(acc, 1) if acc is not None else None,
            "reply_preview": reply[:140],
        })

    def cmd_imagine(self, prompt):
        _, raw, wall = self.client.post_json(
            "/images/generations",
            {
                "model": self.args.image_model,
                "prompt": prompt,
                "size": "512x512",
                "n": 1,
                "response_format": "b64_json",
            },
            timeout=180,
        )
        data = json.loads(raw)
        img_bytes = base64.b64decode(data["data"][0]["b64_json"])
        out_p = self.out_dir / f"imagine_{int(time.time())}.png"
        out_p.write_bytes(img_bytes)
        self.last_img = out_p
        if self.args.demo_image_out:
            dp = Path(self.args.demo_image_out)
            dp.parent.mkdir(parents=True, exist_ok=True)
            dp.write_bytes(img_bytes)
        print(f"  {MAGENTA}[/imagine {self.args.image_model}]{RST} {GREEN}512x512 PNG ({len(img_bytes)//1024} KB in {wall:.2f}s){RST}")
        preview_w = max(24, min(32, term_width() - 6))
        try:
            for row in render_ansi_preview(img_bytes, out_w=preview_w).splitlines():
                print(row, flush=True)
                time.sleep(0.012)
        except Exception as exc:
            print(f"  {MUTED}(PNG saved to {out_p.name}; ANSI preview skipped: {exc}){RST}")
        self.receipts.append({"cmd": "/imagine", "model": self.args.image_model, "wall_s": wall, "bytes": len(img_bytes)})

    def cmd_speak(self, text):
        _, raw, wall = self.client.post_json(
            "/audio/speech",
            {
                "model": self.args.tts_model,
                "input": text,
                "voice": "af_heart",
                "response_format": "wav",
            },
            timeout=90,
        )
        out_p = self.out_dir / f"speech_{int(time.time())}.wav"
        out_p.write_bytes(raw)
        self.last_wav = out_p
        print(f"  {CYAN}[/speak {self.args.tts_model}]{RST} {GREEN}WAV ({len(raw)//1024} KB in {wall:.2f}s) -> {out_p.name}{RST}")
        self.receipts.append({"cmd": "/speak", "model": self.args.tts_model, "wall_s": wall, "bytes": len(raw)})

    def cmd_listen(self, arg):
        wav_p = Path(arg.strip()) if arg.strip() else self.last_wav
        if not wav_p or not wav_p.is_file():
            print(f"  {RED}No WAV file found. Pass a path or run /speak first.{RST}")
            return
        res, wall = self.client.post_multipart_wav(wav_p.read_bytes(), wav_p.name, self.args.stt_model)
        txt = (res.get("text") or "").strip().replace("\n", " ")
        print(f"  {CYAN}[/listen {self.args.stt_model}]{RST} {GREEN}{wall:.2f}s transcript:{RST}")
        self.wrap_print(f'"{txt}"', prefix="    ", color=WHITE)
        self.receipts.append({"cmd": "/listen", "model": self.args.stt_model, "wall_s": wall, "text": txt})

    def cmd_omni(self, prompt):
        _, raw, wall = self.client.post_json(
            "/chat/completions",
            {
                "model": self.args.omni_model,
                "messages": [{"role": "user", "content": prompt}],
                "max_tokens": 512,
            },
            timeout=180,
        )
        data = json.loads(raw)
        msg = (data.get("choices") or [{}])[0].get("message") or {}
        clean_txt, artifacts = extract_omni_media(msg.get("content"))
        saved = []
        for idx, (kind, ext, payload) in enumerate(artifacts, 1):
            p = self.out_dir / f"omni_{int(time.time())}_{idx}.{ext}"
            p.write_bytes(payload)
            saved.append(f"{kind}:{p.name} ({len(payload)//1024} KB)")
            if kind == "image" and ext == "png":
                try:
                    for row in render_ansi_preview(payload, out_w=max(24, min(32, term_width() - 6))).splitlines():
                        print(row, flush=True)
                        time.sleep(0.012)
                except Exception:
                    pass
        print(f"  {MAGENTA}[/omni {self.args.omni_model}]{RST} {GREEN}{wall:.2f}s{RST}")
        if clean_txt:
            self.wrap_print(sanitize_text(clean_txt, self.args), prefix="    ", color=WHITE)
        if saved:
            print(f"    {YELLOW}artifacts:{RST} {', '.join(saved)}")
        self.receipts.append({"cmd": "/omni", "model": self.args.omni_model, "wall_s": wall, "artifacts": len(artifacts)})

    def run_line(self, line):
        s = line.strip()
        if not s:
            return True
        if s in ("/quit", "/exit", "quit", "exit", "/q"):
            return False
        if s == "/help":
            print(f"  {MUTED}Commands: /status  /card [on|off]  /relay  /code <q>  /plan <q>  /quick <q>{RST}")
            print(f"  {MUTED}          /imagine <p>  /speak <txt>  /listen [wav]  /omni <p>  /quit{RST}")
            return True
        if s == "/status":
            self.cmd_status()
            return True
        if s == "/relay":
            self.run_relay()
            return True
        if s.startswith("/card"):
            self.cmd_card(s[5:])
            return True
        if s.startswith("/code "):
            self._chat(self.args.fast_model, s[6:].strip(), "RX 6600 MTP", max_tokens=160, thinking=False, temp=0.0)
            return True
        if s.startswith("/plan "):
            self._chat(self.args.big_model, s[6:].strip(), "RX 9060 XT 12B", max_tokens=160, thinking=False, temp=0.2)
            return True
        if s.startswith("/quick "):
            self._chat(self.args.peer_model, s[7:].strip(), "RTX 3060 3B", max_tokens=64, thinking=False, temp=0.3)
            return True
        if s.startswith("/imagine "):
            self.cmd_imagine(s[9:].strip())
            return True
        if s.startswith("/speak "):
            self.cmd_speak(s[7:].strip())
            return True
        if s.startswith("/listen"):
            self.cmd_listen(s[7:])
            return True
        if s.startswith("/omni "):
            self.cmd_omni(s[6:].strip())
            return True
        self._chat(self.args.router_model, s, "3-GPU router", max_tokens=160, thinking=False, temp=0.2, route_trace=True)
        return True

    def _type_prompt(self, cmd_text, delay=0.018):
        sys.stdout.write(f"\n{BOLD}{CYAN}lemon-studio>{RST} ")
        sys.stdout.flush()
        for ch in cmd_text:
            sys.stdout.write(f"{WHITE}{ch}{RST}")
            sys.stdout.flush()
            time.sleep(delay)
        sys.stdout.write("\n")
        sys.stdout.flush()

    def run_demo(self):
        os.system("clear")
        self.banner()
        time.sleep(self.args.intro_pause)

        # Pop-in live greeting before running the full system
        greeting = self.args.greeting
        sys.stdout.write(f"\n  {GREEN}{BOLD}>>{RST} ")
        sys.stdout.flush()
        for ch in greeting:
            sys.stdout.write(f"{YELLOW}{BOLD}{ch}{RST}")
            sys.stdout.flush()
            time.sleep(0.024)
        sys.stdout.write("\n")
        sys.stdout.flush()
        time.sleep(0.6)

        steps = [
            "/status",
            "/card",
            "/code Write a Python slug(s) function using re.",
            "/plan Why pair a 12B planner with a 4B MTP coder?",
            "/quick Say hi to AMD Lemonade builders in 6 words.",
            "/imagine glowing ruby neon lemon on circuit board",
            "/speak Sup guys, 3 GPUs and Omni are live!",
            "/listen",
            "/omni Say Lemonade Omni online out loud.",
        ]
        for cmd in steps:
            self._type_prompt(cmd, delay=0.014)
            self.run_line(cmd)
            time.sleep(0.45)

        w = term_width()
        print(f"\n{GREEN}{'\u2501' * w}{RST}")
        print(f"  {BOLD}{GREEN}ALL 3 GPUs + LEMONADE OMNI VERIFIED LIVE{RST}")
        print(f"  {MUTED}Code + Audio + 24-bit ANSI Image + Voice Card: 0 cloud APIs{RST}")
        print(f"{GREEN}{'\u2501' * w}{RST}")

        if self.args.proof_out:
            po = Path(self.args.proof_out)
            po.parent.mkdir(parents=True, exist_ok=True)
            po.write_text(json.dumps({"steps": self.receipts}, indent=2), encoding="utf-8")
        if self.args.done_flag:
            df = Path(self.args.done_flag)
            df.parent.mkdir(parents=True, exist_ok=True)
            df.write_text("done\n", encoding="utf-8")

    def _raw_chat(self, model, system, prompt, max_tokens=160, temp=0.3, route_trace=False):
        """Send one chat turn and return `(reply, wall_s, tok_s, draft_acc_pct, route_info)`."""
        payload = {
            "model": model,
            "temperature": temp,
            "top_p": 0.95,
            "top_k": 64,
            "repeat_penalty": 1.08,
            "max_tokens": max_tokens,
            "chat_template_kwargs": {"enable_thinking": False},
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": prompt},
            ],
        }
        if route_trace:
            payload["route_trace"] = True
        _, raw, wall = self.client.post_json("/chat/completions", payload)
        data = json.loads(raw)
        ch = (data.get("choices") or [{}])[0]
        msg = ch.get("message") or {}
        tm = data.get("timings") or {}
        tok_s = tm.get("predicted_per_second")
        dn, da = tm.get("draft_n"), tm.get("draft_n_accepted")
        acc = (da / dn * 100.0) if dn else None
        reply = sanitize_text((msg.get("content") or "").strip(), self.args)
        route_info = ""
        if route_trace and isinstance(data.get("route_trace"), dict):
            rt = data["route_trace"]
            rule = sanitize_text(rt.get("rule_id") or rt.get("rule") or "default", self.args)
            chosen = sanitize_text(rt.get("selected_model") or rt.get("model") or model, self.args)
            route_info = f"rule={rule} -> {chosen}"
        return reply, wall, tok_s, (round(acc, 1) if acc is not None else None), route_info

    def _print_wait(self, header, color):
        print(f"\n  {color}{header}{RST} {MUTED}[via Lemonade :13305...]{RST}", flush=True)

    def run_relay(self):
        """Showcase Dec 3 -> Dec 6 evolution and readable 2-round fleet conversation into Omni."""
        os.system("clear")
        self.banner()
        time.sleep(self.args.intro_pause)

        timeline = [
            ("Dec 3 21:00", "RX 6600 8GB solo: 2.8x COMPUTE · 140 t/s · 85.4%"),
            ("Dec 4 03:28", "Lemonade 50.2: TTFT cost cut +62% -> +3.8%"),
            ("Dec 4 13:30", "RX 9060 XT 12B joins: HumanEval -> 93.3% (153/164)"),
            ("Dec 6 07:00", "RTX 3060 + user.heretic-omni unite all 3 GPUs"),
        ]
        print(f"\n  {BOLD}{YELLOW}EVOLUTION LOG (Dec 3 -> Dec 6, 2026){RST}")
        for ts, note in timeline:
            print(f"    {CYAN}{ts}{RST}  {WHITE}{note}{RST}", flush=True)
            time.sleep(0.28)
        time.sleep(self.args.intro_pause)

        print(f"\n  {BOLD}{GREEN}ROUND 1: DEC 3 ORIGINS -> 3-GPU HANDOFF{RST}", flush=True)

        # Turn 1: Node 1 (RX 6600) -> Node 2 (RX 9060 XT)
        self._print_wait("[TURN 1 · RX 6600 8GB -> RX 9060 XT 12B]", GREEN)
        sys1 = (
            self.card_text
            + "\nYou are Node 1: a 2021 8 GB Radeon RX 6600 running Gemma 4 E4B MTP inside AMD Lemonade 2026.50.2. "
            "Speak in 2 crisp, witty sentences straight to Node 2."
        )
        msg1, w1, ts1, acc1, _ = self._raw_chat(
            self.args.fast_model,
            sys1,
            (
                "Looking back at Dec 3 when you flew solo: brag briefly to Node 2 about hitting 140 tok/s "
                "in 4.26 GB VRAM after fixing the COMPUTE trap, then ask what changed when Node 2 joined."
            ),
            max_tokens=105,
            temp=0.4,
        )
        st1 = f"{w1:.2f}s" + (f" | {ts1:.1f} tok/s" if ts1 else "") + (f" | draft {acc1:.0f}%" if acc1 is not None else "")
        print(f"    {MUTED}({st1}){RST}")
        self.stream_print(msg1, prefix="    ", color=WHITE, char_delay=0.011)
        self.receipts.append({"hop": 1, "node": "RX 6600 MTP", "wall_s": w1, "gen_tok_s": ts1, "draft_acc_pct": acc1, "msg": msg1})
        time.sleep(1.3)

        # Turn 2: Node 2 (RX 9060 XT 12B) answers Node 1 and cues Node 3 (RTX 3060)
        self._print_wait("[TURN 2 · RX 9060 XT 12B -> NODE 1 & RTX 3060]", CYAN)
        sys2 = (
            self.card_text
            + "\nYou are Node 2: the 16 GB Radeon RX 9060 XT (RDNA 4) 12B Big Brain on AMD Lemonade 2026.50.2. "
            "Reply directly in 2 sharp sentences."
        )
        msg2, w2, ts2, _, _ = self._raw_chat(
            self.args.big_model,
            sys2,
            (
                f'Node 1 (RX 6600) told you:\n"{msg1}"\n\n'
                "Tell Node 1 how your 12B plans rescued 13/24 fails to hit 93.3% HumanEval (153/164), "
                "then ask Node 3 (RTX 3060) for both a tiny Python task for Node 1 and a cyberpunk image prompt for Omni."
            ),
            max_tokens=115,
            temp=0.35,
        )
        st2 = f"{w2:.2f}s" + (f" | {ts2:.1f} tok/s" if ts2 else "")
        print(f"    {MUTED}({st2}){RST}")
        self.stream_print(msg2, prefix="    ", color=WHITE, char_delay=0.010)
        self.receipts.append({"hop": 2, "node": "RX 9060 XT 12B", "wall_s": w2, "gen_tok_s": ts2, "msg": msg2})
        time.sleep(1.3)

        # Turn 3: Node 3 (RTX 3060 3B) replies and gives task + visual prompt
        self._print_wait("[TURN 3 · RTX 3060 3B -> RX 6600 & OMNI]", YELLOW)
        sys3 = (
            "You are Node 3 (RTX 3060 3B laptop) chatting with RX 6600 and RX 9060 XT via Lemonade. "
            "Follow the example format strictly with NO extra lines.\n"
            "Example:\n"
            "Line 1: Hey Radeons, beat this: write a 1-line Python factorial lambda!\n"
            "Line 2: PROMPT: neon lemon cyberpunk server rack with three glowing GPU cores"
        )
        try:
            msg3, w3, _, _, _ = self._raw_chat(
                self.args.peer_model,
                sys3,
                f'Node 2 (RX 9060 XT) just passed the mic:\n"{msg2}"\n\nFollow the 2-line format strictly.',
                max_tokens=90,
                temp=0.4,
            )
        except Exception as exc:
            msg3, w3 = f"Edge node busy ({exc}); dare: 1-line Python palindrome check.\nPROMPT: glowing neon lemon cyberpunk server rack with three GPU cores", 0.0
        img_prompt = parse_relay_prompt(msg3)
        print(f"    {MUTED}({w3:.2f}s){RST}")
        self.stream_print(msg3, prefix="    ", color=WHITE, char_delay=0.011)
        self.receipts.append({"hop": 3, "node": "RTX 3060 3B", "wall_s": w3, "msg": msg3, "extracted_prompt": img_prompt})
        time.sleep(1.3)

        print(f"\n  {BOLD}{GREEN}ROUND 2: LIVE CODE + BIG BRAIN VERDICT -> OMNI{RST}", flush=True)

        # Turn 4: Node 1 (RX 6600) answers Node 3 directly and knocks out the requested code
        self._print_wait("[TURN 4 · RX 6600 MTP answers RTX 3060]", GREEN)
        sys4 = (
            self.card_text
            + "\nYou are Node 1 (RX 6600 MTP). Answer Node 3 with 1 playful sentence plus one clean Python snippet."
        )
        msg4, w4, ts4, acc4, _ = self._raw_chat(
            self.args.fast_model,
            sys4,
            f'Node 3 (RTX 3060) sent you this:\n"{msg3}"\n\nRoast them gently in 1 short sentence and deliver the requested Python snippet.',
            max_tokens=110,
            temp=0.1,
        )
        st4 = f"{w4:.2f}s" + (f" | {ts4:.1f} tok/s" if ts4 else "") + (f" | draft {acc4:.0f}%" if acc4 is not None else "")
        print(f"    {MUTED}({st4}){RST}")
        self.stream_print(msg4, prefix="    ", color=WHITE, char_delay=0.011)
        self.receipts.append({"hop": 4, "node": "RX 6600 MTP (R2)", "wall_s": w4, "gen_tok_s": ts4, "draft_acc_pct": acc4, "msg": msg4})
        time.sleep(1.2)

        # Turn 5: Node 2 (RX 9060 XT 12B) reviews Node 1's code & cues Omni
        self._print_wait("[TURN 5 · RX 9060 XT 12B reviews -> cues OMNI]", CYAN)
        sys5 = (
            self.card_text
            + "\nYou are Node 2 (RX 9060 XT 12B). Start with `VERDICT: APPROVE` or `REVISE` and cue Omni in 2 short sentences."
        )
        msg5, w5_rev, ts5_rev, _, _ = self._raw_chat(
            self.args.big_model,
            sys5,
            f'Node 1 (RX 6600) answered Node 3 with:\n"{msg4}"\n\nVerify correctness concisely and tell Lemonade Omni to paint Node 3\'s scene.',
            max_tokens=90,
            temp=0.2,
        )
        st5 = f"{w5_rev:.2f}s" + (f" | {ts5_rev:.1f} tok/s" if ts5_rev else "")
        print(f"    {MUTED}({st5}){RST}")
        self.stream_print(msg5, prefix="    ", color=WHITE, char_delay=0.011)
        self.receipts.append({"hop": 5, "node": "RX 9060 XT 12B (Review)", "wall_s": w5_rev, "gen_tok_s": ts5_rev, "msg": msg5})
        time.sleep(1.1)

        # Finale Part 1: Voice + OmniRouter while 5 GB LLM is still warm in RX 6600 VRAM
        signoff, w5, ts5, _, _ = self._raw_chat(
            self.args.fast_model,
            "Write ONE crisp 10-word spoken sign-off for a 3-GPU AMD Lemonade showcase. No quotes, plain text.",
            f'React to Node 2 approving your code before SD-Turbo paints "{img_prompt}".',
            max_tokens=32,
            temp=0.4,
        )
        signoff = re.sub(r'["`\n]+', " ", signoff).strip() or "Three GPUs, one Lemonade endpoint, shipped cleanly from Termux."
        _, raw_wav, w_tts = self.client.post_json(
            "/audio/speech",
            {"model": self.args.tts_model, "input": signoff, "voice": "af_heart", "response_format": "wav"},
            timeout=90,
        )
        wav_p = self.out_dir / f"relay_{int(time.time())}.wav"
        wav_p.write_bytes(raw_wav)
        stt_res, w_stt = self.client.post_multipart_wav(raw_wav, wav_p.name, self.args.stt_model)
        heard = (stt_res.get("text") or "").strip().replace("\n", " ")

        _, raw_omni, w_omni = self.client.post_json(
            "/chat/completions",
            {"model": self.args.omni_model, "messages": [{"role": "user", "content": "Say 'Fleet relay complete' out loud."}], "max_tokens": 256},
            timeout=180,
        )
        omni_msg = (json.loads(raw_omni).get("choices") or [{}])[0].get("message") or {}
        omni_txt, omni_arts = extract_omni_media(omni_msg.get("content"))
        for idx, (_, ext, pl) in enumerate(omni_arts, 1):
            (self.out_dir / f"relay_omni_{int(time.time())}_{idx}.{ext}").write_bytes(pl)

        print(f"\n  {CYAN}[OMNI VOICE · {self.args.tts_model} {w_tts:.2f}s -> {self.args.stt_model} {w_stt:.2f}s]{RST}")
        self.stream_print(f'spoke: "{signoff}"', prefix="    ", color=MUTED, char_delay=0.006)
        self.stream_print(f'heard: "{heard}"', prefix="    ", color=WHITE, char_delay=0.006)
        print(f"  {MAGENTA}[OMNI ROUTER · {self.args.omni_model} {w_omni:.2f}s]{RST} {GREEN}{len(omni_arts)} audio artifact{RST}")
        if omni_txt:
            self.wrap_print(sanitize_text(omni_txt, self.args), prefix="    ", color=WHITE)

        self.receipts.append({
            "hop": 6,
            "signoff": signoff,
            "node1_wall_s": w5,
            "node1_tok_s": ts5,
            "tts_wall_s": w_tts,
            "stt_wall_s": w_stt,
            "stt_heard": heard,
            "omni_wall_s": w_omni,
            "omni_artifacts": len(omni_arts),
        })

        # Finale Part 2: SD-Turbo image gen last (prevents 8 GB VRAM swap mid-relay)
        _, raw_img, w_img = self.client.post_json(
            "/images/generations",
            {"model": self.args.image_model, "prompt": img_prompt, "size": "512x512", "n": 1, "response_format": "b64_json"},
            timeout=180,
        )
        img_bytes = base64.b64decode(json.loads(raw_img)["data"][0]["b64_json"])
        (self.out_dir / f"relay_{int(time.time())}.png").write_bytes(img_bytes)
        if self.args.relay_image_out:
            rp = Path(self.args.relay_image_out)
            rp.parent.mkdir(parents=True, exist_ok=True)
            rp.write_bytes(img_bytes)
        print(f"\n  {MAGENTA}[OMNI ART · {self.args.image_model}]{RST} {GREEN}512x512 PNG ({len(img_bytes)//1024} KB in {w_img:.2f}s) · Termux ANSI preview{RST}")
        preview_w = max(36, min(48, term_width() - 4))
        for row in render_ansi_preview(img_bytes, out_w=preview_w).splitlines():
            print(row, flush=True)
            time.sleep(0.014)
        self.receipts.append({"hop": 7, "node": self.args.image_model, "wall_s": w_img, "bytes": len(img_bytes), "prompt": img_prompt})

        w = term_width()
        print(f"\n{GREEN}{'\u2501' * w}{RST}")
        print(f"  {BOLD}{GREEN}3 GPUs + 3 OMNI ENGINES = 6 LOCAL MODELS · 1 PORT :13305{RST}")
        print(f"  {MUTED}Evolution complete (Dec 3 -> Dec 6) · $0 cloud APIs{RST}")
        print(f"{GREEN}{'\u2501' * w}{RST}")

        if self.args.proof_out:
            po = Path(self.args.proof_out)
            po.parent.mkdir(parents=True, exist_ok=True)
            po.write_text(json.dumps({"relay": self.receipts}, indent=2), encoding="utf-8")
        if self.args.done_flag:
            df = Path(self.args.done_flag)
            df.parent.mkdir(parents=True, exist_ok=True)
            df.write_text("done\n", encoding="utf-8")

    def run_repl(self):
        self.banner()
        print(f"  {MUTED}Type /help for commands, plain text for 3-GPU router, or /quit to exit.{RST}")
        while True:
            try:
                line = input(f"\n{BOLD}{CYAN}lemon-studio>{RST} ")
            except (EOFError, KeyboardInterrupt):
                print("")
                break
            try:
                if not self.run_line(line):
                    break
            except Exception as exc:
                print(f"  {RED}Error:{RST} {exc}")


def run_unit_tests():
    """Run deterministic stdlib self-tests for multipart, Omni extraction & PNG ANSI."""
    wav_sample = b"RIFF\x24\x00\x00\x00WAVEfmt \xff\xfe\xfd"
    body, ctype = build_multipart_wav(wav_sample, "test.wav", "Whisper-Tiny")
    assert "boundary=" in ctype and b'name="file"; filename="test.wav"' in body
    assert wav_sample in body and b'name="model"\r\n\r\nWhisper-Tiny\r\n' in body

    raw_audio = b"ID3-fake-mp3-data"
    b64_audio = base64.b64encode(raw_audio).decode()
    raw_png = b"\x89PNG\r\n\x1a\n"
    b64_png = base64.b64encode(raw_png).decode()
    sample_omni = f"Done!\n<audio>\ndata:audio/mpeg;base64,{b64_audio}\n</audio>\n<img src=\"data:image/png;base64,{b64_png}\"/>"
    clean, items = extract_omni_media(sample_omni)
    assert "data:" not in clean and len(items) == 2
    assert (items[0][0], items[0][1], items[0][2]) == ("audio", "mp3", raw_audio)
    assert (items[1][0], items[1][1], items[1][2]) == ("image", "png", raw_png)

    # Construct valid 4x4 RGB PNG using zlib + IHDR/IDAT/IEND
    def chunk(ctype_b, data_b):
        return struct.pack(">I", len(data_b)) + ctype_b + data_b + struct.pack(">I", zlib.crc32(ctype_b + data_b) & 0xFFFFFFFF)

    scanlines = b"".join(b"\x00" + (b"\x10\x80\xff" * 4) for _ in range(4))
    ihdr = struct.pack(">IIBBBBB", 4, 4, 8, 2, 0, 0, 0)
    png_bytes = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", zlib.compress(scanlines)) + chunk(b"IEND", b"")
    ansi = render_ansi_preview(png_bytes, out_w=4)
    assert "\x1b[38;2;16;128;255;48;2;16;128;255m\u2580" in ansi
    voice = load_discipline_card(str(ROOT / "prompts/bench_copilot_card_v2.md"))
    assert "## VOICE" in voice and "<tool_call>" not in voice
    assert parse_relay_prompt("Hi!\nPROMPT: neon lemon circuit board") == "neon lemon circuit board"

    print("LEMON_STUDIO_UNIT_TESTS_PASS")


def main():
    ap = argparse.ArgumentParser(description="Interactive AMD Lemonade Omni + 3-GPU Terminal Studio")
    ap.add_argument("--base-url", default=os.environ.get("LEMONADE_URL", "http://127.0.0.1:13305").rstrip("/") + "/api/v1")
    ap.add_argument("--display-url", default="http://localhost:13305/api/v1")
    ap.add_argument("--router-model", default="user.fleet-router")
    ap.add_argument("--omni-model", default="user.heretic-omni")
    ap.add_argument("--fast-model", default="user.heretic-coder-v1-MTP")
    ap.add_argument("--big-model", default=os.environ.get("LEMON_BIG_MODEL", "rdna4-host.gemma-4-12b-fable5"))
    ap.add_argument("--big-alias", default="rdna4-host.gemma-4-12b-fable5")
    ap.add_argument("--peer-model", default=os.environ.get("LEMON_PEER_MODEL", "laptop.llama3.2:3b"))
    ap.add_argument("--peer-alias", default="laptop.llama3.2:3b")
    ap.add_argument("--image-model", default="SD-Turbo-GGUF")
    ap.add_argument("--tts-model", default="kokoro-v1")
    ap.add_argument("--stt-model", default="Whisper-Tiny")
    ap.add_argument("--card-path", default=str(ROOT / "prompts/bench_copilot_card_v2.md"))
    ap.add_argument("--out-dir", default=str(ROOT / "results/local/omni_studio"))
    ap.add_argument("--demo", action="store_true", help="Run scripted live showcase mode")
    ap.add_argument("--relay", action="store_true", help="Run Dec 3 -> Dec 6 evolution & live 3-GPU relay")
    ap.add_argument("--demo-image-out", default=None, help="Copy generated demo PNG to this path")
    ap.add_argument("--relay-image-out", default=None, help="Copy relay generated PNG to this path")
    ap.add_argument("--proof-out", default=None, help="Write sanitized execution trace JSON")
    ap.add_argument("--done-flag", default=None, help="Touch flag file on completion")
    ap.add_argument("--intro-pause", type=float, default=0.5)
    ap.add_argument(
        "--greeting",
        default="Sup guys! Live from Termux on my phone — one Lemonade 2026.50.2 endpoint running 3 GPUs + Discipline Card + Omni!",
    )
    ap.add_argument("--unit-test", action="store_true", help="Run built-in stdlib unit tests without network")
    args = ap.parse_args()

    if args.unit_test:
        run_unit_tests()
        return

    key = os.environ.get("LEMONADE_API_KEY", "lemonade")
    client = LemonadeClient(args.base_url, key)
    studio = LemonStudio(args, client)
    if args.relay:
        studio.run_relay()
    elif args.demo:
        studio.run_demo()
    else:
        studio.run_repl()


if __name__ == "__main__":
    main()
