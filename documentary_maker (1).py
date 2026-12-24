"""Documentary Maker: type a topic, get a narrated MP4.
Install:  pip install customtkinter pillow requests edge-tts
Also needs FFmpeg on PATH. Run:  python documentary_maker.py
"""
import asyncio, io, math, os, re, shutil, subprocess, tempfile, threading
from datetime import datetime
from tkinter import filedialog

import customtkinter as ctk
import edge_tts
import requests
from PIL import Image, ImageDraw, ImageFont, ImageOps

HEADERS = {"User-Agent": "DocumentaryMaker/1.0 (student project)"}
WIKI = "https://en.wikipedia.org/w/api.php"
COMMONS = "https://commons.wikimedia.org/w/api.php"
VOICES = {"Indian English (female)": "en-IN-NeerjaNeural",
          "Indian English (male)": "en-IN-PrabhatNeural",
          "US English (male)": "en-US-GuyNeural"}
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def api(url, **params):
    params.update(format="json", action="query")
    r = requests.get(url, params=params, headers=HEADERS, timeout=30)
    r.raise_for_status()
    return r.json().get("query", {})


def get_script(topic, seconds):
    hits = api(WIKI, list="search", srsearch=topic, srlimit=1).get("search")
    if not hits:
        raise ValueError("No Wikipedia article found. Try another topic.")
    title = hits[0]["title"]
    pages = api(WIKI, prop="extracts", explaintext=1, titles=title)["pages"]
    text = next(iter(pages.values()))["extract"]
    text = re.split(r"\n== (See also|References|Notes) ==", text)[0]
    text = re.sub(r"=+[^=\n]+=+", " ", text)          # remove headings
    text = re.sub(r"\([^()]*\)", "", text)            # remove brackets
    scenes, words, chunk = [], 0, []
    for s in re.split(r"(?<=[.!?])\s+", " ".join(text.split())):
        chunk.append(s)
        words += len(s.split())
        if len(" ".join(chunk).split()) >= 25:        # about 10 seconds
            scenes.append(" ".join(chunk))
            chunk = []
        if words >= seconds * 2.5:
            break
    if chunk:
        scenes.append(" ".join(chunk))
    return title, scenes


def get_images(title, count):
    pages = api(COMMONS, generator="search", gsrsearch=f"{title} filetype:bitmap",
                gsrnamespace=6, gsrlimit=min(count * 2, 50), prop="imageinfo",
                iiprop="url|extmetadata", iiurlwidth=1920).get("pages", {})
    images, credits = [], []
    for p in sorted(pages.values(), key=lambda p: p.get("index", 0)):
        try:
            info = p["imageinfo"][0]
            r = requests.get(info["thumburl"], headers=HEADERS, timeout=30)
            r.raise_for_status()
            images.append(Image.open(io.BytesIO(r.content)).convert("RGB"))
            meta = info.get("extmetadata", {})
            author = re.sub("<[^>]+>", "", meta.get("Artist", {}).get("value", "Unknown"))
            licence = meta.get("LicenseShortName", {}).get("value", "see page")
            credits.append(f"{author.strip()} | {licence} | {info['descriptionurl']}")
        except Exception:
            continue                                   # skip a bad image
        if len(images) == count:
            break
    return images, credits


def caption_png(text, size, path):
    w, h = size
    layer = Image.new("RGBA", size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(layer)
    fs = min(w, h) // 26
    try:
        font = ImageFont.truetype("arial.ttf", fs)
    except OSError:
        font = ImageFont.load_default(fs)
    lines = [""]
    for word in text.split():
        trial = f"{lines[-1]} {word}".strip()
        if draw.textlength(trial, font=font) > w * 0.86 and lines[-1]:
            lines.append(word)
        else:
            lines[-1] = trial
    y = h - len(lines) * fs * 1.35 - h * 0.07
    draw.rectangle([0, y - fs, w, h], fill=(0, 0, 0, 150))
    for line in lines:
        draw.text((w / 2, y), line, font=font, fill="white", anchor="ma")
        y += fs * 1.35
    layer.save(path)


def run(cmd):
    r = subprocess.run(cmd, capture_output=True, text=True, errors="ignore",
                       creationflags=NO_WINDOW)
    if r.returncode:
        raise RuntimeError(r.stderr[-400:])
    return r.stdout


def make_video(topic, seconds, size, voice, out, status):
    if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
        raise RuntimeError("FFmpeg not found. Install it and restart PyCharm.")
    status("Researching the topic...", 0.05)
    title, scenes = get_script(topic, seconds)
    status("Finding pictures...", 0.15)
    images, credits = get_images(title, len(scenes))
    images = images or [Image.new("RGB", size, (20, 30, 50))]
    w, h = size
    with tempfile.TemporaryDirectory() as tmp:
        clips = []
        for i, text in enumerate(scenes):
            status(f"Making scene {i + 1} of {len(scenes)}...", 0.2 + 0.7 * i / len(scenes))
            base = os.path.join(tmp, f"s{i}")
            audio, pic, cap, clip = (base + e for e in (".mp3", ".png", "_c.png", ".mp4"))
            asyncio.run(edge_tts.Communicate(text, voice).save(audio))
            length = float(run(["ffprobe", "-v", "error", "-show_entries",
                                "format=duration", "-of", "csv=p=0", audio]))
            frames = math.ceil((length + 0.4) * 30)
            ImageOps.fit(images[i % len(images)], (w * 2, h * 2)).save(pic)
            caption_png(text, size, cap)
            effect = (f"[0]zoompan=z='min(zoom+0.0005,1.15)':x='iw/2-(iw/zoom/2)':"
                      f"y='ih/2-(ih/zoom/2)':d={frames}:s={w}x{h}:fps=30[v];"
                      "[v][1]overlay,format=yuv420p[out];[2]apad[a]")
            run(["ffmpeg", "-y", "-i", pic, "-i", cap, "-i", audio,
                 "-filter_complex", effect, "-map", "[out]", "-map", "[a]",
                 "-t", str(frames / 30), "-c:v", "libx264", "-preset", "veryfast",
                 "-c:a", "aac", "-ar", "44100", "-ac", "2", clip])
            clips.append(clip)
        status("Joining scenes...", 0.95)
        listing = os.path.join(tmp, "list.txt")
        with open(listing, "w") as f:
            f.writelines(f"file '{os.path.basename(c)}'\n" for c in clips)
        run(["ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", listing, "-c", "copy", out])
    with open(os.path.splitext(out)[0] + "_credits.txt", "w", encoding="utf-8") as f:
        f.write(f"Script: Wikipedia, '{title}' (CC BY-SA 4.0)\n"
                f"https://en.wikipedia.org/wiki/{title.replace(' ', '_')}\n\n"
                "Images (Wikimedia Commons):\n" + "\n".join(credits))


class App(ctk.CTk):
    def __init__(self):
        super().__init__()
        self.title("Documentary Maker")
        self.geometry("460x470")
        ctk.CTkLabel(self, text="Documentary Maker", font=("Arial", 24, "bold")).pack(pady=20)
        self.topic = ctk.CTkEntry(self, width=380, placeholder_text="Topic, e.g. Hampi")
        self.topic.pack(pady=8)
        self.seconds = ctk.CTkEntry(self, width=380, placeholder_text="Length in seconds (default 60)")
        self.seconds.pack(pady=8)
        self.shape = ctk.CTkOptionMenu(self, width=380, values=["16:9 YouTube", "9:16 Shorts/Reels"])
        self.shape.pack(pady=8)
        self.voice = ctk.CTkOptionMenu(self, width=380, values=list(VOICES))
        self.voice.pack(pady=8)
        self.button = ctk.CTkButton(self, width=380, height=40, text="Create video", command=self.start)
        self.button.pack(pady=16)
        self.bar = ctk.CTkProgressBar(self, width=380)
        self.bar.set(0)
        self.bar.pack()
        self.info = ctk.CTkLabel(self, text="", wraplength=400)
        self.info.pack(pady=10)

    def status(self, text, value):
        self.after(0, lambda: (self.info.configure(text=text), self.bar.set(value)))

    def start(self):
        topic = self.topic.get().strip()
        length = self.seconds.get().strip() or "60"
        if not topic or not length.isdecimal() or int(length) < 5:
            return self.status("Enter a topic and a length of 5 seconds or more.", 0)
        out = filedialog.asksaveasfilename(
            defaultextension=".mp4", filetypes=[("MP4 video", "*.mp4")],
            initialfile=f"Documentary_{datetime.now():%Y%m%d_%H%M%S}.mp4")
        if not out:
            return
        size = (1280, 720) if self.shape.get().startswith("16") else (720, 1280)
        voice = VOICES[self.voice.get()]
        self.button.configure(state="disabled")

        def work():
            try:
                make_video(topic, int(length), size, voice, out, self.status)
                self.status(f"Done! Saved to {out}", 1)
            except Exception as e:
                self.status(f"Error: {e}", 0)
            finally:
                self.after(0, lambda: self.button.configure(state="normal"))

        threading.Thread(target=work, daemon=True).start()


if __name__ == "__main__":
    App().mainloop()
