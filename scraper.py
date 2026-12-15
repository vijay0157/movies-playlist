import os
import re
import requests
from bs4 import BeautifulSoup

# ==================== CONFIGURATION ====================
BASE_URL = "https://filmyfly.haus"
MAX_PAGE = 113
PAGES_PER_RUN = 10
LATEST_PAGES = 1
STATE_FILE = "next_page.txt"
OUTPUT_PLAYLIST = "playlist.m3u"
# =======================================================

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
    "Accept-Language": "en-US,en;q=0.9",
    "Cache-Control": "no-cache",
    "Pragma": "no-cache",
}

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

def scrape_movies(start_page, end_page, existing_titles=None):
    movies_data = []
    existing_titles = existing_titles or set()
    
    for page in range(start_page, end_page + 1):
        page_url = f"{BASE_URL}/" if page == 1 else f"{BASE_URL}/?page={page}"
        print(f"Scraping page: {page_url}")
        
        soup = get_soup(page_url)
        if not soup:
            continue
            
        items = soup.find_all('div', class_='A10')
        for item in items:
            try:
                # 1. Title & Movie Link निकालना
                title_tag = item.find('div', class_='row-title')
                link_tag = item.find('a')
                if not title_tag or not link_tag:
                    continue
                
                movie_title = title_tag.get_text(strip=True)
                if movie_title in existing_titles:
                    continue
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
                    continue
                
                # 4. "Download This Movie" वाला रीडायरेक्ट लिंक ढूँढना
                dlbtn_div = movie_soup.find('div', class_='dlbtn')
                if not dlbtn_div:
                    continue
                
                redirect_a = dlbtn_div.find('a')
                if not redirect_a:
                    continue
                    
                redirect_link = redirect_a.get('href')
                
                # 5. रीडायरेक्ट लिंक को खोलकर फाइनल डाउनलोड पेज तक पहुँचना
                final_soup = get_soup(redirect_link)
                if not final_soup:
                    continue
                
                # 6. क्वालिटी लिंक्स (720p HEVC, 1080p HEVC/HD/WEB-DL, 2160p HEVC) निकालना
                q_map = {}
                fallback_link = ""

                dlink_divs = final_soup.find_all('div', class_='dlink')
                if dlink_divs:
                    for dlink in dlink_divs:
                        a_tag = dlink.find('a')
                        if a_tag and a_tag.get('href'):
                            txt = a_tag.get_text().lower()
                            href = a_tag.get('href')
                            if "contact" in href:
                                continue
                            if "720" in txt and "hevc" in txt:
                                q_map.setdefault("720p HEVC", href)
                            elif "1080" in txt and "hevc" in txt:
                                q_map.setdefault("1080p HEVC", href)
                            elif "1080" in txt and "web" in txt:
                                q_map.setdefault("1080p WEB-DL", href)
                            elif "1080" in txt:
                                q_map.setdefault("1080p HD", href)
                            elif "2160" in txt and "hevc" in txt:
                                q_map.setdefault("2160p HEVC", href)
                            if ("1080" in txt or "hd" in txt or "cloud" in href):
                                fallback_link = href

                # Default priority: 1080p HEVC -> 1080p HD -> 1080p WEB-DL -> 2160p HEVC -> 720p HEVC -> fallback
                final_link = (
                    q_map.get("1080p HEVC")
                    or q_map.get("1080p HD")
                    or q_map.get("1080p WEB-DL")
                    or q_map.get("2160p HEVC")
                    or q_map.get("720p HEVC")
                    or fallback_link
                )

                # अगर ऊपर से न मिले, तो पेज के सभी लिंक्स में से आखिरी सही डाउनलोड लिंक ढूंढें
                if not final_link:
                    all_links = final_soup.find_all('a')
                    for a in reversed(all_links):
                        href = a.get('href')
                        txt = a.get_text().lower()
                        if href and ('1080' in txt or 'hd' in txt or 'filesdl' in href or 'drive' in href) and 'contact' not in href and 'index' not in href:
                            final_link = href
                            break

                q_order = ["720p HEVC", "1080p HEVC", "1080p HD", "1080p WEB-DL", "2160p HEVC"]
                qualities_str = "|".join(f"{k}|{q_map[k]}" for k in q_order if k in q_map) if len(q_map) > 1 else ""

                if final_link:
                    movies_data.append({
                        'title': movie_title,
                        'poster': poster_url,
                        'download_link': final_link,
                        'qualities': qualities_str
                    })
                    print(f"Added link ({len(q_map)} qualities) for: {movie_title}")
                    
            except Exception as e:
                print(f"Error parsing item: {e}")
                continue
                
    return movies_data

def load_existing_playlist():
    existing = []
    if not os.path.exists(OUTPUT_PLAYLIST):
        return existing
    with open(OUTPUT_PLAYLIST, 'r', encoding='utf-8') as f:
        lines = [l.strip() for l in f if l.strip()]
    cur_title, cur_poster, cur_qualities = None, "", ""
    for line in lines:
        if line.startswith("#EXTINF:"):
            cur_title = line.split(",", 1)[1].strip() if "," in line else "Movie"
            m = re.search(r'tvg-logo="([^"]*)"', line)
            cur_poster = m.group(1) if m else ""
            qm = re.search(r'qualities="([^"]*)"', line)
            cur_qualities = qm.group(1) if qm else ""
        elif line.startswith("http://") or line.startswith("https://"):
            if cur_title:
                existing.append({'title': cur_title, 'poster': cur_poster, 'download_link': line, 'qualities': cur_qualities})
            cur_title, cur_poster, cur_qualities = None, "", ""
    return existing

def update_playlist(movies, prepend=False):
    existing = load_existing_playlist()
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
            q_attr = f' qualities="{m["qualities"]}"' if m.get("qualities") else ""
            f.write(f'#EXTINF:-1 tvg-logo="{m["poster"]}"{q_attr} ,{m["title"]}\n')
            f.write(f'{m["download_link"]}\n')
    print(f"Playlist updated successfully with {len(merged)} items!")

if __name__ == "__main__":
    start_page, end_page, is_backfill = get_page_range()
    print(f"Mode: {'backfill' if is_backfill else 'latest'} | Pages: {start_page} to {end_page}")
    existing_titles = {
        m['title'] for m in load_existing_playlist()
        if is_backfill or m.get('qualities')
    }
    movies = scrape_movies(start_page, end_page, existing_titles)
    if movies:
        update_playlist(movies, prepend=(not is_backfill))
    else:
        print("No new movies found.")
    if is_backfill:
        save_next_page(end_page)
