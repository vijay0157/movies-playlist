import concurrent.futures
import os
import re
from urllib.parse import urlsplit
import requests
from bs4 import BeautifulSoup

# ==================== CONFIGURATION ====================
ENTRY_URL = "https://filmyfly.ml/"
BASE_URL = "https://filmyfly.ml"
MAX_PAGE = 114
PAGES_PER_RUN = 114
LATEST_PAGES = 1
MAX_WORKERS = 8
STATE_FILE = "next_page.txt"
OUTPUT_PLAYLIST = "playlist.m3u"
# =======================================================

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
    "Accept-Language": "en-US,en;q=0.9",
    "Cache-Control": "no-cache",
    "Pragma": "no-cache",
}

def resolve_base_url():
    global BASE_URL
    try:
        r = requests.get(ENTRY_URL, headers=HEADERS, timeout=15, allow_redirects=True)
        if r.status_code == 200 and r.url:
            parts = urlsplit(r.url)
            if parts.scheme and parts.netloc:
                BASE_URL = f"{parts.scheme}://{parts.netloc}"
                print(f"Resolved active BASE_URL: {BASE_URL}")
                return
    except Exception as e:
        print(f"Could not resolve {ENTRY_URL}, using fallback {BASE_URL}: {e}")

def get_soup(url):
    try:
        response = requests.get(url, headers=HEADERS, timeout=15)
        if response.status_code == 200:
            return BeautifulSoup(response.text, 'html.parser')
    except Exception as e:
        print(f"Error fetching {url}: {e}")
    return None

def get_page_range():
    if os.path.exists(STATE_FILE):
        val = open(STATE_FILE, 'r', encoding='utf-8').read().strip()
        if val.upper() == "DONE":
            return 1, LATEST_PAGES, False
        try:
            start = int(val)
            if start > MAX_PAGE:
                return 1, LATEST_PAGES, False
            end = min(start + PAGES_PER_RUN - 1, MAX_PAGE)
            return start, end, True
        except ValueError:
            pass
    return 11, min(11 + PAGES_PER_RUN - 1, MAX_PAGE), True

def save_next_page(end_page):
    with open(STATE_FILE, 'w', encoding='utf-8') as f:
        f.write("DONE\n" if end_page >= MAX_PAGE else f"{end_page + 1}\n")

def scrape_single_item(item, existing_map, force_rescrape=False):
    try:
        # 1. Title & Movie Link निकालना
        title_tag = item.find('div', class_='row-title')
        link_tag = item.find('a')
        if not title_tag or not link_tag:
            return []

        movie_title = title_tag.get_text(strip=True)
        if not force_rescrape:
            split_prefix = movie_title + " ["
            split_prevs = [v for k, v in existing_map.items() if k.startswith(split_prefix)]
            if split_prevs:
                return split_prevs
            prev = existing_map.get(movie_title)
            if prev and (prev.get('qualities') or prev.get('parts')):
                return [prev]
        relative_movie_link = link_tag.get('href')
        movie_link = BASE_URL + relative_movie_link if relative_movie_link.startswith('/') else relative_movie_link

        # 2. Poster Image URL बदलना
        img_tag = item.find('img')
        poster_url = ""
        if img_tag:
            raw_poster = img_tag.get('src') or img_tag.get('data-src')
            if raw_poster:
                poster_url = raw_poster.replace('60-65-2x', '280-380-3x')

        print(f"Processing movie: {movie_title}")

        # 3. Movie Page को बैकग्राउंड में खोलना
        movie_soup = get_soup(movie_link)
        if not movie_soup:
            return None

        # 4. "Download This Movie" वाला रीडायरेक्ट लिंक ढूँढना
        dlbtn_div = movie_soup.find('div', class_='dlbtn')
        if not dlbtn_div:
            return None

        redirect_a = dlbtn_div.find('a')
        if not redirect_a:
            return None

        redirect_link = redirect_a.get('href')

        # 5. रीडायरेक्ट लिंक को खोलकर फाइनल डाउनलोड पेज तक पहुँचना
        final_soup = get_soup(redirect_link)
        if not final_soup:
            return None

        # 6. क्वालिटी और स्प्लिट पार्ट्स (Part-01, Part-02...) निकालना (स्प्लिट पार्ट्स में Zip को प्राथमिकता)
        def classify_btn(txt, href):
            is_10bit = "10bit" in txt or "10-bit" in txt
            if "480" in txt and "hevc" in txt:
                return "480p HEVC 10bit" if is_10bit else "480p HEVC"
            if "480" in txt:
                return "480p HD"
            if "720" in txt and "hevc" in txt:
                return "720p HEVC 10bit" if is_10bit else "720p HEVC"
            if "720" in txt and "web" in txt:
                return "720p WEB-DL"
            if "720" in txt:
                return "720p HD"
            if "1080" in txt and "hevc" in txt:
                return "1080p HEVC 10bit" if is_10bit else "1080p HEVC"
            if "1080" in txt and "web" in txt:
                return "1080p WEB-DL"
            if "1080" in txt:
                return "1080p HD"
            if "2160" in txt and "hevc" in txt:
                return "2160p HEVC 10bit" if is_10bit else "2160p HEVC"
            if "2160" in txt and "web" in txt:
                return "2160p WEB-DL"
            if "2160" in txt:
                return "2160p HD"
            return None

        Q_ORDER = [
            "480p HEVC", "480p HEVC 10bit", "480p HD",
            "720p HEVC", "720p HEVC 10bit", "720p HD", "720p WEB-DL",
            "1080p HEVC", "1080p HEVC 10bit", "1080p HD", "1080p WEB-DL",
            "2160p HEVC", "2160p HEVC 10bit", "2160p HD", "2160p WEB-DL",
        ]

        def format_qualities(qm):
            return "|".join(f"{k}|{qm[k]}" for k in Q_ORDER if k in qm) if len(qm) > 1 else ""

        def pick_best(qm, fb=""):
            return (
                qm.get("1080p HEVC")
                or qm.get("1080p HD")
                or qm.get("1080p WEB-DL")
                or qm.get("2160p HEVC")
                or qm.get("2160p HD")
                or qm.get("2160p WEB-DL")
                or qm.get("720p HEVC")
                or qm.get("720p HD")
                or qm.get("720p WEB-DL")
                or qm.get("480p HEVC")
                or qm.get("480p HD")
                or fb
            )

        parts_data = {}
        parts_order = []
        zip_q_map = {}
        zip_fallback = ""
        current_part = "MAIN"
        last_heading = ""
        auto_part_idx = 1
        part_pat = re.compile(
            r'(Part[-\s]*0*\d+(?:\s*\([^)]*\))?'
            r'|Ep(?:isodes?)?\.?[-\s]*\d+(?:\s*(?:-|to|–)\s*\d+)?'
            r'|Vol(?:ume)?\.?[-\s]*0*\d+'
            r'|Season[-\s]*0*\d+'
            r'|CD[-\s]*0*\d+)',
            re.I,
        )

        for node in final_soup.descendants:
            if getattr(node, 'name', None) == 'div' and 'dlink' in (node.get('class') or []):
                a_tag = node.find('a')
                if a_tag and a_tag.get('href'):
                    txt = a_tag.get_text().lower()
                    href = a_tag.get('href').replace("/drive/", "/cloud/")
                    if "contact" in href:
                        continue
                    is_zip_btn = ("-zip" in txt or " zip" in txt or "zip}" in txt or current_part == "ZIP")
                    q_key = classify_btn(txt, href)
                    if is_zip_btn:
                        if q_key:
                            zip_q_map.setdefault(q_key, href)
                        if "1080" in txt or "hd" in txt or "cloud" in href:
                            zip_fallback = href
                    else:
                        if last_heading and q_key and current_part in parts_data and q_key in parts_data[current_part]['q']:
                            auto_part_idx += 1
                            current_part = last_heading if last_heading not in parts_data else f"Part-{auto_part_idx:02d}"
                            last_heading = ""
                        if current_part not in parts_data:
                            parts_data[current_part] = {'q': {}, 'fb': ''}
                            parts_order.append(current_part)
                        if q_key:
                            parts_data[current_part]['q'].setdefault(q_key, href)
                        if "1080" in txt or "hd" in txt or "cloud" in href:
                            parts_data[current_part]['fb'] = href
            elif isinstance(node, str):
                if node.find_parent('div', class_='dlink'):
                    continue
                t_str = node.strip()
                if t_str and len(t_str) <= 90:
                    pm = part_pat.search(t_str)
                    if pm:
                        current_part = re.sub(r'\s+', ' ', pm.group(1)).strip()
                        last_heading = ""
                    elif "zip" in t_str.lower() and ("ep" in t_str.lower() or "audio" in t_str.lower()):
                        current_part = "ZIP"
                        last_heading = ""
                    elif not any(skip in t_str.lower() for skip in ("file size", "created by", "linkmake", "login", "signup", "privacy", "dmca", "contact", "we provides")):
                        cleaned = re.sub(r'^[<>=×x~\-\s]+|[<>=×x~\-\s]+$', '', t_str).strip()
                        if 2 <= len(cleaned) <= 50:
                            last_heading = cleaned

        valid_parts = []
        for p_lbl in parts_order:
            best = pick_best(parts_data[p_lbl]['q'], parts_data[p_lbl]['fb'])
            if best:
                valid_parts.append((p_lbl, best, parts_data[p_lbl]['q']))

        zip_best = pick_best(zip_q_map, zip_fallback)
        out_entries = []

        if len(valid_parts) > 1 or (len(valid_parts) >= 1 and zip_best):
            for p_lbl, p_best, p_q_map in valid_parts:
                lbl_tag = "Main" if p_lbl == "MAIN" else p_lbl
                out_entries.append({
                    'title': f"{movie_title} [{lbl_tag}]",
                    'poster': poster_url,
                    'download_link': p_best,
                    'qualities': format_qualities(p_q_map),
                    'parts': ""
                })
            if zip_best:
                out_entries.append({
                    'title': f"{movie_title} [Full Zip]",
                    'poster': poster_url,
                    'download_link': zip_best,
                    'qualities': format_qualities(zip_q_map),
                    'parts': ""
                })
        elif len(valid_parts) == 1:
            out_entries.append({
                'title': movie_title,
                'poster': poster_url,
                'download_link': valid_parts[0][1],
                'qualities': format_qualities(valid_parts[0][2]),
                'parts': ""
            })
        elif zip_best:
            out_entries.append({
                'title': movie_title,
                'poster': poster_url,
                'download_link': zip_best,
                'qualities': format_qualities(zip_q_map),
                'parts': ""
            })

        if not out_entries:
            all_links = final_soup.find_all('a')
            for a in reversed(all_links):
                href = a.get('href')
                txt = a.get_text().lower()
                if href and ('1080' in txt or 'hd' in txt or 'filesdl' in href or 'drive' in href) and 'contact' not in href and 'index' not in href:
                    out_entries.append({
                        'title': movie_title,
                        'poster': poster_url,
                        'download_link': href.replace("/drive/", "/cloud/"),
                        'qualities': "",
                        'parts': ""
                    })
                    break

        if out_entries:
            print(f"Added {len(out_entries)} entry/entries ({len(valid_parts)} parts, zip={'yes' if zip_best else 'no'}) for: {movie_title}")
            return out_entries
    except Exception as e:
        print(f"Error parsing item: {e}")
    return []

def scrape_movies(start_page, end_page, existing_map=None, force_rescrape=False):
    movies_data = []
    existing_map = existing_map or {}

    with concurrent.futures.ThreadPoolExecutor(max_workers=MAX_WORKERS) as executor:
        for page in range(start_page, end_page + 1):
            page_url = f"{BASE_URL}/" if page == 1 else f"{BASE_URL}/?page={page}"
            print(f"Scraping page: {page_url}")

            soup = get_soup(page_url)
            if not soup:
                continue

            items = soup.find_all('div', class_='A10')
            results = list(executor.map(lambda it: scrape_single_item(it, existing_map, force_rescrape), items))
            for r in results:
                if r:
                    movies_data.extend(r)

    return movies_data

def load_existing_playlist():
    existing = []
    if not os.path.exists(OUTPUT_PLAYLIST):
        return existing
    with open(OUTPUT_PLAYLIST, 'r', encoding='utf-8') as f:
        lines = [l.strip() for l in f if l.strip()]
    cur_title, cur_poster, cur_qualities, cur_parts = None, "", "", ""
    for line in lines:
        if line.startswith("#EXTINF:"):
            cur_title = line.split(",", 1)[1].strip() if "," in line else "Movie"
            m = re.search(r'tvg-logo="([^"]*)"', line)
            cur_poster = m.group(1) if m else ""
            qm = re.search(r'qualities="([^"]*)"', line)
            cur_qualities = qm.group(1) if qm else ""
            pm = re.search(r'parts="([^"]*)"', line)
            cur_parts = pm.group(1) if pm else ""
        elif line.startswith("http://") or line.startswith("https://"):
            if cur_title:
                existing.append({'title': cur_title, 'poster': cur_poster, 'download_link': line, 'qualities': cur_qualities, 'parts': cur_parts})
            cur_title, cur_poster, cur_qualities, cur_parts = None, "", "", ""
    return existing

def update_playlist(movies, prepend=False, overwrite_existing=False):
    existing = load_existing_playlist()
    if overwrite_existing:
        fresh_map = {(m['title'] or m['download_link']): m for m in movies}
        # Remove old unsplit single entry when fresh split entries exist, and old split entries when now unsplit
        split_bases = {re.sub(r'\s+\[[^\]]+\]$', '', m['title']) for m in movies if m['title'].endswith(']')}
        unsplit_titles = {m['title'] for m in movies if not m['title'].endswith(']')}
        existing = [
            fresh_map.get(m['title'] or m['download_link'], m)
            for m in existing
            if ((m['title'] not in split_bases) and (re.sub(r'\s+\[[^\]]+\]$', '', m['title']) not in unsplit_titles))
            or (m['title'] in fresh_map)
        ]
    seen = set()
    merged = []
    ordered = (movies + existing) if prepend else (existing + movies)
    for m in ordered:
        key = m['title'] or m['download_link']
        if key not in seen:
            seen.add(key)
            merged.append(m)
    with open(OUTPUT_PLAYLIST, 'w', encoding='utf-8') as f:
        f.write("#EXTM3U\n")
        for m in merged:
            dl = m["download_link"].replace("/drive/", "/cloud/")
            qs = m.get("qualities", "").replace("/drive/", "/cloud/")
            ps = m.get("parts", "").replace("/drive/", "/cloud/")
            q_attr = f' qualities="{qs}"' if qs else ""
            p_attr = f' parts="{ps}"' if ps else ""
            f.write(f'#EXTINF:-1 tvg-logo="{m["poster"]}"{q_attr}{p_attr} ,{m["title"]}\n')
            f.write(f'{dl}\n')
    print(f"Playlist updated successfully with {len(merged)} items!")

if __name__ == "__main__":
    resolve_base_url()
    force_all = os.environ.get("FORCE_RESCRAPE", "").strip().lower() in ("1", "true", "yes")
    if force_all:
        start_page, end_page, is_backfill = 1, MAX_PAGE, True
    else:
        start_page, end_page, is_backfill = get_page_range()
    print(f"Mode: {'backfill' if is_backfill else 'latest'} | Pages: {start_page} to {end_page} | force_all={force_all}")
    existing_map = {m['title']: m for m in load_existing_playlist()}
    movies = scrape_movies(start_page, end_page, existing_map, force_rescrape=is_backfill)
    if movies:
        update_playlist(movies, prepend=(start_page == 1), overwrite_existing=is_backfill)
    else:
        print("No new movies found.")
    if is_backfill:
        save_next_page(end_page)
