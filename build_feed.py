"""Лента для Claude: полные посты Телеграм-каналов PVT простым текстом.

Читает публичные веб-ленты t.me/s/<канал> (тот же разбор, что в суфлёре шаббата),
пишет site/6h.txt, site/12h.txt, site/24h.txt и site/index.html.
Запуск: python build_feed.py [папка_вывода]
"""
import html
import json
import re
import sys
import time
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

try:
    from zoneinfo import ZoneInfo
    IL = ZoneInfo("Asia/Jerusalem")
except Exception:  # Windows без tzdata
    IL = timezone(timedelta(hours=2))

HERE = Path(__file__).parent
_CFG = json.loads((HERE / "channels.json").read_text(encoding="utf-8"))
CHANNELS = _CFG["main"] if isinstance(_CFG, dict) else _CFG
# каналы другой стороны: в отдельную ленту «Что пишут о нас», только посты про Израиль
VRAG = _CFG.get("vrag", []) if isinstance(_CFG, dict) else []
VRAG_TOP = 25
ISRAEL = re.compile(
    r"израил|цахал|нетаньях|тель-авив|сионист|оккупац|иерусалим|"
    r"israel|idf|netanyahu|zionis|tel aviv|"
    r"إسرائيل|اسرائيل|الإسرائيلي|الاحتلال|الصهيون|الكيان|تل أبيب|نتنياهو|جيش العدو|"
    r"اسرائیل|صهیونیست|رژیم صهیونیستی|تل‌آویو|تل آویو|نتانیاهو|اشغالگر", re.I)
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"
WINDOWS = (6, 12, 24)


def http_get(url, retries=3):
    for attempt in range(retries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept-Language": "ru"})
            with urllib.request.urlopen(req, timeout=30) as r:
                return r.read().decode("utf-8", errors="replace")
        except Exception:
            if attempt == retries - 1:
                raise
            time.sleep(2 * (attempt + 1))


EMOJI_TAG = re.compile(r'<i class="emoji"[^>]*>(.*?)</i>', re.S)


def html_to_text(fragment):
    s = EMOJI_TAG.sub(r"\1", fragment)
    s = re.sub(r"<br\s*/?>", "\n", s)
    s = re.sub(r"</(p|div|blockquote)>", "\n", s)
    s = re.sub(r"<[^>]+>", "", s)
    s = html.unescape(s)
    s = re.sub(r"[ \t ]+", " ", s)
    s = re.sub(r" *\n *", "\n", s)
    return re.sub(r"\n{3,}", "\n\n", s).strip()


def parse_count(s):
    s = s.strip().replace(",", ".")
    mult = 1
    if s[-1:] in "KkКк":
        mult, s = 1000, s[:-1]
    elif s[-1:] in "MmМм":
        mult, s = 1_000_000, s[:-1]
    try:
        return int(float(s) * mult)
    except ValueError:
        return 0


def parse_page(page):
    posts = []
    for chunk in page.split('class="tgme_widget_message_wrap')[1:]:
        m = re.search(r'data-post="([^"/]+)/(\d+)"', chunk)
        dt = re.search(r'<time datetime="([^"]+)"', chunk)
        if not m or not dt:
            continue
        body = re.sub(r'<a class="tgme_widget_message_reply.*?</a>', "", chunk, flags=re.S)
        tm = re.search(r'<div class="tgme_widget_message_text js-message_text"[^>]*>(.*?)</div>', body, re.S)
        photos = re.findall(r"tgme_widget_message_photo_wrap[^>]*background-image:url\('([^']+)'\)", body)
        videos = re.findall(r'<video[^>]+src="([^"]+)"', body)
        thumbs = re.findall(r"tgme_widget_message_video_thumb[^>]*background-image:url\('([^']+)'\)", body)
        n_video = max(len(videos), len(re.findall(r"tgme_widget_message_video_player", body)))
        views = re.search(r'tgme_widget_message_views">([^<]+)<', body)
        fwd = re.search(r'tgme_widget_message_forwarded_from_name[^>]*>(?:<span[^>]*>)?([^<]+)<', body)
        posts.append({
            "id": int(m.group(2)),
            "channel": m.group(1),
            "date": datetime.fromisoformat(dt.group(1)),
            "text": html_to_text(tm.group(1)) if tm else "",
            "photos": photos,
            "videos": videos,
            "thumbs": thumbs,
            "n_video": n_video,
            "views": parse_count(views.group(1)) if views else 0,
            "fwd": html.unescape(fwd.group(1)).strip() if fwd else None,
            "link": f"https://t.me/{m.group(1)}/{m.group(2)}",
        })
    return posts


def fetch_channel(channel, since):
    found, before = {}, None
    for _ in range(25):
        url = f"https://t.me/s/{channel}" + (f"?before={before}" if before else "")
        posts = parse_page(http_get(url))
        if not posts:
            break
        for p in posts:
            if p["date"] >= since:
                found[p["id"]] = p
        oldest = min(posts, key=lambda p: p["id"])
        if oldest["date"] < since:
            break
        before = oldest["id"]
        time.sleep(0.7)
    return list(found.values())


def merge_albums(posts):
    """Альбом в Телеграме — несколько постов подряд в одну минуту, текст у одного. Склеиваем."""
    out = []
    for p in sorted(posts, key=lambda p: (p["channel"], p["id"])):
        prev = out[-1] if out else None
        if (prev and prev["channel"] == p["channel"] and p["id"] - prev["id"] <= 10
                and abs((p["date"] - prev["date"]).total_seconds()) <= 90
                and (not p["text"] or not prev["text"])):
            prev["text"] = prev["text"] or p["text"]
            prev["photos"] += p["photos"]
            prev["videos"] += p["videos"]
            prev["thumbs"] += p["thumbs"]
            prev["n_video"] += p["n_video"]
            prev["views"] = max(prev["views"], p["views"])
            continue
        out.append(dict(p))
    return out


BASE = "https://moleculo24.github.io/pvt-feed/"


def http_bytes(url):
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=30) as r:
        return r.read()


def save_media(posts, out):
    """Фото и кадры из видео — файлами в site/media/<имя>.jpg (лёгкие, их берёт Claude для плашек).
    Сами видео тяжёлые (сотни МБ за сутки) — их не храним: site/media.json даёт ссылку на файл
    Телеграма, а v.html#<имя> открывает её в браузере. Пишет у каждого поста p["media"] — список имён."""
    from concurrent.futures import ThreadPoolExecutor
    import shutil
    mdir = out / "media"
    shutil.rmtree(mdir, ignore_errors=True)
    mdir.mkdir(parents=True)
    jobs, videos = [], {}
    for p in posts:
        base = f"{p['channel']}_{p['id']}"
        p["media"] = []
        for i, u in enumerate(p["photos"], 1):
            jobs.append((p, f"{base}_f{i}", u))
        for i in range(1, max(p["n_video"], len(p["videos"]), len(p["thumbs"])) + 1):
            name = f"{base}_v{i}"
            src = p["videos"][i - 1] if i <= len(p["videos"]) else None
            # нет прямого файла (видео больше лимита веб-версии) — ведём на сам пост в браузере
            videos[name] = src or f"https://t.me/{p['channel']}/{p['id']}?embed=1"
            jobs.append((p, name, p["thumbs"][i - 1] if i <= len(p["thumbs"]) else None))

    # кадры из видео: превью Телеграма всего 320 px — берём кадр из самого видео через ffmpeg;
    # готовые кадры хранятся в frame_cache между запусками (в GitHub — через actions/cache)
    cache = HERE / "frame_cache"
    cache.mkdir(exist_ok=True)
    for old in cache.glob("*.jpg"):
        if time.time() - old.stat().st_mtime > 26 * 3600:
            old.unlink()
    ffmpeg = shutil.which("ffmpeg")

    def video_frame(name):
        src = videos.get(name, "")
        if not ffmpeg or "telesco.pe" not in src and ".mp4" not in src:
            return None
        cached = cache / f"{name}.jpg"
        if not cached.exists():
            import subprocess
            try:
                subprocess.run([ffmpeg, "-loglevel", "error", "-y", "-ss", "1", "-i", src,
                                "-frames:v", "1", "-vf", "scale='min(1280,iw)':-2", "-q:v", "3",
                                str(cached)], timeout=90, check=True)
            except Exception:
                cached.unlink(missing_ok=True)
                return None
        return cached.read_bytes() if cached.exists() and cached.stat().st_size > 0 else None

    def fetch(job):
        p, name, url = job
        try:
            data = video_frame(name) if name in videos else None
            if data is None and url:
                data = http_bytes(url)
            if data:
                (mdir / f"{name}.jpg").write_bytes(data)
            return p, name
        except Exception:
            # кадра нет, но видео всё равно доступно по v.html
            return (p, name) if name in videos else (p, None)

    with ThreadPoolExecutor(8) as ex:
        for p, name in ex.map(fetch, jobs):
            if name:
                p["media"].append(name)
    for p in posts:
        p["media"].sort()
    (out / "media.json").write_text(json.dumps(videos, ensure_ascii=False), encoding="utf-8")
    size = sum(f.stat().st_size for f in mdir.iterdir())
    print(f"медиа: {len(list(mdir.iterdir()))} картинок, {size // 1_000_000} МБ; видео-ссылок: {len(videos)}")


def fmt_views(n):
    return f"{n/1000:.1f} тыс." if n >= 1000 else str(n)


def render(posts, hours, now, failed, title="ЛЕНТА PVT", channels=None, intro=None):
    channels = channels or CHANNELS
    il_now = now.astimezone(IL)
    lines = [
        f"{title} ЗА {hours} ЧАСОВ",
        f"Собрано: {il_now:%d.%m.%Y %H:%M} по израильскому времени. Посты с {(il_now - timedelta(hours=hours)):%d.%m %H:%M}.",
        f"Каналы: {', '.join(channels)}. Постов: {len(posts)}. Сначала самые новые. Время у постов — израильское.",
        f"Медиа у поста — строка «Медиа:» с именами. Имя на _f — фото: {BASE}media/<имя>.jpg. "
        f"Имя на _v — видео: смотреть и сохранять {BASE}v.html#<имя>, его кадр-картинка {BASE}media/<имя>.jpg (если есть).",
    ]
    if intro:
        lines[3:3] = [intro]
    if failed:
        lines.append("НЕ ПРОЧИТАНЫ (ошибка): " + ", ".join(failed))
    lines.append("")
    for p in sorted(posts, key=lambda p: p["date"], reverse=True):
        t = p["date"].astimezone(IL)
        media = []
        if p["photos"]:
            media.append(f"фото {len(p['photos'])}")
        if p["n_video"]:
            media.append(f"видео {p['n_video']}")
        head = f"=== {p['channel']} · {t:%d.%m %H:%M} · просмотров {fmt_views(p['views'])}"
        if media:
            head += " · " + ", ".join(media)
        lines.append(head)
        lines.append(f"Ссылка: {p['link']}")
        if p.get("media"):
            lines.append("Медиа: " + ", ".join(p["media"]))
        if p["fwd"]:
            lines.append(f"Переслано из: {p['fwd']}")
        lines.append(clean(p["text"]) or "(без текста — только медиа)")
        lines.append("")
    return lines


SUBSCRIBE = re.compile(r"(подпис|subscribe|join us|наш канал|канал yeni|@\w+\s*$|t\.me/\S+\s*$)", re.I)


def clean(text):
    """Без строк-рекламы канала («Подписаться…», «@канал») — они только раздувают ленту."""
    keep = [ln for ln in text.split("\n") if not (len(ln) < 90 and SUBSCRIBE.search(ln))]
    return "\n".join(keep).strip()


PART = 40000  # знаков в одном файле: столько Claude в приложении читает целиком


def write_parts(lines, out, name):
    """Делит ленту на файлы до PART знаков по границам постов; шапка — в каждом. Возвращает имена."""
    head_end = lines.index("") + 1
    head, body = lines[:head_end], lines[head_end:]
    posts, cur = [], []
    for ln in body:
        cur.append(ln)
        if ln == "":
            posts.append(cur)
            cur = []
    parts, cur, size = [], [], 0
    for p in posts:
        n = sum(len(x) + 1 for x in p)
        if cur and size + n > PART:
            parts.append(cur)
            cur, size = [], 0
        cur.append(p)
        size += n
    parts.append(cur)
    names = []
    for i, chunk in enumerate(parts, 1):
        fname = f"{name}_{i}.txt"
        others = ", ".join(f"{name}_{j}.txt" for j in range(1, len(parts) + 1) if j != i)
        note = [f"ЧАСТЬ {i} ИЗ {len(parts)}." + (f" Остальные части: {others}" if others else " Других частей нет."), ""]
        text = "\n".join(head[:-1] + note + [x for p in chunk for x in p])
        (out / fname).write_text(text, encoding="utf-8")
        names.append((fname, len(text)))
    return names


def main():
    out = Path(sys.argv[1]) if len(sys.argv) > 1 else HERE / "site"
    out.mkdir(parents=True, exist_ok=True)
    now = datetime.now(timezone.utc)
    since = now - timedelta(hours=max(WINDOWS))
    from concurrent.futures import ThreadPoolExecutor

    def grab(ch):
        try:
            got = fetch_channel(ch, since)
            print(f"{ch}: {len(got)}")
            return ch, got
        except Exception as e:
            print(f"{ch}: ОШИБКА {e}")
            return ch, None

    with ThreadPoolExecutor(6) as ex:
        res = dict(ex.map(grab, CHANNELS + VRAG))
    failed = [ch for ch in CHANNELS if res[ch] is None]
    posts = merge_albums([p for ch in CHANNELS for p in (res[ch] or [])])
    vrag_failed = [ch for ch in VRAG if res[ch] is None]
    vrag = []
    for ch in VRAG:  # не больше VRAG_TOP самых просматриваемых постов про Израиль с канала
        hits = [p for p in merge_albums(res[ch] or []) if ISRAEL.search(p["text"])]
        vrag += sorted(hits, key=lambda p: p["views"], reverse=True)[:VRAG_TOP]
    save_media(posts, out)
    (out / "v.html").write_text(VIDEO_HTML, encoding="utf-8")
    for old in out.glob("*.txt"):
        old.unlink()
    links = []
    for h in WINDOWS:
        part = [p for p in posts if p["date"] >= now - timedelta(hours=h)]
        names = write_parts(render(part, h, now, failed), out, f"{h}h")
        files = ", ".join(f'<a href="{f}">{f}</a> ({n} зн.)' for f, n in names)
        links.append(f"<li>{h} часов — постов: {len(part)}: {files}</li>")
        print(f"{h}h: {len(part)} постов, файлы: {names}")
    if VRAG:
        intro = ("Это НЕ новости, а что пишут об Израиле каналы другой стороны: Иран, Хизбалла, ХАМАС, Турция. "
                 "Только посты, где упомянут Израиль. Цитировать с указанием источника, как повод для разбора, не как факт.")
        names = write_parts(render(vrag, 24, now, vrag_failed, "ЧТО ПИШУТ О НАС", VRAG, intro), out, "vrag")
        files = ", ".join(f'<a href="{f}">{f}</a> ({n} зн.)' for f, n in names)
        links.append(f"<li>Что пишут о нас (24 часа) — постов: {len(vrag)}: {files}</li>")
        print(f"vrag: {len(vrag)} постов, файлы: {names}")
    il_now = now.astimezone(IL)
    (out / "index.txt").write_text(
        f"ЛЕНТА PVT. Обновлено {il_now:%d.%m.%Y %H:%M} по израильскому времени.\n"
        + "\n".join(re.sub(r"<[^>]+>", "", l) for l in links), encoding="utf-8")
    (out / "index.html").write_text(INDEX_HTML.format(
        stamp=f"{il_now:%d.%m.%Y %H:%M}", epoch=int(il_now.timestamp()),
        links="".join(links)), encoding="utf-8")


# Страница ленты для телефона: возраст ленты и кнопка «Обновить сейчас».
# Кнопка открывает страницу сборки на GitHub (нужен вход в GitHub в Safari):
# там «Run workflow» → «Run workflow». Ключей на странице нет — она публичная.
INDEX_HTML = """<!doctype html><html lang="ru"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Лента PVT</title>
<style>
body{{font:17px/1.45 -apple-system,system-ui,sans-serif;margin:0;padding:20px;background:#111;color:#eee}}
h1{{font-size:24px;margin:0 0 6px}}
#age{{font-size:20px;font-weight:700;margin:4px 0 18px}}
.ok{{color:#5ad17a}} .old{{color:#f2b84b}} .bad{{color:#ff6b5b}}
a.btn{{display:block;text-align:center;background:#2f6fed;color:#fff;text-decoration:none;
font-size:20px;font-weight:700;padding:16px;border-radius:14px;margin:0 0 10px}}
.hint{{color:#aaa;font-size:15px;margin:0 0 22px}}
#status{{font-size:16px;margin:0 0 18px;min-height:1em}}
ul{{padding-left:20px}} li{{margin:6px 0}} a{{color:#8fb4ff}}
</style></head><body>
<h1>Лента PVT</h1>
<div>Собрано: {stamp} (Израиль)</div>
<div id="age"></div>
<a class="btn" href="https://github.com/Moleculo24/pvt-feed/actions/workflows/feed.yml" target="_blank">Обновить сейчас</a>
<p class="hint">Откроется GitHub: нажмите «Run workflow», потом зелёную «Run workflow». Через 1–2 минуты вернитесь сюда — страница сама покажет, что лента обновилась.</p>
<div id="status"></div>
<ul>{links}</ul>
<script>
const built={epoch};
function age(){{
  const m=Math.round((Date.now()/1000-built)/60), el=document.getElementById('age');
  el.textContent=m<1?'только что':'ленте '+m+' мин';
  el.className=m<=20?'ok':(m<=60?'old':'bad');
}}
age(); setInterval(age,30000);
async function check(){{
  try{{
    const t=await (await fetch('index.txt?'+Date.now(),{{cache:'no-store'}})).text();
    const s=document.getElementById('status');
    if(!t.includes('{stamp}')){{s.textContent='Лента обновилась — обновляю страницу…';s.className='ok';setTimeout(()=>location.reload(),1500);}}
  }}catch(e){{}}
}}
setInterval(check,20000);
document.addEventListener('visibilitychange',()=>{{if(!document.hidden){{age();check();}}}});
</script></body></html>"""



# v.html#<имя видео> — открывает видео из поста прямо в браузере (без приложения Телеграм).
# В плеере Safari: «Поделиться» → «Сохранить видео». Ссылки на файлы Телеграма временные,
# поэтому берутся из свежего media.json при каждом открытии.
VIDEO_HTML = """<!doctype html><html lang="ru"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>Видео — Лента PVT</title>
<style>body{font:18px/1.4 -apple-system,system-ui,sans-serif;background:#111;color:#eee;padding:24px}a{color:#8fb4ff}</style>
</head><body><p id="m">Открываю видео…</p><script>
(async()=>{const n=decodeURIComponent(location.hash.slice(1)),m=document.getElementById('m');
try{const map=await (await fetch('media.json?'+Date.now(),{cache:'no-store'})).json();const u=map[n];
if(u){location.replace(u);return;}
m.textContent='Видео '+n+' уже нет в ленте за 24 часа.';}catch(e){m.textContent='Не удалось открыть: '+e;}})();
</script></body></html>"""

if __name__ == "__main__":
    main()
