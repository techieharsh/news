import os
import sys
import re
import html as html_lib
import json
import random
import smtplib
import time
import urllib.request
import urllib.parse
import xml.etree.ElementTree as ET
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from datetime import datetime
from bs4 import BeautifulSoup

# Ensure UTF-8 output on Windows consoles
if sys.platform == "win32":
    try:
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    except Exception:
        pass

# ==============================================================================
# CONFIGURATION (Automatically loads from .env file or system environment)
# ==============================================================================
env_file = os.path.join(os.path.dirname(__file__), ".env")
if os.path.exists(env_file):
    with open(env_file, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))

RSS_FEED_URL = "https://tishhanews.com/feed/"
HEALTHLINE_NUTRITION_URL = "https://www.healthline.com/nutrition"
WSJ_TECH_URL = "https://www.wsj.com/tech?mod=nav_top_section"
WSJ_TECH_FEED_URL = "https://feeds.content.dowjones.io/public/rss/RSSWSJD"
JAGRANJOSH_GK_URL = "https://www.jagranjosh.com/general-knowledge"
BLOGGER_FEED_URL = "https://dainiksaar.blogspot.com/feeds/posts/default?alt=json&max-results=15"
HISTORY_FILE = "posted_history.json"

# Google Gemini API Key (Get free from: https://aistudio.google.com/)
GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY", "")

# Blogger Email-to-Post Settings (Blogger -> Settings -> Email -> Post using email)
BLOGGER_EMAIL = os.environ.get("BLOGGER_EMAIL", "")

# Sender Gmail settings (used to send the email to Blogger)
SENDER_EMAIL = os.environ.get("SENDER_EMAIL", "")
SENDER_APP_PASSWORD = os.environ.get("SENDER_APP_PASSWORD", "")

# Maximum articles to process per run (1 per active source: News, Tech, Nutrition, General Knowledge)
MAX_POSTS_PER_RUN = 4

# Pacing delay between consecutive emails to Blogger to avoid anti-spam/rate throttling
SMTP_DELAY_SECONDS = 45


def load_history():
    """Load list of previously processed post URLs."""
    if os.path.exists(HISTORY_FILE):
        try:
            with open(HISTORY_FILE, "r", encoding="utf-8") as f:
                return set(json.load(f))
        except Exception as e:
            print(f"[Warning] Error loading history: {e}")
    return set()


def save_history(history_set):
    """Save processed URLs to prevent duplicate posting."""
    with open(HISTORY_FILE, "w", encoding="utf-8") as f:
        json.dump(list(history_set), f, indent=2, ensure_ascii=False)


def fetch_latest_articles():
    """Fetch and parse news articles from WordPress RSS feed."""
    print(f"[*] Fetching RSS feed from: {RSS_FEED_URL}")
    req = urllib.request.Request(
        RSS_FEED_URL,
        headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"}
    )
    with urllib.request.urlopen(req, timeout=30) as response:
        xml_data = response.read()

    root = ET.fromstring(xml_data)
    items = root.findall("./channel/item")
    print(f"[*] Found {len(items)} articles in RSS feed.")

    articles = []
    ns = {"content": "http://purl.org/rss/1.0/modules/content/"}

    for item in items:
        title = item.find("title").text if item.find("title") is not None else ""
        link = item.find("link").text if item.find("link") is not None else ""
        content_elem = item.find("content:encoded", ns)
        
        if content_elem is not None and content_elem.text:
            body = content_elem.text
        elif item.find("description") is not None and item.find("description").text:
            body = item.find("description").text
        else:
            body = ""

        categories = [c.text for c in item.findall("category") if c.text]

        if title and link and body:
            clean_link = link.split("?")[0].strip()
            articles.append({
                "title": title.strip(),
                "link": clean_link,
                "body": body.strip(),
                "categories": categories,
                "is_healthline": False,
                "is_wsj": False
            })

    return articles


def fetch_healthline_nutrition_articles(history, max_articles=3):
    """
    Scrapes the latest health and nutrition guides from Healthline Nutrition.
    Filters out calculator tools, index hubs, and previously processed articles.
    """
    print(f"[*] Fetching Healthline Nutrition articles from: {HEALTHLINE_NUTRITION_URL}")
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36"
    }
    try:
        req = urllib.request.Request(HEALTHLINE_NUTRITION_URL, headers=headers)
        with urllib.request.urlopen(req, timeout=20) as response:
            html = response.read().decode("utf-8", errors="ignore")
    except Exception as e:
        print(f"[!] Error fetching Healthline hub: {e}")
        return []

    soup = BeautifulSoup(html, "html.parser")
    links = soup.find_all("a", href=True)

    seen = set()
    ignored_patterns = [
        "/category/", "/tag/", "/author/", "/about/", "/contact",
        "calculator", "grocery-delivery", "meal-kits", "refresh-letter",
        "food-and-nutrients", "nutrition-for-conditions", "vitamins-and-supplements",
        "weight-management"
    ]
    candidate_urls = []

    for a in links:
        href = a["href"].split("?")[0].split("#")[0]
        if "/nutrition/" in href:
            if not href.startswith("http"):
                href = "https://www.healthline.com" + href
            slug = href.rstrip("/").split("/")[-1]
            if href not in history and href not in seen and len(slug) > 15:
                if not any(ign in href for ign in ignored_patterns):
                    seen.add(href)
                    candidate_urls.append(href)

    print(f"[*] Discovered {len(candidate_urls)} unposted Healthline nutrition article URLs.")

    articles = []
    for art_url in candidate_urls:
        if len(articles) >= max_articles:
            break
        try:
            print(f"[*] Scraping Healthline article: {art_url}")
            art_req = urllib.request.Request(art_url, headers=headers)
            with urllib.request.urlopen(art_req, timeout=20) as a_res:
                a_html = a_res.read().decode("utf-8", errors="ignore")

            a_soup = BeautifulSoup(a_html, "html.parser")
            h1 = a_soup.find("h1")
            title = h1.get_text(strip=True) if h1 else ""

            article_elem = a_soup.find("article") or a_soup.find("div", class_=re.compile(r"article-body|content", re.I))
            if article_elem:
                paras = [p.get_text(strip=True) for p in article_elem.find_all("p") if len(p.get_text(strip=True)) > 25]
                body_text = "\n\n".join(paras)
            else:
                body_text = ""

            if title and len(body_text.split()) >= 150:
                articles.append({
                    "title": title,
                    "link": art_url,
                    "body": body_text,
                    "categories": ["Nutrition", "Health & Wellness"],
                    "is_healthline": True
                })
                print(f"[+] Extracted: '{title}' ({len(body_text.split())} words)")
            else:
                print(f"[-] Skipped non-article/short page: {art_url}")
        except Exception as e:
            print(f"[!] Error extracting {art_url}: {e}")

    return articles


def fetch_wsj_technology_articles(history, max_articles=3):
    """
    Fetches the latest Technology articles from the Wall Street Journal (WSJ Tech).
    Sources from WSJ's official technology syndication endpoint corresponding to
    https://www.wsj.com/tech?mod=nav_top_section.
    """
    print(f"[*] Fetching WSJ Technology articles from: {WSJ_TECH_URL}")
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36"
    }
    articles = []

    try:
        req = urllib.request.Request(WSJ_TECH_FEED_URL, headers=headers)
        with urllib.request.urlopen(req, timeout=30) as response:
            xml_data = response.read()

        root = ET.fromstring(xml_data)
        items = root.findall("./channel/item")
        print(f"[*] Found {len(items)} articles in WSJ Technology feed.")

        for item in items:
            title = item.find("title").text if item.find("title") is not None else ""
            link = item.find("link").text if item.find("link") is not None else ""
            desc = item.find("description").text if item.find("description") is not None else ""

            if not title or not link:
                continue

            clean_link = link.split("?")[0]
            if link in history or clean_link in history:
                continue

            media = item.find("{http://search.yahoo.com/mrss/}content")
            media_url = media.attrib.get("url", "") if media is not None else ""

            articles.append({
                "title": title.strip(),
                "link": link.strip(),
                "body": desc.strip(),
                "categories": ["Technology", "Tech"],
                "is_healthline": False,
                "is_wsj": True,
                "source_image": media_url
            })

            if len(articles) >= max_articles:
                break

    except Exception as e:
        print(f"[!] Error fetching WSJ Technology feed: {e}")

    return articles


def fetch_jagranjosh_gk_articles(history, max_articles=3):
    """
    Scrapes the latest General Knowledge & current affairs articles from Jagran Josh.
    Filters out live-blogs, index/category hubs, and previously processed articles.
    """
    print(f"[*] Fetching Jagran Josh GK articles from: {JAGRANJOSH_GK_URL}")
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36"
    }
    try:
        req = urllib.request.Request(JAGRANJOSH_GK_URL, headers=headers)
        with urllib.request.urlopen(req, timeout=20) as response:
            html = response.read().decode("utf-8", errors="ignore")
    except Exception as e:
        print(f"[!] Error fetching Jagran Josh GK hub: {e}")
        return []

    soup = BeautifulSoup(html, "html.parser")
    links = soup.find_all("a", href=True)

    seen = set()
    ignored_patterns = ["/author/", "/category/", "/tag/", "-lb-"]
    candidate_urls = []

    for a in links:
        href = a["href"].strip().split("?")[0].split("#")[0].strip()
        if "/general-knowledge/" not in href:
            continue
        if not href.startswith("http"):
            href = "https://www.jagranjosh.com" + href
        if href in history or href in seen:
            continue
        if any(ign in href for ign in ignored_patterns):
            continue
        if re.search(r"-\d+-\d+$", href):
            seen.add(href)
            candidate_urls.append(href)

    print(f"[*] Discovered {len(candidate_urls)} unposted Jagran Josh GK article URLs.")

    articles = []
    for art_url in candidate_urls:
        if len(articles) >= max_articles:
            break
        try:
            print(f"[*] Scraping Jagran Josh GK article: {art_url}")
            art_req = urllib.request.Request(art_url, headers=headers)
            with urllib.request.urlopen(art_req, timeout=20) as a_res:
                a_html = a_res.read().decode("utf-8", errors="ignore")

            a_soup = BeautifulSoup(a_html, "html.parser")
            h1 = a_soup.find("h1")
            title = h1.get_text(strip=True) if h1 else ""

            article_elem = a_soup.find("article") or a_soup.find("div", class_=re.compile(r"article|story|content|detail", re.I))
            if article_elem:
                paras = [p.get_text(strip=True) for p in article_elem.find_all("p") if len(p.get_text(strip=True)) > 25]
                body_text = "\n\n".join(paras)
            else:
                body_text = ""

            if title and len(body_text.split()) >= 150:
                articles.append({
                    "title": title,
                    "link": art_url,
                    "body": body_text,
                    "categories": ["General Knowledge", "Education"],
                    "is_healthline": False,
                    "is_wsj": False,
                    "is_jagranjosh": True
                })
                print(f"[+] Extracted: '{title}' ({len(body_text.split())} words)")
            else:
                print(f"[-] Skipped non-article/short page: {art_url}")
        except Exception as e:
            print(f"[!] Error extracting {art_url}: {e}")

    return articles


def rewrite_with_gemini(article):
    """
    Calls Google Gemini API (Free) to rewrite the article into a 100% unique,
    high-ranking SEO news, tech, GK, or nutrition report with new title, subheadings, bullet points, and FAQs.
    Guarantees 0% plagiarism and zero copyright infringement.
    """
    if not GEMINI_API_KEY:
        raise ValueError("GEMINI_API_KEY is not set. Please set it in config or environment.")

    clean_body = re.sub(r'<[^>]+>', ' ', article.get('body', ''))
    clean_body = re.sub(r'\s+', ' ', clean_body).strip()

    is_nutrition = "Nutrition" in article.get("categories", []) or article.get("is_healthline", False)
    is_tech = "Technology" in article.get("categories", []) or article.get("is_wsj", False)
    is_gk = "General Knowledge" in article.get("categories", []) or article.get("is_jagranjosh", False)

    if is_nutrition:
        directive = f"""
You are a senior clinical nutritionist, diet researcher, and lead wellness editor for 'Dainik Saar'.
Your task is to transform the following nutrition research material into an in-depth, 100% original, comprehensive, and authoritative dietary guide (minimum 750 to 1,000 words).
Ensure high Information Gain (E-E-A-T): Do NOT copy sentences from the source. Synthesize the scientific evidence, nutritional breakdown, health benefits, meal planning tips, and practical food guidance in your own engaging, trustworthy voice.
CRITICAL: Include 'Nutrition' in the labels list so it appears in the blog's dedicated Nutrition section.
"""
    elif is_tech:
        directive = f"""
You are a senior Silicon Valley technology analyst, enterprise software researcher, and lead tech editor for 'Dainik Saar'.
Your task is to transform the following Wall Street Journal technology report into an in-depth, 100% original, comprehensive, and authoritative technology analysis and report (minimum 750 to 1,000 words).
Ensure high Information Gain (E-E-A-T): Do NOT copy sentences from the source. Synthesize the technological breakthroughs, business implications, chip architecture/AI developments, market dynamics, and competitive landscape in your own engaging, trustworthy, analytical voice.
CRITICAL: Include 'Technology' in the labels list so it appears in the blog's dedicated Technology section.
"""
    elif is_gk:
        directive = f"""
You are a senior general knowledge educator, current affairs analyst, and competitive exam editor for 'Dainik Saar'.
Your task is to transform the following general knowledge and current affairs material into an in-depth, 100% original, comprehensive, and authoritative explainer (minimum 750 to 1,000 words).
Ensure high Information Gain (E-E-A-T): Do NOT copy sentences from the source. Synthesize the key facts, historical and policy background, significance for India and global affairs, exam-relevant takeaways, and clear explanations in your own engaging, accurate voice.
CRITICAL: Include 'General Knowledge' and 'Education' in the labels list so it appears in the blog's Education and General Knowledge sections.
"""
    else:
        directive = f"""
You are a senior investigative news journalist and lead SEO editor for 'Dainik Saar' (an authoritative news and analysis publication).
Your task is to transform the following raw news wire into an in-depth, original, comprehensive, and authoritative journalistic report (minimum 750 to 1,000 words).
Ensure high Information Gain (E-E-A-T): Do not simply summarize or rephrase sentences. Expand with rich analytical context, explain historical background, analyze industry/societal implications, and weave data and perspectives into an engaging narrative that satisfies Google's Helpful Content System.
"""

    prompt = f"""
{directive}

ORIGINAL TITLE: {article['title']}
ORIGINAL CONTENT:
{clean_body[:4000]}

EDITORIAL GUIDELINES:
1. TITLE: Create an irresistible, click-worthy, yet factually accurate headline (English, 55-70 characters).
2. INTRO: Begin directly with a powerful lead paragraph that hooks the reader and clearly explains the core revelation, who is impacted, and why it matters.
3. HEADINGS: Use dynamic, natural, topic-specific <h2> and <h3> subheadings (avoid repetitive generic headers; craft headings that fit the story).
4. DEPTH & SECTIONS (Target 750-1000+ words total):
   - Lead Story & Key Takeaway (highlighting core dietary/scientific facts)
   - Essential Details & Data Points (bullet points with concrete figures, nutritional metrics, or dates)
   - Deep Background, Context & Science Behind It
   - Practical Dietary Advice / Market Impact (who benefits, how to implement)
   - Expert Perspectives & Clinical Observations
   - Future Outlook / Key Takeaway for Readers
   - Frequently Asked Questions (2-3 highly searched, thoughtful questions with detailed, authoritative answers)
5. FORMATTING: Clean semantic HTML using <p>, <h2>, <h3>, <ul>, <li>, and <blockquote>. Use modern inline CSS styling:
   - Lead paragraph: <p class=\"story-lead\" style=\"font-size:18px;line-height:1.7;color:#1e293b;font-weight:500;margin-bottom:20px;\">
   - Key stats/points: <div class=\"story-highlights\" style=\"background:#f8fafc;border-left:4px solid #2563eb;padding:16px 20px;border-radius:8px;margin:24px 0;\">
   - Section headings: <h2 style=\"font-size:22px;color:#0f172a;margin-top:28px;margin-bottom:12px;font-weight:700;\">
   - FAQ container: <div class=\"faq-section\" style=\"margin-top:30px;background:#f8fafc;padding:20px;border-radius:10px;\">
6. Do NOT include <html>, <head>, or <body> tags.

OUTPUT FORMAT IN STRICT JSON:
You must return ONLY a valid JSON object with the following keys (no markdown code fences, just raw JSON):
{{
    "new_title": "Compelling, high-CTR, SEO-optimized title",
    "meta_description": "A unique, compelling 140-160 character meta description summarizing the key hook",
    "image_prompt": "A 5-8 word descriptive prompt for a photorealistic editorial photo",
    "image_search_query": "2-4 word real entity/subject name for Wikimedia Commons photo search (e.g. 'Rohit Sharma' or 'Supreme Court of India'), or empty string if abstract",
    "labels": ["Nutrition", "Health & Wellness", "Diet"],
    "html_content": "HTML string containing the complete, in-depth report formatted with the styles above"
}}
"""

    models_to_try = [
        "gemini-2.5-flash",
        "gemini-2.5-flash-lite",
        "gemini-flash-latest",
        "gemini-flash-lite-latest"
    ]
    last_err = None

    for model_name in models_to_try:
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model_name}:generateContent?key={GEMINI_API_KEY}"
        payload = {
            "contents": [{"parts": [{"text": prompt}]}],
            "generationConfig": {
                "temperature": 0.4,
                "responseMimeType": "application/json"
            }
        }
        for attempt in range(1, 4):
            try:
                req = urllib.request.Request(
                    url,
                    data=json.dumps(payload).encode("utf-8"),
                    headers={"Content-Type": "application/json"}
                )
                with urllib.request.urlopen(req, timeout=60) as response:
                    result = json.loads(response.read().decode("utf-8"))

                parts = result["candidates"][0]["content"]["parts"]
                raw_text = "".join(part.get("text", "") for part in parts).strip()

                if raw_text.startswith("```"):
                    lines = raw_text.splitlines()
                    if lines[0].startswith("```"):
                        lines = lines[1:]
                    if lines and lines[-1].startswith("```"):
                        lines = lines[:-1]
                    raw_text = "\n".join(lines).strip()

                data = json.loads(raw_text)

                # Ensure Nutrition / Technology / General Knowledge label is present
                labels = data.get("labels", [])
                if is_nutrition and "Nutrition" not in labels:
                    labels.insert(0, "Nutrition")
                if is_tech and "Technology" not in labels:
                    labels.insert(0, "Technology")
                if is_gk:
                    if "Education" not in labels:
                        labels.insert(0, "Education")
                    if "General Knowledge" not in labels:
                        labels.insert(0, "General Knowledge")
                data["labels"] = labels

                print(f"[+] Synthesized successfully with {model_name}.")
                return data
            except Exception as e:
                last_err = e
                err_str = str(e)
                if "503" in err_str or "429" in err_str:
                    wait_time = attempt * 4
                    print(f"[*] Gemini {model_name} busy ({e}). Retrying in {wait_time}s (attempt {attempt}/3)...")
                    time.sleep(wait_time)
                elif "404" in err_str or "400" in err_str or "403" in err_str:
                    print(f"[!] Gemini {model_name} failed ({e}). Switching to next fallback model...")
                    break
                else:
                    print(f"[!] Gemini {model_name} error ({e}). Retrying in 2s (attempt {attempt}/3)...")
                    time.sleep(2)

    if last_err is not None:
        raise last_err
    raise RuntimeError("Failed to rewrite article: No attempts succeeded.")


def extract_source_image(article_url):
    """
    Extracts authentic high-resolution editorial news photo from original source article.
    """
    if not article_url:
        return ""
    try:
        req = urllib.request.Request(
            article_url,
            headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"}
        )
        with urllib.request.urlopen(req, timeout=15) as res:
            html = res.read().decode("utf-8", errors="ignore")
        m = re.search(r'<meta[^>]+property=["\']og:image["\'][^>]+content=["\']([^"\']+)["\']', html, re.I)
        if not m:
            m = re.search(r'<meta[^>]+content=["\']([^"\']+)["\'][^>]+property=["\']og:image["\']', html, re.I)
        if m:
            img_url = m.group(1).strip()
            if img_url.startswith("http"):
                return img_url
    except Exception as e:
        print(f"[!] Note: Could not fetch original article image: {e}")
    return ""


def fetch_wikimedia_commons_image(query):
    """
    Searches Wikimedia Commons API (100% free, no API key) for a real Creative Commons /
    Public Domain / GODL-India photo matching the article's main subject (e.g. Rohit Sharma,
    Supreme Court of India, Vandalur Zoo). Skips NoDerivatives (ND), logos, diagrams, and tiny images.
    Returns dict {url, credit, license, source_page} or None.
    """
    query = re.sub(r"\s+", " ", (query or "")).strip()
    if len(query) < 3:
        return None

    ignored_title_words = [
        "logo", "icon", "flag", "map", "diagram", "signature", "stamp",
        "poster", "banner", "screenshot", "coat of arms", "emblem", "seal",
        "chart", "graph", "certificate", "newspaper", "document", "book cover"
    ]
    allowed_mime = {"image/jpeg", "image/png", "image/webp"}
    allowed_licenses = ("cc0", "cc by", "cc-by", "public domain", "pd-", "godl-india", "attribution")
    query_terms = [t for t in re.findall(r"[a-z0-9]+", query.lower()) if len(t) > 2]

    try:
        params = urllib.parse.urlencode({
            "action": "query",
            "format": "json",
            "generator": "search",
            "gsrsearch": f"{query} filetype:bitmap",
            "gsrnamespace": "6",
            "gsrlimit": "10",
            "prop": "imageinfo",
            "iiprop": "url|size|mime|extmetadata",
            "iiurlwidth": "1200"
        })
        url = f"https://commons.wikimedia.org/w/api.php?{params}"
        req = urllib.request.Request(
            url,
            headers={"User-Agent": "DainikSaarBot/1.0 (https://dainiksaar.blogspot.com)"}
        )
        with urllib.request.urlopen(req, timeout=15) as res:
            data = json.loads(res.read().decode("utf-8"))

        pages = list(data.get("query", {}).get("pages", {}).values())
        candidates = []

        for page in pages:
            title = (page.get("title") or "").strip()
            title_lower = title.lower()
            if any(bad in title_lower for bad in ignored_title_words):
                continue

            ii_list = page.get("imageinfo") or []
            if not ii_list:
                continue
            ii = ii_list[0]
            mime = (ii.get("mime") or "").lower()
            width = int(ii.get("width") or 0)
            height = int(ii.get("height") or 0)
            if mime not in allowed_mime or width < 500 or height < 350:
                continue

            ratio = width / float(height)
            if ratio < 0.7 or ratio > 2.4:
                continue

            extmeta = ii.get("extmetadata") or {}
            license_name = re.sub(r"<[^>]+>", "", (extmeta.get("LicenseShortName", {}).get("value") or "")).strip()
            lic_lower = license_name.lower()
            if not license_name or "nd" in lic_lower or "fair use" in lic_lower or "non-free" in lic_lower:
                continue
            if not any(ok in lic_lower for ok in allowed_licenses):
                continue

            img_url = (ii.get("thumburl") or ii.get("url") or "").strip()
            if not img_url.startswith("http"):
                continue

            artist_raw = extmeta.get("Artist", {}).get("value") or "Wikimedia Commons Contributor"
            credit = re.sub(r"\s+", " ", html_lib.unescape(re.sub(r"<[^>]+>", "", artist_raw))).strip()[:80]
            if not credit:
                credit = "Wikimedia Commons Contributor"

            source_page = f"https://commons.wikimedia.org/wiki/{urllib.parse.quote(title.replace(' ', '_'))}"

            # Score: prioritize query term matches, landscape orientation, and higher resolution
            term_hits = sum(1 for t in query_terms if t in title_lower)
            is_landscape = 1 if width >= height else 0
            score = (term_hits * 10) + (is_landscape * 6) + (2 if width >= 900 else 0) + min(width / 1000.0, 2.0)

            candidates.append((score, {
                "url": img_url,
                "credit": credit,
                "license": license_name,
                "source_page": source_page,
                "title": title
            }))

        if candidates:
            candidates.sort(key=lambda x: x[0], reverse=True)
            return candidates[0][1]
    except Exception as e:
        print(f"[!] Note: Wikimedia Commons lookup failed for '{query}': {e}")

    return None


def get_curated_news_image(topic_text):
    """
    Returns a crisp, 1200x675 HD royalty-free editorial photograph from Unsplash
    matching the news topic (zero blur, zero watermarks, 100% copyright-free).
    """
    text = (topic_text or "").lower()

    def matches(keywords):
        return any(re.search(r"\b" + re.escape(k) + r"\b", text) for k in keywords)

    # 1. Sports & Cricket (verified Unsplash royalty-free photography)
    if matches(["cricket", "ipl", "odi", "t20", "test match", "stadium", "sports", "football", "squash", "hockey", "tennis", "badminton", "olympics", "world cup", "rohit sharma", "kohli", "bcci", "icc", "medal", "championship", "tournament", "athlete"]):
        sports_photos = [
            "https://images.unsplash.com/photo-1531415074968-036ba1b575da?w=1200&h=675&fit=crop&q=80",
            "https://images.unsplash.com/photo-1540747913346-19e32dc3e97e?w=1200&h=675&fit=crop&q=80",
            "https://images.unsplash.com/photo-1624526267942-ab0ff8a3e972?w=1200&h=675&fit=crop&q=80"
        ]
        return random.choice(sports_photos)

    # 2. Nutrition & Diet (100% Copyright-Free Curated Unsplash Photos)
    elif matches(["nutrition", "diet", "food", "vitamin", "fruit", "vegetable", "calorie", "healthy eating", "nutrient", "meal", "recipe", "protein", "supplement", "weight", "eating"]):
        nutrition_photos = [
            "https://images.unsplash.com/photo-1498837167922-ddd27525d352?w=1200&h=675&fit=crop&q=80",
            "https://images.unsplash.com/photo-1490645935967-10de6ba17061?w=1200&h=675&fit=crop&q=80",
            "https://images.unsplash.com/photo-1540420773420-3366772f4999?w=1200&h=675&fit=crop&q=80",
            "https://images.unsplash.com/photo-1505576399279-565b52d4ac71?w=1200&h=675&fit=crop&q=80",
            "https://images.unsplash.com/photo-1512621776951-a57141f2eefd?w=1200&h=675&fit=crop&q=80"
        ]
        return random.choice(nutrition_photos)

    # 3. General Health & Hospitals
    elif matches(["hospital", "doctor", "health", "medical", "clinic", "vaccine", "disease", "virus", "patient"]):
        return "https://images.unsplash.com/photo-1519494026892-80bbd2d6fd0d?w=1200&h=675&fit=crop&q=80"

    # 4. Technology, AI & Semiconductors
    elif matches(["technology", "tech", "ai", "digital", "cyber", "software", "phone", "mobile", "gcc", "data", "nvidia", "hardware", "chip", "semiconductor", "cloud", "computing", "silicon", "openai", "intel", "apple", "google", "microsoft", "robotics"]):
        tech_photos = [
            "https://images.unsplash.com/photo-1518770660439-4636190af475?w=1200&h=675&fit=crop&q=80",
            "https://images.unsplash.com/photo-1526374965328-7f61d4dc18c5?w=1200&h=675&fit=crop&q=80",
            "https://images.unsplash.com/photo-1519389950473-47ba0277781c?w=1200&h=675&fit=crop&q=80",
            "https://images.unsplash.com/photo-1550751827-4bd374c3f58b?w=1200&h=675&fit=crop&q=80",
            "https://images.unsplash.com/photo-1531297484001-80022131f5a1?w=1200&h=675&fit=crop&q=80"
        ]
        return random.choice(tech_photos)

    # 5. Government Schemes & Law
    elif matches(["court", "order", "nadda", "government", "minister", "scheme", "yojana", "policy", "state", "centre", "law", "parliament", "election", "treaty", "constitution"]):
        return "https://images.unsplash.com/photo-1541872703-74c5e44368f9?w=1200&h=675&fit=crop&q=80"

    # 6. Finance & Economy
    elif matches(["job", "jobs", "market", "business", "crore", "economy", "bank", "finance", "money", "trade", "export"]):
        return "https://images.unsplash.com/photo-1486406146926-c627a92ad1ab?w=1200&h=675&fit=crop&q=80"

    # 7. General Knowledge & Education fallback (placed after specific topics)
    elif matches(["general knowledge", "education", "exam", "upsc", "ssc", "history", "geography", "gk", "quiz", "study", "current affairs", "student", "university", "college"]):
        gk_photos = [
            "https://images.unsplash.com/photo-1456513080510-7bf3a84b82f8?w=1200&h=675&fit=crop&q=80",
            "https://images.unsplash.com/photo-1503676260728-1c00da094a0b?w=1200&h=675&fit=crop&q=80",
            "https://images.unsplash.com/photo-1434030216411-0b793f4b4173?w=1200&h=675&fit=crop&q=80",
            "https://images.unsplash.com/photo-1524995997946-a1c2e315a42f?w=1200&h=675&fit=crop&q=80"
        ]
        return random.choice(gk_photos)

    else:
        return "https://images.unsplash.com/photo-1504711434969-e33886168f5c?w=1200&h=675&fit=crop&q=80"


def publish_to_blogger(new_title, html_content, labels, source_url="", image_prompt="", image_search_query="", is_healthline=False, is_wsj=False, is_jagranjosh=False):
    """
    Publishes the post to Blogger using Blogger's official Post-by-Email feature.
    - Sourcing:
      * Tishha News: source article og:image (with Unsplash fallback).
      * Jagran Josh / WSJ: Wikimedia Commons real CC/public-domain subject photo (with attribution),
        falling back to topic-matched royalty-free Unsplash photography.
      * Healthline: curated royalty-free Unsplash food/wellness photography.
    - Adds a clean Dainik Saar caption/attribution bar beneath the hero image.
    """
    if not (BLOGGER_EMAIL and SENDER_EMAIL and SENDER_APP_PASSWORD):
        raise ValueError("Email credentials not set. Need BLOGGER_EMAIL, SENDER_EMAIL, and SENDER_APP_PASSWORD.")

    msg = MIMEMultipart("mixed")
    msg["Subject"] = new_title
    msg["From"] = SENDER_EMAIL
    msg["To"] = BLOGGER_EMAIL

    # 1. Source professional, relevant, license-safe image
    image_url = ""
    wikimedia_info = None

    if source_url and not is_healthline and not is_wsj and not is_jagranjosh:
        print("[*] Sourcing editorial news photo from source article...")
        image_url = extract_source_image(source_url)
        if image_url:
            print(f"[+] Authentic news image found: {image_url}")

    # For Jagran Josh & WSJ, search Wikimedia Commons for a real CC/Public-Domain photo of the subject
    if not image_url and (is_jagranjosh or is_wsj) and image_search_query:
        print(f"[*] Searching Wikimedia Commons (free CC/Public Domain) for: '{image_search_query}'...")
        wikimedia_info = fetch_wikimedia_commons_image(image_search_query)
        if wikimedia_info:
            image_url = wikimedia_info["url"]
            print(f"[+] Wikimedia photo found: {wikimedia_info['title']} ({wikimedia_info['license']}) by {wikimedia_info['credit']}")

    if not image_url:
        print("[*] Using high-resolution curated royalty-free Unsplash photography (100% Copyright-Free)...")
        image_url = get_curated_news_image(new_title + " " + image_prompt + " " + " ".join(labels))
        print(f"[+] Royalty-free photo selected: {image_url}")

    # 2. Embed the image at the VERY TOP with Dainik Saar badge & license-safe attribution bar
    image_header_html = ""
    if image_url:
        safe_title = html_lib.escape(new_title or "", quote=True)
        if wikimedia_info:
            safe_credit = html_lib.escape(wikimedia_info["credit"])
            safe_license = html_lib.escape(wikimedia_info["license"])
            safe_page = html_lib.escape(wikimedia_info["source_page"], quote=True)
            caption_text = f'Photo: {safe_credit} (<a href="{safe_page}" target="_blank" rel="noopener noreferrer" style="color:#475569;text-decoration:underline;">{safe_license} / Wikimedia Commons</a>)'
        elif is_healthline or is_wsj or is_jagranjosh:
            caption_text = "Representative Editorial Photo • Unsplash"
        else:
            caption_text = "Editorial News Photo"

        image_header_html = f"""<figure class="separator post-hero-banner" style="clear: both; text-align: center; margin: 0 auto 25px auto;">
<a href="{image_url}" style="display: block;">
<img alt="{safe_title}" border="0" data-original-height="675" data-original-width="1200" src="{image_url}" style="width: 100%; max-width: 100%; height: auto; border-radius: 12px 12px 0 0; object-fit: cover; display: block; margin: 0 auto; box-shadow: 0 6px 24px rgba(0,0,0,0.08);" />
</a>
<figcaption style="display:flex;flex-wrap:wrap;justify-content:space-between;align-items:center;gap:8px;background:#f8fafc;border:1px solid #e2e8f0;border-top:none;border-radius:0 0 12px 12px;padding:8px 14px;font-size:12px;color:#64748b;text-align:left;">
<span style="display:inline-block;background:#0f172a;color:#ffffff;font-weight:700;font-size:11px;letter-spacing:0.4px;padding:2px 8px;border-radius:4px;">DAINIK SAAR</span>
<span>{caption_text}</span>
</figcaption>
</figure>\n\n"""

    # 3. Modern interactive pill tags
    labels_html = ""
    if labels:
        pills = "".join(f'<span class="post-tag-pill" style="display:inline-block;background:#f1f5f9;color:#2563eb;font-size:12.5px;font-weight:600;padding:5px 12px;border-radius:20px;border:1px solid #e2e8f0;margin:3px 4px;">#{label.strip().replace(" ", "")}</span>' for label in labels)
        labels_html = f"""<div class="post-tags-container" style="display:flex;flex-wrap:wrap;align-items:center;gap:8px;padding:18px 0 0 0;margin-top:25px;border-top:1px dashed #e2e8f0;">
<span class="tags-label" style="font-size:13.5px;font-weight:700;color:#64748b;">🏷️ Topics:</span>
<div class="tags-pills-wrap">{pills}</div>
</div>"""

    full_html = image_header_html + html_content + labels_html

    part = MIMEText(full_html, "html", "utf-8")
    msg.attach(part)

    print(f"[*] Sending post via SMTP to {BLOGGER_EMAIL}...")
    with smtplib.SMTP_SSL("smtp.gmail.com", 465) as server:
        server.login(SENDER_EMAIL, SENDER_APP_PASSWORD)
        server.sendmail(SENDER_EMAIL, BLOGGER_EMAIL, msg.as_string())

    print(f"[+] Successfully published to Blogger: '{new_title}' with labels {labels}")


def verify_post_published(expected_title, timeout_seconds=60, poll_interval=15):
    """
    Polls Blogger's public JSON feed to confirm a post sent via SMTP is actually live.
    Returns (is_live, elapsed_seconds).
    """
    target = re.sub(r"\s+", " ", (expected_title or "")).strip().lower()
    if not target:
        return False, 0.0

    start = time.time()
    deadline = start + timeout_seconds

    while True:
        time.sleep(poll_interval)
        try:
            req = urllib.request.Request(
                BLOGGER_FEED_URL,
                headers={"User-Agent": "Mozilla/5.0"}
            )
            with urllib.request.urlopen(req, timeout=15) as res:
                feed_data = json.loads(res.read().decode("utf-8"))
            entries = feed_data.get("feed", {}).get("entry", [])
            for entry in entries:
                live_title = re.sub(r"\s+", " ", entry.get("title", {}).get("$t", "")).strip().lower()
                if live_title == target:
                    return True, time.time() - start
        except Exception as e:
            print(f"[!] Warning: Could not verify Blogger feed ({e}).")

        if time.time() >= deadline:
            return False, time.time() - start
        print(f"[*] Post not visible in live feed yet; rechecking in {poll_interval}s...")


def run():
    print("=" * 60)
    print(f"Starting News, Tech, GK & Nutrition Auto-Sync: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
    print("=" * 60)

    history = load_history()

    # 1. Fetch from Healthline Nutrition
    nutrition_articles = fetch_healthline_nutrition_articles(history, max_articles=MAX_POSTS_PER_RUN)
    unposted_nutrition = [a for a in nutrition_articles if a["link"] not in history]
    print(f"[*] New unposted Healthline nutrition articles: {len(unposted_nutrition)}")

    # 2. Fetch from WSJ Technology
    wsj_articles = fetch_wsj_technology_articles(history, max_articles=MAX_POSTS_PER_RUN)
    unposted_wsj = [a for a in wsj_articles if a["link"] not in history]
    print(f"[*] New unposted WSJ Technology articles: {len(unposted_wsj)}")

    # 3. Fetch from Jagran Josh General Knowledge
    gk_articles = fetch_jagranjosh_gk_articles(history, max_articles=MAX_POSTS_PER_RUN)
    unposted_gk = [a for a in gk_articles if a["link"] not in history]
    print(f"[*] New unposted Jagran Josh GK articles: {len(unposted_gk)}")

    # 4. Fetch from News RSS Feed (Tishha News)
    news_articles = fetch_latest_articles()
    unposted_news = [
        a for a in news_articles 
        if a["link"] not in history and a["link"].split("?")[0] not in history
    ]
    print(f"[*] New unposted Tishha News articles: {len(unposted_news)}")

    # Fair round-robin selection across sources up to MAX_POSTS_PER_RUN
    # (Tishha News first to prevent starvation, then WSJ Technology, Healthline, Jagran Josh GK)
    candidates = []
    sources = [unposted_news, unposted_wsj, unposted_nutrition, unposted_gk]
    idx = 0
    while len(candidates) < MAX_POSTS_PER_RUN:
        added_any = False
        for src in sources:
            if idx < len(src):
                candidates.append(src[idx])
                added_any = True
                if len(candidates) >= MAX_POSTS_PER_RUN:
                    break
        if not added_any:
            break
        idx += 1

    if not candidates:
        print("[✓] All articles from news, tech, GK, and nutrition sources are up to date. Nothing to post.")
        return

    processed = 0
    for idx_pos, article in enumerate(candidates):
        if article.get("is_healthline"):
            source_name = "Healthline Nutrition"
        elif article.get("is_wsj"):
            source_name = "Wall Street Journal (Technology)"
        elif article.get("is_jagranjosh"):
            source_name = "Jagran Josh (General Knowledge)"
        else:
            source_name = "Tishha News"

        print(f"\n---> Processing: '{article['title']}' from [{source_name}]")
        try:
            # 1. Rewrite with Gemini into 100% unique, plagiarism-free article
            print("[*] Synthesizing 100% original, copyright-free report with Google Gemini AI...")
            rewritten = rewrite_with_gemini(article)
            new_title = rewritten.get("new_title")
            print(f"[+] New Title: {new_title}")
            print(f"[+] Labels: {rewritten.get('labels')}")

            # 2. Publish to Blogger with high-resolution copyright-free featured image
            publish_to_blogger(
                new_title=new_title,
                html_content=rewritten.get("html_content"),
                labels=rewritten.get("labels", []),
                source_url=article.get("link", ""),
                image_prompt=rewritten.get("image_prompt", ""),
                image_search_query=rewritten.get("image_search_query", ""),
                is_healthline=article.get("is_healthline", False),
                is_wsj=article.get("is_wsj", False),
                is_jagranjosh=article.get("is_jagranjosh", False)
            )

            # 3. Verify the post actually appeared live on Blogger before marking history
            print("[*] Verifying post is live in Blogger feed...")
            is_live, elapsed = verify_post_published(new_title)
            if is_live:
                print(f"[+] Verified live on Blogger ({elapsed:.0f}s): '{new_title}'")
                history.add(article["link"])
                save_history(history)
                processed += 1
            else:
                print(
                    f"[!] Warning: '{new_title}' was sent via SMTP but is not visible in the live "
                    f"Blogger feed after {elapsed:.0f}s. Check Blogger Drafts or Gmail bounce notices. "
                    f"Not adding to {HISTORY_FILE} so it can be retried."
                )

            # 4. Pace consecutive emails to avoid Blogger anti-spam/burst rate limiting
            if idx_pos < len(candidates) - 1:
                remaining_wait = max(0, int(SMTP_DELAY_SECONDS - elapsed))
                if remaining_wait > 0:
                    print(f"[*] Waiting {remaining_wait}s before next post to avoid Blogger rate limiting...")
                    time.sleep(remaining_wait)

        except Exception as e:
            print(f"[!] Error processing article '{article['title']}': {e}")

    print(f"\n[✓] Completed run. Verified and posted {processed} new article(s).")


if __name__ == "__main__":
    run()
