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
CHANNELS = json.loads((HERE / "channels.json").read_text(encoding="utf-8"))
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
            prev["n_video"] += p["n_video"]
            prev["views"] = max(prev["views"], p["views"])
            continue
        out.append(dict(p))
    return out


def fmt_views(n):
    return f"{n/1000:.1f} тыс." if n >= 1000 else str(n)


def render(posts, hours, now, failed):
    il_now = now.astimezone(IL)
    lines = [
        f"ЛЕНТА PVT ЗА {hours} ЧАСОВ",
        f"Собрано: {il_now:%d.%m.%Y %H:%M} по израильскому времени. Посты с {(il_now - timedelta(hours=hours)):%d.%m %H:%M}.",
        f"Каналы: {', '.join(CHANNELS)}. Постов: {len(posts)}. Сначала самые новые. Время у постов — израильское.",
    ]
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
    posts, failed = [], []
    for ch in CHANNELS:
        try:
            got = fetch_channel(ch, since)
            print(f"{ch}: {len(got)}")
            posts += got
        except Exception as e:
            print(f"{ch}: ОШИБКА {e}")
            failed.append(ch)
    posts = merge_albums(posts)
    for old in out.glob("*.txt"):
        old.unlink()
    links = []
    for h in WINDOWS:
        part = [p for p in posts if p["date"] >= now - timedelta(hours=h)]
        names = write_parts(render(part, h, now, failed), out, f"{h}h")
        files = ", ".join(f'<a href="{f}">{f}</a> ({n} зн.)' for f, n in names)
        links.append(f"<li>{h} часов — постов: {len(part)}: {files}</li>")
        print(f"{h}h: {len(part)} постов, файлы: {names}")
    il_now = now.astimezone(IL)
    (out / "index.txt").write_text(
        f"ЛЕНТА PVT. Обновлено {il_now:%d.%m.%Y %H:%M} по израильскому времени.\n"
        + "\n".join(re.sub(r"<[^>]+>", "", l) for l in links), encoding="utf-8")
    (out / "index.html").write_text(
        '<!doctype html><meta charset="utf-8"><title>Лента PVT</title>'
        f"<h1>Лента PVT</h1><p>Обновлено {il_now:%d.%m.%Y %H:%M} (Израиль)</p><ul>{''.join(links)}</ul>",
        encoding="utf-8")


if __name__ == "__main__":
    main()
